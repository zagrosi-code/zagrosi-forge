"""The coding-trial case pack, readable without the trial harness, which loads the plugin runtime to run commands."""
from __future__ import annotations

import json
from pathlib import Path

PACK = Path(__file__).resolve().parents[1] / "examples/evals/coding"
CASES = json.loads((PACK / "cases.json").read_text())
