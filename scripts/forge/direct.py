"""Direct route: one record carries a small change from a failing check to a reviewed whole change.

It fits a Git target with one owner, about 100 changed lines and no risk domain. Every stage
measures scope against the tree Direct started from; past the criteria, the record converts in
place into a state-first plan whose first section keeps the work done.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
import os
from pathlib import Path
import re
import shlex
import subprocess
from typing import Any

from . import diffs, integrity, markdown, mutable_inputs, output, sections, state_first, storage, verification
from .command_args import command

MODE = "direct"
SECTION = "section-01-direct"  # Conversion's name for the work; measurements use it from the start.
LINE_LIMIT = 100
REQUEST = "request.md"
DIFF = "implementation/code_review/whole-change.diff"
ARCHIVE = "implementation/direct-record.json"
CAPTURED = ("red", "baseline", "green", "integration")
RULINGS = ("Whole-change rulings: ", "Not reviewed: ")
UNRUNNABLE = (126, 127)  # POSIX shells, and Forge when a command cannot spawn, report a check that never ran.
# Beyond state-first's triggers, Direct refuses these contract words.
CONTRACT_RE = re.compile(r"\b(?:schemas?|public\s+contracts?)\b", re.I)
OID_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")  # SHA-1 or SHA-256 object names
CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
CRITERIA = [
    "Git work tree: scope is measured against the tree Direct starts from",
    "one owner: no team coordination is configured",
    ("the request names no risk term, schema, public contract or interface, risk: tag or REQ ID; camelCase names "
     "count word by word"),
    f"at most {LINE_LIMIT} changed lines, no risk-term path and no binary change, checked at every stage",
]


def active(planning_dir: Path) -> bool:
    return state_first.record_mode(planning_dir) == MODE


def _captured(value: Any) -> bool:
    """A check as Direct captured it: its argv, outcome, last output line, time and tree."""
    return (isinstance(value, dict) and isinstance(value.get("command"), list)
            and all(isinstance(part, str) for part in value["command"])
            and all(isinstance(value.get(key), str) for key in ("outcome", "result", "at", "tree")))


def load(planning_dir: Path) -> dict[str, Any]:
    path = planning_dir / state_first.STATUS
    record = storage.load_json(path) if path.is_file() and not path.is_symlink() else None
    if (not isinstance(record, dict) or record.get("version") != 1 or record.get("mode") != MODE
            or not all(isinstance(record.get(key), str) and record[key]
                       for key in ("request", "target_dir", "base_tree", "created_at"))
            or not OID_RE.fullmatch(record["base_tree"])  # It reaches git diff's argv.
            or not isinstance(record.get("scope"), dict) or not isinstance(record.get("reds"), list)
            or not all(_captured(red) and isinstance(red.get("tree_after"), str)
                       and isinstance(red.get("proven", False), bool) for red in record["reds"])
            or not all(_captured(record[key]) for key in ("baseline", "green", "final") if key in record)
            or not isinstance(record.get("review", {}), dict)):
        raise ValueError(f'{path} must be a regular file with version 1, mode "direct", request, target_dir, a Git '
                         "object name as base_tree, created_at, reds and scope, whose checks keep the fields Direct "
                         "captured.")
    return record


def _contract_terms(text: str) -> list[str]:
    return sorted({" ".join(term.lower().split()) for term in CONTRACT_RE.findall(text)})


def entry_reasons(request: str, *, team: bool) -> list[str]:
    """Why a request needs a plan instead: the triggers that give a state-first section standard evidence, or a schema.

    CamelCase names count word by word, so PaymentService names a payment.
    """
    text = CAMEL_RE.sub(" ", request)
    terms = _contract_terms(state_first.CODE_SPAN_RE.sub(" ", text))
    return [*state_first.triggers({"cells": [text]}, team=team), *(f"risk term: {term}" for term in terms)]


def _path_risks(path: str) -> list[str]:
    """Risk words a path names; separators and camelCase humps split words, since "_" joins them at word boundaries."""
    words = CAMEL_RE.sub(" ", re.sub(r"[^A-Za-z0-9]+", " ", path))
    return sorted({*sections.risk_terms(words), *_contract_terms(words)})


def _git(target: Path, *args: str, env: dict[str, str] | None = None, codes: tuple[int, ...] = (0,),
         stdin: str | None = None) -> str:
    result = subprocess.run(["git", *args], cwd=target, input=stdin, capture_output=True, encoding="utf-8",
                            errors="surrogateescape", env=env, timeout=120)
    if result.returncode not in codes:
        raise ValueError(f"git {args[0]} failed: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def _own_files(planning_dir: Path, target: Path) -> list[str]:
    """Pathspecs that keep this record's bookkeeping, and the lock held while it runs, out of Git's reads and diffs.

    Git never reads an ignored path but refuses one even as an exclusion, so only the others are named.
    """
    if not planning_dir.is_relative_to(target):
        return []
    paths = [(planning_dir / name).relative_to(target).as_posix() for name in state_first.BOOKKEEPING]
    ignored = _git(target, "check-ignore", "--stdin", "-z", codes=(0, 1),
                   stdin="".join(f"{path}\0" for path in paths)).split("\0")
    return [f":(exclude){path}" for path in paths if path not in ignored]


def tree(planning_dir: Path, target: Path) -> str:
    """The working tree without this record's own files, as a Git tree object built in a scratch index that reads
    the files Git would skip; the real index, refs and files stay untouched. Hidden tests or config are refused."""
    if hidden := integrity.hidden_checks(target):
        raise ValueError("Git skips reading test or config files, so Direct cannot measure them; first run: "
                         + "; ".join(command for *_, command in hidden))
    with diffs.revealed_index(target) as env:
        _git(target, "add", "--all", "--", ".", *_own_files(planning_dir, target), env=env)
        return _git(target, "write-tree", env=env).strip()


def _diff(planning_dir: Path, target: Path, base: str, current: str, *options: str) -> str:
    try:
        return _git(target, "diff", "--no-renames", "--relative", "--no-ext-diff", "--no-color", "--no-textconv",
                    "--src-prefix=a/", "--dst-prefix=b/", *options, base, current, "--", ".",
                    *_own_files(planning_dir, target))
    except ValueError as exc:
        raise ValueError(f"Cannot compare with the starting tree {base}; Git may have pruned it ({exc}). "
                         "Convert with --stage convert, or start a new record.") from exc


def scope(planning_dir: Path, target: Path, base: str) -> dict[str, Any]:
    """Lines and paths changed since start; edits that predate Direct and its own record never count.

    Git counts no lines in a binary change and the saved diff cannot show one to the review, so it outgrows Direct.
    """
    current = tree(planning_dir, target)
    files, binary, lines = [], [], 0
    for row in filter(None, _diff(planning_dir, target, base, current, "--numstat", "-z").split("\0")):
        added, deleted, path = row.split("\t", 2)
        files.append(path)
        if "-" in (added, deleted):  # numstat's mark for a binary change
            binary.append(path)
        else:
            lines += int(added) + int(deleted)
    risky = [path for path in files if _path_risks(path)]
    return {"lines": lines, "limit": LINE_LIMIT, "files": files, "risky_paths": risky, "binary_paths": binary,
            "within": lines <= LINE_LIMIT and not risky and not binary, "tree": current}


def _scope_problem(measured: dict[str, Any]) -> str:
    reasons = [f"{measured['lines']} changed lines exceed {LINE_LIMIT}"] if measured["lines"] > LINE_LIMIT else []
    if measured["risky_paths"]:
        reasons.append(f"risk-term paths: {', '.join(measured['risky_paths'])}")
    if measured["binary_paths"]:
        reasons.append(f"binary paths, whose lines Git cannot count or show: {', '.join(measured['binary_paths'])}")
    return (f"The change outgrew Direct ({'; '.join(reasons)}). Convert in place with --stage convert; "
            f"{SECTION} of the new state-first plan keeps this work.")


def _passed(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) and value.get("outcome") == "passed" else None


def _step(value: Any, digest: str) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    shown = {key: value[key] for key in ("command", "outcome", "result", "notes", "at") if key in value}
    return {**shown, "fresh": value.get("tree") == digest}


def _pending(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Reds no passing green has rerun yet."""
    return [red for red in record["reds"] if not red.get("proven")]


def _source(record: dict[str, Any]) -> dict[str, Any] | None:
    """The check green reruns next: the latest pending red, else the latest red, else a passing baseline."""
    reds = _pending(record) or record["reds"]
    return reds[-1] if reds else _passed(record.get("baseline"))


def _proven(record: dict[str, Any], files: list[str]) -> bool:
    """On a change since start, a passing green reran every red, or the baseline when no red ran."""
    green, baseline = _passed(record.get("green")), _passed(record.get("baseline"))
    if not (green and files):
        return False
    return not _pending(record) if record["reds"] else bool(baseline and green["command"] == baseline["command"])


def _next(planning_dir: Path, record: dict[str, Any], current: dict[str, str]) -> tuple[str, list[str] | None]:
    def direct(stage: str, *extra: str) -> list[str]:
        return command("direct", "--planning-dir", str(planning_dir), "--stage", stage, *extra)

    if not record["scope"].get("within", True):
        return (("the change outgrew Direct: convert in place, or undo the growth and rerun the stage, which "
                 "measures scope again"), direct("convert"))
    if not _proven(record, record["scope"].get("files", [])):
        if source := _source(record):
            return "make the change, then rerun the check as green", direct("green", "--", *source["command"])
        return ("capture a failing check as red, or a passing baseline before editing non-test files",
                direct("red", "--", "<check>", "<argument>"))
    if state_first.final_error(planning_dir, record, current) is not None:
        return "capture the full suite as integration", direct("integration", "--", "<full suite>", "<argument>")
    if not isinstance(record.get("review"), dict):
        return (f"review {DIFF} once in a fresh context, then record the rulings",
                direct("review", "--notes", "Whole-change rulings: <model>: <rulings>"))
    return "complete: integration passed on the current tree and the whole-change review is recorded", None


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
                  **{key: measured[key] for key in ("lines", "limit", "files", "risky_paths", "binary_paths")},
                  "message": "Convert in place with direct --stage convert."})]
    if phase == "implement":
        proof = _proven(record, measured["files"])
        final = state_first.final_error(planning_dir, record, current)
        reviewed = isinstance(record.get("review"), dict)
        checks.extend([
            gates.direct_gate("direct-proof", proof, {"message": "Capture a failing red (or a passing baseline), make the "
                              "change, then rerun each as a passing green."}),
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
    if args.notes and stage in ("start", "convert"):
        return f"--notes belongs to the stages that record it: {', '.join((*CAPTURED, 'review'))}."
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
            outcome = (_convert(planning_dir, record) if args.stage == "convert"
                       else _review(args, planning_dir, record) if args.stage == "review"
                       else _capture(args, planning_dir, record, argv))
        # A passing review's usage lines read transcripts once the lock is released.
        return outcome() if callable(outcome) else outcome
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
        inside = _git(target, "rev-parse", "--is-inside-work-tree").strip()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        inside = str(exc)
    if inside != "true":  # Git answers "false" inside .git or a bare repository.
        return state_first.failure(planning_dir, "direct-git", f"Direct measures scope with Git, and {target} is not "
                                   f"inside a Git work tree ({inside}); use Plan instead.")
    if reasons := entry_reasons(request, team=team.configured(target)):
        return state_first.failure(planning_dir, "direct-criteria", f"Direct does not fit: {'; '.join(reasons)}. "
                                   "Use Plan: state-first lean or a standard plan.", reasons=reasons)
    try:
        planning_dir.mkdir(parents=True, exist_ok=True)
        with verification._verification_lock(planning_dir):
            record = {"version": 1, "mode": MODE, "request": request,
                      "target_dir": state_first.stored_target(planning_dir, target),
                      "base_tree": tree(planning_dir, target), "created_at": storage.now_iso(), "reds": [],
                      "scope": {"lines": 0, "limit": LINE_LIMIT, "files": [], "risky_paths": [], "binary_paths": [],
                                "within": True}}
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
        source = _source(record)
        if not source:
            return "Capture a failing red first, or a passing baseline before editing non-test files."
        reds = [red for red in record["reds"] if red["command"] == argv]
        reruns = bool(reds) if record["reds"] else argv == source["command"]
        if not reruns:
            return (f"Green reruns {'a red' if record['reds'] else 'the baseline'} check; next: -- "
                    f"{shlex.join(source['command'])}")
        if not measured["files"]:
            return "Nothing changed since start; make the change first."
        if reds and all(red["tree_after"] == digest for red in reds):
            return "Nothing changed since the red check ran; make the change first."
        return None
    if stage == "integration" and not _proven(record, measured["files"]):
        return ("Integration follows a passing green for every red, or for the baseline, on a change since start; "
                "capture it first.")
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
        unrunnable = check["exit_code"] in UNRUNNABLE
        if check["outcome"] != "failed" or check.get("error") or unrunnable:
            detail = check.get("error") or (f"exit {check['exit_code']}: the command could not run" if unrunnable else "")
            suffix = f" ({detail})" if detail else ""
            return state_first.failure(planning_dir, "direct-red", f"A red check must fail before the change; it "
                                       f"{check['outcome']}{suffix}.", check=check, **tails)
        check["tree_after"] = mutable_inputs.digest(after)  # Green needs a change beyond what the red run wrote.
        record["reds"].append(check)
        record.pop("green", None)  # Proof waits for a green after this red.
    else:
        record[key] = check
        if stage == "green" and check["outcome"] == "passed":
            for red in record["reds"]:
                if red["command"] == argv and red["tree_after"] != check["tree"]:
                    red["proven"] = True  # Rerun on a change since that red ran.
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


def _review(args: argparse.Namespace, planning_dir: Path, record: dict[str, Any]) -> int | Callable[[], int]:
    target = state_first.target_dir(planning_dir, record)
    current = state_first.observe_tree(planning_dir, target)
    if error := state_first.final_error(planning_dir, record, current):
        return state_first.failure(planning_dir, "direct-review", f"{error} The rulings follow integration on the "
                                   "current tree.")
    notes = args.notes.strip()
    record["review"] = {"notes": notes, "at": storage.now_iso(), "tree": mutable_inputs.digest(current)}
    state_first.write_status(planning_dir, record, current)
    state_first.append_note(planning_dir, MODE, "review", notes)
    report = postflight_report(planning_dir, "implement")
    payload = {"success": report["success"], **summary(planning_dir, record, current), "postflight": report}
    if not report["success"]:
        return output.print_json(payload, 1)

    def show() -> int:
        from .status import with_usage

        return output.print_json(with_usage(payload, planning_dir, link=True), 0)

    return show


def _convert(planning_dir: Path, record: dict[str, Any]) -> int:
    """Rewrite the record in place as a state-first plan; section 1 keeps the work done and the record is archived."""
    taken = [name for name in (state_first.PLAN, REQUEST) if (planning_dir / name).exists() or (planning_dir / name).is_symlink()]
    if taken:
        return state_first.failure(planning_dir, "direct-convert", f"{', '.join(taken)} already exists in {planning_dir}; "
                                   "move it aside, then convert.")
    target = state_first.target_dir(planning_dir, record)
    current = state_first.observe_tree(planning_dir, target)
    warning = None
    try:
        files = scope(planning_dir, target, record["base_tree"])["files"]
    except ValueError as exc:
        files = list(record["scope"].get("files", []))
        warning = f"Git could not measure scope ({exc}); the files are those the last stage measured."
    green, red, baseline = _passed(record.get("green")), (record["reds"] or [None])[-1], _passed(record.get("baseline"))
    # Done only when green proved the change and nothing changed after it.
    done = bool(green and _proven(record, files) and green["tree"] == mutable_inputs.digest(current))
    check = green or red or baseline
    done_when = f"`{shlex.join(check['command'])}` passes" if check else state_first.TODO_CHECK
    risks = sorted({term for path in files for term in _path_risks(path)})
    tag = f"; risk: {' and '.join(risks)} paths" if risks else ""  # State-first then asks for standard evidence.
    rows = [f"| {SECTION} | {', '.join(files)} | {done_when}{tag} |"] if files else []
    todo = f"section-{len(rows) + 1:02d}-todo"
    goal = " ".join(record["request"].split())
    plan = (f"# Plan: {goal[:80]}\n\nConverted from Direct when it outgrew its scope. Replace every TODO, then rerun "
            "plan-setup --state-first.\n\n"
            f"## Goal\n{goal}\n\n## Acceptance\n" + (f"- {done_when}.\n" if check else "")
            + "- TODO: what the grown change must also deliver.\n\n"
            + state_first.SECTIONS_TABLE + "".join(f"{row}\n" for row in rows)
            + f"| {todo} | TODO | {state_first.TODO_CHECK} |\n")
    stage = "done" if done else "red" if red else "baseline" if baseline else "started"
    entry: dict[str, Any] = {"state": "done" if done else "active", "stage": stage,
                             "host": state_first.host(), "updated_at": storage.now_iso(), "files": files,
                             # Files Direct already changed count as edited, so no later baseline certifies them.
                             "origin": {path: "" for path in files if not markdown.is_test_path(path)}}
    if red:
        entry["red"] = {"command": shlex.join(red["command"]), "result": red["result"], "at": red["at"]}
    if isinstance(record.get("baseline"), dict):
        entry["baseline"] = record["baseline"]
    if isinstance(record.get("green"), dict):
        entry["check"] = record["green"]
    if done:
        entry["completed_at"] = green["at"]
    status = {"version": 1, "mode": "state-first", "spec": REQUEST, "target_dir": record["target_dir"],
              "created_at": record["created_at"], "converted_from": MODE,
              "sections": {SECTION: entry} if files else {},
              **({"final": record["final"]} if isinstance(record.get("final"), dict) else {})}
    created: list[Path] = []
    try:
        for name, text in ((REQUEST, f"# Direct request\n\n{record['request']}\n"), (state_first.PLAN, plan)):
            with (planning_dir / name).open("x", encoding="utf-8") as handle:
                created.append(planning_dir / name)
                handle.write(text)
        archive = planning_dir / ARCHIVE
        verification._check_managed_path(planning_dir, archive, single_link=True)
        storage.write_json(archive, record)
        state_first.write_status(planning_dir, status)
    except BaseException:
        if active(planning_dir):  # Still Direct: remove the drafts so convert can run again.
            for path in created:
                path.unlink(missing_ok=True)
        raise
    state_first.append_note(planning_dir, "plan", "convert",
                            f"Converted from Direct ({output.plural(len(files), 'changed file')}). "
                            f"{SECTION if files else 'No section'} keeps the work done; the Direct record is in "
                            f"{ARCHIVE}. Replace TODO in {state_first.PLAN}, then rerun plan-setup --state-first."
                            + (f" {warning}" if warning else ""))
    return output.print_json({"success": True, "mode": "state-first", "converted_from": MODE, "planning_dir": str(planning_dir),
                              "next_action": f"replace TODO in {state_first.PLAN}, then rerun plan-setup --state-first",
                              **({"warning": warning} if warning else {}),
                              "commands": {"plan_setup": command("plan-setup", "--file", str(planning_dir / REQUEST),
                                                                 "--state-first", "--target-dir", str(target)),
                                           "status": command("status", "--path", str(planning_dir))}})
