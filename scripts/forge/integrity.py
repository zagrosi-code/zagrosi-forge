"""Flag what a change does to weaken its own checks: skipped, deleted or loosened tests and new suppressions.

Finish scans the Git target from the commit implementation started on. Each blocking flag needs a recorded
reason before the final postflight passes; reasons live with review files, which receipts ignore.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
from typing import Any

from . import markdown as _markdown
from . import output as _output
from . import storage as _storage

RECORD = Path("implementation") / "code_review" / "integrity.json"
# A commit object id: SHA-1 or SHA-256.
COMMIT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")

CODE_SUFFIXES = frozenset({
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".go", ".rs", ".java", ".kt",
    ".kts", ".scala", ".groovy", ".rb", ".php", ".cs", ".fs", ".swift", ".m", ".mm", ".c", ".h", ".cc", ".cpp",
    ".cxx", ".hpp", ".vue", ".svelte", ".dart", ".ex", ".exs", ".erl", ".clj", ".lua", ".sh", ".bash", ".zsh",
})
JS_SUFFIXES = frozenset({".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte"})
TS_SUFFIXES = frozenset({".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte"})
CONFIG_NAMES = frozenset({
    "pyproject.toml", "setup.cfg", "tox.ini", "pytest.ini", ".coveragerc", "package.json", "codecov.yml",
    "codecov.yaml", ".codecov.yml", ".gitlab-ci.yml", "azure-pipelines.yml", "phpunit.xml", "phpunit.xml.dist",
})
CONFIG_PREFIXES = ("jest.config.", "vitest.config.", "playwright.config.", "karma.conf.", "cypress.config.",
                   ".nycrc", ".c8rc", ".mocharc")
CI_DIRECTORIES = (".github/workflows/", ".circleci/")

# Blocking kinds loosen what the change's own checks prove; `todo` and `stub` are listed only.
SKIP = re.compile(
    r"\bpytest\.mark\.(?:skip|skipif|xfail)\b|\bpytest\.(?:skip|xfail|importorskip)\("
    r"|\bunittest\.(?:skip|skipIf|skipUnless|expectedFailure)\b|\bself\.skipTest\("
    r"|\bt\.Skip(?:f|Now)?\(|@(?:Disabled|Ignore)\b|\[Ignore\b|\b(?:Fact|Theory)\s*\([^)]*\bSkip\s*="
    r"|\bmarkTest(?:Skipped|Incomplete)\(|\bXCTSkip(?:If|Unless)?\b"
)
JS_SKIP = re.compile(r"\b(?:it|test|describe|context|suite|specify)\.(?:skip|skipIf|todo|fixme)\b|\bthis\.skip\("
                     r"|(?<![\w.$])x(?:it|test|describe|context|specify)\s*\(")
# Rust tests also live in `#[cfg(test)]` modules of ordinary source files.
RUST_IGNORE = re.compile(r"#\[ignore\b")
FOCUS = re.compile(r"\b(?:it|test|describe|context|suite|specify)\.only\b|(?<![\w.$])f(?:it|describe|context)\s*\(")
SUPPRESSION = re.compile(
    r"eslint-disable|@ts-(?:ignore|expect-error|nocheck)\b|#\s*(?:(?:ruff|flake8):\s*)?noqa\b|#\s*type:\s*ignore\b"
    r"|#\s*pyright:\s*ignore\b|#\s*mypy:\s*ignore-errors\b|#\s*pylint:\s*(?:disable|skip-file)\b"
    r"|#\s*pragma:\s*no\s*cover\b|(?i:\bnolint\b)|#!?\[allow\(|@Suppress(?:Warnings|Lint)?\b"
    r"|#pragma\s+(?:warning\s+disable|(?:GCC|clang)\s+diagnostic\s+ignored)|rubocop:disable|swiftlint:disable"
    r"|(?:istanbul|c8|v8)\s+ignore\b|biome-ignore|deno-lint-ignore|@(?:phpstan-ignore|psalm-suppress)\b"
    r"|shellcheck\s+disable="
)
AS_ANY = re.compile(r"\bas\s+any\b")
TODO = re.compile(r"\b(?:TODO|FIXME|XXX|HACK)\b")
STUB = re.compile(
    r"\braise\s+NotImplementedError\b|\bthrow\s+new\s+Error\(\s*[\"'`](?i:not\s+implemented)"
    r"|\b(?:todo|unimplemented)!\(|\bpanic\(\s*\"(?i:todo|not\s+implemented)"
)
# kind: (blocking, ((pattern, suffixes it applies to or None for any code file, test files only), ...))
LINE_KINDS: dict[str, tuple[bool, tuple[tuple[re.Pattern[str], frozenset[str] | None, bool], ...]]] = {
    "test-skip": (True, ((SKIP, None, True), (JS_SKIP, JS_SUFFIXES, True), (RUST_IGNORE, frozenset({".rs"}), False))),
    "test-focus": (True, ((FOCUS, JS_SUFFIXES, True),)),
    "suppression": (True, ((SUPPRESSION, None, False), (AS_ANY, TS_SUFFIXES, False))),
    "todo": (False, ((TODO, None, False),)),
    "stub": (False, ((STUB, None, False),)),
}
ASSERTION = re.compile(
    r"\bassert\w*|\bexpect\s*\(|\.should\b|\bt\.(?:Error|Errorf|Fatal|Fatalf|Fail|FailNow)\("
    r"|\b(?:require|assert)\.\w+\(|\bself\.fail\(|\bverify\(|\bXCTAssert\w*\("
)
# A whole-line comment checks nothing, even when it holds an assertion.
COMMENT = re.compile(r"\s*(?:#(?![!\[])|//|/\*|\*|--|;|%)")
# Assertions that only check truthiness, presence or a call: replacing an exact one with these loosens it.
WEAK_ASSERTION = re.compile(
    r"\.toBeTruthy\(\)|\.toBeFalsy\(\)|\.toBeDefined\(\)|\.not\.toBeNull\(\)|\.not\.toBeUndefined\(\)"
    r"|\bexpect\.any(?:thing)?\(|\.toHaveBeenCalled\(\)|\bassert(?:True|False|IsNotNone|NotNull)\("
    r"|\.assert_called(?:_once)?\(\)|\bassert\.ok\(|\b(?:assert|require)\.(?:True|False|NotNil|NotEmpty)\("
    r"|^\s*assert\s+(?:not\s+)?[\w.]+(?:\(\))?\s*(?:,.*)?$|^\s*assert\s+.+\s+is\s+not\s+None\s*$"
)
THRESHOLD = re.compile(
    r"(?<!\w)(?P<key>(?:cov[_-])?fail[_-]under|min(?:imum)?[_-]coverage|coverage[_-]?threshold|threshold|target"
    r"|branches|functions|lines|statements|(?:test|hook|default|global)?[_-]?timeout(?:[_-]?(?:seconds|minutes|ms))?)"
    r"[\"']?\s*[:=]\s*[\"']?(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>ms|s|m|h)?",
    re.IGNORECASE,
)
SECONDS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


class IntegrityError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@contextmanager
def _refuse(code: str) -> Generator[None, None, None]:
    """Report a file the scan cannot read or write under its refusal code instead of a traceback."""
    try:
        yield
    except (OSError, ValueError) as exc:
        raise IntegrityError(code, str(exc)) from exc


@dataclass
class Hunk:
    removed: list[tuple[int, str]] = field(default_factory=list)
    added: list[tuple[int, str]] = field(default_factory=list)
    empties_file: bool = False


@dataclass
class FileChange:
    path: str
    status: str = "M"
    hunks: list[Hunk] = field(default_factory=list)
    old_path: str | None = None


def _unquote(token: str) -> str:
    """Decode Git's C-style quoted path; unquoted paths pass through."""
    if len(token) < 2 or token[0] != '"' or token[-1] != '"':
        return token
    body, out, index = token[1:-1], bytearray(), 0
    while index < len(body):
        if body[index] == "\\" and index + 1 < len(body):
            octal = body[index + 1:index + 4]
            if re.fullmatch(r"[0-7]{3}", octal):
                out.append(int(octal, 8))
                index += 4
                continue
            out.append(ESCAPES.get(body[index + 1], ord(body[index + 1]) & 0xFF))
            index += 2
            continue
        out.extend(body[index].encode())
        index += 1
    return out.decode("utf-8", "replace")


def _side_path(text: str) -> str | None:
    """A `--- a/x`, `+++ b/x` or rename path; Git appends a tab to unquoted paths that contain spaces."""
    text = _unquote(text.removesuffix("\t"))
    if text == "/dev/null":
        return None
    return text[2:] if text.startswith(("a/", "b/")) else text


def _header_path(rest: str) -> str:
    """The path in `diff --git a/x b/x`; both sides match unless a rename line follows."""
    if rest.startswith('"'):
        end = re.match(r'"(?:[^"\\]|\\.)*"', rest)
        return _side_path(end.group(0) if end else rest) or ""
    middle = len(rest) // 2
    if len(rest) % 2 and rest[middle] == " " and rest[2:middle] == rest[middle + 3:]:
        return rest[2:middle]
    return rest.rpartition(" b/")[2]


def _lines(text: str) -> list[str]:
    """Split at newlines only: `str.splitlines` also splits content at form feeds and Unicode separators."""
    return text.removesuffix("\n").split("\n") if text else []


def parse_diff(text: str) -> list[FileChange]:
    """Parse `git diff` output; hunk lengths, not leading characters, decide which lines are content."""
    changes: list[FileChange] = []
    current: FileChange | None = None
    old_left = new_left = 0
    old_line = new_line = 0
    hunk: Hunk | None = None
    for raw in _lines(text):
        line = raw.removesuffix("\r")
        if current is not None and hunk is not None and (old_left > 0 or new_left > 0):
            if line.startswith("\\"):
                continue
            marker, content = line[:1], line[1:]
            if marker == "-" and old_left > 0:
                hunk.removed.append((old_line, content))
                old_line, old_left = old_line + 1, old_left - 1
                continue
            if marker == "+" and new_left > 0:
                hunk.added.append((new_line, content))
                new_line, new_left = new_line + 1, new_left - 1
                continue
            # `diff.suppressBlankEmpty` prints a blank context line without its space.
            if marker in {" ", ""} and old_left > 0 and new_left > 0:
                old_line, new_line, old_left, new_left = old_line + 1, new_line + 1, old_left - 1, new_left - 1
                continue
            old_left = new_left = 0
        if line.startswith("diff --git "):
            current = FileChange(_header_path(line[len("diff --git "):]))
            changes.append(current)
            hunk = None
        elif current is None:
            continue
        elif line.startswith("new file mode"):
            current.status = "A"
        elif line.startswith("deleted file mode"):
            current.status = "D"
        elif line.startswith("rename from "):
            current.old_path = _side_path(line[len("rename from "):])
        elif line.startswith("rename to "):
            current.path, current.status = _side_path(line[len("rename to "):]) or current.path, "R"
        elif line.startswith(("--- ", "+++ ")) and hunk is None:
            current.path = _side_path(line[4:]) or current.path
        elif match := HUNK.match(line):
            old_start, old_count, new_start, new_count = (
                int(value) if value is not None else 1 for value in match.groups())
            hunk = Hunk(empties_file=new_start == 0 and new_count == 0)
            current.hunks.append(hunk)
            old_line, new_line = old_start, new_start
            old_left, new_left = old_count, new_count
    return changes


def _file_class(path: str) -> str | None:
    name = PurePosixPath(path).name
    suffix = PurePosixPath(path).suffix.lower()
    if (name in CONFIG_NAMES or name.startswith(CONFIG_PREFIXES)
            or (path.startswith(CI_DIRECTORIES) and suffix in {".yml", ".yaml"})):
        return "config"
    if suffix in CODE_SUFFIXES:
        # Cypress names specs `*.cy.ts`, which the shared test-path rule does not cover.
        return "test" if _markdown.is_test_path(path) or ".cy." in name else "code"
    return None


def _flag(kind: str, path: str, line: int | None, text: str, blocking: bool = True,
          identity: str | None = None) -> dict[str, Any]:
    """`identity` replaces the shown text in the id when more than that text defines the flag."""
    text = text.strip()
    return {"kind": kind, "path": path, "line": line, "text": text[:240], "blocking": blocking,
            "identity": text if identity is None else identity}


def _identify(flags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ids hash kind, path, identity and occurrence: they survive line shifts, and each repeat needs its own reason."""
    seen: Counter[tuple[str, str, str]] = Counter()
    identified = []
    for flag in flags:
        identity = (flag["kind"], flag["path"], flag.pop("identity"))
        seen[identity] += 1
        digest = hashlib.sha256("\0".join((*identity, str(seen[identity]))).encode()).hexdigest()[:12]
        identified.append({"id": digest, **flag})
    return identified


def _patterns(path: str, file_class: str | None) -> dict[str, list[re.Pattern[str]]]:
    """Each line kind's patterns that apply to this file."""
    if file_class not in {"test", "code"}:
        return {}
    suffix = PurePosixPath(path).suffix.lower()
    found = {kind: [pattern for pattern, suffixes, tests_only in alternatives
                    if (suffixes is None or suffix in suffixes) and (file_class == "test" or not tests_only)]
             for kind, (_, alternatives) in LINE_KINDS.items()}
    return {kind: patterns for kind, patterns in found.items() if patterns}


def _quoted(text: str, index: int) -> bool:
    """Whether `index` falls inside a string literal on its line; nothing after a comment start counts as quoted."""
    quote = None
    position = 0
    while position < index:
        char = text[position]
        if quote:
            if char == "\\":
                position += 1
            elif char == quote:
                quote = None
        elif char in "\"'`":
            quote = char
        elif char == "#" or text.startswith("//", position):
            return False
        position += 1
    return quote is not None


def _marker_tokens(patterns: list[re.Pattern[str]], text: str) -> list[str]:
    """Each marker outside string literals, with the rest of its line, so widening its arguments is no move."""
    return [" ".join(text[match.start():].split()) for pattern in patterns for match in pattern.finditer(text)
            if not _quoted(text, match.start())]


def _line_flags(change: FileChange, file_class: str | None, markers: dict[str, Counter[str]]) -> list[dict[str, Any]]:
    """Pattern kinds on added lines; a marker the change removes elsewhere, unchanged, moved."""
    flags = []
    for kind, patterns in _patterns(change.path, file_class).items():
        available = markers[kind]
        for hunk in change.hunks:
            for number, text in hunk.added:
                fresh = False
                for token in _marker_tokens(patterns, text):
                    if available[token]:
                        available[token] -= 1
                    else:
                        fresh = True
                if fresh:
                    flags.append(_flag(kind, change.path, number, text, LINE_KINDS[kind][0]))
    return flags


def _assertions(lines: list[tuple[int, str]]) -> list[tuple[int, str]]:
    return [(number, text.strip()) for number, text in lines if not COMMENT.match(text)
            and any(not _quoted(text, match.start()) for match in ASSERTION.finditer(text))]


def _assertion_flags(change: FileChange, removed_texts: set[str], moved: Counter[str]) -> list[dict[str, Any]]:
    """A removed assertion is lost unless the change adds it back anywhere or rewrites it in its own hunk."""
    flags, lost = [], []
    for hunk in change.hunks:
        gone = []
        for number, text in _assertions(hunk.removed):
            if moved[text]:
                moved[text] -= 1
            else:
                gone.append((number, text))
        rewrites = [line for line in _assertions(hunk.added) if line[1] not in removed_texts]
        for (_, before), (number, after) in zip(gone, rewrites, strict=False):
            if WEAK_ASSERTION.search(after) and not WEAK_ASSERTION.search(before):
                flags.append(_flag("assertion-loosened", change.path, number, after))
        lost.extend(gone[len(rewrites):])
    if lost:
        # One flag per file; its id covers every lost assertion, so losing another needs a new reason.
        flags.append(_flag("assertion-removed", change.path, lost[0][0], lost[0][1],
                           identity="\n".join(text for _, text in lost)))
    return flags


def _limit(match: re.Match[str]) -> float:
    return float(match["value"]) * SECONDS.get((match["unit"] or "").lower(), 1.0)


def _threshold_flags(change: FileChange) -> list[dict[str, Any]]:
    """Pair each removed limit with the next added one of its key: floors loosen when lowered or removed;
    timeouts and codecov's allowed drop (`threshold`) when raised or removed."""
    def limits(lines: list[tuple[int, str]]) -> list[tuple[str, float, int, str]]:
        return [(match["key"].lower().replace("-", "_"), _limit(match), number, text)
                for number, text in lines for match in THRESHOLD.finditer(text)]

    added = limits([line for hunk in change.hunks for line in hunk.added])
    flags = []
    for key, before, number, text in limits([line for hunk in change.hunks for line in hunk.removed]):
        replacement = next((item for item in added if item[0] == key), None)
        if replacement is None:
            flags.append(_flag("threshold-loosened", change.path, number, text))
            continue
        added.remove(replacement)
        after = replacement[1]
        if after > before if "timeout" in key or key == "threshold" else after < before:
            flags.append(_flag("threshold-loosened", change.path, replacement[2], replacement[3]))
    return flags


def scan(changes: list[FileChange]) -> list[dict[str, Any]]:
    """Flags in diff order, then by line and kind within each file; content the change moves is not new."""
    classes = [(change, _file_class(change.path)) for change in changes]
    removed_texts: set[str] = set()
    moved: Counter[str] = Counter()
    markers: dict[str, Counter[str]] = {kind: Counter() for kind in LINE_KINDS}
    for change, file_class in classes:
        if file_class == "test":
            removed_texts.update(text for hunk in change.hunks for _, text in _assertions(hunk.removed))
            moved.update(text for hunk in change.hunks for _, text in _assertions(hunk.added))
        for kind, patterns in _patterns(change.path, file_class).items():
            markers[kind].update(token for hunk in change.hunks for _, text in hunk.removed
                                 for token in _marker_tokens(patterns, text))
    flags: list[dict[str, Any]] = []
    for change, file_class in classes:
        found: list[dict[str, Any]] = []
        old_path = change.old_path or change.path
        if file_class == "test" and change.status == "D":
            found.append(_flag("test-deleted", change.path, None, ""))
        elif file_class == "test" and any(hunk.empties_file for hunk in change.hunks):
            found.append(_flag("test-emptied", change.path, None, ""))
        elif file_class == "test":
            found.extend(_assertion_flags(change, removed_texts, moved))
        elif old_path != change.path and _file_class(old_path) == "test":
            found.append(_flag("test-deleted", old_path, None, f"renamed to {change.path}"))
        if change.status != "D":
            found.extend(_line_flags(change, file_class, markers))
        if file_class == "config":
            found.extend(_threshold_flags(change))
        flags.extend(sorted(found, key=lambda flag: (flag["line"] or 0, flag["kind"])))
    return _identify(flags)


def scan_diff(text: str) -> list[dict[str, Any]]:
    return scan(parse_diff(text))


def _git(target_dir: Path, *args: str, env: dict[str, str] | None = None,
         stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=target_dir, env=env, input=stdin,
                              capture_output=True, check=False, timeout=120)
    except subprocess.TimeoutExpired as exc:
        raise IntegrityError("integrity-git-failed", f"Git did not finish within 120 seconds in {target_dir}.") from exc
    except OSError as exc:
        raise IntegrityError("integrity-no-git", f"Git could not run in {target_dir}: {exc}") from exc


def _stderr(result: subprocess.CompletedProcess[bytes]) -> str:
    return result.stderr.decode("utf-8", "replace").strip()


def head_commit(target_dir: Path) -> str | None:
    """The commit a new implementation starts from, when the target is a Git repository with one."""
    try:
        result = _git(target_dir, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    except IntegrityError:
        return None
    commit = result.stdout.decode("ascii", "replace").strip()
    return commit if result.returncode == 0 and COMMIT_ID.fullmatch(commit) else None


def _require_work_tree(target_dir: Path) -> None:
    inside = _git(target_dir, "rev-parse", "--is-inside-work-tree")
    if inside.returncode or inside.stdout.strip() != b"true":
        detail = _stderr(inside)
        raise IntegrityError("integrity-no-git", f"The integrity scan needs a Git work tree: {target_dir}"
                             + (f" ({detail})" if detail else ""))


def _resolve_base(target_dir: Path, revision: str) -> str:
    result = None if revision.startswith("-") else _git(target_dir, "rev-parse", "--verify", "--quiet",
                                                         f"{revision}^{{commit}}")
    commit = result.stdout.decode("ascii", "replace").strip() if result is not None else ""
    if result is None or result.returncode or not COMMIT_ID.fullmatch(commit):
        raise IntegrityError("integrity-unknown-base",
                             f"Base {revision!r} is not a commit here; pass --base with the commit the work started on.")
    ancestor = _git(target_dir, "merge-base", "--is-ancestor", commit, "HEAD")
    if ancestor.returncode == 1:
        raise IntegrityError("integrity-base-not-ancestor",
                             f"Base {revision!r} is not an ancestor of HEAD, so newer work there would look removed; "
                             f"pass --base with the output of git merge-base HEAD {revision}.")
    if ancestor.returncode:
        raise IntegrityError("integrity-git-failed", f"Git could not compare {revision!r} with HEAD: {_stderr(ancestor)}")
    return commit


def _excluded(planning_dir: Path, target_dir: Path) -> tuple[str, ...]:
    """Planning files inside the target are Forge's own records, not the change."""
    try:
        relative = planning_dir.resolve().relative_to(target_dir.resolve())
    except ValueError:
        return ()
    if relative == Path("."):
        return ("implementation/", "sections/", "reviews/", ".forge/")
    return (relative.as_posix() + "/",)


def collect_changes(target_dir: Path, base: str, excluded: tuple[str, ...] = ()) -> list[FileChange]:
    """Changes from base to the working tree; untracked files Git does not ignore count as added."""
    listed = _git(target_dir, "ls-files", "-z", "--others", "--exclude-standard")
    index = _git(target_dir, "rev-parse", "--git-path", "index")
    for result in (listed, index):
        if result.returncode:
            raise IntegrityError("integrity-git-failed", f"Git could not list the change: {_stderr(result)}")
    untracked = [name for name in listed.stdout.split(b"\0") if name
                 and not (text := name.decode("utf-8", "replace")).startswith(excluded) and _file_class(text)]
    with tempfile.TemporaryDirectory() as scratch:
        # Intent-to-add entries in a scratch copy of the index let rename detection pair files moved without
        # `git add`; the real index stays untouched.
        scratch_index = Path(scratch) / "index"
        with _refuse("integrity-git-failed"):
            shutil.copyfile(target_dir / index.stdout.decode("utf-8", "replace").strip(), scratch_index)
        env = {**os.environ, "GIT_INDEX_FILE": str(scratch_index)}
        if untracked:
            added = _git(target_dir, "--literal-pathspecs", "-c", "core.splitIndex=false", "add", "--intent-to-add",
                         "--pathspec-from-file=-", "--pathspec-file-nul", env=env, stdin=b"\0".join(untracked))
            if added.returncode:
                raise IntegrityError("integrity-git-failed", f"Git could not list untracked files: {_stderr(added)}")
        diff = _git(target_dir, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--unified=1",
                    "--find-renames", "--src-prefix=a/", "--dst-prefix=b/", "--relative", base, "--", env=env)
    if diff.returncode:
        raise IntegrityError("integrity-git-failed", f"Git could not diff the change: {_stderr(diff)}")
    return [change for change in parse_diff(diff.stdout.decode("utf-8", "replace"))
            if not change.path.startswith(excluded)]


def _load_record(planning_dir: Path) -> dict[str, Any]:
    path = planning_dir / RECORD
    if not path.exists():
        return {"version": 1, "justifications": {}}
    with _refuse("integrity-invalid-record"):
        record: object = _storage.load_json(path)
    if not isinstance(record, dict) or record.get("version") != 1 or not isinstance(record.get("base", ""), str):
        raise IntegrityError("integrity-invalid-record", f"Unexpected integrity record: {path}")
    reasons = record.get("justifications")
    if not isinstance(reasons, dict) or not all(
            isinstance(item, dict) and isinstance(item.get("reason"), str) and item["reason"].strip()
            for item in reasons.values()):
        raise IntegrityError("integrity-invalid-record", f"Unexpected integrity record: {path}")
    return record


def _recorded_base(planning_dir: Path, record: dict[str, Any]) -> str | None:
    from .state import load_implementation_config

    if record.get("base"):
        return record["base"]
    with _refuse("integrity-invalid-config"):
        base = load_implementation_config(planning_dir).get("base_commit")
    return base if isinstance(base, str) and base else None


def _report(planning_dir: Path, base: str, flags: list[dict[str, Any]], record: dict[str, Any]) -> dict[str, Any]:
    reasons = record["justifications"]
    for flag in flags:
        if flag["id"] in reasons:
            flag["justification"] = reasons[flag["id"]]["reason"]
    unjustified = [flag["id"] for flag in flags if flag["blocking"] and "justification" not in flag]
    payload: dict[str, Any] = {"success": not unjustified, "base": base, "record": str(planning_dir / RECORD),
                               "flags": flags, "unjustified": unjustified}
    if unjustified:
        payload["next_action"] = ("Revert each unjustified loosening, or record why it is right with integrity-scan "
                                  "--planning-dir PLANNING_DIR --justify ID REASON.")
    return payload


def postflight_report(planning_dir: Path, target_dir: Path) -> dict[str, Any] | None:
    """The final gate's scan, or None when no base was ever recorded (older plans, non-Git targets)."""
    try:
        record = _load_record(planning_dir)
        base = _recorded_base(planning_dir, record)
        if base is None:
            return None
        _require_work_tree(target_dir)
        base = _resolve_base(target_dir, base)
        return _report(planning_dir, base, scan(collect_changes(target_dir, base, _excluded(planning_dir, target_dir))),
                       record)
    except IntegrityError as exc:
        return {"success": False, "error_code": exc.code, "error": str(exc)}


def integrity_scan(args: argparse.Namespace) -> int:
    from .mutable_inputs import target_directory

    planning_dir = _storage.resolve_path(args.planning_dir)
    writes = bool(args.base or args.justify)
    try:
        with _refuse("integrity-invalid-config"):
            target_dir = target_directory(planning_dir, args.target_dir)
        _require_work_tree(target_dir)
        with ExitStack() as stack:
            if writes:  # concurrent justifications must not drop each other's reasons
                with _refuse("integrity-write-failed"):
                    stack.enter_context(_storage.file_lock(planning_dir / RECORD))
            record = _load_record(planning_dir)
            base = args.base or _recorded_base(planning_dir, record)
            if base is None:
                raise IntegrityError("integrity-no-base", "No base commit is recorded for this plan; pass --base with "
                                                          "the commit the work started on.")
            base = _resolve_base(target_dir, base)
            flags = scan(collect_changes(target_dir, base, _excluded(planning_dir, target_dir)))
            by_id = {flag["id"]: flag for flag in flags}
            for flag_id, reason in args.justify:
                if flag_id not in by_id:
                    raise IntegrityError("integrity-unknown-flag", f"No current flag has id {flag_id}; rerun the scan.")
                if not (reason := " ".join(reason.split())):
                    raise IntegrityError("integrity-empty-reason", f"Give a reason for {flag_id}.")
                flag = by_id[flag_id]
                record["justifications"][flag_id] = {"kind": flag["kind"], "path": flag["path"], "text": flag["text"],
                                                     "reason": reason}
            if writes:
                record["base"] = base
                record["justifications"] = {key: value for key, value in record["justifications"].items()
                                            if key in by_id}
                with _refuse("integrity-write-failed"):
                    _storage.write_json(planning_dir / RECORD, record)
    except IntegrityError as exc:
        return _output.print_json({"success": False, "error_code": exc.code, "error": str(exc)}, 1)
    payload = _report(planning_dir, base, flags, record)
    return _output.print_json(payload, 0 if payload["success"] else 1)
