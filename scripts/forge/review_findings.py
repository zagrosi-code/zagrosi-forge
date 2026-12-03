"""Review findings checked against the files they cite: only supported or confirmed findings enter the fix loop."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess

from . import mutable_inputs, output, storage, verification, verification_allowance
from .attestation_records import EvidenceError
from .review_map import RECORDS, _plural

KIND = "nicodeen-review-findings"
STATUSES = ("supported", "unsupported", "confirmed")
SEVERITIES = ("critical", "high", "medium", "low")
REASONS = ("no-location", "outside-target", "plan-file", "missing-file", "not-text", "line-out-of-range", "no-evidence",
           "quote-too-short", "quote-not-found", "invalid-receipt")  # in the order a finding lists them
MIN_QUOTE = 8  # non-space characters; shorter quotes match by chance
MAX_BYTES = 4 * 1024 * 1024
FIX_LOOP = ("supported", "confirmed")
TAIL_LINES = 8  # of a check's output shown with its result
# Exit codes that are no verdict of the check itself; 126, as Direct counts it, is a command a shell could not run.
NO_VERDICT = {**verification.NO_VERDICT, 126: "the command could not run"}

_ITEM = re.compile(r"(\d{1,9})[.)][ \t]+(?P<text>\S.*)")  # top level only: nested lists are indented
_STOP = re.compile(r"(?:[-*+][ \t]+)?[*_]{0,2}(?:Reviewed|Limits)[*_]{0,2}[ \t]*:", re.IGNORECASE)
_NONE = re.compile(r"^[ \t>*_-]*No findings\b", re.IGNORECASE | re.MULTILINE)
_FENCE = re.compile(r"(?P<indent>[ \t]*)(?P<fence>`{3,}|~{3,})")
_EVIDENCE = re.compile(r"[ \t]*[-*+][ \t]+[*_]{0,2}(?P<label>Quote|Receipt)[*_]{0,2}[ \t]*:[*_]{0,2}[ \t]*"
                       r"(?P<value>.*)", re.IGNORECASE)
# A severity tag leading the text before or after the location, such as `high`, **High** or (high):
_LEADING_SEVERITY = re.compile(r"^[`*_ \t\[(]*(" + "|".join(SEVERITIES)
                               + r")(?![\w-])[`*_\])]*[ \t]*[:\u2013\u2014-]?[ \t]*", re.IGNORECASE)
# A bullet such as `none (no saved run)` or `n/a: quote only` that cites nothing.
_PLACEHOLDER = re.compile("(?:" + "|".join(re.escape(word) for word in sorted(verification.PLACEHOLDERS) if word)
                          + r")(?![\w/])[ \t.]*(?:$|[:(\u2013\u2014-])", re.IGNORECASE)
_LOCATION = re.compile(r"(?P<path>[^\s`'\"*()\[\]<>:]+):(?P<start>\d+)(?:-(?P<end>\d+))?(?!\w|\.\w)")
_CITED = re.compile(r"(?P<path>[^`]+?):(?P<start>\d+)(?:-(?P<end>\d+))?")
_SPAN = re.compile(r"(?P<ticks>`+)(?P<code>.+?)(?<!`)(?P=ticks)(?!`)")
_LISTED = re.compile(r"[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]+\S")
_HEADING = re.compile(r"#{1,6}(?:[ \t]|$)")
_BULLET = re.compile(r"[-*+][ \t]+(?P<text>\S.*)")  # top level only
_FIELD = re.compile(r"[*_]{0,2}[A-Za-z][A-Za-z -]{0,40}[*_]{0,2}[ \t]*:")  # a labelled bullet, such as `Evidence:`


@dataclass
class Parsed:
    headline: str
    quotes: list[str] = field(default_factory=list)
    receipts: list[str] = field(default_factory=list)


def _span(match: re.Match) -> str:
    """A code span's text as CommonMark reads it: one space stripped from each side of padded text."""
    code = match["code"]
    return code[1:-1] if len(code) > 2 and code[0] == code[-1] == " " and code.strip() else code


def _code(value: str) -> str:
    """A bullet value's leading code span, or the whole value."""
    value = value.strip()
    return _span(match) if (match := _SPAN.match(value)) else value


def _cited(headline: str) -> tuple[str, int, int, int, int] | None:
    """The cited path, first and last line, and where the citation sits in the headline. A whole code span comes
    first, so brackets and parentheses in paths such as `app/(auth)/page.tsx:3` survive."""
    for span in _SPAN.finditer(headline):
        if match := _CITED.fullmatch(_span(span)):
            start = int(match["start"])
            return match["path"], start, int(match["end"] or start), span.start(), span.end()
    if match := _LOCATION.search(headline):
        start = int(match["start"])
        return match["path"], start, int(match["end"] or start), match.start(), match.end()
    return None


def _bullet_finding(line: str) -> bool:
    """A top-level bullet that reads as a finding in another format: it cites a location, and its label, if any, is a
    severity rather than a field such as `Evidence:`."""
    bullet = _BULLET.match(line)
    return bool(bullet and _cited(bullet["text"]) and (not _FIELD.match(bullet["text"])
                                                       or _LEADING_SEVERITY.match(bullet["text"])))


def parse(text: str) -> tuple[list[Parsed], bool, int]:
    """Top-level numbered findings, outside fences, until Reviewed or Limits follow them; whether the report says it
    has none and lists nothing else; and how many items are never read as findings: numbered ones after Reviewed or
    Limits, and top-level bullets citing a location. Reviewed or Limits before any finding is skipped.

    A `Quote:` bullet takes its inline code span, or the fenced block right after it as one multi-line quote; a
    bullet left as a placeholder such as `none` cites nothing. A heading or a bullet finding ends the finding above.
    """
    found: list[Parsed] = []
    none = listed = closed = leading = False
    unread = 0
    current: Parsed | None = None
    fence: tuple[str, int, str] | None = None
    quote: list[str] | None = None
    awaiting = False
    for line in (raw.rstrip("\r") for raw in text.split("\n")):
        if fence is not None:
            char, length, indent = fence
            closing = line.strip()
            if closing and set(closing) == {char} and len(closing) >= length:
                if quote is not None and current is not None:
                    current.quotes.append("\n".join(quote).strip("\n"))
                fence = quote = None
            elif quote is not None:
                quote.append(line[len(indent):] if line.startswith(indent) else line.lstrip())
            continue
        if match := _FENCE.match(line):
            fence = (match["fence"][0], len(match["fence"]), match["indent"])
            quote = [] if awaiting and current is not None else None
            awaiting = False
            continue
        if awaiting and not line.strip():
            continue
        awaiting = False
        if closed:
            unread += bool(_ITEM.match(line) or _bullet_finding(line))
            continue
        if _STOP.match(line):
            closed, leading = bool(found or none), not (found or none)
            continue
        if leading and (not line.strip() or line[0] in " \t"):
            continue  # the leading Reviewed or Limits bullet's own lines
        leading = False
        if match := _ITEM.match(line):
            current = Parsed(match["text"])
            found.append(current)
        elif _HEADING.match(line):
            current = None
        elif _bullet_finding(line):
            current, listed, unread = None, True, unread + 1
        elif current is not None and (match := _EVIDENCE.match(line)):
            raw = match["value"].strip()
            value = _code(raw)
            if value and (value.strip(" -\u2014.").lower() in verification.PLACEHOLDERS
                          or not raw.startswith("`") and _PLACEHOLDER.match(raw)):
                continue
            if match["label"].lower() == "receipt":
                current.receipts += [value] if value else []
            elif value:
                current.quotes.append(value)
            else:
                awaiting = True
        elif _NONE.match(line):
            none = True
        elif _LISTED.match(line):
            listed = True  # findings in another format, such as bullets under severity headings
    if fence is not None:
        raise EvidenceError("unparsed-report", "A code fence in the review is never closed, so the findings after it "
                                               "cannot be read.")
    return found, none and not listed, unread


def _inside(root: Path, text: str) -> Path | None:
    """`text` as a path under `root`, links resolved; None when it leaves `root`."""
    path = Path(os.path.normpath(root / text))
    return path if path.is_relative_to(root) and path.resolve().is_relative_to(root) else None


def _text_lines(path: Path) -> list[str] | str:
    """The file's lines as editors number them, or the reason it cannot be read as text."""
    try:
        if not path.is_file():
            return "missing-file"
        if path.stat().st_size > MAX_BYTES:
            return "not-text"
        data = path.read_bytes()
    except OSError:
        return "missing-file"
    if b"\0" in data:
        return "not-text"
    try:
        lines = [line.removesuffix("\r") for line in data.decode("utf-8").split("\n")]
    except UnicodeDecodeError:
        return "not-text"
    return lines[:-1] if lines and lines[-1] == "" else lines


def _squeeze(text: str) -> str:
    return " ".join(text.split())


def _found_at(lines: list[str], quote: str, start: int) -> int | None:
    """The line nearest `start` where the quote's lines occur on consecutive lines, whitespace runs folded. A quote
    copied from a diff, each line marked `+` as added, is also looked for without its markers."""
    squeezed = [_squeeze(line) for line in lines]
    parts = quote.split("\n")
    for wanted in ([parts, [part[1:] for part in parts]] if all(part.startswith("+") for part in parts) else [parts]):
        wanted = [_squeeze(part) for part in wanted]
        if hits := [number for number in range(1, len(lines) - len(wanted) + 2)
                    if all(part in squeezed[number - 1 + offset] for offset, part in enumerate(wanted))]:
            return min(hits, key=lambda number: (abs(number - start), number))
    return None


def _captured_run(planning: Path, target: Path, text: str) -> bool:
    """Whether `text` names a captured run saved in the plan's verification folder."""
    folder = planning / "implementation" / "verification"
    path = Path(os.path.normpath(target / text)).resolve()
    try:
        if (not path.is_relative_to(folder) or path.suffix != ".json" or not path.is_file()
                or path.stat().st_size > MAX_BYTES):
            return False
        run = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return False
    return (isinstance(run, dict) and run.get("version") == 1 and run.get("source") == "captured"
            and verification._argv(run.get("command")) and type(run.get("exit_code")) is int
            and run.get("outcome") in ("passed", "failed", "timed_out"))


def _shown(target: Path, text: str) -> str:
    path = Path(os.path.normpath(target / text))
    return path.relative_to(target).as_posix() if path.is_relative_to(target) else text


def check_finding(planning: Path, target: Path, plan: set[Path], item: Parsed, number: int) -> dict:
    """One parsed finding with its status and the reasons it is unsupported, in REASONS order. `plan` holds the plan's
    own files, which prove nothing."""
    headline = item.headline
    cited = _cited(headline)
    before, after = (headline[:cited[3]], headline[cited[4]:]) if cited else (headline, "")
    rest = after.lstrip(" \t:*_-\u2013\u2014")
    severity = _LEADING_SEVERITY.match(before) or _LEADING_SEVERITY.match(rest)
    reasons: list[str] = []
    lines: list[str] | None = None
    place, start = None, 1
    if cited is None:
        reasons.append("no-location")
    elif (path := _inside(target, cited[0])) is None:
        reasons.append("outside-target")
    else:
        start, end = cited[1], cited[2]
        place = {"path": path.relative_to(target).as_posix(), "start": start, "end": end}
        read = "plan-file" if mutable_inputs.covered(path, plan) else _text_lines(path)
        if isinstance(read, str):
            reasons.append(read)
        else:
            lines = read
            if not 1 <= start <= end <= len(lines):
                reasons.append("line-out-of-range")
    if not item.quotes and not item.receipts:
        reasons.append("no-evidence")
    quotes = []
    for quote in item.quotes:
        found = None
        if len("".join(quote.split())) < MIN_QUOTE:
            reasons.append("quote-too-short")
        elif lines is not None and (found := _found_at(lines, quote, start)) is None:
            reasons.append("quote-not-found")
        quotes.append({"text": verification.redact(quote), "found_at": found})
    if not all(_captured_run(planning, target, receipt) for receipt in item.receipts):
        reasons.append("invalid-receipt")
    reasons = sorted(set(reasons), key=REASONS.index)
    summary = _LEADING_SEVERITY.sub("", rest if re.search(r"\w{3}", rest) else headline, count=1).strip()
    return {"id": f"F{number}", "severity": severity[1].lower() if severity else None,
            "summary": verification.redact(summary)[:300],
            "location": place, "quotes": quotes,
            "receipts": [_shown(target, receipt) for receipt in item.receipts],
            "status": "unsupported" if reasons else "supported", "reasons": reasons, "confirmations": []}


def _summarize(record: dict) -> dict:
    record["fix_loop"] = [item["id"] for item in record["findings"] if item["status"] in FIX_LOOP]
    record["counts"] = {status: sum(item["status"] == status for item in record["findings"]) for status in STATUSES}
    return record


def _location_ok(value) -> bool:
    return value is None or (isinstance(value, dict) and isinstance(value.get("path"), str)
                             and type(value.get("start")) is int and type(value.get("end")) is int)


def _run_ok(run) -> bool:
    return (isinstance(run, dict) and type(run.get("confirmed")) is bool and verification._argv(run.get("command"))
            and (run.get("exit_code") is None or type(run.get("exit_code")) is int)
            and all(isinstance(run.get(key), (str, type(None))) for key in ("outcome", "stdout_tail", "stderr_tail")))


def confirmed(item: dict) -> bool:
    """The latest check decides: a later run that confirms nothing withdraws an earlier confirmation."""
    return bool(item["confirmations"]) and item["confirmations"][-1]["confirmed"]


def _report_ok(value) -> bool:
    """A saved report path: relative, inside the plan's review folder."""
    parts = PurePosixPath(value).parts if isinstance(value, str) and "\\" not in value else ()
    return len(parts) > len(RECORDS) and parts[:len(RECORDS)] == RECORDS and ".." not in parts


def load_record(path: Path) -> dict:
    """A saved findings record; ValueError when it is malformed."""
    record = json.loads(path.read_bytes())
    if not (isinstance(record, dict) and record.get("version") == 1 and record.get("kind") == KIND
            and _report_ok(record.get("report")) and isinstance(record.get("report_sha256"), str)
            and isinstance(record.get("findings"), list)
            and all(isinstance(item, dict) and isinstance(item.get("id"), str)
                    and re.fullmatch(r"F[1-9][0-9]*", item["id"]) is not None and item.get("status") in STATUSES
                    and isinstance(item.get("summary"), str) and item.get("severity") in (*SEVERITIES, None)
                    and _location_ok(item.get("location"))
                    and isinstance(item.get("reasons"), list) and all(why in REASONS for why in item["reasons"])
                    and isinstance(item.get("confirmations"), list) and all(map(_run_ok, item["confirmations"]))
                    for item in record["findings"])):
        raise ValueError(f"Malformed findings record: {path}")
    return record


def _paths(args) -> tuple[Path, Path, Path, Path]:
    """Planning folder, target, report and its record; the report must sit in the review folder receipts ignore."""
    planning = storage.resolve_path(args.planning_dir)
    target = mutable_inputs.target_directory(planning, getattr(args, "target_dir", None))
    report = storage.resolve_path(args.report)
    folder = planning.joinpath(*RECORDS)
    if not report.is_relative_to(folder) or report == folder:
        raise EvidenceError("report-outside-records", f"Save the review under {folder}, which receipts ignore, "
                                                      "and check it there.")
    if report.name.endswith(".findings.json"):
        raise EvidenceError("invalid-report", "That is a findings record; pass the saved review itself.")
    record = report.with_name(f"{report.stem}.findings.json")
    try:
        exists = verification._check_managed_path(planning, report, single_link=True)
        verification._check_managed_path(planning, record, single_link=True)
    except ValueError as exc:
        raise EvidenceError("invalid-report", str(exc)) from None
    if not exists:
        raise EvidenceError("missing-report", f"No review at {report}; save the reviewer's report there verbatim.")
    return planning, target, report, record


def _report(report: Path) -> tuple[str, str]:
    """The review text, from Markdown or a saved provider-review result, and the SHA-256 of the file."""
    raw = report.read_bytes()
    try:
        if len(raw) > MAX_BYTES:
            raise ValueError
        text = raw.decode("utf-8-sig")
    except (UnicodeDecodeError, ValueError):
        raise EvidenceError("invalid-report", f"Save the review as UTF-8 text under {MAX_BYTES} bytes.") from None
    if report.suffix.lower() == ".json":
        try:
            saved = json.loads(text)
        except ValueError:
            saved = None
        if isinstance(saved, dict) and isinstance(saved.get("review"), str):
            if saved.get("success") is not True:
                raise EvidenceError("invalid-report", "That provider review did not succeed, so its findings are no "
                                                      "evidence; rule them disputed as unsupported.")
            text = saved["review"]
    return text, hashlib.sha256(raw).hexdigest()


def _refuse(exc: Exception) -> int:
    return output.print_json({"success": False, **output.error_fields(exc)}, 1)


def check(args) -> int:
    """review-findings check: save which findings cite matching evidence; confirmations survive an unchanged report."""
    try:
        planning, target, report, path = _paths(args)
        with verification._verification_lock(planning):
            text, sha = _report(report)
            items, none, unread = parse(text)
            if not items and not none:
                raise EvidenceError("unparsed-report", "No numbered findings, and no `No findings.` alone: rule its "
                                                       "findings disputed as unsupported, or ask the reviewer for "
                                                       "numbered findings with path:line.")
            try:
                previous = load_record(path) if path.exists() else None
            except ValueError:
                previous = None  # a malformed record is replaced, never trusted
            kept = ({item["id"]: item["confirmations"] for item in previous["findings"]}
                    if previous and previous["report_sha256"] == sha else {})
            plan = mutable_inputs.plan_scope(planning, target)
            findings = [check_finding(planning, target, plan, item, number)
                        for number, item in enumerate(items, start=1)]
            for item in findings:
                item["confirmations"] = kept.get(item["id"], [])
                if confirmed(item):
                    item["status"] = "confirmed"
            record = _summarize({"version": 1, "kind": KIND, "report": report.relative_to(planning).as_posix(),
                                 "report_sha256": sha, "findings": findings})
            storage.write_json(path, record)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return _refuse(exc)
    unsupported = [{"id": item["id"], "reasons": item["reasons"], "summary": item["summary"]}
                   for item in findings if item["status"] == "unsupported"]
    hint = {"next_action": "Rule each unsupported finding disputed as unsupported. Fix one only after review-findings "
                           "confirm runs a check that fails on its own."} if unsupported else {}
    if unread:
        hint["unread_items"] = (f"Not read as findings: {_plural(unread, 'item')} numbered after Reviewed or "
                                "Limits, or bulleted with a location. Number each finding above Reviewed and Limits.")
    return output.print_json({"success": True, "record_path": str(path), "findings": len(findings),
                              "supported": [item["id"] for item in findings if item["status"] == "supported"],
                              "unsupported": unsupported,
                              "confirmed": [item["id"] for item in findings if item["status"] == "confirmed"],
                              "fix_loop": record["fix_loop"], **hint})


def _sources(planning: Path, target: Path) -> dict:
    """Each source file that is not the plan's own, with its observed digest."""
    plan = mutable_inputs.plan_scope(planning, target)
    names = [path.relative_to(target).as_posix() for path in mutable_inputs.source_paths(target)
             if not mutable_inputs.covered(path, plan)]
    return mutable_inputs.code_observations(target, names)


def tail_lines(result: dict) -> list[str]:
    """The last lines the check printed, from its redacted output tails."""
    lines = "\n".join(part for part in (result.get("stdout_tail"), result.get("stderr_tail")) if part).splitlines()
    return [line for line in lines if line.strip()][-TAIL_LINES:]


def confirm(args) -> int:
    """review-findings confirm: run one fresh check; only its own nonzero exit or a timeout confirms the finding."""
    from . import team_workflow

    allowance = None
    try:
        planning, target, report, path = _paths(args)
        argv = args.command_argv[1:]
        if args.command_argv[:1] != ["--"] or not argv or not all(argv):
            raise EvidenceError("missing-command", "Give the check to run after --, as explicit arguments.")
        if not 0 < args.timeout <= 86400:
            raise EvidenceError("invalid-timeout", "Check timeout must be positive and at most 86400 seconds.")
        team = team_workflow.guard(planning, target, None)
        if team is not None and not team["success"]:
            return output.print_json({**team, "team": team}, 1)
        with verification._verification_lock(planning):
            if not path.exists():
                raise EvidenceError("unchecked-report", "Run review-findings check on this report first.")
            try:
                record = load_record(path)
            except ValueError as exc:
                raise EvidenceError("invalid-record", f"{exc}; run review-findings check again.") from None
            if record["report_sha256"] != _report(report)[1]:
                raise EvidenceError("changed-report", "The report changed since its check; run review-findings check "
                                                      "again.")
            finding = next((item for item in record["findings"] if item["id"] == args.finding), None)
            if finding is None:
                known = ", ".join(item["id"] for item in record["findings"]) or "none"
                raise EvidenceError("unknown-finding", f"No finding {args.finding} in this report: {known}.")
            allowance = verification_allowance.Allowance(planning, target, args.allowance_seconds)
            timeout = allowance.reserve(args.timeout)  # at most what the allowance has left
            with allowance.preparation():
                before = _sources(planning, target)
            result = verification._capture(argv, target, timeout)
            reason = None
            try:
                allowance.settle(result)
            except (OSError, ValueError) as exc:
                reason = str(exc)
            if reason is None:
                try:
                    after = _sources(planning, target)
                    if changed := sorted(name for name in before.keys() | after.keys()
                                         if before.get(name) != after.get(name)):
                        more = f" and {len(changed) - 5} more" if len(changed) > 5 else ""
                        reason = (f"The check changed {', '.join(changed[:5])}{more}, so it shows nothing about the "
                                  "reviewed code; restore those files.")
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    reason = f"The sources could not be read after the check, so it shows nothing: {exc}"
            if reason is None and result["outcome"] == "timed_out" and timeout < args.timeout:
                reason = (f"The verification allowance stopped the check after {timeout:g} s, before its --timeout; "
                          "that timeout confirms nothing.")
            if reason is None and (result["exit_code"] in NO_VERDICT
                                   or verification._failure_error({**result, "version": 1}) is not None):
                why = NO_VERDICT.get(result["exit_code"], f"the run {result['outcome'].replace('_', ' ')}")
                reason = (f"Exit code {result['exit_code']}: {why}, which confirms nothing. Only the check's own "
                          "nonzero exit code or its timeout confirms a finding.")
            finding["confirmations"].append({
                **{key: result.get(key) for key in ("command", "exit_code", "outcome", "started_at", "finished_at",
                                                    "seconds", "stdout_tail", "stderr_tail")},
                "timeout": timeout, "confirmed": reason is None, "reason": reason})
            finding["status"] = ("confirmed" if confirmed(finding)
                                 else "unsupported" if finding["reasons"] else "supported")
            storage.write_json(path, _summarize(record))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return output.print_json({"success": False, **output.error_fields(exc),
                                  **(allowance.report() if allowance else {})}, 1)
    name, status = finding["id"], finding["status"]
    if reason is None:
        advice = (f"Check that the output shows the failure {name} names. If the check failed for another reason, "
                  "such as an import or usage error or a missing tool, run the right check: the latest run decides.")
    elif status == "supported":
        advice = f"This run confirms nothing, so {name} stays supported: verify it before fixing it."
    else:
        advice = (f"This run confirms nothing, so {name} stays unsupported and out of the fix loop: run a check that "
                  "fails because of what it names, or rule it disputed as unsupported.")
    payload = {"success": reason is None, "record_path": str(path), "finding": name, "status": status,
               "outcome": result["outcome"], "exit_code": result["exit_code"], "output_tail": tail_lines(result),
               "fix_loop": record["fix_loop"], **allowance.report(), "next_action": advice}
    if reason is not None:
        payload.update(error_code="not-confirmed", error=reason)
    return output.print_json(payload, 0 if reason is None else 1)
