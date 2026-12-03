"""Completion evidence has explicit provenance, outcomes, and current inputs."""

import json
from pathlib import Path
import shlex
import subprocess
import sys

import pytest

from forge_test_helpers import ROOT, declare_test_command, write_test_command
from runtime_support import load_runtime
from test_compact_plan import SECTION, make_plan


def passing_plan(path: Path, depth: str = "lean") -> Path:
    """A plan declaring the passing argv these receipts capture as its test_command."""
    planning = make_plan(path, depth)
    declare_test_command(planning, sys.executable, "-c", "pass")
    return planning


@pytest.fixture
def workspace(tmp_path):
    forge = load_runtime(ROOT / "scripts/zagrosi_skills.py")
    planning = passing_plan(tmp_path / "plan")
    target = tmp_path / "repo"
    target.mkdir()
    (target / "source.py").write_text("value = 1\n")
    return forge, planning, target


def invoke(workspace, capsys, *args):
    forge, planning, target = workspace
    code = forge.entrypoint.main(list(args))
    return code, json.loads(capsys.readouterr().out)


def verify_args(workspace, *args):
    _, planning, target = workspace
    return ["implement-verify", "--planning-dir", str(planning), "--target-dir", str(target), *args]


def record_args(workspace, *args):
    _, planning, target = workspace
    return ["implement-record-section", "--sections-dir", str(planning / "sections"), "--target-dir", str(target),
            "--section", SECTION, "--review-status", "pass", "--flight", "off", *args]


@pytest.mark.parametrize("text", ["pytest: FAILED (3 failures)", "pytest passed", "pytest -q"])
def test_free_text_never_establishes_completion(workspace, capsys, text):
    code, result = invoke(workspace, capsys, *record_args(workspace, "--verification", text))
    assert code == 1 and not result["success"]
    assert workspace[0].state.completed_sections(workspace[1]) == set()


@pytest.mark.parametrize("outcome", ["failed", "timed_out", "skipped", "pending"])
@pytest.mark.parametrize("source", ["attestation", "inspection"])
def test_explicit_unsuccessful_outcomes_cannot_close_a_section(workspace, capsys, source, outcome):
    code, result = invoke(workspace, capsys, *record_args(
        workspace, "--verification", "Everything passed", "--verification-source", source, "--verification-outcome", outcome))
    assert code == 1 and not result["success"]


@pytest.mark.parametrize("source", ["attestation", "inspection"])
def test_manual_evidence_retains_its_source(workspace, capsys, source):
    code, result = invoke(workspace, capsys, *record_args(
        workspace, "--verification", "Checked Unicode and empty-label cases", "--verification-source", source,
        "--verification-outcome", "passed"))
    assert code == 0
    assert result["record"]["verification_result"]["source"] == source
    assert "exit_code" not in result["record"]["verification_result"]


@pytest.mark.parametrize("exit_code", [0, 3])
def test_captured_exit_status_overrides_output_text(workspace, capsys, exit_code):
    code, result = invoke(workspace, capsys, *verify_args(workspace, "--section", SECTION, "--", sys.executable,
                                                        "-c", f"print('passed'); raise SystemExit({exit_code})"))
    assert (code == 0) is (exit_code == 0)
    assert result["exit_code"] == exit_code
    code, record = invoke(workspace, capsys, *record_args(workspace, "--verification-receipt", result["receipt_path"]))
    assert (code == 0) is (exit_code == 0)
    if exit_code == 0:
        assert record["record"]["verification_result"]["source"] == "captured"


def test_integration_receipt_runs_declared_test_command(workspace, capsys):
    forge, planning, target = workspace
    declare_test_command(planning, "PYTHONHASHSEED=0", "python3", "-c", "pass")
    for selectors in (["--section", SECTION, "--integration"], []):
        code, refused = invoke(workspace, capsys, *verify_args(workspace, *selectors, "--", sys.executable, "-c", "print('subset')"))
        assert code == 1 and "declared test_command" in refused["error"], refused
        assert not (planning / "implementation/verification").exists()
    # Leading NAME=value words are not argv; the declared program may run from another Python path.
    code, result = invoke(workspace, capsys, *verify_args(workspace, "--", sys.executable, "-c", "pass"))
    assert code == 0 and forge.verification.integration_report(planning, target)["success"], result
    path = Path(result["receipt_path"])
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")),
                                "command": [sys.executable, "-c", "print('subset')"]}), encoding="utf-8")
    report = forge.verification.integration_report(planning, target)
    assert not report["success"] and "declared test_command" in report["error"]


def test_shell_syntax_in_test_command_cannot_bind(workspace, capsys):
    # Its literal words would run only the first program, which passes without running the suite.
    forge, planning, target = workspace
    write_test_command(planning, f"{shlex.join([sys.executable, '-c', 'pass'])} && npm run test")
    code, refused = invoke(workspace, capsys, *verify_args(workspace, "--", sys.executable, "-c", "pass", "&&", "npm", "run", "test"))
    assert code == 1 and "shell syntax '&&'" in refused["error"], refused
    # A started plan learns what changing test_command costs.
    assert "re-verify and re-record each section" in refused["error"]
    assert not (planning / "implementation/verification").exists()


@pytest.mark.parametrize(("declared", "argv"), [
    ("PYTHONHASHSEED=0 python3 -c pass", (["PYTHONHASHSEED=0"], ["python3", "-c", "pass"])),
    ("pytest -k 'x|y' 'a b'", ([], ["pytest", "-k", "x|y", "a b"])),
    ('sh -c "cd web && npm test"', ([], ["sh", "-c", "cd web && npm test"])),
    (r".\gradlew.bat test", ([], [r".\gradlew.bat", "test"])),
    (r".venv\Scripts\python -m pytest tests\unit", ([], [r".venv\Scripts\python", "-m", "pytest", r"tests\unit"])),
    (r"python -m pytest tests\unit\test_x.py", ([], ["python", "-m", "pytest", r"tests\unit\test_x.py"])),
    (r"'C:\Program Files\Python\python.exe' -m pytest", ([], [r"C:\Program Files\Python\python.exe", "-m", "pytest"])),
])
def test_declared_test_command_reads_as_literal_argv(declared, argv):
    # Leading NAME=value words are for the host shell; the rest is the argv a receipt must run.
    forge = load_runtime(ROOT / "scripts/zagrosi_skills.py")
    assert forge.verification.declared_command(declared) == argv


@pytest.mark.parametrize(("declared", "error"), [
    ("cd web && npm run test", "shell syntax '&&'"), ("npm test | tee log", "shell syntax '|'"),
    ("pytest; true", "shell syntax ';'"), ("pytest > out.txt", "shell syntax '>'"),
    ("pytest 2>&1", "shell syntax '>&'"), ("(cd web; npm test)", "shell syntax '('"),
    ("npm test &", "shell syntax '&'"), ('pytest "unterminated', "not literal argv"),
    ("PYTHONPATH=src", "names no command"), ("", "names no command"),
])
def test_unbindable_test_command_is_refused(declared, error):
    forge = load_runtime(ROOT / "scripts/zagrosi_skills.py")
    with pytest.raises(ValueError, match=error.replace("(", r"\(").replace("|", r"\|")):
        forge.verification.declared_command(declared)


@pytest.mark.parametrize("declared", [
    r"pytest tests/unit\ tests", "pytest tests/unit\\\ttests", "pytest \\\n  tests/unit", r"pytest -k \$HOME",
    r"pytest -k \`id\`", r'sh -c "npm test -- --grep \"login flow\""', r"pytest -k it\'s",
    r"python \\server\share\check.py", "pytest tests\\", r"pytest 'tests/unit\ tests'",
])
def test_shell_backslash_escape_is_refused(declared):
    # Backslashes stay literal for Windows paths, so argv would split or quote these unlike a shell; fail closed.
    forge = load_runtime(ROOT / "scripts/zagrosi_skills.py")
    with pytest.raises(ValueError, match="has a backslash escape"):
        forge.verification.declared_command(declared)


@pytest.mark.parametrize(("command", "declared", "binds"), [
    (["/usr/bin/python3.12", "-m", "pytest"], ["python", "-m", "pytest"], True),
    (["python3.13t", "-m", "pytest"], ["python3", "-m", "pytest"], True),
    ([r"C:\tools\gradlew.BAT", "test"], [r".\gradlew.bat", "test"], True),
    (["/opt/bin/uv", "run", "pytest"], ["uv", "run", "pytest"], True),
    (["pypy3", "-m", "pytest"], ["python", "-m", "pytest"], False),
    (["py", "-m", "pytest"], ["python", "-m", "pytest"], False),
    (["Pytest"], ["pytest"], False),
    (["uvx", "pytest"], ["uv", "run", "pytest"], False),
    (["python", "-m", "pytest", "tests/test_a.py"], ["python", "-m", "pytest"], False),
    (["python", "-m", "pytest"], ["python", "-m", "pytest", "-x"], False),
])
def test_only_program_location_suffix_or_python_version_may_differ(command, declared, binds):
    forge = load_runtime(ROOT / "scripts/zagrosi_skills.py")
    assert forge.verification.runs_declared_command(command, declared) is binds


def test_timeout_is_saved_and_cannot_complete(workspace, capsys):
    declare_test_command(workspace[1], sys.executable, "-c", "import time; time.sleep(10)")
    code, result = invoke(workspace, capsys, *verify_args(workspace, "--timeout", "0.1", "--", sys.executable,
                                                        "-c", "import time; time.sleep(10)"))
    assert code == 1 and result["outcome"] == "timed_out"
    assert json.loads(Path(result["receipt_path"]).read_text())["outcome"] == "timed_out"


@pytest.mark.parametrize("change", ["edit", "add", "remove", "contract", "linked"])
def test_changed_inputs_invalidate_final_receipt(workspace, capsys, change):
    forge, planning, target = workspace
    detail = planning / "detail.md"
    detail.write_text("REQ-001: Preserve Unicode.\n")
    section = planning / "sections" / f"{SECTION}.md"
    section.write_text(section.read_text() + "\nSee [detail](../detail.md).\n")
    code, _ = invoke(workspace, capsys, *verify_args(workspace, "--", sys.executable, "-c", "pass"))
    assert code == 0
    assert forge.verification.integration_report(planning, target)["success"]
    if change == "edit":
        (target / "source.py").write_text("value = 2\n")
    elif change == "add":
        (target / "new.py").write_text("new = True\n")
    elif change == "remove":
        (target / "source.py").unlink()
    elif change == "contract":
        section.write_text(section.read_text().replace("value.strip()", "value.lower()"))
    else:
        detail.write_text("REQ-001: Reject Unicode.\n")
    assert not forge.verification.integration_report(planning, target)["success"]


def test_postflight_requires_and_reuses_integration_receipt(workspace, capsys, monkeypatch):
    forge, planning, target = workspace
    code, _ = invoke(workspace, capsys, *record_args(workspace, "--verification", "Targeted cases passed",
                                                  "--verification-source", "attestation", "--verification-outcome", "passed"))
    assert code == 0
    args = ["postflight", "--phase", "implement", "--planning-dir", str(planning), "--target-dir", str(target), "--strict"]
    code, result = invoke(workspace, capsys, *args)
    assert code == 1 and "integration-verification" in result["blocking_gates"]
    code, _ = invoke(workspace, capsys, *verify_args(workspace, "--", sys.executable, "-c", "pass"))
    assert code == 0
    monkeypatch.setattr(forge.verification, "_capture", lambda *a: pytest.fail("Postflight repeated verification"))
    for _ in range(2):
        code, result = invoke(workspace, capsys, *args)
        assert code == 0 and result["success"]


def test_one_full_run_can_record_section_and_final_integration(workspace, capsys, monkeypatch):
    forge, planning, target = workspace
    code, result = invoke(workspace, capsys, *verify_args(workspace, "--section", SECTION, "--integration", "--",
                                                        sys.executable, "-c", "pass"))
    assert code == 0 and result["integration_receipt_path"]
    monkeypatch.setattr(forge.verification, "_capture", lambda *a: pytest.fail("Repeated full suite"))
    code, _ = invoke(workspace, capsys, *record_args(workspace, "--verification-receipt", result["receipt_path"]))
    assert code == 0
    code, result = invoke(workspace, capsys, "postflight", "--phase", "implement", "--planning-dir", str(planning),
                          "--target-dir", str(target), "--strict")
    assert code == 0 and result["integration_verification"]["source"] == "captured"


@pytest.mark.parametrize("override", [False, True])
def test_postflight_uses_saved_target_from_another_directory(workspace, capsys, monkeypatch, tmp_path, override):
    forge, planning, saved = workspace
    config = planning / "implementation/zagrosi_implement_config.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"target_dir": str(saved)}))
    target = tmp_path / "explicit target" if override else saved
    target.mkdir(exist_ok=True)
    current = tmp_path / "unrelated current directory"
    current.mkdir()
    monkeypatch.chdir(current)
    active = forge, planning, target
    code, verified = invoke(active, capsys, *verify_args(active, "--section", SECTION, "--integration", "--",
                                                        sys.executable, "-c", "pass"))
    assert code == 0
    assert invoke(active, capsys, *record_args(active, "--verification-receipt", verified["receipt_path"]))[0] == 0
    diff = tmp_path / "empty.diff"
    diff.write_text("")
    seen = []
    original = forge.gates.run_internal_gate_batch

    def collect(jobs):
        seen.extend(command[command.index("--repo") + 1] for _, command, _ in jobs if "--repo" in command)
        return original(jobs)

    monkeypatch.setattr(forge.gates, "run_internal_gate_batch", collect)
    args = ["postflight", "--phase", "implement", "--planning-dir", str(planning), "--strict", "--diff-file", str(diff),
            "--section-file", str(planning / "sections" / f"{SECTION}.md")]
    if override:
        args.extend(["--target-dir", str(target)])
    code, result = invoke(active, capsys, *args)
    assert code == 0 and result["integration_verification"]["success"]
    assert result["target_dir"] == str(target)
    assert seen == [str(target), str(target)]


@pytest.mark.parametrize("depth", ["lean", "standard", "deep"])
def test_generated_reports_preserve_receipt_but_nested_source_changes_do_not(tmp_path, capsys, depth):
    forge = load_runtime(ROOT / "scripts/zagrosi_skills.py")
    planning = passing_plan(tmp_path / "planning with spaces", depth)
    source = planning / "implementation/source with spaces.py"
    source.parent.mkdir()
    source.write_text("value = 1\n")
    workspace = forge, planning, tmp_path
    code, result = invoke(workspace, capsys, *verify_args(workspace, "--section", SECTION, "--integration", "--",
                                                        sys.executable, "-c", "pass"))
    assert code == 0
    code, _ = invoke(workspace, capsys, *record_args(workspace, "--verification-receipt", result["receipt_path"]))
    assert code == 0
    code, result = invoke(workspace, capsys, "postflight", "--phase", "implement", "--planning-dir", str(planning),
                          "--target-dir", str(tmp_path), "--strict", "--write-report")
    assert code == 0 and result["integration_verification"]["success"]
    assert forge.verification.integration_report(planning, tmp_path)["success"]
    source.write_text("value = 2\n")
    assert not forge.verification.integration_report(planning, tmp_path)["success"]


def test_verifier_never_executes_plan_text_or_rewrites_child_arguments(workspace, capsys):
    _, planning, target = workspace
    declare_test_command(planning, "touch", "SHOULD_NOT_EXIST")
    code, _ = invoke(workspace, capsys, *verify_args(workspace))
    assert code == 1 and not (target / "SHOULD_NOT_EXIST").exists()
    argv = (sys.executable, "-c", "import sys; print(sys.argv[1:])", "$(touch SHOULD_NOT_EXIST)", "--pretty", "--full-output")
    declare_test_command(planning, *argv)
    code, result = invoke(workspace, capsys, *verify_args(workspace, "--", *argv))
    assert code == 0 and "$(touch SHOULD_NOT_EXIST)" in result["stdout_tail"]
    assert "--pretty" in result["stdout_tail"] and "--full-output" in result["stdout_tail"]
    assert not (target / "SHOULD_NOT_EXIST").exists()


def test_failed_new_execution_replaces_prior_passing_receipt(workspace, capsys, tmp_path):
    forge, planning, target = workspace
    status = tmp_path / "status"
    check = (sys.executable, "-c", "import sys; sys.exit(int(open(sys.argv[1]).read()))", str(status))
    declare_test_command(planning, *check)
    status.write_text("0")
    assert invoke(workspace, capsys, *verify_args(workspace, "--", *check))[0] == 0
    status.write_text("3")
    code, result = invoke(workspace, capsys, *verify_args(workspace, "--", *check))
    assert code == 1 and result["outcome"] == "failed"
    assert not forge.verification.integration_report(planning, target)["success"]
    missing = str(target / "missing-executable")
    declare_test_command(planning, missing)
    code, result = invoke(workspace, capsys, *verify_args(workspace, "--", missing))
    assert code == 1 and result["outcome"] == "failed"


def test_interrupted_execution_leaves_pending_receipt(workspace, capsys, monkeypatch):
    forge, planning, target = workspace
    assert invoke(workspace, capsys, *verify_args(workspace, "--", sys.executable, "-c", "pass"))[0] == 0
    def interrupt(*args):
        raise KeyboardInterrupt
    monkeypatch.setattr(forge.verification, "_capture", interrupt)
    with pytest.raises(KeyboardInterrupt):
        invoke(workspace, capsys, *verify_args(workspace, "--", sys.executable, "-c", "pass"))
    report = forge.verification.integration_report(planning, target)
    assert not report["success"] and report["outcome"] == "pending"


def test_receipt_cannot_hide_explicit_failed_outcome(workspace, capsys):
    _, result = invoke(workspace, capsys, *verify_args(workspace, "--section", SECTION, "--", sys.executable, "-c", "pass"))
    code, record = invoke(workspace, capsys, *record_args(workspace, "--verification-receipt", result["receipt_path"],
                                                       "--verification-outcome", "failed"))
    assert code == 1 and "not both" in record["error"]


def test_git_ignored_cache_does_not_invalidate_receipt(workspace, capsys):
    forge, planning, target = workspace
    subprocess.run(["git", "init", str(target)], check=True, capture_output=True)
    (target / ".gitignore").write_text("cache/\n")
    code, _ = invoke(workspace, capsys, *verify_args(workspace, "--", sys.executable, "-c", "pass"))
    assert code == 0
    (target / "cache").mkdir()
    (target / "cache/result").write_text("derived")
    assert forge.verification.integration_report(planning, target)["success"]
    (target / "new-source.py").write_text("value = 3\n")
    assert not forge.verification.integration_report(planning, target)["success"]


@pytest.mark.parametrize("tracked", [False, True])
def test_ignored_nested_target_still_binds_untracked_source(tmp_path, capsys, tracked):
    forge = load_runtime(ROOT / "scripts/zagrosi_skills.py")
    repository = tmp_path / "ancestor"
    subprocess.run(["git", "init", str(repository)], check=True, capture_output=True)
    (repository / ".gitignore").write_text("scratch/\n")
    target = repository / "scratch/workspace"
    target.mkdir(parents=True)
    source = target / "source.py"
    source.write_text("value = 1\n")
    if tracked:
        (target / "tracked.py").write_text("tracked = True\n")
        subprocess.run(["git", "add", "-f", "scratch/workspace/tracked.py"], cwd=repository, check=True, capture_output=True)
    planning = passing_plan(tmp_path / "plan")
    workspace = forge, planning, target
    assert invoke(workspace, capsys, *verify_args(workspace, "--", sys.executable, "-c", "pass"))[0] == 0
    assert forge.verification.integration_report(planning, target)["success"]
    source.write_text("value = 2\n")
    assert not forge.verification.integration_report(planning, target)["success"]


def test_nested_target_keeps_its_own_ignore_rules(tmp_path, capsys):
    forge = load_runtime(ROOT / "scripts/zagrosi_skills.py")
    repository = tmp_path / "ancestor"
    subprocess.run(["git", "init", str(repository)], check=True, capture_output=True)
    target = repository / "workspace"
    target.mkdir()
    (target / ".gitignore").write_text("*\n!.gitignore\n!source.py\n")
    (target / "source.py").write_text("value = 1\n")
    planning = passing_plan(tmp_path / "plan")
    workspace = forge, planning, target
    assert invoke(workspace, capsys, *verify_args(workspace, "--", sys.executable, "-c", "pass"))[0] == 0
    (target / "derived.bin").write_bytes(b"cache")
    assert forge.verification.integration_report(planning, target)["success"]
    (target / "source.py").write_text("value = 2\n")
    assert not forge.verification.integration_report(planning, target)["success"]


@pytest.mark.parametrize("artifact", ["quality-gates.md", "codex-integration-notes.md", "codex-research.md",
                                      "codex-interview.md", "codex-evidence.md"])
def test_external_authoritative_artifact_changes_invalidate_final_receipt(workspace, capsys, artifact):
    forge, planning, target = workspace
    path = planning / artifact
    path.write_text("Approved checks: unit tests only.\n")
    assert invoke(workspace, capsys, *verify_args(workspace, "--", sys.executable, "-c", "pass"))[0] == 0
    assert forge.verification.integration_report(planning, target)["success"]
    path.write_text("Require security and integration checks.\n")
    assert not forge.verification.integration_report(planning, target)["success"]


def test_source_changed_during_verification_cannot_pass(workspace, capsys):
    writer = (sys.executable, "-c", "from pathlib import Path; Path('source.py').write_text('value = 2')")
    declare_test_command(workspace[1], *writer)
    code, result = invoke(workspace, capsys, *verify_args(workspace, "--", *writer))
    assert code == 1 and result["outcome"] == "failed"


@pytest.mark.parametrize("phase", ["project", "plan"])
def test_failed_required_setup_gate_returns_failure_and_preserves_artifacts(workspace, capsys, monkeypatch, phase):
    forge, planning, target = workspace
    failure = {"success": False, "blocking_gates": ["doctor"]}
    monkeypatch.setattr(forge.flights, f"{phase}_preflight_report", lambda *a: failure)
    args = (["project-setup", "--brief", "Build a labels API", "--planning-dir", str(target)] if phase == "project" else
            ["plan-setup", "--file", str(planning / "spec.md")])
    code, result = invoke(workspace, capsys, *args)
    assert code == 1 and not result["success"]
    assert result["artifacts_created"] is True
    assert Path(result["state_dir"] if phase == "project" else result["config_path"]).exists()


@pytest.fixture
def serialization_lock(workspace, monkeypatch):
    original = workspace[0].storage.file_lock
    # Exercise the real OS lock without a five-second contention wait per case.
    monkeypatch.setattr(workspace[0].storage, "file_lock", lambda path: original(path, timeout_seconds=0))
    return original


@pytest.mark.parametrize("scope", ["integration", "section", "both", "manual"])
def test_serialization_refuses_held_state_lock_without_writes_or_execution(
        workspace, capsys, tmp_path, serialization_lock, scope):
    _, planning, _ = workspace
    assert invoke(workspace, capsys, *verify_args(
        workspace, "--section", SECTION, "--integration", "--", sys.executable, "-c", "pass"))[0] == 0
    receipts = planning / "implementation/verification"
    before = {path: path.read_bytes() for path in receipts.glob("*.json")}
    marker = tmp_path / "child-ran"
    selectors = [] if scope == "integration" else ["--section", SECTION]
    if scope in {"both", "manual"}:
        selectors.append("--integration")
    evidence = (["--source", "inspection", "--outcome", "passed", "--evidence", "Manual caller inspection"]
                if scope == "manual" else ["--", sys.executable, "-c",
                "import pathlib,sys; pathlib.Path(sys.argv[1]).touch(); raise SystemExit(3)", str(marker)])

    with serialization_lock(planning / "implementation/.mutable-state"):
        code, result = invoke(workspace, capsys, *verify_args(workspace, *selectors, *evidence))
        assert code == 1 and not result["success"]
        assert "Timed out waiting for state lock" in result["error"]
        assert {path: path.read_bytes() for path in receipts.glob("*.json")} == before
        assert not marker.exists()


def test_serialization_blocks_competing_verify_and_record_during_capture(
        workspace, capsys, monkeypatch, serialization_lock):
    forge, planning, _ = workspace
    capture = forge.verification._capture
    attempted = []

    def inspect_capture(*args):
        receipt = forge.verification.receipt_path(planning, SECTION)
        pending = receipt.read_bytes()
        assert json.loads(pending)["outcome"] == "pending"
        for command in (
            verify_args(workspace, "--section", SECTION, "--source", "inspection",
                        "--outcome", "passed", "--evidence", "Competing caller inspection"),
            record_args(workspace, "--verification-source", "inspection", "--verification-outcome",
                        "passed", "--verification", "Competing caller inspection"),
        ):
            code, result = invoke(workspace, capsys, *command)
            attempted.append(command[0])
            assert code == 1 and "Timed out waiting for state lock" in result["error"]
            assert receipt.read_bytes() == pending
        return capture(*args)

    monkeypatch.setattr(forge.verification, "_capture", inspect_capture)
    code, result = invoke(workspace, capsys, *verify_args(
        workspace, "--section", SECTION, "--integration", "--", sys.executable, "-c", "pass"))
    assert code == 0 and result["outcome"] == "passed"
    assert attempted == ["implement-verify", "implement-record-section"]
    assert forge.verification.integration_report(planning, workspace[2])["success"]


def test_serialization_keeps_other_plans_independent(workspace, capsys, tmp_path, monkeypatch, serialization_lock):
    forge, _, target = workspace
    other = passing_plan(tmp_path / "other-plan")
    capture = forge.verification._capture

    def inspect_capture(*args):
        other_workspace = forge, other, target
        code, result = invoke(other_workspace, capsys, *verify_args(
            other_workspace, "--source", "inspection", "--outcome", "passed",
            "--evidence", "Independent plan caller inspection"))
        assert code == 0 and result["outcome"] == "passed"
        return capture(*args)

    monkeypatch.setattr(forge.verification, "_capture", inspect_capture)
    assert invoke(workspace, capsys, *verify_args(workspace, "--", sys.executable, "-c", "pass"))[0] == 0
    assert forge.verification.integration_report(other, target)["success"]


@pytest.mark.parametrize("error", [KeyboardInterrupt, OSError])
def test_serialization_releases_lock_after_capture_error(workspace, capsys, monkeypatch, serialization_lock, error):
    forge, planning, target = workspace
    capture = forge.verification._capture

    def fail_capture(*args):
        raise error("Interrupted capture")

    monkeypatch.setattr(forge.verification, "_capture", fail_capture)
    args = verify_args(workspace, "--", sys.executable, "-c", "pass")
    if error is KeyboardInterrupt:
        with pytest.raises(KeyboardInterrupt):
            invoke(workspace, capsys, *args)
    else:
        assert invoke(workspace, capsys, *args)[0] == 1
    assert forge.verification.integration_report(planning, target)["outcome"] == "pending"
    monkeypatch.setattr(forge.verification, "_capture", capture)
    code, result = invoke(workspace, capsys, *args)
    assert code == 0 and result["outcome"] == "passed"


def test_serialization_covers_both_final_receipt_writes(workspace, capsys, monkeypatch, serialization_lock):
    forge, planning, _ = workspace
    write = forge.storage.write_json
    published = []

    def inspect_write(path, value):
        if path.parent == planning / "implementation/verification" and value.get("outcome") == "passed":
            with pytest.raises(TimeoutError):
                with serialization_lock(planning / "implementation/.mutable-state", timeout_seconds=0):
                    pass
            published.append(path.name)
        return write(path, value)

    monkeypatch.setattr(forge.storage, "write_json", inspect_write)
    code, result = invoke(workspace, capsys, *verify_args(
        workspace, "--section", SECTION, "--integration", "--", sys.executable, "-c", "pass"))
    assert code == 0 and result["outcome"] == "passed"
    assert published == [f"{SECTION}.json", "integration.json"]
