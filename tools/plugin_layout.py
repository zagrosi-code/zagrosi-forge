"""A checkout's plugin, marketplace and skill names, read from its own policy.py (tools never import forge)."""

from __future__ import annotations

import ast
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Checkouts from before policy.py owned these names (the last is 0.7.5), including trial snapshots without a runtime.
FORGE_ERA = {"PLUGIN": "zagrosi-forge", "MARKETPLACE": "zagrosi",
             "SKILLS": {"entry": "zagrosi-forge", "project": "zagrosi-project", "plan": "zagrosi-plan",
                        "implement": "zagrosi-implement", "cleanup": "zagrosi-cleanup", "usertest": "zagrosi-usertest",
                        "debug": "zagrosi-debug"}}
FORGE_ERA_ID = f"{FORGE_ERA['PLUGIN']}@{FORGE_ERA['MARKETPLACE']}"


@cache
def _names(root: Path) -> dict:
    """Literal assignments only: an evaluator never runs code from the plugin it judges."""
    path = root / "scripts/forge/policy.py"
    names = dict(FORGE_ERA)
    if not path.is_file():
        return names
    for node in ast.parse(path.read_bytes(), filename=str(path)).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        if isinstance(target, ast.Name) and target.id in FORGE_ERA:
            try:
                names[target.id] = ast.literal_eval(value)
            except ValueError as exc:
                raise ValueError(f"{path}: {target.id} must be a literal") from exc
    skills = names["SKILLS"]
    if not (isinstance(names["PLUGIN"], str) and isinstance(names["MARKETPLACE"], str) and isinstance(skills, dict)
            and all(isinstance(key, str) and isinstance(value, str) for key, value in skills.items())):
        raise ValueError(f"{path}: PLUGIN, MARKETPLACE and SKILLS must be strings and a string mapping")
    return names


def plugin(root: Path = ROOT) -> str:
    return _names(root.resolve())["PLUGIN"]


def marketplace(root: Path = ROOT) -> str:
    return _names(root.resolve())["MARKETPLACE"]


def plugin_id(root: Path = ROOT) -> str:
    return f"{plugin(root)}@{marketplace(root)}"


def skills(root: Path = ROOT) -> dict[str, str]:
    """Skill directory names by role."""
    return dict(_names(root.resolve())["SKILLS"])


def skill_id(root: Path, role: str) -> str:
    """A skill as hosts register it: scoped by the plugin name."""
    return f"{plugin(root)}:{skills(root)[role]}"


def skill_ids(root: Path = ROOT) -> set[str]:
    return {skill_id(root, role) for role in skills(root)}


def skill_path(root: Path, role: str, relative: str = "SKILL.md") -> Path:
    return root / "skills" / skills(root)[role] / relative
