"""Path-scoped rules: which rules cover a change (`rules select`), one verdict per binding rule (`rules check`),
and the final postflight's `rules` gate over the verdicts Finish recorded.

Rules come from `rule_sources` and are never written. Selection is deterministic: no model, network or child
process runs except Git reading the change."""

from __future__ import annotations

import argparse
import functools
import json
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import lessons as _lessons
from . import markdown as _markdown
from . import output as _output
from . import rule_sources as _rule_sources
from . import storage as _storage

if TYPE_CHECKING:
    from .integrity import FileChange

RECORD = Path("implementation") / "code_review" / "rules.json"
# Finish keeps its verdicts and the user's rulings beside the record, since it never edits plan or section files.
VERDICTS_PATH = RECORD.with_name("rule-verdicts.json")
RULINGS_LOG = RECORD.with_name("rule-decisions.md")
# DEC-010: the first implement-setup writes this key, so a run without it started before the gate and only warns.
CONFIG_KEY = "rules_gate"
STAGES = ("plan", "finish")
VERDICTS = ("followed", "not_applicable", "conflicting", "requires_decision")
RULED = frozenset({"conflicting", "requires_decision"})
PASSING = frozenset({"no_rules", "ruled", "conforming"})
DEFAULT_LIMIT, MAX_LIMIT = 8, 50
MAX_VERDICT_BYTES = 1024 * 1024
# The record holds the verdicts beside the words, touched paths and rule ids the check selected with.
MAX_RECORD_BYTES = 4 * MAX_VERDICT_BYTES
MIN_EVIDENCE = 8
# Where a `followed` quote lies. Finish records each quote's side, so a later edit cannot leave it on the other.
SIDES = {"plan": "the plan", "added": "an added line of the change", "removed": "a removed line of the change",
         "touched": "the touched files"}
RECORD_KEYS = frozenset({"version", "stage", "base", "words", "limit", "touched", "verdicts", "known", "quoted",
                         "checked_at"})
NO_RULES = "no rules apply"
LEVEL_RANK = {"MUST NOT": 0, "MUST": 1, "SHOULD NOT": 2, "SHOULD": 3}
BINDING = frozenset({"MUST", "MUST NOT"})
# DEC-006: generic words never count toward the two a title must share.
STOPWORDS = frozenset({
    "use", "add", "for", "the", "and", "with", "from", "into", "must", "should", "never", "always", "when", "not",
    "this", "that", "adr", "decision", "record", "all", "any", "are", "but", "can", "does", "each", "every", "has",
    "have", "how", "its", "may", "more", "only", "other", "our", "out", "over", "per", "section", "shall", "some",
    "such", "than", "then", "there", "these", "they", "those", "under", "upon", "via", "was", "were", "what",
    "where", "which", "while", "will", "within", "without", "you", "your",
})
LETTERS = re.compile(r"[^\W\d_]+")
QUOTED = re.compile(r'"[^"\n]*[^\s"][^"\n]*"|“[^”\n]*[^\s”][^”\n]*”')
# A section's title: its first level-one heading.
FALLBACK = ("The change cannot be read without a recorded base and a Git work tree, so rules are selected for the "
            "plan's owned files.")


class RuleError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# Words and matching -------------------------------------------------------------------------------------------------

def _parts(run: str) -> list[str]:
    """A run of letters split where a lowercase letter meets an uppercase one."""
    parts, start = [], 0
    for index in range(1, len(run)):
        if run[index - 1].islower() and run[index].isupper():
            parts.append(run[start:index])
            start = index
    return [*parts, run[start:]]


def _word(piece: str) -> str | None:
    """A piece case-folded, without a plural `s` once it has four letters (never `ss`, so `tls` and `class` stay);
    None under three letters or for a stopword."""
    folded = piece.casefold()
    word = folded[:-1] if len(folded) >= 4 and folded.endswith("s") and not folded.endswith("ss") else folded
    return word if len(word) >= 3 and folded not in STOPWORDS and word not in STOPWORDS else None


def words(text: str, parts: bool = True) -> set[str]:
    """The words of each run of letters: the whole run and, with `parts`, its pieces split where a lowercase letter
    meets an uppercase one, so `PostgreSQL` gives postgresql, postgre and sql."""
    return {word for run in LETTERS.findall(text) for piece in ([run, *_parts(run)] if parts else [run])
            if (word := _word(piece)) is not None}


def _same(one: str, other: str) -> bool:
    """Equal words, or a word of five letters or more and a word it begins."""
    return one == other or (len(one) >= 5 and other.startswith(one)) or (len(other) >= 5 and one.startswith(other))


def _title_match(title: str, vocabulary: set[str]) -> dict[str, Any] | None:
    """Titles keep whole runs, so `PostgreSQL` needs postgresql and never matches on sql alone."""
    own = sorted(words(title, parts=False))
    shared = [word for word in own if any(_same(word, other) for other in vocabulary)]
    return {"by": "title", "words": shared} if own and len(shared) >= min(2, len(own)) else None


def _literal_depth(pattern: str) -> int:
    """The pattern's segments before its first wildcard."""
    depth = 0
    for segment in pattern.split("/"):
        if "*" in segment or "?" in segment:
            break
        depth += 1
    return depth


def _path_match(root: str, paths: list[str], touched: list[str], folders: set[str]) -> dict[str, Any] | None:
    """The first touched path that an include covers and no exclude does, with the deepest include. Patterns sit
    under the root, which is literal; a folder counts when an include can match a path under it and no exclude
    matches every one."""
    def rooted(pattern: str) -> str:
        return f"{root}/{pattern}" if root else pattern

    includes = ([(rooted(pattern), pattern) for pattern in paths if not pattern.startswith("!")]
                or [(rooted("**"), "**")])
    excludes = [rooted(pattern[1:]) for pattern in paths if pattern.startswith("!")]
    for file in touched:
        folder = file in folders
        if any(_rule_sources.glob_reaches(pattern, file, folder=folder, every=True) for pattern in excludes):
            continue
        covering = [(_literal_depth(full), pattern) for full, pattern in includes
                    if _rule_sources.glob_reaches(full, file, folder=folder, every=False)]
        if covering:
            depth, pattern = max(covering, key=lambda item: item[0])
            return {"by": "path", "pattern": pattern, "file": file, "depth": depth}
    return None


def _source_rank(source: str) -> int:
    if source in _lessons.PATHS:
        return 0
    return 1 if source.startswith(f"{_rule_sources.RULE_FOLDER}/") else 2


def _rank(entry: dict[str, Any]) -> tuple[Any, ...]:
    match = entry["match"]
    by_path = match["by"] == "path"
    return (not entry["verdict_required"], not by_path, -(match["depth"] if by_path else len(match["words"])),
            LEVEL_RANK.get(entry["level"], len(LEVEL_RANK)), _source_rank(entry["source"]), entry["source"],
            entry["line"])


def select(rules: list[dict[str, Any]], touched: list[str], context: str, limit: int | None,
           folders: set[str] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The matching rules in rank order, split at the cap, which None lifts; a path match names the first touched
    path in sorted order. `folders` names the touched paths that are folders."""
    touched = sorted(touched)
    vocabulary = words(" ".join(touched)) | words(context)
    matched = []
    for rule in rules:
        match = (_title_match(rule["title"], vocabulary) if rule["root"] is None
                 else _path_match(rule["root"], rule["paths"], touched, folders or set()))
        if match is not None:
            matched.append({"id": rule["id"], "level": rule["level"], "source": rule["source"], "line": rule["line"],
                            "text": rule["text"], "verdict_required": rule["level"] in BINDING,
                            "match": match})
    matched.sort(key=_rank)
    cut = len(matched) if limit is None else limit
    return matched[:cut], matched[cut:]


# What the rules are selected for --------------------------------------------------------------------------------------

@dataclass
class Scope:
    """The touched files, those of them that are folders, the words beside them, and what quotes are checked
    against."""
    touched: list[str]
    context: str
    base: str | None = None
    changes: list[FileChange] | None = None
    sections: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    folders: set[str] = field(default_factory=set)


def _limit(value: str) -> int | None:
    """A cap from 1 to MAX_LIMIT, or None for `all`, which selects every match so any number of MUST rules can be
    checked."""
    text = str(value).strip()
    if text == "all":
        return None
    if not (text.isascii() and text.isdigit() and len(text) <= 3 and 1 <= int(text) <= MAX_LIMIT):
        raise RuleError("rules-bad-limit", f"--limit must be a whole number from 1 to {MAX_LIMIT}, or all, not "
                                           f"{value!r}.")
    return int(text)


def _resolved(path: Path, value: str, code: str = "rules-path-outside") -> Path:
    """`path` with its links followed, refused under `code` when one loops."""
    try:
        resolved = path.resolve()
        looped = any(part.is_symlink() for part in (resolved, *resolved.parents))
    except (OSError, RuntimeError) as exc:  # a link that loops, before Python 3.13
        raise RuleError(code, f"{value} cannot be resolved: {exc}") from exc
    if looped:  # Python 3.13 and later leave a looping link unresolved instead
        raise RuleError(code, f"{value} cannot be resolved: a link in it loops.")
    return resolved


def _inside(target_dir: Path, value: str) -> str:
    """A touched path relative to the target; refused when it leaves the target, by name or through a linked folder.
    A linked file stays a path of its own."""
    candidates = [Path(os.path.normpath(target_dir / value))]
    if Path(value).is_absolute():
        candidates.append(_resolved(Path(value), value))
    for candidate in candidates:
        if candidate != target_dir and candidate.is_relative_to(target_dir):
            if not _resolved(candidate.parent, value).is_relative_to(target_dir):
                raise RuleError("rules-path-outside", f"{value} leads outside the target {target_dir} through a link.")
            return candidate.relative_to(target_dir).as_posix()
    raise RuleError("rules-path-outside", f"{value} is not a path inside the target {target_dir}.")


def _sections(planning_dir: Path) -> list[Path]:
    from . import sections as _section_index

    progress = _section_index.check_section_progress(planning_dir)
    if not progress.get("sections"):
        detail = "; ".join(progress.get("errors", [])) or "sections/index.md is missing or lists no section"
        raise RuleError("rules-no-plan", f"{planning_dir} has no valid section index: {detail}.")
    return [path for name in progress["sections"] if (path := planning_dir / "sections" / f"{name}.md").is_file()]


def _owned(sections: list[Path]) -> set[str]:
    from . import ownership as _ownership

    return {path for section in sections
            for path in _ownership.extract_section_owned_paths(_storage.read_text(section))}


def _titles(sections: list[Path]) -> str:
    """Each section's first `#` heading outside comments and fenced code, else its file name."""
    titles = []
    for section in sections:
        lines, _ = _rule_sources.visible_lines(section.name, _storage.read_text(section))
        titles.append(next((heading[1] for line in lines if (heading := _markdown.atx_heading(line))
                            and heading[0] == 1 and heading[1]), section.stem))
    return "\n".join(titles)


def _change(planning_dir: Path, target_dir: Path) -> tuple[str, list[FileChange]] | str:
    """The scan's base and the change; without a recorded base or a Git work tree, the warning that owned files
    stand in for it."""
    from . import integrity as _integrity

    try:
        change = _integrity.current_change(planning_dir, target_dir, _rule_sources.MAX_BYTES)
    except _integrity.IntegrityError as exc:
        if exc.code != "integrity-no-git":
            raise RuleError(exc.code, str(exc)) from exc
        return f"{FALLBACK} {exc}"
    return FALLBACK if change is None else change


def scope(planning_dir: Path | None, target_dir: Path, stage: str | None, text: str,
          touched: Iterable[str] = ()) -> Scope:
    """Touched files: those given, plus with a planning directory every section's owned files (plan) or the change
    (finish); the words beside them: `text` plus the section titles."""
    found = {_inside(target_dir, value) for value in touched}
    result = Scope([], text)
    if planning_dir is not None:
        result.sections = _sections(planning_dir)
        result.context = f"{text}\n{_titles(result.sections)}"
        change = _change(planning_dir, target_dir) if stage == "finish" else None
        if isinstance(change, tuple):
            from .integrity import outside
            from .mutable_inputs import covered, plan_scope

            root = target_dir.resolve()
            plan = plan_scope(planning_dir.resolve(), root)

            def uncounted(path: str) -> bool:
                # Learn may write the lessons file after the check, as receipts allow, and a plan at the target root
                # keeps its own files beside the code; neither is part of the change.
                return path in _lessons.PATHS or covered(root / path, plan)

            # A nested repository's commit has no line of its own to quote.
            result.base, result.changes = change[0], [kept for item in change[1] if not item.gitlink
                                                      and (kept := outside(item, uncounted)) is not None]
            found.update(path for item in result.changes for path in (item.path, item.old_path) if path)
        else:
            found.update(_owned(result.sections))
            if change is not None:
                result.warnings.append(change)
    result.folders = {path for path in found if (target_dir / path).is_dir()}
    if result.folders:
        result.warnings.append("Rules match files, so these folders select each rule whose paths could match a file "
                               "under them, unless an exclude covers the whole folder: "
                               f"{', '.join(sorted(result.folders))}; name the files under them with --touched.")
    result.touched = sorted(found)
    return result


def _quotable(planning_dir: Path, target_dir: Path, stage: str, current: Scope) -> tuple[dict[str, str], str]:
    """What a `followed` quote must lie within, by side, one line per row with its whitespace collapsed, and where
    that is: the plan's visible lines, the change's added and removed lines, or, when the change cannot be read, the
    touched files' current lines."""
    if stage == "plan":
        from . import artifacts as _artifacts

        paths = [*current.sections, planning_dir / "sections" / "index.md",
                 _artifacts.implementation_plan_path(planning_dir)]
        lines = [line for path in dict.fromkeys(paths) if path is not None and path.is_file()
                 for line in _markdown.visible_markdown(_storage.read_text(path)).split("\n")]
        sides, where = {"plan": lines}, SIDES["plan"]
    elif current.changes is not None:
        hunks = [hunk for change in current.changes for hunk in change.hunks]
        sides = {"added": [text for hunk in hunks for _, text in hunk.added],
                 "removed": [text for hunk in hunks for _, text in hunk.removed]}
        where = "an added or removed line of the change"
    else:
        lines, where = [], SIDES["touched"]
        sides = {"touched": lines}
        for relative in current.touched:
            if not (target_dir / relative).is_file():  # a folder, a deleted file, or a pipe that would never end
                continue
            try:
                lines.extend(_rule_sources.read_source(target_dir, relative).split("\n"))
            except _rule_sources.SourceError:
                continue
    return {side: "\n".join(" ".join(line.split()) for line in lines) for side, lines in sides.items()}, where


# Verdicts -------------------------------------------------------------------------------------------------------------

def _verdicts(data: Any, code: str, label: str) -> list[dict[str, str]]:
    """Exactly `{"verdicts": [...]}`, each item exactly id, verdict, evidence and an optional ruling, as strings."""
    if not isinstance(data, dict) or set(data) != {"verdicts"} or not isinstance(data["verdicts"], list):
        raise RuleError(code, f'{label} must hold exactly {{"verdicts": [...]}}.')
    seen: set[str] = set()
    for number, item in enumerate(data["verdicts"], 1):
        if (not isinstance(item, dict) or not {"id", "verdict", "evidence"} <= set(item) <= {
                "id", "verdict", "evidence", "ruling"} or not all(isinstance(value, str) for value in item.values())):
            raise RuleError(code, f"{label} verdict {number} must hold exactly id, verdict, evidence and an optional "
                                  "ruling, all strings.")
        if item["verdict"] not in VERDICTS:
            raise RuleError(code, f"{label} gives {item['id']} the verdict {item['verdict']!r}; use "
                                  f"{', '.join(VERDICTS)}.")
        if item["id"] in seen:
            raise RuleError(code, f"{label} gives {item['id']} two verdicts.")
        seen.add(item["id"])
    return data["verdicts"]


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """JSON keeps the last of two equal keys; a second verdict must not silently replace the first."""
    found: dict[str, Any] = {}
    for key, value in pairs:
        if key in found:
            raise ValueError(f"the key {key!r} appears twice")
        found[key] = value
    return found


def _read_verdicts(value: str, target_dir: Path, planning_dir: Path) -> list[dict[str, str]]:
    """The verdicts file, read strictly. It stays outside the target or among the plan's own records there, which
    the change leaves out, so the change the quotes are checked against never holds the file itself."""
    from .attestation import read_regular
    from .integrity import _excluded

    path = Path(value).expanduser().absolute()
    located, root = _resolved(path, value, "rules-bad-verdicts"), target_dir.resolve()
    if located == (planning_dir / RECORD).resolve():
        raise RuleError("rules-bad-verdicts", f"{value} is the record the check writes; save the verdicts as "
                                              f"{VERDICTS_PATH.name} beside it.")
    if located.is_relative_to(root) and not located.relative_to(root).as_posix().startswith(
            _excluded(planning_dir, target_dir)):
        raise RuleError("rules-bad-verdicts", f"{value} is inside the target, where the change would hold its quotes; "
                                              "keep it outside the target or in the planning directory's "
                                              f"{VERDICTS_PATH.parent.as_posix()}.")
    try:
        data = json.loads(read_regular(path, MAX_VERDICT_BYTES).decode("utf-8-sig"), object_pairs_hook=_unique)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise RuleError("rules-bad-verdicts", f"{value} is not a UTF-8 JSON file of at most "
                                              f"{MAX_VERDICT_BYTES // 1024} KiB: {exc}") from exc
    return _verdicts(data, "rules-bad-verdicts", value)


def _names(rule_id: str, text: str) -> bool:
    return re.search(rf"(?<![\w.-]){re.escape(rule_id)}(?![\w-]|\.\w)", text) is not None


def _ruling_problem(rule_id: str, ruling: str | None, rows: dict[str, tuple[dict[str, str], list[str]]]) -> str | None:
    """Why a ruling does not record the user's decision on this rule, or None."""
    if not ruling or not ruling.strip():
        return "needs a ruling: the DEC-* decision-log row recording the user's decision"
    ruling = ruling.strip()
    if ruling not in rows:
        return f"names ruling {ruling}, which neither the plan's decision logs nor {RULINGS_LOG.name} holds"
    row, problems = rows[ruling]
    if problems:
        return f"names ruling {ruling}, which the decision-log check rejects: {problems[0]}"
    if row["Decided by"].lower() != "user":
        return f"names ruling {ruling}, decided by {row['Decided by'] or 'nobody'}, not the user"
    if not QUOTED.search(row["Rationale"]):
        return f"names ruling {ruling}, whose Rationale does not quote the user's words in double quotes"
    if not _names(rule_id, f"{row['Decision']} {row['Rationale']}"):
        return f"names ruling {ruling}, whose Decision and Rationale do not name {rule_id}"
    return None


def _decision_rows(planning_dir: Path) -> dict[str, tuple[dict[str, str], list[str]]]:
    """The rows of the plan's decision logs and of Finish's rulings log, each held to the plan's requirement IDs."""
    from . import decisions as _decisions
    from . import validation as _validation
    from .attestation import read_regular

    records = _validation.decision_records(planning_dir)
    log = planning_dir / RULINGS_LOG
    if log.exists() or log.is_symlink():
        try:
            records.append((log, read_regular(log, MAX_VERDICT_BYTES).decode("utf-8-sig")))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise RuleError("rules-bad-rulings", f"{log} is not a UTF-8 text file of at most "
                                                 f"{MAX_VERDICT_BYTES // 1024} KiB: {exc}") from exc
    return _decisions.logged_rows(records, _validation.decision_requirement_ids(planning_dir))


def _restates(evidence: str, entry: dict[str, Any], title: str) -> bool:
    """Whether a quote only repeats the rule, as a plan citing it does: the quote lies within the rule's title or
    text, or fewer than MIN_EVIDENCE letters and digits remain once its id, title and text are taken out."""
    quote = evidence.casefold()
    own = [" ".join(part.split()).casefold() for part in (title, entry["text"]) if part]
    if any(quote in part for part in own):
        return True
    for part in (*own, entry["id"].casefold()):
        quote = quote.replace(part, " ")
    return len(re.sub(r"[\W_]+", "", quote)) < MIN_EVIDENCE


def _judge(entry: dict[str, Any], title: str, given: dict[str, str] | None, quotable: tuple[dict[str, str], str],
           side: str | None, rows: Callable[[], dict[str, tuple[dict[str, str], list[str]]]]) -> dict[str, Any]:
    """One verdict judged; a `followed` quote names the side it lies on and, given the side the check recorded,
    must still lie there."""
    result = {"id": entry["id"], "level": entry["level"], "source": entry["source"],
              "verdict": given["verdict"] if given else None, "evidence": given["evidence"] if given else None,
              "ruling": given.get("ruling") if given else None, "quoted": None, "ok": False, "problem": None}
    evidence = " ".join(given["evidence"].split()).strip("\"'`“”").strip() if given else ""
    texts, where = quotable
    if given is None:
        result["problem"] = "no verdict"
    elif given["verdict"] == "followed":
        found = [name for name, text in texts.items() if evidence in text]
        if len(evidence) < MIN_EVIDENCE:
            result["problem"] = f"followed needs a quoted line of at least {MIN_EVIDENCE} characters"
        elif not found:
            result["problem"] = f"the quote is not within one line of {where}"
        elif side is not None and side not in found:
            result["problem"] = f"the quote no longer lies within {SIDES[side]}, where the check found it"
        elif _restates(evidence, entry, title):
            result["problem"] = "the quote repeats the rule's own words; quote the line that follows it"
        else:
            result["quoted"] = side or found[0]
    elif given["verdict"] == "not_applicable" and len(evidence) < MIN_EVIDENCE:
        result["problem"] = f"not_applicable needs a reason of at least {MIN_EVIDENCE} characters"
    elif given["verdict"] in RULED:
        result["problem"] = _ruling_problem(entry["id"], given.get("ruling"), rows())
    result["ok"] = result["problem"] is None
    return result


def _must(count: int) -> str:
    return f"{count} MUST rule{'' if count == 1 else 's'}"


def evaluate(planning_dir: Path, target_dir: Path, stage: str, current: Scope, rules: list[dict[str, Any]],
             verdicts: list[dict[str, str]], limit: int | None, sides: dict[str, str] | None = None) -> dict[str, Any]:
    """Each selected MUST or MUST NOT rule's verdict, judged, its quote held to the side in `sides` by rule id;
    the status and its summary."""
    selected, omitted = select(rules, current.touched, current.context, limit, current.folders)
    required = [entry for entry in selected if entry["verdict_required"]]
    unchecked = [entry["id"] for entry in omitted if entry["verdict_required"]]
    advisory = [entry["id"] or f"{entry['source']}:{entry['line']}" for entry in selected
                if not entry["verdict_required"]]
    given = {item["id"]: item for item in verdicts}
    titles = {rule["id"]: rule["title"] for rule in rules}
    quotable = _quotable(planning_dir, target_dir, stage, current) if required else ({}, "")
    rows = functools.cache(lambda: _decision_rows(planning_dir))
    results = [_judge(entry, titles.get(entry["id"], ""), given.get(entry["id"]), quotable,
                      (sides or {}).get(entry["id"]), rows) for entry in required]
    failed = [item["id"] for item in results if item["verdict"] is not None and not item["ok"]]
    missing = [item["id"] for item in results if item["verdict"] is None]
    ruled = [item["id"] for item in results if item["verdict"] in RULED]
    total = len(required) + len(unchecked)
    if not total:
        status, summary = "no_rules", f"no MUST rules apply; {len(advisory)} advisory" if advisory else NO_RULES
    elif failed:
        status, summary = "blocked", f"blocked: {', '.join(failed)} failing ({len(failed)} of {_must(total)})"
    elif missing or unchecked:
        gaps = ([f"no verdict for {', '.join(missing)}"] if missing else []) + (
            [f"{', '.join(unchecked)} past --limit {limit}"] if unchecked else [])
        status, summary = "not_checked", (f"not checked: {'; '.join(gaps)} "
                                          f"({len(missing) + len(unchecked)} of {_must(total)})")
    elif ruled:
        status, summary = "ruled", f"ruled: {_must(total)} checked, {len(ruled)} by user ruling ({', '.join(ruled)})"
    else:
        status, summary = "conforming", f"conforming: {_must(total)} checked"
    used = {item["id"] for item in results}
    ignored = [item for item in verdicts if item["id"] not in used]
    return {"status": status, "summary": summary, "results": results,
            "problems": [f"{item['id']}: {item['problem']}" for item in results if item["problem"]],
            "unchecked": unchecked, "advisory": advisory, "ignored": [item["id"] for item in ignored],
            "warnings": [f"{item['id']} is not among the rules checked here, so its {item['verdict']} verdict is "
                         "ignored." for item in ignored if item["verdict"] in RULED]}


# Commands and the gate ------------------------------------------------------------------------------------------------

def _target(args: argparse.Namespace, planning_dir: Path | None) -> Path:
    """`--target-dir`, else the plan's target with a planning directory, else the current directory."""
    from .mutable_inputs import target_directory

    if planning_dir is None:
        target_dir = _storage.resolve_path(args.target_dir or ".")
    else:
        try:
            target_dir = target_directory(planning_dir, Path(args.target_dir) if args.target_dir else None)
        except (OSError, ValueError) as exc:
            raise RuleError("rules-bad-config", f"The plan's implementation config cannot be read: {exc}") from exc
    if not target_dir.is_dir():
        raise RuleError("rules-bad-arguments", f"The target {target_dir} is not a folder.")
    return target_dir


def _refusal(exc: RuleError) -> int:
    return _output.print_json({"success": False, "error_code": exc.code, "error": str(exc)}, 1)


def select_command(args: argparse.Namespace) -> int:
    try:
        limit = _limit(args.limit)
        if bool(args.planning_dir) != bool(args.stage):
            raise RuleError("rules-bad-arguments", "--planning-dir and --stage go together.")
        planning_dir = _storage.resolve_path(args.planning_dir) if args.planning_dir else None
        target_dir = _target(args, planning_dir)
        current = scope(planning_dir, target_dir, args.stage, args.words, args.touched)
        rules, warnings = _rule_sources.load(target_dir)
        selected, omitted = select(rules, current.touched, current.context, limit, current.folders)
    except RuleError as exc:
        return _refusal(exc)
    reason = {} if selected else {"reason": "no rule matches the touched files or words" if rules
                                  else "no governing rule exists in the target"}
    return _output.print_json({"success": True, "status": "selected" if selected else "none", **reason,
                               "touched": current.touched, "rules": selected, "omitted": omitted,
                               "warnings": [*warnings, *current.warnings]})


def check_command(args: argparse.Namespace) -> int:
    try:
        limit = _limit(args.limit)
        planning_dir = _storage.resolve_path(args.planning_dir)
        target_dir = _target(args, planning_dir)
        verdicts = _read_verdicts(args.verdicts, target_dir, planning_dir)
        rules, warnings = _rule_sources.load(target_dir)
        known = sorted({rule["id"] for rule in rules if rule["id"] is not None})
        if unknown := [item["id"] for item in verdicts if item["id"] not in known]:
            raise RuleError("rules-unknown-rule", f"No governing rule has the id {', '.join(unknown)}; drop "
                                                  "verdicts for retired or misspelled rules.")
        touched = sorted({_inside(target_dir, value) for value in args.touched})
        current = scope(planning_dir, target_dir, args.stage, args.words, touched)
        result = evaluate(planning_dir, target_dir, args.stage, current, rules, verdicts, limit)
        if args.stage == "finish":
            # DEC-007: only Finish records verdicts; the final gate checks them against the change it then reads.
            record = {"version": 1, "stage": "finish", "base": current.base, "words": args.words, "limit": limit,
                      "touched": touched, "verdicts": verdicts, "known": known,
                      "quoted": {item["id"]: item["quoted"] for item in result["results"] if item["quoted"]},
                      "checked_at": _storage.now_iso()}
            try:
                with _storage.file_lock(planning_dir / RECORD):
                    _storage.write_json(planning_dir / RECORD, record)
            except OSError as exc:
                raise RuleError("rules-write-failed", f"The rules record cannot be written: {exc}") from exc
    except RuleError as exc:
        return _refusal(exc)
    success = result["status"] in PASSING
    return _output.print_json({"success": success, "stage": args.stage, **result,
                               "warnings": [*warnings, *current.warnings, *result["warnings"]]},
                              0 if success else 1)


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _record(planning_dir: Path) -> dict[str, Any] | None:
    """Finish's record, read strictly as a regular file of at most MAX_RECORD_BYTES; None before any check."""
    from .attestation import read_regular

    path = planning_dir / RECORD
    if not path.exists() and not path.is_symlink():
        return None
    try:
        record: object = json.loads(read_regular(path, MAX_RECORD_BYTES).decode("utf-8"), object_pairs_hook=_unique)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise RuleError("rules-bad-record", f"{path} cannot be read: {exc}") from exc
    if (not isinstance(record, dict) or set(record) != RECORD_KEYS or type(record["version"]) is not int
            or record["version"] != 1 or record["stage"] != "finish" or not isinstance(record["words"], str)
            or not isinstance(record["base"], (str, type(None))) or not isinstance(record["checked_at"], str)
            or not (record["limit"] is None or (type(record["limit"]) is int and 1 <= record["limit"] <= MAX_LIMIT))
            or not _strings(record["touched"]) or not _strings(record["known"])
            or not isinstance(record["quoted"], dict)
            or not all(isinstance(side, str) and side in SIDES for side in record["quoted"].values())):
        raise RuleError("rules-bad-record", f"Unexpected rules record: {path}")
    _verdicts({"verdicts": record["verdicts"]}, "rules-bad-record", str(path))
    return record


def _dropped(planning_dir: Path, record: dict[str, Any], binding: set[str]) -> list[str]:
    """A warning for each conflicting or requires_decision verdict the check recorded whose rule no longer binds, as
    after Learn retires it, and which no user ruling settles: the gate never judges it again."""
    rows = functools.cache(lambda: _decision_rows(planning_dir))
    return [f"{item['id']} no longer binds, so its {item['verdict']} verdict is dropped without the user's ruling."
            for item in record["verdicts"] if item["verdict"] in RULED and item["id"] not in binding
            and _ruling_problem(item["id"], item.get("ruling"), rows()) is not None]


def _started_before(planning_dir: Path) -> bool:
    """Whether this run was set up before the rules gate, which its implementation config shows."""
    from .state import load_implementation_config

    try:
        return not load_implementation_config(planning_dir).get(CONFIG_KEY)
    except (OSError, ValueError) as exc:
        raise RuleError("rules-bad-config", f"The implementation config cannot be read: {exc}") from exc


def _unread(count: int) -> str:
    return f"blocked: {count} rule source warning{'' if count == 1 else 's'} may hide rules"


UNREAD_HINT = ("Tell the user which rule file or ADR to fix for each warning under unread, as nicodeen never edits "
               "them, then run rules check --stage finish again.")


def gate_report(planning_dir: Path, target_dir: Path) -> dict[str, Any]:
    """The final postflight's check of Finish's recorded verdicts against the change as it now reads. Rule file or
    ADR text that was not read may hold a rule, so the gate fails closed on it, except in runs set up before the
    gate."""
    try:
        record = _record(planning_dir)
        rules, warnings, unread = _rule_sources.scan(target_dir)
        # Read only when needed: a run set up before the gate passes what the gate would hold it to.
        pre_gate = functools.cache(lambda: record is None and _started_before(planning_dir))
        binding = {rule["id"] for rule in rules if rule["level"] in BINDING}
        if record is not None:
            warnings.extend(_dropped(planning_dir, record, binding))
        if not binding:
            # Advisory rules need no verdict, so the gate reads no change for them.
            if unread and not pre_gate():
                return {"success": False, "state": _unread(len(unread)), "next_action": UNREAD_HINT,
                        "unread": unread, "warnings": warnings}
            return {"success": True, "state": NO_RULES, "warnings": warnings}
        verdicts, text, limit, touched, sides, waiting = [], "", DEFAULT_LIMIT, [], {}, {}
        if record is not None:
            # Learn writes lessons after the check, so a lesson the check never saw waits for the next run; a
            # verdict whose rule no longer binds is dropped.
            known = set(record["known"])
            waiting = {rule["id"]: rule["level"] for rule in rules if rule["source"] in _lessons.PATHS
                       and rule["id"] is not None and rule["id"] not in known}
            rules = [rule for rule in rules if rule["id"] not in waiting]
            verdicts = [item for item in record["verdicts"] if item["id"] in binding]
            text, limit, touched, sides = record["words"], record["limit"], record["touched"], record["quoted"]
        current = scope(planning_dir, target_dir, "finish", text, touched)
        # Verdicts given against another base judged another change.
        moved = record is not None and record["base"] != current.base
        result = evaluate(planning_dir, target_dir, "finish", current, rules, [] if moved else verdicts, limit,
                          sides)
        success, hint, state = result["status"] in PASSING, None, result["summary"]
        if not success and pre_gate():
            missing = len(result["problems"]) + len(result["unchecked"])
            success, result["summary"] = True, (f"pre-gate: {_must(missing)} not checked; this run started before "
                                                "the rules gate")
            state = result["summary"]
            warnings.append(result["summary"])
        elif not success and record is None:
            hint = "Record verdicts with rules check --stage finish."
        elif moved and not success:
            hint = "The check read the change from another base: run rules check --stage finish again."
        elif not success:
            hint = "Fix each problem or record new verdicts, then run rules check --stage finish again."
        blocked = bool(unread) and not pre_gate()
        if blocked:
            if success:
                state = f"{_unread(len(unread))}; {state}"
            success, hint = False, " ".join(filter(None, (hint, UNREAD_HINT)))
        # The state stays the check's own summary; what the gate adds goes beside it.
        held = [identifier for identifier, level in waiting.items() if level in BINDING]
        if held:
            warnings.append(f"{', '.join(held)} written after the check wait{'s' if len(held) == 1 else ''} for the "
                            "next run")
    except RuleError as exc:
        return {"success": False, "error_code": exc.code, "error": str(exc)}
    return {"success": success, "state": state, **result, **({"next_action": hint} if hint else {}),
            **({"unread": unread} if blocked else {}), "warnings": [*warnings, *current.warnings, *result["warnings"]]}


def add_commands(sub: Any, invoke_command: Any) -> None:
    command = sub.add_parser("rules", help="Select the rules covering touched files; check one verdict per MUST rule.")
    actions = command.add_subparsers(dest="rules_action", required=True)
    for action in ("select", "check"):
        parser = actions.add_parser(action)
        parser.set_defaults(func=invoke_command, handler=("rules", f"{action}_command"))
        parser.add_argument("--planning-dir", required=action == "check")
        parser.add_argument("--stage", choices=STAGES, required=action == "check")
        parser.add_argument("--target-dir")
        parser.add_argument("--words", default="", help="Text whose words unscoped rules match by title.")
        parser.add_argument("--limit", default=str(DEFAULT_LIMIT), help=f"Rules to select, 1 to {MAX_LIMIT}, or all.")
        parser.add_argument("--touched", action="append", default=[], help="A touched path; repeatable.")
        if action == "check":
            parser.add_argument("--verdicts", required=True, help='JSON file holding {"verdicts": [...]}.')
