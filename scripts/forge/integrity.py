"""Flag what a change does to weaken its own checks: skipped, deleted or loosened tests and new suppressions.

Finish scans the Git target from the commit implementation started on. Each blocking flag needs a recorded
reason before the final postflight passes; reasons live with review files, which receipts ignore.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
import hashlib
import math
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import subprocess
from typing import Any

from . import diffs as _diffs
from . import markdown as _markdown
from . import output as _output
from . import policy as _policy
from . import storage as _storage

RECORD = Path("implementation") / "code_review" / "integrity.json"
BASE_RULE = "the commit the whole-change diff starts from: on a branch, its merge base with the branch it builds on"
# A commit object id: SHA-1 or SHA-256.
COMMIT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
# The commit the first `implement-setup` recorded and its snapshot tree of uncommitted edits.
SetupStart = tuple[str | None, str | None]
# Setup's snapshot of uncommitted edits to files of every kind, which the rules check reads the change from.
CHANGE_TREE = "change_tree"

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
JS_SKIP = re.compile(r"\b(?:it|test|describe|context|suite|specify)\.(?:skip|skipIf|todo|fixme)\b"
                     r"|\bthis\.skip\("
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
    # xUnit, NUnit and MSTest; FluentAssertions; GoogleTest; Catch2; Gomega; Kotest
    r"|\bAssert\.\w+\(|\.Should\(|\b(?:EXPECT|ASSERT)_[A-Z_]+\(|\b(?:REQUIRE|CHECK)(?:_[A-Z_]+)?\(|\bExpect\("
    r"|\bshould(?:Be|NotBe|Have|NotHave|Contain|NotContain|Throw|Match|StartWith|EndWith)\w*"
)
# A whole-line comment checks nothing, even when it holds an assertion.
COMMENT = re.compile(r"\s*(?:#(?![!\[])|//|/\*|\*|--|;|%)")
# Assertions that only check truthiness, presence or a call: replacing an exact one with these loosens it.
WEAK_ASSERTION = re.compile(
    r"\.toBeTruthy\(\)|\.toBeFalsy\(\)|\.toBeDefined\(\)|\.not\.toBeNull\(\)|\.not\.toBeUndefined\(\)"
    r"|\bexpect\.any(?:thing)?\(|\.toHaveBeenCalled\(\)|\bassert(?:True|False|IsNotNone|NotNull)\("
    r"|\.assert_called(?:_once)?\(\)|\bassert\.ok\(|\b(?:assert|require)\.(?:True|False|NotNil|NotEmpty)\("
    r"|^\s*assert\s+(?:not\s+)?[\w.]+(?:\(\))?\s*(?:,.*)?$|^\s*assert\s+.+\s+is\s+not\s+None\s*$"
    r"|\bAssert\.(?:True|False|NotNull|IsTrue|IsFalse|IsNotNull)\(|\b(?:EXPECT|ASSERT)_(?:TRUE|FALSE)\("
)
NUMBER = r"\d[\d_]*(?:\.\d+)?"
# Keys stand alone: `max-statements` and `request_timeout` are no coverage floor or test timeout.
THRESHOLD = re.compile(
    r"(?<!\w)(?<!\w-)(?P<key>(?:cov[_-])?fail[_-]under|min(?:imum)?[_-]coverage|coverage[_-]?threshold|threshold|target"
    r"|branches|functions|lines|statements|(?:test|hook|default|global)?[_-]?timeout(?:[_-]?(?:seconds|minutes|ms))?)"
    rf"[\"']?\s*[:=]\s*[\"']?(?P<value>{NUMBER}(?:\s*\*\s*{NUMBER})*)\s*(?P<unit>ms|s|m|h)?",
    re.IGNORECASE,
)
# Comment lines in the config formats scanned; `--` starts an option there, as in pytest's `addopts`.
CONFIG_COMMENT = re.compile(r"\s*(?:#|;|//|/\*|\*\s)")
SECONDS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
# The mode Git ends a header line with for a nested repository's commit, a submodule's.
GITLINK = " 160000"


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
    # Each side's lines the hunk shows, context included, by number: what follows a marker.
    old_side: dict[int, str] = field(default_factory=dict)
    new_side: dict[int, str] = field(default_factory=dict)
    empties_file: bool = False


@dataclass
class FileChange:
    path: str
    status: str = "M"
    hunks: list[Hunk] = field(default_factory=list)
    old_path: str | None = None
    # A nested repository's commit, whose only lines name the commit.
    gitlink: bool = False


def _side_path(text: str) -> str | None:
    """A `--- a/x`, `+++ b/x` or rename path; Git appends a tab to unquoted paths that contain spaces."""
    text = _diffs.git_name(text.removesuffix("\t"))
    if text == "/dev/null":
        return None
    return text[2:] if text.startswith(("a/", "b/")) else text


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
                hunk.old_side[old_line] = content
                old_line, old_left = old_line + 1, old_left - 1
                continue
            if marker == "+" and new_left > 0:
                hunk.added.append((new_line, content))
                hunk.new_side[new_line] = content
                new_line, new_left = new_line + 1, new_left - 1
                continue
            # `diff.suppressBlankEmpty` prints a blank context line without its space.
            if marker in {" ", ""} and old_left > 0 and new_left > 0:
                hunk.old_side[old_line] = hunk.new_side[new_line] = content
                old_line, new_line, old_left, new_left = old_line + 1, new_line + 1, old_left - 1, new_left - 1
                continue
            old_left = new_left = 0
        if line.startswith("diff --git "):
            # Rename and `---`/`+++` lines name the file when spaces leave the header ambiguous.
            current = FileChange(_diffs.header_name(line[len("diff --git "):]) or "")
            changes.append(current)
            hunk = None
        elif current is None:
            continue
        elif line.startswith("new file mode"):
            current.status, current.gitlink = "A", line.endswith(GITLINK)
        elif line.startswith("deleted file mode"):
            current.status, current.gitlink = "D", line.endswith(GITLINK)
        elif line.startswith("index ") and hunk is None:
            current.gitlink = current.gitlink or line.endswith(GITLINK)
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
    suffix = PurePosixPath(path).suffix.lower()
    if file_class == "config" and suffix in CODE_SUFFIXES:
        file_class = "code"  # an executable config, such as `jest.config.js`, runs like code
    if file_class not in {"test", "code"}:
        return {}
    found = {kind: [pattern for pattern, suffixes, tests_only in alternatives
                    if (suffixes is None or suffix in suffixes) and (file_class == "test" or not tests_only)]
             for kind, (_, alternatives) in LINE_KINDS.items()}
    return {kind: patterns for kind, patterns in found.items() if patterns}


def _context(text: str, index: int) -> str:
    """What `index` falls in on its line: `string`, `comment` or `code`; a quote inside a comment opens nothing."""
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
            return "comment"
        position += 1
    return "string" if quote else "code"


def _normalized(text: str | None) -> str:
    return " ".join(text.split()) if text else ""


def _markers(patterns: list[re.Pattern[str]], text: str, following: str | None) -> tuple[tuple[str, ...], str] | None:
    """A line's markers outside string literals, each with the rest of its line so widening its arguments is new,
    and the line's identity: the whole line, plus the next one when the markers stand alone above it."""
    found = [match for pattern in patterns for match in pattern.finditer(text) if _context(text, match.start()) != "string"]
    if not found:
        return None
    alone = not re.search(r"\w", text[:min(match.start() for match in found)])
    return (tuple(sorted(_normalized(text[match.start():]) for match in found)),
            _normalized(text) + ("\n" + _normalized(following) if alone else ""))


def _new_markers(classes: list[tuple[FileChange, str | None]]) -> list[list[tuple[str, int, str]]]:
    """Each file's added marker lines that no removed one pays for. In its own hunk, a removed line with the same
    markers pays, so code beside a marker may change; elsewhere, only a removed line with the same identity."""
    pending: list[tuple[int, str, int, str, str]] = []
    spare: dict[str, Counter[str]] = {kind: Counter() for kind in LINE_KINDS}
    for index, (change, file_class) in enumerate(classes):
        for kind, patterns in _patterns(change.path, file_class).items():
            for hunk in change.hunks:
                removed = [found for number, text in hunk.removed
                           if (found := _markers(patterns, text, hunk.old_side.get(number + 1)))]
                for number, text in hunk.added:
                    if (found := _markers(patterns, text, hunk.new_side.get(number + 1))) is None:
                        continue
                    if (same := next((item for item in removed if item[0] == found[0]), None)) is not None:
                        removed.remove(same)
                    else:
                        pending.append((index, kind, number, text, found[1]))
                spare[kind].update(identity for _, identity in removed)
    new: list[list[tuple[str, int, str]]] = [[] for _ in classes]
    for index, kind, number, text, identity in pending:
        if spare[kind][identity]:
            spare[kind][identity] -= 1
        else:
            new[index].append((kind, number, text))
    return new


def _assertions(lines: list[tuple[int, str]]) -> list[tuple[int, str]]:
    return [(number, text.strip()) for number, text in lines if not COMMENT.match(text)
            and any(_context(text, match.start()) != "string" for match in ASSERTION.finditer(text))]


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
    value = math.prod(float(factor.replace("_", "")) for factor in match["value"].split("*"))
    return value * SECONDS.get((match["unit"] or "").lower(), 1.0)


Limit = tuple[str, float, int, str]


def _pair(removed: list[Limit], added: list[Limit], pairs: list[tuple[Limit, Limit]]) -> list[Limit]:
    """Pair each removed limit with the first added one of its key, which leaves `added`; return the unpaired."""
    unpaired = []
    for item in removed:
        if (match := next((candidate for candidate in added if candidate[0] == item[0]), None)) is None:
            unpaired.append(item)
        else:
            added.remove(match)
            pairs.append((item, match))
    return unpaired


def _threshold_flags(change: FileChange) -> list[dict[str, Any]]:
    """Pair each removed limit with an added one of its key, within its hunk first: floors loosen when lowered or
    removed; timeouts and codecov's allowed drop (`threshold`) when raised or removed. Commented-out lines set no limit."""
    def limits(lines: list[tuple[int, str]]) -> list[Limit]:
        return [(match["key"].lower().replace("-", "_"), _limit(match), number, text)
                for number, text in lines if not CONFIG_COMMENT.match(text)
                for match in THRESHOLD.finditer(text)]

    pairs: list[tuple[Limit, Limit]] = []
    removed: list[Limit] = []
    added: list[Limit] = []
    for hunk in change.hunks:
        hunk_added = limits(hunk.added)
        removed.extend(_pair(limits(hunk.removed), hunk_added, pairs))
        added.extend(hunk_added)
    flags = [_flag("threshold-loosened", change.path, number, text) for _, _, number, text in _pair(removed, added, pairs)]
    for (key, before, _, _), (_, after, number, text) in pairs:
        if after > before if "timeout" in key or key == "threshold" else after < before:
            flags.append(_flag("threshold-loosened", change.path, number, text))
    return flags


def _leaves_suite(old: str, new: str) -> bool:
    """Whether a renamed test leaves its runner's collection: out of test paths, to a name without a test pattern
    such as `test_*.py` or `*.test.ts`, or into Go's ignored `testdata` folders."""
    old_path, new_path = PurePosixPath(old), PurePosixPath(new)
    return (_file_class(new) != "test"
            or (_markdown.is_test_path(old_path.name) and not _markdown.is_test_path(new_path.name))
            or ("testdata" in new_path.parts[:-1] and "testdata" not in old_path.parts[:-1]))


def scan(changes: list[FileChange]) -> list[dict[str, Any]]:
    """Flags in diff order, then by line and kind within each file; content the change moves is not new."""
    classes = [(change, _file_class(change.path)) for change in changes]
    removed_texts: set[str] = set()
    moved: Counter[str] = Counter()
    for change, file_class in classes:
        if file_class == "test":
            removed_texts.update(text for hunk in change.hunks for _, text in _assertions(hunk.removed))
            moved.update(text for hunk in change.hunks for _, text in _assertions(hunk.added))
    new_markers = _new_markers(classes)
    flags: list[dict[str, Any]] = []
    for (change, file_class), markers in zip(classes, new_markers, strict=True):
        found: list[dict[str, Any]] = []
        old_path = change.old_path or change.path
        if file_class == "test" and change.status == "D":
            found.append(_flag("test-deleted", change.path, None, ""))
        elif file_class == "test" and any(hunk.empties_file for hunk in change.hunks):
            found.append(_flag("test-emptied", change.path, None, ""))
        elif old_path != change.path and _file_class(old_path) == "test" and _leaves_suite(old_path, change.path):
            found.append(_flag("test-deleted", old_path, None, f"renamed to {change.path}"))
        elif file_class == "test":
            found.extend(_assertion_flags(change, removed_texts, moved))
        found.extend(_flag(kind, change.path, number, text, LINE_KINDS[kind][0]) for kind, number, text in markers)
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
                             f"Base {revision!r} is not a commit here; pass --base with {BASE_RULE}.")
    ancestor = _git(target_dir, "merge-base", "--is-ancestor", commit, "HEAD")
    if ancestor.returncode == 1:
        raise IntegrityError("integrity-base-not-ancestor",
                             f"Base {revision!r} is not an ancestor of HEAD, so newer work there would look removed; "
                             f"pass --base with {BASE_RULE}.")
    if ancestor.returncode:
        raise IntegrityError("integrity-git-failed", f"Git could not compare {revision!r} with HEAD: {_stderr(ancestor)}")
    return commit


def _excluded(planning_dir: Path, target_dir: Path) -> tuple[str, ...]:
    """Planning files inside the target are the plugin's own records, not the change."""
    try:
        relative = planning_dir.resolve().relative_to(target_dir.resolve())
    except ValueError:
        return ()
    if relative == Path("."):
        return ("implementation/", "sections/", "reviews/", *(f"{name}/" for name in _policy.STATE_DIRS))
    return (relative.as_posix() + "/",)


def _checked(result: subprocess.CompletedProcess[bytes], doing: str) -> subprocess.CompletedProcess[bytes]:
    if result.returncode:
        raise IntegrityError("integrity-git-failed", f"Git could not {doing}: {_stderr(result)}")
    return result


def _size(path: Path) -> float:
    """A file's size without following a link; infinite when it cannot be read, so a size cap leaves it out."""
    try:
        return path.lstat().st_size
    except OSError:
        return math.inf


@contextmanager
def _scratch_index(target_dir: Path, excluded: tuple[str, ...], *add: str, every_file: bool = False,
                   max_file_bytes: int | None = None) -> Generator[dict[str, str], None, None]:
    """Git's environment over a scratch copy of the index that reads hidden entries again and holds the untracked
    files Git does not ignore, added with `add` options: the code, test and config files the scan reads, or with
    `every_file` all of them, each at most `max_file_bytes` when given. The real index stays untouched."""
    from .mutable_inputs import _IGNORED_SOURCE_DIRECTORIES

    listed = _checked(_git(target_dir, "ls-files", "-z", "--others", "--exclude-standard"), "list the change")
    # Like receipts, skip dependency and tool folders such as an unignored `venv/`, and nested repositories, which
    # Git lists as folders.
    untracked = [name for name in listed.stdout.split(b"\0") if name and not name.endswith(b"/")
                 and not (text := name.decode("utf-8", "replace")).startswith(excluded)
                 and (every_file or _file_class(text))
                 and _IGNORED_SOURCE_DIRECTORIES.isdisjoint(text.split("/")[:-1])
                 and (max_file_bytes is None or _size(target_dir / os.fsdecode(name)) <= max_file_bytes)]
    with ExitStack() as stack:
        with _refuse("integrity-git-failed"):
            revealed = stack.enter_context(_diffs.revealed_index(target_dir))
        # Pairing works per hunk, so neither `GIT_DIFF_OPTS` nor `diff.interHunkContext` may widen or merge them.
        env = {key: value for key, value in revealed.items() if key != "GIT_DIFF_OPTS"}
        if untracked:
            _checked(_git(target_dir, "--literal-pathspecs", "-c", "core.splitIndex=false", "add", *add,
                          "--pathspec-from-file=-", "--pathspec-file-nul", env=env, stdin=b"\0".join(untracked)),
                     "list untracked files")
        yield env


def collect_changes(target_dir: Path, base: str, excluded: tuple[str, ...] = (), *, every_file: bool = False,
                    max_file_bytes: int | None = None) -> list[FileChange]:
    """Changes from base, a commit or setup's snapshot tree, to the working tree; untracked files Git does not ignore
    count as added: those the scan reads, or with `every_file` all of them, but none under `excluded`, whose tracked
    files callers leave out. Git diffs a file over `max_file_bytes` as binary, so it keeps its path but no lines."""
    limit = ("-c", f"core.bigFileThreshold={max_file_bytes}") if max_file_bytes is not None else ()
    # Intent-to-add entries let rename detection pair files moved without `git add`.
    with _scratch_index(target_dir, excluded, "--intent-to-add", every_file=every_file) as env:
        diff = _checked(_git(target_dir, *limit, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--unified=1",
                             "--inter-hunk-context=0", "--find-renames", "--src-prefix=a/", "--dst-prefix=b/",
                             "--submodule=short", "--relative", base, "--", env=env), "diff the change")
    return parse_diff(diff.stdout.decode("utf-8", "replace"))


def outside(change: FileChange, inside: Callable[[str], bool]) -> FileChange | None:
    """`change` without the paths `inside` holds: None when they hold its file, and a rename across their edge as the
    side left outside, an added or a deleted file with that side's lines only."""
    new, old = not inside(change.path), change.old_path is not None and not inside(change.old_path)
    if change.old_path is None or new == old:
        return change if new else None
    if new:
        return replace(change, status="A", old_path=None,
                       hunks=[replace(hunk, removed=[], old_side={}) for hunk in change.hunks])
    return replace(change, path=change.old_path, status="D", old_path=None,
                   hunks=[replace(hunk, added=[], new_side={}) for hunk in change.hunks])


def start_snapshot(planning_dir: Path, target_dir: Path, every_file: bool = False,
                   max_file_bytes: int | None = None) -> str | None:
    """The tree of the working tree as the scan reads it, or with `every_file` as the rules check reads it, without
    untracked files over `max_file_bytes`, which that check reads by path only; None when that is the tree of `HEAD`.
    Setup allows uncommitted edits, and the change is read from this so edits made before the work are not part of
    it."""
    with _scratch_index(target_dir, _excluded(planning_dir, target_dir), every_file=every_file,
                        max_file_bytes=max_file_bytes) as env:
        _checked(_git(target_dir, "-c", "core.splitIndex=false", "add", "--update", "--", ".", env=env),
                 "snapshot uncommitted edits")
        tree = _checked(_git(target_dir, "write-tree", env=env), "snapshot uncommitted edits")
    snapshot = tree.stdout.decode("ascii", "replace").strip()
    head = _git(target_dir, "rev-parse", "--verify", "--quiet", "HEAD^{tree}")
    return None if head.returncode == 0 and head.stdout.decode("ascii", "replace").strip() == snapshot else snapshot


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


def _setup_start(planning_dir: Path, every_file: bool = False) -> SetupStart:
    """The commit the first `implement-setup` recorded, and its snapshot of uncommitted edits, when it recorded them:
    of the files the scan reads, or with `every_file` of all files, which a run set up before that snapshot lacks."""
    from .state import load_implementation_config

    with _refuse("integrity-invalid-config"):
        config = load_implementation_config(planning_dir)
    key = CHANGE_TREE if every_file and config.get(CHANGE_TREE) is not None else "base_tree"
    base, tree = config.get("base_commit"), config.get(key)
    if tree is not None and not (isinstance(tree, str) and COMMIT_ID.fullmatch(tree)):
        raise IntegrityError("integrity-invalid-config", f"The implementation config's {key} is not an object id.")
    return (base if isinstance(base, str) and base else None), tree


def hidden_checks(target_dir: Path, excluded: tuple[str, ...] = ()) -> list[tuple[str, str, str]]:
    """Test and config paths Git skips reading, each with its flag and the command that clears it."""
    return [(path, flag, f"git update-index --no-{flag} -- {shlex.quote(path)}")
            for path, flag in _diffs.hidden_paths(target_dir)
            if _file_class(path) in {"test", "config"} and not path.startswith(excluded)]


def _start(target_dir: Path, setup: SetupStart, base: str) -> tuple[str, list[dict[str, Any]]]:
    """What the change is read from: setup's snapshot of uncommitted edits when the base is setup's commit and the
    snapshot survives, else the base. Another base than setup's, or a lost snapshot, adds a flag."""
    setup_base, tree = setup
    if setup_base is not None and base != setup_base:
        return base, [_flag("base-moved", ".", None, f"Scan base moved from {setup_base[:12]} to {base[:12]}",
                            identity=f"{setup_base} {base}")]
    if tree is not None and _git(target_dir, "cat-file", "-e", f"{tree}^{{tree}}").returncode == 0:
        return tree, []
    if tree is not None:
        return base, [_flag("snapshot-lost", ".", None, f"Setup's snapshot {tree[:12]} of uncommitted edits is gone, "
                            "so edits made before the work count as new", identity=tree)]
    return base, []


def _flags(planning_dir: Path, target_dir: Path, setup: SetupStart, base: str) -> list[dict[str, Any]]:
    """Scanning from another commit than setup's, or without its snapshot, leaves part of the change unscanned or
    counts earlier edits as new, so either needs a reason too; so does a test or config file Git skips reading."""
    excluded = _excluded(planning_dir, target_dir)
    source, flags = _start(target_dir, setup, base)
    with _refuse("integrity-git-failed"):
        hidden = hidden_checks(target_dir, excluded)
    flags.extend(_flag("hidden-index-state", path, None, f"Git skips reading this {flag} file until you run: {command}",
                       identity=flag) for path, flag, command in hidden)
    return _identify(flags) + scan([change for change in collect_changes(target_dir, source, excluded)
                                    if not change.path.startswith(excluded)])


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


def _recorded_base(planning_dir: Path, target_dir: Path,
                   every_file: bool = False) -> tuple[dict[str, Any], SetupStart, str] | None:
    """The integrity record, setup's start and the scan's base resolved in the work tree; None when no base was ever
    recorded."""
    record = _load_record(planning_dir)
    setup = _setup_start(planning_dir, every_file)
    base = record.get("base") or setup[0]
    if base is None:
        return None
    _require_work_tree(target_dir)
    return record, setup, _resolve_base(target_dir, base)


def current_change(planning_dir: Path, target_dir: Path,
                   max_file_bytes: int) -> tuple[str, list[FileChange]] | None:
    """The scan's base and the change of files of every kind outside the plan's records, read from setup's every-file
    snapshot, a file over `max_file_bytes` without lines; None when no base was ever recorded. Raises IntegrityError
    when Git cannot read the change."""
    if (recorded := _recorded_base(planning_dir, target_dir, every_file=True)) is None:
        return None
    _, setup, base = recorded
    source, _ = _start(target_dir, setup, base)
    excluded = _excluded(planning_dir, target_dir)
    changes = collect_changes(target_dir, source, excluded, every_file=True, max_file_bytes=max_file_bytes)
    return base, [kept for change in changes
                  if (kept := outside(change, lambda path: path.startswith(excluded))) is not None]


def postflight_report(planning_dir: Path, target_dir: Path) -> dict[str, Any] | None:
    """The final gate's scan, or None when no base was ever recorded (older plans, non-Git targets)."""
    try:
        if (recorded := _recorded_base(planning_dir, target_dir)) is None:
            return None
        record, setup, base = recorded
        return _report(planning_dir, base, _flags(planning_dir, target_dir, setup, base), record)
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
            setup = _setup_start(planning_dir)
            base = args.base or record.get("base") or setup[0]
            if base is None:
                raise IntegrityError("integrity-no-base", f"No base commit is recorded for this plan; pass --base with "
                                                          f"{BASE_RULE}.")
            base = _resolve_base(target_dir, base)
            flags = _flags(planning_dir, target_dir, setup, base)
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
