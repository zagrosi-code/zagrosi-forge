"""Intent blame: explain a line or a requirement from Forge provenance maps and records.

`why PATH:LINE` follows a line through plain git blame and every provenance map to the section
that wrote it, with the section's requirements, decisions, red and green checks, receipt, tests
and review rulings. `why REQ-ID` lists where a requirement's lines and tests are now. Lines match
by digest, so answers survive squash merges, rebases, moves and edits; each match names its kind
(exact, moved or edited) and a confidence (high, medium or low).
"""

from __future__ import annotations

import argparse
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from functools import cached_property
from itertools import pairwise
from pathlib import Path
from typing import Any

from . import actions as _actions
from . import artifacts as _artifacts
from . import output as _output
from . import planning_contract as _contract
from . import provenance as _provenance
from . import state as _state
from . import storage as _storage
from . import verification as _verification
from .policy import REQ_ID_RE

LINE_TARGET = re.compile(r"(?P<path>.+):(?P<line>[1-9][0-9]*)")
# Letters and digits a line needs to count as strong evidence, so lone braces and keywords never match alone.
MIN_WEIGHT = 12
# Rows an edit may add beyond the recorded lines it replaced.
SLACK = 3
# A line marks where to look only where a file holds it at most this often, so common lines never choose.
SEED_LIMIT = 4
MAX_SCAN_FILES = 2000
MAX_SCAN_BYTES = 64 * 1024 * 1024
CONFIDENCE = ("low", "medium", "high")
MATCHES = ("edited", "moved", "exact")
# The context digest at a file's first or last line: every file has one, so it anchors only in the recorded file.
EDGE = _provenance.line_digest("")


class _Text:
    """One file's non-blank rows with their line digests, weights and context digests."""

    def __init__(self, path: str, lines: list[str]):
        self.path = path
        self.normalized = [_provenance.normalize(line) for line in lines]
        self.rows = [index for index, text in enumerate(self.normalized) if text]
        self.digests = [_provenance.line_digest(self.normalized[index]) for index in self.rows]
        self.weights = [sum(character.isalnum() for character in self.normalized[index]) for index in self.rows]

    @cached_property
    def positions(self) -> dict[str, list[int]]:
        return _rows_by(self.digests)

    @cached_property
    def above(self) -> list[str]:
        return [_provenance.context(self.normalized, index - 1, -1) for index in self.rows]

    @cached_property
    def below(self) -> list[str]:
        return [_provenance.context(self.normalized, index + 1, 1) for index in self.rows]

    @cached_property
    def starts(self) -> dict[str, list[int]]:
        """Rows by the context digest above them."""
        return _rows_by(self.above)

    @cached_property
    def ends(self) -> dict[str, list[int]]:
        """Rows by the context digest below them."""
        return _rows_by(self.below)

    def weight(self, start: int, end: int) -> int:
        return sum(self.weights[start:end])

    def line(self, row: int) -> int:
        return self.rows[row] + 1


def _rows_by(digests: list[str]) -> dict[str, list[int]]:
    rows: dict[str, list[int]] = {}
    for row, digest in enumerate(digests):
        rows.setdefault(digest, []).append(row)
    return rows


class _Repository:
    """One repository's files, each read once, and the history checks answers need."""

    def __init__(self, root: Path, excluded: list[str]):
        self.root = root
        # Planning directories hold records, never moved code.
        self.excluded = excluded
        self.texts: dict[str, _Text | None] = {}
        self.found: dict[tuple[int, str], list[dict[str, Any]]] = {}
        self.statuses: dict[str, str] = {}
        self.heads: dict[str, str | None] = {}
        self.indexes: dict[str | None, dict[str, set[str]]] = {}
        self.gains: dict[tuple[str | None, str], set[int]] = {}
        self.warnings: list[str] = []

    def text(self, path: str) -> _Text | None:
        """A file's rows; None outside the repository, for links, binaries and large files, and when unreadable.

        Map paths are data, so one naming a file outside the repository reads nothing.
        """
        if path not in self.texts:
            lines = None
            try:
                if (self.root / path).resolve().is_relative_to(self.root):
                    lines = _provenance.file_lines(self.root / path)
            except (OSError, RuntimeError) as exc:
                self.warnings.append(f"Cannot read {path}: {exc}")
            self.texts[path] = _Text(path, lines) if lines is not None else None
        return self.texts[path]

    def clusters(self, hunk: dict[str, Any], text: _Text, since: Any = None) -> list[dict[str, Any]]:
        """Where a hunk's lines are in one file; another file may hold only the lines the recorded file lost.

        `since` is the head commit of the hunk's map.
        """
        key = (id(hunk), text.path)
        if key not in self.found:
            if text.path == hunk["file"]:
                self.found[key] = _clusters(hunk, text)
            else:
                head = self.head(since)
                index = self._index(head)
                self.found[key] = _clusters(hunk, text, self.placed(hunk), self._gained(head, text),
                                            {digest for digest in hunk["line_digests"] if index.get(digest) == {text.path}})
        return self.found[key]

    def placed(self, hunk: dict[str, Any]) -> set[int]:
        """Hunk lines the recorded file still holds, as they were or edited; only the others may have moved."""
        text = self.text(hunk["file"])
        return {line for cluster in self.clusters(hunk, text) for line in cluster["lines"]} if text else set()

    def head(self, value: Any) -> str | None:
        """A map's head commit when this repository holds it; None leaves every file a candidate."""
        if not (isinstance(value, str) and _provenance.COMMIT_RE.fullmatch(value)):
            return None
        if value not in self.heads:
            self.heads[value] = _provenance.commit_id(self.root, value)
        return self.heads[value]

    def commit_status(self, commit: str | None) -> str | None:
        if not commit:
            return None
        if commit not in self.statuses:
            self.statuses[commit] = ("in-history" if _provenance.is_ancestor(self.root, commit, "HEAD")
                                     else "not-in-history")
        return self.statuses[commit]

    def elsewhere(self, hunk: dict[str, Any], since: Any) -> list[_Text]:
        """Files changed since the map's head that share two digests of lines the recorded file lost."""
        placed = self.placed(hunk)
        digests = {digest for line, digest in enumerate(hunk["line_digests"]) if line not in placed}
        if not digests:
            return []
        index = self._index(self.head(since))
        counts = Counter(path for digest in digests for path in index.get(digest, ()))
        found = (self.text(path) for path, count in sorted(counts.items()) if count >= 2 and path != hunk["file"])
        return [text for text in found if text]

    def _index(self, head: str | None) -> dict[str, set[str]]:
        """Line digests of the files moved lines may sit in: those changed since the map's head commit and
        untracked ones, or every file Git tracks or does not ignore when that commit is unknown, within the
        scan limits."""
        if head not in self.indexes:
            changed = (_provenance.git(self.root, "diff", "--name-only", "-z", "--no-renames", head, "--", check=False)
                       if head else None)
            listing = ["ls-files", "-z", "--others", "--exclude-standard"]
            if changed is None:
                listing.insert(2, "--cached")
            paths = sorted(path for path in _provenance._paths(changed) | _provenance._paths(_provenance.git(self.root, *listing))
                           if not any(path == item or path.startswith(item + "/") for item in self.excluded))
            index: dict[str, set[str]] = {}
            budget = MAX_SCAN_BYTES
            for number, path in enumerate(paths):
                if number == MAX_SCAN_FILES or budget <= 0:
                    self.warnings.append(f"Searched {number} of {len(paths)} files for moved lines.")
                    break
                try:
                    # Reading costs the same for a binary: file_lines reads any file up to its cap whole.
                    budget -= min((self.root / path).lstat().st_size, _provenance.MAX_FILE_BYTES)
                    lines = _provenance.file_lines(self.root / path) or []
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    self.warnings.append(f"Cannot read {path}: {exc}")
                    continue
                for line in lines:
                    if text := _provenance.normalize(line):
                        index.setdefault(_provenance.line_digest(text), set()).add(path)
            self.indexes[head] = index
        return self.indexes[head]

    def _gained(self, head: str | None, text: _Text) -> set[int]:
        """Rows whose line the file holds more often than at the map's head: lines that may have moved in.

        Every row, when that commit is unknown.
        """
        key = (head, text.path)
        if key not in self.gains:
            if head is None:
                self.gains[key] = set(range(len(text.rows)))
            else:
                blob = _provenance.git(self.root, "cat-file", "blob", f"{head}:{text.path}", check=False) or ""
                earlier = Counter(_provenance.line_digest(line) for line in map(_provenance.normalize, blob.split("\n"))
                                  if line)
                self.gains[key] = {row for row, digest in enumerate(text.digests)
                                   if len(text.positions[digest]) > earlier[digest]}
        return self.gains[key]


def _windows(digests: list[str], text: _Text, before: str | None, after: str | None) -> list[list[int]]:
    """Row ranges where a hunk may survive: around its lines that are rare in the file, and its recorded context."""
    count = len(digests)
    starts: set[int] = set()
    for index, digest in enumerate(digests):
        rows = text.positions.get(digest, [])
        if len(rows) <= SEED_LIMIT:
            starts.update(row - index for row in rows)
    if before is not None:
        starts.update(text.starts.get(before, []))
    if after is not None:
        starts.update(row - count + 1 for row in text.ends.get(after, []))
    windows: list[list[int]] = []
    for start in sorted(starts):
        low, high = max(0, start - SLACK), min(len(text.rows), start + count + SLACK)
        if windows and low <= windows[-1][1]:
            windows[-1][1] = max(windows[-1][1], high)
        elif low < high:
            windows.append([low, high])
    return windows


def _snug(blocks: list[tuple[int, int, int]], text: _Text, before: str | None) -> list[tuple[int, int, int]]:
    """Blocks (hunk line, row, size) of weak lines moved against the next block where the same lines sit there.

    A matcher takes the earliest copy of a common line, such as a brace far above the code it closed.
    """
    snug = list(blocks)
    for index in range(len(snug) - 2, -1, -1):
        (line, row, size), (following, start, _) = snug[index], snug[index + 1]
        moved = start - (following - line)
        held = line == 0 and before is not None and text.above[row] == before
        if (moved > row and not held and max(text.weights[row:row + size]) < MIN_WEIGHT
                and text.digests[moved:moved + size] == text.digests[row:row + size]):
            snug[index] = (line, moved, size)
    return snug


def _grouped(blocks: list[tuple[int, int, int]]) -> list[list[tuple[int, int, int]]]:
    """Matching blocks (hunk line, row, size) split where they lie too far apart to be one edited block."""
    groups: list[list[tuple[int, int, int]]] = []
    for block in blocks:
        last = groups[-1][-1] if groups else None
        # Blocks far apart in the file survive separately; only a short gap is an edit between them.
        if last and block[1] - last[1] - last[2] <= block[0] - last[0] - last[2] + SLACK:
            groups[-1].append(block)
        else:
            groups.append([block])
    return groups


def _clusters(hunk: dict[str, Any], text: _Text, placed: set[int] | None = None, gained: set[int] | None = None,
              unique: set[str] | None = None) -> list[dict[str, Any]]:
    """Where a recorded hunk survives in one file: runs of matching rows and the rows edited around them.

    Each hunk line goes to one place at most: among copies, the one its recorded context anchors wins, then the
    longer, heavier and nearer one. In the recorded file a run needs both recorded contexts, or a strong line
    and either one context or a second line. Another file may hold only lines the recorded file lost
    (`placed` holds the rest): a run there needs two strong lines among the rows the file gained since the
    map's head (`gained`), three of them or one no other changed file holds (`unique`), and either its recorded
    context or half of those lost lines.
    """
    same_file = hunk["file"] == text.path
    total = len(hunk["line_digests"])
    lines = [line for line in range(total) if line not in (placed or ())]
    if not lines:
        return []
    digests = [hunk["line_digests"][line] for line in lines]
    count = len(digests)
    # A recorded context sits at the hunk's own ends; a file edge anchors only in the recorded file.
    before = hunk["before"] if lines[0] == 0 and (same_file or hunk["before"] != EDGE) else None
    after = hunk["after"] if lines[-1] == total - 1 and (same_file or hunk["after"] != EDGE) else None
    candidates = []
    for low, high in _windows(digests, text, before, after):
        matcher = SequenceMatcher(None, digests, text.digests[low:high], autojunk=False)
        blocks = [(line, low + row, size) for line, row, size in matcher.get_matching_blocks()[:-1]]
        for group in _grouped(_snug(blocks, text, before)):
            first, last = group[0], group[-1]
            anchored = (first[0] == 0 and before is not None and text.above[first[1]] == before,
                        last[0] + last[2] == count and after is not None and text.below[last[1] + last[2] - 1] == after)
            matched = sum(size for _, _, size in group)
            strong = [row for _, start, size in group for row in range(start, start + size)
                      if text.weights[row] >= MIN_WEIGHT]
            if same_file:
                # An intact hunk still holds both its contexts; otherwise a run needs a strong line, since common
                # lines such as a neighbour's closing brace can sit against one recorded context.
                kept = all(anchored) or bool(strong and (any(anchored) or matched >= min(2, count)))
            else:
                new = [row for row in strong if gained is None or row in gained]
                kept = (len(new) >= 2 and (len(new) >= 3 or any(text.digests[row] in (unique or ()) for row in new))
                        and (any(anchored) or 2 * matched >= count))
            if kept:
                weight = sum(text.weight(row, row + size) for _, row, size in group)
                distance = abs(text.line(first[1]) - hunk["lines"][0]) if same_file else 0
                candidates.append(((sum(anchored), matched, weight, -distance), group, anchored))
    chosen: list[tuple[list[tuple[int, int, int]], tuple[bool, bool]]] = []
    taken: set[int] = set()
    for _, group, anchored in sorted(candidates, key=lambda item: item[0], reverse=True):
        held = {line for start, _, size in group for line in range(start, start + size)}
        if not held & taken:
            taken |= held
            chosen.append((group, anchored))
    chosen.sort(key=lambda item: item[0][0][0])
    clusters = []
    for position, (group, (held_before, held_after)) in enumerate(chosen):
        first, last = group[0], group[-1]
        end = last[0] + last[2]
        rows: dict[int, tuple[str, int]] = {}
        covered: set[int] = set()
        for start, row, size in group:
            rows.update(dict.fromkeys(range(row, row + size), ("matched", size)))
            covered.update(range(start, start + size))
        for previous, block in pairwise(group):
            # Rows between two runs replaced the hunk lines between them; with no rows there, those lines left.
            if block[0] > previous[0] + previous[2]:
                between = range(previous[1] + previous[2], block[1])
                rows.update(dict.fromkeys(between, ("edited", 2)))
                covered.update(range(previous[0] + previous[2], block[0]) if between else ())
        if position == 0 and first[0]:
            edge = _edge(before, text.above, first[1], -1, first[0], same_file)
            rows.update(edge)
            covered.update(range(first[0]) if edge else ())
        if position == len(chosen) - 1 and end < count:
            edge = _edge(after, text.below, last[1] + last[2] - 1, 1, count - end, same_file)
            rows.update(edge)
            covered.update(range(end, count) if edge else ())
        clusters.append({"rows": rows, "lines": {lines[index] for index in covered}, "before": held_before,
                         "after": held_after, "whole": len(group) == 1 and first[2] == count > 1})
    return clusters or (_rewritten(hunk, text) if same_file else [])


def _edge(recorded: str | None, contexts: list[str], start: int, step: int, missing: int,
          one_sided: bool) -> dict[int, tuple[str, int]]:
    """Rows beside a run that replaced the hunk's missing first or last lines.

    Walking away from the run, rows before the recorded context reappears are edits held on both
    sides. Without that context, only in the recorded file, as many rows as lines are missing count,
    held on one side.
    """
    rows: list[int] = []
    row = start
    while recorded is None or contexts[row] != recorded:
        row += step
        if len(rows) == missing + SLACK or not 0 <= row < len(contexts):
            return dict.fromkeys(rows[:missing] if one_sided else [], ("edited", 1))
        rows.append(row)
    return dict.fromkeys(rows, ("edited", 2))


def _rewritten(hunk: dict[str, Any], text: _Text) -> list[dict[str, Any]]:
    """A hunk changed throughout but still between both recorded contexts: each row there is an edit.

    A file edge is no context here, since every file has two.
    """
    if EDGE in (hunk["before"], hunk["after"]):
        return []
    limit = len(hunk["line_digests"]) + SLACK
    clusters = []
    for top in text.starts.get(hunk["before"], []):
        bottom = next((row for row in range(top, min(top + limit, len(text.rows)))
                       if text.below[row] == hunk["after"]), None)
        if bottom is not None:
            clusters.append({"rows": dict.fromkeys(range(top, bottom + 1), ("edited", 2)),
                             "lines": set(range(len(hunk["line_digests"]))), "before": True, "after": True,
                             "whole": False})
    return clusters


def _classify(hunk: dict[str, Any], text: _Text, cluster: dict[str, Any], row: int) -> tuple[str, str]:
    """Match kind and confidence of one row of a cluster."""
    kind, strength = cluster["rows"][row]
    if kind == "edited":
        return "edited", "medium" if strength == 2 else "low"
    same_file = hunk["file"] == text.path
    run = 2 if strength > 1 else int(text.weights[row] >= MIN_WEIGHT)
    score = run + sum((cluster["whole"], cluster["before"], cluster["after"], same_file))
    return "exact" if same_file else "moved", "high" if score >= 4 else "medium" if score >= 2 else "low"


def _span(hunk: dict[str, Any], text: _Text, cluster: dict[str, Any]) -> dict[str, Any]:
    """A cluster's lines with its weakest match kind and the best confidence of the rows of that kind."""
    rows = sorted(cluster["rows"])
    labels = [_classify(hunk, text, cluster, row) for row in rows]
    match = min((kind for kind, _ in labels), key=MATCHES.index)
    return {"file": text.path, "lines": [text.line(rows[0]), text.line(rows[-1])], "match": match,
            "confidence": max((confidence for kind, confidence in labels if kind == match), key=CONFIDENCE.index)}


def _locate(repository: _Repository, hunk: dict[str, Any], since: Any) -> dict[str, Any]:
    """Where a recorded hunk's lines are now: present, edited, moved or missing."""
    text = repository.text(hunk["file"])
    found = [(text, cluster) for cluster in repository.clusters(hunk, text)] if text else []
    found += [(other, cluster) for other in repository.elsewhere(hunk, since)
              for cluster in repository.clusters(hunk, other, since)]
    spans = [_span(hunk, text, cluster) for text, cluster in found]
    kinds = {span["match"] for span in spans}
    status = "missing" if not spans else "edited" if "edited" in kinds else "moved" if "moved" in kinds else "present"
    return {"file": hunk["file"], "recorded_lines": hunk["lines"], "status": status, "current": spans}


def _sources(root: Path, planning_dirs: list[str] | None) -> tuple[list[dict[str, Any]], list[str]]:
    """Maps in the named planning directories, else every map the repository holds, with their records."""
    if planning_dirs:
        directories = [_storage.resolve_path(value) for value in planning_dirs]
    else:
        listed = _provenance.git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
                                 f":(glob)**/implementation/{_provenance.MAP_FILE}")
        directories = sorted({(root / name).parent.parent for name in _provenance._paths(listed)})
    sources, warnings = [], []
    for directory in directories:
        path = _provenance.map_path(directory)
        try:
            document, integrity = _provenance.read_map(path)
        except FileNotFoundError:
            warnings.append(f"No provenance map in {directory}; run provenance-record.")
            continue
        except (OSError, ValueError) as exc:
            warnings.append(f"Cannot read {path}: {exc}")
            continue
        if integrity == "modified":
            warnings.append(f"{path} changed after it was recorded; its digest no longer matches.")
        source = {"planning_dir": directory, "path": path, "document": document, "integrity": integrity,
                  "records": {}, "events": [], "requirements": None}
        try:
            source["records"] = _state.load_implementation_state(directory).get("completed_sections", {})
            progress = directory / "implementation" / "forge-progress.json"
            if progress.is_file():
                events = _state.validate_implementation_progress(_storage.load_json(progress), progress).get("events", [])
                source["events"] = [event for event in events if isinstance(event, dict)]
            # Without a brief or plan to compare, a requirement's status is unknown rather than deleted.
            if _artifacts.requirement_source_spec(directory) or _artifacts.implementation_plan_path(directory):
                source["requirements"] = set(_contract.requirements(directory)[0])
        except (OSError, ValueError) as exc:
            warnings.append(f"Cannot read every record in {directory}: {exc}")
        sources.append(source)
    if not sources and not planning_dirs:
        warnings.append("No provenance maps found in the repository; pass --planning-dir.")
    return sources, warnings


def _event(event: dict[str, Any]) -> dict[str, Any]:
    return {key: event[key] for key in ("timestamp", "command", "result") if event.get(key)}


def _section_answer(repository: _Repository, source: dict[str, Any], name: str) -> dict[str, Any]:
    """The records behind one section: requirements, decisions, checks, receipt, tests and review."""
    document, entry = source["document"], source["document"]["sections"][name]
    record = source["records"].get(name)
    record = record if isinstance(record, dict) else {}
    receipt = record.get("verification_result")
    receipt = receipt if isinstance(receipt, dict) else {}
    events = [event for event in source["events"] if event.get("section") == name]
    rulings = [event["notes"] for event in events if event.get("stage") == "review" and event.get("notes")]
    rulings += [event["notes"] for event in source["events"] if event.get("stage") == "review"
                and str(event.get("notes", "")).startswith(_actions.WHOLE_CHANGE_RULINGS) and event["notes"] not in rulings]
    path = _verification.receipt_path(source["planning_dir"], name)
    linked = set(entry["requirements"])
    decisions = sorted(set(entry["decisions"]) | {key for key, value in document.get("decisions", {}).items()
                                                  if linked & set(value.get("requirements", []))})
    current = source["requirements"]
    return {
        "section": name, "planning_dir": str(source["planning_dir"]),
        "map": {"path": str(source["path"]), "digest": document.get("digest"), "integrity": source["integrity"]},
        "requirements": [{"id": requirement,
                          "status": "unknown" if current is None else "current" if requirement in current else "deleted",
                          "summary": document.get("requirements", {}).get(requirement, "")}
                         for requirement in entry["requirements"]],
        "decisions": [{"id": key, **document.get("decisions", {}).get(key, {})} for key in decisions],
        "tests": [_locate(repository, hunk, document.get("head")) for hunk in entry["hunks"] if hunk.get("test")],
        "evidence": {
            "record": "present" if record else "missing",
            "review_status": record.get("review_status"),
            "review_artifacts": record.get("review_artifacts") or [],
            "receipt": {**{key: receipt[key] for key in ("outcome", "source", "command", "completed_at") if key in receipt},
                        **({"path": str(path)} if path.is_file() else {})},
            "receipt_matches_map": bool(receipt) and _provenance.evidence_digest(record) == entry.get("evidence"),
            "red": [_event(event) for event in events if event.get("stage") == "red"],
            "green": [_event(event) for event in events if event.get("stage") == "green"],
            "rulings": rulings,
        },
    }


def _date(stamp: str, zone: str) -> str | None:
    """A blame author time as the author's calendar date, as git blame shows it; None when it is no date."""
    if not stamp.isdigit():
        return None
    offset = timedelta()
    if re.fullmatch(r"[+-]\d{4}", zone):
        size = timedelta(hours=int(zone[1:3]), minutes=int(zone[3:]))
        # Git stores any four digits; a time zone holds less than a day, so a larger offset reads as UTC.
        if size < timedelta(days=1):
            offset = -size if zone[0] == "-" else size
    try:
        return datetime.fromtimestamp(int(stamp), timezone(offset)).date().isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _blame(root: Path, path: str, line: int) -> dict[str, Any]:
    """Plain git blame for one line: its commit, author, date and summary."""
    try:
        output = _provenance.git(root, *_provenance.BLAME, "-L", f"{line},{line}", "--", path) or ""
    except ValueError as exc:
        if _provenance.git(root, "--literal-pathspecs", "ls-files", "--error-unmatch", "--", path, check=False) is None:
            return {"status": "untracked"}
        if _provenance.git(root, "cat-file", "-e", f"HEAD:{path}", check=False) is None:
            return {"status": "uncommitted"}
        return {"status": "unavailable", "error": str(exc)}
    header, *details = output.split("\n")
    commit = header.split(" ", 1)[0]
    if not commit.strip("0"):
        return {"status": "uncommitted"}
    fields = {key: value for key, _, value in (item.partition(" ") for item in details if not item.startswith("\t"))}
    return {"status": "committed", "commit": commit, "author": fields.get("author", ""),
            "date": _date(fields.get("author-time", ""), fields.get("author-tz", "")),
            "summary": fields.get("summary", "")}


def _plain(blame: dict[str, Any]) -> str:
    if blame["status"] == "committed":
        return f"{blame['commit'][:12]} {blame['author']} {blame['date'] or 'unknown date'} \"{blame['summary']}\""
    if blame["status"] == "unavailable":
        return f"unavailable ({blame['error']})"
    return "untracked file" if blame["status"] == "untracked" else "not committed yet"


def explain_line(repository: _Repository, sources: list[dict[str, Any]], path: str, line: int) -> dict[str, Any]:
    query = {"kind": "line", "path": path, "line": line}
    text = repository.text(path)
    if text is None:
        location = repository.root / path
        if not (location.exists() or location.is_symlink()):
            raise ValueError(f"{path} does not exist.")
        blame = _blame(repository.root, path, line)
        return {"success": True, "query": query, "provenance": "none", "blame": blame, "answers": [],
                "message": f"no Forge provenance (not a text file Forge maps); plain git blame: {_plain(blame)}"}
    if not 1 <= line <= len(text.normalized):
        raise ValueError(f"{path} has {len(text.normalized)} lines; line {line} is outside it.")
    blame = _blame(repository.root, path, line)
    row = text.rows.index(line - 1) if text.normalized[line - 1] else None
    answers = [] if row is None else _line_answers(repository, sources, text, row)
    result: dict[str, Any] = {"success": True, "query": query, "provenance": "forge" if answers else "none",
                              "blame": blame, "answers": answers}
    if not answers:
        reason = " (blank line)" if row is None else ""
        result["message"] = f"no Forge provenance{reason}; plain git blame: {_plain(blame)}"
    return result


def _line_answers(repository: _Repository, sources: list[dict[str, Any]], text: _Text, row: int) -> list[dict[str, Any]]:
    """Each section whose hunks hold the row, strongest match first.

    A hunk from another file counts only where a requirement query would follow its lost lines: to a file
    changed since its map was recorded that holds two of them.
    """
    best: dict[tuple[str, str], tuple[tuple[int, int, int], dict[str, Any]]] = {}
    for source in sources:
        since = source["document"].get("head")
        for name, entry in source["document"]["sections"].items():
            for hunk in entry["hunks"]:
                if hunk["file"] != text.path and (
                        sum(digest in text.positions for digest in set(hunk["line_digests"])) < 2
                        or text not in repository.elsewhere(hunk, since)):
                    continue
                for cluster in repository.clusters(hunk, text, since):
                    if row not in cluster["rows"]:
                        continue
                    match, confidence = _classify(hunk, text, cluster, row)
                    rank = (CONFIDENCE.index(confidence), MATCHES.index(match),
                            _provenance.ATTRIBUTIONS.index(hunk["attribution"]))
                    section = (str(source["path"]), name)
                    if section not in best or rank > best[section][0]:
                        span = _span(hunk, text, cluster)
                        best[section] = rank, {
                            "source": source, "name": name, "match": match, "confidence": confidence,
                            "recorded": {"file": hunk["file"], "lines": hunk["lines"], "attribution": hunk["attribution"],
                                         "commit": hunk.get("commit"),
                                         "commit_status": repository.commit_status(hunk.get("commit"))},
                            "current": {"file": span["file"], "lines": span["lines"]}}
    return [{**_section_answer(repository, found["source"], found["name"]),
             **{field: found[field] for field in ("match", "confidence", "recorded", "current")}}
            for _, found in sorted(best.values(), key=lambda item: item[0], reverse=True)]


def explain_requirement(repository: _Repository, sources: list[dict[str, Any]], requirement: str) -> dict[str, Any]:
    sections = []
    for source in sources:
        for name, entry in source["document"]["sections"].items():
            if requirement in entry["requirements"]:
                answer = _section_answer(repository, source, name)
                answer["lines"] = [_locate(repository, hunk, source["document"].get("head"))
                                   for hunk in entry["hunks"] if not hunk.get("test")]
                sections.append(answer)
    cited = [item for answer in sections for item in answer["requirements"] if item["id"] == requirement]
    statuses = {item["status"] for item in cited}
    plans = {answer["planning_dir"] for answer in sections}
    status = next((status for status in ("current", "deleted") if status in statuses), "unknown")
    result: dict[str, Any] = {
        "success": True, "query": {"kind": "requirement", "id": requirement},
        "provenance": "forge" if sections else "none",
        "requirement": {"id": requirement, "status": "ambiguous" if len(plans) > 1 else status,
                        "summary": "" if len(plans) > 1 else next((item["summary"] for item in cited if item["summary"]), "")},
        "sections": sections,
    }
    if len(plans) > 1:
        # Each plan numbers its own requirements, so one ID can name different requirements.
        result["warnings"] = [(f"{len(plans)} plans cite {requirement}; each section lists what it means there. "
                               "Pass --planning-dir to choose one.")]
    if not sections:
        result["message"] = f"no Forge provenance; no provenance map cites {requirement}."
    return result


def _lines(span: list[int]) -> str:
    return str(span[0]) if span[0] == span[1] else f"{span[0]}-{span[1]}"


def _where(item: dict[str, Any]) -> str:
    spans = ", ".join(f"{'' if span['file'] == item['file'] else span['file'] + ':'}{_lines(span['lines'])} "
                      f"{span['match']} ({span['confidence']})" for span in item["current"])
    return f"{item['file']}:{_lines(item['recorded_lines'])} {item['status']}" + (f" -> {spans}" if spans else "")


def _section_text(answer: dict[str, Any]) -> list[str]:
    evidence = answer["evidence"]
    lines = [f"    {item['id']} ({item['status']}): {item['summary']}" for item in answer["requirements"]]
    lines += [f"    {item['id']}: {item.get('decision', '')}"
              + (f" [{'; '.join(item[key] for key in ('reversibility', 'decided_by') if item.get(key))}]"
                 if item.get("reversibility") or item.get("decided_by") else "") for item in answer["decisions"]]
    for stage in ("red", "green"):
        lines += [f"    {stage}: {' '.join(str(value) for value in event.values())}" for event in evidence[stage]]
    receipt = evidence["receipt"]
    if receipt:
        command = receipt.get("command")
        lines.append(f"    receipt: {receipt.get('outcome', 'unknown')}"
                     + (f" `{' '.join(command) if isinstance(command, list) else command}`" if command else "")
                     + (f" at {receipt['completed_at']}" if receipt.get("completed_at") else ""))
    lines += [f"    test: {_where(item)}" for item in answer["tests"]]
    lines.append(f"    review: {evidence['review_status'] or 'not recorded'}")
    lines += [f"    ruling: {ruling}" for ruling in evidence["rulings"]]
    lines.append(f"    map: {answer['map']['path']} ({answer['map']['integrity']})")
    return lines


def format_text(result: dict[str, Any]) -> list[str]:
    if not result.get("success"):
        return [f"Forge why: {result.get('error')}"]
    query = result["query"]
    if query["kind"] == "line":
        heading = f"{query['path']}:{query['line']}"
        if not result["answers"]:
            lines = [f"{heading}: {result['message']}"]
        else:
            lines = [f"{heading}: Forge provenance; plain git blame: {_plain(result['blame'])}"]
            for answer in result["answers"]:
                recorded = answer["recorded"]
                commit = f" {recorded['commit'][:12]} ({recorded['commit_status']})" if recorded.get("commit") else ""
                lines += [f"  {answer['section']}: {answer['match']}, {answer['confidence']} confidence",
                          f"    recorded: {recorded['file']}:{_lines(recorded['lines'])} by {recorded['attribution']}{commit}",
                          *_section_text(answer)]
    else:
        requirement = result["requirement"]
        summary = requirement["summary"] or result.get("message")
        lines = [f"{requirement['id']} ({requirement['status']})" + (f": {summary}" if summary else "")]
        for answer in result["sections"]:
            plan = f" in {answer['planning_dir']}" if requirement["status"] == "ambiguous" else ""
            lines += [f"  {answer['section']}{plan}", *(f"    line: {_where(item)}" for item in answer["lines"]),
                      *_section_text(answer)]
    return lines + [f"Warning: {warning}" for warning in result.get("warnings", [])]


def _emit(result: dict[str, Any], code: int = 0) -> int:
    return _output.print_json(result, code, text=format_text)


def why_command(args: argparse.Namespace) -> int:
    """Answer `why PATH:LINE` or `why REQ-ID` as JSON, or as text with --pretty."""
    try:
        target_dir = _storage.resolve_path(args.target_dir or ".")
        root = _provenance.repo_root(target_dir)
        sources, warnings = _sources(root, args.planning_dirs)
        repository = _Repository(root, [path for source in sources
                                        if (path := _provenance.relative(str(source["planning_dir"]), root, root))])
        if REQ_ID_RE.fullmatch(args.target):
            result = explain_requirement(repository, sources, args.target)
        elif match := LINE_TARGET.fullmatch(args.target):
            path = _provenance.relative(match["path"], target_dir, root)
            if path is None:
                raise ValueError(f"{match['path']} is outside the repository {root}.")
            result = explain_line(repository, sources, path, int(match["line"]))
        else:
            raise ValueError("Ask about PATH:LINE or a requirement ID such as REQ-12.")
    except (OSError, ValueError) as exc:
        return _emit({"success": False, "error": str(exc)}, 1)
    if result["provenance"] == "none" and sources and not args.planning_dirs:
        warnings.append("Searched only maps in directories Git does not ignore; pass --planning-dir for others.")
    if warnings := [*result.get("warnings", []), *warnings, *repository.warnings]:
        result["warnings"] = warnings
    return _emit(result)
