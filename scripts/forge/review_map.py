"""Proof-weighted review map: which changed lines tests prove, which they only run, and which nothing runs."""

from __future__ import annotations

import ast
from bisect import bisect_left
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
from typing import Any, Callable

from . import mutable_inputs, output, proof_inputs, sections, storage, verification, verification_allowance
from .markdown import is_test_path

STATUSES = ("proven", "weak", "unproven")
RECORDS = ("implementation", "code_review")
SAVED = {"review_map": "review-map.json", "markdown": "review-map.md", "pr_snippet": "review-map-pr.md"}
REPORT_SLACK_SECONDS = 2.0  # filesystem timestamps can trail the receipt clock

PROSE_SUFFIXES = {".md", ".markdown", ".rst", ".txt", ".adoc", ".org"}
PROSE_NAMES = {"LICENSE", "NOTICE", "COPYING", "AUTHORS", "CHANGELOG", "CONTRIBUTORS"}
GENERATED_NAMES = {"package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "go.sum",
                   "Cargo.lock", "uv.lock", "poetry.lock", "Gemfile.lock", "composer.lock", "Pipfile.lock"}
METADATA_NAMES = {".gitignore", ".gitattributes", ".gitmodules", ".editorconfig", ".mailmap"}

# Comment syntax per suffix: line prefixes, then (open, close) block pairs that start a line.
HASH = (("#",), ())
SLASH = (("//",), (("/*", "*/"),))
DASH = (("--",), (("/*", "*/"),))
COMMENTS = {
    **dict.fromkeys((".py", ".pyi", ".pyx", ".sh", ".bash", ".zsh", ".pl", ".pm", ".r", ".ex", ".exs", ".jl"), HASH),
    ".rb": (("#",), (("=begin", "=end"),)),
    ".php": (("//", "#"), (("/*", "*/"),)),
    **dict.fromkeys((".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".java", ".kt", ".kts", ".go",
                     ".rs", ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".m", ".mm", ".cs", ".swift", ".scala",
                     ".groovy", ".dart", ".zig", ".sol"), SLASH),
    ".sql": DASH,
    ".lua": (("--",), (("--[[", "]]"),)),
    ".hs": (("--",), (("{-", "-}"),)),
    **dict.fromkeys((".vue", ".svelte"), (("//",), (("/*", "*/"), ("<!--", "-->")))),
    **dict.fromkeys((".html", ".htm", ".xml"), ((), (("<!--", "-->"),))),
}
# Suffixes coverage tools measure; any other file is scored only when a coverage report instruments it.
CODE_SUFFIXES = set(COMMENTS) - {".html", ".htm", ".xml"}

DECISION_RE = re.compile(r"\b(?:if|elif|for|foreach|while|case|catch|except|when|unless|until|rescue|and|or)\b"
                         r"|&&|\|\||\?\?| \? ", re.I)
# Whole identifier tokens after camelCase/snake_case splits: "auth" never matches "author" or "authority".
SENSITIVE = {
    "auth": re.compile(r"o?auth(?:[nz]|entic\w*|ori[sz]\w*)?\d*|log(?:in|out)s?|sign(?:in|up)s?|passw(?:or)?ds?"
                       r"|credentials?|tokens?|jwts?|acls?|rbac|permissions?|secrets?|csrf"
                       r"|(?:en|de|b|s)?crypt(?:o|ed|ion|ions|ing|s|ograph\w*)?"
                       r"|sso|saml|mfa|t?otp"),
    "money": re.compile(r"pay(?:ments?|outs?|ees?|ers?|able|roll)?|billing|bills?|invoices?|pric(?:e|es|ing)"
                        r"|amounts?|currenc(?:y|ies)|refunds?|charges?|ledgers?|wallets?|balances?|tax(?:es)?"
                        r"|fees?|money|cash|checkout|subscriptions?|stripe|paypal|cents|discounts?|coupons?"
                        r"|salar(?:y|ies)"),
    "migrations": re.compile(r"migrat\w*|alembic|flyway|liquibase|ddl"),
    "concurrency": re.compile(r"thread\w*|locks?|locking|locked|unlock\w*|mutex\w*|semaphores?|atomic\w*"
                              r"|concurren\w*|deadlocks?|races?|goroutines?|synchronized|volatile|multiprocess\w*"
                              r"|executors?|asyncio|flock|fcntl|barriers?|rwlocks?|spinlocks?"),
}
SQL_DDL_RE = re.compile(r"\b(?:alter|create|drop)\s+(?:table|index|column)\b|\badd\s+column\b"
                        r"|\brename\s+(?:column|table)\b", re.I)


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _span(start: int, end: int) -> str:
    return str(start) if start == end else f"{start}-{end}"


def _tokens(text: str) -> set[str]:
    """Words of each identifier after camelCase and snake_case splits, plus each identifier joined: signIn, log_in."""
    tokens = set()
    for name in re.findall(r"[A-Za-z0-9_]+", text):
        split = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", name))
        tokens.update(word.lower() for word in re.findall(r"[A-Za-z0-9]+", split))
        tokens.add(name.replace("_", "").lower())
    return tokens


def sensitive_tags(path: str, lines) -> list[str]:
    tokens = _tokens(path).union(*(_tokens(line) for line in lines))
    tags = {name for name, pattern in SENSITIVE.items() if any(pattern.fullmatch(token) for token in tokens)}
    if path.lower().endswith(".sql") or any(SQL_DDL_RE.search(line) for line in lines):
        tags.add("migrations")
    return sorted(tags)


def _unscored_kind(item: dict, lines: list[str] | None, instrumented: bool) -> str | None:
    path = PurePosixPath(item["path"])
    if item["kind"] == "deleted":
        return "deleted"
    if item["binary"]:
        return "binary"
    if lines is None:  # a symlink or submodule, or an oversized or undecodable file
        return "non-text"
    if is_test_path(item["path"]):
        return "tests"
    if path.suffix.lower() in PROSE_SUFFIXES or (not path.suffix and path.name.upper() in PROSE_NAMES):
        return "prose"
    if path.name in GENERATED_NAMES or path.suffix == ".lock":
        return "generated"
    if path.name in METADATA_NAMES:
        return "metadata"
    if not item["added"]:
        if item["removed"]:
            return "removals"
        return item["kind"] if item["kind"] in {"renamed", "copied"} else (
            "empty" if item["kind"] in {"added", "untracked"} else "mode")
    return None if instrumented or path.suffix.lower() in CODE_SUFFIXES else "unmeasured"


def _docstrings(lines: list[str]) -> set[int]:
    try:
        tree = ast.parse("\n".join(lines))
    except (SyntaxError, ValueError):
        return set()
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                found.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    return found


def _noncode(path: str, lines: list[str]) -> set[int]:
    """Blank, comment and docstring lines: nothing there executes, so nothing there is measured.

    A block comment counts only where it starts a line, so a glob such as "src/**/*.js" in code never hides the
    lines after it; an unknown suffix skips blank lines only."""
    prefixes, blocks = COMMENTS.get(PurePosixPath(path).suffix.lower(), ((), ()))
    skipped, closing = set(), None
    for number, text in enumerate(lines, start=1):
        rest, code = text.strip(), False
        while rest and not code:
            if closing:
                end = rest.find(closing)
                rest, closing = ("", closing) if end < 0 else (rest[end + len(closing):].lstrip(), None)
            elif opened := next((pair for pair in blocks if rest.startswith(pair[0])), None):
                rest, closing = rest[len(opened[0]):], opened[1]
            else:
                code = not (prefixes and rest.startswith(prefixes))
                rest = ""
        if not code:
            skipped.add(number)
    return skipped | _docstrings(lines) if path.endswith((".py", ".pyi")) else skipped


def _coverage_lookup(entry: dict | None) -> Callable[[int], bool]:
    if entry is None:
        return lambda _: False
    executed = entry["executed"]
    instrumented = sorted(executed | entry["missing"])

    def covered(number: int) -> bool:
        if number in executed or number in entry["missing"]:
            return number in executed
        # Continuation lines of a multi-line statement take the status of the statement's first line.
        index = bisect_left(instrumented, number)
        return index > 0 and instrumented[index - 1] in executed
    return covered


def _index_mutants(mutations: dict | None, texts: dict[str, list[str]], current_digest: str | None):
    """Current mutants by line, lines whose mutants are stale or errored, the files mutated in full, and of those
    the files whose mutation run saw this exact source: there a line with no mutant had nothing to mutate."""
    stats = {"stale": 0, "ignored": 0}
    evidence = {"by_line": {}, "tainted": set(), "tested": set(), "credited": set()}
    if mutations is None:
        return evidence, stats
    digest = mutations["snapshot_digest"]
    stale = digest is not None and current_digest is not None and digest != current_digest
    tested = mutations["paths"] if mutations["paths"] is not None else {item["path"] for item in mutations["mutants"]}
    by_line, tainted, changed = evidence["by_line"], evidence["tainted"], set()
    for mutant in mutations["mutants"]:
        lines = texts.get(mutant["path"])
        if lines is None:
            continue
        span = [(mutant["path"], number) for number in range(mutant["line"], mutant["end_line"] + 1)]
        current = "\n".join(lines[mutant["line"] - 1:mutant["end_line"]])
        if stale or mutant["end_line"] > len(lines) or current != mutant["original"].replace("\r", ""):
            stats["stale"] += 1
            changed.add(mutant["path"])  # this file changed after the mutation run
            tainted.update(span)
        elif mutant["outcome"] == "ignored":
            stats["ignored"] += 1
            tainted.update(span)
        else:
            for key in span:
                by_line.setdefault(key, []).append(mutant)
    evidence["tested"] = tested
    evidence["credited"] = tested - changed if digest is not None and digest == current_digest else set()
    return evidence, stats


def _classify(number: int, covered: bool, mutants: list[dict], tainted: bool, credit: bool) -> str:
    # A detected mutant proves its first line ran under a green suite; later lines of a block may not have.
    detected = [item for item in mutants if item["outcome"] == "detected"]
    if not (covered or any(item["line"] == number for item in detected)):
        return "unproven"
    if tainted or any(item["outcome"] == "undetected" for item in mutants):
        return "weak"
    return "proven" if detected or credit else "weak"


def _reason(group: dict, unproven: str, tested: bool) -> str:
    if group["status"] == "unproven":
        return unproven
    if group["survived"]:
        return _plural(len(group["survived"]), "surviving mutant")
    if group["status"] == "weak":
        return ("executed; mutants here are stale or errored" if group["tainted"] else
                "executed; mutation results not bound to this source" if tested else "executed, never mutation-tested")
    sealed = sum(item["suite"] == "sealed" for item in group["detected"].values())
    detected = _plural(len(group["detected"]), "mutant") + " detected"
    return (f"{detected} ({sealed} by sealed tests)" if sealed else detected) if group["detected"] else (
        "executed; nothing to mutate")


def _survivor(item: dict) -> dict:
    return {key: item[key] for key in ("id", "line", "end_line", "operator", "original", "mutated")}


def _file_map(item: dict, lines: list[str], entry: dict | None, evidence: dict, unproven: str):
    path, noncode, covered = item["path"], _noncode(item["path"], lines), _coverage_lookup(entry)
    tainted = evidence["tainted"]
    groups: list[dict[str, Any]] = []
    for number in sorted(set(item["added"])):
        if number > len(lines) or number in noncode:
            continue
        here = evidence["by_line"].get((path, number), [])
        status = _classify(number, covered(number), here, (path, number) in tainted, path in evidence["credited"])
        # One range spans blank and comment lines, never an unchanged code line.
        if (not groups or groups[-1]["status"] != status
                or any(line not in noncode for line in range(groups[-1]["end"] + 1, number))):
            groups.append({"start": number, "end": number, "status": status, "numbers": [], "detected": {},
                           "survived": {}, "tainted": False})
        last = groups[-1]
        last["end"] = number
        last["numbers"].append(number)
        last["tainted"] |= (path, number) in tainted
        for mutant in here:
            last["detected" if mutant["outcome"] == "detected" else "survived"][mutant["id"]] = mutant
    ranges, hotspots = [], []
    for group in groups:
        tests = sorted({test for mutant in group["detected"].values() for test in mutant["killed_by"]})
        if not tests and group["status"] != "unproven" and entry is not None:
            tests = sorted({test for number in group["numbers"] for test in entry["contexts"].get(number, ())})
        survivors = sorted(group["survived"].values(), key=lambda mutant: (mutant["line"], mutant["id"]))
        ranges.append({"start": group["start"], "end": group["end"], "status": group["status"],
                       "lines": len(group["numbers"]), "reason": _reason(group, unproven, path in evidence["tested"]),
                       "tests": tests[:5],
                       "tests_total": len(tests), "detected": len(group["detected"]),
                       "survivors": [_survivor(mutant) for mutant in survivors]})
        if group["status"] != "proven":
            code = [lines[number - 1] for number in group["numbers"]]
            decisions = sum(len(DECISION_RE.findall(text)) for text in code)
            tags = sensitive_tags(path, code)
            gap = len(code) * (1.0 if group["status"] == "unproven" else 0.5)
            hotspots.append({"path": path, "start": group["start"], "end": group["end"], "status": group["status"],
                             "lines": len(code), "complexity": 1 + decisions, "tags": tags,
                             "score": round(gap * (1 + decisions) * (1 + 2 * len(tags)), 1)})
    counts = {status: sum(item["lines"] for item in ranges if item["status"] == status) for status in STATUSES}
    detected = {mutant_id for group in groups for mutant_id in group["detected"]}
    survived = {mutant_id for group in groups for mutant_id in group["survived"]}
    return ({"path": path, "kind": item["kind"], **counts, "removed": item["removed"], "ranges": ranges},
            hotspots, len(detected), len(survived))


def build(base: str, files: list[dict], read: Callable[[str], list[str] | None], coverage: dict | None,
          mutations: dict | None, *, coverage_source: str, current_digest: str | None) -> dict:
    """Classify each changed code line; coverage None means no coverage source at all.

    current_digest is the source digest the green receipt verified; mutation results bound to another digest are
    stale, and only results bound to this one credit a covered line that has no mutant."""
    texts, scored, unscored = {}, [], []
    for item in files:
        lines = None if item["kind"] == "deleted" or item["binary"] else read(item["path"])
        kind = _unscored_kind(item, lines, coverage is not None and item["path"] in coverage)
        if kind:
            unscored.append({"path": item["path"], "kind": kind, "added": len(item["added"]), "removed": item["removed"]})
        else:
            texts[item["path"]] = [line.rstrip("\r") for line in lines or []]
            scored.append(item)
    evidence, stats = _index_mutants(mutations, texts, current_digest)
    mapped, hotspots, detected, survived = [], [], 0, 0
    matched = sum(coverage is not None and item["path"] in coverage for item in scored)
    for item in scored:
        entry = None if coverage is None else coverage.get(item["path"])
        unproven = ("no coverage source" if coverage is None else "file missing from coverage" if entry is None
                    else "no green test executes these lines")
        file_map, spots, found, lived = _file_map(item, texts[item["path"]], entry, evidence, unproven)
        if file_map["ranges"]:
            mapped.append(file_map)
        else:  # only blank, comment or docstring lines changed
            unscored.append({"path": item["path"], "kind": "comments", "added": len(item["added"]),
                             "removed": item["removed"]})
        hotspots.extend(spots)
        detected, survived = detected + found, survived + lived
    hotspots.sort(key=lambda spot: (-spot["score"], spot["status"] != "unproven", spot["path"], spot["start"]))
    totals = {status: sum(item[status] for item in mapped) for status in STATUSES}
    measured = sum(totals.values())
    return {
        "version": 1, "kind": "forge-review-map", "base": base,
        "coverage": {"source": coverage_source, "matched_files": matched},
        "mutation": {"source": None, "loaded": mutations is not None,
                     "tool": mutations["tool"] if mutations else None,
                     "detected": detected, "survived": survived, **stats},
        "summary": {"score": totals["proven"] * 100 // measured if measured else None, **totals,
                    "measured": measured, "survivors": survived},
        "hotspots": hotspots, "files": mapped, "unscored": unscored,
    }


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _diff(path: str, survivor: dict) -> list[str]:
    body = [f"--- {path}:{_span(survivor['line'], survivor['end_line'])}", f"+++ mutant {survivor['id']}",
            *(f"-{line}" for line in survivor["original"].split("\n")),
            *(f"+{line}" for line in survivor["mutated"].split("\n") if survivor["mutated"])]
    fence = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", "\n".join(body))), default=0))
    return [f"{fence}diff", *body, fence]


def _why(spot: dict) -> str:
    parts = [*spot["tags"]]
    if spot["complexity"] > 1:
        parts.append(_plural(spot["complexity"] - 1, "decision"))
    return " · ".join([*parts, _plural(spot["lines"], "line"), f"score {spot['score']:g}"])


def _sources(result: dict) -> str:
    mutation = result["mutation"]
    if mutation["loaded"]:
        notes = [f"{mutation['detected']} detected", f"{mutation['survived']} surviving"]
        notes += [f"{mutation['stale']} stale dropped"] if mutation["stale"] else []
        notes += [f"{mutation['ignored']} errored or skipped"] if mutation["ignored"] else []
        mutants = f"mutation results ({', '.join(notes)})"
    else:
        mutants = "no mutation results, so covered lines stay weak"
    return f"Base `{result['base'][:12]}` · coverage: {result['coverage']['source']} · {mutants}"


def render_markdown(result: dict) -> str:
    summary = result["summary"]
    out = ["# Proof-weighted review map", ""]
    if summary["measured"]:
        out.append(f"**Proof score: {summary['score']}%** · {summary['proven']} proven · {summary['weak']} weak · "
                   f"{summary['unproven']} unproven of {summary['measured']} changed code lines.")
        need = summary["weak"] + summary["unproven"]
        out.append(f"Review the {_plural(need, 'weak or unproven line')} first: green tests run proven lines and "
                   "detect every mutant there." if need else "Every changed code line is proven.")
    else:
        out.append("No changed code lines to prove.")
    out += ["", _sources(result)]
    if result["coverage"]["source"] == "none":
        out += ["", "> No coverage source: every changed code line is unproven. Pass `--coverage` or declare "
                    "`coverage_command`."]
    elif result["files"] and not result["coverage"]["matched_files"]:
        out += ["", "> No changed code file appears in the coverage reports: check that report paths are relative "
                    "to the target directory or absolute inside it."]
    if result["hotspots"]:
        out += ["", "## Look here first", "", "| # | Lines | Status | Why |", "|---|---|---|---|"]
        out += [f"| {rank} | `{_cell(spot['path'])}:{_span(spot['start'], spot['end'])}` | {spot['status']} | "
                f"{_cell(_why(spot))} |" for rank, spot in enumerate(result["hotspots"][:5], start=1)]
    if result["files"]:
        out += ["", "## Files"]
    for entry in result["files"]:
        counts = [f"{entry[status]} {status}" for status in STATUSES if entry[status]]
        counts += [f"{entry['removed']} removed"] if entry["removed"] else []
        out += ["", f"### `{entry['path']}` · {' · '.join(counts)}", "", "| Lines | Status | Evidence |",
                "|---|---|---|"]
        for item in entry["ranges"]:
            evidence = [item["reason"], *(f"`{test}`" for test in item["tests"])]
            if item["tests_total"] > len(item["tests"]):
                evidence.append(f"+{item['tests_total'] - len(item['tests'])} more")
            out.append(f"| {_span(item['start'], item['end'])} | {item['status']} | {_cell(' · '.join(evidence))} |")
        survivors = [survivor for item in entry["ranges"] for survivor in item["survivors"]]
        if survivors:
            out += ["", "Each edit below passes every test:"]
            for survivor in survivors:
                out += ["", *_diff(entry["path"], survivor)]
    if result["unscored"]:
        out += ["", "## Not scored", ""]
        for item in result["unscored"]:
            counts = [_plural(item["added"], "added line")] if item["added"] else []
            counts += [_plural(item["removed"], "removed line")] if item["removed"] else []
            out.append(f"- `{item['path']}`: {', '.join([item['kind'], *counts])}")
    return "\n".join(out) + "\n"


def pr_snippet(result: dict) -> str:
    summary = result["summary"]
    if not summary["measured"]:
        return "**Proof map:** no changed code lines to prove.\n"
    lines = [f"**Proof map:** {summary['score']}% proven · {summary['proven']} proven · {summary['weak']} weak · "
             f"{summary['unproven']} unproven of {summary['measured']} changed code lines · "
             f"{_plural(summary['survivors'], 'surviving mutant')}. Coverage: {result['coverage']['source']}."]
    if result["hotspots"]:
        lines.append("Look here first:")
        lines += [f"{rank}. `{spot['path']}:{_span(spot['start'], spot['end'])}` {spot['status']}"
                  + (f" ({', '.join(spot['tags'])})" if spot["tags"] else "")
                  for rank, spot in enumerate(result["hotspots"][:3], start=1)]
    return "\n".join(lines) + "\n"


def _records(planning: Path) -> Path:
    return planning.joinpath(*RECORDS)


def _coverage_command(args, planning: Path) -> list[str] | None:
    """The argv after --, else PROJECT_CONFIG coverage_command, unless reports were named."""
    argv = args.command_argv
    if argv and argv[0] != "--":
        raise ValueError("Separate the coverage command with --.")
    if argv[1:] and args.coverage:
        raise ValueError("Use --coverage reports or a coverage command after --, not both.")
    if argv[1:] or args.coverage:
        return argv[1:] or None
    configured = sections.check_section_progress(planning).get("project_config", {}).get("coverage_command")
    if configured is None:
        return None
    try:
        command = json.loads(configured)
    except ValueError:
        command = None
    if not isinstance(command, list) or not command or not all(isinstance(part, str) and part for part in command):
        raise ValueError("PROJECT_CONFIG coverage_command must be a JSON array of argument strings.")
    return command


def _written_during(paths: list[Path], receipt: dict) -> bool:
    """Whether every report was written while the current integration capture ran."""
    try:
        start, end = (datetime.fromisoformat(receipt[key]).timestamp() for key in ("started_at", "finished_at"))
    except (KeyError, TypeError, ValueError):
        return False  # attestation and inspection receipts never ran a command
    return all(start - REPORT_SLACK_SECONDS <= path.stat().st_mtime <= end + REPORT_SLACK_SECONDS for path in paths)


def _reports(folder: Path) -> list[Path]:
    found = []
    for root, _, names in os.walk(folder):
        found += [path for name in names if not (path := Path(root, name)).is_symlink() and path.is_file()]
    return sorted(found)


def _captured(planning: Path, target: Path, command: list[str], timeout: float) -> tuple[dict, dict]:
    """Run the coverage command under the plan's verification allowance; it may not change source inputs."""
    folder = _records(planning) / "coverage"
    argv = [part.replace("{coverage_dir}", str(folder)) for part in command]
    allowance = verification_allowance.Allowance(planning, target)
    timeout = allowance.reserve(timeout)
    with allowance.preparation():
        # Reports left by an earlier run would claim coverage this run never measured.
        if verification._check_managed_path(planning, folder, directory=True):
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
    result = verification._capture(argv, target, timeout,
                                   env={"COVERAGE_FILE": str(folder / ".coverage"), "FORGE_COVERAGE_DIR": str(folder)})
    allowance.settle(result)
    if result["outcome"] != "passed":
        detail = (result["stderr_tail"] or result["stdout_tail"]).strip()[-400:]
        raise ValueError(f"Coverage command {result['outcome'].replace('_', ' ')} with exit code "
                         f"{result['exit_code']}" + (f": {detail}" if detail else "."))
    current = verification.integration_report(planning, target)
    if not current["success"]:
        changed = ", ".join(current["changed_components"] or ["snapshot"])
        raise ValueError(f"Coverage command changed source inputs ({changed}); write reports and data under "
                         "{coverage_dir} or ignored paths, then capture integration again.")
    coverage, used = proof_inputs.load_coverage(_reports(folder), target, strict=False)
    if not used:
        raise ValueError(f"Coverage command wrote no coverage.py JSON, Istanbul JSON or lcov report to {folder}.")
    return coverage, {"source": "captured", "reports": used, "command": argv, "exit_code": result["exit_code"],
                      "seconds": result.get("seconds")}


def _mutation_results(planning: Path, supplied: str | None) -> tuple[dict | None, str | None]:
    path = storage.resolve_path(supplied) if supplied else planning / "implementation" / "verification" / "mutation.json"
    if not supplied and not verification._check_managed_path(planning, path, single_link=True):
        return None, None
    return proof_inputs.load_mutations(path), str(path)


def _save(planning: Path, result: dict) -> dict:
    paths = {key: _records(planning) / name for key, name in SAVED.items()}
    for path in paths.values():
        verification._check_managed_path(planning, path, single_link=True)
    storage.write_json(paths["review_map"], result)
    storage.write_bytes(paths["markdown"], render_markdown(result).encode("utf-8"))
    storage.write_bytes(paths["pr_snippet"], pr_snippet(result).encode("utf-8"))
    return {f"{key}_path": str(path) for key, path in paths.items()}


def run(args) -> int:
    """review-map: classify the change against the current passing integration receipt and save the records."""
    from . import state_first

    planning = storage.resolve_path(args.planning_dir)
    try:
        if state_first.active(planning):
            raise ValueError("Review map needs a section plan's integration receipt; state-first runs keep their "
                             "checks in status.json.")
        target = mutable_inputs.target_directory(planning, getattr(args, "target_dir", None))
        if not 0 < args.timeout <= 86400:
            raise ValueError("Coverage timeout must be positive and at most 86400 seconds.")
        command = _coverage_command(args, planning)
        with verification._verification_lock(planning):
            current = verification.integration_report(planning, target)
            if not current["success"]:
                raise ValueError(f"Review map needs a current passing integration receipt: {current['error']}")
            receipt = storage.load_json(Path(current["receipt_path"]))
            excluded = [planning.relative_to(target).as_posix()] if planning.is_relative_to(target) else []
            base, files = proof_inputs.changed_files(target, args.base, exclude=excluded)
            mutations, mutation_source = _mutation_results(planning, args.mutations)
            if command:
                coverage, provenance = _captured(planning, target, command, args.timeout)
            elif args.coverage:
                paths = [storage.resolve_path(path) for path in args.coverage]
                coverage, used = proof_inputs.load_coverage(paths, target)
                provenance = {"source": "integration" if _written_during(paths, receipt) else "supplied",
                              "reports": used}
            else:
                coverage, provenance = None, {"source": "none"}
            digest = receipt["snapshot"]["source_digest"]
            result = build(base, files, lambda path: proof_inputs.file_lines(target, path), coverage, mutations,
                           coverage_source=provenance["source"], current_digest=digest)
            result["coverage"].update(provenance)
            result["mutation"]["source"] = mutation_source
            result["source_digest"] = digest
            saved = _save(planning, result)
        return output.print_json({"success": True, **saved, "coverage": provenance["source"],
                                  "summary": result["summary"], "hotspots": result["hotspots"][:3]})
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return output.print_json({"success": False, "error": str(exc)}, 1)


def attestation_summary(planning_dir, target_dir=None) -> dict | None:
    """The saved map's summary for evidence attestation, or None when no map matches the current sources."""
    planning = storage.resolve_path(planning_dir)
    path = _records(planning) / SAVED["review_map"]
    if not verification._check_managed_path(planning, path, single_link=True):
        return None
    raw = path.read_bytes()
    try:
        result = json.loads(raw)
        if result["version"] != 1 or result["kind"] != "forge-review-map" or not isinstance(result["source_digest"], str):
            raise ValueError
        summary, mutation = result["summary"], result["mutation"]
        fields = {"version": 1, "kind": "forge-review-map-summary", "sha256": hashlib.sha256(raw).hexdigest(),
                  "base": result["base"], "source_digest": result["source_digest"], "score": summary["score"],
                  "lines": {key: summary[key] for key in ("proven", "weak", "unproven", "measured")},
                  "mutants": {key: mutation[key] for key in ("detected", "survived")},
                  "coverage": result["coverage"]["source"],
                  "hotspots": [{key: spot[key] for key in ("path", "start", "end", "status", "tags")}
                               for spot in result["hotspots"][:3]]}
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"Malformed review map: {path}") from None
    target = mutable_inputs.target_directory(planning, target_dir)
    current = mutable_inputs.verification_snapshot(planning, target)["source_digest"]
    return fields if fields["source_digest"] == current else None
