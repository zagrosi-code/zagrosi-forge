"""Small, change-aware handoff from saved progress to the next useful action."""

from __future__ import annotations

from pathlib import Path

from . import actions as _actions
from . import context as _context
from . import mutable_inputs as _mutable_inputs
from . import output as _output
from . import state as _state
from . import storage as _storage


# A `started` section takes start_action, which reads its red run.
NEXT_ACTION = {
    "red": "implement {section} until the recorded regression passes",
    "green": "review {section}",
    "refactor": "rerun targeted regressions for {section}",
    "review": "resolve review findings and verify {section}",
    "verified": "record {section}",
    "recorded": "revalidate {section} before recording completion",
    "amended": "rerun {section}'s checks, and any compatibility candidate, against its amended contract, then review it",
    "reanchored": ("capture {section}'s compatibility baseline on its original source, then its candidate, against "
                   "its re-anchored declaration, then review it"),
    # Saved outcomes stand until the user rules or the section is reopened, even after its inputs change.
    **dict.fromkeys(_state.UNPROVEN_OUTCOMES, (
        "stop: {section} is unproven; report unproven_sections first with their reasons and evidence, claim only "
        "recorded sections done, and ask the user to rule: " + _state.RULING + "; after the ruling, "
        "implement-progress --stage started reopens {section}")),
}


def resume_brief(planning_dir: Path, section: str, *, target_dir: Path | None = None,
                 check_fresh: bool = True) -> dict | None:
    path = planning_dir / "implementation"
    try:
        path = _storage.progress_path(path)
        pending = _state.load_implementation_state(planning_dir).get("pending_sections", {})
        if section in pending:
            record = pending[section]
            report = record.get("failed_postflight", {}) if isinstance(record, dict) else {}
            return {"section": section, "evidence_current": False, "verification_pending": True,
                    "blocking_gates": report.get("blocking_gates", []) if isinstance(report, dict) else [],
                    "next_action": f"resolve pending verification and retry recording {section} with --flight strict",
                    "path": str(_state.implementation_state_path(planning_dir))}
        if not path.exists():
            return None
        events = _storage.load_json(path).get("events", [])
        if not isinstance(events, list):
            raise ValueError("Progress events must be a list.")
        event = next((item for item in reversed(events) if isinstance(item, dict) and item.get("section") == section), None)
        if event is None:
            return None
        previous = event.get("snapshot")
        current = _state.contract_snapshot(planning_dir, section, target_dir=target_dir)
        fresh = isinstance(previous, dict) and previous == current
        changed = sorted(
            f"{group}:{name}" for group in ("contract", "code")
            for name in set((previous or {}).get(group, {})) | set(current.get(group, {}))
            if (previous or {}).get(group, {}).get(name) != current.get(group, {}).get(name)
        ) if isinstance(previous, dict) else []
        stage = event.get("stage")
        action = (start_action(planning_dir, section, target_dir, check_fresh) if stage == "started" else
                  NEXT_ACTION.get(stage, "revalidate {section} before reusing saved verification").format(section=section))
        # A started section saved no verification to revalidate: its own edits lead on to its red run and green.
        if not fresh and stage not in {*_state.UNPROVEN_OUTCOMES, "started"}:
            action = (f"revalidate changed inputs for {section}; rerun targeted checks and review" if changed
                      else f"revalidate {section} before reusing saved verification")
        if stage not in _state.UNPROVEN_OUTCOMES:
            from . import compatibility

            try:
                pair = compatibility.amendable(planning_dir, _mutable_inputs.target_directory(planning_dir, target_dir),
                                               section)
            except (OSError, ValueError, TypeError):
                pair = None  # Evidence commands report a malformed pair, naming its file; resume reports progress.
            if pair is not None and (len(compatibility.step_events(section, events))
                                     > len(pair.superseded_steps) + len(pair.amendments)):
                action = compatibility.UNBOUND_ACTION.format(section=section)
        return {"section": section, "stage": stage, "evidence_current": fresh,
                "changed_inputs": changed, "command": event.get("command"), "result": event.get("result"),
                "notes": event.get("notes"), "next_action": action, "path": str(path)}
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        return {"section": section, "evidence_current": False, **_output.error_fields(exc),
                "next_action": f"repair saved progress and revalidate {section}", "path": str(path)}


def start_action(planning_dir: Path, section: str, target_dir: Path | None = None, check_fresh: bool = True) -> str:
    """A started section's next step: its check fails first, then passes on the changed tree, then it is recorded.
    `check_fresh=False` leaves the source tree unhashed and so never says a green is stale."""
    from .red_runs import current_red, green_pairing

    if current_red(planning_dir, section) is not None:
        return f"implement {section} until its captured red check passes"
    pairing = green_pairing(planning_dir, section, target_dir, check_fresh)
    if pairing == "stale":
        return f"rerun {section}'s passing check on the current source and contract, then review and record it"
    if pairing == "paired":
        return f"review {section}, then record it: its green reruns its captured red run"
    if pairing == "unchanged":
        return (f"make {section}'s change, or make its check independent of outside state, then rerun it: its check "
                "failed on this same source tree, and no --red-waiver excuses that")
    return (f"implement {section}: capture its check failing first, or record a --red-waiver with a green taken "
            "after the last edit")


def section_entry(planning_dir: Path, section: str, *, target_dir: Path | None = None, profile: str | None = None,
                  max_words: int = 2000) -> dict:
    packet = _context.build_context(planning_dir, section, max_words)
    from . import team_workflow

    target = _mutable_inputs.target_directory(planning_dir, target_dir)
    team = team_workflow.guard(planning_dir, target, section) if packet["success"] else None
    if team is not None and not team["success"]:
        return {**team, "packet": packet, "team": team}
    brief = resume_brief(planning_dir, section, target_dir=target_dir)
    action = brief["next_action"] if brief else start_action(planning_dir, section, target_dir)
    if not packet["success"]:
        action = f"repair context for {section}: {packet['error']}"
    payload = {"success": packet["success"], "packet": packet, "resume": brief, "next_action": action}
    if team is not None:
        payload["team"] = team
    if packet["success"]:
        commands = _actions.implementation_commands(planning_dir, section, target_dir=target_dir, profile=profile,
                                                    pending=bool(brief and brief.get("verification_pending")))
        if brief and brief.get("stage") in _state.UNPROVEN_OUTCOMES:
            commands = {"commands": {"postflight": commands["commands"]["postflight"]}}  # It waits for the user's ruling.
        elif commands.get("compatibility", {}).get("stage") == "amend":  # Evidence waits for a rerun to bind its step.
            from . import compatibility

            commands["commands"]["amend"] = _actions.command("implement-progress", "--planning-dir", str(planning_dir),
                                                             "--section", section, "--stage", "amended")
            commands["next_action"] = compatibility.UNBOUND_ACTION.format(section=section)
        payload.update(commands)
    elif packet.get("required_words"):
        payload["commands"] = {"retry_context": _actions.command(
            "next-section", "--planning-dir", str(planning_dir),
            "--target-dir", str(_mutable_inputs.target_directory(planning_dir, target_dir)),
            "--profile", _actions.implementation_profile(planning_dir, profile),
            "--max-words", str(packet["required_words"]))}
    return payload
