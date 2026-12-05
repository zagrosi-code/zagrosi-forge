"""Forge markdown."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, TypeGuard
import json
import re
import shlex

from . import policy as _policy

# Words that stand in for a value without giving one.
PLACEHOLDERS = frozenset({"", "none", "n/a", "tbd", "todo", "pending"})


def substantive(value: Any) -> TypeGuard[str]:
    """A string that says something: neither blank nor a placeholder such as TBD."""
    return isinstance(value, str) and value.strip().lower() not in PLACEHOLDERS


def word_count(text: str) -> int:
    return len(re.findall(r"\b\w+\b", text))


def word_budgets(depth: str) -> dict[str, int]:
    return _policy.WORD_BUDGETS.get(depth, _policy.WORD_BUDGETS["standard"])


def is_lean_depth(depth: str | None) -> bool:
    return depth in {"lean", "fast"}


def contains_any(text: str, terms: list[str]) -> bool:
    haystack = text.lower()
    return any(term.lower() in haystack for term in terms)


def is_test_path(text: str) -> bool:
    filename = text.rsplit("/", 1)[-1]
    if filename.lower().endswith(
        (".stories.js", ".stories.jsx", ".stories.mjs", ".stories.ts", ".stories.tsx")
    ):
        return True
    test_tokens = {"test", "tests", "spec", "specs"}
    if any(
        test_tokens.intersection(re.split(r"[._-]+", component.lower()))
        for component in text.split("/")
    ):
        return True
    stem = filename.rsplit(".", 1)[0]
    return stem.lower() == "conftest" or bool(
        re.search(r"^(?:Test|Spec)[A-Z0-9]|(?:Test|Tests|Spec|Specs)$", stem)
    )


def requirement_ids(text: str) -> list[str]:
    return sorted(set(_policy.REQ_ID_RE.findall(text)))


def meta_block(text: str) -> str | None:
    """The plan metadata block; the current name wins over the Forge-era one (DEC-003)."""
    return next((raw for start, end in _policy.META_BLOCKS if (raw := extract_block(text, start, end)) is not None), None)


_META_STARTS = tuple(start for start, _ in (*_policy.META_BLOCKS, _policy.LEGACY_META_BLOCK))
_META_OPENER = re.compile(r"<!--\s*(?:" + "|".join(_META_STARTS) + r")\b")


def has_meta_marker(text: str) -> bool:
    return any(start in text for start in _META_STARTS)


def opens_meta_block(line: str) -> bool:
    """A line opening any family's metadata comment (DEC-003)."""
    return _META_OPENER.match(line) is not None


def parse_forge_meta(text: str) -> tuple[dict[str, Any] | None, list[str]]:
    raw = meta_block(text)
    if raw is None:
        raw = extract_block(text, *_policy.LEGACY_META_BLOCK)
    marker = _policy.META_BLOCKS[0][0]
    if raw is None:
        return None, [f"Missing {marker} block"]
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, [f"Invalid {marker} JSON: {exc}"]
    if not isinstance(payload, dict):
        return None, [f"{marker} must contain a JSON object"]
    return payload, []


def parse_deep_meta(text: str) -> tuple[dict[str, Any] | None, list[str]]:
    return parse_forge_meta(text)


def normalize_repeated(values: list[str] | None) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        item = str(value).strip()
        if not item or item in seen:
            continue
        seen.add(item)
        normalized.append(item)
    return normalized


def extract_block(text: str, start: str, end: str) -> str | None:
    pattern = re.compile(rf"<!--\s*{re.escape(start)}\s*\n(.*?)\n{re.escape(end)}\s*-->", re.S)
    match = pattern.search(text)
    if not match:
        return None
    return match.group(1).strip()


def parse_numbered_manifest(text: str, block: str, item_re: re.Pattern[str], prefix: str = "") -> tuple[list[str], list[str]]:
    raw = extract_block(text, block, "END_MANIFEST")
    if raw is None:
        return [], [f"Missing {block} block"]

    items: list[str] = []
    errors: list[str] = []
    for line_no, raw_line in enumerate(raw.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if not item_re.match(line):
            errors.append(f"Line {line_no}: invalid item {line!r}")
            continue
        items.append(line)

    expected = 1
    for item in items:
        number_part = item.removeprefix(prefix).split("-", 1)[0]
        actual = int(number_part)
        if actual != expected:
            errors.append(f"Expected {expected:02d}, got {actual:02d} in {item}")
        expected += 1

    if not items and not errors:
        errors.append(f"{block} block is empty")
    return items, errors


def parse_project_config(text: str) -> tuple[dict[str, str], list[str]]:
    raw = extract_block(text, "PROJECT_CONFIG", "END_PROJECT_CONFIG")
    if raw is None:
        return {}, ["Missing PROJECT_CONFIG block"]

    config: dict[str, str] = {}
    errors: list[str] = []
    for line_no, raw_line in enumerate(raw.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if not _policy.CONFIG_RE.match(line):
            errors.append(f"Line {line_no}: invalid config entry {line!r}")
            continue
        key, value = line.split(":", 1)
        config[key.strip()] = value.strip()

    for key in ("runtime", "test_command"):
        if key not in config:
            errors.append(f"PROJECT_CONFIG missing required field: {key}")
    return config, errors


# CommonMark's line endings: a lone carriage return ends a line too.
LINE_ENDING = re.compile(r"\r\n|\r|\n")
LIST_MARKER = re.compile(r" *(?:[-+*]|\d{1,9}[.)])(?= |$)")
QUOTE_MARKER = re.compile(r" {0,3}> ?")
# Three or more of one of `*`, `-` and `_`, with only spaces or tabs between, make a thematic break before they make
# list markers; a line of `=`s or `-`s alone under a paragraph's text underlines a setext heading before either.
THEMATIC_BREAK = re.compile(r" {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*")
SETEXT_UNDERLINE = re.compile(r" {0,3}(?:=+|-+)[ \t]*")


def markdown_fence_opening(line: str) -> tuple[str, int, str] | None:
    match = re.fullmatch(r" {0,3}(`{3,}|~{3,})([^\r\n]*)", line.rstrip("\r\n"))
    # CommonMark: a backtick fence's info string has no backticks, so "```x```" is inline code.
    if not match or match.group(1)[0] == "`" and "`" in match.group(2):
        return None
    marker = match.group(1)
    info = match.group(2).strip()
    language = info.split(maxsplit=1)[0].casefold() if info else ""
    return marker[0], len(marker), language


def markdown_fence_closes(line: str, marker: str, minimum: int) -> bool:
    return bool(re.fullmatch(rf" {{0,3}}{re.escape(marker)}{{{minimum},}}[ \t]*", line.rstrip("\r\n")))


ATX_HEADING = re.compile(r" {0,3}(#{1,6})(?:[ \t](.*))?")


def atx_heading(line: str) -> tuple[int, str] | None:
    """A heading's level and title as CommonMark reads it: up to three spaces, one to six `#`s, then a space, a tab or
    the line's end, so four spaces make indented code. The title drops a closing run of `#`s that follows a space or
    a tab. None for any other line."""
    match = ATX_HEADING.fullmatch(line.rstrip("\r\n"))
    if not match:
        return None
    title = (match[2] or "").strip(" \t")
    opened = title.rstrip("#")
    if not opened or opened[-1] in " \t":
        title = opened.rstrip(" \t")
    return len(match[1]), title


def markdown_visible_lines(text: str) -> tuple[list[str], list[tuple[str, int]]]:
    """`text`'s lines with HTML comments, fenced code and indented code blanked, so neither disabled text nor an
    example forms or joins structure, and each comment or fence that never closes, as `_markdown_layout` reads
    them."""
    removed, code_lines, unclosed = _markdown_layout(text)
    lines = LINE_ENDING.split(_blank_spans(text, removed))
    return ["" if index in code_lines else line for index, line in enumerate(lines)], unclosed


def markdown_h2_sections(text: str) -> list[tuple[str, str]]:
    lines = text.splitlines(keepends=True)
    headings: list[tuple[int, str]] = []
    active_fence: tuple[str, int] | None = None
    for index, line in enumerate(lines):
        if active_fence:
            if markdown_fence_closes(line, *active_fence):
                active_fence = None
            continue
        opening = markdown_fence_opening(line)
        if opening:
            active_fence = opening[:2]
            continue
        heading = atx_heading(line)
        if heading and heading[0] == 2:
            headings.append((index, heading[1]))

    sections: list[tuple[str, str]] = []
    for index, (line_number, title) in enumerate(headings):
        end = headings[index + 1][0] if index + 1 < len(headings) else len(lines)
        sections.append((title, "".join(lines[line_number + 1 : end])))
    return sections


def largest_part(text: str) -> tuple[str, int] | None:
    """Name the largest of two or more parts: the first heading level used twice, else paragraphs."""
    lines = text.splitlines(keepends=True)
    starts: dict[str, list[int]] = {"##": [], "###": [], "": []}
    fence: tuple[str, int] | None = None
    comment = False
    blank = True
    for index, line in enumerate(lines):
        if fence:
            fence = None if markdown_fence_closes(line, *fence) else fence
            continue
        if comment:
            comment, blank = "-->" not in line, True
            continue
        opens_comment = line.lstrip().startswith("<!--")
        if line.strip() and (blank or opens_comment):
            starts[""].append(index)
        if opens_comment:
            # A comment block, such as PROJECT_CONFIG, is a paragraph of its own, even without blank lines around it.
            comment, blank = "-->" not in line.lstrip()[4:], True
            continue
        blank = not line.strip()
        if opening := markdown_fence_opening(line):
            fence = opening[:2]
        elif (heading := atx_heading(line)) and heading[0] in (2, 3):
            starts["#" * heading[0]].append(index)
    # A heading level splits the text only when it repeats; a lone `##` over several `###` would name nearly all of it.
    headings = next((level for level in (starts["##"], starts["###"]) if len(level) > 1), [])
    marks = headings or starts[""]
    parts = [(f"the text before `{lines[marks[0]].strip()}`", word_count("".join(lines[:marks[0]])))] if headings else []
    for start, end in zip(marks, [*marks[1:], len(lines)]):
        first = lines[start].strip()
        if not headings and len(first) > 40:
            first = first[:40].rsplit(" ", 1)[0].rstrip(" .,;:") + "..."
        name = f"`{first}`" if headings else f'the paragraph starting "{first}"'
        parts.append((name, word_count("".join(lines[start:end]))))
    parts = [part for part in parts if part[1]]
    return max(parts, key=lambda part: part[1]) if len(parts) > 1 else None


def split_markdown_fences_with_closure(
    text: str,
) -> tuple[list[tuple[str, list[str], bool]], list[str]]:
    blocks: list[tuple[str, list[str], bool]] = []
    plain_lines: list[str] = []
    active_fence: tuple[str, int, str] | None = None
    block_lines: list[str] = []
    for line in text.splitlines():
        if active_fence:
            marker, minimum, language = active_fence
            if markdown_fence_closes(line, marker, minimum):
                blocks.append((language, block_lines, True))
                active_fence = None
                block_lines = []
            else:
                block_lines.append(line)
            continue
        opening = markdown_fence_opening(line)
        if opening:
            active_fence = opening
        else:
            plain_lines.append(line)
    if active_fence:
        blocks.append((active_fence[2], block_lines, False))
    return blocks, plain_lines


def split_markdown_fences(text: str) -> tuple[list[tuple[str, list[str]]], list[str]]:
    blocks, plain_lines = split_markdown_fences_with_closure(text)
    return [(language, lines) for language, lines, _ in blocks], plain_lines


def passing_review(text: str, *, allow_legacy: bool = False) -> bool:
    """Validate current verdicts; fenced examples cannot supply review evidence."""
    blocks, lines = split_markdown_fences_with_closure(text)
    if any(not closed for _, _, closed in blocks):
        return False
    fields: dict[str, list[str]] = {"verdict": [], "reviewed": []}
    body: list[str] = []
    legacy_verdicts: list[str] = []
    normalized: list[str] = []
    for raw in lines:
        line = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", raw).strip().replace("**", "")
        normalized.append(line)
        match = re.match(r"(?i)^(verdict|reviewed):\s*(.*)$", line)
        if match:
            fields[match[1].lower()].append(match[2].strip())
        elif line and not atx_heading(line):
            body.append(line)
            if re.match(r"(?i)^(?:pass|fixed|blocked|fail|failed|pending|unresolved)[ \t]*[:—-]", line):
                legacy_verdicts.append(line)
    verdicts = fields["verdict"] + legacy_verdicts
    if verdicts and not all(
        re.match(r"(?i)^(?:pass|fixed)\b", verdict)
        and not re.search(r"(?i)(?:^|[/|,;:—(\[]|\s-\s|\b(?:and|or)\b)\s*(?:blocked|fail(?:ed)?|pending|unresolved)\b", verdict)
        for verdict in verdicts
    ):
        return False
    reviewed = fields["reviewed"]
    substantive_scope = bool(reviewed) and all(
        value.strip("`*. ").lower() not in PLACEHOLDERS
        for value in reviewed
    )
    if not allow_legacy:
        return bool(fields["verdict"] and substantive_scope)
    legacy_pass = re.search(
        r"(?im)^(?:pass:[ \t]*)?no (?:blocking|material) findings(?:[.!]|\s*$)", "\n".join(normalized),
    )
    if reviewed:
        return bool((verdicts or legacy_pass) and substantive_scope)
    return bool(legacy_pass or verdicts and body)


def markdown_headings(text: str) -> list[str]:
    return [heading[1] for line in text.splitlines() if (heading := atx_heading(line))]


def test_names(text: str) -> list[str]:
    found: set[str] = set()
    for pattern in (
        r"\btest_[A-Za-z0-9_]+\b(?!\.)",
        r"\bTest[A-Z][A-Za-z0-9_]*\b",
        r"`([a-z][a-z0-9_]*_[a-z0-9_]+)`",
        r"\bit\([\"']([^\"']+)[\"']\)",
        r"\bdescribe\([\"']([^\"']+)[\"']\)",
    ):
        for match in re.finditer(pattern, text):
            found.add(match.group(1) if match.groups() else match.group(0))
    return sorted(found)


LINE_BREAK = re.compile(r"[\r\n]")


def code_span_end(text: str, run: str, position: int, next_line: int, containers: Sequence[int] = ()) -> int | None:
    """Where the code span opened by the backtick `run` closes, searching from `position`, or None.

    The span stays in its paragraph: a later line from `next_line` through the closing run's whole line that
    `_ends_span` finds inside the open `containers` ends it first; a line that only starts with backticks, like
    "```x```", does not.
    """
    close = re.compile(rf"(?<!`){run}(?!`)").search(text, position)
    if not close:
        return None
    if close.start() < next_line:  # closes on the opener's own line, so no later line can end the paragraph
        return close.end()
    line_end = LINE_BREAK.search(text, close.end())
    rows = text[next_line:line_end.start() if line_end else len(text)].splitlines()
    return None if any(_ends_span(row.expandtabs(4), containers) for row in rows) else close.end()


def line_indent(line: str) -> int:
    """The columns of space that start `line`, with tabs reaching stops four columns apart."""
    expanded = line.expandtabs(4)
    return len(expanded) - len(expanded.lstrip(" "))


def list_item_content(expanded: str) -> int | None:
    """The content column of the list item whose marker starts the tab-expanded `expanded`, or None, as for a
    thematic break such as `* * *`: one to four spaces after the marker lead to the content; otherwise, or when
    nothing follows it, one column past the marker."""
    if THEMATIC_BREAK.fullmatch(expanded) or not (marker := LIST_MARKER.match(expanded)):
        return None
    rest = expanded[marker.end():]
    gap = len(rest) - len(rest.lstrip(" "))
    return marker.end() + (gap if gap <= 4 and rest.strip() else 1)


# Containers are listed outermost first: 0 stands for a block quote, and a list item for the columns its content
# starts past the text of the container around it.
def _continued(expanded: str, containers: Sequence[int]) -> tuple[int, str]:
    """How many of the open `containers` the tab-expanded line `expanded` continues, and its text inside them. A block
    quote continues at its marker, which the text loses with one optional space after it; a list item continues at a
    blank line or one indented as far as its content, which the text loses."""
    for depth, width in enumerate(containers):
        if not width:
            if not (marker := QUOTE_MARKER.match(expanded)):
                return depth, expanded
            expanded = expanded[marker.end():]
        elif expanded.strip() and line_indent(expanded) < width:
            return depth, expanded
        else:
            expanded = expanded[width:]
    return len(containers), expanded


def opened_containers(content: str) -> tuple[list[int], str]:
    """The containers whose markers start the tab-expanded `content`, outermost first, and its text inside them: a
    block quote's marker, or a list item's indented less than four columns."""
    opened: list[int] = []
    while True:
        if marker := QUOTE_MARKER.match(content):
            opened.append(0)
            content = content[marker.end():]
        elif line_indent(content) < 4 and (column := list_item_content(content)) is not None:
            opened.append(column)
            content = content[column:]
        else:
            return opened, content


def _starts_block(content: str) -> bool:
    """Whether the text `content` starts a block, which ends a paragraph instead of continuing it lazily."""
    return not content.strip() or line_indent(content) < 4 and bool(
        opened_containers(content)[0] or THEMATIC_BREAK.fullmatch(content) or markdown_fence_opening(content)
        or atx_heading(content) or content.lstrip(" ").startswith("<!--"))


def _starts_code(text: str, opened: Sequence[int], last: str) -> bool:
    """Whether `text`, left inside its containers, is indented code: four columns in anywhere but inside a paragraph,
    which `last` names as "text", even on the line whose markers `opened` its quote or item."""
    return (bool(opened) or last != "text") and line_indent(text) >= 4


def _ends_span(expanded: str, containers: Sequence[int]) -> bool:
    """Whether the tab-expanded line `expanded`, read inside the open `containers`, ends the paragraph a code span
    sits in: a blank line, a fence opener, a heading or a thematic break does, and so does a setext underline inside
    all of them, which makes the paragraph a heading."""
    depth, content = _continued(expanded, containers)
    return not content.strip() or bool(
        markdown_fence_opening(content) or atx_heading(content) or THEMATIC_BREAK.fullmatch(content)
        or depth == len(containers) and SETEXT_UNDERLINE.fullmatch(content))


def _markdown_layout(text: str) -> tuple[list[tuple[int, int]], set[int], list[tuple[str, int]]]:
    """Read `text` line by line as Markdown lays out its blocks: the spans of its HTML comments, the indexes of its
    fenced and indented code lines, and each comment or fence that never closes, which runs to the end as Markdown
    renders it, by kind and the index of its opening line.

    Each line is read once inside the block quotes and list items it continues or opens, and every block is found in
    the text left inside them: a blank line, a fence, indented code, a heading, a thematic break or a paragraph's
    text, where a setext underline comes before a thematic break and a thematic break before a list marker. Only a
    paragraph continues lazily on a line outside its containers; any other such line ends them, and a fence in them
    with them. A fence opens only at a line that starts outside comments and code spans, and closes only at a line
    of its own character, at least as long, with nothing after it. Indented code starts four columns in anywhere but
    inside a paragraph, even at a container's marker. Nothing in code, or after an odd run of backslashes, opens a
    comment or a code span, and a line that opens with a comment is measured for indented code without it."""
    removed: list[tuple[int, int]] = []
    code_lines: set[int] = set()
    unclosed: list[tuple[str, int]] = []
    containers: list[int] = []  # the open block quotes and list items
    fence, fenced, opened = None, 0, 0  # the open fence, how many containers hold it, and the line it opened at
    last = "blank"  # what the line before held inside its containers: blank, code, fence, heading, break or text
    start = skip = 0  # `skip`: where the comment or code span the scan is in ends
    for index, line in enumerate(LINE_ENDING.split(text)):
        end = start + len(line)
        following = ending.end() if (ending := LINE_ENDING.match(text, end)) else end
        expanded = line.expandtabs(4)
        depth, content = _continued(expanded, containers)
        if fence and depth < fenced:
            fence = None  # the line leaves a container the fence sits in, which ends both
        new: list[int] = []
        kind = "text"
        if fence:
            kind = "fence"
            if markdown_fence_closes(content, *fence):
                fence = None
        elif skip <= start and not (depth < len(containers) and last == "text" and not _starts_block(content)):
            # The line starts outside comments and code spans and continues no paragraph lazily, so it closes the
            # containers it leaves and opens those its markers start, unless it underlines the paragraph above.
            if depth == len(containers) and last == "text" and SETEXT_UNDERLINE.fullmatch(content):
                kind = "heading"
            else:
                new, content = opened_containers(content)
                containers = [*containers[:depth], *new]
                if not content.strip():
                    kind = "blank"
                elif _starts_code(content, new, last):
                    kind = "code"
                elif opening := markdown_fence_opening(content):
                    fence, fenced, opened, kind = opening[:2], len(containers), index, "fence"
                elif THEMATIC_BREAK.fullmatch(content):
                    kind = "break"
        visible = line
        if kind == "text":
            for token in re.finditer(r"<!--|`+", line):
                position = start + token.start()
                if position < skip:
                    continue
                escape_start = position
                while escape_start and text[escape_start - 1] == "\\":
                    escape_start -= 1
                if (position - escape_start) % 2:
                    continue
                if token[0] == "<!--":
                    close = text.find("-->", position + 4)
                    if close < 0:
                        unclosed.append(("comment", index))
                    skip = len(text) if close < 0 else close + 3
                    removed.append((position, skip))
                elif (close := code_span_end(text, token[0], start + token.end(), following, containers)) is not None:
                    skip = close
            overlapping = []
            for low, high in reversed(removed):
                if high <= start:
                    break
                overlapping.insert(0, (max(low, start) - start, min(high, end) - start))
            visible = _blank_spans(line, overlapping)
            inside = visible.expandtabs(4)[len(expanded) - len(content):]
            if not inside.strip():
                kind = "blank"
            elif _starts_code(inside, new, last):
                kind = "code"
            elif atx_heading(inside):
                kind = "heading"
        if kind in ("code", "fence"):
            code_lines.add(index)
        last = kind
        start = following
    if fence:
        unclosed.append(("fence", opened))
    return removed, code_lines, unclosed


def _blank_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """`text` with every character but line endings in the ordered, disjoint `spans` made a space."""
    parts = []
    previous = 0
    for start, end in spans:
        parts.extend((text[previous:start], re.sub(r"[^\r\n]", " ", text[start:end])))
        previous = end
    return "".join(parts) + text[previous:]


def visible_markdown(text: str) -> str:
    """Remove HTML comments without treating code or escaped openers as comments."""
    return _blank_spans(text, _markdown_layout(text)[0]) if "<!--" in text else text


ENV_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=.*")


def program_name(word: str) -> str:
    """A command word's program without directory or Windows suffix; every Python version reads as python."""
    name = re.sub(r"\.(?:exe|cmd|bat)$", "", word.replace("\\", "/").rsplit("/", 1)[-1], flags=re.I)
    return "python" if re.fullmatch(r"python(?:\d+(?:\.\d+)*t?)?", name) else name


def is_test_command(command: str) -> bool:
    """Recognize runner invocations without executing shell input."""
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    while words:
        executable, *words = words
        if ENV_ASSIGNMENT.fullmatch(executable):
            continue
        name = program_name(executable)
        if name in {"env", "npx"}:
            continue
        if name in {"uv", "poetry", "pipenv", "hatch"} and words[:1] == ["run"]:
            words = words[1:]
            while name == "uv" and words and (words[0] == "--with" or words[0].startswith("--with=")):
                option, *words = words
                if option == "--with":
                    if not words or not words[0] or words[0].startswith("-"):
                        return False
                    words = words[1:]
                elif not option.removeprefix("--with="):
                    return False
            continue
        if name == "python":
            while words and words[0] != "-m":
                option, *words = words
                if option in {"-W", "-X"} and words:
                    words = words[1:]
                elif not re.fullmatch(r"-(?:[BEIOPqsSuvx]+|W.+|X.+)", option):
                    return False
            if words[:1] != ["-m"]:
                return False
            return len(words) > 1 and words[1] in {"pytest", "unittest"}
        if name in {"pytest", "unittest", "vitest", "jest", "ctest", "rspec"}:
            return True
        if name == "node":
            return words[:1] == ["--test"]
        if name in {"go", "cargo", "dotnet", "swift", "mix", "mvn", "gradle", "gradlew", "npm", "pnpm", "yarn", "bun", "make"}:
            if words[:1] == ["run"]:
                words = words[1:]
            return bool(words and re.match(r"test\b", words[0]))
        return False
    return False


VERIFICATION_LABELS = {"case", "expected", "command", "verification_mode", "inspection", "test_rationale"}
LABEL_ALIASES = {"test_case": "case", "behavior": "case", "test_command": "command"}
CASE_HELP = ("Each `Case:`, `Test case:` or `Behavior:` line starts a case, which needs its own `Expected:` and "
             "`Command:` lines; another case's lines do not count, but a `Command:` line before the first case, or a "
             "test command in backticks on an unlabeled line or in a fence tagged with its shell, such as `bash`, "
             "covers every case. For example, on three lines: "
             "`Behavior: test_trim_edges trims edges.` / `Expected: 'Ada'.` / "
             "`Command: uv run pytest tests/test_labels.py`.")
INSPECTION_SCOPE_RE = re.compile(r"\b(?:docs?|documentation|cosmetic|formatting)[ -]only\b", re.IGNORECASE)


def _case_name(raw: str) -> str:
    named = re.search(r"`([^`]+)`", raw)
    return f"`{named.group(1) if named else ' '.join(raw.split()[:6])}`"


def _label_name(label: str) -> str:
    return re.sub(r"\s+", "_", label.lower())


def _repeat_gap(record: dict, key: str, label: str, heading: str) -> str:
    """A field given a second, different value: name both labels and, for a case, the case, the label that started
    it and where the repeat sits."""
    earlier, in_case = record["labels"][key], "name" in record
    if _label_name(earlier) == _label_name(label):
        opening = f"`{label}:` appears twice" + (" in one case" if in_case else "") + " with different values"
    else:
        alias = label if _label_name(label) in LABEL_ALIASES else earlier
        opening = (f"`{alias}:` counts as `{LABEL_ALIASES[_label_name(alias)].capitalize()}:`, so `{earlier}:` and "
                   f"`{label}:` give {'one case' if in_case else 'the text'} two different values")
    if not in_case:
        return f"{opening}; keep one."
    started = f"started by its `{record['label']}:` line"
    if record["repeated"]:
        return (f"{opening}. A `{record['repeated']}:` line with the same text as case {record['name']} continues that "
                "case instead of starting another; give each case its own text.")
    if heading == record["heading"]:
        return (f"{opening}. Both belong to case {record['name']}, {started}: start the next case with its own `Case:` "
                "or `Behavior:` line, or keep one value.")
    return (f"{opening}. The later `{label}:` under `{heading}` still belongs to case {record['name']}, {started}"
            + (f" under `{record['heading']}`" if record["heading"] else "") + ": `Expected:` and `Command:` lines "
            f"count for the case above them, even under a later heading. If `{heading}` starts a case, give it its own "
            "`Case:` or `Behavior:` line; otherwise keep one value, or reword that line without its label.")


def verification_gaps(text: str) -> list[str]:
    """Explain what keeps visible text from a regression or inspection contract; empty when it has one."""
    blocks, plain_lines = split_markdown_fences_with_closure(visible_markdown(text))
    if any(not closed for _, _, closed in blocks):
        return ["Close every Markdown code fence."]
    outside: dict = {"values": {}, "labels": {}}  # Lines outside any case; records keep each value's label.
    cases: list[dict] = []
    body = []
    unread = []
    heading = ""
    for line in plain_lines:
        line = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line).replace("**", "")
        if atx_heading(line):
            heading = line.strip()
        match = re.fullmatch(r"\s*([\w ]+):[ \t]*(.*)", line)
        if not match:
            body.append(line)
            continue
        label, raw = match.group(1).strip(), match.group(2)
        key = LABEL_ALIASES.get(_label_name(label), _label_name(label))
        if key not in VERIFICATION_LABELS:
            if key.startswith("expected"):
                unread.append(label)
            body.append(line)
            continue
        value = raw.strip().strip("`* ")
        if key == "case":
            if cases and cases[-1]["values"].get("case") == value:
                cases[-1]["repeated"] = label  # The same text continues the case above.
            else:
                cases.append({"name": _case_name(raw), "label": label, "heading": heading, "repeated": None,
                              "values": {}, "labels": {}})
        record = cases[-1] if cases and key in {"case", "expected", "command"} else outside
        if value.lower().rstrip(".") in PLACEHOLDERS:
            return [f"`{label}:` has no actual value."]
        if key in record["values"] and record["values"][key] != value:
            return [_repeat_gap(record, key, label, heading)]
        record["values"][key] = value
        record["labels"].setdefault(key, label)
    fields = outside["values"]
    mode = fields.get("verification_mode", "")
    if mode.lower() == "inspection":
        gaps = []
        if not INSPECTION_SCOPE_RE.search(fields.get("test_rationale", "")):
            gaps.append("`verification_mode: inspection` covers the whole section; give a docs-only, documentation-only, "
                        "cosmetic-only or formatting-only `test_rationale:`, or move tested requirements to another section.")
        if not fields.get("inspection"):
            gaps.append("Add an `Inspection:` line naming the actual check.")
        if not fields.get("expected"):
            gaps.append("In inspection mode put `Expected:` before the first `Case:` or `Behavior:` line, or move "
                        "tested cases to another section." if cases else "Add an `Expected:` line with the observable result.")
        return gaps
    if mode.lower() not in {"", "test", "automated"}:
        return [f"Unknown `verification_mode: {mode}`; use test or inspection."]
    plain = "\n".join(body)
    code = "\n".join("\n".join(lines) for language, lines, _ in blocks if language not in {"", "text", "txt", "plain", "plaintext", "markdown", "md"})
    commands = re.findall(r"`([^`\n]+)`", plain) + code.splitlines() + re.findall(r"(?im)^\s*run\s+(.+)$", plain)
    command = fields.get("command") or any(is_test_command(item) for item in commands)
    if cases:
        hints = [f"`{unread[0]}:` is not read; use `Expected:`"] if unread else []
        if fields.get("expected"):
            hints.append("an `Expected:` above the first case counts only in inspection mode")
        hint = f" ({'; '.join(hints)})" if hints else ""
        gaps = []
        for case in cases:
            started = f"; its `{case['label']}:` line starts that case."
            if not case["values"].get("expected"):
                gaps.append(f"Case {case['name']} has no `Expected:` line{hint}{started}")
            if not (case["values"].get("command") or command):
                gaps.append(f"Case {case['name']} has no `Command:` line of its own, and no command covers every "
                            f"case{started}")
        if gaps:
            gaps[0] += " " + CASE_HELP
        return gaps
    case = re.search(
        r"\b(?:test_[A-Za-z0-9_]+|Test[A-Z][A-Za-z0-9_]*)\b(?![.:])|"
        r"\b(?:it|test)\(\s*[\"'][^\"']+[\"']|"
        r"`[a-z][a-z0-9_]*_[a-z0-9_]+`\s+(?:expects|verifies|asserts)\b|"
        r"(?i:write\s+(?:red|failing)\b[^\n]*|(?:test\s+)?cases?\s*:)\s*`[a-z][a-z0-9_]*_[a-z0-9_]+`",
        plain + "\n" + code,
    )
    gaps = []
    if not case:
        gaps.append("Name a test case: a `Case:` or `Behavior:` line, or a `test_*` name.")
    if not command:
        gaps.append("Give the test command on a `Command:` line, in backticks on a line with no label, or in a fence "
                    "tagged with its shell.")
    return gaps


def verification_hint(text: str) -> str | None:
    """The first verification gaps as one recommendation."""
    return "; ".join(verification_gaps(text)[:3]) or None


def has_verification(text: str) -> bool:
    """Read visible regression/inspection contracts once for every quality gate."""
    return not verification_gaps(text)


def section_owned_test_names(text: str) -> list[str]:
    """Return concrete test cases, excluding identifiers inferred from paths."""
    found: set[str] = set(re.findall(r"\btest_[A-Za-z0-9_]+\b(?!\.)", text))
    for pattern in (r"\bit\([\"']([^\"']+)[\"']\)", r"\bdescribe\([\"']([^\"']+)[\"']\)"):
        found.update(re.findall(pattern, text))
    referenced_test_modules = {
        Path(path).stem
        for path in re.findall(r"\b(?:tests|terraform)/[A-Za-z0-9_./-]+\.py\b", text)
    }
    return sorted(found - referenced_test_modules)


def markdown_tables(text: str) -> list[list[list[str]]]:
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells):
                continue
            current.append(cells)
        else:
            if current:
                tables.append(current)
                current = []
    if current:
        tables.append(current)
    return tables


def table_has_columns(tables: list[list[list[str]]], required: list[str]) -> bool:
    required_lower = [item.lower() for item in required]
    for table in tables:
        if not table:
            continue
        header = [cell.lower() for cell in table[0]]
        if all(item in header for item in required_lower):
            return True
    return False
