"""Usage lines: tokens and wall time per stage, read from the host's own session transcripts."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable
import errno
import json
import os
import re
import sys

from . import hosts as _hosts
from . import storage as _storage

if TYPE_CHECKING:  # Transcript parsers load only when lines are read, never on a command's hot path.
    from .build_measurements import Request

# Session links live in the Git common dir, shared by a clone's worktrees and never committed. Where `.git` refuses
# writes, as in Codex's sandbox, they live in a folder of the plan that tells Git to ignore it.
STORE = "nicodeen-usage.json"
LOCAL = Path("implementation/verification/usage")
CONFIG = ".nicodeen/config.json"
PLAN_CONFIGS = ("zagrosi_plan_config.json", "deep_plan_config.json")
PLAN_FILES = (*PLAN_CONFIGS, "sections/index.md", "status.json")  # Any of them makes a directory a plan to link.
SESSION_VARIABLES = {"claude": "CLAUDE_CODE_SESSION_ID", "codex": "CODEX_THREAD_ID"}
SESSION_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
# Commands that act on a plan; viewers such as `status` never link their session.
LINKING = frozenset({("workflows", "deep_plan_setup"), ("workflows", "deep_implement_setup"),
                     ("scheduling", "implement_progress"), ("verification", "implement_verify"),
                     ("workflows", "deep_implement_record_section"), ("direct", "run"), ("flights", "postflight")})
LINK_WAIT_SECONDS = 2.0
ROLE_PLUGINS = frozenset({"nicodeen", "zagrosi-forge", "forge"})
UNLINKED = "unavailable: no host session is linked to this plan"
# Transcripts and plan records are data this code does not control: a shape they should not have becomes a
# note, never a failure of the command that shows the lines.
# Python 3.11 to 3.13 raise RecursionError for JSON nested too deep.
DATA_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError)


@dataclass(frozen=True)
class Stage:
    label: str
    start: datetime
    end: datetime | None  # None while the stage is open.
    sections: tuple[str, ...] = ()


def _moment(value: Any) -> datetime | None:
    from .build_measurements import _moment as moment

    return moment(value)


def _session() -> tuple[str, str] | None:
    """The host and session ID running this command, when a supported host names a well-formed one."""
    host = _hosts.detect_host()
    session = os.environ.get(SESSION_VARIABLES[host], "") if host in SESSION_VARIABLES else ""
    return (host, session) if SESSION_RE.fullmatch(session) else None


def link(args: Any) -> None:
    """Remember which host session ran a plan command, so its transcript can be found later."""
    if tuple(args.handler) not in LINKING or getattr(args, "implementation_root", None):
        return
    if args.handler[1] == "postflight" and getattr(args, "phase", None) != "implement":
        return
    from .team_workflow import planning_from_args

    try:
        if (planning := planning_from_args(args)) is not None:
            target = getattr(args, "target_dir", None)
            link_plan(planning, _storage.resolve_path(target) if target else None)
    except DATA_ERRORS as exc:
        print(f"nicodeen: usage link skipped: {exc}", file=sys.stderr)


def link_plan(planning: Path, target: Path | None) -> None:
    """Add this host session to a plan's links; a session already linked writes nothing."""
    current = _session()
    if current is None or not any((planning / name).is_file() for name in PLAN_FILES):
        return
    store = _store(planning, target)
    if store is None or current in _links(planning, store):
        return
    try:
        _add(store, planning, current)
    except OSError as exc:
        # Only a `.git` that refuses writes moves the link; any other failure is reported.
        if not (isinstance(exc, PermissionError) or exc.errno == errno.EROFS) or store.is_dir():
            raise
        local = planning / LOCAL
        local.mkdir(parents=True, exist_ok=True)
        if not (ignore := local / ".gitignore").is_file():
            ignore.write_text("*\n", encoding="utf-8")  # Ignores the whole folder, this file included.
        _add(local / STORE, planning, current)


def _common_dir(folder: Path | None) -> Path | None:
    """The Git common dir holding the folder, read with repository variables dropped; None outside Git."""
    if folder is None or not folder.is_dir():
        return None
    from .provenance import git_bytes  # Drops GIT_DIR and the like, which name another repository; pipes only.

    # No --path-format: Git before 2.31 would echo it. A relative answer is relative to the folder.
    output = git_bytes(folder, "rev-parse", "--git-common-dir", check=False)
    if output is None:
        return None  # Outside Git.
    # Git ends the path with one LF; os.fsdecode keeps bytes no encoding names, so the path opens again.
    path = output.removesuffix(b"\n")
    if not path or not (common := (folder / os.fsdecode(path)).resolve()).is_dir():
        raise ValueError("Git named no Git directory that opens as a folder")
    return common


def _target(planning: Path) -> Path:
    """The target a plan's records name; before implementation, the current directory."""
    from . import direct, mutable_inputs, state_first

    mode = _mode(planning)
    if mode == "plan":
        return mutable_inputs.target_directory(planning)
    return state_first.target_dir(planning, direct.load(planning) if mode == "direct" else state_first.load_status(planning))


def _store(planning: Path, target: Path | None) -> Path | None:
    """The link store in the Git common dir of the plan, else of its target; None outside Git."""
    common = _common_dir(planning) or _common_dir(target if target is not None else _target(planning))
    return common / STORE if common else None


def _add(store: Path, planning: Path, current: tuple[str, str]) -> None:
    def add(saved: Any) -> None:
        plans = saved.setdefault("plans", {}) if isinstance(saved, dict) else None
        rows = plans.setdefault(str(planning.resolve()), []) if isinstance(plans, dict) else None
        if not isinstance(rows, list):
            raise ValueError(f"{store.name} must map each plan to a list of sessions")
        if not any(isinstance(row, dict) and (row.get("host"), row.get("session")) == current for row in rows):
            rows.append({"host": current[0], "session": current[1], "linked_at": _storage.now_iso()})

    _storage.update_json_locked(store, lambda: {"version": 1, "plans": {}}, add, timeout_seconds=LINK_WAIT_SECONDS)


def _links(planning: Path, store: Path | None) -> list[tuple[str, str]]:
    """Sessions linked to this plan, in the Git common dir and in the plan's own ignored folder."""
    key = str(planning.resolve())
    links: list[tuple[str, str]] = []
    for path in (store, planning / LOCAL / STORE):
        saved = _storage.load_json(path) if path is not None and path.exists() else {}
        plans = saved.get("plans") if isinstance(saved, dict) else None
        rows = plans.get(key) if isinstance(plans, dict) else None
        for row in rows if isinstance(rows, list) else ():
            pair = (row.get("host"), row.get("session")) if isinstance(row, dict) else (None, None)
            if pair[0] in SESSION_VARIABLES and isinstance(pair[1], str) and SESSION_RE.fullmatch(pair[1]) and pair not in links:
                links.append(pair)
    return links


def _role(path: Path) -> str:
    """Claude Code names each subagent's type beside its transcript; nicodeen's own agents read as their role."""
    try:
        kind = _storage.load_json(path.with_suffix(".meta.json")).get("agentType")
    except DATA_ERRORS:
        kind = None
    kind = " ".join(kind.split()) if isinstance(kind, str) else ""
    if not kind:
        return "subagent"
    plugin, _, name = kind.rpartition(":")
    return name.removeprefix("forge-") or "subagent" if plugin in ROLE_PLUGINS else kind


def _codex_files(threads: set[str], since: float) -> tuple[dict[str, list[Path]], set[str]]:
    """Rollouts of the linked Codex threads and of the threads they spawned, and which threads were spawned.

    A spawned thread that ran a plan command itself is linked too, yet it still reads as a subagent.
    """
    from .codex_config import default_codex_config_path

    root = default_codex_config_path().parent
    files: dict[str, list[Path]] = defaultdict(list)
    parents: dict[str, str] = {}
    for folder in (root / "sessions", root / "archived_sessions"):
        for path in sorted(folder.rglob("rollout-*.jsonl")) if folder.is_dir() else ():
            thread = path.stem[-36:]
            try:
                if thread not in threads and path.stat().st_mtime < since:
                    continue  # Older than the plan, so not spawned for it.
                with path.open(encoding="utf-8", errors="replace") as stream:
                    meta = json.loads(stream.readline())
                parent = meta["payload"]["source"]["subagent"]["thread_spawn"]["parent_thread_id"]
            except DATA_ERRORS:
                parent = None
            files[thread].append(path)
            if isinstance(parent, str):
                parents[thread] = parent
    known, found = set(threads), True
    while found:  # Children may spawn children of their own.
        found = False
        for thread, parent in parents.items():
            if parent in known and thread not in known:
                known.add(thread)
                found = True
    return {thread: files[thread] for thread in known if thread in files}, {
        thread for thread in known if parents.get(thread) in known}


def _transcripts(links: list[tuple[str, str]], since: float) -> tuple[list[tuple[str, str, Path]], int]:
    """(host, role, path) per transcript file, role "" for a linked session's own, and links without one here."""
    files: list[tuple[str, str, Path]] = []
    missing = 0
    claude_root = _hosts.claude_config_dir() / "projects"
    threads = {session for host, session in links if host == "codex"}
    codex, spawned = _codex_files(threads, since) if threads else ({}, set())
    for host, session in links:
        if host == "claude":
            found = sorted(claude_root.glob(f"*/{session}.jsonl"))
            files += [("claude", "", path) for path in found]
            files += [("claude", _role(path), path)
                      for path in sorted(claude_root.glob(f"*/{session}/subagents/agent-*.jsonl"))]
        else:
            found = codex.get(session, [])
        if not found:
            missing += 1
    files += [("codex", "subagent" if thread in spawned else "", path)
              for thread, paths in codex.items() for path in paths]
    return files, missing


def _json(path: Path) -> dict[str, Any]:
    """A plan record, or {} before it exists; a damaged one raises, so the lines say why they are missing."""
    if not path.exists():
        return {}
    value = _storage.load_json(path)
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must hold a JSON object")
    return value


def _sequence(start: datetime, closed: dict[str, datetime], remaining: list[str], finish: datetime | None,
              began: dict[str, datetime], now: datetime) -> list[Stage]:
    """Sections in the order they closed, then the next open section or Finish; parallel sections merge."""
    stages: list[Stage] = []
    for name, end in sorted(closed.items(), key=lambda item: item[1]):
        end = max(end, start)
        label, first, names = name, start, (name,)
        # Work that began before the previous stage ended ran beside it, so those sections share one stage.
        while stages and (prior := stages[-1]).end and min(
                (began[n] for n in names if n in began), default=end) < prior.end:
            stages.pop()
            label, first, names = f"{prior.label} + {label}", prior.start, prior.sections + names
        stages.append(Stage(label, first, end, names))
        start = end
    if remaining:
        stages.append(Stage(f"{remaining[0]} (open)", start, None, (remaining[0],)))
    else:
        stages.append(Stage("finish", start, finish if finish and finish >= start else now))
    return stages


def _ordinary_stages(planning: Path, now: datetime) -> list[Stage]:
    from . import markdown, policy, state

    config = _json(planning / "zagrosi_plan_config.json") or _json(planning / "deep_plan_config.json")
    plan_start = _moment(config.get("created_at"))
    if plan_start is None:
        return []
    implementation = _json(state.implementation_state_path(planning))
    started = _moment(implementation.get("created_at"))
    if started is None:
        return [Stage("plan (open)", plan_start, None)]
    closed: dict[str, datetime] = {}
    for group in ("completed_sections", "pending_sections"):
        records = implementation.get(group)
        for name, record in records.items() if isinstance(records, dict) else ():
            if isinstance(record, dict) and (at := _moment(record.get("completed_at"))):
                closed.setdefault(name, at)
    progress = next((path for name in policy.PROGRESS_FILES if (path := planning / "implementation" / name).exists()), None)
    events = _json(progress).get("events") if progress else None
    began: dict[str, datetime] = {}
    latest: dict[str, tuple[Any, datetime]] = {}
    for event in events if isinstance(events, list) else ():
        name = event.get("section") if isinstance(event, dict) else None
        if isinstance(name, str) and (at := _moment(event.get("timestamp"))):
            began[name] = min(began.get(name, at), at)
            latest[name] = (event.get("stage"), at)
    for name, (stage, at) in latest.items():
        # As status reads it: a latest outcome of blocked or disputed ends an unrecorded section until reopened.
        if stage in state.UNPROVEN_OUTCOMES:
            closed.setdefault(name, at)
    index = planning / "sections" / "index.md"
    # Only the section order matters here, so a plan still being repaired keeps its lines.
    manifest = (markdown.parse_numbered_manifest(_storage.read_text(index), "SECTION_MANIFEST", policy.SECTION_RE,
                                                 prefix="section-")[0] if index.is_file() else [])
    for name in manifest:
        receipt = _json(planning / "implementation" / "verification" / f"{name}.json")
        if at := _moment(receipt.get("started_at")):
            began[name] = min(began.get(name, at), at)
    finish = _moment(_json(planning / "implementation" / "provenance.json").get("recorded_at"))
    return [Stage("plan", plan_start, max(started, plan_start)),
            *_sequence(max(started, plan_start), closed, [n for n in manifest if n not in closed], finish, began, now)]


def _state_first_stages(planning: Path, now: datetime) -> list[Stage]:
    from . import state_first

    status = state_first.load_status(planning)
    start = _moment(status.get("created_at"))
    if start is None:
        return []
    # A section reopened after it was done keeps its old completed_at, so its state says whether it is closed.
    closed = {name: at for name, entry in status["sections"].items()
              if isinstance(entry, dict) and entry.get("state") == "done" and (at := _moment(entry.get("completed_at")))}
    final = status.get("final")
    finish = _moment(final.get("finished_at")) if isinstance(final, dict) else None
    return _sequence(start, closed, [name for name in status["sections"] if name not in closed], finish, {}, now)


def _direct_stages(planning: Path, now: datetime) -> list[Stage]:
    from . import direct

    record = direct.load(planning)
    start = _moment(record.get("created_at"))
    review = record.get("review")
    end = _moment(review.get("at")) if isinstance(review, dict) else None
    return [Stage("direct", start, end if end and end >= start else now)] if start else []


def _mode(planning: Path) -> str:
    from . import direct, state_first

    return "direct" if direct.active(planning) else "state-first" if state_first.active(planning) else "plan"


def _stages(planning: Path, now: datetime) -> list[Stage]:
    """The plan's stages; Finish and a Direct record end now until their own record closes them."""
    mode = _mode(planning)
    return (_direct_stages if mode == "direct" else _state_first_stages if mode == "state-first"
            else _ordinary_stages)(planning, now)


def _wall(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60:02d}s"
    return f"{seconds // 3600}h {seconds % 3600 // 60:02d}m"


def _line(label: str, rows: list[Request], seconds: float) -> str:
    from .build_measurements import TOKENS

    total = {name: sum(row.counts[name] for row in rows) for name in TOKENS}
    tokens_in = total["input_tokens"]
    cached = total["cached_input_tokens"] * 100 // tokens_in if tokens_in else 0
    models = "/".join(sorted({row.model for row in rows if row.model})) or "unknown"
    return f"{label}: {tokens_in:,} in ({cached}% cached), {total['output_tokens']:,} out, {_wall(seconds)}, {models}"


def _reason(exc: Exception) -> str:
    """Why something could not be read; a file error names the file, never its local path."""
    if isinstance(exc, OSError) and exc.strerror:
        return f"{exc.strerror}: {Path(exc.filename).name}" if isinstance(exc.filename, str) else exc.strerror
    return str(exc)


def _budget(target: Path | None, depth: str | None) -> tuple[int | None, str | None]:
    """The per-section token budget for this depth, or a note saying why the config was ignored."""
    path = target / CONFIG if target else None
    if depth is None or path is None or not path.exists():
        return None, None
    try:
        config = _storage.load_json(path)
        budgets = config.get("budgets", {}) if isinstance(config, dict) else None
        if not isinstance(budgets, dict):
            raise ValueError("expected an object with an optional `budgets` object")
        entry = budgets.get(depth)
        if entry is None:
            return None, None
        tokens = entry.get("section_tokens") if isinstance(entry, dict) else None
        if type(tokens) is not int or tokens < 1:
            raise ValueError(f"budgets.{depth}.section_tokens must be a positive integer")
        return tokens, None
    except DATA_ERRORS as exc:
        return None, f"budget ignored: {CONFIG}: {_reason(exc)}"


def _measure(planning: Path, target: Path | None, depth: str | None, budget: int | None,
             notes: list[str]) -> dict[str, Any]:
    from . import build_measurements as measurements

    result: dict[str, Any] = {"lines": [], "warnings": [], "notes": notes, "section_warnings": []}
    links = _links(planning, _store(planning, target))
    if not links:
        notes.insert(0, UNLINKED)
        return result
    now = datetime.now(timezone.utc)
    stages = _stages(planning, now)
    if not stages:
        notes.insert(0, "unavailable: the plan's records have no start time")
        return result
    files, missing = _transcripts(links, min(stage.start for stage in stages).timestamp())
    rows: dict[Any, Request] = {}
    roles: dict[Any, str] = {}
    spans: list[tuple[datetime, datetime]] = []
    unread = skipped = 0
    for host, role, path in files:
        try:
            found, lost = measurements.transcript_requests(path, host)
        except OSError:
            unread += 1
            continue
        skipped += lost
        if found:  # A delegated agent working while its session waits still shows the session was recorded.
            spans.append((min(row.at for row in found.values()), max(row.at for row in found.values())))
        for key in found:
            roles.setdefault((host, key), role)
        measurements.merge_requests(rows, {(host, key): row for key, row in found.items()})
    for stage in stages:
        inside = [key for key, row in rows.items() if stage.start <= row.at and (stage.end is None or row.at < stage.end)]
        by_role: dict[str, list[Request]] = defaultdict(list)
        for key in inside:
            by_role[roles[key]].append(rows[key])
        if stage.end is not None and not any(first < stage.end and last >= stage.start for first, last in spans):
            result["lines"].append(f"{stage.label}: unavailable (no linked transcript covers it)")
        elif stage.end is None and not inside:
            result["lines"].append(f"{stage.label}: no usage recorded yet")
        else:
            result["lines"].append(_line(stage.label, by_role.pop("", []), ((stage.end or now) - stage.start).total_seconds()))
        for role in sorted(name for name in by_role if name):
            times = [row.at for row in by_role[role]]
            result["lines"].append(_line(f"{stage.label} {role}", by_role[role], (max(times) - min(times)).total_seconds()))
        used = sum(rows[key].counts["input_tokens"] + rows[key].counts["output_tokens"] for key in inside)
        if budget and stage.sections and used > budget * len(stage.sections):
            warning = f"{stage.label} used {used:,} tokens, over the {depth} budget of {budget:,} per section"
            result["warnings"].append(warning)
            result["section_warnings"].append((stage.sections, warning))
    if missing:
        notes.append(f"partial: {missing} linked session(s) have no transcript here; totals may be low")
    if unread:
        notes.append(f"partial: {unread} transcript file(s) could not be read; totals may be low")
    if skipped:
        notes.append(f"partial: {skipped} transcript line(s) could not be read; totals may be low")
    return result


def _compute(planning: Path, target: Path | None, depth: str | None, *, budget_only: bool = False) -> dict[str, Any] | None:
    depth = "lean" if depth == "fast" else depth  # `fast` is lean's compatibility alias.
    budget, budget_note = _budget(target, depth)
    if budget_only and budget is None:
        return None if budget_note is None else {"notes": [budget_note]}
    notes = [budget_note] if budget_note else []
    try:
        return _measure(planning.resolve(), target, depth, budget, notes)
    except DATA_ERRORS as exc:
        return {"notes": [*notes, f"unavailable: {_reason(exc)}"]}


def _public(result: dict[str, Any]) -> dict[str, Any]:
    return {key: result[key] for key in ("lines", "warnings", "notes") if result.get(key)}


def report(planning_dir: Path, target_dir: Path | None, depth: str | None) -> dict[str, Any]:
    """One line per stage and delegated role, budget warnings and notes on what could not be counted."""
    return _public(_compute(Path(planning_dir), Path(target_dir) if target_dir else None, depth) or {})


def _shown(planning: Path, target: Path | None, link: bool,
           compute: Callable[[], dict[str, Any] | None]) -> dict[str, Any] | None:
    """Usage as a command shows it: the command's own session linked first when it is a plan command, so a
    session's first plan command already counts, and never an exception, since usage only reports."""
    notes = []
    if link:
        try:
            link_plan(planning, target)
        except DATA_ERRORS as exc:  # The command's own link afterwards reports the cause on stderr.
            notes.append(f"partial: this session could not be linked ({type(exc).__name__}); totals may be low")
    try:
        result = compute()
    except Exception as exc:  # A defect in usage must never fail the command that shows it; report it.
        result = {"notes": [f"unavailable: {type(exc).__name__}: {exc}"]}
    if result is not None and notes:
        result["notes"] = [*notes, *result.get("notes", [])]
    return result


def section_report(planning_dir: Path, target_dir: Path | None, depth: str | None, section: str, *,
                   link: bool = False) -> dict[str, Any] | None:
    """A just-recorded section's budget warning and notes; None without a budget, before reading any transcript."""
    def compute() -> dict[str, Any] | None:
        result = _compute(Path(planning_dir), Path(target_dir) if target_dir else None, depth, budget_only=True)
        if result is None:
            return None
        result["warnings"] = [warning for names, warning in result.get("section_warnings", ()) if section in names]
        result["lines"] = []
        return _public(result)

    return _shown(Path(planning_dir), Path(target_dir) if target_dir else None, link, compute)


def plan_report(planning_dir: Path, *, link: bool = False) -> dict[str, Any] | None:
    """Usage for `status` and Finish; None when the directory holds no plan. Usage never fails its caller."""
    from . import artifacts

    planning = Path(planning_dir).resolve()

    def compute() -> dict[str, Any] | None:
        try:
            mode = _mode(planning)
            if mode == "plan" and not any((planning / name).is_file() for name in PLAN_CONFIGS):
                return None
            # A Direct record is one small change with no section budget; state-first plans are lean.
            depth = artifacts.planning_depth(planning) if mode == "plan" else None if mode == "direct" else "lean"
            return report(planning, _target(planning), depth)
        except DATA_ERRORS as exc:
            return {"notes": [f"unavailable: {_reason(exc)}"]}

    return _shown(planning, None, link, compute)
