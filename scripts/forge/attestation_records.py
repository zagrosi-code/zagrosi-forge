"""Lift a path-free evidence predicate from a compact plan's own records."""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from . import (artifacts, compatibility, json_schema, markdown, models, mutable_inputs, planning_contract, sections,
               state, state_first)
from . import storage
from .actions import NOT_REVIEWED, WHOLE_CHANGE_RULINGS
from .red_runs import precedes, red_problem

BUILDER_ID = "https://github.com/zagrosi-code/zagrosi-forge"
# v2 adds the red-run gate; statements built before it are v1 and stay verifiable by the rules they were built by.
PREDICATE_TYPE = f"{BUILDER_ID}/attestations/evidence/v2"
PREDICATE_V1 = f"{BUILDER_ID}/attestations/evidence/v1"
# Each version's schema file and digest: the runtime verifies only Python sources, so these bind the schema bytes.
SCHEMAS = {
    PREDICATE_V1: ("forge-evidence-v1.schema.json", "1f099314745064fe7d67c812f546bd4614e298b6028256ebeb30a9febb842592"),
    PREDICATE_TYPE: ("forge-evidence-v2.schema.json", "533c4000b5e59217e3a8fd11632e5c5d57327b66721fc0fd9742b74f0deb2b17"),
}
# Forge's records are small; anything larger, or not a regular file, is refused unread.
RECORD_LIMIT = 16 * 1024 * 1024
MODEL = re.compile(r"\S+")


class EvidenceError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def predicate_errors(predicate, predicate_type: str = PREDICATE_TYPE) -> list[str]:
    name, digest = SCHEMAS[predicate_type]
    path = Path(__file__).with_name("schemas") / name
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise EvidenceError("invalid-schema", f"Schema bytes differ from the pinned digest: {path}")
    return json_schema.errors(predicate, json.loads(data))


def moment(value) -> datetime:
    """An aware time; a record time without a timezone, or with an impossible date, is invalid."""
    from .group_evidence import utc_time

    try:
        return datetime.fromisoformat(utc_time(value))
    except ValueError as exc:
        raise EvidenceError("invalid-record", f"{value!r}: {exc}") from exc


class Records:
    """Digest every file the predicate is lifted from, keyed by its repository-relative path."""

    def __init__(self, target: Path):
        self.target = target.resolve()
        self.digests: dict[str, str] = {}

    def read(self, path: Path) -> bytes:
        """Bytes of a regular file inside the target; anything else is refused before it is read."""
        try:
            resolved = path.resolve()
            if not resolved.is_relative_to(self.target):
                raise EvidenceError("external-plan-file", f"Planning file lies outside the target repository: {path}")
            info = resolved.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > RECORD_LIMIT:
                raise EvidenceError("invalid-record", f"Expected a regular file of at most {RECORD_LIMIT} bytes: {path}")
            return resolved.read_bytes()
        except (OSError, RuntimeError) as exc:  # RuntimeError: a link loop.
            raise EvidenceError("invalid-record", f"Cannot read {path}: {exc}") from exc

    def keep(self, path: Path, data: bytes) -> bytes:
        """Digest bytes that `read` returned for `path`."""
        self.digests[path.resolve().relative_to(self.target).as_posix()] = hashlib.sha256(data).hexdigest()
        return data

    def text(self, path: Path) -> str:
        return self.keep(path, self.read(path)).decode("utf-8")

    @staticmethod
    def load(path: Path, data: bytes) -> dict:
        try:
            value = json.loads(data)
        except (ValueError, RecursionError) as exc:
            raise EvidenceError("invalid-record", f"Cannot parse {path}: {exc}") from exc
        if not isinstance(value, dict):
            raise EvidenceError("invalid-record", f"Expected a JSON object: {path}")
        return value

    def json(self, path: Path) -> dict | None:
        """A JSON object record, or None when nothing exists at `path`."""
        return self.load(path, self.keep(path, self.read(path))) if os.path.lexists(path) else None


def is_link(path: Path) -> bool:
    """A symbolic link or, on Windows, any reparse point such as a junction; a missing path is not a link."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _unsafe_links(folder: Path, root: Path) -> list[str]:
    """Links under `folder` that leave `root` or name folders, whose contents the walk does not enter."""
    found = []
    for directory, folders, files in os.walk(folder):
        for name in (*folders, *files):
            path = Path(directory, name)
            try:
                if not is_link(path):
                    continue
                resolved = path.resolve()
                safe = resolved.is_relative_to(root) and not resolved.is_dir()
            except (OSError, RuntimeError):  # A link loop.
                safe = False
            if not safe:
                found.append(str(path))
    return found


def plan_files(planning: Path, target: Path) -> tuple[list[str], list[Path]]:
    """Return manifest sections and plan files after confining every read to the target."""
    root, folder = target.resolve(), planning.resolve()
    if folder == root or not folder.is_relative_to(root):
        raise EvidenceError("external-plan-file", f"The planning folder must lie below the target root: {planning}")
    if not planning.is_dir():
        raise EvidenceError("unsupported-plan", f"No planning folder at {planning}")
    if unsafe := _unsafe_links(planning, root):
        raise EvidenceError("external-plan-file", "Planning folders may hold only file links that stay in the "
                                                  f"repository: {', '.join(unsafe)}")
    if state_first.active(planning):
        raise EvidenceError("unsupported-plan", "State-first plans keep their own evidence format.")
    compact = artifacts.compact_plan_descriptor(planning)
    progress = sections.check_section_progress(planning)
    if not compact or compact["errors"] or progress.get("state") != "complete":
        raise EvidenceError("unsupported-plan", f"{planning} needs a compact plan with a complete section index.")
    names = progress["sections"]
    files = [compact["source"], compact["path"], planning / "sections" / "index.md",
             *(planning / "sections" / f"{name}.md" for name in names)]
    if outside := [str(path) for path in files if not path.resolve().is_relative_to(root)]:
        raise EvidenceError("external-plan-file", f"Plan files lie outside the target repository: {', '.join(outside)}")
    if findings := artifacts.compact_plan_findings(planning):
        raise EvidenceError("unsupported-plan", "The compact plan fails its checks: "
                                                + "; ".join(finding.message for finding in findings))
    return names, files


def _run(result, where: str) -> dict:
    try:
        if result["source"] == "captured":
            run = {"kind": "captured", "command": result["command"], "exit_code": result["exit_code"],
                   "outcome": result["outcome"], "started_at": result["started_at"],
                   "finished_at": result["finished_at"],
                   "output_digest": mutable_inputs.digest([result.get("stdout_tail", ""), result.get("stderr_tail", "")]),
                   "source_digest": result["snapshot"]["source_digest"]}
            if finishes_before_start(run):
                raise EvidenceError("invalid-record", f"{where} finishes before it starts: run it again.")
            return run
        if result["source"] in ("attestation", "inspection"):
            return {"kind": result["source"], "outcome": result["outcome"], "evidence": result["evidence"],
                    "completed_at": result.get("completed_at")}
    except (KeyError, TypeError):
        pass
    raise EvidenceError("invalid-record", f"{where} is not a captured or manual verification result.")


def finishes_before_start(run: dict) -> bool:
    """A captured run timed backwards, as a clock stepping back mid-run can leave it, orders nothing."""
    return run["kind"] == "captured" and moment(run["started_at"]) > moment(run["finished_at"])


def run_start(run: dict) -> str | None:
    return run["started_at"] if run["kind"] == "captured" else run.get("completed_at")


def red_time(run: dict) -> str:
    return run["finished_at"] if run["kind"] == "captured" else run["recorded_at"]


def _failures(records: Records, planning: Path, section: str, events: list) -> list[dict]:
    """Red runs for `section`, archived or still in place, and its declared `red` events, oldest first."""
    from .verification import receipt_path

    history = planning / "implementation" / "verification" / "history" / section
    failures = []
    for path in filter(os.path.lexists, [*(sorted(history.glob("*.json")) if history.is_dir() else []),
                                         receipt_path(planning, section)]):
        data = records.read(path)
        try:
            result = records.load(path, data)
            # A pass, a run with no verdict (exit 125, 126, 127 or 130) or one whose inputs changed proves nothing.
            if red_problem(result) is not None:
                continue
            run = _run(result, str(path))
        except EvidenceError:
            continue  # History keeps legacy and partial bytes; they prove nothing either way.
        records.keep(path, data)
        failures.append(run)
    failures += [{"kind": "declared", "command": event.get("command"), "result": event.get("result"),
                  "recorded_at": event["timestamp"]}
                 for event in events if isinstance(event, dict) and event.get("section") == section
                 and event.get("stage") == "red" and isinstance(event.get("timestamp"), str)]
    return sorted(failures, key=lambda run: (moment(red_time(run)), json.dumps(run, sort_keys=True)))


def _rulings(events: list) -> dict | None:
    """The latest Finish rulings: `Whole-change rulings: {model}: {rulings}` or `...: Not reviewed: {reason}`.

    Only prefixed notes count, as in Finish's own review status.
    """
    for event in reversed(events):
        notes = event.get("notes") if isinstance(event, dict) and event.get("stage") == "review" else None
        if not isinstance(notes, str) or not notes.startswith(WHOLE_CHANGE_RULINGS):
            continue
        body, model = notes.removeprefix(WHOLE_CHANGE_RULINGS).lstrip(), None
        if reviewed := not body.startswith(NOT_REVIEWED):
            named, separator, rest = body.partition(": ")
            # A model is one word; otherwise the whole text is rulings, such as `1 fixed: ...`.
            model, rulings = (named, rest) if separator and MODEL.fullmatch(named) else (None, body)
        else:
            rulings = body.removeprefix(NOT_REVIEWED)
        rulings = rulings.strip()
        if not rulings:  # The latest rulings count, so empty ones leave the review missing.
            return None
        return {"reviewed": reviewed, "model": model, "rulings": rulings, "recorded_at": event.get("timestamp")}
    return None


def _compatibility(evidence) -> str | None:
    if not isinstance(evidence, dict):
        return None
    return "not_required" if evidence.get("mode") == "not_required" else "required"


# What a re-anchor changed in a declaration, in the order the certificate and the packet name it.
REANCHOR_CHANGES = (("source_added", "protected source added"), ("source_dropped", "protected source dropped"),
                    ("checks_added", "checks added"), ("checks_dropped", "checks dropped"),
                    ("other_changes", "also changed"))


def _reanchors(records: Records, planning: Path, name: str, evidence) -> dict:
    """The re-anchors a section's recorded pair keeps, each with its reason and what it changed in the declaration.
    The receipt each one superseded stays in history under its SHA-256, so the statement digests it there."""
    if not isinstance(evidence, dict) or evidence.get("mode") == "not_required":
        return {}
    try:
        changes = compatibility.reanchor_changes(evidence)
    except ValueError as exc:
        raise EvidenceError("invalid-record", f"{name} compatibility: {exc}") from exc
    folder = compatibility.history_folder(planning, name)
    for number, entry in enumerate(evidence.get("reanchors", []), 1):
        path = folder / f"{entry['superseded']}.json"
        data = records.read(path) if os.path.lexists(path) else None
        if data is None or hashlib.sha256(data).hexdigest() != entry["superseded"]:
            problem = "is missing from" if data is None else "changed at"
            raise EvidenceError("invalid-record", f"{name} compatibility: the receipt that re-anchor {number} "
                                f"superseded {problem} {path}; restore it, since the pair cannot show its origin "
                                "without it.")
        records.keep(path, data)
    return {"reanchors": changes} if changes else {}


def reanchor_summary(item: dict, code) -> str:
    """What a re-anchor changed, each path and commit set by `code`: the certificate's and the packet's wording."""
    parts = [f"{label}: {', '.join(map(code, item[field]))}" for field, label in REANCHOR_CHANGES if item[field]]
    if item["base"] is not None:
        parts.append(f"new source hashed from commit {code(item['base'])}")
    return "; ".join(parts) or "no declared path changed"


def collect(planning: Path, target: Path) -> dict:
    """Lift the recollectable predicate fields; completion and freshness are the caller's checks."""
    from .verification import receipt_path

    records = Records(target)
    names, files = plan_files(planning, target)
    texts = {path.resolve(): records.text(path) for path in files}
    try:
        requirements = planning_contract.requirements(planning)[0]
        depth = artifacts.planning_depth(planning)
    except (models.PlanningDepthError, OSError, ValueError) as exc:
        raise EvidenceError("invalid-record", f"Cannot read the plan: {exc}") from exc
    saved = records.json(state.implementation_state_path(planning)) or {}
    progress = records.json(storage.progress_path(planning / "implementation")) or {}
    events = value if isinstance(value := progress.get("events"), list) else []
    completed = value if isinstance(value := saved.get("completed_sections"), dict) else {}
    pending = value if isinstance(value := saved.get("pending_sections"), dict) else {}
    integration = records.json(receipt_path(planning))
    integration = _run(integration, "Integration receipt") if integration is not None else None
    integration_start = moment(run_start(integration)) if integration and run_start(integration) else None
    entries = {}
    for name in names:
        record = completed.get(name)
        if name in pending or not isinstance(record, dict):
            continue
        covered = markdown.requirement_ids(markdown.visible_markdown(texts[(planning / "sections" / f"{name}.md").resolve()]))
        green = _run(record.get("verification_result"), f"{name} verification")
        start = run_start(green) or record.get("completed_at")
        green_start = moment(start) if start is not None else None
        # Red runs precede the green run; late red runs, such as Finish fixes, precede integration.
        red, late_red = [], []
        if green_start is not None:
            for run in _failures(records, planning, name, events):
                if precedes(time := moment(red_time(run)), green_start, green["kind"] == "captured"):
                    red.append(run)
                elif integration_start is not None and time <= integration_start:
                    late_red.append(run)
                elif integration_start is not None:
                    raise EvidenceError("stale-integration", f"{name} has a failed run after the integration run: "
                                                             "capture integration again so the statement lists it.")
        journeys = record.get("journeys") or {}
        if not isinstance(journeys, dict):
            raise EvidenceError("invalid-record", f"{name} journeys must be an object of acceptance journey IDs.")
        waiver = record.get("red_waiver")
        entries[name] = {
            "requirements": sorted(set(covered) & set(requirements)), "red": red, "late_red": late_red,
            "green": green, "review": record.get("review_status"), "recorded_at": record.get("completed_at"),
            "notes": record.get("notes"), "compatibility": _compatibility(record.get("compatibility")),
            "journeys": sorted(journeys),
            # Records saved before the red-run gate carry neither a red run nor a waiver.
            "pre_gate": record.get("red_run") is None and waiver is None,
            **({"waiver": waiver} if waiver is not None else {}),
            **_reanchors(records, planning, name, record.get("compatibility")),
        }
    return {"plan": {"depth": depth, "requirements": sorted(requirements), "sections": names},
            "sections": entries, "integration": integration, "finish_review": _rulings(events),
            "records": dict(sorted(records.digests.items()))}
