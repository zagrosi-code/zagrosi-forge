"""Hand-written wrong versions for the mutation gate: unified diffs a builder saves beside the receipts.

Each diff changes one changed non-test file at lines the change touches. The gate applies
it to its copy after the built-in mutants and records it as a hand-written mutant; the
final gate reads the folder again, so a receipt never outlives the diffs it ran.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path, PurePosixPath

from . import verification
from .diffs import git_name
from .mutants import BREAK, compiles, split_lines
from .sealed import SealError

FOLDER = "wrong-versions"
SUFFIX = ".diff"
LIMIT = 20
MAX_BYTES = 1 << 20
HUNK = re.compile(r"@@ -(\d{1,9})(?:,(\d{1,9}))? \+(\d{1,9})(?:,(\d{1,9}))? @@")
FILE_CHANGES = ("new file mode", "deleted file mode", "rename from", "rename to", "copy from", "copy to",
                "Binary files", "GIT binary patch")
WHOLE_FILE = "creates, deletes, renames or copies a file, or changes a binary one"


def _refused(entry: str, reason: str) -> SealError:
    return SealError("mutation-wrong-version-invalid", f"Wrong version {entry} {reason}. Fix or remove it in "
                     f"implementation/verification/{FOLDER}/.", entry=entry)


def entries(planning: Path) -> list[Path]:
    """The saved wrong versions' folder entries in name order; none without the folder. A link or a file in its
    place is refused: it could bring diffs from anywhere."""
    folder = planning / "implementation" / "verification" / FOLDER
    try:
        present = verification._check_managed_path(planning, folder, directory=True)
    except ValueError:
        raise SealError("mutation-wrong-version-invalid", f"implementation/verification/{FOLDER} must be a folder, "
                        "not a link or a file, and so must the folders above it.", entry=FOLDER) from None
    return sorted(folder.iterdir(), key=lambda path: path.name) if present else []


def saved(planning: Path) -> bool:
    """Whether a wrong version is saved: a .diff entry in the folder."""
    return any(path.suffix == SUFFIX for path in entries(planning))


def _name(header: str) -> str:
    """A --- or +++ line's path, without the timestamp diff -u adds after a tab; a name Git quotes is decoded."""
    return git_name(header[4:].split("\t", 1)[0].rstrip())


def _hunk(entry: str, header: str, lines: list[str], index: int) -> tuple[tuple[int, list[tuple[str, str, bool]]], int]:
    """One hunk: its old start line and (kind, text, ends a line) rows, and the index after it."""
    match = HUNK.match(header)
    if not match:
        raise _refused(entry, f"does not parse: {header[:60]!r} is not a hunk header")
    start, old, new = int(match[1]), int(match[2] or 1), int(match[4] or 1)
    rows: list[list] = []
    while old or new or index < len(lines) and lines[index].startswith("\\"):
        if index >= len(lines):
            raise _refused(entry, "does not parse: a hunk ends before the line counts its header states")
        body = lines[index]
        index += 1
        kind, text = (body[:1], body[1:]) if body else (" ", "")  # some tools drop a blank context line's space
        if kind == "\\":  # "\ No newline at end of file" marks the row before
            if rows:
                rows[-1][2] = False
            continue
        if kind not in " -+" or (kind != "+" and not old) or (kind != "-" and not new):
            raise _refused(entry, f"does not parse: {body[:60]!r} does not fit its hunk")
        old -= kind != "+"
        new -= kind != "-"
        rows.append([kind, text, True])
    return (start, [(kind, text, ends) for kind, text, ends in rows]), index


def parse(entry: str, text: str) -> tuple[str, str, list[tuple[int, list[tuple[str, str, bool]]]]]:
    """The old and new names of the one file a unified diff changes, and its hunks."""
    # A UTF-8 byte order mark may lead; a line saved twice through a CRLF conversion ends in two carriage returns.
    lines = [line.rstrip("\r") for line in text.removeprefix("\ufeff").split("\n")]
    names: tuple[str, str] | None = None
    hunks: list = []
    index = headers = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if line.startswith(FILE_CHANGES):
            raise _refused(entry, WHOLE_FILE)
        if line.startswith("diff --git "):
            headers += 1
            if headers > 1 or names is not None:
                raise _refused(entry, "names more than one file")
        elif line.startswith("--- "):
            if names is not None:
                raise _refused(entry, "names more than one file")
            if index >= len(lines) or not lines[index].startswith("+++ "):
                raise _refused(entry, "does not parse: its --- line has no +++ line after it")
            names, index = (_name(line), _name(lines[index])), index + 1
        elif line.startswith("@@"):
            if names is None:
                raise _refused(entry, "does not parse: a hunk comes before the --- and +++ lines")
            hunk, index = _hunk(entry, line, lines, index)
            hunks.append(hunk)
        elif hunks and line.strip():
            raise _refused(entry, f"does not parse: {line[:60]!r} follows a hunk")
    if names is None or not hunks:
        raise _refused(entry, "does not parse: it holds no --- and +++ lines with a hunk")
    old, new = names
    if "/dev/null" in names:
        raise _refused(entry, WHOLE_FILE)
    if old.startswith("a/") and new.startswith("b/"):
        old, new = old[2:], new[2:]
    return PurePosixPath(old).as_posix(), PurePosixPath(new).as_posix(), hunks


def _target(entry: str, old: str, new: str, changed: dict[str, set[int]]) -> str:
    """The changed file the diff edits: named on both sides, or on one when diff -u compared it with a copy."""
    named = [name for name in dict.fromkeys((old, new)) if name in changed]
    if len(named) > 1:
        raise _refused(entry, "names more than one file")
    if not named:
        raise _refused(entry, f"names {new!r}, which is not a changed non-test file")
    return named[0]


def apply(entry: str, text: str, hunks) -> str:
    """The text with the hunks applied; each removed and context line must match the current file."""
    current = split_lines(text, keepends=True)
    ending = next((found[0] for line in current if (found := BREAK.search(line))), "\n")
    result: list[str] = []
    position = 0

    def put(lines: list[str]) -> None:
        for line in lines:
            if result and not BREAK.search(result[-1]):  # nothing may follow a last line without a line break
                raise _refused(entry, f"does not match the current file at line {position}: that line ends the file")
            result.append(line)

    for start, rows in hunks:
        old = sum(kind != "+" for kind, _, _ in rows)
        first = start - 1 if old else start  # a hunk that keeps no old line inserts after its start line
        if first < position:
            raise _refused(entry, f"has hunks that overlap or run out of order at line {start}")
        if first + old > len(current):
            raise _refused(entry, f"does not match the current file at line {start}")
        put(current[position:first])
        position = first
        for kind, line, ends in rows:
            if kind == "+":
                put([line + (ending if ends else "")])
                continue
            if BREAK.sub("", current[position]) != line:
                raise _refused(entry, f"does not match the current file at line {position + 1}")
            if kind == " ":
                put([current[position]])
            position += 1
    put(current[position:])
    return "".join(result)


def span(text: str, mutated: str) -> tuple[int, int, str, str]:
    """The smallest span of current lines an edit changes, their text and their replacement. A pure insertion spans
    the line before it, or the first line when it inserts at the top."""
    old, new = split_lines(text), split_lines(mutated)
    prefix = 0
    while prefix < min(len(old), len(new)) and old[prefix] == new[prefix]:
        prefix += 1
    suffix = 0
    while suffix < min(len(old), len(new)) - prefix and old[-1 - suffix] == new[-1 - suffix]:
        suffix += 1
    start, end = prefix + 1, len(old) - suffix
    if start > end:
        start = end = max(prefix, 1)
    return start, end, "\n".join(old[start - 1:end]), "\n".join(new[start - 1:len(new) - len(old) + end])


def _opcodes(original: str, mutated: str) -> tuple[list[str], list[str], list[tuple[str, int, int, int, int]]]:
    before, after = original.split("\n"), mutated.split("\n") if mutated else []
    return before, after, SequenceMatcher(None, before, after, autojunk=False).get_opcodes()


def touched(original: str, mutated: str) -> list[int]:
    """Indexes of the original lines an edit replaces or removes, and of the line before each insertion (the first
    line for one at the top): the lines it changes, without unchanged lines between its edits."""
    lines: set[int] = set()
    for tag, start, end, _, _ in _opcodes(original, mutated)[2]:
        if tag != "equal":
            lines.update(range(start, end) if end > start else [max(start - 1, 0)])
    return sorted(lines)


def rows(original: str, mutated: str) -> list[str]:
    """The edit as diff rows: removed and added lines, with unchanged lines between edits as context."""
    before, after, opcodes = _opcodes(original, mutated)
    found: list[str] = []
    for tag, start, end, first, last in opcodes:
        found += [f" {line}" for line in before[start:end]] if tag == "equal" else [
            *(f"-{line}" for line in before[start:end]), *(f"+{line}" for line in after[first:last])]
    return found


def load(planning: Path, target: Path, changed: dict[str, set[int]]) -> list[dict]:
    """The saved wrong versions in name order, each checked against the current change under target, as unrun
    mutants."""
    found = entries(planning)
    if len(found) > LIMIT:
        raise SealError("mutation-wrong-version-invalid", f"{len(found)} entries exceed the {LIMIT} wrong versions a "
                        f"run takes; keep the ones that best show what the tests must catch.", entry=FOLDER)
    versions = []
    for path in found:
        entry = path.name
        if path.suffix != SUFFIX or path.is_symlink() or not path.is_file():
            raise _refused(entry, "is not a regular .diff file")
        if path.stat().st_size > MAX_BYTES:
            raise _refused(entry, f"is larger than {MAX_BYTES >> 20} MiB")
        try:
            text = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            raise _refused(entry, "is not UTF-8 text") from None
        old, new, hunks = parse(entry, text)
        name = _target(entry, old, new, changed)
        try:
            source = (target / name).read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            raise _refused(entry, f"edits {name}, which is not UTF-8 text") from None
        mutated = apply(entry, source, hunks)
        line, end_line, original, replacement = span(source, mutated)
        if mutated == source or not changed[name].intersection(line + index for index in touched(original, replacement)):
            raise _refused(entry, "changes no line the change touches")
        # A file this Python cannot compile in the first place still runs: only the target's interpreter can judge it.
        versions.append({"path": name, "line": line, "end_line": end_line, "description": path.stem,
                         "original": original, "mutated": replacement, "source": mutated,
                         "compiles": not name.endswith(".py") or compiles(mutated) or not compiles(source)})
    return versions
