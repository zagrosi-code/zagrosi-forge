"""Build and offline-verify in-toto statements binding Forge evidence to a Git tree."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import shlex
import subprocess

from . import mutable_inputs, output, storage
from .attestation_records import BUILDER_ID, PREDICATE_TYPE, EvidenceError, Records, collect, is_link, moment
from .attestation_records import plan_files, predicate_errors, red_time, run_start
from .handoff_wire import reject_json_constant
from .team_git import _REPOSITORY_ENV, _object

STATEMENT_TYPE = "https://in-toto.io/Statement/v1"
# GitHub's predicate limit; statements are untrusted input and are read as data only.
STATEMENT_LIMIT = 16 * 1024 * 1024
EVIDENCE = mutable_inputs.EVIDENCE_DIR
# actions/attest splits `subject-path` on commas and line breaks and expands globs, so names stay literal.
STATEMENT_NAME = re.compile(r"[A-Za-z0-9._/-]+")
NAME_RULE = "Signing needs statement names of letters, digits, '.', '_', '-' and '/'"
TIMES = {"built_at", "recorded_at", "started_at", "finished_at", "completed_at"}
RECAPTURE = "capture integration with implement-verify without --section, commit changed records, then build again."


def _git(target: Path, *args: str, data: bytes | None = None) -> bytes:
    """Git in `target` only: no inherited repository, prompt, lazy fetch, replacement, lock refresh or glob."""
    env = {key: value for key, value in os.environ.items() if key not in _REPOSITORY_ENV}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0", GIT_LITERAL_PATHSPECS="1")
    try:
        result = subprocess.run(["git", "--no-optional-locks", "--no-replace-objects", *args], cwd=target,
                                input=data, capture_output=True, timeout=60, env=env, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise EvidenceError("not-git", f"Cannot run git: {exc}") from exc
    if result.returncode:
        detail = result.stderr.decode(errors="replace").strip() or f"exit code {result.returncode}"
        raise EvidenceError("not-git", f"git {args[0]} failed: {detail}")
    return result.stdout


def _toplevel(folder: Path) -> Path:
    return Path(os.fsdecode(_git(folder, "rev-parse", "--show-toplevel").removesuffix(b"\n"))).resolve()


def _repository(target: Path) -> None:
    try:
        root = _toplevel(target)
    except EvidenceError as exc:
        raise EvidenceError("not-git", f"Target must be a Git work tree: {exc}") from exc
    if root != target.resolve():
        raise EvidenceError("not-git", f"Target must be the work tree root: {root}")
    try:
        _git(target, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    except EvidenceError as exc:
        raise EvidenceError("not-git", f"Target has no commit yet: {target}") from exc


def _without_statements(target: Path, tree: str, prefix: str = "") -> str | None:
    """Hash `tree` without statement files, dropping emptied folders as Git does; nothing is stored."""
    rows, changed = [], False
    for entry in filter(None, _git(target, "ls-tree", "-z", tree).split(b"\0")):
        header, name = entry.split(b"\t", 1)
        mode, kind, oid = header.split(b" ")
        path = prefix + os.fsdecode(name)
        if kind == b"tree" and (f"{EVIDENCE}/".startswith(f"{path}/") or path.startswith(f"{EVIDENCE}/")):
            child = _without_statements(target, oid.decode(), f"{path}/")
            changed |= child != oid.decode()
            if child is None:
                continue
            oid = child.encode()
        elif kind != b"tree" and mutable_inputs.is_statement(path):
            changed = True
            continue
        rows.append((mode, name, oid))
    if not changed:
        return tree
    if not rows:
        return None
    body = b"".join(mode.lstrip(b"0") + b" " + name + b"\0" + bytes.fromhex(oid.decode()) for mode, name, oid in rows)
    return _git(target, "hash-object", "-t", "tree", "--stdin", data=body).decode().strip()


def source_tree(target: Path) -> str:
    """The tree of HEAD without statements under `.forge/evidence/`: what a committed statement attests."""
    head = _git(target, "rev-parse", "HEAD^{tree}").decode().strip()
    return _without_statements(target, head) or _git(target, "hash-object", "-t", "tree", "--stdin", data=b"").decode().strip()


def dirty_paths(target: Path) -> list[str]:
    """Changed, untracked or status-hidden paths other than statements; a rename names both of its paths."""
    status = _git(target, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all",
                  "--ignore-submodules=none")
    paths = [os.fsdecode(entry[3:]) for entry in status.split(b"\0") if entry]
    # Skip-worktree (S) and assume-unchanged (lowercase) entries hide edits from status.
    paths += [os.fsdecode(entry[2:]) for entry in _git(target, "ls-files", "-v", "-z").split(b"\0")
              if entry[:1] == b"S" or entry[:1].islower()]
    return sorted({path for path in paths if not mutable_inputs.is_statement(path)})


def _committed_records(target: Path, names: list[str]) -> dict[str, tuple[str, str]]:
    """Mode and blob of each committed record, listed by folder so long plans fit any command line."""
    folders = sorted({posixpath.dirname(name) or "." for name in names})
    listed = {}
    for entry in filter(None, _git(target, "ls-files", "-s", "-z", "--", *folders).split(b"\0")):
        header, name = entry.split(b"\t", 1)
        mode, blob, _ = header.decode().split(" ")
        listed[os.fsdecode(name)] = (mode, blob)
    return {name: listed[name] for name in names if name in listed}


def _converted_records(target: Path, committed: dict[str, tuple[str, str]]) -> list[str]:
    """Committed files whose bytes differ from their blobs: Git converts them, such as line endings, on checkout."""
    files = [name for name, (mode, _) in committed.items() if mode != "120000"]
    if not files:
        return []
    # Record names passed the schema, so none holds a line break.
    hashed = _git(target, "hash-object", "--no-filters", "--stdin-paths",
                  data=b"".join(os.fsencode(name) + b"\n" for name in files)).split()
    return [name for name, blob in zip(files, hashed) if blob.decode() != committed[name][1]]


def _strings(value, pointer: str = ""):
    """Each string in `value` with its JSON pointer."""
    if isinstance(value, str):
        yield pointer, value
    elif isinstance(value, (dict, list)):
        for key, item in value.items() if isinstance(value, dict) else enumerate(value):
            yield from _strings(item, f"{pointer}/{str(key).replace('~', '~0').replace('/', '~1')}")


def _private_paths(value, roots: tuple[str, ...]) -> list[str]:
    """JSON pointers of strings that name this checkout or the home folder; statements get published."""
    return [pointer for pointer, text in _strings(value) if any(root in text for root in roots)]


def _refuse(code: str, message: str, **details) -> int:
    return output.print_json({"success": False, "error_code": code, "error": message, **details}, 1)


def _forge_version() -> str | None:
    from .doctor import release_version

    return release_version(storage.current_plugin_root(), [])


def build(args) -> int:
    from . import state, verification

    planning = storage.resolve_path(args.planning_dir)
    target = mutable_inputs.target_directory(planning, getattr(args, "target_dir", None)).resolve()
    try:
        _repository(target)
        if dirty := dirty_paths(target):
            return _refuse("dirty-worktree", "Commit or remove changes other than statements, and clear index flags "
                                             "that hide them.", paths=dirty)
        plan_files(planning, target)
        planning_path = planning.resolve().relative_to(target).as_posix()
        if not STATEMENT_NAME.fullmatch(planning_path):
            return _refuse("invalid-evidence-path", f"{NAME_RULE}; rename the planning folder: {planning_path}")
        destination = target / EVIDENCE / f"{planning_path}.intoto.json"
        if any(is_link(path) for path in (destination, *destination.parents) if path.is_relative_to(target)):
            return _refuse("invalid-evidence-path", f"Write statements to real folders, never through links: {destination}")
        status = state.implementation_recording_status(planning, target_dir=target)
        if not status["sections_recorded_complete"]:
            return _refuse("incomplete-sections", "Every manifest section needs a current record. Record and build "
                                                  "in the checkout where the sections ran: records bind its paths.",
                           remaining=status["remaining_sections"], pending=status["pending_sections"])
        integration = verification.integration_report(planning, target)
        if (outcome := integration["outcome"]) in ("failed", "timed_out"):
            return _refuse("failed-integration", f"The integration run {outcome.replace('_', ' ')}: fix it, then {RECAPTURE}")
        if not integration["success"]:
            reason = "No integration run is recorded." if outcome == "missing" else integration["error"]
            return _refuse("stale-integration", f"{reason} To bind the current tree, {RECAPTURE}")
        collected = collect(planning, target)
        if collected["finish_review"] is None:
            return _refuse("missing-finish-review", "Save the Finish rulings under the last section first: "
                                                    f"implement-progress --planning-dir {shlex.quote(str(planning))} "
                                                    f"--section {collected['plan']['sections'][-1]} --stage review "
                                                    "--notes 'Whole-change rulings: {model}: {rulings}'")
        tree = source_tree(target)
        predicate = {"builder": {"id": BUILDER_ID, "version": _forge_version()}, "built_at": storage.now_iso(),
                     "source": {"tree": tree, "planning_path": planning_path}, **collected}
        statement = {"_type": STATEMENT_TYPE, "subject": [{"name": "source", "digest": {"gitTree": tree}}],
                     "predicateType": PREDICATE_TYPE, "predicate": predicate}
        if errors := statement_errors(statement):
            return _refuse("invalid-predicate", "The collected evidence fails verification.", errors=errors)
        names = list(collected["records"])
        committed = _committed_records(target, names)
        if committed and (untracked := sorted(set(names) - set(committed))):
            return _refuse("untracked-record", "Commit every record or none; CI cannot recheck part of a planning folder.",
                           paths=untracked)
        if converted := _converted_records(target, committed):
            return _refuse("converted-record", "Git converts these records on checkout, so CI would hash other bytes. "
                                               "Mark the planning folder -text in .gitattributes and check it out again.",
                           paths=converted)
        storage.write_json(destination, statement)
    except EvidenceError as exc:
        return _refuse(exc.code, str(exc))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return _refuse("invalid-record", str(exc))
    try:
        homes = [Path.home()]
    except RuntimeError:  # No home folder is known.
        homes = []
    roots = tuple(str(path) for path in (target, *homes) if len(path.parts) > 2)
    return output.print_json({"success": True, "statement_path": str(destination), "tree": tree,
                              "sections": list(collected["sections"]),
                              "warnings": [f"private-path: {pointer}" for pointer in _private_paths(predicate, roots)]})


def _passed(run: dict) -> bool:
    return run["outcome"] == "passed" and (run["kind"] != "captured" or run["exit_code"] == 0)


def _time_errors(predicate: dict) -> list[str]:
    """Record times the schema's pattern admits but the calendar does not, such as month 13."""
    errors = []
    for pointer, text in _strings(predicate):
        if pointer.rsplit("/", 1)[-1] in TIMES:
            try:
                moment(text)
            except ValueError as exc:
                errors.append(f"invalid-time: {pointer}: {exc}")
    return errors


def statement_errors(statement) -> list[str]:
    """Check a statement on its own: envelope, schema and the evidence chain it claims."""
    if not isinstance(statement, dict) or statement.get("_type") != STATEMENT_TYPE:
        return [f"invalid-statement: _type must be {STATEMENT_TYPE}"]
    if statement.get("predicateType") != PREDICATE_TYPE:
        return [f"invalid-statement: predicateType must be {PREDICATE_TYPE}"]
    predicate = statement.get("predicate")
    if found := predicate_errors(predicate):
        return [f"schema: {error}" for error in found]
    if found := _time_errors(predicate):
        return found
    subjects = statement.get("subject")
    trees = [item["digest"]["gitTree"] for item in subjects if isinstance(item, dict)
             and isinstance(item.get("digest"), dict) and "gitTree" in item["digest"]] if isinstance(subjects, list) else []
    errors = [] if trees == [predicate["source"]["tree"]] else ["subject-mismatch: need one gitTree subject equal to source.tree"]
    plan, entries = predicate["plan"], predicate["sections"]
    errors += [f"unbuilt-section: {name}" for name in plan["sections"] if name not in entries]
    errors += [f"unknown-section: {name}" for name in entries if name not in plan["sections"]]
    covered = {requirement for entry in entries.values() for requirement in entry["requirements"]}
    errors += [f"uncovered-requirement: {requirement}" for requirement in plan["requirements"] if requirement not in covered]
    errors += [f"unknown-requirement: {requirement}" for requirement in sorted(covered - set(plan["requirements"]))]
    if not _passed(predicate["integration"]):
        errors.append("failed-integration: the integration run did not pass")
    finish = run_start(predicate["integration"])
    for name, entry in entries.items():
        if not _passed(entry["green"]):
            errors.append(f"failed-green: {name}")
        if any(red["kind"] == "captured" and (red["exit_code"] == 0 or red["outcome"] != "failed")
               for red in entry["red"] + entry["late_red"]):
            errors.append(f"invalid-red: {name} has a red run that did not fail")
        start = moment(run_start(entry["green"]) or entry["recorded_at"])
        if any(moment(red_time(red)) > start for red in entry["red"]):
            errors.append(f"red-after-green: {name}")
        if any(not (finish and start < moment(red_time(red)) <= moment(finish)) for red in entry["late_red"]):
            errors.append(f"late-red-out-of-order: {name} has a late red run outside its green and integration runs")
    return errors


def _digest_errors(records: dict, target: Path) -> list[str]:
    reader, errors = Records(target), []
    for name, digest in records.items():
        path = target / name
        if not os.path.lexists(path):
            errors.append(f"missing-record: {name}")
            continue
        try:
            if hashlib.sha256(reader.read(path)).hexdigest() != digest:
                errors.append(f"record-digest-mismatch: {name}")
        except EvidenceError as exc:
            errors.append(f"{exc.code}: {exc}")
    return errors


def _recollect_errors(predicate: dict, target: Path, planning: Path) -> list[str]:
    try:
        recollected = collect(planning, target)
    except (EvidenceError, OSError, ValueError) as exc:
        return [f"recollect-failed: {exc}"]
    # Fields Forge does not collect, such as extensions, are ignored; every collected field must match.
    errors = []
    for key, value in recollected.items():
        claimed = predicate.get(key)
        if claimed == value:
            continue
        if isinstance(claimed, dict) and isinstance(value, dict):
            # Name the differing entry, such as one section or record, rather than the whole field.
            errors += [f"recollect-mismatch: {key}/{name}" for name in sorted(claimed.keys() | value.keys())
                       if name not in claimed or name not in value or claimed[name] != value[name]]
        else:
            errors.append(f"recollect-mismatch: {key}")
    return errors


def verify_statement(path: Path, target: Path, *, require_records: bool = False) -> tuple[dict, dict | None]:
    report = {"statement": str(path), "errors": [], "warnings": [], "records_checked": False}
    try:
        if not os.path.lexists(path):
            raise ValueError("no such file")
        if is_link(path) or not path.is_file():
            raise ValueError("not a regular file")
        with path.open("rb") as handle:
            data = handle.read(STATEMENT_LIMIT + 1)
        if len(data) > STATEMENT_LIMIT:
            raise ValueError(f"larger than {STATEMENT_LIMIT} bytes")
        # Repeated keys or NaN would let another parser read a statement other than the one checked here.
        statement = json.loads(data, object_pairs_hook=_object, parse_constant=reject_json_constant)
    except (OSError, ValueError, RecursionError) as exc:
        report["errors"].append(f"invalid-statement: {exc}")
        return report, None
    errors, warnings = report["errors"], report["warnings"]
    errors += statement_errors(statement)
    if errors:
        return report, None
    predicate = statement["predicate"]
    warnings += [f"no-red-run: {name}" for name, entry in predicate["sections"].items() if not entry["red"]]
    if (tree := source_tree(target)) != predicate["source"]["tree"]:
        errors.append(f"tree-mismatch: statement binds {predicate['source']['tree']}, HEAD has {tree}: verify at the "
                      "commit that last changed the statement, or rebuild it for this one")
    errors += [f"dirty-worktree: {name}" for name in dirty_paths(target)]
    strict = errors if require_records else warnings
    planning = target / predicate["source"]["planning_path"]
    if not planning.is_dir():
        strict.append(f"records-not-checked: {predicate['source']['planning_path']} is not in the checkout")
        return report, statement
    errors += _digest_errors(predicate["records"], target)
    version = _forge_version()
    if predicate["builder"]["version"] != version:
        strict.append(f"recollect-skipped: built by Forge {predicate['builder']['version']}, running {version}")
    elif not errors:
        errors += _recollect_errors(predicate, target, planning)
        report["records_checked"] = True
    return report, statement


def _changed_statements(target: Path, revision: str) -> list[Path]:
    """Statements present at HEAD that differ from the merge base; renames count as additions."""
    if revision.startswith("-"):
        raise EvidenceError("invalid-revision", f"Not a revision: {revision}")
    try:
        base = _git(target, "merge-base", revision, "HEAD").decode().strip()
    except EvidenceError as exc:
        raise EvidenceError("invalid-revision", f"No merge base with {revision}: {exc}; fetch the full history, such "
                                                "as fetch-depth: 0 in actions/checkout") from exc
    names = _git(target, "diff-tree", "-r", "-z", "--name-only", "--no-renames", "--diff-filter=d", base, "HEAD",
                 "--", EVIDENCE).split(b"\0")
    paths = [os.fsdecode(name) for name in names if mutable_inputs.is_statement(os.fsdecode(name))]
    # CI passes these names on to signing steps, which would split or expand them.
    if unsafe := [path for path in paths if not STATEMENT_NAME.fullmatch(path)]:
        raise EvidenceError("invalid-statement-path", f"{NAME_RULE}: {unsafe!r}")
    return [target / path for path in paths]


def verify(args) -> int:
    try:
        target = (storage.resolve_path(args.target_dir) if getattr(args, "target_dir", None)
                  else _toplevel(Path.cwd())).resolve()
        _repository(target)
        # A named statement is checked as given: a link there fails like a link from the tree.
        paths = ([storage.absolute_path_no_follow(args.statement)] if args.statement
                 else _changed_statements(target, args.changed_since))
        results = [verify_statement(path, target, require_records=args.require_records) for path in paths]
    except EvidenceError as exc:
        return _refuse(exc.code, str(exc))
    reports = [report for report, _ in results]
    statements = [statement for _, statement in results if statement is not None]
    success = all(not report["errors"] for report in reports)
    if success and getattr(args, "predicate_output", None) and statements:
        if len(statements) > 1:
            return _refuse("predicate-output", "--predicate-output signs one statement; split the push.",
                           statements=reports)
        try:
            storage.write_json(storage.resolve_path(args.predicate_output), statements[0]["predicate"])
        except OSError as exc:
            return _refuse("predicate-output", f"Cannot write the predicate: {exc}", statements=reports)
    return output.print_json({"success": success, "statements": reports}, 0 if success else 1)
