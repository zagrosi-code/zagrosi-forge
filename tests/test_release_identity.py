"""Release metadata fails explicitly; native checks retain missing-byte evidence."""
from functools import cache
import importlib.util
import json
from pathlib import Path
import re
import shutil
import sys
import tomllib

import pytest

from forge_test_helpers import ROOT, run_raw

sys.path.insert(0, str(ROOT / "tools"))  # Tools import their siblings, as they do when run as scripts.


def tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def metadata(tmp_path):
    for name in (".codex-plugin/plugin.json", ".agents/plugins/marketplace.json",
                 ".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", "pyproject.toml"):
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    return tmp_path


@pytest.mark.parametrize("name", [".codex-plugin/plugin.json", ".agents/plugins/marketplace.json"])
@pytest.mark.parametrize("contents", ["{", "[]", '"text"', "7", "null", "{}"])
def test_doctor_reports_bad_codex_metadata_without_traceback(metadata, name, contents):
    (metadata / name).write_text(contents)
    result = run_raw("doctor", "--plugin-root", str(metadata), "--strict")
    assert result.returncode == 1 and "Traceback" not in result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert any(item.get("path") == str(metadata / name) for item in report["findings"])


def test_release_version_check_and_sync_preserve_other_metadata(metadata):
    release = tool("sync_release")
    path = metadata / ".claude-plugin/plugin.json"
    original = json.loads(path.read_text())
    path.write_text(json.dumps({**original, "version": "0.0.1"}))
    before = path.read_bytes()
    assert release.synchronize(metadata, check=True) == [".claude-plugin/plugin.json"]
    assert path.read_bytes() == before
    assert release.synchronize(metadata) == [".claude-plugin/plugin.json"]
    assert json.loads(path.read_text()) == original
    assert release.synchronize(metadata, check=True) == []


def test_doctor_flags_release_drift(metadata):
    path = metadata / ".claude-plugin/plugin.json"
    content = json.loads(path.read_text()); content["version"] = "0.0.1"
    path.write_text(json.dumps(content))
    result = run_raw("doctor", "--plugin-root", str(metadata), "--strict")
    assert "release-version-drift" in {row["code"] for row in json.loads(result.stdout)["findings"]}


def test_native_smoke_detects_same_version_stale_content_and_missing_references(tmp_path):
    native = tool("native_plugin_smoke")
    source, installed = tmp_path / "source", tmp_path / "installed"
    for directory in (source, installed):
        (directory / "skills/example").mkdir(parents=True)
        (directory / "README.md").write_text("old")
        (directory / "skills/example/SKILL.md").write_text("[reference](references/missing.md)")
    (source / "README.md").write_text("new, same release")
    assert native.mismatches(source, installed, ["README.md"]) == ["README.md"]
    assert native.check_references(installed) == ["skills/example/SKILL.md: references/missing.md"]


BRAND = re.compile(r"(?i)forge|zagrosi-(forge|plan|implement|project|cleanup)\b")
# REQ-001's scope. DEC-002 keeps docs/proposals, past release notes and examples/evals but its README;
# Git ignores docs/development.
BRAND_PATHS = ("README.md", "NOTICE.md", "pyproject.toml", ".claude-plugin/plugin.json", ".claude-plugin/marketplace.json",
               ".codex-plugin/plugin.json", ".agents/plugins/marketplace.json", ".github/workflows/validate.yml",
               "docs", "skills", "agents", "assets", "examples")
BRAND_SKIPPED = ("docs/proposals/", "docs/releases.md", "docs/development/", "examples/evals/")
# (file or "*", Forge-era span, reason): every other match fails, and every entry must still match.
BRAND_ALLOWED = [
    ("*", r"Forge-era", "DEC-003: introduces a Forge-era name that still loads"),
    ("*", r"\.forge/[\w./-]*|FORGE_META|forge-progress\.json|refs/heads/forge/team", "DEC-003: Forge-era state, still read"),
    ("*", r"forge-team-|forge-delivery\.json|test_benchmark_forge\.py", "DEC-002: kept push alias, schema and eval names"),
    ("README.md", r"Coming from Forge\?|zagrosi-forge@zagrosi", "migration note: replacing a Forge-era install"),
    ("docs/collaboration.md", r"A board Forge created|Forge clients halt", "migration note: moving a Forge-era board"),
    (".claude-plugin/marketplace.json", r'"zagrosi-forge": "nicodeen"', "migration note: the marketplace renames the old plugin"),
]


def brand_files():
    for name in BRAND_PATHS:
        path = ROOT / name
        for item in sorted(path.rglob("*")) if path.is_dir() else [path]:
            relative = item.relative_to(ROOT).as_posix()
            if item.is_file() and (not relative.startswith(BRAND_SKIPPED) or relative == "examples/evals/README.md"):
                data = item.read_bytes()
                if b"\0" not in data:  # Binary files carry no prose.
                    yield relative, data.decode("utf-8")


@cache
def brand_scan():
    """Lines naming Forge, an old skill or `Nicodeen` outside the allowlist, and the allowlist entries used."""
    allowed = [(scope, re.compile(span)) for scope, span, _ in BRAND_ALLOWED]
    leftovers, used = [], set()
    for relative, text in brand_files():
        for number, line in enumerate(text.splitlines(), 1):
            rest = line
            for index, (scope, span) in enumerate(allowed):
                if scope in ("*", relative):
                    rest, count = span.subn("", rest)
                    used.update([index] if count else [])
            if BRAND.search(rest) or "Nicodeen" in line:
                leftovers.append(f"{relative}:{number}: {line.strip()}")
    return leftovers, used


def test_brand_text_says_nicodeen_outside_cited_forge_era_names():
    assert brand_scan()[0] == []


def test_brand_allowlist_entries_cite_a_decision_and_still_match():
    assert all(re.match(r"(DEC-00[23]|migration note):", reason) for *_, reason in BRAND_ALLOWED)
    assert [entry for index, entry in enumerate(BRAND_ALLOWED) if index not in brand_scan()[1]] == []


def test_brand_manifests_share_one_name_and_description():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    claude = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    assert project["name"] == claude["name"] == "nicodeen"
    assert project["description"] == claude["description"]
