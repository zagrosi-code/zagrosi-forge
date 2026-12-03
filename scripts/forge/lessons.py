"""Check the learning loop's lessons file: `.nicodeen/lessons.md` in the target, or a Forge-era `.forge/lessons.md`."""

from __future__ import annotations

import codecs
import re
from pathlib import Path
from typing import Any

from . import policy as _policy

# DEC-003: a Forge-era target keeps its lessons in `.forge`; receipts ignore either file.
PATHS = tuple(f"{state}/lessons.md" for state in _policy.STATE_DIRS)
# Plan research reads the file each run, so it stays small: retire or merge entries before adding.
MAX_ENTRIES = 30
MAX_BYTES = 12_000
FIELDS = ("applies_when", "retire_when")


def check(target_dir: Path) -> dict[str, Any] | None:
    """Report each entry missing a field and each exceeded cap; None when the target keeps no lessons file."""
    found = [name for name in PATHS if (target_dir / name).is_file()]
    if not found:
        return None
    name, path = found[0], target_dir / found[0]
    report: dict[str, Any] = {"path": name, "entries": 0, "bytes": 0}
    # Plan research reads one file, so a second would hide its entries.
    if len(found) > 1:
        return {**report, "problems": [f"{found[1]} and {name} both exist; merge them into {name}."], "success": False}
    # A link, as the file or as the folder holding it, could read outside the target.
    if path.is_symlink() or path.parent.is_symlink():
        return {**report, "problems": [f"{name} is reached through a symbolic link."], "success": False}
    try:
        data = path.read_bytes()
    except OSError as error:
        return {**report, "problems": [f"{name} cannot be read: {error.strerror or error}."], "success": False}
    # Count the bytes every checkout shares: no byte order mark, LF line endings.
    data = data.removeprefix(codecs.BOM_UTF8).replace(b"\r\n", b"\n")
    problems = []
    if len(data) > MAX_BYTES:
        problems.append(f"{name} has {len(data)} bytes; the cap is {MAX_BYTES}. Retire or merge entries.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = ""
        problems.append(f"{name} is not UTF-8 text.")
    entries = re.split(r"^## ", text, flags=re.MULTILINE)[1:]
    if len(entries) > MAX_ENTRIES:
        problems.append(f"{name} has {len(entries)} entries; the cap is {MAX_ENTRIES}. Retire or merge entries.")
    for entry in entries:
        title = entry.split("\n", 1)[0].strip()
        problems.extend(f"Lesson '{title}' lacks {field}." for field in FIELDS
                        if not re.search(rf"^{field}:[ \t]*\S", entry, re.MULTILINE))
    return {**report, "entries": len(entries), "bytes": len(data), "problems": problems, "success": not problems}
