"""Forge state."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import argparse
import hashlib
import json

from . import markdown as _markdown
from . import models as _models
from . import output as _output
from . import policy as _policy
from . import quality as _quality
from . import sections as _sections
from . import storage as _storage


class MutableStateError(ValueError):
    """Saved mutable workflow data cannot safely be read or replaced."""


def _state_object(value: Any, path: Path) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise MutableStateError(f"Saved state must be an object: {path}")
    return value


def validate_implementation_state(value: Any, path: Path) -> dict[str, Any]:
    state = _state_object(value, path)
    for field in ("completed_sections", "pending_sections"):
        if field in state and not isinstance(state[field], dict):
            raise MutableStateError(f"{field} must be an object: {path}")
    return state


def validate_implementation_progress(value: Any, path: Path) -> dict[str, Any]:
    state = _state_object(value, path)
    if "events" in state and not isinstance(state["events"], list):
        raise MutableStateError(f"Progress events must be a list: {path}")
    return state


def load_implementation_config(planning_dir: Path) -> dict[str, Any]:
    for name in ("zagrosi_implement_config.json", "deep_implement_config.json"):
        path = planning_dir / "implementation" / name
        if path.exists():
            config = _state_object(_storage.load_json(path), path)
            target = config.get("target_dir")
            if target is not None and (not isinstance(target, str) or not target.strip()):
                raise MutableStateError(f"target_dir must be a nonempty path string: {path}")
            if "profile" in config and (not isinstance(config["profile"], str) or config["profile"] not in _policy.QUALITY_PROFILES):
                raise MutableStateError(f"Unknown implementation profile: {path}")
            return config
    return {}


def contract_snapshot(planning_dir: Path, section: str, *, target_dir=None, files=()) -> dict:
    from .mutable_inputs import contract_snapshot as snapshot

    return snapshot(planning_dir, section, target_dir=target_dir, files=files)


def code_observations_changed(record: dict) -> bool:
    snapshot = record.get("input_snapshot")
    if not isinstance(snapshot, dict):
        return False
    from .mutable_inputs import code_observations

    try:
        return code_observations(Path(snapshot["target_dir"]), snapshot["code"]) != snapshot["code"]
    except (OSError, ValueError, KeyError, TypeError):
        return True


def completed_sections(planning_dir: Path, state: dict[str, Any] | None = None, *, target_dir: Path | None = None) -> set[str]:
    state = load_implementation_state(planning_dir) if state is None else validate_implementation_state(state, implementation_state_path(planning_dir))
    completed = state.get("completed_sections", {})
    valid = {
        section for section, record in completed.items()
        if section not in state.get("pending_sections", {})
        and not completion_evidence_findings(planning_dir, section, record, target_dir=target_dir)
    }
    dependencies = _sections.dependency_graph(planning_dir)
    while stale := {section for section in valid if any(dep not in valid for dep in dependencies.get(section, []))}:
        valid.difference_update(stale)
    return valid


UNPROVEN_OUTCOMES = ("blocked", "disputed")
RULING = "amend the contract, supply what is missing, or drop the requirement"


def unproven_sections(planning_dir: Path, sections) -> dict[str, dict[str, Any]]:
    """Sections whose latest progress event ends them blocked or disputed, with its reason and evidence.

    Only an explicit --stage started or a new outcome follows such an event, so the outcome stands until reopened.
    A completion record outranks an outcome, so status callers pass only unrecorded sections. Unreadable progress
    reads as none here: other progress readers send that file for repair, and an unrecorded section never counts
    complete either way."""
    try:
        path = _storage.progress_path(planning_dir / "implementation")
        events = validate_implementation_progress(_storage.load_json(path), path).get("events", []) if path.exists() else []
    except (OSError, ValueError):
        return {}
    latest = {event["section"]: event for event in events if isinstance(event, dict) and isinstance(event.get("section"), str)}
    return {section: {"outcome": event["stage"], "reason": event.get("reason"), "evidence": event.get("evidence")}
            for section in sections if (event := latest.get(section)) and event.get("stage") in UNPROVEN_OUTCOMES}


def reopen_error(planning_dir: Path, section: str) -> str | None:
    """An unproven section takes no other step, record included, until it is reopened."""
    if entry := unproven_sections(planning_dir, [section]).get(section):
        return f"{section} is {entry['outcome']}; once the user rules, reopen it with implement-progress --stage started."
    return None


def plan_section(planning_dir: Path, section: str) -> None:
    """Refuse a section the plan does not list: outcomes and amendments are saved for good."""
    if section not in _sections.check_section_progress(planning_dir).get("sections", []):
        raise ValueError(f"{section} is not a section of this plan.")


def unproven_outcome(planning_dir: Path, section: str, *, reason: str | None, receipt: str | None,
                     requirement: str | None) -> dict[str, Any]:
    """The reason and evidence that end a section blocked or disputed instead of done: this section's current
    captured receipt that failed or timed out against current inputs, a requirement it cannot meet as written, or both."""
    from . import compatibility, context, mutable_inputs, planning_contract, verification

    reason = (reason or "").strip()
    if not compatibility.is_finding(reason):  # One check for the lines outcomes and amendments keep.
        raise ValueError("Give --reason: one printable line saying why the section cannot be done as written, "
                         "not a placeholder.")
    if not receipt and not requirement:
        raise ValueError("Cite evidence: --receipt with this section's failing implement-verify receipt, "
                         "--requirement with the REQ it cannot meet as written, or both.")
    plan_section(planning_dir, section)
    target_dir = mutable_inputs.target_directory(planning_dir)
    if section in completed_sections(planning_dir, target_dir=target_dir):
        raise ValueError(f"{section} is recorded complete; a completion record outranks blocked and disputed outcomes.")
    compatibility.require_activation(planning_dir, section)
    evidence: dict[str, Any] = {}
    if requirement:
        named = context.context_requirement_ids(_storage.read_text(planning_dir / "sections" / f"{section}.md"))
        if requirement not in (named or planning_contract.requirements(planning_dir)[0]):
            raise ValueError(f"{requirement} is not a requirement {section} implements.")
        evidence["requirement"] = requirement
    if receipt:
        path, current = _storage.resolve_path(receipt), verification.receipt_path(planning_dir, section).resolve()
        if path != current:
            raise ValueError(f"Cite {section}'s current receipt, {current}; capture it with implement-verify --section {section}.")
        raw = path.read_bytes()
        result = json.loads(raw)
        if error := verification.failing_receipt_error(result, planning_dir, target_dir, section):
            raise ValueError(error)
        evidence["receipt"] = {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
                               **{key: result.get(key) for key in ("outcome", "command", "exit_code", "seconds")}}
    return {"reason": reason, "evidence": evidence}


def implementation_recording_status(planning_dir: Path, state: dict[str, Any] | None = None, *, target_dir: Path | None = None) -> dict[str, Any]:
    state = load_implementation_state(planning_dir) if state is None else state
    progress = _sections.check_section_progress(planning_dir)
    sections = progress.get("sections", []) if progress.get("state") not in {"invalid_index", "no_index"} else []
    known_sections = set(sections)
    recorded = completed_sections(planning_dir, state, target_dir=target_dir)
    recorded_known = sorted(recorded & known_sections)
    remaining = [section for section in sections if section not in recorded]
    pending = sorted(state.get("pending_sections", {}))
    raw_completed = state.get("completed_sections", {})
    invalid = sorted(set(raw_completed) - recorded - set(pending)) if isinstance(raw_completed, dict) else []
    sections_recorded_complete = bool(sections) and not remaining and not pending and progress.get("state") == "complete"
    if sections_recorded_complete:
        recording_state = "complete"
    elif pending:
        recording_state = "pending"
    elif recorded_known:
        recording_state = "partial"
    else:
        recording_state = "not_started"
    return {
        "section_progress": progress,
        "recording_state": recording_state,
        "sections_recorded_complete": sections_recorded_complete,
        "recorded_sections": recorded_known,
        "remaining_sections": remaining,
        "unproven_sections": unproven_sections(planning_dir, remaining),
        "pending_sections": pending,
        "invalid_completed_sections": invalid,
        "unknown_recorded_sections": sorted(recorded - known_sections),
        "legacy_unbound_sections": sorted(section for section in recorded_known
                                           if "input_snapshot" not in raw_completed[section]),
        "changed_code_sections": sorted(section for section in recorded_known
                                         if code_observations_changed(raw_completed[section])),
        "verification_sources": {section: (record["verification_result"].get("source")
                                             if isinstance(record.get("verification_result"), dict) else "legacy_unknown")
                                 for section, record in (raw_completed.items() if isinstance(raw_completed, dict) else [])
                                 if isinstance(record, dict)},
    }


def implementation_state_path(planning_dir: Path) -> Path:
    state_path = planning_dir / "implementation" / "zagrosi_implement_state.json"
    legacy_state_path = planning_dir / "implementation" / "deep_implement_state.json"
    if not state_path.exists() and legacy_state_path.exists():
        return legacy_state_path
    return state_path


def load_implementation_state(planning_dir: Path) -> dict[str, Any]:
    state_path = implementation_state_path(planning_dir)
    if not state_path.exists():
        return {"completed_sections": {}, "created_at": _storage.now_iso()}
    try:
        saved = _storage.load_json(state_path)
    except ValueError as exc:  # A JSON error names no file.
        raise ValueError(f"Implementation state {state_path} is not valid JSON ({exc}); repair it.") from exc
    return validate_implementation_state(saved, state_path)


def mutable_readiness_snapshot(
    progress: dict[str, Any],
    dependencies: dict[str, list[str]],
    completed: set[str],
    *,
    planning_dir: Path,
) -> dict[str, Any]:
    """Unproven sections wait for the user's ruling, so ready_sections never offers them as work."""
    ready = _sections.ready_sections(progress, dependencies, completed)
    remaining = [section for section in progress["sections"] if section not in completed]
    unproven = unproven_sections(planning_dir, remaining)
    actionable = [section for section in ready if section not in unproven]
    blocked = {
        section: [dependency for dependency in dependencies.get(section, []) if dependency not in completed]
        for section in remaining
        if section not in ready
    }
    return {
        # With no other ready work, next_section still names an unproven one so its stop guidance comes back.
        "next_section": (actionable or ready or [None])[0],
        "ready_sections": actionable,
        "remaining_sections": remaining,
        "blocked_sections": blocked,
        "completed_sections": sorted(completed),
        "unproven_sections": unproven,
    }


def mutable_admitted_readiness(planning_dir: Path, *, state=None, profile=None, progress=None, admission=None,
                               target_dir: Path | None = None) -> dict[str, Any]:
    from . import actions, flights

    state = load_implementation_state(planning_dir) if state is None else validate_implementation_state(state, implementation_state_path(planning_dir))
    progress = _sections.check_section_progress(planning_dir) if progress is None else progress
    admission = flights.plan_admission_report(planning_dir, profile=actions.implementation_profile(planning_dir, profile),
                                              target_dir=target_dir) if admission is None else admission
    readiness = mutable_readiness_snapshot(
        {**progress, "sections": progress.get("sections", [])},
        _sections.dependency_graph(planning_dir, progress), completed_sections(planning_dir, state, target_dir=target_dir),
        planning_dir=planning_dir,
    )
    if not admission["success"]:
        readiness.update(next_section=None, ready_sections=[])
    return {"success": bool(admission["success"]), "admission": admission,
            "section_progress": progress, **readiness,
            "pending_sections": sorted(state.get("pending_sections", {}))}


def implementation_evidence_by_section(planning_dir: Path) -> dict[str, dict[str, Any]]:
    state = load_implementation_state(planning_dir)
    completed = state.get("completed_sections", {})
    return completed if isinstance(completed, dict) else {}


def compact_section_evidence(record: dict[str, Any]) -> str:
    parts: list[str] = []
    commit = record.get("commit")
    if commit:
        parts.append(f"commit `{commit}`")
    commit_status = record.get("commit_status")
    if commit_status and not commit:
        parts.append(f"commit status `{commit_status}`")
    for key, label in (
        ("files_changed", "files"),
        ("test_files", "tests"),
        ("review_artifacts", "review"),
        ("verification", "verification"),
    ):
        values = _markdown.normalize_repeated(record.get(key, [])) if isinstance(record, dict) else []
        rendered = _output.compact_values(values, label)
        if rendered:
            parts.append(rendered)
    return "; ".join(parts) if parts else "-"


def review_deferrable(planning_dir: Path) -> bool:
    """Only a lean plan with several sections leaves its section reviews to the whole-change review."""
    from .artifacts import planning_depth

    return (_markdown.is_lean_depth(planning_depth(planning_dir))
            and len(_sections.check_section_progress(planning_dir).get("sections", [])) > 1)


def deferred_sections(state: dict[str, Any]) -> dict[str, Any]:
    """Recorded sections whose fresh review waits for the whole-change review, each with when it was recorded."""
    return {section: record.get("completed_at") for section, record in state.get("completed_sections", {}).items()
            if isinstance(record, dict) and record.get("review_status") == _policy.DEFERRED_REVIEW}


def completion_evidence_findings(planning_dir: Path, section: str, record: Any, *, target_dir: Path | None = None) -> list[_models.Finding]:
    """Use the same evidence contract for new records, legacy records, and readiness."""
    path = implementation_state_path(planning_dir)
    if not _policy.SECTION_RE.fullmatch(section) or not isinstance(record, dict):
        return [_quality.finding("high", "invalid-completion-record", f"{section} completion must be an object.", path)]
    review_path = planning_dir / "implementation" / "code_review" / f"{section}-review.md"
    legacy_review = ""
    if not record.get("review_status") or not record.get("verification"):
        if review_path.is_file():
            legacy_review = _storage.read_text(review_path)
    status = record.get("review_status")
    if status is None:
        passing_review = _markdown.passing_review(legacy_review, allow_legacy=True)
    else:
        passing_review = isinstance(status, str) and status in {"pass", "fixed"}
    from .verification import result_error

    verification_error = result_error(record.get("verification_result"))
    findings = []
    if status == _policy.DEFERRED_REVIEW:
        if not review_deferrable(planning_dir):
            findings.append(_quality.finding(
                "high", "review-not-deferrable", f"{section}: review status {status} needs a lean plan with more than "
                "one section; review the section in a fresh context and record pass or fixed.", path))
        if record.get("review_model"):
            findings.append(_quality.finding(
                "high", "deferred-review-model", f"{section}: no section reviewer ran for a {status} review, so drop "
                "--review-model; the whole-change rulings name their reviewer's model.", path))
    elif not passing_review:
        findings.append(_quality.finding("high", "missing-review-status", f"{section} lacks a passing review verdict.", path))
    if verification_error:
        findings.append(_quality.finding("high", "missing-verification", f"{section}: {verification_error}", path))
    from . import compatibility, journeys, mutable_inputs

    section_file = planning_dir / "sections" / f"{section}.md"
    if section_file.is_file():
        try:
            journey_error = journeys.record_error(planning_dir, section, _storage.read_text(section_file), record.get("journeys"))
        except (ValueError, OSError) as exc:
            journey_error = str(exc)
        if journey_error:
            findings.append(_quality.finding("high", "invalid-journey-evidence", journey_error, path))
    compatibility_error = compatibility.evidence_error(
        planning_dir, mutable_inputs.target_directory(planning_dir, target_dir), section, record.get("compatibility"),
    )
    if compatibility_error:
        findings.append(_quality.finding("high", "invalid-compatibility-evidence", f"{section}: {compatibility_error}", path))
    from .red_runs import stored_problem

    if red_problem := stored_problem(record):
        findings.append(_quality.finding("high", "invalid-red-evidence", f"{section}: {red_problem}; record it again "
                                         "after a captured red run, or with a valid --red-waiver.", path))
    if "input_snapshot" in record:
        snapshot = record["input_snapshot"]
        from .mutable_inputs import contract_inputs

        try:
            current, _ = contract_inputs(planning_dir, section)
            fresh = snapshot.get("version") == 1 and snapshot["contract"] == current
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            fresh = False
        if not fresh:
            findings.append(_quality.finding("high", "stale-completion-contract",
                                             f"{section} contract changed after verification; review and record it again.", path))
        # Direct legacy callers may have recorded an explicit target without setup.
        # Compare identity whenever this invocation or the saved config selects one.
        selected_target = target_dir if target_dir is not None else load_implementation_config(planning_dir).get("target_dir")
        if selected_target is not None and (
            not isinstance(snapshot, dict) or snapshot.get("target_dir") != str(_storage.resolve_path(selected_target))
        ):
            findings.append(_quality.finding("high", "stale-completion-target",
                                             f"{section} was verified for another target; review and record it for the selected target.", path))
    return findings


def implementation_state_analysis(
    planning_dir: Path, state: dict[str, Any] | None = None, *, target_dir: Path | None = None,
) -> tuple[list[_models.Finding], dict[str, Any]]:
    findings: list[_models.Finding] = []
    progress = _sections.check_section_progress(planning_dir)
    state_path = implementation_state_path(planning_dir)
    if progress["state"] in {"invalid_index", "no_index"}:
        findings.append(_quality.finding("critical", "invalid-sections", "Cannot validate implementation without valid sections/index.md.", planning_dir / "sections" / "index.md"))
        return findings, {}
    try:
        if state is None:
            if not state_path.exists():
                findings.append(_quality.finding("high", "missing-state", "zagrosi_implement_state.json is missing.", state_path))
            state = load_implementation_state(planning_dir)
        else:
            state = validate_implementation_state(state, state_path)
    except (OSError, ValueError) as exc:
        findings.append(_quality.finding("critical", "invalid-state", str(exc), state_path))
        return findings, {"state_path": str(state_path)}
    completed = state.get("completed_sections", {})
    for section in progress["sections"]:
        if section not in completed:
            findings.append(_quality.finding("medium", "section-not-recorded", f"{section} is not recorded complete.", state_path))
            continue
        record = completed[section]
        findings.extend(completion_evidence_findings(planning_dir, section, record, target_dir=target_dir))
        if isinstance(record, dict) and not record.get("completed_at"):
            findings.append(_quality.finding("low", "missing-completed-at", f"{section} has no completed_at timestamp.", state_path))
    pending = sorted(state.get("pending_sections", {}))
    if pending:
        findings.append(_quality.finding("high", "pending-completion", f"Completion checks must be retried for: {', '.join(pending)}.", state_path))
    return findings, {
        "sections_dir": str(planning_dir / "sections"),
        "state_path": str(state_path),
        "completed_sections": sorted(completed),
        "pending_sections": pending,
    }


def lint_implementation_state(args: argparse.Namespace) -> int:
    planning_dir = _storage.resolve_path(args.sections_dir).parent
    findings, extras = implementation_state_analysis(planning_dir)
    return _quality.emit_quality("implementation-state", findings, args, extras)
