"""Check the learning loop's lessons file: `.nicodeen/lessons.md` in the target, or a Forge-era `.forge/lessons.md`.

An entry may open with `id:`, `level:`, `paths:` and `superseded_by:` lines that make it a rule; one without
`level` stays advisory."""

from __future__ import annotations

import codecs
import re
from pathlib import Path
from typing import Any

from . import markdown as _markdown
from . import policy as _policy
from . import rule_sources as _rule_sources

# DEC-003: a Forge-era target keeps its lessons in `.forge`; receipts ignore either file.
PATHS = tuple(f"{state}/lessons.md" for state in _policy.STATE_DIRS)
# Plan research reads the file each run, so it stays small: retire or merge entries before adding.
MAX_ENTRIES = 30
MAX_BYTES = 12_000
FIELDS = ("applies_when", "retire_when")
# Rule fields count only in the `name: value` lines directly under the title, so prose further down never parses
# as one.
RULE_FIELDS = ("id", "level", "paths", "superseded_by")
FIELD_LINE = re.compile(r"([a-z_]+):(.*)")
# A rule field written another way never counts, so it warns.
LOOSE_FIELD = re.compile(r"[ \t]*([A-Za-z_]+)[ \t]*:")


def _read(target_dir: Path) -> tuple[dict[str, Any], str | None] | None:
    """The report so far with the file's text, or with None when the text cannot be used, its last problem saying
    why; None without the file."""
    found = [name for name in PATHS if (target_dir / name).is_file()]
    if not found:
        return None
    name, path = found[0], target_dir / found[0]
    report: dict[str, Any] = {"path": name, "entries": 0, "bytes": 0}
    # Plan research reads one file, so a second would hide its entries.
    if len(found) > 1:
        return {**report, "problems": [f"{found[1]} and {name} both exist; merge them into {name}."]}, None
    # A link, as the file or as the folder holding it, could read outside the target.
    if path.is_symlink() or path.parent.is_symlink():
        return {**report, "problems": [f"{name} is reached through a symbolic link."]}, None
    try:
        data = path.read_bytes()
    except OSError as error:
        return {**report, "problems": [f"{name} cannot be read: {error.strerror or error}."]}, None
    # Count the bytes every checkout shares: no byte order mark, LF line endings.
    data = data.removeprefix(codecs.BOM_UTF8).replace(b"\r\n", b"\n")
    problems = []
    if len(data) > MAX_BYTES:
        problems.append(f"{name} has {len(data)} bytes; the cap is {MAX_BYTES}. Retire or merge entries.")
    try:
        text: str | None = data.decode("utf-8")
    except UnicodeDecodeError:
        text = None
        problems.append(f"{name} is not UTF-8 text.")
    return {**report, "bytes": len(data), "problems": problems}, text


def _fields(title: str, lines: list[str], title_line: int) -> tuple[dict[str, str], list[str], list[str]]:
    """An entry's rule fields, the defects that make them unusable, and warnings for field lines too far down."""
    fields: dict[str, str] = {}
    defects: list[str] = []
    warnings: list[str] = []
    leading = True
    for offset, line in enumerate(lines, 1):
        match = FIELD_LINE.fullmatch(line)
        leading = leading and match is not None
        if match is None:
            loose = LOOSE_FIELD.match(line)
            if loose and loose[1].casefold() in RULE_FIELDS:
                warnings.append(f"Lesson '{title}' has {loose[1]}: on line {title_line + offset}, which does not "
                                f"count; write {loose[1].casefold()}: in lowercase at the start of the line.")
            continue
        if match[1] not in RULE_FIELDS:
            continue
        name, value = match[1], match[2].strip(" \t")
        if not leading:
            warnings.append(f"Lesson '{title}' has {name}: on line {title_line + offset}, below its opening lines, "
                            "so it does not count; move it directly under the title.")
        elif name in fields:
            defects.append(f"Lesson '{title}' repeats {name}.")
        else:
            fields[name] = value
            if not value:
                defects.append(f"Lesson '{title}' has an empty {name}.")
    if (value := fields.get("id")) and not _rule_sources.ID.fullmatch(value):
        defects.append(f"Lesson '{title}' has id {value!r}; use at most 64 letters, digits, '.', '_' or '-', "
                       "starting with a letter or digit.")
    if value := fields.get("level"):
        level = " ".join(value.upper().split())
        if level not in _rule_sources.LEVELS:
            defects.append(f"Lesson '{title}' has level {value!r}; use MUST, MUST NOT, SHOULD or SHOULD NOT.")
        elif "id" not in fields:
            defects.append(f"Lesson '{title}' has a level but no id.")
        fields["level"] = level
    for pattern in _patterns(fields):
        if problem := _rule_sources.pattern_problem(pattern):
            defects.append(f"Lesson '{title}' has paths entry {pattern!r}, which {problem}.")
    return fields, defects, warnings


def _patterns(fields: dict[str, str]) -> list[str]:
    return [item.strip() for item in fields["paths"].split(",")] if fields.get("paths") else []


def _entries(text: str, name: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Each entry under a `##` heading: its title, title line, text, rule fields, problems, the defects among them
    and warnings; and the file's own warnings.

    HTML comments and fenced or indented code never start an entry or give one a field; an entry's text keeps its
    code examples and leaves out comments, which hold disabled text."""
    entries: list[dict[str, Any]] = []
    owners: dict[str, str] = {}
    shown = [line.rstrip() for line in _markdown.LINE_ENDING.split(_markdown.visible_markdown(text))]
    visible, warnings = _rule_sources.visible_lines(name, text)
    headings = [(index, heading[1]) for index, line in enumerate(visible)
                if (heading := _markdown.atx_heading(line)) and heading[0] == 2]
    for (start, title), end in zip(headings, [*(index for index, _ in headings[1:]), len(visible)]):
        rest = visible[start + 1:end]
        fields, defects, notes = _fields(title, rest, start + 1)
        if (identifier := fields.get("id")) and identifier in owners:
            defects.append(f"Lesson '{title}' repeats the id {identifier!r} of lesson '{owners[identifier]}'.")
        elif identifier:
            owners[identifier] = title
        missing = [f"Lesson '{title}' lacks {field}." for field in FIELDS
                   if not any(re.match(rf"{field}:[ \t]*\S", line) for line in rest)]
        entries.append({"title": title, "line": start + 1, "text": "\n".join([title, *shown[start + 1:end]]).strip(),
                        "fields": fields, "problems": missing + defects, "defects": defects, "warnings": notes})
    return entries, warnings


def check(target_dir: Path) -> dict[str, Any] | None:
    """Report each entry's problems and each exceeded cap; None when the target keeps no lessons file."""
    read = _read(target_dir)
    if read is None:
        return None
    report, text = read
    if text is None:
        return {**report, "success": False}
    entries, warnings = _entries(text, report["path"])
    problems = report["problems"]
    if len(entries) > MAX_ENTRIES:
        problems.append(f"{report['path']} has {len(entries)} entries; the cap is {MAX_ENTRIES}. "
                        "Retire or merge entries.")
    warnings += [warning for entry in entries for warning in entry["warnings"]]
    problems.extend(problem for entry in entries for problem in entry["problems"])
    return {**report, "entries": len(entries), "problems": problems, "success": not problems,
            **({"warnings": warnings} if warnings else {})}


def rules(target_dir: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """The entries that govern, advisory ones included, as rule sources describe rules; and why any was skipped."""
    read = _read(target_dir)
    if read is None:
        return [], []
    report, text = read
    if text is None:
        return [], [f"{report['path']} is skipped: {report['problems'][-1]}"]
    if report["bytes"] > _rule_sources.MAX_BYTES:
        return [], [f"{report['path']} is skipped: it is over {_rule_sources.MAX_BYTES // 1024} KiB."]
    found: list[dict[str, Any]] = []
    entries, warnings = _entries(text, report["path"])
    for entry in entries:
        warnings.extend(entry["warnings"])
        fields = entry["fields"]
        if entry["defects"]:
            warnings.append(f"{report['path']}: lesson '{entry['title']}' is skipped until the lessons gate's "
                            "problems with it are fixed.")
        elif "superseded_by" not in fields:
            paths = _patterns(fields)
            found.append({"id": fields.get("id"), "level": fields.get("level"), "title": entry["title"],
                          "text": entry["text"], "source": report["path"], "line": entry["line"],
                          "root": "" if paths else None, "paths": paths})
    return found, warnings
