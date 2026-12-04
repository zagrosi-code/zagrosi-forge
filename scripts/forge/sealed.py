"""Sealed acceptance tests: written apart, committed by hash, revealed and gated at Finish.

The seal is tamper-evident and leak-detecting, not secret: a same-user agent can read Git
objects, and one that rewrites the plan config, the implement config and the archive together
can forge a seal. The commitment and the implement-setup pin catch edits to fewer of them; the
canary, folder and history checks catch copies made after sealing.
"""

from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import artifacts, gates, mutable_inputs, output, storage, verification
from .policy import CANARY_PREFIXES, PRODUCT, REQ_ID_RE, REQUIREMENT_MARKERS, SEALED_REFS

DEFAULT_THRESHOLD = 0.6
MAX_FILES, MAX_BYTES = 500, 10 * 1024 * 1024
COMMENTS = {
    **dict.fromkeys((".py", ".rb", ".sh", ".bash", ".pl", ".r", ".ex", ".exs", ".jl", ".ps1"), "#"),
    **dict.fromkeys((".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".java", ".kt", ".kts", ".scala",
                     ".groovy", ".go", ".rs", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".swift", ".dart", ".php"), "//"),
    **dict.fromkeys((".sql", ".lua", ".hs"), "--"),
}
# Sealed tests may also use these formats; mutation's changed sources stay COMMENTS plus templates.
SEALED_COMMENTS = {**COMMENTS, **dict.fromkeys((".feature", ".robot"), "#"), **dict.fromkeys((".clj", ".cljs", ".cljc"), ";")}
# Explicit selection options; positional filters and project configuration cannot be told apart,
# so the run argv is fixed at Plan and shown at reveal.
FILTER_OPTIONS = frozenset({
    "-k", "-m", "-t", "-g", "-o", "--deselect", "--ignore", "--ignore-glob", "--lf", "--last-failed", "--sw",
    "--stepwise", "--co", "--collect-only", "--override-ini", "--grep", "--testNamePattern", "--testPathPattern",
    "--testPathIgnorePatterns", "--onlyChanged", "--filter", "-run", "--run", "-skip", "--skip", "--tests", "-Dtest",
})
ATTACHED_FILTERS = ("-k", "-m", "-o")  # Python tools also accept -kEXPR, -mEXPR and -oNAME=VALUE.
INTERPRETER = re.compile(r"(python|pypy)[\d.]*(\.exe)?|py(\.exe)?", re.IGNORECASE)
QUOTING = ("implementation/code_review", "implementation/verification")  # Records that quote revealed tests.
COST = {"tokens": "about 15,000-50,000 for one fresh-context test-author run at Plan (estimate)",
        "time": "about 2-6 minutes at Plan; at Finish, one sealed-test run plus the mutation gate"}


class SealError(ValueError):
    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code, self.details = code, details


@dataclass(frozen=True)
class Archive:
    canary: str
    files: dict[str, bytes]
    folders: list[str]
    run: list[str]
    threshold: float
    base: str | None


def default_policy(choice: str, depth: str, target: Path) -> str | None:
    """Policy saved by new plans: on at standard and deep in a Git repository unless chosen otherwise."""
    if choice != "auto":
        return "required" if choice == "on" else "off"
    if depth not in {"standard", "deep"} or not target.is_dir():
        return None
    try:
        return "required" if _git(target, "rev-parse", "--show-toplevel").returncode == 0 else None
    except (OSError, subprocess.SubprocessError):  # No usable Git means no seal store.
        return None


def _policy(record: dict) -> str:
    return "required" if record.get("commitment") or record.get("policy") == "required" else "off"


def setup_summary(config: dict) -> dict:
    record = config.get("sealed_tests")
    return {"policy": _policy(record if isinstance(record, dict) else {}), "cost": COST}


def change_policy(path: Path, config: dict, choice: str, planning: Path) -> list[str]:
    """Save an explicit on/off choice on resume; once tests are sealed or implementation starts, warn instead."""
    record = config.get("sealed_tests")
    record = record if isinstance(record, dict) else {}
    current, policy = _policy(record), "required" if choice == "on" else "off"
    if current == policy:
        return []
    if record.get("commitment") or _started(planning):
        return [f"Sealed tests stay {current}: tests are already sealed or implementation has started."]
    config["sealed_tests"] = {**record, "policy": policy}
    storage.write_json(path, config)
    return []


def _git(target: Path, *args: str, data: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", *args], cwd=target, input=data, capture_output=True, timeout=120, check=False)


def _checked_git(target: Path, *args: str, data: bytes | None = None) -> str:
    result = _git(target, *args, data=data)
    if result.returncode != 0:
        raise ValueError(f"git {args[0]} failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout.decode().strip()


def _config_path(planning: Path) -> Path:
    legacy = planning / "deep_plan_config.json"
    return legacy if legacy.exists() and not (planning / "zagrosi_plan_config.json").exists() else planning / "zagrosi_plan_config.json"


def _checked(record, source: str) -> dict:
    """A saved sealed_tests object with the field types Forge reads."""
    def text(value) -> bool:
        return value is None or isinstance(value, str)

    history = record.get("history", []) if isinstance(record, dict) else None
    if not (isinstance(record, dict) and record.get("policy") in {None, "required", "off"}
            and text(record.get("commitment")) and text(record.get("target_dir")) and isinstance(history, list)
            and all(isinstance(entry, dict) and isinstance(entry.get("commitment"), str) for entry in history)):
        raise SealError("sealed-invalid-record", f"{source} sealed_tests must be an object with a required or off "
                                                 "policy, text commitment and target, and a list of earlier seals.")
    return record


def _pinned(planning: Path) -> dict | None:
    from .state import load_implementation_config

    pin = load_implementation_config(planning).get("sealed_tests")
    return None if pin is None else _checked(pin, "Implement config")


def _record(planning: Path) -> dict | None:
    """The plan's seal settings when sealing applies; the implement-setup pin keeps them from being dropped."""
    saved = artifacts.planning_config(planning).get("sealed_tests")
    record = {} if saved is None else _checked(saved, "Plan config")
    applies = _policy(record) == "required"
    if (pin := _pinned(planning)) is not None:
        seals = {record.get("commitment"), *(entry["commitment"] for entry in record.get("history", []))}
        if not applies or (pin.get("commitment") is not None and pin["commitment"] not in seals):
            raise SealError("sealed-missing", "Implementation started under sealed tests the plan config no longer "
                                              "holds; restore its sealed_tests record.")
    return record if applies else None


def pin(planning: Path) -> dict:
    """Implement-config entry binding the seal that applied when implementation started; later setups keep it."""
    kept = _pinned(planning)
    if kept is None and (record := _record(planning)):
        kept = {"commitment": record.get("commitment")}
    return {} if kept is None else {"sealed_tests": kept}


def _target(planning: Path, explicit, record: dict) -> Path:
    from .state import load_implementation_config

    if explicit is None and not load_implementation_config(planning).get("target_dir") and record.get("target_dir"):
        explicit = record["target_dir"]
    return mutable_inputs.target_directory(planning, explicit)


def _started(planning: Path) -> bool:
    return any((planning / "implementation" / name).exists()
               for name in ("zagrosi_implement_config.json", "deep_implement_config.json"))


def _receipt_path(planning: Path, name: str = "sealed") -> Path:
    return planning / "implementation" / "verification" / f"{name}.json"


def _reveal_record(planning: Path) -> dict:
    path = _receipt_path(planning, "sealed-reveal")
    record = storage.load_json(path) if verification._check_managed_path(planning, path) else {}
    valid = (isinstance(record, dict) and isinstance(record.get("commitment"), str)
             and isinstance(record.get("revealed_at", ""), str) and all(
                 isinstance(record.get(key), list) and all(isinstance(name, str) for name in record[key])
                 for key in ("files", "folders")))
    return record if valid else {}


def _allowed(planning: Path, record: dict, archive: Archive | None = None) -> set[str]:
    """Folders an earlier reveal wrote for this plan: the current seal's, matching its archive, or a replaced seal's."""
    previous = _reveal_record(planning)
    seals = {entry["commitment"] for entry in record.get("history", [])}
    if archive is None or (previous.get("files") == sorted(archive.files) and previous.get("folders") == archive.folders):
        seals.add(record.get("commitment"))
    return set(previous["folders"]) if previous.get("commitment") in seals - {None} else set()


def _canonical(manifest: dict) -> bytes:
    return json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()


def _marked(files: dict[str, bytes]) -> Iterator[list[str]]:
    """The requirements each marked test names: one list per marker comment naming any."""
    for data in files.values():
        for line in data.decode("utf-8", "replace").splitlines():
            if marker := next((marker for marker in REQUIREMENT_MARKERS if marker in line), None):
                if requirements := REQ_ID_RE.findall(line.split(marker, 1)[1]):
                    yield requirements


def _counts(files: dict[str, bytes]) -> dict[str, int]:
    """Marked tests per requirement; a test naming two requirements counts for each."""
    counts: dict[str, int] = {}
    for requirements in _marked(files):
        for requirement in requirements:
            counts[requirement] = counts.get(requirement, 0) + 1
    return dict(sorted(counts.items()))


def _folder(path: str) -> str | None:
    """The nearest folder above a sealed file whose name contains 'sealed'."""
    return next((parent.as_posix() for parent in PurePosixPath(path).parents if "sealed" in parent.name.lower()), None)


def _bytecode(name: str) -> bool:
    return name.endswith(mutable_inputs.BYTECODE_SUFFIXES) or "__pycache__" in PurePosixPath(name).parts


def _cache(name: str) -> bool:
    return _bytecode(name) or any(part in mutable_inputs._IGNORED_SOURCE_DIRECTORIES for part in PurePosixPath(name).parts)


def _staged(staging: Path) -> dict[str, bytes]:
    files, total = {}, 0
    for directory, directories, names in os.walk(staging):
        here = Path(directory)
        if ".git" in directories or ".git" in names:
            raise SealError("sealed-invalid-staging", "The staging folder must not contain a Git repository.")
        if any((here / name).is_symlink() for name in directories):
            raise SealError("sealed-invalid-staging", "The staging folder must not contain links.")
        directories[:] = sorted(name for name in directories if name not in mutable_inputs._IGNORED_SOURCE_DIRECTORIES)
        for name in sorted(names):
            path = here / name
            if _cache(name):
                continue
            if path.is_symlink() or not path.is_file():
                raise SealError("sealed-invalid-staging", "Staged tests must be regular files, not links.")
            files[path.relative_to(staging).as_posix()] = data = path.read_bytes()
            total += len(data)
            if len(files) > MAX_FILES or total > MAX_BYTES:
                raise SealError("sealed-invalid-staging", f"Stage at most {MAX_FILES} files and {MAX_BYTES >> 20} MiB.")
    return files


def _with_canary(files: dict[str, bytes], canary: str) -> dict[str, bytes]:
    """Append a comment carrying the canary to every file; appending keeps shebang and encoding lines first."""
    comments = {path: SEALED_COMMENTS.get(PurePosixPath(path).suffix.lower()) for path in files}
    if unmarkable := sorted({PurePosixPath(path).suffix.lower() or "(none)" for path, comment in comments.items() if not comment}):
        raise SealError("sealed-unmarkable", "Every sealed file must take a comment line, so the canary marks its copies; "
                        "ask the test author to state expected values in test code instead of data files.",
                        suffixes=unmarkable)
    return {path: data + (b"" if not data or data.endswith(b"\n") else b"\n") + f"{comments[path]} {PRODUCT}-sealed: {canary}\n".encode()
            for path, data in sorted(files.items())}


def _filters(argv: list[str]) -> list[str]:
    """Selection options in the sealed run; a Python interpreter's own -m names the module to run."""
    found, interpreter, python = [], False, False
    for token in argv:
        if interpreter and token.startswith("-m"):
            interpreter = False
            continue
        name = PurePosixPath(token.replace("\\", "/")).name
        starts = bool(INTERPRETER.fullmatch(name))
        python = python or starts or name.lower() in {"pytest", "py.test", "pytest.exe"}
        interpreter = starts or (interpreter and token.startswith("-"))
        attached = python and not token.startswith("--") and token[:2] in ATTACHED_FILTERS
        if token.split("=", 1)[0] in FILTER_OPTIONS or attached:
            found.append(token)
    return found


def _uncovered(argv: list[str], paths) -> list[str]:
    """Sealed files not named, by themselves or an ancestor folder, in the run argv."""
    named = set()
    for token in argv[1:]:
        if token.startswith("-") or "::" in token or os.path.isabs(token):
            continue
        name = PurePosixPath(os.path.normpath(token).replace(os.sep, "/")).as_posix()
        if name != ".":
            named.add(name)
    return sorted(path for path in paths if not any(path == name or path.startswith(name + "/") for name in named))


def _archive(target: Path, record: dict) -> Archive:
    """The seal behind a plan record, after checking the ref, object, commitment and counts."""
    commitment = record.get("commitment")
    if not isinstance(commitment, str):
        raise SealError("sealed-missing", "The plan requires sealed tests; seal them at Plan with sealed-tests seal.")
    mismatch = SealError("sealed-commitment-mismatch", "The sealed archive or plan record no longer matches the commitment.")
    ref = record.get("ref")
    if ref not in [prefix + commitment[:16] for prefix in SEALED_REFS]:
        raise mismatch
    found = _git(target, "rev-parse", "--verify", "-q", ref)
    if found.returncode != 0:
        raise SealError("sealed-missing", "The sealed archive ref is missing from the target repository.")
    if found.stdout.decode().strip() != record.get("object"):
        raise mismatch
    try:
        manifest = json.loads(gzip.decompress(_git(target, "cat-file", "blob", record["object"]).stdout))
        if hashlib.sha256(_canonical(manifest)).hexdigest() != commitment:
            raise mismatch
        files = {}
        for entry in manifest["files"]:
            path, data = entry["path"], base64.b64decode(entry["data"], validate=True)
            pure = PurePosixPath(path)
            if (pure.as_posix() != path or pure.is_absolute() or ".." in pure.parts or path in files
                    or hashlib.sha256(data).hexdigest() != entry["sha256"]):
                raise mismatch
            files[path] = data
        archive = Archive(manifest["canary"], files, manifest["folders"], manifest["run"],
                          manifest["mutation_threshold"], manifest["base_commit"])
    except (OSError, EOFError, KeyError, TypeError, binascii.Error, UnicodeDecodeError, json.JSONDecodeError,
            zlib.error) as exc:
        raise mismatch from exc
    if ([record.get("mutation_threshold"), record.get("base_commit")] != [archive.threshold, archive.base]
            or not archive.canary.startswith(CANARY_PREFIXES) or not archive.run):
        raise mismatch
    if _counts(files) != record.get("counts") or len(files) != record.get("files"):
        raise SealError("sealed-counts-mismatch", "Sealed test counts differ from the plan record.")
    return archive


def _contains(path: Path, token: bytes) -> bool:
    # Files shorter than the token are never opened: Forge's one-byte lock files, which Windows refuses to read
    # while any handle, reveal's own included, holds their lock.
    if path.is_symlink() or not path.is_file() or path.stat().st_size < len(token):
        return False
    tail = b""
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            if token in tail + chunk:
                return True
            tail = chunk[-len(token):]
    return False


def _sources(planning: Path, target: Path) -> dict[str, Path]:
    """Target source files outside the planning folder, whose records may quote revealed tests."""
    return {name: path for path in mutable_inputs.source_paths(target)
            if not path.is_relative_to(planning) and not path.is_dir()
            and not _cache(name := path.relative_to(target).as_posix())}


def _copies(planning: Path, target: Path, archive: Archive) -> list[str]:
    token = archive.canary.encode()
    return sorted(name for name, path in _sources(planning, target).items()
                  if name not in archive.files and _contains(path, token))


def _extra(target: Path, archive: Archive) -> list[str]:
    """Entries in sealed folders besides the sealed files, whatever Git ignores; links and linked folders count."""
    extra = []
    for folder in archive.folders:
        try:
            verification._check_managed_path(target, target / folder, directory=True)
        except ValueError:
            extra.append(folder)
            continue
        for directory, directories, names in os.walk(target / folder):  # Linked folders are listed, not entered.
            here = Path(directory)
            for name in [*directories, *names]:
                relative = (here / name).relative_to(target).as_posix()
                # A sealed run may leave bytecode and test-runner caches in a sealed folder.
                if (here / name).is_symlink() or (name in names and relative not in archive.files
                                                  and not mutable_inputs.cache_artifact(relative)):
                    extra.append(relative)
    return sorted(extra)


def _purge_bytecode(target: Path, archive: Archive) -> None:
    """Drop Python caches in sealed folders so a planted .pyc cannot stand in for a sealed test."""
    for folder in archive.folders:
        for directory, directories, names in os.walk(target / folder):
            here = Path(directory)
            for name in names:
                if _bytecode(name):
                    (here / name).unlink()
            for name in [name for name in directories if name == "__pycache__"]:
                shutil.rmtree(here / name)
                directories.remove(name)


def _history(target: Path, archive: Archive, allowed: set[str], quoting: list[str]) -> list[str]:
    """Commits since the base that add or drop the canary outside folders an earlier reveal wrote."""
    if _git(target, "rev-parse", "--verify", "-q", "HEAD").returncode != 0:
        return []
    base = archive.base
    known = base is not None and _git(target, "cat-file", "-e", f"{base}^{{commit}}").returncode == 0
    scope = [f"{base}..HEAD"] if known else ["HEAD"]  # An unknown base widens the scan to all of HEAD.
    paths = [":(top)", *(f":(exclude,literal){folder}" for folder in sorted(allowed)),
             *(f":(top,exclude,literal){path}" for path in quoting)]
    return _checked_git(target, "log", "--format=%H", f"-S{archive.canary}", *scope, "--", *paths).split()


def _quoting(planning: Path, target: Path) -> tuple[set[Path], list[str]]:
    """Review and verification records, which quote revealed tests, as planning folders and Git paths from the top."""
    folders = {planning / name for name in QUOTING}
    top = Path(_checked_git(target, "rev-parse", "--show-toplevel").strip()).resolve()
    paths = (folder.resolve() for folder in folders)
    return folders, sorted(path.relative_to(top).as_posix() for path in paths if path.is_relative_to(top))


def _leaks(planning: Path, target: Path, archive: Archive, allowed: set[str], *, revealed: bool) -> list[dict]:
    """Canary copies; once this seal was revealed, review and verification records may quote it."""
    quoting, paths = _quoting(planning, target) if revealed else (set(), [])
    leaks = [{"kind": "source", "path": name} for name in _copies(planning, target, archive)]
    for directory, directories, names in os.walk(planning):
        here = Path(directory)
        directories[:] = [name for name in directories if here / name not in quoting]
        leaks.extend({"kind": "planning", "path": (here / name).relative_to(planning).as_posix()}
                     for name in sorted(names) if _contains(here / name, archive.canary.encode()))
    leaks.extend({"kind": "history", "commit": commit} for commit in _history(target, archive, allowed, paths))
    leaks.extend({"kind": "path", "path": folder} for folder in archive.folders
                 if folder not in allowed and os.path.lexists(target / folder))
    return leaks


def _edited(target: Path, files: dict[str, bytes]) -> list[str]:
    def same(path: Path, data: bytes) -> bool:
        try:  # Line endings may follow the checkout's autocrlf setting.
            return (not path.is_symlink() and path.is_file()
                    and path.read_bytes().replace(b"\r\n", b"\n") == data.replace(b"\r\n", b"\n"))
        except OSError:
            return False

    return sorted(path for path, data in files.items() if not same(target / path, data))


def _revealed(planning: Path, target: Path, record: dict) -> Archive:
    archive = _archive(target, record)
    if _reveal_record(planning).get("commitment") != record["commitment"]:
        raise SealError("sealed-not-revealed", "Reveal the sealed tests at Finish with sealed-tests reveal.")
    if edited := _edited(target, archive.files):
        raise SealError("sealed-test-edited", "Sealed tests differ from their sealed bytes; sealed-tests reveal restores them.",
                        edited=edited)
    if extra := _extra(target, archive):
        raise SealError("sealed-dir-extra", "Sealed folders must be plain folders holding only sealed files; "
                                            "move or delete the rest.", extra=extra)
    return archive


def _respond(action) -> int:
    try:
        payload = action()
    except SealError as exc:
        return output.print_json({"success": False, "error_code": exc.code, "error": str(exc), **exc.details}, 1)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return output.print_json({"success": False, "error": str(exc)}, 1)
    return output.print_json(payload, 0 if payload["success"] else 1)


def _context(args) -> tuple[Path, dict, Path]:
    planning = storage.resolve_path(args.planning_dir)
    record = _record(planning)
    if record is None:
        raise SealError("sealed-missing", "This plan holds no sealed tests.")
    return planning, record, _target(planning, args.target_dir, record)


def _check_staging(staging: Path, target: Path, planning: Path) -> None:
    top = _git(target, "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        raise SealError("sealed-no-git", "Sealing stores the archive as a Git object; the target must be a Git repository.")
    if any(staging.is_relative_to(root) or root.is_relative_to(staging)
           for root in (Path(top.stdout.decode().strip()).resolve(), planning)):
        raise SealError("sealed-staging-inside", "Stage sealed tests outside the target repository and planning folder.")
    if Path.home().resolve().is_relative_to(staging):
        raise SealError("sealed-invalid-staging", "Stage sealed tests in a dedicated folder, not a home or system folder.")


def seal(args) -> int:
    def action() -> dict:
        planning = storage.resolve_path(args.planning_dir)
        path = _config_path(planning)
        config: object = storage.load_json(path) if path.exists() else {}
        if not isinstance(config, dict):
            raise SealError("sealed-invalid-record", f"Plan config must be a JSON object: {path}")
        previous = _checked(config.get("sealed_tests", {}), "Plan config")
        _record(planning)  # An implement-setup pin refuses seals that replace a dropped record.
        target = mutable_inputs.target_directory(planning, args.target_dir)
        staging = storage.resolve_path(args.staging)
        _check_staging(staging, target, planning)
        reason = (args.reseal_reason or "").strip() or None
        if _started(planning) and not reason:
            raise SealError("sealed-after-start", "Implementation has started; seal again only with --reseal-reason, which is recorded.")
        argv = args.command_argv[1:]
        if args.command_argv[:1] != ["--"] or not argv or not args.author.strip():
            raise ValueError("Name the test author with --author and pass the sealed-test command after --.")
        threshold = previous.get("mutation_threshold", DEFAULT_THRESHOLD) if args.mutation_threshold is None else args.mutation_threshold
        if type(threshold) not in (int, float) or not 0 <= threshold <= 1:
            raise ValueError("The mutation threshold must be a number from 0 to 1.")
        canary = CANARY_PREFIXES[0] + secrets.token_hex(16)
        files = _with_canary(_staged(staging) if staging.is_dir() else {}, canary)
        counts, tests = _counts(files), sum(1 for _ in _marked(files))
        if not counts:
            raise SealError("sealed-no-tests", f"Stage test files marked with {REQUIREMENT_MARKERS[0]} REQ-ID comments.")
        from .planning_contract import requirements

        if unknown := sorted(set(counts) - set(requirements(planning)[0])):
            raise SealError("sealed-unknown-requirement", "Sealed tests name requirements the plan lacks.", unknown=unknown)
        found = [_folder(name) for name in files]
        folders = sorted({folder for folder in found if folder is not None})
        if None in found:
            raise SealError("sealed-path-unreserved", "Put sealed tests in a new folder whose name contains 'sealed', "
                                                      "such as tests/sealed_<feature>/.")
        allowed = _allowed(planning, previous)
        if existing := [folder for folder in folders if folder not in allowed and os.path.lexists(target / folder)]:
            raise SealError("sealed-path-exists", f"{len(existing)} sealed folder(s) already exist in the target; "
                                                  "ask the test author for a new folder name.")
        if filters := _filters(argv):
            raise SealError("sealed-run-filtered", "The sealed run must include every sealed test; drop selection options.",
                            filters=filters)
        if _uncovered(argv, files):
            raise SealError("sealed-run-uncovered", "Name every sealed file, or a folder holding it, in the sealed run command.")
        head = _git(target, "rev-parse", "--verify", "-q", "HEAD")
        base = previous["base_commit"] if previous.get("commitment") else head.stdout.decode().strip() or None
        manifest = {"version": 1, "canary": canary, "folders": folders, "run": argv,
                    "mutation_threshold": threshold, "base_commit": base, "files": [
                        {"path": name, "sha256": hashlib.sha256(data).hexdigest(), "data": base64.b64encode(data).decode()}
                        for name, data in files.items()]}
        raw = _canonical(manifest)
        commitment = hashlib.sha256(raw).hexdigest()
        blob = _checked_git(target, "hash-object", "-w", "--stdin", data=gzip.compress(raw, mtime=0))
        ref = SEALED_REFS[0] + commitment[:16]
        _checked_git(target, "update-ref", ref, blob)
        record = {key: previous[key] for key in ("policy",) if key in previous}
        record.update(commitment=commitment, ref=ref, object=blob, counts=counts, files=len(files),
                      mutation_threshold=threshold, base_commit=base, author=args.author.strip(),
                      target_dir=str(target), sealed_at=storage.now_iso())
        if previous.get("commitment"):  # Earlier seals stay readable under their own refs.
            record["history"] = [*previous.get("history", []), {
                **{key: previous.get(key) for key in ("commitment", "ref", "author", "sealed_at", "counts")},
                "reason": reason}]
        _archive(target, record)  # Read the seal back before the plan points at it.
        storage.write_json(path, {**config, "sealed_tests": record})
        warnings = []
        try:
            shutil.rmtree(staging)
        except OSError as exc:
            warnings.append(f"Delete the staging folder yourself; the seal is saved: {exc}")
        return {"success": True, "commitment": commitment, "tests": tests, "tests_per_requirement": counts,
                "files": len(files), "ref": ref,
                "author": record["author"], "mutation_threshold": threshold, "reseals": len(record.get("history", [])),
                **({"warnings": warnings} if warnings else {})}

    return _respond(action)


def reveal(args) -> int:
    def action() -> dict:
        planning, record, target = _context(args)
        with verification._verification_lock(planning):
            from .state import implementation_recording_status

            archive = _archive(target, record)
            status = implementation_recording_status(planning, target_dir=target)
            if not status["sections_recorded_complete"]:
                raise SealError("sealed-reveal-early", "Reveal at Finish, after every section is recorded complete.",
                                remaining_sections=status["remaining_sections"])
            previous = _reveal_record(planning)
            again = previous.get("commitment") == record["commitment"]
            if leaks := _leaks(planning, target, archive, _allowed(planning, record, archive), revealed=again):
                raise SealError("sealed-tests-leaked", "Sealed tests were seen or copied before reveal; reseal new tests.",
                                leaks=leaks)
            # The record comes first, so a reveal stopped midway is finished by the next one, not refused as a leak.
            storage.write_json(_receipt_path(planning, "sealed-reveal"), {
                "version": 1, "commitment": record["commitment"], "files": sorted(archive.files),
                "folders": archive.folders, "revealed_at": again and previous.get("revealed_at") or storage.now_iso()})
            restored = []
            for name, data in archive.files.items():
                verification._check_managed_path(target, target / name)
                if _edited(target, {name: data}):
                    storage.write_bytes(target / name, data)
                    restored.append(name)
        return {"success": True, "commitment": record["commitment"], "files": sorted(archive.files), "run": archive.run,
                **({"restored": restored} if again and restored else {})}

    return _respond(action)


def run(args) -> int:
    def action() -> dict:
        planning, record, target = _context(args)
        if not 0 < args.timeout <= 86400:
            raise ValueError("Timeout must be positive and at most 86400 seconds.")
        with verification._verification_lock(planning):
            archive = _revealed(planning, target, record)
            _purge_bytecode(target, archive)
            path = _receipt_path(planning)
            identity = {"kind": "sealed", "commitment": record["commitment"], "files": sorted(archive.files)}
            before = mutable_inputs.verification_snapshot(planning, target)
            verification._archive_receipts(planning, [path])
            storage.write_json(path, {"version": 1, "source": "captured", "outcome": "pending", "snapshot": before, **identity})
            result = verification._capture(archive.run, target, args.timeout)
            result.update(version=1, completed_at=storage.now_iso(), snapshot=before, **identity)
            code = None if result["outcome"] == "passed" else "sealed-run-failed"
            if edited := _edited(target, archive.files):
                code = "sealed-test-edited"
                result.update(outcome="failed", error="Sealed tests changed during the run.", edited=edited)
            elif code is None and (error := verification.receipt_error(result, planning, target)):
                code = "sealed-run-stale"
                result.update(outcome="failed", error=error)
            storage.write_json(path, result)
        return {"success": code is None, "receipt_path": str(path), "outcome": result["outcome"],
                **({"error_code": code, "error": result.get("error") or f"Sealed tests {result['outcome']}."} if code else {}),
                **verification._capture_summary(result)}

    return _respond(action)


def _check_run(planning: Path, target: Path, record: dict, archive: Archive) -> str:
    path = _receipt_path(planning)
    if not verification._check_managed_path(planning, path):
        raise SealError("sealed-run-missing", "Run the revealed sealed tests with sealed-tests run.")
    receipt = storage.load_json(path)
    if (not isinstance(receipt, dict) or receipt.get("kind") != "sealed" or receipt.get("command") != archive.run
            or receipt.get("commitment") != record["commitment"] or receipt.get("files") != sorted(archive.files)):
        raise SealError("sealed-run-stale", "The sealed-test receipt belongs to another seal; run the sealed tests again.")
    if error := verification.result_error(receipt):
        raise SealError("sealed-run-failed", error)
    if error := verification.receipt_error(receipt, planning, target):
        raise SealError("sealed-run-stale", error)
    return str(path)


def gate(planning: Path, target_dir=None, *, final: bool) -> dict | None:
    """Plan gate: the archive matches its commitment. Final gate: revealed, unedited, run, passed and fresh."""
    try:
        record = _record(planning)
        if record is None:
            return None
        target = _target(planning, target_dir, record)
        archive = _revealed(planning, target, record) if final else _archive(target, record)
        payload = {"success": True, "commitment": record["commitment"], "files": len(archive.files),
                   "reseals": len(record.get("history", []))}
        if final:
            if copies := _copies(planning, target, archive):
                raise SealError("sealed-tests-leaked", "Sealed test copies exist outside their sealed paths.", copies=copies)
            payload["receipt_path"] = _check_run(planning, target, record, archive)
    except SealError as exc:
        payload = {"success": False, "error_code": exc.code, "error": str(exc), **exc.details}
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        payload = {"success": False, "error_code": "sealed-check-failed", "error": str(exc)}
    return gates.direct_gate("sealed-tests", payload["success"], payload)
