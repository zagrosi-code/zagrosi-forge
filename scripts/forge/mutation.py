"""Mutation gate over changed lines: built-in Python mutants or an existing tool's report.

The plan's verified seal supplies the base commit and threshold, never the gate's command
line. Every run uses a copy of the target, so mutants never touch the real tree; the record
follows the review-map v1 shape (`forge-mutation-results`). Records are local evidence like
other receipts: the final gate regenerates built-in mutants and checks tool rows against the
current change, but cannot authenticate a hand-written tool report.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from . import gates, markdown, mutable_inputs, sealed, storage, verification
from .child_process import execute
from .mutants import mutants, split_lines
from .sealed import Archive, SealError

KIND = "forge-mutation-results"
BUILTIN = "forge-builtin"
MAX_MUTANTS = 100
MIN_SCORED = 5
SURVIVOR_LIMIT = 10
OUTPUT_LIMIT = 2000
IGNORED_COPY_BYTES = 256 << 20
DETECTED, UNDETECTED = ("killed", "timeout"), ("survived", "no_coverage")
STATUSES = frozenset({*DETECTED, *UNDETECTED, "error", "skipped"})
PASSING = frozenset({"passed", "unscored"})
SECRET_NAME = re.compile(r"TOKEN|SECRET|PASSW|_PASS$|PWD$|CREDENTIAL|PRIVATE|API_?KEY|ACCESS_?KEY|AUTH(?!OR)|(^|_)KEY$|DSN$",
                         re.IGNORECASE)
URL_CREDENTIALS = re.compile(r"://[^/\s:@]+:[^/\s@]+@")
GIT_LOCATION = frozenset({"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR",
                          "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_PREFIX"})
LINKED = ("node_modules", ".venv", "venv")
HUNK = re.compile(rb"@@ -\S+ \+(\d+)")
COPY_LIMITS = ("The copy holds tracked, untracked and small ignored files; .git, caches, .env files and ignored "
               "folders stay out, and node_modules and virtual environments are linked.")
# Stryker, PIT and cosmic-ray statuses, lower-cased, as review-map v1 statuses.
REPORT_STATUSES = {
    "killed": "killed", "timeout": "timeout", "timed_out": "timeout", "survived": "survived",
    "nocoverage": "no_coverage", "no_coverage": "no_coverage", "compileerror": "error", "runtimeerror": "error",
    "memory_error": "error", "run_error": "error", "non_viable": "error", "incompetent": "error",
    "ignored": "skipped", "pending": "skipped", "started": "skipped", "not_started": "skipped",
}


def _receipt_path(planning: Path) -> Path:
    return sealed._receipt_path(planning, "mutation")


def _git_output(target: Path, *args: str) -> bytes:
    result = sealed._git(target, "--literal-pathspecs", *args)
    if result.returncode != 0:
        raise ValueError(f"git {args[0]} failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def _names(target: Path, *args: str) -> list[str]:
    return [os.fsdecode(name) for name in _git_output(target, *args).split(b"\0") if name]


def _planning_prefix(planning: Path, target: Path) -> str | None:
    root, planning = target.resolve(), planning.resolve()
    return planning.relative_to(root).as_posix() + "/" if planning.is_relative_to(root) else None


def _left_out(name: str, prefix: str | None) -> bool:
    """Paths neither mutated nor copied: caches, environments, .env files and the planning folder."""
    return sealed._cache(name) or PurePosixPath(name).name.startswith(".env") or bool(prefix and name.startswith(prefix))


def _added(target: Path, base: str, paths: list[str]) -> set[int]:
    """New-side numbers of added lines, counted from hunk bodies so context settings cannot widen them."""
    patch = _git_output(target, "diff", "-U0", "--inter-hunk-context=0", "--text", "--no-textconv", "--no-color",
                        "--no-ext-diff", "-M",
                        "--relative", base, "--", *paths)
    lines, current = set(), None
    for raw in patch.split(b"\n"):
        if raw.startswith(b"diff --git"):
            current = None
        elif raw.startswith(b"@@"):
            current = int(match[1]) if (match := HUNK.match(raw)) else None
        elif current is not None and raw.startswith(b"+"):
            lines.add(current)
            current += 1
        elif current is not None and (raw.startswith(b" ") or not raw):  # diff.suppressBlankEmpty prints "".
            current += 1
    return lines


def _changes(target: Path, base: str) -> list[tuple[str | None, str]]:
    """(old name for renames, current name) of files changed since the base."""
    fields = _names(target, "diff", "--name-status", "-z", "-M", "--relative", base, "--", ".")
    pairs, index = [], 0
    while index < len(fields):
        status = fields[index]
        if status[:1] in {"R", "C"}:
            pairs.append((fields[index + 1] if status[0] == "R" else None, fields[index + 2]))
            index += 3
            continue
        if status[:1] != "D":
            pairs.append((None, fields[index + 1]))
        index += 2
    return pairs


def changed_lines(planning: Path, target: Path, archive: Archive) -> dict[str, set[int]]:
    """Changed lines of source files since the seal's base, outside planning, test and sealed paths."""
    prefix = _planning_prefix(planning, target)

    def eligible(name: str) -> bool:
        path = target / name
        return (PurePosixPath(name).suffix.lower() in sealed.COMMENTS and name not in archive.files
                and not any(name.startswith(folder + "/") for folder in archive.folders)
                and not markdown.is_test_path(name) and not _left_out(name, prefix)
                and path.is_file() and not path.is_symlink())

    changed: dict[str, set[int]] = {}
    whole = _names(target, "ls-files", "-z", "--others", "--exclude-standard", "--", ".")
    if archive.base is None:
        whole += _names(target, "ls-files", "-z", "--cached", "--", ".")
    else:
        for old, name in _changes(target, archive.base):
            if eligible(name) and (lines := _added(target, archive.base, [path for path in (old, name) if path])):
                changed[name] = lines
    for name in filter(eligible, whole):
        if count := len(split_lines((target / name).read_bytes().decode("utf-8", "replace"))):
            changed[name] = set(range(1, count + 1))
    return dict(sorted(changed.items()))


def _copy(target: Path, planning: Path, destination: Path) -> list[str]:
    """Copy source files into the destination and link dependency folders; return what was left out."""
    prefix = _planning_prefix(planning, target)
    notes, budget = [], IGNORED_COPY_BYTES
    destination.mkdir(parents=True)

    def place(name: str) -> None:
        source, copied = target / name, destination / name
        copied.parent.mkdir(parents=True, exist_ok=True)
        if source.is_symlink():
            copied.symlink_to(os.readlink(source), target_is_directory=source.is_dir())
        elif source.is_dir():  # A submodule checkout.
            shutil.copytree(source, copied, symlinks=True,
                            ignore=shutil.ignore_patterns(*mutable_inputs._IGNORED_SOURCE_DIRECTORIES, "*.pyc", "*.pyo"))
        else:
            shutil.copy2(source, copied)

    for name in _names(target, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "."):
        if not _left_out(name, prefix) and os.path.lexists(target / name):
            place(name)
    # Ignored files such as generated version modules or built extensions; ignored folders stay out.
    for name in _names(target, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory", "--", "."):
        source = target / name
        if name.endswith("/") or _left_out(name, prefix) or source.is_symlink() or not source.is_file():
            continue
        if (size := source.stat().st_size) > budget:
            notes.append(f"Ignored file left out over the {IGNORED_COPY_BYTES >> 20} MiB budget: {name}")
            continue
        budget -= size
        place(name)
    for name in LINKED:
        folder = target / name
        if folder.is_dir() and not folder.is_symlink():
            try:
                (destination / name).symlink_to(folder, target_is_directory=True)
            except OSError as exc:
                notes.append(f"{name} is not linked into the copy: {exc}")
    return notes


def _environment(copy: Path) -> dict[str, str]:
    """Inherited variables without secrets or repository overrides; imports, temporary files and Git stay in the copy."""
    env = {name: value for name, value in os.environ.items()
           if not SECRET_NAME.search(name) and not URL_CREDENTIALS.search(value) and name not in GIT_LOCATION}
    temporary = copy.parent / "tmp"
    temporary.mkdir(exist_ok=True)
    roots = [str(path) for path in (copy, copy / "src") if path.is_dir()]
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": os.pathsep.join([*roots, *filter(None, [env.get("PYTHONPATH")])]),
                "TMPDIR": str(temporary), "TMP": str(temporary), "TEMP": str(temporary), "PWD": str(copy),
                "GIT_CEILING_DIRECTORIES": str(copy.parent)})
    return env


def _run(argv: list[str], copy: Path, env: dict[str, str], timeout: float) -> dict:
    return execute(argv, copy, timeout=timeout, env=env, inherit_env=False, output_limit=OUTPUT_LIMIT)


def _passed(result: dict) -> bool:
    return result["returncode"] == 0 and not result["timed_out"]


def _tails(result: dict) -> dict:
    return {"exit_code": result["returncode"], "stdout_tail": result["stdout"], "stderr_tail": result["stderr"]}


def _unstable(result: dict) -> SealError:
    return SealError("mutation-suite-unstable", "The unchanged tests failed on a later run in the copy: they depend on "
                     "files, databases or counters earlier runs leave, so mutant kills cannot be trusted.", **_tails(result))


def _sample(items: list, limit: int) -> list:
    return items if len(items) <= limit else [items[index * len(items) // limit] for index in range(limit)]


def _altered(copy: Path, names: list[str], change, argv: list[str], env: dict[str, str], timeout: float) -> dict:
    originals = {name: (copy / name).read_bytes() for name in names}
    try:
        for name, raw in originals.items():
            (copy / name).write_bytes(change(raw))
        return _run(argv, copy, env, timeout)
    finally:
        for name, raw in originals.items():
            (copy / name).write_bytes(raw)


def _candidates(root: Path, changed: dict[str, set[int]]) -> tuple[list[tuple[str, dict]], list[str], list[tuple[str, int]]]:
    """Built-in mutants for changed lines under root, files it cannot mutate, and line counts of parsed files."""
    candidates, unmutated, parsed = [], [], []
    for name, lines in changed.items():
        try:
            if not name.endswith(".py"):
                raise ValueError(name)
            text = (root / name).read_text(encoding="utf-8")
            found = mutants(text, lines)
        except (OSError, SyntaxError, ValueError, RecursionError):
            unmutated.append(name)
            continue
        candidates.extend((name, mutant) for mutant in found)
        parsed.append((name, len(split_lines(text))))
    return candidates, unmutated, parsed


def _builtin(copy: Path, env: dict[str, str], argv: list[str], changed: dict[str, set[int]],
             timeout: float, estimate: bool) -> dict:
    candidates, unmutated, parsed = _candidates(copy, changed)
    chosen = _sample(candidates, MAX_MUTANTS)
    baseline = _run(argv, copy, env, timeout)
    if not _passed(baseline):
        raise SealError("mutation-baseline-failed", f"The tests fail in the copy before any mutation. {COPY_LIMITS} "
                        "Make them pass there first.", **_tails(baseline))
    summary = {"tool": BUILTIN, "available": len(candidates), "unmutated": unmutated}
    if estimate:  # A full run adds a second baseline, two controls, the mutants and a final run.
        return {**summary, "mutants": len(chosen), "baseline_seconds": baseline["seconds"],
                "projected_seconds": round(baseline["seconds"] * (len(chosen) + 5 if chosen else 1), 1)}
    limit = min(timeout, baseline["seconds"] * 3 + 10)
    modules = sorted({name for name, _ in chosen})
    controls = {"baseline_seconds": baseline["seconds"], "negative": None, "positive": None}
    if modules:
        if not _passed(again := _run(argv, copy, env, limit)):
            raise _unstable(again)
        negative = _altered(copy, modules, lambda raw: raw + b"\npass  # forge mutation control\n", argv, env, limit)
        if not _passed(negative):
            raise SealError("mutation-suite-nonspecific", "The tests fail when a no-op line is added to changed code, so "
                            "they check source bytes or syntax trees, not behavior. Leave those checks out of the "
                            "mutation command with the test tool's selection options.", **_tails(negative))
        positive = _altered(copy, modules, lambda _raw: b'raise RuntimeError("forge mutation control")\n', argv, env, limit)
        if _passed(positive):
            raise SealError("mutation-sandbox-not-loaded", "The tests pass while every changed module raises on import: "
                            "they load code from outside the copy (an installed package or absolute path) or never import it.",
                            modules=modules)
        controls.update(negative="passed", positive="failed")
    records = []
    for index, (name, mutant) in enumerate(chosen, 1):
        path = copy / name
        original = path.read_bytes()
        path.write_bytes(mutant["source"].encode("utf-8"))
        try:
            result = _run(argv, copy, env, limit)
        finally:
            path.write_bytes(original)
        status = "timeout" if result["timed_out"] else "survived" if result["returncode"] == 0 else "killed"
        records.append({"id": f"M{index:03d}", "path": name, **{key: mutant[key] for key in (
            "line", "end_line", "operator", "description", "original", "mutated")},
            "status": status, "suite": None, "killed_by": []})
    if records and not _passed(final := _run(argv, copy, env, limit)):
        raise _unstable(final)
    kept = Counter(name for name, _ in chosen)
    found = Counter(name for name, _ in candidates)
    full = [name for name, count in parsed if changed[name] == set(range(1, count + 1)) and kept[name] == found[name]]
    return {**summary, "controls": controls, "mutants": records, "paths": full}


def _ranges(lines: set[int]) -> list[tuple[int, int]]:
    spans: list[list[int]] = []
    for line in sorted(lines):
        if spans and spans[-1][1] == line - 1:
            spans[-1][1] = line
        else:
            spans.append([line, line])
    return [(start, end) for start, end in spans]


def _expanded(argv: list[str], files: list[str], ranges: list[str]) -> list[str]:
    expanded = []
    for token in argv:
        if token in {"{changed_files}", "{changed_ranges}"}:
            expanded.extend(files if token == "{changed_files}" else ranges)
        else:
            expanded.append(token.replace("{changed_files}", ",".join(files)).replace("{changed_ranges}", ",".join(ranges)))
    return expanded


def _report_rows(path: Path) -> tuple[str, list[dict]]:
    """Tool name and mutant rows of a Stryker JSON, PIT XML or cosmic-ray dump report."""
    text = path.read_text(encoding="utf-8")
    rows = []
    if text.lstrip().startswith("<"):
        for mutation in ElementTree.fromstring(text).iter("mutation"):
            package = (mutation.findtext("mutatedClass") or "").split("$", 1)[0].rpartition(".")[0].replace(".", "/")
            killers = mutation.findtext("killingTests") or mutation.findtext("killingTest") or ""
            line = int(mutation.findtext("lineNumber") or 0)
            rows.append({"path": "/".join(filter(None, (package, mutation.findtext("sourceFile") or ""))), "line": line,
                         "end_line": line, "operator": (mutation.findtext("mutator") or "").rpartition(".")[2],
                         "status": mutation.get("status", ""), "killed_by": [test for test in killers.split("|") if test],
                         "replacement": None})
        return "pit", rows
    try:
        report = json.loads(text)
    except json.JSONDecodeError:
        report = None
    if isinstance(report, dict) and isinstance(report.get("files"), dict):
        for name, entry in report["files"].items():
            for mutant in entry["mutants"]:
                start, end = mutant["location"]["start"], mutant["location"]["end"]
                replacement = mutant.get("replacement")
                rows.append({"path": str(name), "line": int(start["line"]), "end_line": int(end["line"]),
                             "operator": str(mutant.get("mutatorName", "")), "status": mutant["status"],
                             "killed_by": [str(test) for test in mutant.get("killedBy") or []],
                             "replacement": (int(start["column"]), int(end["column"]), replacement)
                             if isinstance(replacement, str) else None})
        return "stryker", rows
    for line in filter(str.strip, text.splitlines()):
        entry = json.loads(line)
        if not (isinstance(entry, list) and len(entry) == 2 and isinstance(entry[0], dict)
                and isinstance(entry[1], (dict, type(None)))):
            raise ValueError("cosmic-ray dump lines are [work item, result] pairs")
        item, result = entry
        for mutation in item.get("mutations") or [item]:
            start = int(mutation["start_pos"][0])
            rows.append({"path": str(mutation["module_path"]), "line": start,
                         "end_line": int((mutation.get("end_pos") or [start])[0]),
                         "operator": str(mutation.get("operator_name", "")),
                         "status": (result or {}).get("test_outcome") or "pending", "killed_by": [], "replacement": None})
    return "cosmic-ray", rows


def _match(name: str, copy: Path, changed: dict[str, set[int]]) -> str | None:
    path = Path(name)
    outside = path.is_absolute() and not path.is_relative_to(copy)
    name = (path.relative_to(copy).as_posix() if path.is_absolute() and not outside else name).replace("\\", "/")
    name = name.removeprefix("./")
    return next((item for item in changed if item == name or item.endswith("/" + name)
                 or (outside and name.endswith("/" + item))), None)


def _mutated(lines: list[str], replacement) -> str | None:
    """Replacement text for the mutant's lines from 1-based columns, when the tool reports them."""
    if replacement is None or not lines:
        return None
    start, end, text = replacement
    if not (1 <= start <= len(lines[0]) + 1 and 1 <= end <= len(lines[-1]) + 1):
        return None
    return lines[0][:start - 1] + text + lines[-1][end - 1:]


def _mark(copy: Path, names: list[str]) -> None:
    """Append a comment line to each changed file, so suites that check source bytes fail the tool's own first run."""
    for name in names:
        path, comment = copy / name, sealed.COMMENTS[PurePosixPath(name).suffix.lower()]
        raw = path.read_bytes()
        if not (name.endswith(".php") and raw.rstrip().endswith(b"?>")):
            path.write_bytes(raw + (b"\n" if raw and not raw.endswith(b"\n") else b"") + f"{comment} forge mutation control\n".encode())


def _report_path(copy: Path, report: Path) -> None:
    try:
        verification._check_managed_path(copy, report)
    except ValueError as exc:
        raise SealError("mutation-report-invalid", "The report must be a plain file inside the copy, outside linked folders.") from exc


def _external(copy: Path, env: dict[str, str], argv: list[str], report_name: str, changed: dict[str, set[int]],
              timeout: float, estimate: bool) -> dict:
    relative = Path(report_name)
    if relative.anchor or ".." in relative.parts:
        raise ValueError("Name the report relative to the target, inside it.")
    files = list(changed)
    ranges = [f"{name}:{start}-{end}" for name in files for start, end in _ranges(changed[name])]
    command = _expanded(argv, files, ranges)
    if estimate:
        return {"tool": "external", "command": command}
    report = copy / relative
    _report_path(copy, report)
    if os.path.lexists(report):
        report.unlink()
    _mark(copy, files)
    result = _run(command, copy, {**env, "FORGE_CHANGED_FILES": "\n".join(files), "FORGE_CHANGED_RANGES": "\n".join(ranges)},
                  timeout)
    _report_path(copy, report)
    if not report.is_file():
        raise SealError("mutation-report-missing", f"The mutation command did not write {report_name} in the copy. If the "
                        "tool's first test run failed there, note that Forge appends a comment line to changed files "
                        "in the copy, so suites that check source bytes fail.", **_tails(result))
    try:
        tool, rows = _report_rows(report)
        records, seen = [], set()
        for row in rows:
            status = REPORT_STATUSES.get(str(row["status"]).lower().replace(" ", "_"))
            if status is None:
                raise ValueError(f"unknown mutant status {row['status']!r}")
            name = _match(row["path"], copy, changed)
            if name is None:
                continue
            seen.add(name)
            line, end_line = row["line"], max(row["end_line"], row["line"])
            if not changed[name].intersection(range(line, end_line + 1)):
                continue
            lines = split_lines((copy / name).read_text(encoding="utf-8", errors="replace"))[line - 1:end_line]
            records.append({"id": f"M{len(records) + 1:03d}", "path": name, "line": line, "end_line": end_line,
                            "operator": row["operator"], "description": row["operator"], "original": "\n".join(lines),
                            "mutated": _mutated(lines, row["replacement"]), "status": status, "suite": None,
                            "killed_by": row["killed_by"]})
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, RecursionError, ElementTree.ParseError) as exc:
        raise SealError("mutation-report-invalid", f"Unreadable mutation report {report_name}: {exc}") from exc
    return {"tool": tool, "command": command, "tool_exit_code": result["returncode"], "available": len(records),
            "unmutated": [name for name in files if name not in seen], "controls": {"negative": "appended"},
            "mutants": records, "paths": []}


def _score(records: list[dict], threshold: float, unmutated: list[str]) -> dict:
    """Score over detected and undetected mutants; a run that scores nothing while files stay unmutated is untested."""
    counts = Counter(record["status"] for record in records)
    detected = sum(counts[status] for status in DETECTED)
    scored = detected + sum(counts[status] for status in UNDETECTED)
    score = round(detected / scored, 4) if scored else None
    if scored >= MIN_SCORED:
        outcome = "passed" if score is not None and score >= threshold else "failed"
    else:
        outcome = "untested" if unmutated and not scored else "unscored"
    return {"counts": dict(sorted(counts.items())), "score": score, "outcome": outcome}


def _survivors(records: list[dict]) -> list[dict]:
    return [{key: record[key] for key in ("path", "line", "description")}
            for record in records if record["status"] in UNDETECTED][:SURVIVOR_LIMIT]


def _failure(receipt: dict) -> SealError:
    if receipt["outcome"] == "untested":
        return SealError("mutation-untested", "No mutant was scored and Forge could not mutate some changed files "
                         "(another language, or syntax this Python cannot parse); pass a mutation tool's report with "
                         "--report.", unmutated=receipt["unmutated"])
    return SealError("mutation-score-low", f"Mutation score {receipt['score']} is below the sealed threshold "
                     f"{receipt['threshold']}.", score=receipt["score"], threshold=receipt["threshold"],
                     survivors=_survivors(receipt["mutants"]))


def run(args) -> int:
    def action() -> dict:
        planning, record, target = sealed._context(args)
        argv = args.command_argv[1:] if args.command_argv[:1] == ["--"] else args.command_argv
        if not argv or not all(argv):
            raise ValueError("Pass the explicit test command (or mutation-tool command with --report) after --.")
        if not 0 < args.timeout <= 86400:
            raise ValueError("Use a timeout from 1 to 86400 seconds.")
        started, started_at = time.monotonic(), storage.now_iso()
        with tempfile.TemporaryDirectory(prefix="forge-mutation-", ignore_cleanup_errors=True) as temporary:
            copy = Path(temporary).resolve() / "target"
            with verification._verification_lock(planning):  # Runs happen in the copy, outside the lock.
                archive = sealed._revealed(planning, target, record)
                changed = changed_lines(planning, target, archive)
                before = mutable_inputs.verification_snapshot(planning, target)
                notes = [] if args.estimate and args.report else _copy(target, planning, copy)
            env = _environment(copy)
            try:
                found = (_external(copy, env, argv, args.report, changed, args.timeout, args.estimate) if args.report
                         else _builtin(copy, env, argv, changed, args.timeout, args.estimate))
            except SealError as exc:
                exc.details.update({"copy_notes": notes} if notes else {})
                raise
        if args.estimate:
            return {"success": True, "estimate": True, "base_commit": archive.base, "changed_files": list(changed),
                    **found, **({"copy_notes": notes} if notes else {})}
        receipt: dict = {"version": 1, "kind": KIND, "command": argv, **found, "commitment": record["commitment"],
                   "base_commit": archive.base, "threshold": archive.threshold,
                   **_score(found["mutants"], archive.threshold, found["unmutated"]), "started_at": started_at,
                   "completed_at": storage.now_iso(), "seconds": round(time.monotonic() - started, 3), "snapshot": before}
        path = _receipt_path(planning)
        with verification._verification_lock(planning):
            if mutable_inputs.verification_snapshot(planning, target) != before:
                raise SealError("mutation-stale", "Code or plan changed during the mutation run; run it again.")
            verification._archive_receipts(planning, [path])
            storage.write_json(path, receipt)
        summary = {"receipt_path": str(path), **{key: receipt[key] for key in (
            "tool", "outcome", "score", "threshold", "counts", "available", "unmutated")},
            "survivors": _survivors(receipt["mutants"]), **({"copy_notes": notes} if notes else {})}
        if receipt["outcome"] not in PASSING:
            failure = _failure(receipt)
            return {"success": False, "error_code": failure.code, "error": str(failure), **summary}
        return {"success": True, **summary}

    return sealed._respond(action)


def _checked(receipt, record: dict, archive: Archive) -> dict:
    """A record of the review-map v1 shape whose seal binding and score match its mutants."""
    def row(item) -> bool:
        return (isinstance(item, dict) and all(isinstance(item.get(key), str) for key in ("path", "operator", "description"))
                and type(item.get("line")) is int and type(item.get("end_line")) is int and item.get("status") in STATUSES)

    if not isinstance(receipt, dict) or receipt.get("kind") != KIND or receipt.get("version") != 1:
        raise SealError("mutation-record-invalid", "The mutation record is not a forge-mutation-results record.")
    if [receipt.get("commitment"), receipt.get("base_commit"), receipt.get("threshold")] != [
            record["commitment"], archive.base, archive.threshold]:
        raise SealError("mutation-seal-mismatch", "The mutation record does not match the seal's commitment, base or threshold.")
    records, unmutated = receipt.get("mutants"), receipt.get("unmutated")
    if (not isinstance(records, list) or not all(map(row, records)) or not isinstance(receipt.get("tool"), str)
            or not isinstance(unmutated, list) or not all(isinstance(name, str) for name in unmutated)
            or any(receipt.get(key) != value for key, value in _score(records, archive.threshold, unmutated).items())):
        raise SealError("mutation-record-invalid", "The mutation record's mutants, counts, score or outcome do not agree.")
    return receipt


def _identity(path: str, mutant: dict) -> tuple:
    return path, mutant["line"], mutant.get("end_line"), mutant.get("operator"), mutant.get("description")


def _bound(receipt: dict, changed: dict[str, set[int]], target: Path) -> None:
    """The record covers the current change: built-in mutants regenerate; tool rows sit on changed lines."""
    records = receipt["mutants"]
    if receipt["tool"] == BUILTIN:
        candidates, unmutated, _ = _candidates(target, changed)
        expected = [_identity(name, mutant) for name, mutant in _sample(candidates, MAX_MUTANTS)]
        matches = expected == [_identity(item["path"], item) for item in records] and unmutated == receipt["unmutated"]
    else:
        matches = set(receipt["unmutated"]) <= set(changed) and all(
            item["path"] in changed and changed[item["path"]].intersection(range(item["line"], item["end_line"] + 1))
            for item in records)
    if not matches:
        raise SealError("mutation-record-invalid", "The mutation record's mutants do not match the current change.")


def gate(planning: Path, target_dir=None) -> dict | None:
    """Final gate: a current mutation record bound to the seal and the change, passing or unscored."""
    try:
        record = sealed._record(planning)
        if record is None:
            return None
        target = sealed._target(planning, target_dir, record)
        archive = sealed._archive(target, record)
        path = _receipt_path(planning)
        if not verification._check_managed_path(planning, path):
            raise SealError("mutation-missing", "Run mutation-gate over the changed lines after the sealed run.")
        receipt = _checked(storage.load_json(path), record, archive)
        if receipt.get("snapshot") != mutable_inputs.verification_snapshot(planning, target):
            raise SealError("mutation-stale", "Code or plan changed after the mutation gate; run it again.")
        _bound(receipt, changed_lines(planning, target, archive), target)
        if receipt["outcome"] not in PASSING:
            raise _failure(receipt)
        payload = {"success": True, "outcome": receipt["outcome"], "score": receipt["score"],
                   "threshold": receipt["threshold"], "receipt_path": str(path)}
    except SealError as exc:
        payload = {"success": False, "error_code": exc.code, "error": str(exc), **exc.details}
    except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError) as exc:
        payload = {"success": False, "error_code": "mutation-check-failed", "error": str(exc)}
    return gates.direct_gate("mutation-score", payload["success"], payload)
