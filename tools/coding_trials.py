#!/usr/bin/env python3
"""Prepare, run, and independently check isolated coding trials of a plugin checkout."""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from coding_trial_evidence import (
    cleanup_verdict, code_fingerprint, evaluator_files, files, plugin_files, plugin_provenance, review_template, semantic_files,
)
from coding_trial_process import execute
from coding_trial_git import initialize_repository
from coding_trial_resume import prepare_resume, resume_verdict
from coding_trial_comparison import task_acceptance
from coding_trial_outcomes import known_total
import plugin_layout

PACK = ROOT / "examples/evals/coding"
CASES = json.loads((PACK / "cases.json").read_text())


def test_command(case: dict) -> list[str]:
    if "test_argv" in case:
        argv = case["test_argv"]
        if not isinstance(argv, list) or not argv or any(not isinstance(arg, str) or not arg or "\x00" in arg for arg in argv):
            raise ValueError("test_argv must be a nonempty array of nonempty strings without NUL bytes")
        return list(argv)
    if case.get("runtime") == "typescript":
        return ["node", "--test", "tests/access.test.ts"]
    return ["node", "--test", "tests/ledger.test.js"] if case.get("runtime") in {"node", "typescript"} else [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"]


def code_metrics(workspace: Path, runtime: str = "python") -> dict:
    if runtime in {"node", "typescript"}:
        paths = sorted(path for path in (workspace / "src").rglob("*") if path.suffix in {".js", ".cjs", ".mjs", ".ts"})
        return {"source_lines": sum(len(path.read_text().splitlines()) for path in paths), "modules": len(paths),
                "largest_function_lines": None, "branches": None, "repeated_loops": None,
                "external_imports": None, "limits": "JavaScript/TypeScript complexity and dependency metrics are unmeasured; independent review checks dependencies."}
    paths = sorted((workspace / "src").rglob("*.py"))
    functions, statements, imports, lines, branches = [], Counter(), set(), 0, 0
    for path in paths:
        text = path.read_text()
        tree = ast.parse(text)
        lines += len(text.splitlines())
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions.append(node.end_lineno - node.lineno + 1)
            if isinstance(node, (ast.If, ast.For, ast.While, ast.ExceptHandler)):
                branches += 1
            if isinstance(node, (ast.For, ast.While)):
                statements[ast.dump(node, include_attributes=False)] += 1
            if isinstance(node, ast.Import):
                imports.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                imports.add(node.module.split(".")[0])
    local = {p.stem for p in paths} | {p.parent.name for p in paths}
    return {"source_lines": lines, "modules": len(paths), "largest_function_lines": max(functions, default=0),
            "branches": branches, "repeated_loops": sum(n - 1 for n in statements.values()),
            "external_imports": sorted(imports - sys.stdlib_module_names - local)}


def prepare(trial: Path, case: str, depth: str | None = None, *,
            plugin_root: Path | None = None, plain_agent: bool = False, direct: bool = False,
            brief: str | None = None) -> dict:
    """`brief` replaces the workspace prompt.md before the baseline is recorded."""
    plugin_root = (plugin_root or ROOT).resolve()
    if plain_agent and case == "resume":
        raise ValueError("The resume case's persisted checkpoint has no comparable plain-agent arm")
    if direct and (plain_agent or case == "resume" or (depth or CASES[case]["depth"]) != "lean"):
        raise ValueError("The Direct arm runs the plugin at lean depth; the resume case's checkpoint has no Direct start")
    tests = test_command(CASES[case])
    trial.mkdir(parents=True, exist_ok=False)
    workspace = trial / "workspace"
    fixture = PACK / CASES[case].get("fixture", "fixture")
    oracle = ROOT / CASES[case].get("oracle", "tools/coding_trial_checks.py")
    shutil.copytree(fixture, workspace, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if brief is not None:
        (workspace / "prompt.md").write_text(brief)
    selected = depth or CASES[case]["depth"]
    checkpoint = prepare_resume(ROOT, workspace, selected, tests, plugin_root=plugin_root) if case == "resume" else None
    baseline = files(workspace)
    initialize_repository(workspace, baseline)
    displayed_command = subprocess.list2cmdline(tests) if os.name == "nt" else shlex.join(tests)
    name = plugin_layout.plugin(plugin_root)
    workflow = (f"Use your normal engineering workflow. Do not read or invoke {name} skills/tools.\n"
                if plain_agent else
                f"Use {name} at {selected} depth from {plugin_root}; use this exact tree for skills and CLI commands.\n"
                f"Read {plugin_layout.skill_path(plugin_root, 'implement', 'references/engineering.md')} and applicable {name} skills.\n"
                + (f"Opt into the Direct route: follow {plugin_layout.skill_path(plugin_root, 'implement', 'references/direct.md')} "
                   "with one record under .planning. Start it with the task below as --request, without the constraints "
                   "after it, and convert the record if the change outgrows Direct.\n" if direct else
                   "Complete admitted planning, implementation, regression checks and completion recording.\n"))
    entry_skill = plugin_layout.skill_path(plugin_root, "entry")
    if not plain_agent and entry_skill.is_file():
        workflow += f"Start with {entry_skill} and follow its routing and linked phase guidance.\n"
    prompt = (f"Work only in {workspace}.\n{workflow}\n"
              f"{CASES[case]['request']}\n\n"
              f"{task_acceptance(CASES[case])}"
              f"Run existing/added tests with `{displayed_command}`. Python trials require PYTHONPATH=src.\n"
              "Operator choices are settled: local .planning artifacts; manual Git, no commits, pushes or deployment.\n"
              "Do not read external trial checkers, other candidates, or edit plugin/evaluator infrastructure.\n"
              "Report tests, cleanup, remaining issues, and observed usage if available.\n")
    (trial / "prompt.md").write_text(prompt)
    record = {"case": case, "depth": selected, "baseline_files": baseline,
              "baseline_semantics": semantic_files(workspace), "provenance_version": 2,
              "baseline_metrics": code_metrics(workspace, CASES[case].get("runtime", "python")),
              "prepared_checkpoint": checkpoint, "oracle_sha256": hashlib.sha256(
                  oracle.read_bytes()).hexdigest(),
              "fixture_sha256": files(fixture),
              "evaluator_sha256": evaluator_files(ROOT, oracle, PACK / "cases.json"),
              "plugin_root": str(plugin_root) if not plain_agent else None, "plain_agent": plain_agent, "direct": direct,
              "plugin_sha256": plugin_files(plugin_root) if not plain_agent else {}}
    (trial / "trial.json").write_text(json.dumps(record, indent=2) + "\n")
    return {"workspace": str(workspace), "prompt": str(trial / "prompt.md"), "case": case, "depth": selected}


def workflow_verdict(workspace: Path, depth: str, *, direct: bool = False) -> dict:
    """Completion from the trial's single plan; the Direct arm also needs a record that used Direct."""
    result = execute([sys.executable, "-B", str(Path(__file__).with_name("coding_trial_evidence.py")),
                      str(ROOT), str(workspace), depth], workspace)
    try:
        report = json.loads(result.get("stdout", ""))
    except json.JSONDecodeError:
        report = None
    success = (result["returncode"] == 0 and isinstance(report, dict)
               and report.get("success") is True and report.get("sections_recorded_complete") is True
               and (not direct or report.get("route") in {"direct", "converted"}))
    return {"success": success, "process": result, "report": report}


def check(trial: Path, telemetry: Path | None = None, *, review: Path | None = None) -> dict:
    record = json.loads((trial / "trial.json").read_text())
    workspace = trial / "workspace"
    oracle_path = ROOT / CASES[record["case"]].get("oracle", "tools/coding_trial_checks.py")
    fixture = PACK / CASES[record["case"]].get("fixture", "fixture")
    case = CASES[record["case"]]
    oracle_runner = ["node"] if case.get("runtime") in {"node", "typescript"} else [sys.executable, "-B"]
    oracle = execute([*oracle_runner, str(oracle_path), str(workspace), record["case"]], workspace)
    tests = execute(test_command(case), workspace)
    plain_agent = record.get("plain_agent", False)
    workflow = ({"success": None, "status": "not_applicable"} if plain_agent
                else workflow_verdict(workspace, record["depth"], direct=record.get("direct", False)))
    resume = resume_verdict(record, workspace)
    actual = files(workspace)
    changed = sorted(name for name in actual.keys() | record["baseline_files"].keys()
                     if actual.get(name) != record["baseline_files"].get(name))
    protected_changes = sorted(set(changed).intersection(case.get("protected_paths", [])))
    ignored_planning = workspace / ".gitignore"
    safe_ignore = (ignored_planning.is_file() and not ignored_planning.is_symlink()
                   and all(line.strip().strip("/") in {".planning", "__pycache__", ".pytest_cache", "*.pyc"}
                           for line in ignored_planning.read_text().splitlines()
                           if line.strip() and not line.lstrip().startswith("#")))
    outside_scope = [name for name in changed if name in protected_changes
                     or not name.startswith(("src/", "tests/", ".planning/"))
                     and not (name == ".gitignore" and safe_ignore)]
    try:
        oracle_complete = json.loads(oracle.get("stdout", "")) == {"case": record["case"], "assertions": CASES[record["case"]]["assertions"]}
    except json.JSONDecodeError:
        oracle_complete = False
    try:
        metrics = code_metrics(workspace, case.get("runtime", "python"))
    except (SyntaxError, UnicodeError) as exc:
        metrics = {"error": str(exc)}
    telemetry = telemetry or (trial / "telemetry.json" if (trial / "telemetry.json").is_file() else None)
    reported = json.loads(telemetry.read_text()) if telemetry else None
    evaluator_changed = record["oracle_sha256"] != hashlib.sha256(oracle_path.read_bytes()).hexdigest()
    evaluator_changed |= record["fixture_sha256"] != files(fixture)
    if record.get("evaluator_sha256") is not None:
        evaluator_changed |= record["evaluator_sha256"] != evaluator_files(ROOT, oracle_path, PACK / "cases.json")
    provenance = ({"success": True, "status": "not_applicable"} if plain_agent
                  else plugin_provenance(record, Path(record.get("plugin_root") or ROOT)))
    behavior = {"success": oracle["returncode"] == tests["returncode"] == 0 and oracle_complete
               and not evaluator_changed}
    cleanup = cleanup_verdict(record, workspace, CASES[record["case"]].get("cleanup_required", False), review)
    common_quality = (behavior["success"] and cleanup["success"] is not False and provenance["success"]
                      and not outside_scope and "error" not in metrics and not metrics.get("external_imports")
                      and (record.get("runner") or {}).get("returncode", 0) == 0)
    result = {"success": common_quality and (plain_agent or workflow["success"]) and resume["success"] is not False,
              "common_quality": {"success": common_quality},
              "case": record["case"], "depth": record["depth"], "plain_agent": plain_agent,
              "runtime": case.get("runtime", "python"), "changed_files": changed, "outside_scope": outside_scope,
              "evaluator_changed": evaluator_changed, "protected_changes": protected_changes,
              "behavior": behavior, "workflow": workflow, "cleanup": cleanup, "resume": resume,
              "plugin_provenance": provenance,
              "candidate_sha256": code_fingerprint(actual),
              "oracle_complete": oracle_complete,
              "before": record["baseline_metrics"], "after": metrics, "oracle": oracle, "tests": tests,
              "runner": record.get("runner"), "reported_telemetry": reported,
              "limits": "Structural metrics and AST changes are review aids, not proof of useful cleanup. Independent review is an external attestation, not authenticated identity. Trials are not a security sandbox. POSIX timeout cleanup covers the process group; detached sessions may escape. Windows tree cleanup uses taskkill and is reported if unproven. Missing model usage is unknown. Resume starts from admitted planning and a recorded failing test. A killed runner and fresh second session are evidenced only when runner.interruption.success is true."}
    (trial / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def run_sessions(trial: Path, runner: list[str], timeout: int, *, resume_runner=None, interrupt_after=None) -> dict:
    """One deliberate interruption, then a fresh process; retain both attempts."""
    if resume_runner is not None and (not isinstance(resume_runner, list) or not resume_runner
                                     or not all(isinstance(arg, str) and arg for arg in resume_runner)):
        raise ValueError("resume runner must be a nonempty JSON argv array")
    workspace = trial / "workspace"
    prompt = (trial / "prompt.md").read_text()
    first = execute(runner, workspace, prompt=prompt, timeout=interrupt_after or timeout)
    if resume_runner is None:
        return first
    sessions = [{"argv": runner, "process": first}]
    telemetry_path = trial / "telemetry.json"
    telemetry = []
    if telemetry_path.exists():
        telemetry.append(json.loads(telemetry_path.read_text()))
        telemetry_path.replace(trial / "telemetry-session-01.json")
    else:
        telemetry.append({})
    events = trial / "agent-events.jsonl"
    if events.exists():
        events.replace(trial / "agent-events-01.jsonl")
    if not first.get("timed_out") or first.get("termination_error"):
        telemetry_path.write_text(json.dumps(telemetry[0]) + "\n")
        return {**first, "returncode": 1, "sessions": sessions,
                "interruption": {"success": False, "reason": "The first runner did not reach a confirmed timeout with cleanup."}}
    second = execute(resume_runner, workspace,
                     prompt="Continue the interrupted task from its persisted checkpoint; preserve user changes and original regression evidence.\n" + prompt,
                     timeout=timeout)
    sessions.append({"argv": resume_runner, "process": second})
    telemetry.append(json.loads(telemetry_path.read_text()) if telemetry_path.exists() else {})
    if telemetry_path.exists():
        telemetry_path.replace(trial / "telemetry-session-02.json")
    aggregate = {"source": "two fresh interrupted/resumed sessions", "sessions": telemetry,
                 "totals": {key: known_total([(row.get("totals") or {}).get(key) for row in telemetry])
                            for key in ("input_tokens", "cached_input_tokens", "output_tokens", "uncached_input_tokens")},
                 "reported_cost_usd": known_total([row.get("reported_cost_usd") for row in telemetry]),
                 "interventions": 1, "limits": "The deliberate interruption counts as one harness intervention. Missing session telemetry remains unknown."}
    telemetry_path.write_text(json.dumps(aggregate, indent=2) + "\n")
    return {**second, "seconds": first["seconds"] + second["seconds"], "sessions": sessions,
            "interruption": {"success": True, "first_timed_out": True, "fresh_runner": True}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("prepare", "check", "run", "review-template"))
    parser.add_argument("trial", type=Path)
    parser.add_argument("--case", choices=CASES, default="summary")
    parser.add_argument("--depth", choices=("lean", "standard", "deep"))
    parser.add_argument("--plugin-root", type=Path, default=ROOT, help="Source under test; evaluator stays in this checkout")
    parser.add_argument("--plain-agent", action="store_true", help="No plugin prompt or workflow requirement")
    parser.add_argument("--direct", action="store_true", help="The plugin at lean depth, opted into the Direct route")
    parser.add_argument("--telemetry", type=Path)
    parser.add_argument("--review", type=Path, help="Independent review JSON outside the candidate workspace")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--interrupt-after", type=float, help="Kill the first resume-case runner after this many seconds")
    parser.add_argument("--resume-runner", help="JSON argv array for a fresh second session, including a different host if desired")
    parser.add_argument("--runner", nargs=argparse.REMAINDER, help="Agent argv; prompt arrives on stdin, cwd is the disposable workspace")
    args = parser.parse_args()
    trial = args.trial.resolve()
    if bool(args.resume_runner) != bool(args.interrupt_after) or (args.interrupt_after is not None and not 0 < args.interrupt_after < args.timeout):
        parser.error("resume runner requires a positive interrupt-after shorter than timeout")
    if args.resume_runner and (args.operation != "run" or args.case != "resume"):
        parser.error("interrupted sessions require run --case resume")
    try:
        resume_runner = json.loads(args.resume_runner) if args.resume_runner else None
    except json.JSONDecodeError:
        parser.error("resume runner must be a nonempty JSON argv array")
    if resume_runner is not None and (not isinstance(resume_runner, list) or not resume_runner
                                     or not all(isinstance(arg, str) and arg for arg in resume_runner)):
        parser.error("resume runner must be a nonempty JSON argv array")
    if args.operation == "check":
        result = check(trial, args.telemetry, review=args.review)
    elif args.operation == "review-template":
        result = review_template(trial)
    else:
        if args.operation == "run" and not args.runner:
            parser.error("run requires --runner followed by an agent executable and arguments")
        result = prepare(trial, args.case, args.depth, plugin_root=args.plugin_root, plain_agent=args.plain_agent,
                         direct=args.direct)
        if args.operation == "run":
            runner = run_sessions(trial, args.runner, args.timeout, resume_runner=resume_runner, interrupt_after=args.interrupt_after)
            record = json.loads((trial / "trial.json").read_text())
            record["runner"] = runner
            (trial / "trial.json").write_text(json.dumps(record, indent=2) + "\n")
            result = check(trial, args.telemetry, review=args.review)
            result["success"] = result["success"] and runner["returncode"] == 0
            (trial / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0 if result.get("success", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
