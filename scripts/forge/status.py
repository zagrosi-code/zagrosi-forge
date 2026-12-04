"""Forge status."""

from __future__ import annotations

from typing import Any
from pathlib import Path
import argparse
import shlex
import sys

from . import artifacts as _artifacts
from . import actions as _actions
from . import debugging as _debugging
from . import mutable_inputs as _mutable_inputs
from . import models as _models
from . import planning_contract as _planning_contract
from . import policy as _policy
from . import output as _output
from . import resume as _resume
from . import sections as _sections
from . import state as _state
from . import storage as _storage


def detached_status(path: Path, implementation_root: Path) -> int:
    """Locate the next authority check without performing recovery."""
    from . import detached_authority as _detached_authority
    from . import detached_contract as _detached_contract

    try:
        _detached_contract.require_detached_host()
        planning_dir = _detached_authority.recover_planning_dir_from_detached_root(str(implementation_root))
    except _models.DetachedImplementationError as exc:
        return _output.print_json(_models.detached_error_payload(exc, path=str(path)), 1)
    except OSError as exc:
        return _output.print_json(_models.detached_io_error_payload(exc, path=str(path)), 1)
    command = shlex.join([
        sys.executable, str(_storage.current_plugin_root() / "scripts/zagrosi_skills.py"),
        "next-section", "--planning-dir", str(planning_dir),
        "--implementation-root", str(implementation_root),
    ])
    return _output.print_json({
        "success": True,
        "mode": "detached-frozen",
        "path": str(path),
        "planning_dir": str(planning_dir),
        "implementation_root": str(implementation_root),
        "readiness_verified": False,
        "next_action": "reopen detached authorities and select the next section",
        "next_command": command,
    })

def status(args: argparse.Namespace) -> int:
    try:
        return _status(args)
    except _models.PlanningDepthError:
        raise
    except (OSError, ValueError) as exc:
        return _output.print_json({"success": False, "path": str(args.path), "error": str(exc)}, 1)


def _with_debug(payload: dict[str, Any], planning_dir: Path, has_plan: bool) -> dict[str, Any]:
    """Add the saved debug case; it leads without a plan, while its cause is unknown, when fixes must stop, or once damaged."""
    try:
        debug = _debugging.view(planning_dir)
    except (OSError, ValueError) as exc:
        path = _debugging.record_path(planning_dir)
        debug = {"path": str(path), "state": "damaged", "error": str(exc),
                 "next_action": f"restore {path}, or move it aside to start a new record"}
    if debug is not None:
        payload["debug"] = debug
        # A damaged record refuses every later entry, and fails traceability with a plan, so its remedy leads.
        if not has_plan or debug["state"] in {"investigating", "escalate", "damaged"}:
            payload["next_action"] = debug["next_action"]
    return payload


def _locate(path_text: str) -> tuple[Path, Path, Path | None]:
    raw_path = _storage.absolute_path_no_follow(path_text)
    # Saved implementation files, the debug record included, name their planning directory, even once moved aside.
    debug_record = raw_path == _debugging.record_path(raw_path.parent.parent)
    candidate = raw_path.parent if debug_record or raw_path.name in {"zagrosi_implement_config.json", "zagrosi_implement_state.json", *_policy.PROGRESS_FILES} else raw_path
    mutable_root = candidate.parent if candidate.name == "implementation" and (
        debug_record or (candidate.parent / "sections/index.md").is_file() or _debugging.record_path(candidate.parent).is_file()) else None
    return raw_path, candidate, mutable_root


def _detached(candidate: Path, mutable_root: Path | None) -> bool:
    detached_config = candidate / "zagrosi_implement_config.json"
    return mutable_root is None and (detached_config.exists() or detached_config.is_symlink())


def detached(path_text: str) -> bool:
    return _detached(*_locate(path_text)[1:])


def _status(args: argparse.Namespace) -> int:
    raw_path, candidate, mutable_root = _locate(args.path)
    if _detached(candidate, mutable_root):
        return detached_status(raw_path, candidate)
    payload = status_payload(args.path)
    return _output.print_json(with_usage(payload, Path(payload["planning_dir"])))


def with_usage(payload: dict[str, Any], planning_dir: Path, *, link: bool = False) -> dict[str, Any]:
    """Add usage lines to a status, next-section or Finish payload; `status_payload`, which hooks read, has none.

    Finish passes `link`, being a plan command: its own session counts even when Finish is its first.
    """
    from . import usage

    if shown := usage.plan_report(planning_dir, link=link):
        payload["usage"] = shown
    return payload


def status_payload(path_text: str, *, check_fresh: bool = True) -> dict[str, Any]:
    """The mutable, state-first or Direct status of a planning path; the caller rules out detached roots.
    `check_fresh=False` skips hashing the source tree for a started section's next action, for callers that show
    none."""
    mutable_root = _locate(path_text)[2]
    path = _storage.resolve_path(path_text)
    if mutable_root is not None:
        planning_dir = _storage.resolve_path(str(mutable_root))
    elif path.is_file():
        planning_dir = path.parent.parent if path.parent.name == "sections" else path.parent
    elif path.name == "sections":
        planning_dir = path.parent
    else:
        planning_dir = path

    from . import direct, state_first

    if direct.active(planning_dir):
        return _with_debug(direct.status_payload(planning_dir), planning_dir, True)
    if state_first.active(planning_dir):
        return _with_debug(state_first.status_payload(planning_dir), planning_dir, True)
    project_state = planning_dir / ".zagrosi-project" / "session.json"
    legacy_project_state = planning_dir / ".deep-project" / "session.json"
    if not project_state.exists() and legacy_project_state.exists():
        project_state = legacy_project_state
    plan_config = planning_dir / "zagrosi_plan_config.json"
    legacy_plan_config = planning_dir / "deep_plan_config.json"
    if not plan_config.exists() and legacy_plan_config.exists():
        plan_config = legacy_plan_config
    section_progress = _sections.check_section_progress(planning_dir)
    implementation_state = _state.implementation_state_path(planning_dir)
    files = {
        "project_manifest": str(planning_dir / "project-manifest.md") if (planning_dir / "project-manifest.md").exists() else None,
        "zagrosi_project_state": str(project_state) if project_state.exists() else None,
        "zagrosi_plan_config": str(plan_config) if plan_config.exists() else None,
        "implementation_state": str(implementation_state) if implementation_state.exists() else None,
    }
    files = {key: value for key, value in files.items() if value}
    has_plan = plan_config.exists() or section_progress["state"] != "no_index"
    plan_artifacts = _artifacts.plan_artifact_state(planning_dir) if has_plan else None
    plan_config_payload = _storage.load_json(plan_config) if plan_config.exists() else {}
    if not isinstance(plan_config_payload, dict):
        raise ValueError(f"Planning configuration must be an object: {plan_config}")
    next_action = f"start {_policy.skill_ref('project')} or {_policy.skill_ref('plan')}"
    details: dict[str, Any] = {}
    if has_plan:
        next_action = _artifacts.next_plan_action(plan_artifacts or {}, section_progress, plan_config_payload)
        if _planning_contract.scaffold_unfinished(planning_dir):
            details["scaffold_unfinished"] = True
            next_action = "complete the draft plan: choose section boundaries, fill the contract, and record review"
        elif section_progress["state"] == "complete":
            target = _mutable_inputs.target_directory(planning_dir)
            readiness = _state.mutable_admitted_readiness(planning_dir, target_dir=target)
            details.update({key: value for key, value in readiness.items() if key != "success"})
            if not readiness["admission"]["success"]:
                next_action = "repair planning admission findings before implementation"
            else:
                pending = readiness["pending_sections"]
                if pending:
                    brief = _resume.resume_brief(planning_dir, pending[0], target_dir=target)
                    details["resume"] = brief
                    next_action = brief["next_action"] if brief else "recheck pending completion state"
                elif readiness["next_section"] and implementation_state.exists():
                    section = readiness["next_section"]
                    brief = _resume.resume_brief(planning_dir, section, target_dir=target, check_fresh=check_fresh)
                    details["resume"] = brief
                    next_action = (brief["next_action"] if brief else
                                   _resume.start_action(planning_dir, section, target, check_fresh))
                elif readiness["remaining_sections"] and not readiness["ready_sections"]:
                    next_action = "resolve blocked section dependencies"
                elif not readiness["remaining_sections"]:
                    details.update(_actions.implementation_commands(planning_dir, target_dir=target))
                    next_action = details["next_action"]
    elif project_state.exists():
        next_action = "finish project manifest/spec generation"

    payload: dict[str, Any] = {
        "success": True,
        "path": str(path),
        "planning_dir": str(planning_dir),
        "files": files,
        "section_progress": section_progress,
        "next_action": next_action,
        **details,
    }
    if plan_artifacts is not None:
        payload["plan_artifacts"] = _artifacts.plan_artifact_payload(plan_artifacts)
    return _with_debug(payload, planning_dir, has_plan)
