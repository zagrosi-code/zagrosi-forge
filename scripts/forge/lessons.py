"""Check the learning loop's lessons file, `.forge/lessons.md` in the target."""

from __future__ import annotations

import codecs
import re
from pathlib import Path
from typing import Any

PATH = ".forge/lessons.md"
# Plan research reads the file each run, so it stays small: retire or merge entries before adding.
MAX_ENTRIES = 30
MAX_BYTES = 12_000
FIELDS = ("applies_when", "retire_when")


def check(target_dir: Path) -> dict[str, Any] | None:
    """Report each entry missing a field and each exceeded cap; None when the target keeps no lessons file."""
    path = target_dir / PATH
    if not path.is_file():
        return None
    report: dict[str, Any] = {"path": PATH, "entries": 0, "bytes": 0}
    # A link, as the file or as the folder holding it, could read outside the target.
    if path.is_symlink() or path.parent.is_symlink():
        return {**report, "problems": [f"{PATH} is reached through a symbolic link."], "success": False}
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
    entries = re.split(r"^## ", text, flags=re.MULTILINE)[1:]
    if len(entries) > MAX_ENTRIES:
        problems.append(f"{PATH} has {len(entries)} entries; the cap is {MAX_ENTRIES}. Retire or merge entries.")
    for entry in entries:
        title = entry.split("\n", 1)[0].strip()
        problems.extend(f"Lesson '{title}' lacks {field}." for field in FIELDS
                        if not re.search(rf"^{field}:[ \t]*\S", entry, re.MULTILINE))
    return {**report, "entries": len(entries), "bytes": len(data), "problems": problems, "success": not problems}
