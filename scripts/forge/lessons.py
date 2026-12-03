"""Check the learning loop's lessons file, `.forge/lessons.md` in the target."""

from __future__ import annotations

import codecs
import os
import re
from pathlib import Path
from typing import Any

from . import markdown as _markdown

PATH = ".forge/lessons.md"
# Plan research reads the file each run, so it stays small: retire or merge entries before adding.
MAX_ENTRIES = 30
MAX_BYTES = 12_000
FIELDS = ("applies_when", "retire_when")


def check(target_dir: Path) -> dict[str, Any] | None:
    """Report each entry missing a field and each exceeded cap; None when the target keeps no lessons file."""
    path = target_dir / PATH
    if not os.path.lexists(path):
        return None
    report: dict[str, Any] = {"path": PATH, "entries": 0, "bytes": 0}
    # A folder would hide the gate, and a link could read outside the target.
    if path.is_symlink() or not path.is_file():
        return {**report, "problems": [f"{PATH} is not a regular file."], "success": False}
    try:
        data = path.read_bytes()
    except OSError as error:
        return {**report, "problems": [f"{PATH} cannot be read: {error.strerror or error}."], "success": False}
    # Count the bytes every checkout shares: no byte order mark, LF line endings.
    data = data.removeprefix(codecs.BOM_UTF8).replace(b"\r\n", b"\n")
    problems = []
    if len(data) > MAX_BYTES:
        problems.append(f"{PATH} has {len(data)} bytes; the cap is {MAX_BYTES}. Retire or merge entries.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = ""
        problems.append(f"{PATH} is not UTF-8 text.")
    # Fenced examples hold neither entries nor fields; an unclosed fence would hide every later entry.
    blocks, _ = _markdown.split_markdown_fences_with_closure(text)
    if not all(closed for *_, closed in blocks):
        problems.append(f"{PATH} has an unclosed code fence.")
    entries = _markdown.markdown_h2_sections(text)
    if len(entries) > MAX_ENTRIES:
        problems.append(f"{PATH} has {len(entries)} entries; the cap is {MAX_ENTRIES}. Retire or merge entries.")
    for title, body in entries:
        lines = _markdown.split_markdown_fences(body)[1]
        problems.extend(f"Lesson '{title}' lacks {field}." for field in FIELDS
                        if not any(re.match(rf"{field}:[ \t]*\S", line) for line in lines))
    return {**report, "entries": len(entries), "bytes": len(data), "problems": problems, "success": not problems}
