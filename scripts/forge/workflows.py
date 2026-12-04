"""Forge workflows."""

from __future__ import annotations

import argparse
from collections.abc import Callable
import os
import re

from . import actions as _actions
from . import artifacts as _artifacts
from . import flights as _flights
from . import gates as _gates
from . import markdown as _markdown
from . import output as _output
from . import policy as _policy
from . import projects as _projects
from . import sections as _sections
from . import state as _state
from . import storage as _storage
from . import traceability as _traceability

# No host's model ID holds these, but unfilled placeholders do: `<model>`, `{model}`, `${MODEL}`, `%MODEL%`.
_UNFILLED_MODEL = re.compile(r"[<>{}$%]")


def _check_models(args: argparse.Namespace, *names: str, recorded: bool = True) -> int | None:
    """Refuse, before anything is written, a model a route cannot record or one left blank or unfilled; join the
    rest, trimmed, into one name per flag. A record names every model that ran."""
    given = [name for name in names if getattr(args, name, None) is not None]
    flags = " and ".join("--" + name.replace("_", "-") for name in given)
    if given and not recorded:
        return _output.print_json({"success": False, "error_code": "model-not-recorded", "error": (
            f"{flags}: only ordinary plans record models; state-first and detached records keep their own formats.")}, 1)
    values = {name: [value.strip() for value in getattr(args, name)] for name in given}
    if unfilled := [name for name in given if any(not value or _UNFILLED_MODEL.search(value) for value in values[name])]:
        flags = " and ".join("--" + name.replace("_", "-") for name in unfilled)
        return _output.print_json({"success": False, "error_code": "invalid-model", "error": (
            f"{flags} {'need' if len(unfilled) > 1 else 'needs'} the model that ran: the ID the host reports, "
            "else the model passed, else host default.")}, 1)
    for name in given:
        setattr(args, name, ", ".join(values[name]))
    return None


def deep_project_setup(args: argparse.Namespace) -> int:
    project_input, error = _projects.resolve_project_input(args)
    if error or project_input is None:
        return _output.print_json({"success": False, "error": error}, 1)

    input_file = project_input.input_file
    planning_dir = project_input.planning_dir
    try:
        sessions = _artifacts.project_sessions(planning_dir)
    except ValueError as exc:
        return _output.print_json({"success": False, "error": str(exc)}, 1)
    state_path, state = sessions[0] if sessions else (planning_dir / ".zagrosi-project" / "session.json", {})
    state_dir = state_path.parent
    mode = "resume" if sessions else "new"

    if not sessions:
        state = {
            "initial_file": str(input_file) if input_file else None,
            "initial_source": project_input.input_mode,
            "created_at": _storage.now_iso(),
            "depth_mode": args.depth,
            "contract_version": _policy.PROJECT_CONTRACT_VERSION,
            "workflow": "zagrosi-project",
        }
        _storage.write_json(state_path, state)

    warnings: list[str] = list(project_input.warnings)
    if input_file and state.get("initial_file") and state.get("initial_file") != str(input_file):
        warnings.append(f"Session was created for {state.get('initial_file')}, now using {input_file}")
    if state.get("initial_source") and state.get("initial_source") != project_input.input_mode:
        warnings.append(f"Session was created from {state.get('initial_source')}, now using {project_input.input_mode}")

    manifest_path = planning_dir / "project-manifest.md"
    split_dirs = [p for p in planning_dir.iterdir() if p.is_dir() and _policy.SPLIT_RE.match(p.name)]
    specs = [p for p in split_dirs if (p / "spec.md").exists() and _storage.read_text(p / "spec.md").strip()]

    if split_dirs and len(specs) == len(split_dirs):
        resume_step = 7
        resume_label = "complete"
    elif split_dirs:
        resume_step = 6
        resume_label = "spec_generation"
    elif manifest_path.exists():
        resume_step = 4
        resume_label = "confirmation_or_directory_creation"
    else:
        resume_step = 2
        resume_label = "split_analysis"

    if _artifacts.interview_artifact(planning_dir, "project"):
        warnings.extend(_projects.interview_warning_messages(planning_dir, "project"))

    payload = {
        "success": True,
        "mode": mode,
        "planning_dir": str(planning_dir),
        "state_dir": str(state_dir),
        "initial_file": str(input_file) if input_file else None,
        "input_mode": project_input.input_mode,
        "generated_requirements_file": str(input_file) if project_input.generated_file and input_file else None,
        "brief_word_count": project_input.brief_word_count,
        "depth_mode": state.get("depth_mode", args.depth),
        "resume_step": resume_step,
        "resume_label": resume_label,
        "split_directories": [str(p) for p in sorted(split_dirs)],
        "specs_complete": [str(p / "spec.md") for p in sorted(specs)],
        "warnings": warnings,
    }
    if _gates.effective_flight_mode(args) != "off":
        payload["preflight"] = _flights.project_preflight_report(project_input, args)
        payload["success"] = bool(payload["preflight"]["success"])
    payload["artifacts_created"] = mode == "new"
    return _output.print_json(payload, 0 if payload["success"] else 1)


def deep_project_create_dirs(args: argparse.Namespace) -> int:
    planning_dir = _storage.resolve_path(args.planning_dir)
    try:
        _artifacts.project_sessions(planning_dir)
    except ValueError as exc:
        return _output.print_json({"success": False, "error": str(exc)}, 1)
    manifest_path = planning_dir / "project-manifest.md"
    if not manifest_path.exists():
        return _output.print_json({"success": False, "error": f"Missing manifest: {manifest_path}"}, 1)

    splits, errors = _markdown.parse_numbered_manifest(_storage.read_text(manifest_path), "SPLIT_MANIFEST", _policy.SPLIT_RE)
    if errors:
        return _output.print_json({"success": False, "errors": errors}, 1)

    created: list[str] = []
    existing: list[str] = []
    missing_specs: list[str] = []
    for split in splits:
        directory = planning_dir / split
        if directory.exists():
            existing.append(str(directory))
        else:
            directory.mkdir(parents=True)
            created.append(str(directory))
        spec_path = directory / "spec.md"
        if not spec_path.exists() or not _storage.read_text(spec_path).strip():
            missing_specs.append(str(spec_path))

    payload = {
        "success": True,
        "planning_dir": str(planning_dir),
        "splits": splits,
        "created": created,
        "existing": existing,
        "missing_specs": missing_specs,
    }
    if _gates.effective_flight_mode(args) != "off":
        payload["postflight"] = _flights.project_postflight_report(planning_dir, args)
        payload["success"] = bool(payload["postflight"]["success"])
    return _output.print_json(payload, 0 if payload["success"] else 1)


def deep_plan_setup(args: argparse.Namespace) -> int:
    from .planning_contract import create_plan_scaffold

    spec_file = _storage.resolve_path(args.file)
    ok, error = _projects.ensure_markdown_file(spec_file, "spec file")
    if not ok:
        return _output.print_json({"success": False, "error": error}, 1)

    planning_dir = spec_file.parent
    from . import direct, state_first

    if direct.active(planning_dir):
        return direct.redirect(planning_dir)
    state_first_plan = getattr(args, "state_first", False) or state_first.active(planning_dir)
    if (error := _check_models(args, "model", recorded=not state_first_plan)) is not None:
        return error
    if state_first_plan:
        return state_first.plan_setup(args, spec_file)
    config_path = planning_dir / "zagrosi_plan_config.json"
    legacy_config_path = planning_dir / "deep_plan_config.json"
    if not config_path.exists() and legacy_config_path.exists():
        config_path = legacy_config_path
    mode = "resume" if config_path.exists() else "new"
    if config_path.exists():
        config = _storage.load_json(config_path)
    else:
        config = {
            "initial_file": str(spec_file),
            "planning_dir": str(planning_dir),
            "plugin_root": str(_storage.resolve_path(args.plugin_root)) if args.plugin_root else None,
            "review_mode": args.review_mode,
            "depth_mode": args.depth,
            "workflow": "zagrosi-plan",
            "created_at": _storage.now_iso(),
        }
        # Written only with a new plan: receipts digest this config, so a resumed setup never rewrites it.
        if getattr(args, "model", None):
            config["model"] = args.model
    scaffold = create_plan_scaffold(spec_file, config.get("depth_mode", args.depth),
                                    detached=getattr(args, "for_detached", False))
    from . import sealed

    choice = getattr(args, "sealed_tests", None)
    warnings: list[str] = []
    if mode == "new":
        if scaffold["created"]:
            config["compatibility_policy"] = "declared"
        if scaffold["created"] or choice in {"on", "off"}:  # Detached and written plans take explicit choices only.
            target = _storage.resolve_path(args.target_dir or os.getcwd())
            if policy := sealed.default_policy(choice or "auto", config["depth_mode"], target):
                config["sealed_tests"] = {"policy": policy}
        _storage.write_json(config_path, config)
    elif choice in {"on", "off"}:
        warnings.extend(sealed.change_policy(config_path, config, choice, planning_dir))
    artifacts = _artifacts.plan_artifact_state(planning_dir)
    files = {name: artifacts[name] for name in ("research", "interview", "spec", "plan", "integration_notes")}
    files["plan_tdd"] = artifacts["tdd"]
    reviews_dir = planning_dir / "reviews"
    reviews = sorted(str(p) for p in reviews_dir.glob("*.md")) if reviews_dir.exists() else []
    section_progress = _sections.check_section_progress(planning_dir)

    if scaffold["unfinished"]:
        resume_step = 11
        resume_label = "write_plan"
    elif section_progress["state"] == "complete":
        resume_step = None
        resume_label = "complete"
    elif section_progress["state"] in {"has_index", "partial"}:
        resume_step = 19
        resume_label = "write_sections"
    elif files["plan"] and (reviews or artifacts["review"] or config.get("review_mode") == "skip"):
        resume_step = 18
        resume_label = "create_section_index"
    elif files["plan"]:
        resume_step = 13
        resume_label = "review_plan"
    else:
        resume_step = 11
        resume_label = "write_plan"

    if files["interview"]:
        warnings.extend(_projects.interview_warning_messages(planning_dir, "plan"))

    payload = {
        "success": True,
        "mode": mode,
        "planning_dir": str(planning_dir),
        "config_path": str(config_path),
        "initial_file": str(spec_file),
        "review_mode": config.get("review_mode", args.review_mode),
        "depth_mode": config.get("depth_mode", args.depth),
        "resume_step": resume_step,
        "resume_label": resume_label,
        "files_found": {k: str(v) for k, v in files.items() if v},
        "reviews": reviews,
        "section_progress": section_progress,
        "scaffold": scaffold,
        "sealed_tests": sealed.setup_summary(config),
        "warnings": warnings,
    }
    if _gates.effective_flight_mode(args) != "off":
        payload["preflight"] = _flights.plan_preflight_report(spec_file, args)
        payload["success"] = bool(payload["preflight"]["success"])
    payload["commands"] = _actions.plan_commands(
        planning_dir, config.get("depth_mode", args.depth), _storage.resolve_path(args.target_dir or os.getcwd()),
        detached=getattr(args, "for_detached", False),
    )
    payload["artifacts_created"] = mode == "new" or bool(scaffold["created"])
    return _output.print_json(payload, 0 if payload["success"] else 1)


def deep_implement_setup(args: argparse.Namespace) -> int:
    if getattr(args, "implementation_root", None):
        if getattr(args, "section", None):
            return _output.print_json({"success": False, "error": "--section activation is only supported by mutable setup."}, 1)
        from . import detached_setup as _detached_setup

        args.profile = args.profile or "solo"
        return _detached_setup.detached_implement_setup(args)
    return _mutable_lifecycle(args, _mutable_implement_setup)


def _mutable_lifecycle(args: argparse.Namespace,
                       operation: Callable[[argparse.Namespace], int | Callable[[], int]]) -> int:
    """Run an operation under the plan's state lock; a follow-up it returns runs once the lock is released."""
    planning_dir = _storage.resolve_path(args.sections_dir).parent
    from . import direct, state_first

    if direct.active(planning_dir):
        return direct.redirect(planning_dir)
    if state_first.active(planning_dir):
        return state_first.redirect(planning_dir)
    try:
        from . import mutable_inputs

        mutable_inputs.prepared_contract(planning_dir, mutable_inputs.target_directory(planning_dir, args.target_dir))
        with _storage.file_lock(planning_dir / "implementation" / ".mutable-state"):
            args.profile = _actions.implementation_profile(planning_dir, args.profile)
            outcome = operation(args)
        return outcome() if callable(outcome) else outcome
    except (OSError, ValueError) as exc:
        return _output.print_json({"success": False, **_output.error_fields(exc), "planning_dir": str(planning_dir)}, 1)


def _mutable_implement_setup(args: argparse.Namespace) -> int:
    from . import compatibility, mutable_inputs

    sections_dir = _storage.resolve_path(args.sections_dir)
    planning_dir = sections_dir.parent
    target_dir = mutable_inputs.target_directory(planning_dir, args.target_dir)
    if not sections_dir.exists() or not sections_dir.is_dir():
        return _output.print_json({"success": False, "error": f"Sections directory not found: {sections_dir}"}, 1)
    if not target_dir.exists() or not target_dir.is_dir():
        return _output.print_json({"success": False, "error": f"Target directory not found: {target_dir}"}, 1)

    state = _state.load_implementation_state(planning_dir)
    progress = _sections.check_section_progress(planning_dir)
    if progress["state"] in {"invalid_index", "no_index"}:
        return _output.print_json({"success": False, "section_progress": progress}, 1)

    admission = _flights.plan_admission_report(planning_dir, depth=args.depth, profile=args.profile, target_dir=target_dir)
    if not admission["success"]:
        return _output.print_json({**admission, "error": f"Planning admission failed; finish {_policy.skill_ref('plan')} before implementation."}, 1)

    readiness = _state.mutable_admitted_readiness(planning_dir, state=state, profile=args.profile,
                                                progress=progress, admission=admission, target_dir=target_dir)
    readiness.pop("admission")
    selected = getattr(args, "section", None) or readiness["next_section"]
    # An unproven next_section is selected only to return its stop guidance.
    if selected and selected not in readiness["ready_sections"] and selected != readiness["next_section"]:
        return _output.print_json({"success": False, "error": "Select a known, incomplete section whose predecessors are complete.",
                                   "section": selected, "ready_sections": readiness["ready_sections"]}, 1)

    state_dir = planning_dir / "implementation"
    config_path = state_dir / "zagrosi_implement_config.json"
    state_path = state_dir / "zagrosi_implement_state.json"
    legacy_config_path = state_dir / "deep_implement_config.json"
    legacy_state_path = state_dir / "deep_implement_state.json"
    if not config_path.exists() and legacy_config_path.exists():
        config_path = legacy_config_path
    if not state_path.exists() and legacy_state_path.exists():
        state_path = legacy_state_path
    from . import integrity, rule_sources, rules, sealed

    config = {
        "sections_dir": str(sections_dir),
        "target_dir": str(target_dir),
        "planning_dir": str(planning_dir),
        "test_command": progress.get("project_config", {}).get("test_command"),
        "runtime": progress.get("project_config", {}).get("runtime"),
        "profile": args.profile,
        "depth_mode": admission["depth_mode"],
        **sealed.pin(planning_dir),
    }
    repo = _storage.git_info(target_dir)
    # The first setup fixes what Finish's integrity scan and rules check compare against: the commit and, since setup
    # allows a dirty tree, snapshots of the edits made before the work, to the files the scan reads and to every
    # file. It also marks the run as one the rules gate holds to recorded verdicts (DEC-010). Resumed runs keep them
    # as saved.
    resumed = config_path.exists()
    warnings: list[str] = []
    if resumed:
        saved = _state.load_implementation_config(planning_dir)
        config.update({key: saved[key] for key in ("base_commit", "base_tree", integrity.CHANGE_TREE, rules.CONFIG_KEY)
                       if saved.get(key)})
    elif repo.get("head"):
        config["base_commit"] = repo["head"]
        if not repo.get("working_tree_clean"):
            try:
                # Untracked files the rules check reads by path only stay out, so setup never stores their bytes.
                for key, every_file, cap in (("base_tree", False, None),
                                             (integrity.CHANGE_TREE, True, rule_sources.MAX_BYTES)):
                    if tree := integrity.start_snapshot(planning_dir, target_dir, every_file, cap):
                        config[key] = tree
            except integrity.IntegrityError as exc:
                warnings.append(f"Could not snapshot uncommitted edits ({exc}); Finish's integrity scan and rules "
                                "check will count them as new.")
    elif repo.get("available"):
        warnings.append("No commit to record as base_commit; Finish's integrity scan will need --base.")
    if not resumed:
        config[rules.CONFIG_KEY] = 1
    if repo.get("is_protected_branch"):
        warnings.append(f"Current git branch is protected-looking: {repo.get('branch')}")
    if repo.get("available") and not repo.get("working_tree_clean"):
        warnings.append(f"Working tree has {len(repo.get('dirty_files', []))} uncommitted change(s)")

    payload = {
        "success": True,
        "sections_dir": str(sections_dir),
        "target_dir": str(target_dir),
        "state_dir": str(state_dir),
        "config_path": str(config_path),
        "state_path": str(state_path),
        "section_progress": progress,
        **readiness,
        "warnings": warnings,
    }
    if _gates.effective_flight_mode(args) == "off":
        payload["git"] = repo
    else:
        preflight = _flights.implement_preflight_report(
            sections_dir,
            target_dir,
            args,
            progress=progress,
            admission_payload=admission,
            repo=repo,
        )
        payload["preflight"] = preflight
        payload["success"] = bool(payload["success"] and preflight.get("success"))
    if payload["success"]:
        from . import team_workflow

        team = team_workflow.guard(planning_dir, target_dir, selected)
        if team is not None and not team["success"]:
            return _output.print_json({**payload, **team, "team": team}, 1)
        if team is not None:
            payload["team"] = team
        if selected:
            compatibility.activate(planning_dir, target_dir, selected)
        mutable_inputs.prepared_contract(planning_dir, target_dir)
        if not state_path.exists():
            if repo.get("available"):
                # Finish's whole-change review diffs from here (skills/implement/references/finish-review.md).
                state["start"] = {"commit": repo["head"], "branch": repo["branch"], "dirty": repo["dirty_files"]}
            _storage.write_json(state_path, state)
        _storage.write_json(config_path, config)
    if payload["success"] and selected:
        from .resume import section_entry

        entry = section_entry(planning_dir, selected, target_dir=target_dir)
        payload.update(entry)
    elif payload["success"] and not readiness["remaining_sections"]:
        payload.update(_actions.implementation_commands(planning_dir, target_dir=target_dir))
    return _output.print_json(payload, 0 if payload["success"] else 1)


def deep_implement_record_section(args: argparse.Namespace) -> int:
    detached = bool(getattr(args, "implementation_root", None))
    if (error := _check_models(args, "model", "review_model", recorded=not detached)) is not None:
        return error
    if detached:
        from . import detached_record as _detached_record

        if args.red_waiver:
            return _output.print_json({"success": False, "error_code": "invalid-red-waiver",
                                       "error": "Detached records keep their pinned evidence contract; drop --red-waiver."}, 1)
        args.profile = args.profile or "solo"
        return _detached_record.detached_implement_record_section(args)
    return _mutable_lifecycle(args, _mutable_record_section)


def _mutable_record_section(args: argparse.Namespace) -> int | Callable[[], int]:
    from . import compatibility, mutable_inputs, verification as verification_evidence

    sections_dir = _storage.resolve_path(args.sections_dir)
    planning_dir = sections_dir.parent
    state = _state.load_implementation_state(planning_dir)
    target_dir = mutable_inputs.target_directory(planning_dir, getattr(args, "target_dir", None))
    admission = _flights.plan_admission_report(planning_dir, depth=args.depth, profile=args.profile, target_dir=target_dir)
    if not admission["success"]:
        return _output.print_json({**admission, "error": f"Planning admission failed; finish {_policy.skill_ref('plan')} before recording implementation."}, 1)
    progress = _sections.check_section_progress(planning_dir)
    known = set(progress.get("sections", []))
    if args.section not in known:
        return _output.print_json(
            {
                "success": False,
                "error_code": "unknown-section",
                "error": f"Section is absent from SECTION_MANIFEST: {args.section}",
                "section": args.section,
            },
            1,
        )
    state_path = _state.implementation_state_path(planning_dir)
    dependencies = _sections.dependency_graph(planning_dir, progress)
    unknown_predecessors = sorted(dependency for dependency in dependencies.get(args.section, []) if dependency not in known)
    if unknown_predecessors:
        return _output.print_json(
            {
                "success": False,
                "error_code": "unknown-predecessors",
                "error": f"Section names predecessors absent from SECTION_MANIFEST: {args.section}",
                "section": args.section,
                "unknown_predecessors": unknown_predecessors,
            },
            1,
        )
    completed = state.get("completed_sections", {})
    completed_names = _state.completed_sections(planning_dir, state, target_dir=target_dir)
    incomplete_predecessors = [dependency for dependency in dependencies.get(args.section, []) if dependency not in completed_names]
    if incomplete_predecessors:
        return _output.print_json(
            {
                "success": False,
                "error_code": "incomplete-predecessors",
                "error": f"Section cannot be recorded before every predecessor closes: {args.section}",
                "section": args.section,
                "incomplete_predecessors": incomplete_predecessors,
            },
            1,
        )
    if error := _state.reopen_error(planning_dir, args.section):
        return _output.print_json({"success": False, "error_code": "section-unproven", "error": error, "section": args.section}, 1)
    depth = _artifacts.planning_depth(planning_dir)
    compact = _markdown.is_lean_depth(depth)
    verification = _markdown.normalize_repeated(args.verification)
    verification_result = verification_evidence.section_result(args, planning_dir, target_dir)
    review_status = getattr(args, "review_status", None)
    section_record = {
        "completed_at": _storage.now_iso(),
        "commit": args.commit,
        "notes": args.notes,
        "files_changed": _markdown.normalize_repeated(args.files_changed),
        "test_files": _markdown.normalize_repeated(args.test_files),
        "review_artifacts": _markdown.normalize_repeated(args.review_artifacts),
        "review_status": review_status,
        "evidence_rows": _markdown.normalize_repeated(getattr(args, "evidence_rows", [])),
        "verification": verification,
        "verification_result": verification_result,
        "compatibility": compatibility.completion_evidence(planning_dir, target_dir, args.section),
        "commit_status": args.commit_status or ("recorded" if args.commit else "not_recorded"),
        "input_snapshot": _state.contract_snapshot(
            planning_dir, args.section,
            target_dir=target_dir,
            files=_markdown.normalize_repeated(args.files_changed + args.test_files),
        ),
    }
    section_record.update({key: getattr(args, key) for key in ("model", "review_model") if getattr(args, key, None)})
    from . import journeys

    if cases := journeys.completion(planning_dir, target_dir, args.section):
        section_record["journeys"] = cases
    findings = _state.completion_evidence_findings(planning_dir, args.section, section_record, target_dir=target_dir)
    if findings:
        return _output.print_json({
            "success": False,
            "error_code": "incomplete-lean-record" if compact else "incomplete-completion-record",
            "error": "Completion requires a passing review and recorded verification evidence.",
            "section": args.section,
            "findings": [finding.to_dict() for finding in findings],
        }, 1)
    from . import red_runs

    try:
        section_record.update(red_runs.proof(planning_dir, target_dir, args.section, section_record, args.red_waiver))
    except red_runs.RedRunError as exc:
        return _output.print_json({"success": False, "error_code": exc.code, "error": str(exc), "section": args.section}, 1)

    from . import team_workflow

    team = team_workflow.guard(planning_dir, target_dir, args.section,
                               required_paths=args.files_changed + args.test_files)
    if team is not None and not team["success"]:
        return _output.print_json({**team, "team": team}, 1)
    completed = dict(completed)
    pending = dict(state.get("pending_sections", {}))
    candidate = {**state, "completed_sections": {**completed, args.section: section_record},
                 "pending_sections": {name: record for name, record in pending.items() if name != args.section}}
    mode = _gates.effective_flight_mode(args)
    if args.section in pending and mode == "off":
        return _output.print_json({
            "success": False,
            "error_code": "pending-completion",
            "error": "Retry pending completion with postflight enabled; its checks have not passed.",
            "section": args.section,
        }, 1)
    postflight = None
    if mode != "off" and (not compact or mode == "strict" or args.section in pending):
        # Publish evidence as pending first: interruptions and failed gates cannot unlock successors.
        state["completed_sections"] = completed
        state["pending_sections"] = {**pending, args.section: section_record}
        mutable_inputs.prepared_contract(planning_dir, target_dir)
        _storage.write_json(state_path, state)
        postflight = _flights.implement_postflight_report(planning_dir, args, candidate_state=candidate)
        if not postflight["success"]:
            state["pending_sections"][args.section] = {**section_record, "failed_postflight": postflight}
        else:
            state = candidate
    else:
        state = candidate
    mutable_inputs.prepared_contract(planning_dir, target_dir)
    _storage.write_json(state_path, state)
    traceability_path = None
    if not compact and not _artifacts.compact_plan_descriptor(planning_dir):
        traceability_path = _traceability.refresh_traceability_matrix(planning_dir)
    readiness = _state.mutable_readiness_snapshot(
        progress,
        dependencies,
        _state.completed_sections(planning_dir, state, target_dir=target_dir),
        planning_dir=planning_dir,
    )
    payload = {
        "success": postflight is None or postflight["success"],
        "state_path": str(state_path),
        "section": args.section,
        "record": section_record,
        "traceability_matrix": str(traceability_path) if traceability_path else None,
        **readiness,
    }
    if team is not None:
        payload["team"] = team
    if postflight is not None:
        payload["postflight"] = postflight
    payload["recorded"] = payload["success"]
    if payload["recorded"]:
        # The record is committed. A broken successor packet must not invite a duplicate record.
        try:
            if readiness["next_section"]:
                from .resume import section_entry

                payload["entry"] = section_entry(planning_dir, readiness["next_section"],
                                                  target_dir=target_dir, profile=args.profile)
            elif not readiness["remaining_sections"]:
                payload.update(_actions.implementation_commands(planning_dir, target_dir=target_dir, profile=args.profile))
        except (OSError, ValueError) as exc:
            payload["entry"] = {"success": False, "error": str(exc),
                                "next_action": "repair next-section context; the preceding record is already saved",
                                "commands": {"retry_context": _actions.command("next-section", "--planning-dir", str(planning_dir))}}
        from . import usage

        def show() -> int:
            # Only a budget makes a record read transcripts, after the state lock; it warns and never blocks.
            if budget := usage.section_report(planning_dir, target_dir, depth, args.section, link=True):
                payload["usage"] = budget
            return _output.print_json(payload, 0)

        return show
    return _output.print_json(payload, 0 if payload["success"] else 1)
