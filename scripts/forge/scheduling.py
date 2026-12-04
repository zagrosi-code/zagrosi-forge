"""Forge scheduling."""

from __future__ import annotations

from pathlib import Path
from typing import Any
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


def implement_progress(args: argparse.Namespace) -> int:
    from . import direct, state_first

    planning_dir = _storage.resolve_path(args.planning_dir)
    if not getattr(args, "implementation_root", None) and direct.active(planning_dir):
        return direct.redirect(planning_dir)
    unproven = args.stage in _state.UNPROVEN_OUTCOMES
    if not unproven and any(getattr(args, name, None) for name in ("reason", "receipt", "requirement")):
        return state_first.failure(planning_dir, "outcome-unsupported", "--reason, --receipt and --requirement belong to "
                                   "--stage blocked or disputed.")
    if unproven and (getattr(args, "implementation_root", None) or state_first.active(planning_dir)):
        return state_first.failure(planning_dir, "outcome-unsupported", "Blocked and disputed outcomes need an ordinary "
                                   "plan; state-first and detached plans do not record them.")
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
    state_dir.mkdir(parents=True, exist_ok=True)
    try:
        path = _storage.progress_path(state_dir)
    except _models.AmbiguousProgressError as exc:
        return _output.print_json({"success": False, "planning_dir": str(planning_dir), "state_path": str(state_dir),
                                   **_output.error_fields(exc)}, 1)
    event = {
        "timestamp": _storage.now_iso(),
        "section": args.section,
        "stage": args.stage,
        "command": args.command,
        "result": args.result,
        "notes": args.notes,
    }
    if unproven:
        try:
            event.update(_state.unproven_outcome(planning_dir, args.section, reason=getattr(args, "reason", None),
                                                 receipt=getattr(args, "receipt", None),
                                                 requirement=getattr(args, "requirement", None)))
        except (OSError, ValueError) as exc:
            return state_first.failure(planning_dir, "outcome-evidence", str(exc))
    try:
        event["snapshot"] = _state.contract_snapshot(planning_dir, args.section)
    except (OSError, ValueError) as exc:
        # Old progress-only callers can retain notes, but cannot establish freshness.
        event["snapshot_error"] = str(exc)

    def default_state() -> dict[str, Any]:
        return {"events": [], "created_at": _storage.now_iso()}

    def append_event(state: dict[str, Any]) -> None:
        _state.validate_implementation_progress(state, path)
        state.setdefault("events", []).append(event)

    try:
        state = _storage.update_json_locked(path, default_state, append_event)
    except (OSError, ValueError) as exc:
        return _output.print_json({"success": False, "planning_dir": str(planning_dir), "state_path": str(path), "error": str(exc)}, 1)
    return _output.print_json({"success": True, "planning_dir": str(planning_dir), "state_path": str(path), "event": event, "event_count": len(state["events"])})
