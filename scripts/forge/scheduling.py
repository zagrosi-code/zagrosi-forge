"""Forge scheduling."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any, NamedTuple
import argparse
import os

from . import mutable_inputs as _mutable_inputs
from . import actions as _actions
from . import models as _models
from . import output as _output
from . import ownership as _ownership
from . import resume as _resume
from . import sections as _sections
from . import state as _state
from . import storage as _storage

def section_estimates(args: argparse.Namespace) -> int:
    planning_dir = _storage.resolve_path(args.planning_dir)
    progress = _sections.check_section_progress(planning_dir)
    if progress["state"] in {"invalid_index", "no_index"}:
        return _output.print_json({"success": False, "section_progress": progress}, 1)
    deps = _sections.dependency_graph(planning_dir, progress)
    estimates = [
        _sections.section_metrics(section, planning_dir / "sections" / f"{section}.md", deps)
        for section in progress["sections"]
        if (planning_dir / "sections" / f"{section}.md").exists()
    ]
    return _output.print_json(
        {
            "success": True,
            "planning_dir": str(planning_dir),
            "section_progress": progress,
            "estimates": estimates,
        }
    )


def next_section(args: argparse.Namespace) -> int:
    if getattr(args, "implementation_root", None):
        from . import detached_progress as _detached_progress

        return _detached_progress.detached_next_section(args)
    planning_dir = _storage.resolve_path(args.planning_dir)
    from . import direct, state_first
    from .status import with_usage

    try:
        # Direct and state-first plans resume from their status, usage lines included.
        if direct.active(planning_dir):
            return _output.print_json(with_usage(direct.status_payload(planning_dir), planning_dir))
        if state_first.active(planning_dir):
            return _output.print_json(with_usage(state_first.status_payload(planning_dir), planning_dir))
        target = _mutable_inputs.target_directory(planning_dir, getattr(args, "target_dir", None))
        profile = _actions.implementation_profile(planning_dir, getattr(args, "profile", None))
        readiness = _state.mutable_admitted_readiness(planning_dir, target_dir=target, profile=profile)
        payload = {"planning_dir": str(planning_dir), **readiness}
        payload["success"] = readiness["success"] and bool(readiness["next_section"] or not readiness["remaining_sections"])
        if payload["success"] and readiness["next_section"]:
            payload.update(_resume.section_entry(planning_dir, readiness["next_section"], target_dir=target,
                                                profile=profile, max_words=getattr(args, "max_words", 2000)))
        elif payload["success"]:
            payload.update(_actions.implementation_commands(planning_dir, target_dir=target, profile=profile))
        else:
            payload["next_action"] = ("repair planning admission findings before implementation"
                                      if not readiness["admission"]["success"] else "resolve blocked section dependencies")
    except _models.PlanningDepthError:
        raise
    except (OSError, ValueError) as exc:
        return _output.print_json({"success": False, "planning_dir": str(planning_dir), "error": str(exc)}, 1)
    return _output.print_json(payload, 0 if payload["success"] else 1)


def parallel_plan(args: argparse.Namespace) -> int:
    planning_dir = _storage.resolve_path(args.planning_dir)
    try:
        target = _mutable_inputs.target_directory(planning_dir)
        readiness = _state.mutable_admitted_readiness(planning_dir, target_dir=target)
    except _models.PlanningDepthError:
        raise
    except (OSError, ValueError) as exc:
        return _output.print_json({"success": False, "planning_dir": str(planning_dir), "error": str(exc)}, 1)
    progress = readiness["section_progress"]
    deps = _sections.dependency_graph(planning_dir, progress)
    known = set(progress.get("sections", []))
    unknown_dependencies = {
        section: [dep for dep in deps.get(section, []) if dep not in known]
        for section in known if any(dep not in known for dep in deps.get(section, []))
    }
    if not readiness["admission"]["success"]:
        return _output.print_json({"planning_dir": str(planning_dir), **readiness, "layers": [],
                                   "unknown_dependencies": unknown_dependencies,
                                   "blocked_or_cyclic": sorted(readiness["blocked_sections"])}, 1)
    completed = set(readiness["completed_sections"])
    remaining = [section for section in progress["sections"] if section not in completed]
    # Read current contracts on every invocation, including cleanup ownership added later.
    ownership = {
        section: ownership_keys(target, _storage.read_text(planning_dir / "sections" / f"{section}.md"))
        for section in remaining
    }
    if unknown := sorted(section for section, paths in ownership.items() if not paths):
        return _output.print_json({
            "success": False, "planning_dir": str(planning_dir), "layers": [],
            "completed_sections": sorted(completed), "unknown_ownership": unknown,
            "unknown_dependencies": unknown_dependencies, "error_code": "unknown-section-ownership",
            "next_action": "declare valid repo-relative owned paths for the listed sections, then rerun parallel-plan",
        }, 1)
    available = set(completed)
    layers: list[list[str]] = []
    unresolved = set(remaining)
    unproven = readiness["unproven_sections"]

    while unresolved:
        layer: list[str] = []
        claimed: set[str | tuple[int, int]] = set()
        # Unproven sections wait for the user's ruling, as in ready_sections: no layer takes them or what waits on them.
        for section in sorted(unresolved.difference(unproven)):
            paths = ownership[section]
            if all(dep in available for dep in deps.get(section, [])) and not ownership_overlaps(claimed, paths):
                layer.append(section)
                claimed.update(paths)
        if not layer:
            break
        layers.append(layer)
        available.update(layer)
        unresolved.difference_update(layer)

    success = not unresolved and not unknown_dependencies
    return _output.print_json(
        {
            "success": success,
            "planning_dir": str(planning_dir),
            "completed_sections": sorted(completed),
            "layers": layers,
            "blocked_or_cyclic": sorted(unresolved),
            "unproven_sections": unproven,
            "unknown_dependencies": unknown_dependencies,
        },
        0 if success else 1,
    )


def ownership_keys(target: Path, text: str) -> set[str | tuple[int, int]]:
    """Treat linked names for an existing file as the same owner."""
    keys: set[str | tuple[int, int]] = set()
    for name in _ownership.extract_section_owned_paths(text):
        path = target / name
        # Plans can move to case-insensitive filesystems before these files exist.
        keys.add(os.path.normcase(os.path.realpath(path)).casefold())
        try:
            info = path.stat()
            if info.st_ino:
                keys.add((info.st_dev, info.st_ino))
        except OSError:
            pass  # Uncreated files still reserve their normalized absolute paths.
    return keys


def ownership_overlaps(left: set, right: set) -> bool:
    return bool(left.intersection(right)) or any(
        a.startswith(b + os.sep) or b.startswith(a + os.sep)
        for a in left if isinstance(a, str) for b in right if isinstance(b, str)
    )


_STEP = ("from", "to", "amended_at")
_RESTORE = "restore whichever file was replaced or edited, since nicodeen cannot tell which one is right."
_NEEDS_REASON = "give --reason: one printable line naming the review finding or ruling that changed it."
_SAVED_AGAIN = "Saved again from the compatibility pair, which kept this {} after progress lost its event."


class Refusal(ValueError):
    """A refusal with the error code it reports."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class _Outcome(NamedTuple):
    """What an amendment run saves: events progress lost of re-anchors and amendments, saved again where they
    happened; the run's own event; the pair to write once they are saved; and a note when the run also binds or
    restores earlier steps."""

    reanchors: list[dict[str, Any]]
    restored: list[dict[str, Any]]
    saved: list[dict[str, Any]]
    pair: dict | None
    note: str | None


def _unchanged(section: str, since: str) -> Refusal:
    return Refusal("amendment-unneeded", f"The contract of {section} is unchanged since {since}; edit the contract first.")


def _unexplained(section: str, since: str) -> Refusal:
    return Refusal("amendment-refused", f"The contract of {section} changed since {since}; {_NEEDS_REASON}")


def _amendment(planning_dir: Path, section: str, reason: str | None) -> dict[str, Any]:
    """The finding behind a contract change made after implementation started, the contract digest admission checks
    and the section's contract as it stands, checked before any lock: the amended plan must pass admission like any
    other, and a section with a pair meets every refusal here first, so a run never waits for a capture's lock only
    to be refused; it checks again under the lock. A rerun that only binds or restores a step an earlier run saved
    needs no finding."""
    from . import compatibility

    reason = (reason or "").strip() or None
    if reason is not None and not compatibility.is_finding(reason):  # A pair keeps its findings for good.
        raise ValueError("--reason must be one printable line naming the review finding or ruling that changed the "
                         "contract, not a placeholder.")
    _state.plan_section(planning_dir, section)
    events = compatibility.progress_events(planning_dir)  # Unreadable progress fails here, naming the file.
    target = _mutable_inputs.target_directory(planning_dir)
    admitted, snapshot = admitted_contract(planning_dir, section, target, "record the amendment")
    if (pair := compatibility.amendable(planning_dir, target, section)) is not None:
        _amendment_record(section, events, {"reason": reason}, pair)
    return {"reason": reason, "admitted": admitted, "snapshot": snapshot}


def admitted_contract(planning_dir: Path, section: str, target: Path, then: str) -> tuple[str, dict]:
    """The section's contract digest and snapshot, once the plan holding the changed contract passes admission like
    any other plan; a contract edited while admission checks it is refused. `then` names what the caller records."""
    from . import compatibility, flights

    admitted = compatibility.contract_digest(planning_dir, section)
    admission = flights.plan_admission_report(planning_dir, profile=_actions.implementation_profile(planning_dir),
                                              target_dir=target)
    if not admission["success"]:
        gates = ", ".join(admission.get("blocking_gates") or ["plan postflight"])
        raise ValueError(f"The amended plan fails admission ({gates}); repair the contract, then {then}.")
    snapshot = _state.contract_snapshot(planning_dir, section)
    if compatibility.contract_digest(planning_dir, section) != admitted:
        raise ValueError(f"The contract of {section} changed while admission checked it; rerun this command.")
    return admitted, snapshot


def _amendment_record(section: str, events: list, event: dict[str, Any], pair) -> _Outcome:
    """What a run saves, from progress as read: under its lock, or before any lock to meet refusals early.

    This run binds the steps a stopped run left unbound and saves again, each named in the note, the events progress
    lost of re-anchors and amendments (see `lost_reanchors` and `progress_steps`). Without a pair, a change counts once, against the contract the section's last
    amendment or else its first progress event saw. Only a new change needs this run's --reason."""
    if pair is None:
        mine = [item for item in events if isinstance(item, dict) and item.get("section") == section]
        if not mine:
            raise Refusal("amendment-unneeded", f"{section} has no progress yet, and its first event sees the contract "
                          "as it stands, so it needs no amendment.")
        amended = [item for item in mine if item.get("stage") == "amended"]
        seen = (amended[-1] if amended else mine[0]).get("snapshot")
        since = "its last amendment" if amended else "its first progress event"
        if isinstance(seen, dict) and seen.get("contract") == event["snapshot"]["contract"]:
            raise _unchanged(section, since)
        if not event.get("reason"):
            raise _unexplained(section, since)
        return _Outcome([], [], [event], None, None)
    found, reanchors = progress_steps(section, events, pair), lost_reanchors(section, events, pair.pair)
    steps, reached = found.unbound, found.reached
    notes = restored_notes(reanchors, found)
    notes += ["This run bound the amendment a stopped run saved; its event keeps its own finding."] if steps else []
    since = ("its last amendment" if steps or pair.amendments else
             "its re-anchor bound it" if pair.reanchored else "activation bound it")
    saved = []
    if reached != pair.contract:
        if not event.get("reason"):
            raise _unexplained(section, since)
        steps.append({"from": reached, "to": pair.contract, "finding": event["reason"], "amended_at": _storage.now_iso()})
        # The event takes its step's time, as one saved again does, so one a hand edit leaves naming no step still
        # reads as the pair's copy of it; the time the run started may be seconds earlier, before it waited for locks.
        saved.append({**event, "timestamp": steps[-1]["amended_at"],
                      "compatibility": {key: steps[-1][key] for key in _STEP}})
    elif notes:
        if event.get("reason"):
            notes.append("The contract has not changed since, so this run's --reason was not recorded.")
    else:
        raise _unchanged(section, since)
    return _Outcome(reanchors, found.restored, saved, pair.extended(steps) if steps else None, " ".join(notes) or None)


class ProgressSteps(NamedTuple):
    """Progress checked against a pair's whole chain, amendments its re-anchors superseded included: how many steps
    progress saved, events for the amendments the pair keeps that progress lost, to save again where they happened,
    the steps only progress holds, which a stopped run saved, as amendments to bind, and the contract digest the chain
    reaches with them."""

    count: int
    restored: list[dict[str, Any]]
    unbound: list[dict[str, Any]]
    reached: str


def progress_steps(section: str, events: list, pair) -> ProgressSteps:
    """Progress leads the pair: a run saves its event before it binds the pair, so steps only progress holds come from
    a run stopped between the two writes. Steps only the pair holds mean progress lost their events; the pair keeps
    every finding and time. Unbound steps must continue the chain; any disagreement is refused, since nicodeen cannot
    tell which file is right."""
    from . import compatibility

    chain = [*pair.superseded_steps, *pair.amendments]
    recorded = compatibility.step_events(section, events)
    for number, (item, entry) in enumerate(zip(recorded, chain), 1):
        if (item["compatibility"].get("from"), item["compatibility"].get("to")) != (entry["from"], entry["to"]):
            raise Refusal("amendment-conflict", f"Progress and the compatibility pair of {section} disagree on its "
                          f"amendment {number}; {_RESTORE}")
    restored = _saved_again(section, chain[len(recorded):])
    unbound = [{"from": item["compatibility"].get("from"), "to": item["compatibility"].get("to"),
                "finding": item.get("reason"), "amended_at": item["compatibility"].get("amended_at")}
               for item in recorded[len(chain):]]
    try:
        reached = pair.reach(unbound)
    except ValueError as exc:
        raise Refusal("amendment-conflict", f"The amendments of {section} that only progress holds do not continue its "
                      f"compatibility pair's chain ({exc}); {_RESTORE}") from exc
    return ProgressSteps(len(recorded), restored, unbound, reached)


def _saved_again(section: str, steps: list[dict]) -> list[dict[str, Any]]:
    """Amended events for steps the compatibility pair kept after progress lost their events."""
    return [{"timestamp": entry["amended_at"], "section": section, "stage": "amended", "command": None,
             "result": None, "notes": _SAVED_AGAIN.format("amendment"), "reason": entry["finding"],
             "compatibility": {key: entry[key] for key in _STEP}} for entry in steps]


def lost_amendments(section: str, events: list, pair: dict) -> list[dict[str, Any]]:
    """Events for the amendment steps `pair` keeps, those its re-anchors superseded first, that no saved event names. A
    step matches one amended event of the section with the same `from`, `to` and `amended_at` as text, so an event lost
    anywhere in the chain shows, and one a hand edit left without them names none."""
    from . import compatibility

    saved = Counter(step for event in events if (step := _named_step(event, section)) is not None)
    lost = []
    for entry in [*compatibility.superseded_amendments(pair), *pair.get("amendments", [])]:
        if saved[step := tuple(entry[key] for key in _STEP)]:
            saved[step] -= 1
        else:
            lost.append(entry)
    return _saved_again(section, lost)


def lost_reanchors(section: str, events: list, pair: dict) -> list[dict[str, Any]]:
    """Events for the re-anchors `pair` keeps that progress lacks, each with the finding and time the pair keeps. Only
    a hand edit saves a superseded receipt that is not text; it names none."""
    saved = {receipt for event in events if (receipt := _named_receipt(event, section)) is not None}
    return [{"timestamp": entry["reanchored_at"], "section": section, "stage": "reanchored", "command": None,
             "result": None, "notes": _SAVED_AGAIN.format("re-anchor"), "reason": entry["reason"],
             "compatibility": {"superseded": entry["superseded"]}}
            for entry in pair.get("reanchors", []) if entry["superseded"] not in saved]


def names_nothing(event, section: str) -> bool:
    """Whether `event` is an amended or reanchored event of the section that names no step or superseded receipt, as a
    hand edit leaves one, or an amendment saved before the section kept a pair, so `lost_amendments` and
    `lost_reanchors` match no change the pair keeps to it."""
    return isinstance(event, dict) and event.get("section") == section and (
        event.get("stage") == "amended" and _named_step(event, section) is None
        or event.get("stage") == "reanchored" and _named_receipt(event, section) is None)


def saved_again(event) -> bool:
    """Whether a run saved `event` again from the compatibility pair, as the copy of a change progress had lost. Only a
    hand edit saves notes that are not text; they name no copy."""
    notes = event.get("notes") if isinstance(event, dict) else None
    return isinstance(notes, str) and notes in {_SAVED_AGAIN.format(change) for change in ("amendment", "re-anchor")}


def _named_step(event, section: str) -> tuple[str, ...] | None:
    """The `from`, `to` and `amended_at` an amended event of the section names, when all are text."""
    from . import compatibility

    if not compatibility.is_step(event, section):
        return None
    step = tuple(event["compatibility"].get(key) for key in _STEP)
    return step if all(isinstance(value, str) for value in step) else None


def _named_receipt(event, section: str) -> str | None:
    """The superseded receipt a reanchored event of the section names, when it is text."""
    if (isinstance(event, dict) and event.get("section") == section and event.get("stage") == "reanchored"
            and isinstance(event.get("compatibility"), dict)
            and isinstance(superseded := event["compatibility"].get("superseded"), str)):
        return superseded
    return None


def restored_notes(reanchors: list[dict[str, Any]], found: ProgressSteps) -> list[str]:
    """A note naming each event a run saves again from the pair: re-anchors, then amendments by their number."""
    return [*(f'Progress lacked the re-anchor of {item["timestamp"]} ("{item["reason"]}"), which its compatibility '
              "pair keeps; this run saved it again." for item in reanchors),
            *(f'Progress lacked amendment {number} ("{item["reason"]}", {item["timestamp"]}), which its '
              "compatibility pair keeps; this run saved it again."
              for number, item in enumerate(found.restored, found.count + 1))]


def restore(events: list, section: str, restored: list[dict[str, Any]], reanchors: list[dict[str, Any]]) -> None:
    """Put events saved again from the pair back where they happened: re-anchors by their time; amendments after the
    section's saved steps, in chain order, each before the first event saved after its step, so the section's latest
    event stays its latest."""
    from . import compatibility

    _place(events, 0, reanchors)
    _place(events, max((index + 1 for index, item in enumerate(events) if compatibility.is_step(item, section)),
                       default=0), restored)


def _place(events: list, at: int, restored: list[dict[str, Any]]) -> None:
    """Insert events saved again where they happened, from index `at` on, each before the first event saved after it."""
    from . import compatibility

    for item in restored:
        moment = compatibility.instant(item["timestamp"])
        while at < len(events) and not _after(events[at], moment):
            at += 1
        events.insert(at, item)
        at += 1


def _after(item, moment) -> bool:
    from . import compatibility

    when = compatibility.instant(item.get("timestamp")) if isinstance(item, dict) else None
    return when is not None and when > moment


def refused(planning_dir: Path, default: str, exc: Exception) -> int:
    """A refusal under the error's own code, such as origin-missing, which every command gives; else the stage's."""
    from . import state_first

    code = getattr(exc, "code", None)
    return state_first.failure(planning_dir, code if isinstance(code, str) else default, str(exc))


def _save_amendment(planning_dir: Path, path: Path, event: dict[str, Any], default_state, checked, admitted: str) -> int:
    """Save an amended event, then bind the section's pair to it. For a section with a pair, the verification lock is
    held throughout; the progress lock is held while progress is read and written. Every refusal comes before either
    write."""
    from . import compatibility, state_first

    section, found = event["section"], {}

    def record(state: dict[str, Any]) -> None:
        events = checked(state)
        found["outcome"] = outcome = _amendment_record(section, events, event, pair)
        restore(events, section, outcome.restored, outcome.reanchors)
        events.extend(outcome.saved)

    try:
        with compatibility.amending(planning_dir, _mutable_inputs.target_directory(planning_dir), section,
                                    admitted) as pair:
            state = _storage.update_json_locked(path, default_state, record)
            if found["outcome"].pair is not None:
                try:
                    pair.write(found["outcome"].pair)
                except OSError as exc:
                    return state_first.failure(planning_dir, "amendment-unbound", f"Progress saved the amendment of "
                                               f"{section}, but its compatibility pair was not written ({exc}); rerun "
                                               "this command to bind it.")
    except Refusal as exc:
        return state_first.failure(planning_dir, exc.code, str(exc))
    except compatibility.NothingToAmend as exc:
        return state_first.failure(planning_dir, "amendment-unneeded", str(exc))
    except TimeoutError as exc:
        return state_first.failure(planning_dir, "amendment-busy", f"{exc}. Another command holds that lock (a capture "
                                   "keeps the verification lock until its checks finish); nothing was recorded, so rerun "
                                   "this command once it is free.")
    except ValueError as exc:
        return refused(planning_dir, "amendment-refused", exc)
    except OSError as exc:
        return state_first.failure(planning_dir, "amendment-unsaved", f"Nothing was recorded ({exc}); rerun this "
                                   "command once that file can be read and written.")
    outcome = found["outcome"]
    result = {"success": True, "planning_dir": str(planning_dir), "state_path": str(path),
              "event_count": len(state["events"])}
    # The step this run saved or bound; a run that only saves events again lists those, as its section may have no
    # amendment yet.
    if outcome.saved or outcome.pair is not None:
        result["event"] = [item for item in state["events"] if isinstance(item, dict) and item.get("section") == section
                           and item.get("stage") == "amended"][-1]
    if restored := [*outcome.reanchors, *outcome.restored]:
        result["restored"] = restored
    if outcome.note:
        result["note"] = outcome.note
    return _output.print_json(result)


def implement_progress(args: argparse.Namespace) -> int:
    from . import direct, state_first

    planning_dir = _storage.resolve_path(args.planning_dir)
    if not getattr(args, "implementation_root", None) and direct.active(planning_dir):
        return direct.redirect(planning_dir)
    unproven, amended = args.stage in _state.UNPROVEN_OUTCOMES, args.stage == "amended"
    allowed = ("reason", "receipt", "requirement") if unproven else ("reason",) if amended else ()
    if any(getattr(args, name, None) for name in ("reason", "receipt", "requirement") if name not in allowed):
        return state_first.failure(planning_dir, "outcome-unsupported", "--reason, --receipt and --requirement belong to "
                                   "--stage blocked or disputed; --stage amended takes only --reason.")
    if (unproven or amended) and (getattr(args, "implementation_root", None) or state_first.active(planning_dir)):
        kind = "Contract amendments" if amended else "Blocked and disputed outcomes"
        return state_first.failure(planning_dir, "outcome-unsupported", f"{kind} need an ordinary plan; state-first "
                                   "and detached plans do not record them.")
    if not getattr(args, "implementation_root", None) and state_first.active(planning_dir):
        return state_first.progress(args, planning_dir)
    if state_first.options_used(args):
        return state_first.failure(planning_dir, "state-first-options", "--stage baseline or done, --file, --review-status, "
                                   "--allowance-seconds and a check after -- need a state-first plan (plan-setup --state-first).")
    if getattr(args, "implementation_root", None):
        from . import detached_progress as _detached_progress

        return _detached_progress.detached_implement_progress(args)
    # Only --stage started reopens an unproven section; even a new outcome waits for the user's ruling.
    if args.stage != "started" and (error := _state.reopen_error(planning_dir, args.section)):
        return state_first.failure(planning_dir, "section-unproven", error)
    state_dir = planning_dir / "implementation"
    try:
        path = _storage.progress_path(state_dir)
    except _models.AmbiguousProgressError as exc:
        return _output.print_json({"success": False, "planning_dir": str(planning_dir), "state_path": str(state_dir),
                                   **_output.error_fields(exc)}, 1)
    if not (unproven or amended):  # Outcomes and amendments check activation with the rest of their evidence.
        from . import compatibility

        try:
            compatibility.require_activation(planning_dir, args.section)
        except (OSError, ValueError) as exc:  # Activation refusals carry their codes; other errors keep theirs.
            return _output.print_json({"success": False, "planning_dir": str(planning_dir), "state_path": str(path),
                                       **_output.error_fields(exc)}, 1)
    try:
        amendment = _amendment(planning_dir, args.section, getattr(args, "reason", None)) if amended else {}
    except Refusal as exc:
        return state_first.failure(planning_dir, exc.code, str(exc))
    except (OSError, ValueError) as exc:
        return refused(planning_dir, "amendment-refused", exc)
    state_dir.mkdir(parents=True, exist_ok=True)
    event = {
        "timestamp": _storage.now_iso(),
        "section": args.section,
        "stage": args.stage,
        "command": args.command,
        "result": args.result,
        "notes": args.notes,
        **({"reason": amendment["reason"]} if amended and amendment["reason"] else {}),
    }
    if unproven:
        try:
            event.update(_state.unproven_outcome(planning_dir, args.section, reason=getattr(args, "reason", None),
                                                 receipt=getattr(args, "receipt", None),
                                                 requirement=getattr(args, "requirement", None)))
        except (OSError, ValueError) as exc:
            return refused(planning_dir, "outcome-evidence", exc)
    try:
        event["snapshot"] = amendment["snapshot"] if amended else _state.contract_snapshot(planning_dir, args.section)
    except (OSError, ValueError) as exc:
        # Old progress-only callers can retain notes, but cannot establish freshness.
        event["snapshot_error"] = str(exc)

    def default_state() -> dict[str, Any]:
        return {"events": [], "created_at": _storage.now_iso()}

    def checked(state: dict[str, Any]) -> list:
        _state.validate_implementation_progress(state, path)
        # Checks that read progress run again under its lock, so no concurrent event lands between check and write.
        if args.stage != "started" and (error := _state.reopen_error(planning_dir, args.section)):
            raise Refusal("section-unproven", error)
        return state.setdefault("events", [])

    if amended:
        return _save_amendment(planning_dir, path, event, default_state, checked, amendment["admitted"])
    try:
        state = _storage.update_json_locked(path, default_state, lambda state: checked(state).append(event))
    except Refusal as exc:
        return state_first.failure(planning_dir, exc.code, str(exc))
    except (OSError, ValueError) as exc:
        return _output.print_json({"success": False, "planning_dir": str(planning_dir), "state_path": str(path), "error": str(exc)}, 1)
    return _output.print_json({"success": True, "planning_dir": str(planning_dir), "state_path": str(path), "event": event, "event_count": len(state["events"])})
