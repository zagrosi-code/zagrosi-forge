"""Forge storage."""

from __future__ import annotations

from datetime import datetime, timezone
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any
import json
import errno
import os
import stat
import subprocess
import sys
import tempfile
import time

from . import CLI_PATH
from . import models as _models
from . import policy as _policy
from . import session as _session

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_text(path: Path) -> str:
    context = _session._CLI_CONTEXT.get()
    if context is None or context["texts"] is None:
        return path.read_text(encoding="utf-8")
    path = path.absolute()
    _session.observe_path(path)
    signature = file_signature(path)
    cached = context["texts"].get(path)
    if cached is None or cached[0] != signature:
        cached = (signature, path.read_text(encoding="utf-8"))
        context["texts"][path] = cached
    return cached[1]


def file_signature(path: Path, current=None) -> tuple:
    current = current or path.stat()
    signature = (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, current.st_ctime_ns)
    if os.name == "nt" and stat.S_ISREG(current.st_mode):
        # Windows ctime is creation time; restored mtime cannot establish freshness.
        import hashlib

        with path.open("rb") as handle:
            return (*signature, hashlib.file_digest(handle, "sha256").digest())
    return signature


# Windows refuses to replace a file another process has open, as a reader holding no lock may for a moment; such
# reads are short, so a write waits for them this long.
REPLACE_WAIT_SECONDS = 2.0 if os.name == "nt" else 0.0


@contextmanager
def _atomic_write(path: Path, mode: str, **options):
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, mode, **options) as handle:
            yield handle
            handle.flush()
            os.fsync(handle.fileno())
        if path.exists():
            temporary.chmod(path.stat().st_mode & 0o777)
        _retry(lambda: os.replace(temporary, path), REPLACE_WAIT_SECONDS,
               lambda exc: isinstance(exc, PermissionError))
    finally:
        temporary.unlink(missing_ok=True)


def write_json(path: Path, payload: dict[str, Any]) -> None:
    """Publish complete bytes; a failed write leaves the previous state intact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    with _atomic_write(path, "w", encoding="utf-8") as handle:
        handle.write(content)


def write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _atomic_write(path, "wb") as handle:
        handle.write(content)


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(read_text(path))


def planning_state_dir(planning_dir: Path) -> Path:
    """DEC-003: the state directory holding this plan's outputs, else an existing one, else `.nicodeen`.

    `team migrate` adds `.nicodeen/team.json` beside a root plan's Forge-era outputs; those outputs keep
    `.forge`, and outputs already in both directories fail closed rather than split further.
    """
    names = _policy.STATE_DIRS
    holding = [name for name in names
               if any(os.path.lexists(planning_dir / name / entry) for entry in _policy.PLAN_OUTPUTS)]
    if len(holding) > 1:
        raise _models.AmbiguousStateError(planning_dir, holding)
    existing = holding or [name for name in names if os.path.lexists(planning_dir / name)]
    return planning_dir / (existing[0] if existing else names[0])


def progress_name(where: Path | str, present) -> str:
    """The run's progress file name; both names present could split its events, so fail closed."""
    found = tuple(name for name in _policy.PROGRESS_FILES if present(name))
    if len(found) > 1:
        raise _models.AmbiguousProgressError(where, found)
    return found[0] if found else _policy.PROGRESS_FILES[0]


def progress_path(directory: Path) -> Path:
    return directory / progress_name(directory, lambda name: os.path.lexists(directory / name))


def absolute_path_no_follow(raw: str | os.PathLike[str]) -> Path:
    expanded = Path(raw).expanduser()
    if not expanded.is_absolute():
        expanded = Path.cwd() / expanded
    return Path(os.path.abspath(os.fspath(expanded)))


# Commands hold these locks across Git and subprocess work, so a waiter must
# outlast a peer's whole command. The OS releases a lock when its owner exits,
# so a long wait never outlives a crashed peer.
LOCK_WAIT_SECONDS = 60.0
_LOCK_BUSY = frozenset({errno.EACCES, errno.EAGAIN, errno.EDEADLK})


def _lock_first_byte(descriptor: int, *, release: bool = False) -> None:
    if os.name == "nt":
        import msvcrt
        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK if release else msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(descriptor, fcntl.LOCK_UN if release else fcntl.LOCK_EX | fcntl.LOCK_NB)


def _retry(action: Callable[[], None], timeout_seconds: float, transient: Callable[[OSError], bool]) -> None:
    """Run action, retrying with capped backoff while it fails with a transient error and the wait lasts; then raise
    the last error."""
    deadline = time.monotonic() + timeout_seconds
    delay = 0.01
    while True:
        try:
            action()
            return
        except OSError as exc:
            remaining = deadline - time.monotonic()
            if not transient(exc) or remaining <= 0:
                raise
            time.sleep(min(delay, remaining))
            delay = min(delay * 2, 0.1)


@contextmanager
def exclusive_lock(descriptor: int, timeout_seconds: float, busy: Callable[[], Exception]):
    """Hold an OS lock on descriptor, open for writing, retrying with capped backoff; raise busy() once the wait runs
    out. Windows locks the first byte, and other systems flock the whole file.

    Windows refuses a write onto a byte another handle has locked, so an empty lock file gets its first byte only once
    this lock is held; the byte stays for older helpers, which write it before locking when they find the file empty."""
    try:
        _retry(lambda: _lock_first_byte(descriptor), timeout_seconds, lambda exc: exc.errno in _LOCK_BUSY)
    except OSError as exc:
        if exc.errno not in _LOCK_BUSY:
            raise
        raise busy() from exc
    try:
        if os.fstat(descriptor).st_size == 0:
            os.write(descriptor, b"\0")
        yield
    finally:
        _lock_first_byte(descriptor, release=True)


PLAN_IGNORE_HEADER = (f"# Written by {_policy.PRODUCT}: its lock files stay out of commits. Delete this line to keep "
                      "your own rules here.\n").encode()


def owns_plan_ignore(path: Path) -> bool:
    """Whether `path` is the lock ignore file nicodeen keeps: a regular file, not a link, opening with its header.
    Raises OSError when it cannot tell, such as for a file it cannot read."""
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as handle:
        return handle.read(len(PLAN_IGNORE_HEADER)) == PLAN_IGNORE_HEADER


# What the implementation folder's .gitignore names: itself, the plan's lock files and its findings records' locks.
PLAN_IGNORE_RULES = (".gitignore", *_policy.PLAN_LOCKS, f"code_review/**/*{_policy.FINDINGS_LOCK_SUFFIX}")


def _plan_implementation(lock_path: Path) -> Path | None:
    """The implementation folder of the plan that keeps the lock file `lock_path`, or None for any other lock."""
    for name in _policy.PLAN_LOCKS:
        parts = ("implementation", *name.split("/"))
        if lock_path.parts[-len(parts):] == parts:
            return lock_path.parents[len(parts) - 2]
    if lock_path.name.endswith(_policy.FINDINGS_LOCK_SUFFIX):
        for folder in lock_path.parents:
            if (folder.parent.name, folder.name) == ("implementation", "code_review"):
                return folder.parent
    return None


def _ignore_plan_locks(lock_path: Path) -> None:
    """When `lock_path` is one of a plan's lock files, keep the implementation folder's .gitignore naming exactly
    PLAN_IGNORE_RULES. Anything there that `owns_plan_ignore` does not claim, such as a link or a file without
    nicodeen's header, is the user's and stays as it is. The file only keeps locks out of commits, so failing to read
    or write it warns and the lock still guards its state."""
    implementation = _plan_implementation(lock_path)
    if implementation is None:
        return
    ignore = implementation / ".gitignore"
    body = PLAN_IGNORE_HEADER + "".join(f"/{rule}\n" for rule in PLAN_IGNORE_RULES).encode()
    try:
        if os.path.lexists(ignore) and (not owns_plan_ignore(ignore) or ignore.read_bytes() == body):
            return  # the user's, or nicodeen's and already current
        write_bytes(ignore, body)
    except OSError as exc:
        print(f"{_policy.PRODUCT}: lock ignore file skipped: {exc}", file=sys.stderr)


@contextmanager
def file_lock(path: Path, timeout_seconds: float = LOCK_WAIT_SECONDS):
    """Lock a stable sibling inode; the OS releases it when its owner exits."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(f"{path.name}.lock")
    with lock_path.open("a+b") as handle, exclusive_lock(
            handle.fileno(), timeout_seconds, lambda: TimeoutError(f"Timed out waiting for state lock: {lock_path}")):
        _ignore_plan_locks(lock_path)
        yield


def update_json_locked(path: Path, default_factory, mutator,
                       timeout_seconds: float = LOCK_WAIT_SECONDS) -> dict[str, Any]:
    with file_lock(path, timeout_seconds):
        state = load_json(path) if path.exists() else default_factory()
        mutator(state)
        write_json(path, state)
        return state


def resolve_path(raw: str) -> Path:
    return Path(raw).expanduser().resolve()


def git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def git_info(target_dir: Path) -> dict[str, Any]:
    root_result = git(["rev-parse", "--show-toplevel"], target_dir)
    if root_result.returncode != 0:
        return {"available": False, "root": None}

    root = Path(root_result.stdout.strip())
    branch_result = git(["branch", "--show-current"], root)
    branch = branch_result.stdout.strip() if branch_result.returncode == 0 else ""
    head_result = git(["rev-parse", "--verify", "--quiet", "HEAD"], root)
    status_result = git(["status", "--porcelain"], root)
    dirty = [line for line in status_result.stdout.splitlines() if line.strip()] if status_result.returncode == 0 else []
    protected = branch in {"main", "master"} or branch.startswith(("release/", "release-", "hotfix/", "hotfix-"))

    return {
        "available": True,
        "root": str(root),
        "branch": branch or None,
        "head": head_result.stdout.strip() if head_result.returncode == 0 else None,
        "is_protected_branch": protected,
        "working_tree_clean": not dirty,
        "dirty_files": dirty,
    }


def current_plugin_root() -> Path:
    return Path(str(CLI_PATH)).resolve().parents[1]
