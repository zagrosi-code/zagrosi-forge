"""Intent blame: provenance maps survive history rewrites and explain surviving lines."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from forge_test_helpers import ROOT
from runtime_support import load_runtime
from test_compact_plan import SECTION, make_plan

BASE = "import os\n\n\ndef main():\n    return os.getcwd()\n"
PARSE = (
    "\n\ndef parse(text):\n"
    "    fields = text.split(',')\n"
    "    cleaned = [field.strip() for field in fields]\n"
    "    return [field for field in cleaned if field]\n"
)
FORMAT = (
    "\n\ndef render(values):\n"
    "    joined = ', '.join(values)\n"
    "    limit = 80\n"
    "    return joined[:limit]\n"
)
PARSE_TEST = "from src.app import parse\n\n\ndef test_parse():\n    assert parse('a, b,,c') == ['a', 'b', 'c']\n"
FORMAT_TEST = "\n\ndef test_render():\n    from src.app import render\n    assert render(['a', 'b']) == 'a, b'\n"
RECORDS = {
    "section-01-parse": ("REQ-001", "DEC-001"),
    "section-02-render": ("REQ-002", "DEC-002"),
}


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch):
    """Keep the developer's Git configuration, hooks and signing out of fixture histories."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def forge():
    return load_runtime(ROOT / "scripts/zagrosi_skills.py")


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Human"), ("user.email", "human@example.com"),
                       ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        git(repo, "config", key, value)


def commit(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def write(path: Path, text: str, *, append: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text((path.read_text() if append else "") + text)


def line_of(path: Path, text: str) -> int:
    return path.read_text().split("\n").index(text) + 1


def make_planning(planning: Path) -> Path:
    write(planning / "spec.md", "# Spec\n\nREQ-001: Parse comma-separated fields.\nREQ-002: Render fields within 80 characters.\n")
    write(planning / "decisions.md",
          "# Decisions\n\n| ID | REQ | Decision | Reversibility | Decided by | Reason |\n|---|---|---|---|---|---|\n"
          "| DEC-001 | REQ-001 | Drop empty fields | reversible | default | Matches the CSV reader. |\n"
          "| DEC-002 | REQ-002 | Cut at 80 characters | costly | user | Q1 answer: \"80 columns\". |\n")
    write(planning / "sections/index.md",
          "<!-- PROJECT_CONFIG\nruntime: python\ntest_command: python -m pytest\nEND_PROJECT_CONFIG -->\n"
          "<!-- SECTION_MANIFEST\nsection-01-parse\nsection-02-render\nEND_MANIFEST -->\n"
          "Dependencies: section-02-render follows section-01-parse.\n")
    for name, (req, decision) in RECORDS.items():
        write(planning / f"sections/{name}.md",
              f"# {name}\n\nGoal: {req}, following {decision}.\n\n## Owned files\n- src/app.py\n- tests/test_app.py\n")
    return planning


def save_records(planning: Path, commits: dict[str, str | None]) -> None:
    records = {}
    for name, sha in commits.items():
        receipt = {"version": 1, "source": "captured", "outcome": "passed", "exit_code": 0,
                   "command": ["python", "-m", "pytest", "tests/test_app.py"], "completed_at": "2026-12-01T10:00:00+00:00"}
        records[name] = {"commit": sha, "files_changed": ["src/app.py"], "test_files": ["tests/test_app.py"],
                         "review_status": "pass", "review_artifacts": [], "verification_result": receipt}
    write(planning / "implementation/zagrosi_implement_state.json", json.dumps({"completed_sections": records}))
    events = [{"section": name, "stage": "red", "command": "python -m pytest tests/test_app.py",
               "result": f"{name} failed before the change", "timestamp": "2026-12-01T09:00:00+00:00"}
              for name in commits]
    events.append({"section": "section-02-render", "stage": "review", "timestamp": "2026-12-01T11:00:00+00:00",
                   "notes": "Whole-change rulings: test-model: No findings."})
    write(planning / "implementation/forge-progress.json", json.dumps({"events": events}))


@pytest.fixture
def history(tmp_path):
    """A human base on main, then one commit per section on a feature branch."""
    repo, planning = tmp_path / "repo", make_planning(tmp_path / "plan")
    init_repo(repo)
    write(repo / "src/app.py", BASE)
    base = commit(repo, "Human base")
    git(repo, "checkout", "-q", "-b", "feature")
    write(repo / "src/app.py", PARSE, append=True)
    write(repo / "tests/test_app.py", PARSE_TEST)
    parse = commit(repo, "section-01-parse")
    write(repo / "src/app.py", FORMAT, append=True)
    write(repo / "tests/test_app.py", FORMAT_TEST, append=True)
    render = commit(repo, "section-02-render")
    save_records(planning, {"section-01-parse": parse, "section-02-render": render})
    return repo, planning, base


def hunks(document: dict, section: str, path: str) -> list[dict]:
    return [hunk for hunk in document["sections"][section]["hunks"] if hunk["file"] == path]


def record(forge, planning: Path, repo: Path, base: str | None) -> dict:
    summary = forge.provenance.record_map(planning, repo, base=base)
    assert summary["success"], summary
    return json.loads((planning / "implementation/provenance.json").read_text())


def spy_git(forge, monkeypatch, calls: list) -> None:
    """Record every git argument list the provenance module runs, with its output."""
    real = forge.provenance.git

    def spy(root, *args, **kwargs):
        output = real(root, *args, **kwargs)
        calls.append((args, output))
        return output

    monkeypatch.setattr(forge.provenance, "git", spy)


def owned_sections(planning: Path, owned: dict[str, str]) -> None:
    """Give each section one owned file instead of the shared fixture files."""
    for name, file in owned.items():
        requirement, decision = RECORDS[name]
        write(planning / f"sections/{name}.md",
              f"# {name}\n\nGoal: {requirement}, following {decision}.\n\n## Owned files\n- {file}\n")


def test_record_map_attributes_hunks_by_commit_and_ownership(forge, history):
    repo, planning, base = history
    write(repo / "src/app.py", "\n\ndef extra():\n    return 'uncommitted shared work'\n", append=True)
    write(planning / "sections/section-02-render.md", "- src/notes.py\n", append=True)
    write(repo / "src/notes.py", "NOTE = 'owned only by render'\n")

    summary = forge.provenance.record_map(planning, repo, base=base)
    document = json.loads((planning / "implementation/provenance.json").read_text())

    assert summary["success"] and summary["digest"] == document["digest"]
    assert document["base"] == base and document["head"] == git(repo, "rev-parse", "HEAD")
    parse = hunks(document, "section-01-parse", "src/app.py")
    render = hunks(document, "section-02-render", "src/app.py")
    first = line_of(repo / "src/app.py", "def parse(text):")
    assert [hunk["attribution"] for hunk in parse] == ["commit", "shared-ownership"]
    assert parse[0]["lines"][0] <= first <= parse[0]["lines"][1]
    assert parse[0]["commit"] == document["sections"]["section-01-parse"]["commit"]
    assert len(parse[0]["line_digests"]) == 4 and parse[0]["test"] is False
    assert render[0]["attribution"] == "commit" and render[1] == parse[1]
    assert all(hunk["lines"][0] > BASE.count("\n") for hunk in parse + render)
    assert hunks(document, "section-02-render", "src/notes.py")[0]["attribution"] == "ownership"
    assert not hunks(document, "section-01-parse", "src/notes.py")
    assert hunks(document, "section-01-parse", "tests/test_app.py")[0]["test"] is True
    assert document["sections"]["section-01-parse"]["requirements"] == ["REQ-001"]
    assert document["sections"]["section-02-render"]["decisions"] == ["DEC-002"]
    assert document["requirements"]["REQ-002"] == "Render fields within 80 characters."
    assert document["decisions"]["DEC-002"]["requirements"] == ["REQ-002"]
    assert document["decisions"]["DEC-002"]["decided_by"] == "user"
    assert "def parse" not in json.dumps(document) and str(repo) not in json.dumps(document)


def test_map_digest_is_stable_and_detects_edits(forge, history):
    repo, planning, base = history
    first = forge.provenance.record_map(planning, repo, base=base)
    path = planning / "implementation/provenance.json"
    document = json.loads(path.read_text())
    second = forge.provenance.record_map(planning, repo, base=base)

    assert first["digest"] == second["digest"] == forge.provenance.document_digest(document)
    assert forge.provenance.read_map(path)[1] == "consistent"
    document["sections"]["section-01-parse"]["hunks"][0]["lines"] = [1, 1]
    path.write_text(json.dumps(document))
    assert forge.provenance.document_digest(document) != first["digest"]
    assert forge.provenance.read_map(path)[1] == "modified"


def finished_plan(tmp_path):
    """One compact section, planned inside its target, with an uncommitted edit ready to capture."""
    forge = load_runtime(ROOT / "scripts/zagrosi_skills.py")
    repo = tmp_path / "repo"
    init_repo(repo)
    planning = make_plan(repo / "plan")
    write(repo / "src/labels.py", "def normalize(value):\n    return value\n")
    write(repo / "check.py", "import runpy\nnormalize = runpy.run_path('src/labels.py')['normalize']\n"
                             "assert normalize(' Ada ') == 'Ada'\n")
    commit(repo, "Human base")
    write(repo / "src/labels.py", "def normalize(value):\n    trimmed = value.strip()\n    return trimmed\n")
    return forge, planning, repo


def run(forge, capsys, *args):
    code = forge.entrypoint.main(list(args))
    return code, json.loads(capsys.readouterr().out)


def record_section(forge, capsys, planning: Path, repo: Path) -> None:
    """Capture integration, then record the plan's one section as Finish expects."""
    code, verified = run(forge, capsys, "implement-verify", "--planning-dir", str(planning), "--target-dir", str(repo),
                         "--section", SECTION, "--integration", "--", sys.executable, "check.py")
    assert code == 0, verified
    code, recorded = run(forge, capsys, "implement-record-section", "--sections-dir", str(planning / "sections"),
                         "--target-dir", str(repo), "--section", SECTION, "--review-status", "pass", "--flight", "off",
                         "--verification-receipt", verified["receipt_path"], "--file", "src/labels.py")
    assert code == 0, recorded


def test_finish_postflight_records_map_and_keeps_receipts_current(tmp_path, capsys):
    forge, planning, repo = finished_plan(tmp_path)
    record_section(forge, capsys, planning, repo)

    code, result = run(forge, capsys, "postflight", "--phase", "implement", "--planning-dir", str(planning),
                       "--target-dir", str(repo), "--strict")

    assert code == 0, result
    assert result["provenance"]["success"] is True, result["provenance"]
    document = json.loads((planning / "implementation/provenance.json").read_text())
    [hunk] = document["sections"][SECTION]["hunks"]
    assert (hunk["file"], hunk["lines"], hunk["attribution"]) == ("src/labels.py", [2, 3], "ownership")
    assert forge.verification.integration_report(planning, repo)["success"]
    code, again = run(forge, capsys, "postflight", "--phase", "implement", "--planning-dir", str(planning),
                      "--target-dir", str(repo), "--strict")
    assert code == 0 and again["provenance"]["digest"] == result["provenance"]["digest"]


def test_finish_postflight_reports_map_errors_without_failing(tmp_path, capsys, monkeypatch):
    forge, planning, repo = finished_plan(tmp_path)
    record_section(forge, capsys, planning, repo)

    def unavailable(*args, **kwargs):
        raise ValueError("Provenance needs a Git target.")

    monkeypatch.setattr(forge.provenance, "record_map", unavailable)
    code, result = run(forge, capsys, "postflight", "--phase", "implement", "--planning-dir", str(planning),
                       "--target-dir", str(repo), "--strict")

    assert code == 0 and result["success"] is True, result
    assert result["provenance"] == {"success": False, "error": "Provenance needs a Git target."}
    assert not (planning / "implementation/provenance.json").exists()


def test_setup_keeps_first_base_commit(tmp_path, capsys):
    forge, planning, repo = finished_plan(tmp_path)
    commit(repo, "Human work in progress")
    first = git(repo, "rev-parse", "HEAD")
    arguments = ("implement-setup", "--sections-dir", str(planning / "sections"), "--target-dir", str(repo),
                 "--depth", "lean", "--flight", "off")
    code, payload = run(forge, capsys, *arguments)
    assert code == 0, payload
    config = planning / "implementation/zagrosi_implement_config.json"
    assert json.loads(config.read_text())["base_commit"] == first

    write(repo / "src/labels.py", "# later\n", append=True)
    commit(repo, "Later work")
    code, payload = run(forge, capsys, *arguments)
    assert code == 0, payload
    assert json.loads(config.read_text())["base_commit"] == first


def test_setup_saves_no_base_once_section_work_started(tmp_path, capsys):
    forge, planning, repo = finished_plan(tmp_path)
    write(planning / "implementation/forge-progress.json", json.dumps({"events": [{"section": SECTION, "stage": "red"}]}))

    code, payload = run(forge, capsys, "implement-setup", "--sections-dir", str(planning / "sections"),
                        "--target-dir", str(repo), "--depth", "lean", "--flight", "off")

    assert code == 0, payload
    assert "base_commit" not in json.loads((planning / "implementation/zagrosi_implement_config.json").read_text())


def test_setup_saves_a_base_only_before_sections_are_recorded(tmp_path, capsys):
    forge = load_runtime(ROOT / "scripts/zagrosi_skills.py")
    unborn = tmp_path / "unborn"
    init_repo(unborn)
    plan = make_plan(unborn / "plan")
    code, payload = run(forge, capsys, "implement-setup", "--sections-dir", str(plan / "sections"),
                        "--target-dir", str(unborn), "--depth", "lean", "--flight", "off")
    assert code == 0, payload
    assert json.loads((plan / "implementation/zagrosi_implement_config.json").read_text())["base_commit"] == "root"

    forge, planning, repo = finished_plan(tmp_path)
    record_section(forge, capsys, planning, repo)
    config = planning / "implementation/zagrosi_implement_config.json"
    if config.exists():
        config.write_text(json.dumps({key: value for key, value in json.loads(config.read_text()).items()
                                      if key != "base_commit"}))
    commit(repo, "Section work")
    code, payload = run(forge, capsys, "implement-setup", "--sections-dir", str(planning / "sections"),
                        "--target-dir", str(repo), "--depth", "lean", "--flight", "off")
    assert code == 0, payload
    assert "base_commit" not in json.loads(config.read_text())

    state_path = planning / "implementation/zagrosi_implement_state.json"
    state = json.loads(state_path.read_text())
    state["pending_sections"] = state.pop("completed_sections")
    state_path.write_text(json.dumps(state))
    code, payload = run(forge, capsys, "implement-setup", "--sections-dir", str(planning / "sections"),
                        "--target-dir", str(repo), "--depth", "lean", "--flight", "off")
    assert "base_commit" not in json.loads(config.read_text()), payload


def test_record_map_ignores_symbolic_commits_and_stale_records(forge, history):
    repo, planning, base = history
    render = git(repo, "rev-parse", "HEAD")
    save_records(planning, {"section-01-parse": "HEAD", "section-02-render": render, "section-99-gone": render})

    document = record(forge, planning, repo, base)

    assert "section-99-gone" not in document["sections"]
    assert document["sections"]["section-01-parse"]["commit"] is None
    assert [hunk["attribution"] for hunk in hunks(document, "section-01-parse", "src/app.py")] == ["shared-ownership"]
    assert [hunk["attribution"] for hunk in hunks(document, "section-02-render", "src/app.py")] == [
        "shared-ownership", "commit"]


def test_record_map_splits_a_commit_two_sections_share(forge, history):
    repo, planning, base = history
    write(planning / "sections/section-02-render.md", "- src/render_only.py\n", append=True)
    write(repo / "src/render_only.py", "WIDTH = 80\nPADDING = ' '\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--amend", "--no-edit")
    shared = git(repo, "rev-parse", "HEAD")
    save_records(planning, {"section-01-parse": shared, "section-02-render": shared})

    document = record(forge, planning, repo, base)

    assert [hunk["attribution"] for hunk in hunks(document, "section-02-render", "src/render_only.py")] == ["commit"]
    assert not hunks(document, "section-01-parse", "src/render_only.py")
    assert hunks(document, "section-01-parse", "src/app.py")[-1]["attribution"] == "shared-commit"
    assert hunks(document, "section-01-parse", "src/app.py")[-1] == hunks(document, "section-02-render", "src/app.py")[-1]


@pytest.mark.parametrize("upstream", ["refs/heads/main", "refs/remotes/origin/main"])
def test_record_map_skips_base_and_merged_upstream_lines(forge, history, upstream):
    repo, planning, base = history
    render = git(repo, "rev-parse", "HEAD")
    write(planning / "implementation/zagrosi_implement_config.json", json.dumps({"base_commit": base}))
    git(repo, "checkout", "-q", "main")
    write(repo / "src/app.py", BASE.replace("import os\n", "import os\nimport sys\n"))
    commit(repo, "Teammate import")
    git(repo, "checkout", "-q", "feature")
    git(repo, "merge", "-q", "--no-edit", "main")
    if upstream != "refs/heads/main":
        # A clone without origin/HEAD whose local main is stale still knows the remote's main.
        git(repo, "update-ref", upstream, "main")
        git(repo, "branch", "-f", "main", base)
    save_records(planning, {"section-01-parse": base, "section-02-render": render})

    document = record(forge, planning, repo, None)

    teammate = line_of(repo / "src/app.py", "import sys")
    starts = [hunk["lines"][0] for entry in document["sections"].values() for hunk in entry["hunks"]
              if hunk["file"] == "src/app.py"]
    assert document["base"] == base and starts
    assert all(start > teammate + BASE.count("\n") - 1 for start in starts), starts


def test_finish_keeps_the_map_after_history_is_rewritten(forge, history):
    repo, planning, base = history
    first = forge.provenance.finish(planning, repo)
    path = planning / "implementation/provenance.json"
    recorded = path.read_bytes()
    git(repo, "reset", "-q", "--soft", base)
    commit(repo, "Squashed sections")

    second = forge.provenance.finish(planning, repo)

    assert first["success"] and all(first["hunks"].values()), first
    assert second["success"] and second["kept"] is True and second["digest"] == first["digest"], second
    assert path.read_bytes() == recorded


def test_record_map_skips_files_blame_cannot_annotate(forge, history, monkeypatch):
    repo, planning, base = history
    real = forge.provenance.git

    def slow(root, *args, **kwargs):
        if "blame" in args and args[-1] == "src/app.py":
            raise ValueError("Git is unavailable: Command 'git blame' timed out after 120 seconds")
        return real(root, *args, **kwargs)

    monkeypatch.setattr(forge.provenance, "git", slow)
    summary = forge.provenance.record_map(planning, repo, base=base)
    document = json.loads((planning / "implementation/provenance.json").read_text())

    assert summary["skipped"] == document["skipped"] == ["src/app.py"]
    assert "src/app.py: Git is unavailable" in summary["warning"]
    assert hunks(document, "section-01-parse", "tests/test_app.py")
    assert not hunks(document, "section-01-parse", "src/app.py")
    monkeypatch.setattr(forge.provenance, "BLAME_BUDGET_SECONDS", 0)
    spent = forge.provenance.record_map(planning, repo, base=base)
    assert spent["skipped"] == ["src/app.py", "tests/test_app.py"] and "seconds" in spent["warning"]


def test_record_map_ignores_blame_ignore_lists_and_reports_blame_errors(forge, history, monkeypatch, tmp_path):
    repo, planning, base = history
    path = repo / "src/app.py"
    write(path, path.read_text().replace("    limit = 80", "    limit = 72"))
    tweak = commit(repo, "section-02-render tweak")
    save_records(planning, {"section-01-parse": git(repo, "rev-parse", "HEAD~2"), "section-02-render": tweak})
    write(repo / ".git-blame-ignore-revs", tweak + "\n")
    git(repo, "config", "blame.ignoreRevsFile", ".git-blame-ignore-revs")

    document = record(forge, planning, repo, base)

    limit = line_of(path, "    limit = 72")
    [hunk] = [hunk for hunk in hunks(document, "section-02-render", "src/app.py")
              if hunk["lines"][0] <= limit <= hunk["lines"][1]]
    assert (hunk["attribution"], hunk["commit"]) == ("commit", tweak)
    git(repo, "config", "--unset", "blame.ignoreRevsFile")
    settings = tmp_path / "gitconfig"
    settings.write_text("[blame]\n\tignoreRevsFile = missing-revs\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    summary = forge.provenance.record_map(planning, repo, base=base)
    assert summary["skipped"] == ["src/app.py", "tests/test_app.py"]
    assert "could not open object name list" in summary["warning"]


def test_record_map_blames_only_files_sections_own_or_commit(forge, history, monkeypatch):
    repo, planning, base = history
    for index in range(20):
        write(repo / f"vendor/module_{index}.py", f"VALUE = {index}\n")
    write(planning / "sections/section-02-render.md", "- src/notes.py\n", append=True)
    write(repo / "src/notes.py", "NOTE = 'owned and new'\n")
    calls: list = []
    spy_git(forge, monkeypatch, calls)
    monkeypatch.setattr(forge.provenance, "PATHSPEC_BATCH", 1)

    document = record(forge, planning, repo, base)

    listings = [args for args, _ in calls if "--others" in args]
    assert listings and all(len(args) - args.index("--") - 1 <= 1 for args in listings)
    blames = [args for args, _ in calls if "blame" in args]
    assert sorted(args[-1] for args in blames) == ["src/app.py", "tests/test_app.py"]
    assert all(f"^{base}" in args and "--ignore-revs-file=" in args for args in blames)
    assert not any("vendor/" in (output or "") for _, output in calls)
    assert [hunk["attribution"] for hunk in hunks(document, "section-02-render", "src/notes.py")] == ["ownership"]


def test_record_map_survives_link_loops_and_a_planning_root(forge, tmp_path):
    repo = tmp_path / "repo"
    init_repo(repo)
    write(repo / "src/app.py", BASE)
    base = commit(repo, "Human base")
    make_planning(repo)
    write(repo / "risk-register.md", "R-1: Parsing drops quoted commas.\n")
    write(repo / ".forge/packets/section-01-parse.md", "Context packet for the parse section.\n")
    write(repo / "sections/section-00-retired.md", "# section-00-retired\n\nNo longer in the manifest.\n")
    write(repo / "src/app.py", PARSE, append=True)
    parse = commit(repo, "section-01-parse with its plan")
    save_records(repo, {"section-01-parse": parse})
    state = repo / "implementation/zagrosi_implement_state.json"
    records = json.loads(state.read_text())
    records["completed_sections"]["section-01-parse"]["files_changed"].append("loop/app.py")
    records["completed_sections"]["section-01-parse"]["test_files"] = 7
    state.write_text(json.dumps(records))
    try:
        (repo / "loop").symlink_to("loop")
    except OSError:
        pass  # Without link support the path is ordinary and still unowned.

    document = record(forge, repo, repo, base)

    assert {hunk["file"] for entry in document["sections"].values() for hunk in entry["hunks"]} == {"src/app.py"}
    (tmp_path / "plain").mkdir()
    with pytest.raises(ValueError, match="not a git repository"):
        forge.provenance.record_map(repo, tmp_path / "plain")


def test_record_map_leaves_a_file_to_its_owner_when_another_section_commits_it(forge, tmp_path):
    repo, planning = tmp_path / "repo", make_planning(tmp_path / "plan")
    init_repo(repo)
    write(repo / "README.md", "Human base\n")
    base = commit(repo, "Human base")
    owned_sections(planning, {"section-01-parse": "src/parse.py", "section-02-render": "src/render.py"})
    write(repo / "src/parse.py", PARSE.lstrip("\n"))
    write(repo / "src/render.py", FORMAT.lstrip("\n"))
    both = commit(repo, "Both sections in one commit")
    save_records(planning, {"section-01-parse": None, "section-02-render": both})

    document = record(forge, planning, repo, base)

    assert [hunk["attribution"] for hunk in hunks(document, "section-01-parse", "src/parse.py")] == ["ownership"]
    assert not hunks(document, "section-02-render", "src/parse.py")
    assert [hunk["attribution"] for hunk in hunks(document, "section-02-render", "src/render.py")] == ["commit"]


def test_record_map_keeps_own_work_a_default_branch_already_holds(forge, history):
    repo, planning, base = history
    parse = git(repo, "rev-parse", "HEAD~1")
    write(planning / "implementation/zagrosi_implement_config.json", json.dumps({"base_commit": base}))
    write(repo / "src/app.py", "\n\ndef pushed():\n    return 'pushed before the last section'\n", append=True)
    git(repo, "branch", "-f", "main", commit(repo, "Unrecorded fix pushed to main"))
    write(repo / "tests/test_app.py", "\n\ndef test_pushed():\n    assert True\n", append=True)
    save_records(planning, {"section-01-parse": parse, "section-02-render": commit(repo, "section-02-render follow-up")})

    document = record(forge, planning, repo, None)

    pushed = line_of(repo / "src/app.py", "def pushed():")
    assert any(hunk["lines"][0] <= pushed <= hunk["lines"][1] and hunk["attribution"] == "shared-ownership"
               for hunk in hunks(document, "section-01-parse", "src/app.py")), document["sections"]


def test_record_map_leaves_rebased_upstream_work_to_its_authors(forge, history):
    repo, planning, base = history
    parse = git(repo, "rev-parse", "HEAD~1")
    write(planning / "implementation/zagrosi_implement_config.json", json.dumps({"base_commit": base}))
    git(repo, "checkout", "-q", "main")
    write(repo / "src/app.py", BASE.replace("import os\n", "import os\nimport sys\n"))
    commit(repo, "Teammate import")
    git(repo, "checkout", "-q", "feature")
    git(repo, "rebase", "-q", "main")
    write(repo / "src/app.py", "\n\ndef later():\n    return 'recorded after the rebase'\n", append=True)
    save_records(planning, {"section-01-parse": parse, "section-02-render": commit(repo, "section-02-render later")})

    summary = forge.provenance.record_map(planning, repo)
    document = json.loads((planning / "implementation/provenance.json").read_text())

    teammate = line_of(repo / "src/app.py", "import sys")
    assert not any(hunk["lines"][0] <= teammate <= hunk["lines"][1] for entry in document["sections"].values()
                   for hunk in entry["hunks"] if hunk["file"] == "src/app.py"), document["sections"]
    assert "1 commit(s) on this branch" in summary["warning"], summary


def test_record_map_counts_files_a_recorded_merge_changed(forge, history):
    repo, planning, base = history
    parse = git(repo, "rev-parse", "HEAD~1")
    git(repo, "checkout", "-q", "main")
    write(repo / "README.md", "Teammate notes\n")
    commit(repo, "Teammate readme")
    git(repo, "checkout", "-q", "feature")
    git(repo, "merge", "-q", "--no-commit", "main")
    write(repo / "src/glue.py", "GLUE = 'written while merging'\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--no-edit")
    save_records(planning, {"section-01-parse": parse, "section-02-render": git(repo, "rev-parse", "HEAD")})

    document = record(forge, planning, repo, base)

    assert [hunk["attribution"] for hunk in hunks(document, "section-02-render", "src/glue.py")] == ["commit"]
    assert not any(hunk["file"] == "README.md" for entry in document["sections"].values() for hunk in entry["hunks"])


def test_finish_records_again_when_section_records_change(forge, history):
    repo, planning, _ = history
    first = forge.provenance.finish(planning, repo)
    write(repo / "src/app.py", "\n\ndef fixed():\n    return 'finish review fix'\n", append=True)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--amend", "--no-edit")
    amended = git(repo, "rev-parse", "HEAD")
    save_records(planning, {"section-01-parse": git(repo, "rev-parse", "HEAD~1"), "section-02-render": amended})

    second = forge.provenance.finish(planning, repo)

    document = json.loads((planning / "implementation/provenance.json").read_text())
    assert first["success"] and second["success"] and "kept" not in second, second
    assert document["sections"]["section-02-render"]["commit"] == amended


def test_finish_records_again_when_only_unrecorded_commits_change(forge, history):
    repo, planning, _ = history
    write(repo / "src/app.py", "\n\ndef fix():\n    return 1\n", append=True)
    commit(repo, "Unrecorded Finish fix")
    first = forge.provenance.finish(planning, repo)
    write(repo / "src/app.py", (repo / "src/app.py").read_text().replace("return 1", "return 2"))
    git(repo, "commit", "-q", "-a", "--amend", "--no-edit")

    second = forge.provenance.finish(planning, repo)

    assert first["success"] and second["success"] and "kept" not in second, second
    assert second["digest"] != first["digest"]


def test_finish_keeps_the_map_when_abbreviated_commits_are_pruned(forge, history):
    repo, planning, base = history
    save_records(planning, {"section-01-parse": git(repo, "rev-parse", "--short=10", "HEAD~1"),
                            "section-02-render": git(repo, "rev-parse", "--short=10", "HEAD")})
    first = forge.provenance.finish(planning, repo)
    git(repo, "reset", "-q", "--soft", base)
    commit(repo, "Squashed sections")
    git(repo, "reflog", "expire", "--expire=now", "--all")
    git(repo, "gc", "-q", "--prune=now")

    second = forge.provenance.finish(planning, repo)

    assert second.get("kept") is True and second["digest"] == first["digest"], second


def test_finish_reports_unexpected_map_failures(forge, history, monkeypatch):
    repo, planning, _ = history

    def broken(*args, **kwargs):
        raise TypeError("'int' object is not iterable")

    monkeypatch.setattr(forge.provenance, "record_map", broken)

    assert forge.provenance.finish(planning, repo) == {"success": False, "error": "TypeError: 'int' object is not iterable"}


def test_record_map_maps_code_beside_its_planning_directory(forge, tmp_path):
    repo = tmp_path / "repo"
    init_repo(repo)
    app = repo / "app"
    write(app / "src/app.py", BASE)
    base = commit(repo, "Human base")
    make_planning(app)
    write(app / "src/app.py", PARSE, append=True)
    parse = commit(repo, "section-01-parse beside its plan")
    save_records(app, {"section-01-parse": parse})

    document = record(forge, app, app, base)

    assert {hunk["file"] for entry in document["sections"].values() for hunk in entry["hunks"]} == {"app/src/app.py"}


def test_record_map_maps_an_unborn_repository(forge, tmp_path):
    repo, planning = tmp_path / "repo", make_planning(tmp_path / "plan")
    init_repo(repo)
    write(repo / "src/app.py", BASE + PARSE)
    save_records(planning, {"section-01-parse": None})
    write(planning / "implementation/zagrosi_implement_config.json", json.dumps({"base_commit": "root"}))

    document = record(forge, planning, repo, None)

    assert document["base"] is None and document["head"] is None
    [hunk] = hunks(document, "section-01-parse", "src/app.py")
    assert (hunk["lines"], hunk["attribution"]) == ([1, (BASE + PARSE).count("\n")], "ownership")
