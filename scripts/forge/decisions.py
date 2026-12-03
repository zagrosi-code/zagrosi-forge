"""Decision logs: triaged choices traced to requirements, with who decided each."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from pathlib import Path

from . import markdown as _markdown
from . import models as _models
from . import quality as _quality

REVERSIBILITY = ("reversible", "costly", "irreversible")
DECIDERS = ("user", "default")
COSTLY = frozenset({"costly", "irreversible"})
DECISION_ID_RE = re.compile(r"DEC-[A-Z0-9][A-Z0-9-]*")
COLUMNS = {
    "ID": {"id", "dec", "dec id", "decision id"},
    "REQ": {"req", "reqs", "req id", "req ids", "requirement", "requirements", "requirement s", "requirement id", "requirement ids"},
    "Decision": {"decision"},
    "Reversibility": {"reversibility"},
    "Decided by": {"decided by"},
    "Rationale": {"rationale", "reason"},
}
LOG_MARKERS = frozenset({"reversibility", "decided by"})
BLANK = {"", "-", "none", "n/a", "tbd", "todo", "pending"}
CELL_BORDER_RE = re.compile(r"(?<!\\)\|")
DELIMITER_RE = re.compile(r"\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?")


def decision_findings(
    records: Iterable[tuple[Path, str]],
    requirement_ids: Collection[str] | None = None,
) -> list[_models.Finding]:
    """Check every decision log in the records; each ID names one decision across all of them.

    A log is a table whose header names both Reversibility and Decided by, so
    free-form notes, legacy ledgers and other tables stay unchecked. An exact copy
    of a logged row is checked once. Rows must link at least one of
    `requirement_ids` and nothing else; None means the route has no requirement IDs.
    """
    findings: list[_models.Finding] = []
    seen: dict[str, tuple[str, ...]] = {}
    for path, text in records:
        for header, rows in _tables(text):
            names = [re.sub(r"[^a-z]+", " ", cell.lower()).strip() for cell in header]
            if not LOG_MARKERS <= set(names):
                continue
            columns = {name: next((index for index, cell in enumerate(names) if cell in aliases), -1)
                       for name, aliases in COLUMNS.items()}
            missing = [name for name, index in columns.items() if index < 0]
            if missing:
                findings.append(_quality.finding(
                    "medium", "decision-log-columns",
                    f"{path.name} decision log lacks the columns {', '.join(missing)}.", path,
                    "Use the decision log from the Forge elicitation reference.",
                ))
            for row in rows:
                cells = {name: _clean(row[index]) if 0 <= index < len(row) else "" for name, index in columns.items()}
                row_findings = _row_findings(path, cells, seen, requirement_ids)
                # A malformed log still surfaces its costly defaults.
                findings.extend(item for item in row_findings if not missing or item.severity == "high")
    return findings


def _row_findings(
    path: Path,
    cells: dict[str, str],
    seen: dict[str, tuple[str, ...]],
    requirement_ids: Collection[str] | None,
) -> list[_models.Finding]:
    decision = cells["ID"]
    content = tuple(" ".join(value.split()).casefold() for value in cells.values())
    findings = []
    if not DECISION_ID_RE.fullmatch(decision):
        findings.append(_quality.finding("medium", "invalid-decision-row", f"Decision log row needs a DEC-* ID, not {decision!r}.", path))
    elif decision not in seen:
        seen[decision] = content
    elif seen[decision] == content:
        return []
    else:
        findings.append(_quality.finding("medium", "duplicate-decision", f"{decision} names two different decisions.", path))
    label = decision or "A decision log row"
    if requirement_ids is not None:
        linked = _markdown.requirement_ids(cells["REQ"])
        unknown = sorted(set(linked) - set(requirement_ids))
        if not linked or unknown:
            message = f"{label} links unknown requirements: {', '.join(unknown)}." if unknown else f"{label} links no REQ-* requirement."
            findings.append(_quality.finding("medium", "decision-traceability-gap", message, path))
    reversibility, decider = cells["Reversibility"].lower(), cells["Decided by"].lower()
    if reversibility not in REVERSIBILITY:
        findings.append(_quality.finding(
            "medium", "invalid-decision-row", f"{label} Reversibility must be {', '.join(REVERSIBILITY)}, not {reversibility!r}.", path))
    if decider not in DECIDERS:
        findings.append(_quality.finding(
            "medium", "invalid-decision-row", f"{label} Decided by must be {' or '.join(DECIDERS)}, not {decider!r}.", path))
    if cells["Decision"].lower() in BLANK or cells["Rationale"].lower() in BLANK:
        findings.append(_quality.finding("medium", "invalid-decision-row", f"{label} needs a Decision and a Rationale.", path))
    if reversibility in COSTLY and decider == "default":
        findings.append(_quality.finding(
            "high", "costly-default-decision",
            f"{label} is {reversibility} but was decided by default and never put to the user.", path,
            "Ask the user with a recommended answer and its consequence, then log their answer as Decided by: user.",
        ))
    return findings


def _tables(text: str) -> list[tuple[list[str], list[list[str]]]]:
    """GitHub-style tables outside fences and comments: optional outer pipes, escaped `\\|` in cells.

    Unlike `markdown.markdown_tables`, a row missing an outer pipe stays in its table,
    so a log cannot hide a row from these checks.
    """
    tables: list[tuple[list[str], list[list[str]]]] = []
    lines = _unfenced_lines(text)
    for number, line in enumerate(lines[:-1]):
        delimiter = lines[number + 1].strip()
        if "|" not in line or not DELIMITER_RE.fullmatch(delimiter) or len(_cells(line)) != len(_cells(delimiter)):
            continue
        rows = []
        for row in lines[number + 2:]:
            if not row.strip() or not CELL_BORDER_RE.search(row):
                break
            rows.append(_cells(row))
        tables.append((_cells(line), rows))
    return tables


def _cells(line: str) -> list[str]:
    cells = CELL_BORDER_RE.split(line.strip())
    if cells and not cells[0].strip():
        cells = cells[1:]
    if cells and not cells[-1].strip():
        cells = cells[:-1]
    return [cell.strip().replace("\\|", "|") for cell in cells]


def _clean(cell: str) -> str:
    return cell.strip().strip("`*_ ")


def _unfenced_lines(text: str) -> list[str]:
    """Visible lines with fenced blocks blanked, so examples never form or join a log."""
    lines: list[str] = []
    fence = None
    for line in _markdown.visible_markdown(text).splitlines():
        if fence:
            if _markdown.markdown_fence_closes(line, *fence):
                fence = None
            lines.append("")
        elif opening := _markdown.markdown_fence_opening(line):
            fence = opening[:2]
            lines.append("")
        else:
            lines.append(line)
    return lines
