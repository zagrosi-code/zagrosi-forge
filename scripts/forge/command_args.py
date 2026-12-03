"""Literal argument vectors for the verified Forge launcher; never execute them."""

from __future__ import annotations

import os

from . import CLI_PATH

# Host pre-approvals match the documented prefix, not this interpreter's resolved path.
INTERPRETER = "python" if os.name == "nt" else "python3"


def command(name: str, *args: str) -> list[str]:
    return [INTERPRETER, str(CLI_PATH), name, *args]
