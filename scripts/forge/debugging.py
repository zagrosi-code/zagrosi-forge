"""Debug records: a captured failing reproduction, falsifiable hypotheses, append-only evidence and fix gates."""

from __future__ import annotations

from pathlib import Path
import subprocess
from typing import Any

from . import mutable_inputs, output, storage, verification

PREFIX = {"symptom": "S", "hypothesis": "H", "evidence": "E", "cause": "C", "fix": "F", "escalation": "X", "lesson": "L"}
# Options that qualify one entry kind; any other kind refuses them.
OPTIONS = {"falsifier": "hypothesis", "rank": "hypothesis", "about": "evidence", "verdict": "evidence",
           "cites": "cause", "failed": "fix", "route": "escalation", "applies_when": "lesson"}
ESCALATE_AFTER = 3
RUN_KEYS = {"command", "exit_code", "outcome"}


def record_path(planning_dir: Path) -> Path:
    return planning_dir / "implementation" / "debug.json"


def _flag(name: str) -> str:
    return "--" + name.replace("_", "-")


def _text(value: str, flag: str) -> str:
    text = value.strip()
    if not text:
        raise ValueError(f"{flag} is blank; describe it in your own words.")
    return text


def _entry(args) -> tuple[dict[str, Any], list[str]]:
    """Validate the requested entry's own fields; the record's rules come later."""
    kind = next(name for name in PREFIX if getattr(args, name) is not None)
    for name, owner in OPTIONS.items():
        value = getattr(args, name)
        if owner != kind and value is not None and value is not False and value != []:
            raise ValueError(f"{_flag(name)} applies only to --{owner}.")
    command = args.command_argv[1:] if args.command_argv[:1] == ["--"] else args.command_argv
    if command and args.command_argv[:1] != ["--"]:
        raise ValueError("Separate the command with --.")
    if command and kind not in {"symptom", "evidence", "fix"}:
        raise ValueError("A command after -- applies only to --symptom, --evidence and --fix.")
    if command and not 0 < args.timeout <= 86400:
        raise ValueError("--timeout must be positive and at most 86400 seconds.")
    entry: dict[str, Any] = {"kind": kind, "text": _text(getattr(args, kind), f"--{kind}")}
    if kind == "symptom" and not command:
        raise ValueError("A symptom needs its failing command after --.")
    if kind == "hypothesis":
        if args.falsifier is None:
            raise ValueError("--hypothesis needs --falsifier: an observation that would rule it out.")
        if args.rank is not None and args.rank < 1:
            raise ValueError("--rank must be 1 or more; 1 is the most likely.")
        entry.update(falsifier=_text(args.falsifier, "--falsifier"), rank=args.rank)
    if kind == "evidence" and (args.about is None) != (args.verdict is None):
        raise ValueError("Use --about and --verdict together, or neither for a plain observation.")
    if kind == "evidence" and args.about is not None:
        entry.update(about=args.about.strip(), verdict=args.verdict)
    if kind == "cause":
        if not args.cites:
            raise ValueError("--cause needs --cites with the evidence that shows it, such as E2.")
        entry["cites"] = list(dict.fromkeys(item.strip() for item in args.cites))
    if kind == "fix" and bool(command) == args.failed:
        raise ValueError("Give the fix either its check after -- or --failed for an uncaptured failure, not both.")
    if kind == "escalation":
        if args.route is None:
            raise ValueError("--escalation needs --route design, model or user.")
        entry["route"] = args.route
    if kind == "lesson":
        if args.applies_when is None:
            raise ValueError("--lesson needs --applies-when: the code or situation it applies to.")
        entry["applies_when"] = _text(args.applies_when, "--applies-when")
    return entry, command


def _load(path: Path) -> list[dict[str, Any]]:
    return _entries(storage.load_json(path), path) if path.exists() else []


def _entries(record: Any, path: Path) -> list[dict[str, Any]]:
    """Check the digest chain and its head, so an edited, reordered or removed entry is never read as valid."""
    entries = record.get("entries") if isinstance(record, dict) and record.get("version") == 1 else None
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise ValueError(f"{path} is not a version 1 debug record.")
    restore = "restore the record, or debug in another planning directory."
    previous = None
    for entry in entries:
        body = {key: value for key, value in entry.items() if key != "digest"}
        if entry.get("digest") != mutable_inputs.digest(body) or not _well_formed(entry):
            raise ValueError(f"Debug record entry {entry.get('id', '?')} changed outside debug-record; {restore}")
        if entry.get("previous") != previous or (previous is None and entry["kind"] != "symptom"):
            raise ValueError(f"An entry before {entry.get('id', '?')} is missing or out of order; {restore}")
        previous = entry["digest"]
    if record.get("head") != previous:
        raise ValueError(f"The latest debug record entries are missing; {restore}")
    return entries


def _well_formed(entry: dict[str, Any]) -> bool:
    """The fields this module reads, so a re-hashed but malformed entry is refused like an edited one."""
    kind = entry.get("kind")
    runs = [entry[key] for key in ("run", "reproduction") if key in entry]
    return (kind in PREFIX and isinstance(entry.get("id"), str) and entry["id"][:1] == PREFIX[kind]
            and entry["id"][1:].isdigit()
            and all(isinstance(run, dict) and RUN_KEYS <= run.keys() and isinstance(run["command"], list) for run in runs)
            and (kind != "symptom" or "run" in entry)
            and (kind != "hypothesis" or type(entry.get("rank")) is int)
            and (kind != "evidence" or "about" not in entry
                 or isinstance(entry["about"], str) and isinstance(entry.get("verdict"), str))
            and (kind != "fix" or entry.get("outcome") in {"passed", "failed"}))


def _case(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The latest case: its symptom and everything recorded after it."""
    starts = [index for index, entry in enumerate(entries) if entry["kind"] == "symptom"]
    return entries[starts[-1]:] if starts else []


def _failed_fixes(case: list[dict[str, Any]]) -> int:
    escalations = [index for index, entry in enumerate(case) if entry["kind"] == "escalation"]
    since = case[escalations[-1] + 1:] if escalations else case
    return sum(entry["kind"] == "fix" and entry["outcome"] == "failed" for entry in since)


def _state(case: list[dict[str, Any]]) -> str:
    fixes = [entry for entry in case if entry["kind"] == "fix"]
    # A later failed fix, such as one that broke a wider check, reopens the case.
    if fixes and fixes[-1]["outcome"] == "passed":
        return "resolved"
    if (case[-1]["kind"], case[-1].get("route")) == ("escalation", "user"):
        return "awaiting_user"
    if _failed_fixes(case) >= ESCALATE_AFTER:
        return "escalate"
    return "fixing" if any(entry["kind"] == "cause" for entry in case) else "investigating"


def _admit(entries: list[dict[str, Any]], entry: dict[str, Any]) -> None:
    """Refuse an entry the record's rules do not allow next."""
    case = _case(entries)
    kind = entry["kind"]
    state = _state(case) if case else None
    if kind == "symptom":
        # A symptom with nothing recorded against it may be corrected; after that only the user redefines it.
        if len(case) > 1 and state not in {"resolved", "awaiting_user"}:
            raise ValueError(f"Case {case[0]['id']} is under investigation, so its symptom cannot change; resolve it, "
                             "or record --escalation with --route user and let the user redefine it.")
        return
    if not case:
        raise ValueError("Record the symptom first: --symptom with its failing command after --.")
    if state == "resolved" and kind not in {"lesson", "fix"}:
        raise ValueError(f"Case {case[0]['id']} is resolved; record a --lesson, a --fix with --failed "
                         "if it broke a wider check, or a new --symptom.")
    kinds = {item["id"]: item["kind"] for item in case}
    if kind == "evidence" and "about" in entry and kinds.get(entry["about"]) != "hypothesis":
        raise ValueError(f"{entry['about']} is not a hypothesis in case {case[0]['id']}.")
    for cited in entry.get("cites", []):
        if kinds.get(cited) != "evidence":
            raise ValueError(f"{cited} is not evidence in case {case[0]['id']}.")
    if kind in {"fix", "lesson"} and "cause" not in kinds.values():
        raise ValueError("State the root cause with --cause, citing its evidence, before any fix or lesson.")
    if kind == "fix" and state == "escalate":
        raise ValueError(f"{ESCALATE_AFTER} fixes failed since the last escalation. Stop: question the design, use "
                         "a stronger model or ask the user, and record --escalation with its --route first.")


def _append(record: dict[str, Any], entry: dict[str, Any], path: Path) -> None:
    entries = _entries(record, path)
    _admit(entries, entry)
    if entry["kind"] == "hypothesis" and entry["rank"] is None:
        entry["rank"] = 1 + max((item["rank"] for item in _case(entries) if item["kind"] == "hypothesis"), default=0)
    entry["id"] = PREFIX[entry["kind"]] + str(1 + sum(item["kind"] == entry["kind"] for item in entries))
    entry.update(recorded_at=storage.now_iso(), previous=entries[-1]["digest"] if entries else None)
    entry["digest"] = mutable_inputs.digest(entry)
    entries.append(entry)
    record["head"] = entry["digest"]


def _capture(command: list[str], target: Path, timeout: float) -> dict[str, Any]:
    if not target.is_dir():
        raise ValueError(f"Target directory not found: {target}")
    result = verification._capture(command, target, timeout)
    # execute counts output for every process it starts, so a command that never started has no count.
    if "stdout_bytes" not in result:
        raise ValueError(f"Could not start {command[0]}: {result['stderr_tail']}. Nothing was recorded.")
    return {"command": command, "outcome": result["outcome"], **verification._capture_summary(result),
            **({"termination_error": result["termination_error"]} if "termination_error" in result else {})}


def _brief(entry: dict[str, Any]) -> dict[str, Any]:
    """An entry without its chain fields; runs keep their command and outcome."""
    brief = {key: value for key, value in entry.items() if key not in {"kind", "recorded_at", "previous", "digest"}}
    for run in ("run", "reproduction"):
        if run in brief:
            brief[run] = {key: entry[run][key] for key in ("command", "exit_code", "outcome")}
    return brief


def _next_action(state: str, hypotheses: list[dict[str, Any]], failed: int, lessons: list) -> str:
    if state == "resolved":
        finish = ("finish through Implement: green and integration receipts, the whole-change review, then postflight; "
                  "record --fix with --failed if a wider check breaks")
        return finish if lessons else f"record what would have caught this earlier with --lesson, then {finish}"
    if state == "escalate":
        return (f"stop: {ESCALATE_AFTER} fixes failed; question the design, use a stronger model or ask the user, "
                "then record --escalation")
    if state == "awaiting_user":
        return "follow the user's ruling: continue the case, or record a corrected --symptom if they redefined it"
    if state == "fixing":
        if failed:
            return f"{failed} of {ESCALATE_AFTER} fixes failed; check the cause against new evidence before the next fix"
        return ("fix at the source: save the regression check's red checkpoint, fix, then record --fix with "
                "the check after --")
    if any(item["status"] == "supported" for item in hypotheses):
        return "state the root cause with --cause, citing the evidence that shows it"
    if candidates := [item for item in hypotheses if item["status"] == "open"]:
        return f"test {candidates[0]['id']} against its falsifier, changing one variable at a time"
    if hypotheses:
        return "every hypothesis is refuted: instrument the boundaries for new evidence, then rank new hypotheses"
    return "rank hypotheses with --hypothesis, each with a --falsifier"


def summary(path: Path, entries: list[dict[str, Any]]) -> dict[str, Any]:
    """The latest case, grouped, with hypothesis statuses, its state and the next action."""
    case = _case(entries)
    verdicts: dict[str, set[str]] = {}
    for entry in case:
        if entry["kind"] == "evidence" and "about" in entry:
            verdicts.setdefault(entry["about"], set()).add(entry["verdict"])
    hypotheses = sorted(({**_brief(entry), "status": "refuted" if "refutes" in verdicts.get(entry["id"], ())
                          else "supported" if "supports" in verdicts.get(entry["id"], ()) else "open"}
                         for entry in case if entry["kind"] == "hypothesis"),
                        key=lambda item: (item["rank"], int(item["id"][1:])))
    grouped = {kind: [_brief(entry) for entry in case if entry["kind"] == kind]
               for kind in ("evidence", "cause", "fix", "escalation", "lesson")}
    state = _state(case)
    failed = _failed_fixes(case)
    return {"path": str(path), "cases": sum(entry["kind"] == "symptom" for entry in entries), "state": state,
            "symptom": _brief(case[0]), "hypotheses": hypotheses, "evidence": grouped["evidence"],
            "cause": grouped["cause"][-1] if grouped["cause"] else None, "failed_fixes": failed,
            "fixes": grouped["fix"], "escalations": grouped["escalation"], "lessons": grouped["lesson"],
            "next_action": ("check the run shows the reported failure, or record a corrected --symptom; then "
                            if len(case) == 1 else "") + _next_action(state, hypotheses, failed, grouped["lesson"])}


def view(planning_dir: Path) -> dict[str, Any] | None:
    """The saved record for status, or None when the planning directory has none."""
    path = record_path(planning_dir)
    entries = _load(path)
    return summary(path, entries) if entries else None


def debug_record(args) -> int:
    planning = storage.resolve_path(args.planning_dir)
    path = record_path(planning)
    try:
        entry, command = _entry(args)
        # A capture can take minutes, so check the rules first and again under the lock.
        entries = _load(path)
        _admit(entries, entry)
        if command:
            target = mutable_inputs.target_directory(planning, args.target_dir)
            entry["run"] = _capture(command, target, args.timeout)
            if entry["kind"] == "symptom" and entry["run"]["outcome"] == "passed":
                return output.print_json({"success": False, "record_path": str(path), "run": entry["run"],
                                          "error": "The reproduction passed; a symptom needs a command that fails."}, 1)
            if entry["kind"] == "fix" and entry["run"]["outcome"] == "passed":
                reproduction = _case(entries)[0]["run"]["command"]
                if reproduction != command:
                    # A fix holds only when the case's own reproduction stops failing too.
                    entry["reproduction"] = _capture(reproduction, target, args.timeout)
        if entry["kind"] == "fix":
            runs = [entry[key] for key in ("run", "reproduction") if key in entry]
            entry["outcome"] = "passed" if runs and all(run["outcome"] == "passed" for run in runs) else "failed"
        record = storage.update_json_locked(path, lambda: {"version": 1, "entries": []},
                                            lambda saved: _append(saved, entry, path))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return output.print_json({"success": False, "record_path": str(path), "error": str(exc)}, 1)
    return output.print_json({"success": True, "record_path": str(path), "entry": entry,
                              "debug": summary(path, record["entries"])})
