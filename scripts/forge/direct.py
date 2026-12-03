"""Direct route: one record carries a small change from a failing check to a reviewed whole change.

It fits a Git target with one owner, about 100 changed lines and no risk domain. Every stage
measures scope against the tree Direct started from; past the criteria, the record converts in
place into a state-first plan whose first section keeps the work done.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
from typing import Any

from . import markdown, mutable_inputs, output, sections, state_first, storage, verification
from .command_args import command

MODE = "direct"
SECTION = "section-01-direct"  # Conversion's name for the work; measurements use it from the start.
LINE_LIMIT = 100
REQUEST = "request.md"
DIFF = "implementation/code_review/whole-change.diff"
CAPTURED = ("red", "baseline", "green", "integration")
RULINGS = ("Whole-change rulings: ", "Not reviewed: ")
SCHEMA_RE = re.compile(r"\bschemas?\b", re.I)
CRITERIA = [
    "Git target: scope is measured against the tree Direct starts from",
    "one owner: no team coordination is configured",
    "the request names no risk term, schema, public interface, risk: tag or REQ ID",
    f"at most {LINE_LIMIT} changed lines and no risk-term path, checked at every stage",
]


def active(planning_dir: Path) -> bool:
    return state_first.record_mode(planning_dir) == MODE


def load(planning_dir: Path) -> dict[str, Any]:
    path = planning_dir / state_first.STATUS
    record = storage.load_json(path) if path.is_file() and not path.is_symlink() else None
    if (not isinstance(record, dict) or record.get("version") != 1 or record.get("mode") != MODE
            or not all(isinstance(record.get(key), str) and record[key] for key in ("request", "target_dir", "base_tree"))
            or not isinstance(record.get("reds"), list) or not isinstance(record.get("scope"), dict)):
        raise ValueError(f'{path} must be a regular file with version 1, mode "direct", request, target_dir, '
                         "base_tree, reds and scope.")
    return record


def _schema(text: str) -> list[str]:
    return sorted({term.lower() for term in SCHEMA_RE.findall(text)})


def entry_reasons(request: str, *, team: bool) -> list[str]:
    """Why a request needs a plan instead: the triggers that give a state-first section standard evidence, or a schema."""
    schema = _schema(state_first.CODE_SPAN_RE.sub(" ", request))
    return [*state_first.triggers({"cells": [request]}, team=team), *(f"risk term: {term}" for term in schema)]


def _git(target: Path, *args: str, index: Path | None = None) -> str:
    env = {**os.environ, "GIT_INDEX_FILE": str(index)} if index else None
    result = subprocess.run(["git", *args], cwd=target, capture_output=True, encoding="utf-8",
                            errors="surrogateescape", env=env, timeout=120)
    if result.returncode:
        raise ValueError(f"git {args[0]} failed: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def _own_files(planning_dir: Path, target: Path) -> list[str]:
    """Pathspecs that leave this record's files out of every diff; Git refuses them in add when ignored."""
    if not planning_dir.is_relative_to(target):
        return []
    return [f":(exclude){(planning_dir / name).relative_to(target).as_posix()}"
            for name in (state_first.STATUS, state_first.NOTES, "implementation")]


def tree(target: Path) -> str:
    """The working tree as a Git tree object, built in a scratch index; the real index, refs and files stay untouched."""
    index = Path(target, _git(target, "rev-parse", "--git-path", "index").strip())
    with tempfile.TemporaryDirectory() as scratch:
        copy = Path(scratch) / "index"
        if index.is_file():
            copy.write_bytes(index.read_bytes())
        _git(target, "add", "--all", "--", ".", index=copy)
        return _git(target, "write-tree", index=copy).strip()


def _diff(planning_dir: Path, target: Path, base: str, current: str, *options: str) -> str:
    try:
        return _git(target, "diff", "--no-renames", "--relative", *options, base, current, "--", ".",
                    *_own_files(planning_dir, target))
    except ValueError as exc:
        raise ValueError(f"Cannot compare with the starting tree {base}; Git may have pruned it ({exc}). "
                         "Convert with --stage convert, or start a new record.") from exc


def scope(planning_dir: Path, target: Path, base: str) -> dict[str, Any]:
    """Lines and paths changed since start; edits that predate Direct and its own record never count."""
    current = tree(target)
    files, lines = [], 0
    for row in filter(None, _diff(planning_dir, target, base, current, "--numstat", "-z").split("\0")):
        added, deleted, path = row.split("\t", 2)
        files.append(path)
        lines += sum(int(value) for value in (added, deleted) if value.isdigit())
    # Word boundaries treat "_" as a letter, so split names like test_auth.py into words first.
    words = {path: re.sub(r"[^A-Za-z0-9]+", " ", path) for path in files}
    risky = [path for path in files if sections.risk_terms(words[path]) or _schema(words[path])]
    return {"lines": lines, "limit": LINE_LIMIT, "files": files, "risky_paths": risky,
            "within": lines <= LINE_LIMIT and not risky, "tree": current}


def _scope_problem(measured: dict[str, Any]) -> str:
    reasons = [f"{measured['lines']} changed lines exceed {LINE_LIMIT}"] if measured["lines"] > LINE_LIMIT else []
    if measured["risky_paths"]:
        reasons.append(f"risk-term paths: {', '.join(measured['risky_paths'])}")
    return (f"The change outgrew Direct ({'; '.join(reasons)}). Convert in place with --stage convert; "
            f"{SECTION} of the new state-first plan keeps this work.")


def _passed(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) and value.get("outcome") == "passed" else None


def _step(value: Any, digest: str) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    shown = {key: value[key] for key in ("command", "outcome", "result", "notes", "at") if key in value}
    return {**shown, "fresh": value.get("tree") == digest}


def _next(planning_dir: Path, record: dict[str, Any], current: dict[str, str]) -> tuple[str, list[str] | None]:
    def direct(stage: str, *extra: str) -> list[str]:
        return command("direct", "--planning-dir", str(planning_dir), "--stage", stage, *extra)

    if not record["scope"].get("within", True):
        return "the change outgrew Direct: convert in place, then finish it as a state-first plan", direct("convert")
    if state_first.final_error(record, current) is None:
        if isinstance(record.get("review"), dict):
            return "complete: integration passed on the current tree and the whole-change review is recorded", None
        return (f"review {DIFF} once in a fresh context, then record the rulings",
                direct("review", "--notes", "Whole-change rulings: <model>: <rulings>"))
    if _passed(record.get("green")):
        return "capture the full suite as integration", direct("integration", "--", "<full suite>", "<argument>")
    proof = record["reds"][-1] if record["reds"] else _passed(record.get("baseline"))
    if proof:
        return "make the change, then rerun the check as green", direct("green", "--", *proof["command"])
    return ("capture a failing check as red, or a passing baseline before editing non-test files",
            direct("red", "--", "<check>", "<argument>"))


def summary(planning_dir: Path, record: dict[str, Any], current: dict[str, str]) -> dict[str, Any]:
    digest = mutable_inputs.digest(current)
    action, argv = _next(planning_dir, record, current)
    steps = {name: _step(value, digest) for name, value in (
        ("red", record["reds"][-1] if record["reds"] else None), ("baseline", record.get("baseline")),
        ("green", record.get("green")), ("integration", record.get("final")), ("review", record.get("review")))}
    return {"mode": MODE, "planning_dir": str(planning_dir),
            "target_dir": str(state_first.target_dir(planning_dir, record)), "request": record["request"],
            "steps": steps, "reds": len(record["reds"]), "scope": record["scope"], "next_action": action,
            "commands": {"status": command("status", "--path", str(planning_dir)), **({"next": argv} if argv else {})}}


def status_payload(planning_dir: Path) -> dict[str, Any]:
    """Everything a resumed session needs, without writing; scope is as the last stage measured it."""
    record = load(planning_dir)
    current = state_first.observe_tree(planning_dir, state_first.target_dir(planning_dir, record))
    return {"success": True, **summary(planning_dir, record, current), "notes": state_first.latest_notes(planning_dir),
            "changed_since_status": state_first.changed_files(planning_dir, current)}


def redirect(planning_dir: Path) -> int:
    return state_first.failure(planning_dir, "direct-route", "This is a Direct record: continue with direct --stage red, "
                               "baseline, green, integration or review (status names the next one), or convert it in "
                               "place with direct --stage convert.")


def postflight_report(planning_dir: Path, phase: str) -> dict[str, Any]:
    """Plan grades the record and its scope; implement adds red-green proof, a fresh integration run and the review."""
    from . import gates

    extras: dict[str, Any] = {"planning_dir": str(planning_dir), "workflow": MODE}
    try:
        record = load(planning_dir)
        target = state_first.target_dir(planning_dir, record)
        measured = scope(planning_dir, target, record["base_tree"])
        current = state_first.observe_tree(planning_dir, target)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        checks = [gates.direct_gate("direct-record", False, {"error": str(exc)})]
        return gates.flight_payload(phase=phase, stage="postflight", mode="strict", gates=checks, extras=extras)
    checks = [gates.direct_gate("direct-record", True, {"request": record["request"]}),
              gates.direct_gate("direct-scope", measured["within"], {
                  **{key: measured[key] for key in ("lines", "limit", "files", "risky_paths")},
                  "message": "Convert in place with direct --stage convert."})]
    if phase == "implement":
        proof = bool(_passed(record.get("green")) and (record["reds"] or _passed(record.get("baseline"))))
        final = state_first.final_error(record, current)
        reviewed = isinstance(record.get("review"), dict)
        checks.extend([
            gates.direct_gate("direct-proof", proof, {"message": "Capture a failing red (or a passing baseline) and then a passing green."}),
            gates.direct_gate("final-verification", final is None, {"error": final, "final": record.get("final")}),
            gates.direct_gate("whole-change-review", reviewed, {"review": record.get("review"),
                              "message": "Record the whole-change rulings after the last integration run."})])
        # Trial and eval readers take completion from the same field as a standard postflight.
        extras["sections_recorded_complete"] = measured["within"] and proof and final is None and reviewed
    return gates.flight_payload(phase=phase, stage="postflight", mode="strict", gates=checks, extras=extras)


def _problem(args: argparse.Namespace, argv: list[str]) -> str | None:
    stage = args.stage
    if args.command_argv and args.command_argv[0] != "--":
        return "Separate the check from the options with --."
    if stage in CAPTURED and not argv:
        return f"{stage} needs its check after --, e.g. direct --planning-dir <dir> --stage {stage} -- python -m pytest tests/test_labels.py"
    if argv and stage not in CAPTURED:
        return f"{stage} takes no check; only {', '.join(CAPTURED)} capture one."
    if stage != "start" and (args.request or args.target_dir):
        return "--request and --target-dir belong to start."
    if stage == "start" and not (args.request or "").strip():
        return "start needs --request with the change, verbatim."
    if stage == "review" and not (args.notes or "").strip().startswith(RULINGS):
        return "review needs --notes 'Whole-change rulings: <model>: <rulings>' or 'Not reviewed: <reason>'."
    if args.allowance_seconds is not None and not argv:
        return "--allowance-seconds applies to a captured check after --."
    return state_first._timeout_problem(args.timeout)


def run(args: argparse.Namespace) -> int:
    planning_dir = storage.resolve_path(args.planning_dir)
    argv = state_first._after_separator(args.command_argv)
    if problem := _problem(args, argv):
        return state_first.failure(planning_dir, "direct-stage", problem)
    if args.stage == "start":
        return _start(args, planning_dir)
    if state_first.active(planning_dir):
        return state_first.redirect(planning_dir)
    if not active(planning_dir):
        return state_first.failure(planning_dir, "direct-record", f"{planning_dir} holds no Direct record; begin with "
                                   "direct --stage start --request '<the change>'.")
    try:
        with verification._verification_lock(planning_dir):
            record = load(planning_dir)
            if args.stage == "convert":
                return _convert(planning_dir, record)
            if args.stage == "review":
                return _review(args, planning_dir, record)
            return _capture(args, planning_dir, record, argv)
    except TimeoutError as exc:
        return state_first.failure(planning_dir, "direct-busy", state_first._busy(exc))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return state_first.failure(planning_dir, "direct-record", str(exc))


def _start(args: argparse.Namespace, planning_dir: Path) -> int:
    from . import team

    request = args.request.strip()
    target = storage.resolve_path(args.target_dir or os.getcwd())
    if existing := state_first._existing_plan(planning_dir):
        return state_first.failure(planning_dir, "direct-existing-plan", f"{planning_dir} already holds {existing}; "
                                   "resume with status, or start Direct in a new planning directory.")
    try:
        _git(target, "rev-parse", "--is-inside-work-tree")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return state_first.failure(planning_dir, "direct-git", f"Direct measures scope with Git, and {target} is not a "
                                   f"Git work tree ({exc}); use Plan instead.")
    if reasons := entry_reasons(request, team=team.configured(target)):
        return state_first.failure(planning_dir, "direct-criteria", f"Direct does not fit: {'; '.join(reasons)}. "
                                   "Use Plan: state-first lean or a standard plan.", reasons=reasons)
    stored_target = (Path(os.path.relpath(target, planning_dir)).as_posix() if planning_dir.is_relative_to(target)
                     else str(target))
    try:
        planning_dir.mkdir(parents=True, exist_ok=True)
        with verification._verification_lock(planning_dir):
            record = {"version": 1, "mode": MODE, "request": request, "target_dir": stored_target,
                      "base_tree": tree(target), "created_at": storage.now_iso(), "reds": [],
                      "scope": {"lines": 0, "limit": LINE_LIMIT, "files": [], "risky_paths": [], "within": True}}
            current = state_first.observe_tree(planning_dir, target)
            state_first.write_status(planning_dir, record, current)
            state_first.append_note(planning_dir, MODE, "start", request)
    except TimeoutError as exc:
        return state_first.failure(planning_dir, "direct-busy", state_first._busy(exc))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return state_first.failure(planning_dir, "direct-start", str(exc))
    return output.print_json({"success": True, "criteria": CRITERIA, **summary(planning_dir, record, current)})


def _gate(stage: str, record: dict[str, Any], measured: dict[str, Any], argv: list[str], digest: str) -> str | None:
    """Why this stage cannot run yet; None when it may capture."""
    if stage == "baseline":
        edited = [path for path in measured["files"] if not markdown.is_test_path(path)]
        return (f"Non-test files changed since start ({', '.join(edited)}); a baseline must pass on the original "
                "source. Capture a failing red instead.") if edited else None
    if stage == "green":
        baseline = _passed(record.get("baseline"))
        if baseline and argv == baseline["command"]:
            return None
        if record["reds"]:
            return None if record["reds"][-1]["tree"] != digest else "Nothing changed since the red check; make the change first."
        if baseline:
            return f"Green reruns the baseline check: -- {shlex.join(baseline['command'])}"
        return "Capture a failing red first, or a passing baseline before editing non-test files."
    if stage == "integration" and not _passed(record.get("green")):
        return "Integration follows a passing green; capture it first."
    return None


def _capture(args: argparse.Namespace, planning_dir: Path, record: dict[str, Any], argv: list[str]) -> int:
    stage = args.stage
    target = state_first.target_dir(planning_dir, record)
    measured = scope(planning_dir, target, record["base_tree"])
    record["scope"] = {key: value for key, value in measured.items() if key != "tree"}
    current = state_first.observe_tree(planning_dir, target)
    if not measured["within"]:
        state_first.write_status(planning_dir, record, current)
        return state_first.failure(planning_dir, "direct-scope", _scope_problem(measured), scope=record["scope"],
                                   commands={"next": _next(planning_dir, record, current)[1]})
    if problem := _gate(stage, record, measured, argv, mutable_inputs.digest(current)):
        return state_first.failure(planning_dir, f"direct-{stage}", problem)
    key = "final" if stage == "integration" else stage
    # Every Direct record holds run IDs, so no legacy measurement needs keeping.
    check, tails, after = state_first.capture(planning_dir, target, argv, args.timeout, args.allowance_seconds,
                                              before=current, section=None if stage == "integration" else SECTION,
                                              previous={})
    if stage == "red":
        if check["outcome"] != "failed" or check.get("error"):
            detail = f" ({check['error']})" if check.get("error") else ""
            return state_first.failure(planning_dir, "direct-red", f"A red check must fail before the change; it "
                                       f"{check['outcome']}{detail}.", check=check, **tails)
        record["reds"].append(check)
    else:
        record[key] = check
    payload: dict[str, Any] = {}
    if stage == "integration":
        record.pop("review", None)  # Rulings must follow the latest integration run.
        if check["outcome"] == "passed":
            diff = planning_dir / DIFF
            verification._check_managed_path(planning_dir, diff, single_link=True)
            storage.write_bytes(diff, _diff(planning_dir, target, record["base_tree"], measured["tree"]).encode(
                "utf-8", "surrogateescape"))
            payload["diff"] = str(diff)
    state_first.write_status(planning_dir, record, after)
    note = f"{check['outcome']}: {shlex.join(argv)}" + (f" -> {check['result']}" if check["result"] else "")
    state_first.append_note(planning_dir, MODE, stage, f"{note}\n\n{args.notes.strip()}" if args.notes else note)
    overview = summary(planning_dir, record, after)
    payload.update(stage=stage, check=check, **tails, **{key: overview[key] for key in ("scope", "next_action", "commands")})
    if stage != "red" and check["outcome"] != "passed":
        return state_first.failure(planning_dir, "direct-check", f"The {stage} check {check['outcome']}; fix and rerun it.",
                                   **payload)
    return output.print_json({"success": True, "mode": MODE, **payload})


def _review(args: argparse.Namespace, planning_dir: Path, record: dict[str, Any]) -> int:
    target = state_first.target_dir(planning_dir, record)
    current = state_first.observe_tree(planning_dir, target)
    if error := state_first.final_error(record, current):
        return state_first.failure(planning_dir, "direct-review", f"{error} The rulings follow integration on the "
                                   "current tree.")
    notes = args.notes.strip()
    record["review"] = {"notes": notes, "at": storage.now_iso(), "tree": mutable_inputs.digest(current)}
    state_first.write_status(planning_dir, record, current)
    state_first.append_note(planning_dir, MODE, "review", notes)
    report = postflight_report(planning_dir, "implement")
    return output.print_json({"success": report["success"], **summary(planning_dir, record, current), "postflight": report},
                             0 if report["success"] else 1)


def _convert(planning_dir: Path, record: dict[str, Any]) -> int:
    """Rewrite the record in place as a state-first plan; section 1 keeps the work done."""
    taken = [name for name in (state_first.PLAN, REQUEST) if (planning_dir / name).exists() or (planning_dir / name).is_symlink()]
    if taken:
        return state_first.failure(planning_dir, "direct-convert", f"{', '.join(taken)} already exists in {planning_dir}; "
                                   "move it aside, then convert.")
    target = state_first.target_dir(planning_dir, record)
    files = scope(planning_dir, target, record["base_tree"])["files"]
    green, red, baseline = _passed(record.get("green")), (record["reds"] or [None])[-1], _passed(record.get("baseline"))
    check = green or red or baseline
    done_when = f"`{shlex.join(check['command'])}` passes" if check else "TODO: the targeted check that proves it"
    rows = [f"| {SECTION} | {', '.join(files)} | {done_when} |"] if files else []
    todo = f"section-{len(rows) + 1:02d}-todo"
    goal = " ".join(record["request"].split())
    plan = (f"# Plan: {goal[:80]}\n\nConverted from Direct when it outgrew its scope. Replace every TODO, then rerun "
            "plan-setup --state-first.\n\n"
            f"## Goal\n{goal}\n\n## Acceptance\n" + (f"- {done_when}.\n" if check else "")
            + "- TODO: what the grown change must also deliver.\n\n"
            "## Sections\n| Section | Files | Done when |\n|---|---|---|\n" + "".join(f"{row}\n" for row in rows)
            + f"| {todo} | TODO | TODO: the targeted check that proves it |\n")
    stage = "done" if green else "red" if red else "baseline" if baseline else "started"
    entry: dict[str, Any] = {"state": "done" if green else "active", "stage": stage,
                             "host": state_first.host(), "updated_at": storage.now_iso(), "files": files,
                             # Files Direct already changed count as edited, so no later baseline certifies them.
                             "origin": {path: "" for path in files if not markdown.is_test_path(path)}}
    if red:
        entry["red"] = {"command": shlex.join(red["command"]), "result": red["result"], "at": red["at"]}
    if isinstance(record.get("baseline"), dict):
        entry["baseline"] = record["baseline"]
    if isinstance(record.get("green"), dict):
        entry["check"] = record["green"]
    if green:
        entry["completed_at"] = green["at"]
    status = {"version": 1, "mode": "state-first", "spec": REQUEST, "target_dir": record["target_dir"],
              "created_at": record["created_at"], "converted_from": MODE,
              "sections": {SECTION: entry} if files else {},
              **({"final": record["final"]} if isinstance(record.get("final"), dict) else {})}
    with (planning_dir / REQUEST).open("x", encoding="utf-8") as handle:
        handle.write(f"# Direct request\n\n{record['request']}\n")
    with (planning_dir / state_first.PLAN).open("x", encoding="utf-8") as handle:
        handle.write(plan)
    state_first.write_status(planning_dir, status)
    state_first.append_note(planning_dir, "plan", "convert", f"Converted from Direct ({len(files)} changed files). "
                            f"{SECTION if files else 'No section'} keeps the work done; replace TODO in {state_first.PLAN}, "
                            "then rerun plan-setup --state-first.")
    return output.print_json({"success": True, "mode": "state-first", "converted_from": MODE, "planning_dir": str(planning_dir),
                              "next_action": f"replace TODO in {state_first.PLAN}, then rerun plan-setup --state-first",
                              "commands": {"plan_setup": command("plan-setup", "--file", str(planning_dir / REQUEST),
                                                                 "--state-first", "--target-dir", str(target)),
                                           "status": command("status", "--path", str(planning_dir))}})
