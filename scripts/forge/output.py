"""Forge output."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any
import json
import os
import shlex

from . import policy as _policy
from . import session as _session

def plain_status(success: Any) -> str:
    return "PASS" if bool(success) else "FAIL"


def plural(count: float, noun: str) -> str:
    """The count with its noun, singular when the count shows as 1: "1 file", "2 files", and a float as `:g` shows
    it: "1 second", "0.5 seconds"."""
    shown = f"{count:g}" if isinstance(count, float) else str(count)
    return f"{shown} {noun}{'' if shown == '1' else 's'}"


def pretty_command(command: str | list[str]) -> str:
    if isinstance(command, str):
        return command
    if os.name == "nt":
        from subprocess import list2cmdline

        return list2cmdline(command)
    return shlex.join(command)


def format_dependency_awareness(result, *, scope: str | None = None) -> list[str]:
    """Render the supplied live projection; do not inspect boards or saved records."""
    awareness = result.get("dependency_awareness") if isinstance(result, dict) else None
    if not isinstance(awareness, dict) or awareness.get("status") not in {"observed", "partial", "unavailable"}:
        return []
    label = f"{scope} dependency awareness" if scope else "Dependency awareness"
    lines = [f"{label}: {awareness['status']} (advisory; declared inputs only)"]
    if awareness["status"] == "unavailable":
        reasons = {"offline": "Offline observation; dependency coverage was not checked.",
                   "protocol-v1": "Protocol v1 does not advertise declared inputs.",
                   "no-session": "No current task was selected for dependency observation."}
        if reason := reasons.get(awareness.get("reason")):
            lines.append(f"  {reason}")
        return lines
    for warning in awareness.get("warnings", []):
        peer = f"{warning['name']} ({warning['session_id']})"
        dependency, write = warning["dependency_path"], warning["write_path"]
        if warning["direction"] == "reads_peer_writes":
            line = f"  This task's input {dependency} overlaps {peer}'s reserved write {write}."
        else:
            line = f"  This task's reserved write {write} overlaps {peer}'s input {dependency}."
        lines.append(line + (" [stale reservation]" if warning["stale"] else ""))
        if warning["basis"] == "local_alias" and warning.get("alias_paths"):
            aliases = warning["alias_paths"]
            lines.append(f"    Local alias overlap: input {aliases['dependency']}; write {aliases['write']}.")
        elif warning["basis"] == "local_inode":
            lines.append("    Local inode match in this checkout.")
    unknown = awareness.get("unknown_sessions")
    if type(unknown) is int and unknown >= 0:
        lines.append(f"  Unknown or partial declarations: {unknown} session(s)")
    omitted = awareness.get("omitted_warnings")
    if type(omitted) is int and omitted > 0:
        lines.append(f"  Omitted warnings: {omitted}")
    issues = awareness.get("alias_issues") or {}
    count = issues.get("count")
    if type(count) is int and count > 0:
        lines.append(f"  Alias observations unavailable: {count}")
        if first := issues.get("first"):
            lines.append(f"    {first['session_id']}: {first['path']}")
        if count > 1:
            lines.append(f"    More alias issues: {count - 1}")
    return lines


def _format_context_attribution(payload: dict[str, Any]) -> list[str]:
    attribution = payload.get("context_attribution")
    if not isinstance(attribution, dict):
        return []
    parts = attribution.get("parts")
    if not isinstance(parts, list) or len(parts) > 5:
        return []
    lines = ["Required context contributors:"]
    for part in parts:
        if not isinstance(part, dict) or type(part.get("words")) is not int or part["words"] < 0:
            continue
        path = part.get("path")
        if path is not None and not isinstance(path, str):
            continue
        location = path if path is not None else "Packet heading"
        span = part.get("lines")
        if isinstance(span, list) and len(span) == 2 and all(type(line) is int for line in span):
            location += f":{span[0]}-{span[1]}"
        reason = part.get("reason")
        reason = f" ({reason.replace('_', ' ')})" if isinstance(reason, str) else ""
        lines.append(f"  - {plural(part['words'], 'word')}: {location}{reason}")
        cause = part.get("cause")
        if isinstance(cause, dict) and all(isinstance(cause.get(key), str) for key in ("origin", "link")):
            anchor = cause.get("anchor")
            selection = "whole file" if anchor is None else f"anchor: {anchor}"
            lines.append(f"    Observed link: {cause['origin']} -> {cause['link']} ({selection})")
    for label, key in (("Other required fragments", "omitted_parts"),
                       ("Other required words", "omitted_words"),
                       ("Reserved source-pointer words", "reserved_source_words")):
        value = attribution.get(key)
        if type(value) is int and value >= 0:
            lines.append(f"  {label}: {value}")
    return lines


def format_actions(payload: dict[str, Any]) -> list[str]:
    lines = []
    for label, key in (("Error", "error"), ("Next action", "next_action"), ("Record inputs", "record_inputs")):
        if payload.get(key):
            lines.append(f"{label}: {payload[key]}")
    packet = payload.get("packet") or {}
    error = packet.get("error")
    if error and not (isinstance(error, str) and any(
            isinstance(payload.get(key), str) and error in payload[key] for key in ("error", "next_action"))):
        lines.append(f"Context: {error}")
    lines.extend(_format_context_attribution(payload))
    lines.extend(_format_context_attribution(packet))
    if payload.get("next_command"):
        lines.append(f"Next command: {pretty_command(payload['next_command'])}")
    commands = payload.get("commands")
    if isinstance(commands, dict):
        lines.extend(f"  {name}: {pretty_command(argv)}" for name, argv in commands.items())
    return lines


def format_state_first(payload: dict[str, Any]) -> list[str]:
    lines = [f"{_policy.PRODUCT} STATE-FIRST", f"Status: {plain_status(payload.get('success'))}",
             f"Planning dir: {payload.get('planning_dir')}"]
    if payload.get("goal"):
        lines.append(f"Goal: {payload['goal']}")
    if problems := [*(payload.get("errors") or payload.get("plan_errors") or []),
                    *(f"{name} has no status" for name in payload.get("unsynced_sections") or []),
                    *(f"{name} is no longer in plan.md" for name in payload.get("orphaned_sections") or [])]:
        lines.append("Plan: needs repair")
        lines.extend(f"  - {problem}" for problem in problems)
    for item in payload.get("sections") or []:
        risk = f" (standard evidence: {'; '.join(item['risk'])})" if item.get("risk") else ""
        lines.append(f"  {item['section']}: {item.get('state') or 'no status'}{risk}")
    check = payload.get("last_verification")
    if check:
        binding = {True: "current tree", False: "stale", None: "reported"}[check.get("fresh")]
        lines.append(f"Last verification: {check.get('outcome', 'reported')} ({binding}) {check.get('result') or ''}".rstrip())
    changed = payload.get("changed_since_status") or {}
    if files := [name for key in ("changed", "added", "removed") for name in changed.get(key, [])]:
        lines.append(f"Changed since status: {', '.join(files)}")
    lines.extend(f"Note {note['heading'] or ''}: {note['text']}" for note in payload.get("notes") or [])
    if final := payload.get("final"):
        lines.append(f"Final suite: {final.get('outcome')} {final.get('result') or ''}".rstrip())
    if blocking := (payload.get("postflight") or {}).get("blocking_gates"):
        lines.append(f"Blocking: {', '.join(blocking)}")
    return lines


def format_direct(payload: dict[str, Any]) -> list[str]:
    lines = [f"{_policy.PRODUCT} DIRECT", f"Status: {plain_status(payload.get('success'))}",
             f"Planning dir: {payload.get('planning_dir')}"]
    if payload.get("request"):
        lines.append(f"Request: {payload['request']}")
    if scope := payload.get("scope"):
        risky = f"; risk-term paths: {', '.join(scope['risky_paths'])}" if scope.get("risky_paths") else ""
        lines.append(f"Scope: {scope.get('lines')} of {scope.get('limit')} lines in {plural(len(scope.get('files') or []), 'file')}{risky}")
    for name, step in (payload.get("steps") or {}).items():
        if step:
            state = step.get("outcome") or "recorded"
            lines.append(f"  {name}: {state}{'' if step.get('fresh') else ' (stale)'} {step.get('result') or step.get('notes') or ''}".rstrip())
    lines.extend(f"Note {note['heading'] or ''}: {note['text']}" for note in payload.get("notes") or [])
    if blocking := (payload.get("postflight") or {}).get("blocking_gates"):
        lines.append(f"Blocking: {', '.join(blocking)}")
    return lines


def unproven_summary(section: str, entry: dict[str, Any]) -> str:
    """One line: the section, its outcome and reason, then the requirement or failing check it cites."""
    evidence = entry.get("evidence") if isinstance(entry.get("evidence"), dict) else {}
    cited = [str(evidence["requirement"])] if evidence.get("requirement") else []
    receipt = evidence.get("receipt")
    if isinstance(receipt, dict):
        command = receipt.get("command")
        if not (isinstance(command, list) and all(isinstance(part, str) for part in command)):
            command = "check"
        verdict = (f"timed out after {receipt.get('seconds')} s" if receipt.get("outcome") == "timed_out"
                   else f"exited {receipt.get('exit_code')}")
        cited.append(f"`{pretty_command(command)}` {verdict}")
    return f"{section} {entry.get('outcome')}: {entry.get('reason')}" + (f" [{'; '.join(cited)}]" if cited else "")


def format_attestation(payload: dict[str, Any]) -> list[str]:
    lines = [f"{_policy.PRODUCT} ATTESTATION", f"Status: {plain_status(payload.get('success'))}"]
    if payload.get("statement_path"):
        lines += [f"Statement: {payload['statement_path']}", f"Tree: {payload.get('tree')}",
                  f"Sections: {', '.join(payload.get('sections') or [])}"]
    lines.extend(f"Warning: {warning}" for warning in payload.get("warnings") or [])
    reports = payload.get("statements")
    if isinstance(reports, list):
        lines.append(f"Statements: {len(reports) or 'none'}")
        for report in reports:
            checked = "records rechecked" if report.get("records_checked") else "records not rechecked"
            lines.append(f"  [{plain_status(not report.get('errors'))}] {report.get('statement')} ({checked})")
            lines.extend(f"    error: {error}" for error in report.get("errors") or [])
            lines.extend(f"    warning: {warning}" for warning in report.get("warnings") or [])
    return lines


def format_workflow_details(payload: dict[str, Any]) -> list[str]:
    # Unproven sections lead, so the reader sees what is not done before any progress.
    lines = [f"Unproven: {unproven_summary(section, entry)}" for section, entry in (payload.get("unproven_sections") or {}).items()]
    if "recorded" in payload:
        lines.append(f"Recorded: {'yes' if payload['recorded'] else 'no'}")
    if payload.get("section"):
        lines.append(f"Section: {payload['section']}")
    history = _compatibility_history(payload)
    if history:
        lines.append(f"Compatibility history: {len(history)} prior attempt(s) retained")
    admission = payload.get("admission")
    if isinstance(admission, dict):
        lines.append(f"Admission: {'READY' if admission.get('success') else 'BLOCKED'}")
        if admission.get("blocking_gates"):
            lines.append(f"Blocking: {', '.join(admission['blocking_gates'])}")
    resume = payload.get("resume") or {}
    if resume.get("stage"):
        lines.append(f"Checkpoint: {resume['stage']}")
    for label, key in (("Evidence current", "evidence_current"), ("Verification pending", "verification_pending")):
        if key in resume:
            lines.append(f"{label}: {'yes' if resume[key] else 'no'}")
    for label, key in (("Changed inputs", "changed_inputs"), ("Blocking", "blocking_gates")):
        if resume.get(key):
            lines.append(f"{label}: {', '.join(resume[key])}")
    if resume.get("notes"):
        lines.append(f"Notes: {resume['notes']}")
    lines.extend(format_dependency_awareness(payload.get("team"), scope="Current task"))
    lines.extend(format_actions(payload))
    if isinstance(payload.get("debug"), dict):
        lines.extend(format_debug(payload))
    # Only a next-section entry is a result; a recorded debug or state-first entry has no success of its own.
    entry = payload.get("entry")
    if isinstance(entry, dict) and "success" in entry:
        lines.append(f"Next entry: {'READY' if entry['success'] else 'BLOCKED'}")
        lines.extend(format_dependency_awareness(entry.get("team"), scope="Next entry"))
        lines.extend(format_actions(entry))
    return lines


def format_debug(payload: dict[str, Any]) -> list[str]:
    """The entry just recorded with what its run leaves unproven, the case's symptom and state or why its record is
    unreadable, and its next action unless the payload already leads with it."""
    debug, entry = payload["debug"], payload.get("entry")
    lines = []
    if isinstance(entry, dict) and "id" in entry and "success" not in entry:
        lines.append(f"Recorded: {entry['id']}" + (f" ({entry['outcome']})" if "outcome" in entry else ""))
        if isinstance(run := entry.get("run"), dict):
            lines.append(f"Run: {run.get('outcome')}, exit {run.get('exit_code')}")
        lines.extend(f"Warning: {warning}" for warning in payload.get("warnings") or [])
    symptom = debug.get("symptom") or {}
    lines.append(f"Debug case: {symptom['id']} ({debug['state']}): {symptom['text']}" if symptom
                 else f"Debug case: {debug['state']}")
    if debug.get("error"):
        lines.append(f"Debug record: {debug['error']}")
    if debug["next_action"] != payload.get("next_action"):
        lines.append(f"Debug next: {debug['next_action']}")
    return lines


def pretty_path(payload: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = payload.get(key)
        if value:
            return str(value)
    return None


def summarize_gate(gate: dict[str, Any]) -> str:
    payload = gate.get("payload", {}) if isinstance(gate.get("payload"), dict) else {}
    details: list[str] = []
    for key in ("score", "forge_score"):  # Score gates report both; earlier payloads only forge_score.
        if key in payload:
            details.append(f"score {payload[key]}")
            break
    if payload.get("finding_count"):
        details.append(f"{payload['finding_count']} finding(s)")
    if gate.get("required") is False:
        details.append("advisory")
    detail_text = f" ({', '.join(details)})" if details else ""
    return f"  [{plain_status(gate.get('success'))}] {gate.get('name', 'gate')}{detail_text}"


def pretty_findings(findings: list[dict[str, Any]], limit: int | None = 8) -> list[str]:
    lines: list[str] = []
    for item in findings[:limit]:
        location = f" - {item['path']}" if item.get("path") else ""
        message = f": {item['message']}" if item.get("message") else ""
        lines.append(f"  - {item.get('severity', 'unknown')}: {item.get('code', 'finding')}{message}{location}")
        for key in ("recommendation", "next_action", "next_command", "commands"):
            if item.get(key):
                lines.append(f"    {key}: {item[key]}")
    if limit is not None and len(findings) > limit:
        lines.append(f"  - ... {len(findings) - limit} more finding(s)")
    return lines


def _error_findings(payload: dict[str, Any]) -> list[dict[str, Any]]:
    errors = payload.get("errors", [])
    errors = errors if isinstance(errors, list) else [errors]
    errors = [*errors, payload.get("error")]
    if payload.get("success") is False:
        errors.append(payload.get("message"))
    context = {key: payload[key] for key in ("path", "recommendation", "next_action", "next_command", "commands") if key in payload}
    return [{"severity": "high", "code": payload.get("error_code", "gate-error"), "message": error, **context}
            for error in errors if isinstance(error, str) and error.strip()]


def _compatibility_history(payload: dict[str, Any]) -> list[Any]:
    record = payload.get("record")
    compatibility = record.get("compatibility") if isinstance(record, dict) else None
    attempts = compatibility.get("prior_attempts") if isinstance(compatibility, dict) else None
    return attempts if isinstance(attempts, list) else []


def _current_diagnostics(payload: dict[str, Any]) -> dict[str, Any]:
    if not _compatibility_history(payload):
        return payload
    record = payload["record"]
    return {**payload, "record": {**record, "compatibility": {
        **record["compatibility"], "prior_attempts": [],
    }}}


def _format_diagnostics(payload: dict[str, Any], label: str, *, actions_shown: bool = False) -> list[str]:
    payload = _current_diagnostics(payload)
    pending, findings, errors = [payload], [], []
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            for key in ("findings", "diagnostics"):
                if isinstance(value.get(key), list):
                    findings.extend(value[key])
            errors.extend(_error_findings(value))
            pending.extend(reversed(list(value.values())))
        elif isinstance(value, list):
            pending.extend(reversed(value))
    unique = {json.dumps(item, sort_keys=True): item for item in findings}
    # A plain error can repeat a richer finding, but distinct paths/actions matter.
    contexts = {json.dumps({key: value for key, value in item.items() if key not in ("severity", "code")}, sort_keys=True)
                for item in findings}
    for error in errors:
        context = {key: value for key, value in error.items() if key not in ("severity", "code")}
        if error["code"] != "gate-error" or json.dumps(context, sort_keys=True) not in contexts:
            unique[json.dumps(error, sort_keys=True)] = error

    shown: dict[str, set[str]] = {}
    if actions_shown:
        fields = {"message", "next_action", "next_command", "commands"}
        # A next-step entry or debug record is a dict; an error may name its entry, such as a file, as text.
        entry, debug = (item if isinstance(item := payload.get(key), dict) else {} for key in ("entry", "debug"))
        actions = [(payload, fields), (entry, fields), (debug, fields | {"path"})]
        # format_actions prints only the error from an embedded packet.
        actions.extend((action.get("packet") or {}, {"message"}) for action, _ in list(actions))
        for action, fields in actions:
            for finding in _error_findings({**action, "errors": [], "message": None}):
                shown.setdefault(json.dumps(finding, sort_keys=True), set()).update(fields)
    display = []
    for key, item in unique.items():
        if key in shown:
            item = {field: value for field, value in item.items() if field not in shown[key]}
            if item == {"severity": "high", "code": "gate-error"}:
                continue
        display.append(item)
    if not display:
        return []
    standalone_flight = {"phase", "stage", "gates"}.issubset(payload)
    full_output = (_session._CLI_CONTEXT.get() or {}).get("full_output")
    limit = 8 if payload.get("full_report") and not (standalone_flight or full_output) else None
    return [f"{label}:", *pretty_findings(display, limit=limit)]


def format_flight(payload: dict[str, Any], indent: str = "") -> list[str]:
    title = f"{_policy.PRODUCT} {payload.get('stage', 'flight').upper()}: {str(payload.get('phase', 'workflow')).upper()}"
    lines = [
        f"{indent}{title}",
        f"{indent}Status: {plain_status(payload.get('success'))}   Mode: {payload.get('mode', 'auto')}",
    ]
    for label, key in (
        ("Planning dir", "planning_dir"),
        ("Target dir", "target_dir"),
        ("Plugin root", "plugin_root"),
    ):
        value = payload.get(key)
        if value:
            lines.append(f"{indent}{label}: {value}")
    warnings = payload.get("warnings") or []
    if warnings:
        lines.append(f"{indent}Warnings:")
        lines.extend(f"{indent}  - {warning}" for warning in warnings)
    gates = payload.get("gates") or []
    if gates:
        lines.append(f"{indent}Gates:")
        lines.extend(f"{indent}{summarize_gate(gate)}" for gate in gates)
    blocking = payload.get("blocking_gates") or []
    if blocking:
        lines.append(f"{indent}Blocking: {', '.join(blocking)}")
    provenance = payload.get("provenance")
    if isinstance(provenance, dict):
        lines.append(f"{indent}Provenance: {_provenance_line(provenance)}")
    return lines


def _provenance_line(result: dict[str, Any]) -> str:
    if not result.get("success"):
        return f"not recorded ({result.get('error')})"
    line = f"{result.get('path')} ({str(result.get('digest', ''))[:12]})"
    return f"{line}; {result['warning']}" if result.get("warning") else line


def _next_step_lines(payload: dict[str, Any]) -> list[str]:
    steps = payload.get("next_steps") or []
    return ["Next:", *(f"  - {step}" for step in steps)] if steps else []


def _claude_plugin_line(status: dict[str, Any]) -> str:
    if status.get("registry_error"):
        return f"Claude Code plugin: unreadable registry {status.get('registry_path')}"
    if not status.get("installed"):
        others = len(status.get("other_installs") or [])
        return "Claude Code plugin: not installed" + (f" here ({others} in other projects)" if others else "")
    installs = ", ".join(f"{row.get('version')} ({row.get('scope')})" for row in status.get("installs", []))
    return f"Claude Code plugin: {installs}   Current: {status.get('current')}"


def _quality_heading(payload: dict[str, Any]) -> list[str]:
    lines = [
        f"{_policy.PRODUCT} GATE: {str(payload.get('gate', 'quality')).upper()}",
        f"Status: {plain_status(payload.get('success'))}   Score: {payload.get('score', 'n/a')}   Strict: {payload.get('strict', False)}",
    ]
    path = pretty_path(payload, "planning_dir", "plugin_root", "path")
    if path:
        lines.append(f"Path: {path}")
    return lines


def format_quality(payload: dict[str, Any]) -> list[str]:
    return [*_quality_heading(payload), *(_format_diagnostics(payload, "Findings") or ["Findings: none"])]


def format_setup(payload: dict[str, Any]) -> list[str]:
    phase = "workflow"
    if "split_directories" in payload or "specs_complete" in payload:
        phase = "project"
    elif "review_mode" in payload or "section_progress" in payload and "files_found" in payload:
        phase = "plan"
    elif "sections_dir" in payload and "target_dir" in payload:
        phase = "implement"
    status = "BLOCKED" if (payload.get("admission") or {}).get("success") is False else plain_status(payload.get("success"))
    lines = [
        f"{_policy.PRODUCT}: {phase.upper()}",
        f"Status: {status}   Mode: {payload.get('mode', 'n/a')}",
    ]
    for label, key in (
        ("Planning dir", "planning_dir"),
        ("Sections dir", "sections_dir"),
        ("Target dir", "target_dir"),
        ("State dir", "state_dir"),
        ("State file", "state_path"),
        ("Config", "config_path"),
    ):
        value = payload.get(key)
        if value:
            lines.append(f"{label}: {value}")
    if "resume_label" in payload:
        resume_step = payload.get("resume_step")
        suffix = f" (step {resume_step})" if resume_step is not None else ""
        lines.append(f"Resume: {payload.get('resume_label')}{suffix}")
    if "next_section" in payload:
        lines.append(f"Next section: {payload.get('next_section') or 'none'}")
    warnings = payload.get("warnings") or []
    if warnings:
        lines.append("Warnings:")
        lines.extend(f"  - {warning}" for warning in warnings)
    if isinstance(payload.get("preflight"), dict):
        lines.append("")
        lines.extend(format_flight(payload["preflight"]))
    if isinstance(payload.get("postflight"), dict):
        lines.append("")
        lines.extend(format_flight(payload["postflight"]))
    return lines


def format_usage(usage: Any) -> list[str]:
    """Usage lines per stage, then budget warnings and notes on what could not be counted."""
    if not isinstance(usage, dict):
        return []
    rows = [f"{prefix}{item}" for key, prefix in (("lines", ""), ("warnings", "Warning: "), ("notes", "Note: "))
            if isinstance(usage.get(key), list) for item in usage[key]]
    return ["Usage:", *(f"  {row}" for row in rows)] if rows else []


def format_pretty(payload: dict[str, Any]) -> str:
    diagnostic_label = "Diagnostics"
    if {"phase", "stage", "gates"}.issubset(payload):
        lines = format_flight(payload)
    elif isinstance(payload.get("providers"), list):
        lines = [f"{_policy.PRODUCT} REVIEWERS"]
        for provider in payload["providers"]:
            available = "available" if provider.get("available") else "unavailable"
            lines.append(f"  {provider['provider']}: {available}; authentication: {provider.get('authentication', 'unknown')}")
            cli = provider.get("cli") or {}
            if cli:
                version = f" ({cli['version']})" if cli.get("version") else ""
                lines.append(f"    CLI: {cli.get('status', 'unchecked')}{version}")
                if cli.get("reason"):
                    lines.append(f"    {cli['reason']}")
            if provider.get("login_argv"):
                lines.append(f"    Login: {pretty_command(provider['login_argv'])}")
        for reviewer in payload.get("api_reviewers", []):
            state = "set" if reviewer["credential_configured"] else "unset"
            lines.append(f"  {reviewer['provider']}: {reviewer['credential_env']} {state}; authentication: unchecked")
            if reviewer.get("endpoint_env"):
                setting = "configured" if reviewer["endpoint_configured"] else "missing or invalid"
                lines.append(f"    {reviewer['endpoint_env']}: {setting}")
        for reviewer in payload.get("local_reviewers", []):
            address = reviewer.get("address") or "invalid loopback address"
            lines.append(f"  {reviewer['provider']}: {address}; local server unchecked")
        if payload.get("note"):
            lines.append(payload["note"])
    elif payload.get("schema") == "forge-provider-review-v1":
        transport = payload.get("transport")
        model_default = {"api": "required", "local": "required", "adapter": "adapter default"}.get(transport, "native default")
        lines = [f"{_policy.PRODUCT} PROVIDER REVIEW", f"Request: {plain_status(payload.get('success'))}",
                 f"Provider: {payload.get('provider')}",
                 f"Requested model: {payload.get('requested_model') or model_default}",
                 f"Observed models: {', '.join(payload.get('observed_models') or []) or 'unreported'}",
                 f"Model identity: {payload.get('model_identity', 'unreported')}"]
        if transport:
            lines.append(f"Transport: {transport}")
        for key, label in (("failure_kind", "Failure"), ("recovery", "Recovery"), ("provider_error", "Provider error"),
                           ("termination_error", "Process cleanup")):
            if payload.get(key):
                lines.append(f"{label}: {payload[key]}")
        if payload.get("output"):
            lines.append(f"Review: {payload['output']}")
        if payload.get("login_argv"):
            lines.append(f"Login: {pretty_command(payload['login_argv'])}")
    elif payload.get("operation") == "update-check":
        lines = [
            f"{_policy.PRODUCT} UPDATE CHECK",
            f"Status: {plain_status(payload.get('success'))}   Restart required: {payload.get('restart_required', False)}",
            f"Host: {payload.get('host')}",
            f"Codex config: {payload.get('config_path')}",
            f"Codex home: {payload.get('codex_home')}",
            f"Plugin root: {payload.get('plugin_root')}",
            f"Network policy: {payload.get('network_policy')}",
        ]
        cache = payload.get("cache") or {}
        if cache:
            lines.append(f"Codex cache: {cache.get('path')}   Current: {cache.get('current')}")
        config = payload.get("config") or {}
        if config:
            lines.append(f"Codex config current: {config.get('current')}")
        if isinstance(payload.get("claude"), dict):
            lines.append(_claude_plugin_line(payload["claude"]))
        lines.extend(_next_step_lines(payload))
    elif payload.get("operation") in {"install-codex", "self-update"}:
        lines = [
            f"{_policy.PRODUCT} SELF UPDATE" if payload.get("operation") == "self-update" else f"{_policy.PRODUCT} INSTALL",
            f"Status: {plain_status(payload.get('success'))}   Changed: {payload.get('changed', False)}",
            f"Codex config: {payload.get('config_path')}",
            f"Codex home: {payload.get('codex_home')}",
            f"Plugin root: {payload.get('plugin_root')}",
            f"Plugin: {payload.get('plugin')}",
        ]
        cache = payload.get("cache") or {}
        if cache:
            lines.append(f"Codex cache: {cache.get('path')}   Changed: {cache.get('changed')}")
        verification = payload.get("verification") or {}
        if verification:
            lines.append(f"Verification: {verification.get('status')}")
        if payload.get("backup_path"):
            lines.append(f"Backup: {payload.get('backup_path')}")
        if payload.get("dry_run"):
            lines.append("Mode: dry run")
        lines.extend(_next_step_lines(payload))
    elif "forge_score" in payload:
        lines = [
            f"{_policy.PRODUCT} SCORE",
            f"Status: {plain_status(payload.get('success'))}   Score: {payload.get('forge_score')}   Grade: {payload.get('grade', 'n/a')}",
            f"Planning dir: {payload.get('planning_dir')}",
        ]
        components = payload.get("components") or {}
        if components:
            lines.append("Components:")
            lines.extend(f"  - {key}: {value}" for key, value in components.items())
    elif "commands" in payload and isinstance(payload.get("commands"), list):
        phase_filter = payload.get("phase_filter") or "all"
        lines = [
            f"{_policy.PRODUCT} COMMANDS",
            f"Phase: {phase_filter}",
        ]
        grouped: dict[str, list[dict[str, Any]]] = {}
        for item in payload.get("commands", []):
            grouped.setdefault(str(item.get("phase", "utility")), []).append(item)
        for phase in sorted(grouped):
            lines.append("")
            lines.append(phase.upper())
            for item in grouped[phase]:
                aliases = item.get("aliases") or []
                alias_text = f" (aliases: {', '.join(aliases)})" if aliases else ""
                lines.append(f"  - {item.get('name')}{alias_text}: {item.get('summary', '')}")
                lines.extend(f"      {example}" for example in item.get("examples", []))
    elif "gate" in payload:
        lines = _quality_heading(payload)
        diagnostic_label = "Findings"
        if isinstance(payload.get("claude_plugin"), dict):
            lines.extend([f"Host: {payload.get('host')}", _claude_plugin_line(payload["claude_plugin"]),
                          *_next_step_lines(payload)])
    elif "results" in payload and "plugin_root" in payload:
        lines = [
            f"{_policy.PRODUCT} RELEASE CHECK",
            f"Status: {plain_status(payload.get('success'))}",
            f"Plugin root: {payload.get('plugin_root')}",
            "Commands:",
        ]
        for result in payload.get("results", []):
            lines.append(f"  [{plain_status(result.get('returncode') == 0)}] {result.get('command')}")
    elif "statement_path" in payload or "statements" in payload:
        lines = format_attestation(payload)
        # Each statement's problems are listed under it; diagnostics keep only the command's own refusal.
        payload = {key: value for key, value in payload.items() if key != "statements"}
    elif payload.get("mode") == "state-first":
        lines = format_state_first(payload)
    elif payload.get("mode") == "direct":
        lines = format_direct(payload)
    elif any(key in payload for key in ("preflight", "postflight", "resume_label", "next_section")):
        lines = format_setup(payload)
    elif "fix_loop" in payload:  # review-findings check and confirm
        lines = [f"{_policy.PRODUCT} REVIEW FINDINGS", f"Status: {plain_status(payload.get('success'))}",
                 f"Fix loop: {', '.join(payload['fix_loop']) or 'none'}"]
        lines += [f"{status.capitalize()}: {', '.join(payload[status])}" for status in ("supported", "confirmed")
                  if isinstance(payload.get(status), list) and payload[status]]
        lines += [f"Unsupported {item['id']}: {', '.join(item['reasons'])}: {item['summary']}"
                  for item in payload.get("unsupported") or []]
        if payload.get("finding"):
            lines.append(f"Finding {payload['finding']}: {payload.get('status')} after a check that "
                         f"{payload.get('outcome')} with exit code {payload.get('exit_code')}")
            lines += ["Check output:", *(f"  {line}" for line in payload["output_tail"])] if payload.get("output_tail") else []
        if payload.get("unread_items"):
            lines.append(str(payload["unread_items"]))
        if payload.get("record_path"):
            lines.append(f"Record path: {payload['record_path']}")
    elif isinstance(payload.get("exhibit"), dict):  # usertest-exhibit
        item = payload["exhibit"]
        lines = [f"{_policy.PRODUCT} RUNTIME EXHIBIT", f"Status: {plain_status(payload.get('success'))}",
                 (f"Exhibit {item.get('id')}: {item.get('name')} ({item.get('kind')}) for "
                  f"{', '.join(item.get('requirements') or [])} at commit {str(item.get('commit'))[:12]}"),
                 f"Record path: {payload.get('record_path')}", str(payload.get("note", ""))]
    elif "packet_path" in payload:  # review-packet
        lines = [f"{_policy.PRODUCT} REVIEW PACKET", f"Status: {plain_status(payload.get('success'))}",
                 f"Packet: {payload['packet_path']}"]
        if payload.get("exhibits_not_here"):
            lines.append(f"Exhibits not here: {', '.join(payload['exhibits_not_here'])}")
        if isinstance(bundle := payload.get("bundle"), dict):
            lines += [f"Bundle: {bundle.get('path')} ({plural(len(bundle.get('exhibits') or []), 'exhibit')})",
                      f"Unscanned: {', '.join(bundle.get('unscanned') or []) or 'none'}", str(bundle.get("note", ""))]
    elif "next_action" in payload:
        lines = [
            f"{_policy.PRODUCT} STATUS",
            f"Status: {plain_status(payload.get('success'))}",
            f"Planning dir: {payload.get('planning_dir')}",
        ]
        progress = payload.get("section_progress", {})
        if progress:
            if payload.get("scaffold_unfinished"):
                lines.extend(["Plan: DRAFT", f"Section files: {progress.get('progress', 'n/a')} present"])
            else:
                lines.append(f"Sections: {progress.get('progress', 'n/a')} ({progress.get('state', 'unknown')})")
    else:
        lines = [_policy.PRODUCT, f"Status: {plain_status(payload.get('success', True))}"]
        # Refusals list what to act on, such as dirty paths or sections still to record.
        for key in ("planning_dir", "output", "state_path", "path", "record_path", "paths", "remaining_sections",
                    "pending_sections"):
            if value := payload.get(key):
                shown = ", ".join(map(str, value)) if isinstance(value, list) else value
                lines.append(f"{key.replace('_', ' ').title()}: {shown}")
    lines.extend(format_workflow_details(payload))
    lines.extend(format_usage(payload.get("usage")))
    if "required_words" in payload and "max_words" in payload:
        lines.append(f"Context words: {payload['required_words']} required; {payload['max_words']} budget")
    diagnostics = _format_diagnostics(payload, diagnostic_label, actions_shown=True)
    lines.extend(diagnostics or (["Findings: none"] if diagnostic_label == "Findings" else []))
    if gaps := payload.get("coverage_gaps"):
        lines.append("Missing requirement coverage:")
        lines.extend(f"  - {requirement}: {', '.join(missing)}"
                     for requirement, missing in gaps.items())
    if isinstance(payload.get("content"), str) and payload["content"]:
        lines.extend(["", payload["content"].rstrip()])
    if payload.get("full_report"):
        lines.append(f"Full report: {payload['full_report']}")
    if payload.get("full_report_error"):
        lines.append(payload["full_report_error"])
    return "\n".join(lines)


def failure_summary(payload: dict[str, Any], *, pretty: bool = False) -> dict[str, Any]:
    """Deduplicate findings only after saving the complete machine report."""
    import tempfile

    report = None
    try:
        descriptor, name = tempfile.mkstemp(prefix=f"{_policy.PRODUCT}-report-", suffix=".json")
        report = Path(name)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
    except OSError:
        if report is not None:
            try:
                report.unlink(missing_ok=True)
            except OSError:
                pass
        return {**payload, "full_report_error": "Could not save the full report; all evidence is included inline."}
    diagnostics, indexes = [], {}

    def remember(finding):
        key = json.dumps(finding, sort_keys=True)
        if key not in indexes:
            indexes[key] = len(diagnostics)
            diagnostics.append(finding)
        return indexes[key]

    def gate_summary(gate):
        if gate.get("success") is not False or not isinstance(gate.get("payload"), dict):
            return gate
        body = gate["payload"]
        # Keep actions and operative scope inline, such as the sealed files to restore or the surviving mutants to
        # kill; derived metrics remain in the report.
        keep = {"error", "error_code", "errors", "message", "recommendation", "path", "files", "owned_paths",
                "content", "next_action", "next_command", "commands", "pending_sections", "unknown_predecessors",
                "incomplete_predecessors", "score", "forge_score", "finding_count", "finding_refs", "output",
                "edited", "extra", "copies", "survivors", "threshold", "unmutated"}
        summary = {key: value for key, value in body.items() if key in keep}
        pending, refs = [body], []
        while pending:
            item = pending.pop()
            if isinstance(item, dict):
                refs.extend(item.get("finding_refs", []))
                pending.extend(item.values())
            elif isinstance(item, list):
                pending.extend(item)
        if refs:
            summary["finding_refs"] = sorted(set(refs))
        # Unknown non-quality failures retain their payload instead of guessing its schema.
        return {**gate, "payload": summary if refs else body}

    def compact(value):
        if isinstance(value, list):
            return [compact(item) for item in value]
        if not isinstance(value, dict):
            return value
        result = {key: compact(item) for key, item in value.items() if key != "findings"}
        if isinstance(value.get("findings"), list):
            result["finding_refs"] = list(dict.fromkeys(remember(finding) for finding in value["findings"]))
        elif "findings" in value:
            result["findings"] = value["findings"]
        for finding in _error_findings(value):
            result.setdefault("finding_refs", []).append(remember(finding))
        if isinstance(result.get("gates"), list):
            result["gates"] = [gate_summary(gate) for gate in result["gates"]]
        return result

    summary = compact(_current_diagnostics(payload) if pretty else payload)
    history = _compatibility_history(payload) if pretty else []
    if history:
        # Keep the count/evidence, without promoting historical failures as current.
        summary["record"]["compatibility"]["prior_attempts"] = history
    return {**summary, "diagnostics": diagnostics, "full_report": str(report),
            "output_schema": "forge-flight-summary-v1"}


def error_fields(exc: Exception) -> dict[str, str]:
    """The failure message, plus its stable code when the error defines one."""
    code = getattr(exc, "code", None)
    return {"error": str(exc), **({"error_code": code} if isinstance(code, str) else {})}


AGENT_VIEW_COMMANDS = frozenset({"plan-setup", "status", "implement-setup", "next-section", "implement-record-section",
                                 "implement-progress", "implement-reanchor", "implement-verify", "preflight",
                                 "postflight"})
# Inputs the agent already passed, readiness bookkeeping and saved records; --full-output keeps them.
_AGENT_ECHOES = frozenset({
    "artifacts_created", "completed_sections", "config_path", "files", "git", "initial_file",
    "integration_verification", "path", "phase", "plan_artifacts", "plugin_root", "record", "record_inputs",
    "record_options", "resume_step", "section_progress", "sections_dir", "seconds", "source", "stage", "state_dir",
    "state_path", "stderr_bytes", "stderr_truncated", "stdout_bytes", "stdout_truncated", "target_dir"})
_PATH_KEYS = frozenset({"files_found", "integration_receipt_path", "planning_dir", "receipt_path", "reviews"})
_NEXT_COMMANDS = ("retry_context", "activate", "amend", "reanchor", "verify_baseline", "verify_candidate",
                  "verify_section", "verify_integration", "verify_plan", "postflight")
_WORKFLOW_COMMANDS = frozenset({*_NEXT_COMMANDS, "record", "implement_after_pass"})
_FLIGHTS = ("preflight", "postflight", "admission")
_OWN_FORMATS = frozenset({"direct", "state-first", "detached-frozen"})
PACKET_SENT = "sent with the previous setup or record entry; next-section repeats it"


def _relative(value: Any, roots: tuple[str, ...]) -> Any:
    """Shorten absolute paths under the working directory, where returned commands run."""
    if isinstance(value, dict):
        return {key: _relative(item, roots) for key, item in value.items()}
    if isinstance(value, list):
        return [_relative(item, roots) for item in value]
    if not isinstance(value, str) or not os.path.isabs(value):
        return value
    for root in roots:
        prefix = root.rstrip(os.sep) + os.sep
        if value == root or value.startswith(prefix):
            value = value[len(prefix):] or "."
            break
    # Git Bash drops unquoted backslashes; it and PowerShell both accept forward slashes.
    return value.replace(os.sep, "/") if os.name == "nt" else value


def shell_command(argv: list[str], roots: tuple[str, ...] = ()) -> str:
    interpreter, launcher, *args = argv
    # The check after -- stays byte-identical: a compatibility candidate must repeat its baseline exactly.
    split = args.index("--") if "--" in args else len(args)
    args = [*_relative(args[:split], roots), *args[split:]]
    # Keep the launcher absolute and double-quoted as documented, so host pre-approvals match it.
    quoted = shlex.quote(launcher) if os.name != "nt" and set(launcher) & set('"$`\\') else f'"{launcher}"'
    return f"{interpreter} {quoted} {shlex.join(args)}"


def _omitted(key: str, item: Any, value: dict[str, Any]) -> bool:
    """Echoes, empty values and states that ask nothing of the agent."""
    if key in _AGENT_ECHOES or item is None or item in ("", [], {}):
        return True
    if key in {"stdout_tail", "stderr_tail"}:
        return value.get("outcome") == "passed"
    if key == "ready_sections":
        return isinstance(item, list) and len(item) < 2  # One is next_section; several can run in parallel.
    if key == "compatibility":
        return isinstance(item, dict) and not item.get("stage") and not item.get("error")
    if key == "scaffold":
        return isinstance(item, dict) and not item.get("created") and not item.get("unfinished")
    return False


def _agent_entry(value: dict[str, Any], roots: tuple[str, ...], *, repeat_packet: bool) -> dict[str, Any]:
    view: dict[str, Any] = {}
    for key, item in value.items():
        if _omitted(key, item, value):
            continue
        if key == "commands" and isinstance(item, dict) and set(item) <= _WORKFLOW_COMMANDS:
            chosen = next((name for name in _NEXT_COMMANDS if name in item), None)
            if chosen:
                view["next_command"] = shell_command(item[chosen], roots)
            continue
        if key == "packet" and isinstance(item, dict) and item.get("success") is not False:
            # With one ready section, the setup or record entry before activation already sent this packet.
            sent = repeat_packet and not value.get("resume") and len(value.get("ready_sections") or []) < 2
            item = PACKET_SENT if sent else {"content": item.get("content")}
        elif key in _FLIGHTS and isinstance(item, dict):
            item = _agent_entry(item, roots, repeat_packet=False)
            if (item.get("success") is True and not item.get("gates")
                    and all(warning in (value.get("warnings") or []) for warning in item.get("warnings", []))):
                continue
        elif key == "entry" and isinstance(item, dict):
            item = _agent_entry(item, roots, repeat_packet=False)
        elif key == "gates" and isinstance(item, list):
            item = [gate for gate in item if not isinstance(gate, dict) or gate.get("success") is not True]
            if not item:
                continue
        elif key == "event" and isinstance(item, dict):
            # The event repeats the agent's own progress input; only an unrecognized section is news.
            if not item.get("snapshot_error"):
                continue
            item = {"snapshot_error": item["snapshot_error"]}
        elif key == "files_found" and isinstance(item, dict):
            roles: dict[str, list[str]] = {}
            for name, path in item.items():
                roles.setdefault(path, []).append(name)
            item = {"+".join(names): path for path, names in roles.items()}
        view[key] = _relative(item, roots) if key in _PATH_KEYS else item
    return view


def agent_view(payload: dict[str, Any], *, repeat_packet: bool = False) -> dict[str, Any]:
    """Successful workflow JSON for agent hosts: decisions, blocking findings and one next command."""
    commands = payload.get("commands")
    # Direct, state-first, detached and team payloads keep the fields their own references document.
    if (payload.get("mode") in _OWN_FORMATS or payload.get("workflow") in _OWN_FORMATS
            or isinstance(commands, dict) and not set(commands) <= _WORKFLOW_COMMANDS):
        return payload
    try:
        cwd = os.getcwd()
    except OSError:  # A deleted working directory leaves every path absolute.
        roots: tuple[str, ...] = ()
    else:
        roots = tuple(dict.fromkeys((cwd, os.path.realpath(cwd))))
    return _agent_entry(payload, roots, repeat_packet=repeat_packet)


def print_json(payload: dict[str, Any], exit_code: int = 0,
               text: Callable[[dict[str, Any]], list[str]] | None = None) -> int:
    """Print JSON, or text with --pretty: `text` renders a payload `format_pretty` does not know."""
    streams = _session._GATE_STREAMS.get()
    context = _session._CLI_CONTEXT.get()
    pretty = context["pretty"] if context is not None else _session.PRETTY_OUTPUT
    view = (context or {}).get("agent_view")
    flights = [payload, payload.get("preflight"), payload.get("postflight")]
    if pretty:
        flights.append(payload.get("admission"))
    if (streams is None and not (context or {}).get("full_output")
            and any(isinstance(item, dict) and item.get("success") is False and "gates" in item for item in flights)):
        payload = failure_summary(payload, pretty=pretty)
    elif streams is None and view is not None and payload.get("success") is True:
        payload = agent_view(payload, repeat_packet=view["repeat_packet"])
    if streams is None and pretty:
        print("\n".join(text(payload)) if text else format_pretty(payload))
    else:
        print(json.dumps(payload, sort_keys=True, separators=(",", ":")), file=streams[0] if streams else None)
    return exit_code


def compact_values(values: list[str], label: str, limit: int = 2) -> str | None:
    if not values:
        return None
    shown = values[:limit]
    suffix = f", +{len(values) - limit} more" if len(values) > limit else ""
    rendered = ", ".join(f"`{Path(item).name if label == 'review' else item}`" for item in shown)
    return f"{label}: {rendered}{suffix}"
