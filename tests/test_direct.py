"""Direct route: one record carries a small change from a failing check to a reviewed whole change."""

import json
import subprocess
import sys

import pytest

from forge_test_helpers import ROOT
from runtime_support import load_runtime


REQUEST = "Trim label edges without changing case."
FIX = "def trim(value):\n    return value.strip()\n"
CHECK = [sys.executable, "-c", "import sys; sys.path.insert(0, 'src'); import labels; assert labels.trim(' a ') == 'a'"]
SUITE = [sys.executable, "-c", "import sys; sys.path.insert(0, 'src'); import labels; assert labels.trim('b') == 'b'"]
RULINGS = "Whole-change rulings: test-model: No findings."


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=Forge", "-c", "user.email=forge@example.invalid",
                    "-c", "commit.gpgSign=false", *args], cwd=root, check=True, capture_output=True)


def cli(forge, capsys):
    def invoke(*args):
        code = forge.entrypoint.main(list(args))
        return code, json.loads(capsys.readouterr().out)
    return invoke


@pytest.fixture(scope="module")
def forge():
    return load_runtime(ROOT / "scripts/zagrosi_skills.py")


@pytest.fixture
def run(forge, capsys):
    return cli(forge, capsys)


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src/labels.py").write_text("def trim(value):\n    return value\n")
    (root / "README.md").write_text("# Labels\n")
    (root / ".gitignore").write_text("__pycache__/\n")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "Base")
    return root


def start(run, root, text=REQUEST):
    planning = root / ".planning/direct"
    return (planning, *run("direct", "--planning-dir", str(planning), "--stage", "start",
                           "--request", text, "--target-dir", str(root)))


def started(run, root, text=REQUEST):
    planning, code, payload = start(run, root, text)
    assert code == 0, payload
    return planning


def step(run, planning, stage, *argv, notes=None):
    return run("direct", "--planning-dir", str(planning), "--stage", stage,
               *(["--notes", notes] if notes else []), *(["--", *argv] if argv else []))


def record(planning):
    return json.loads((planning / "status.json").read_text())


def test_start_saves_one_record_and_says_why_direct_fits(run, workspace):
    planning, code, payload = start(run, workspace)
    assert code == 0 and payload["mode"] == "direct" and payload["criteria"]
    assert payload["commands"]["next"][2:] == ["direct", "--planning-dir", str(planning), "--stage", "red",
                                              "--", "<check>", "<argument>"]
    saved = record(planning)
    assert saved["mode"] == "direct" and saved["request"] == REQUEST and saved["reds"] == []
    assert len(saved["base_tree"]) in (40, 64) and saved["scope"]["lines"] == 0
    assert REQUEST in (planning / "notes.md").read_text()
    assert sorted(path.name for path in planning.iterdir()) == ["implementation", "notes.md", "status.json"]


@pytest.mark.parametrize(("text", "reason"), [
    ("Add OAuth sign-in to labels.", "risk term: oauth"),
    ("Rename the public API for labels.", "public interface: public api"),
    ("Trim labels. risk: shared parser", "risk: shared parser"),
    ("REQ-001: trim labels.", "requirement IDs: REQ-001"),
    ("Version the label schema.", "risk term: schema"),
])
def test_start_refuses_work_that_needs_a_plan(run, workspace, text, reason):
    planning, code, payload = start(run, workspace, text)
    assert code == 1 and payload["error_code"] == "direct-criteria" and reason in payload["reasons"]
    assert not (planning / "status.json").exists()


def test_start_needs_one_owner_git_and_a_fresh_planning_dir(run, workspace, tmp_path):
    (workspace / ".forge").mkdir()
    (workspace / ".forge/team.json").write_text("{}\n")
    _, code, payload = start(run, workspace)
    assert code == 1 and "team handoff: team coordination is configured" in payload["reasons"]
    (workspace / ".forge/team.json").unlink()
    plain = tmp_path / "plain"
    plain.mkdir()
    code, payload = run("direct", "--planning-dir", str(plain / "direct"), "--stage", "start",
                        "--request", REQUEST, "--target-dir", str(plain))
    assert code == 1 and payload["error_code"] == "direct-git"
    started(run, workspace)
    _, code, payload = start(run, workspace)
    assert code == 1 and payload["error_code"] == "direct-existing-plan"
    code, payload = step(run, tmp_path / "missing", "red", *CHECK)
    assert code == 1 and payload["error_code"] == "direct-record" and not (tmp_path / "missing").exists()


def test_red_green_integration_review_complete_one_record(run, workspace):
    planning = started(run, workspace)
    code, payload = step(run, planning, "red", *CHECK)
    assert code == 0 and payload["check"]["outcome"] == "failed"
    code, payload = step(run, planning, "green", *CHECK)
    assert code == 1 and payload["error_code"] == "direct-green"
    (workspace / "src/labels.py").write_text(FIX)
    code, payload = step(run, planning, "green", *CHECK)
    assert code == 0 and payload["check"]["outcome"] == "passed"
    assert payload["scope"]["lines"] == 2 and payload["scope"]["files"] == ["src/labels.py"]
    code, payload = step(run, planning, "integration", *SUITE)
    assert code == 0 and payload["diff"].endswith("whole-change.diff")
    diff = (planning / "implementation/code_review/whole-change.diff").read_text()
    assert "+    return value.strip()" in diff and "status.json" not in diff
    assert "review" in payload["next_action"]
    code, payload = step(run, planning, "review", notes=RULINGS)
    assert code == 0 and payload["postflight"]["success"] and payload["postflight"]["sections_recorded_complete"]
    saved = record(planning)
    assert [saved[key]["outcome"] for key in ("green", "final")] == ["passed", "passed"]
    assert len(saved["reds"]) == 1 and saved["review"]["notes"] == RULINGS
    assert list((planning / "implementation/verification/measurements").glob("*.json"))
    assert (planning / "notes.md").read_text().count("| direct |") == 5


def test_red_must_fail_and_a_failing_green_is_kept(run, workspace):
    planning = started(run, workspace)
    code, payload = step(run, planning, "red", *SUITE)
    assert code == 1 and payload["error_code"] == "direct-red" and record(planning)["reds"] == []
    assert step(run, planning, "red", *CHECK)[0] == 0
    (workspace / "src/labels.py").write_text("def trim(value):\n    return value.upper()\n")
    code, payload = step(run, planning, "green", *CHECK)
    assert code == 1 and payload["error_code"] == "direct-check"
    assert record(planning)["green"]["outcome"] == "failed"
    assert payload["commands"]["next"][2:] == ["direct", "--planning-dir", str(planning), "--stage", "green", "--", *CHECK]


def test_baseline_needs_untouched_source_and_green_reruns_it(run, workspace):
    planning = started(run, workspace)
    (workspace / "tests").mkdir()
    (workspace / "tests/test_labels.py").write_text("def test_trim():\n    pass\n")
    code, payload = step(run, planning, "baseline", *SUITE)
    assert code == 0 and payload["check"]["outcome"] == "passed"
    (workspace / "src/labels.py").write_text(FIX)
    code, payload = step(run, planning, "baseline", *SUITE)
    assert code == 1 and payload["error_code"] == "direct-baseline" and "src/labels.py" in payload["error"]
    code, payload = step(run, planning, "green", *CHECK)
    assert code == 1 and payload["error_code"] == "direct-green"
    assert step(run, planning, "green", *SUITE)[0] == 0


def test_integration_and_review_follow_green_on_the_current_tree(run, workspace):
    planning = started(run, workspace)
    code, payload = step(run, planning, "integration", *SUITE)
    assert code == 1 and payload["error_code"] == "direct-integration"
    code, payload = step(run, planning, "review", notes=RULINGS)
    assert code == 1 and payload["error_code"] == "direct-review"
    code, payload = step(run, planning, "review", notes="Looks fine.")
    assert code == 1 and payload["error_code"] == "direct-stage"
    assert step(run, planning, "red", *CHECK)[0] == 0
    (workspace / "src/labels.py").write_text(FIX)
    assert step(run, planning, "green", *CHECK)[0] == 0
    assert step(run, planning, "integration", *SUITE)[0] == 0
    (workspace / "README.md").write_text("# Labels\n\nTrimmed.\n")
    code, payload = step(run, planning, "review", notes=RULINGS)
    assert code == 1 and payload["error_code"] == "direct-review"
    assert step(run, planning, "integration", *SUITE)[0] == 0
    assert step(run, planning, "review", notes="Not reviewed: one-line fix.")[0] == 0
    assert step(run, planning, "integration", *SUITE)[0] == 0
    assert "review" not in record(planning)


def test_scope_growth_blocks_until_convert_keeps_the_work(run, workspace):
    planning = started(run, workspace)
    assert step(run, planning, "red", *CHECK)[0] == 0
    (workspace / "src/labels.py").write_text(FIX + "".join(f"# note {index}\n" for index in range(120)))
    code, payload = step(run, planning, "green", *CHECK)
    assert code == 1 and payload["error_code"] == "direct-scope"
    assert payload["scope"]["lines"] > 100 and payload["scope"]["files"] == ["src/labels.py"]
    assert "green" not in record(planning) and not record(planning)["scope"]["within"]
    code, payload = step(run, planning, "convert")
    assert code == 0 and payload["mode"] == "state-first" and payload["converted_from"] == "direct"
    status = record(planning)
    assert status["mode"] == "state-first" and status["spec"] == "request.md"
    entry = status["sections"]["section-01-direct"]
    assert entry["state"] == "active" and entry["files"] == ["src/labels.py"] and entry["red"]["result"]
    assert REQUEST in (planning / "request.md").read_text()
    plan = (planning / "plan.md").read_text()
    assert "| section-01-direct | src/labels.py |" in plan and "section-02-todo" in plan
    assert "Converted from Direct" in (planning / "notes.md").read_text()
    code, payload = step(run, planning, "red", *CHECK)
    assert code == 1 and payload["error_code"] == "state-first-plan"
    (planning / "plan.md").write_text(plan.replace("- TODO: what the grown change must also deliver.\n", "").replace(
        "| section-02-todo | TODO | TODO: the targeted check that proves it |",
        "| section-02-docs | README.md | README names trimming |"))
    code, payload = run("plan-setup", "--file", str(planning / "request.md"), "--state-first",
                        "--target-dir", str(workspace))
    assert code == 0, payload
    code, payload = run("implement-progress", "--planning-dir", str(planning), "--section", "section-01-direct",
                        "--stage", "done", "--notes", "Trimmed labels.", "--", *CHECK)
    assert code == 0, payload


def test_scope_ignores_earlier_edits_and_blocks_risky_paths(run, workspace):
    (workspace / "README.md").write_text("".join(f"line {index}\n" for index in range(150)))
    (workspace / ".gitignore").write_text("__pycache__/\n.planning/\n")  # Git refuses ignored paths in add.
    planning = started(run, workspace)
    (workspace / "src/auth.py").write_text("ROLE = 1\n")
    code, payload = step(run, planning, "red", *CHECK)
    assert code == 1 and payload["error_code"] == "direct-scope"
    assert payload["scope"]["risky_paths"] == ["src/auth.py"] and payload["scope"]["lines"] == 1
    (workspace / "src/auth.py").unlink()
    code, payload = step(run, planning, "red", *CHECK)
    assert code == 0 and payload["scope"]["lines"] == 0 and payload["scope"]["within"]


def test_convert_before_work_drafts_a_plan_without_sections(run, workspace):
    planning = started(run, workspace)
    (planning / "plan.md").write_text("scratch\n")
    code, payload = step(run, planning, "convert")
    assert code == 1 and payload["error_code"] == "direct-convert" and record(planning)["mode"] == "direct"
    (planning / "plan.md").unlink()
    assert step(run, planning, "convert")[0] == 0
    assert record(planning)["sections"] == {}
    plan = (planning / "plan.md").read_text()
    assert "section-01-direct" not in plan and "| section-01-todo | TODO |" in plan


def test_modes_route_by_their_key_only(forge, run, workspace):
    planning = started(run, workspace, "state-first")
    assert forge.direct.active(planning) and not forge.state_first.active(planning)
    other = workspace / "other"
    other.mkdir()
    (other / "status.json").write_text(json.dumps({"mode": "state-first", "sections": {"a": {"note": "direct"}}}))
    assert forge.state_first.active(other) and not forge.direct.active(other)
    (other / "status.json").write_text('{"mode": "direct", broken')
    assert forge.direct.active(other) and not forge.state_first.active(other)
