"""Opt-in project hooks: exact permission allowlist, record-backed context, Stop gate, install and self-test."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from forge_test_helpers import MANUAL_WAIVER
from test_compact_plan import SECTION, make_plan
from test_workflow_admission import two_sections

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def forge():
    from runtime_support import load_runtime
    return load_runtime(ROOT / "scripts/zagrosi_skills.py")


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A target with an admitted one-section plan; HOME and host config dirs point into tmp_path."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    root = tmp_path / "repo"
    planning = make_plan(root / ".planning")
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / "src/labels.py").write_text("def normalize(value):\n    return value.strip()\n", encoding="utf-8")
    (root / "tests/test_labels.py").write_text("def test_trim_edges():\n    assert True\n", encoding="utf-8")
    implementation = planning / "implementation"
    implementation.mkdir()
    (implementation / "zagrosi_implement_config.json").write_text(json.dumps({"target_dir": str(root)}), encoding="utf-8")
    (implementation / "zagrosi_implement_state.json").write_text(json.dumps({"completed_sections": {}}), encoding="utf-8")
    return root, planning


def cli(forge, capsys, *args, stdin: str | None = None, monkeypatch=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin.encode("utf-8")), encoding="utf-8"))
    code = forge.entrypoint.main(list(args))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def run_hook(forge, capsys, monkeypatch, hook, event, planning=None):
    args = ["hooks", "run", hook, *(["--planning-dir", str(planning)] if planning else [])]
    code, out, err = cli(forge, capsys, *args, stdin=json.dumps(event), monkeypatch=monkeypatch)
    return code, (json.loads(out) if out.strip() else None), err


def helper_command(forge, tail: str, interpreter: str = "python3") -> str:
    return f'{interpreter} "{forge.package.CLI_PATH}" {tail}'


@pytest.mark.parametrize("tail", ["status --path /work/.planning", "next-section --planning-dir /work/.planning",
                                  "resume --planning-dir '/work/my plan'", "team status --target-dir /work",
                                  "status"])
def test_permission_allows_exactly_the_read_only_helper_commands(forge, tail):
    assert forge.hooks.allows(helper_command(forge, tail))
    if " " not in str(forge.package.CLI_PATH):
        assert forge.hooks.allows(f"python3 {forge.package.CLI_PATH} {tail}")


@pytest.mark.parametrize("command", [
    'python3 "{helper}" implement-record-section --section s',
    'python3 "{helper}" postflight --phase implement',
    'python3 "{helper}" team start --task t',
    'python3 "{helper}" team',
    'python3 "{helper}" --pretty status --path x',
    'python3 "{helper}" status --path x; rm -rf build',
    'python3 "{helper}" status --path x && rm -rf build',
    'python3 "{helper}" status --path x || true',
    'python3 "{helper}" status --path x | tee out',
    'python3 "{helper}" status --path x > out',
    'python3 "{helper}" status --path x < in',
    'python3 "{helper}" status --path "$(rm -rf build)"',
    'python3 "{helper}" status --path `rm -rf build`',
    'python3 "{helper}" status --path x\nrm -rf build',
    'python3 "{helper}" status --path x &',
    'python3 "{helper}" status --path *',
    'python3 "{helper}" status --path ~/x',
    'python3 "{helper}" status # comment',
    'python3 "{helper}" status --path "x',
    'python3 "{helper}"\tstatus',
    'X=1 python3 "{helper}" status',
    'python3.12 "{helper}" status',
    'sh -c \'python3 "{helper}" status\'',
    'python3 "/elsewhere/scripts/zagrosi_skills.py" status',
    'python3 "scripts/zagrosi_skills.py" status',
    'python3 "{helper}"',
    '',
])
def test_permission_refuses_everything_else(forge, command):
    assert not forge.hooks.allows(command.format(helper=forge.package.CLI_PATH))


def test_posix_accepts_only_python3_and_no_backslashes(forge, monkeypatch):
    monkeypatch.setattr(forge.hooks.os, "name", "posix")
    for command in ("python {helper} status", "py -3 {helper} status", "python3 {helper} status --path x\\ y"):
        assert not forge.hooks.allows(command.format(helper=forge.package.CLI_PATH))


def test_windows_launchers_follow_the_documented_prefixes(forge, monkeypatch):
    monkeypatch.setattr(forge.hooks.os, "name", "nt")
    for interpreter in ("python3", "python", "py -3"):
        assert forge.hooks.allows(helper_command(forge, "status --path x", interpreter))
    assert not forge.hooks.allows(helper_command(forge, "status", "py"))
    assert not forge.hooks.allows(helper_command(forge, 'status --path "C:\\work\\"'))


def test_permission_event_answers_allow_or_no_decision(forge, capsys, monkeypatch):
    event = {"hook_event_name": "PermissionRequest", "tool_name": "Bash",
             "tool_input": {"command": helper_command(forge, "status --path /work")}}
    code, answer, _ = run_hook(forge, capsys, monkeypatch, "permission", event)
    assert (code, answer) == (0, {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                                         "decision": {"behavior": "allow"}}})
    for changed in ({"tool_name": "Write"}, {"hook_event_name": "PreToolUse"},
                    {"tool_input": {"command": helper_command(forge, "status; rm -rf x")}}, {"tool_input": "status"}):
        assert run_hook(forge, capsys, monkeypatch, "permission", {**event, **changed})[:2] == (0, None)


def test_context_hooks_answer_from_records(forge, project, capsys, monkeypatch):
    root, planning = project
    code, out, _ = cli(forge, capsys, "implement-progress", "--planning-dir", str(planning), "--section", SECTION,
                       "--stage", "green", "--command", "pytest", "--result", "1 passed")
    assert code == 0, out
    code, answer, _ = run_hook(forge, capsys, monkeypatch, "scope", {"hook_event_name": "UserPromptSubmit"}, planning)
    assert code == 0
    line = answer["hookSpecificOutput"]["additionalContext"]
    assert line.startswith(f"nicodeen scope: {SECTION} owns src/labels.py, tests/test_labels.py (run ")
    assert line.endswith(".planning).") and "\n" not in line
    compact = {"hook_event_name": "SessionStart", "source": "compact"}
    code, answer, _ = run_hook(forge, capsys, monkeypatch, "compact", compact, planning)
    brief = answer["hookSpecificOutput"]["additionalContext"]
    assert answer["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert f"- Section: {SECTION} (stage green)" in brief
    assert f"- Next action: review {SECTION}" in brief
    assert "- Owned files: src/labels.py, tests/test_labels.py" in brief
    assert "- Open rulings: none recorded" in brief and len(brief) <= forge.hooks.BRIEF_LIMIT
    code, out, _ = cli(forge, capsys, "resume", "--planning-dir", str(planning))
    assert code == 0 and json.loads(out)["brief"] == brief
    assert run_hook(forge, capsys, monkeypatch, "compact", {**compact, "source": "startup"}, planning)[:2] == (0, None)


def block_section(forge, capsys, planning, reason="REQ-001 contradicts the caller contract."):
    code, out, _ = cli(forge, capsys, "implement-progress", "--planning-dir", str(planning), "--section", SECTION,
                       "--stage", "blocked", "--reason", reason, "--requirement", "REQ-001")
    assert code == 0, out
    return reason


def test_status_payload_matches_the_status_command(forge, project, capsys):
    root, planning = project

    def printed() -> dict:
        code, out, _ = cli(forge, capsys, "status", "--full-output", "--path", str(planning))
        assert code == 0, out
        return json.loads(out)

    assert printed() == json.loads(json.dumps(forge.status.status_payload(str(planning))))
    block_section(forge, capsys, planning)
    payload = printed()
    assert SECTION in payload["unproven_sections"]
    assert payload == json.loads(json.dumps(forge.status.status_payload(str(planning))))


def test_unproven_sections_wait_for_the_users_ruling(forge, project, capsys, monkeypatch):
    root, planning = project
    reason = block_section(forge, capsys, planning)
    # A stale integration receipt waits too: the run cannot finish before the user rules.
    (planning / "implementation/verification").mkdir()
    (planning / "implementation/verification/integration.json").write_text("{}", encoding="utf-8")
    stop = {"hook_event_name": "Stop", "stop_hook_active": False}
    note = f"nicodeen: unproven sections wait for the user's ruling: {SECTION} (blocked)."
    assert run_hook(forge, capsys, monkeypatch, "stop", stop, planning)[:2] == (0, {"systemMessage": note})
    code, answer, _ = run_hook(forge, capsys, monkeypatch, "scope", {"hook_event_name": "UserPromptSubmit"}, planning)
    line = answer["hookSpecificOutput"]["additionalContext"]
    assert line.startswith(f"nicodeen scope: {SECTION} owns ") and line.endswith(", blocked and unproven until the user rules.")
    compact = {"hook_event_name": "SessionStart", "source": "compact"}
    brief = run_hook(forge, capsys, monkeypatch, "compact", compact, planning)[1]["hookSpecificOutput"]["additionalContext"]
    assert f"- Section: {SECTION} (stage blocked)" in brief and f"- Next action: stop: {SECTION} is unproven" in brief
    assert f"- Open rulings: unproven {SECTION} blocked: {reason} [REQ-001]" in brief


def test_hooks_stay_silent_without_a_run_and_never_exit_two(forge, tmp_path, capsys, monkeypatch):
    for hook, event in (("scope", {"hook_event_name": "UserPromptSubmit"}),
                        ("compact", {"hook_event_name": "SessionStart", "source": "compact"}),
                        ("stop", {"hook_event_name": "Stop"})):
        assert run_hook(forge, capsys, monkeypatch, hook, event, tmp_path / "missing")[:2] == (0, None)
        assert run_hook(forge, capsys, monkeypatch, hook, event, tmp_path)[:2] == (0, None)
    code, out, err = cli(forge, capsys, "hooks", "run", "scope", "--planning-dir", str(tmp_path),
                         stdin="not json", monkeypatch=monkeypatch)
    assert (code, out) == (1, "") and err.startswith("nicodeen scope hook:")
    code, out, _ = cli(forge, capsys, "resume", "--planning-dir", str(tmp_path))
    assert code == 1 and json.loads(out)["error_code"] == "no-forge-run"


def test_open_rulings_name_findings_pending_gates_and_debug_cases(forge):
    payload = {"whole_change_review": {"state": "fixing", "notes": ["Whole-change findings: F1 races.",
                                                                    "Whole-change rulings: m: fixed"]},
               "resume": {"section": "s1", "verification_pending": True, "blocking_gates": ["tests"]},
               "debug": {"state": "awaiting_user", "next_action": "follow the user's ruling"},
               "unproven_sections": {"s2": {"outcome": "disputed", "reason": "REQ-002 contradicts REQ-001.",
                                            "evidence": {"requirement": "REQ-002"}}}}
    assert forge.hooks._open_rulings(payload) == [
        "whole-change Whole-change findings: F1 races.",
        "s1: completion pending verification; blocking gates: tests",
        "debug case awaiting_user: follow the user's ruling",
        "unproven s2 disputed: REQ-002 contradicts REQ-001. [REQ-002]"]
    assert forge.hooks._open_rulings({"whole_change_review": {"state": "done", "notes": ["Whole-change findings: x"]}}) == []


def test_stop_gate_blocks_unrecorded_work_once_with_the_postflight_command(forge, project, capsys, monkeypatch):
    root, planning = project
    stop = {"hook_event_name": "Stop", "stop_hook_active": False}
    assert run_hook(forge, capsys, monkeypatch, "stop", stop, planning)[:2] == (0, None)
    cli(forge, capsys, "implement-progress", "--planning-dir", str(planning), "--section", SECTION,
        "--stage", "green", "--command", "pytest", "--result", "1 passed")
    receipts = planning / "implementation/verification"
    receipts.mkdir()
    # Integration, mutation and compatibility receipts share the folder; only plan sections count.
    for name in ("integration", "mutation", f"{SECTION}-compatibility"):
        (receipts / f"{name}.json").write_text("{}", encoding="utf-8")
    code, answer, _ = run_hook(forge, capsys, monkeypatch, "stop", stop, planning)
    postflight = forge.actions.implementation_commands(planning)["commands"]["postflight"]
    assert code == 0 and answer["decision"] == "block"
    assert f"unrecorded sections: {SECTION}; stale receipts: integration" in answer["reason"]
    assert answer["reason"].endswith(forge.output.shell_command(postflight))
    assert run_hook(forge, capsys, monkeypatch, "stop", {**stop, "stop_hook_active": True}, planning)[:2] == (0, None)


def test_stop_gate_blocks_a_completion_status_no_longer_counts(forge, project, capsys, monkeypatch):
    root, planning = project
    cli(forge, capsys, "implement-record-section", "--sections-dir", str(planning / "sections"), "--target-dir",
        str(root), "--section", SECTION, "--review-status", "pass", "--verification-outcome", "passed",
        "--verification-source", "attestation", "--verification", "uv run pytest tests/test_labels.py",
        *MANUAL_WAIVER, "--flight", "off")
    # An attested completion leaves no receipt and no progress event: only the saved record shows the work.
    assert not (planning / "implementation/verification").exists()
    assert not (planning / "implementation/nicodeen-progress.json").exists()
    assert forge.state.implementation_recording_status(planning, target_dir=root)["recorded_sections"] == [SECTION]
    # Revising the section's contract invalidates the completion, so status lists the section as remaining again.
    contract = planning / "sections" / f"{SECTION}.md"
    contract.write_text(contract.read_text(encoding="utf-8").replace(
        "without case changes", "without case changes or new imports"), encoding="utf-8")
    recording = forge.state.implementation_recording_status(planning, target_dir=root)
    assert recording["invalid_completed_sections"] == recording["remaining_sections"] == [SECTION]
    code, answer, _ = run_hook(forge, capsys, monkeypatch, "stop", {"hook_event_name": "Stop"}, planning)
    assert code == 0 and answer is not None and answer["decision"] == "block"
    assert f"unrecorded sections: {SECTION}" in answer["reason"]


def test_stop_gate_waits_for_whole_change_rulings_on_deferred_reviews(forge, tmp_path, capsys, monkeypatch):
    root = tmp_path / "repo"
    planning, second = two_sections(root / ".planning"), "section-02-consumer"
    stop = {"hook_event_name": "Stop"}
    code, out, _ = cli(forge, capsys, "implement-setup", "--sections-dir", str(planning / "sections"),
                       "--target-dir", str(root), "--flight", "off")
    assert code == 0, out
    for section in (SECTION, second):
        code, out, _ = cli(forge, capsys, "implement-record-section", "--sections-dir", str(planning / "sections"),
                           "--target-dir", str(root), "--section", section, "--review-status", "deferred",
                           "--verification-outcome", "passed", "--verification-source", "attestation",
                           "--verification", "pytest -q", *MANUAL_WAIVER, "--flight", "off")
        assert code == 0, out
        if section == SECTION:  # Mid-run, the whole-change review is not due yet.
            assert run_hook(forge, capsys, monkeypatch, "stop", stop, planning)[:2] == (0, None)
    code, out, _ = cli(forge, capsys, "implement-verify", "--planning-dir", str(planning), "--target-dir", str(root),
                       "--source", "attestation", "--outcome", "passed", "--evidence", "Suite passed")
    assert code == 0, out
    # Every section is recorded and the integration receipt passes, but no section review saw the deferred ones.
    code, answer, _ = run_hook(forge, capsys, monkeypatch, "stop", stop, planning)
    assert code == 0 and answer is not None and answer["decision"] == "block"
    assert f"(whole-change rulings must declare Reviewed: {SECTION}, {second})" in answer["reason"]
    code, out, _ = cli(forge, capsys, "implement-progress", "--planning-dir", str(planning), "--section", second,
                       "--stage", "review", "--notes",
                       f"Whole-change rulings: claude-opus-5-5: Reviewed: {SECTION}, {second}. No findings.")
    assert code == 0, out
    assert run_hook(forge, capsys, monkeypatch, "stop", stop, planning)[:2] == (0, None)


def install(forge, capsys, root, planning, host, *extra):
    code, out, _ = cli(forge, capsys, "hooks", "install", "--host", host, "--target-dir", str(root),
                       "--planning-dir", str(planning), *extra)
    return code, json.loads(out)


def test_claude_install_merges_reinstalls_and_uninstalls_only_forge_entries(forge, project, capsys):
    root, planning = project
    settings = root / ".claude/settings.json"
    settings.parent.mkdir()
    user_hook = {"matcher": "Bash", "hooks": [{"type": "command", "command": "./audit.sh"}]}
    original = {"permissions": {"allow": ["Bash(ls *)"]}, "hooks": {"PermissionRequest": [user_hook]}, "model": "x"}
    settings.write_text(json.dumps(original), encoding="utf-8")
    code, dry = install(forge, capsys, root, planning, "claude", "--dry-run")
    assert code == 0 and dry["dry_run"] and not dry["written"]
    assert json.loads(settings.read_text(encoding="utf-8")) == original
    code, payload = install(forge, capsys, root, planning, "claude")
    assert payload["written"] and settings.read_text(encoding="utf-8") == payload["content"] == dry["content"]
    written = json.loads(payload["content"])
    assert written["permissions"] == original["permissions"] and written["model"] == "x"
    assert written["hooks"]["PermissionRequest"][0] == user_hook
    assert sorted(written["hooks"]) == ["PermissionRequest", "SessionStart", "UserPromptSubmit"]
    handler = written["hooks"]["SessionStart"][0]["hooks"][0]
    assert written["hooks"]["SessionStart"][0]["matcher"] == "compact"
    assert handler["command"] == forge.command_args.INTERPRETER
    assert handler["args"] == ["-I", "-c", forge.hooks.LAUNCHER, str(forge.package.CLI_PATH), "hooks", "run",
                               "compact", "--planning-dir", str(planning)]
    code, again = install(forge, capsys, root, planning, "claude", "--stop-gate")
    assert again["replaced_forge_entries"] == 3
    hooks = json.loads(settings.read_text(encoding="utf-8"))["hooks"]
    assert [len(hooks[event]) for event in ("PermissionRequest", "SessionStart", "UserPromptSubmit", "Stop")] == [2, 1, 1, 1]
    code, out, _ = cli(forge, capsys, "hooks", "uninstall", "--host", "claude", "--target-dir", str(root))
    assert code == 0 and json.loads(out)["removed_forge_entries"] == 4
    assert json.loads(settings.read_text(encoding="utf-8")) == original


def test_install_and_uninstall_replace_entries_a_forge_era_install_wrote(forge, project, capsys):
    """Entries naming the old plugin's helper path still count: the helper's name did not change."""
    root, planning = project
    settings = root / ".claude/settings.json"
    settings.parent.mkdir()
    helper = "/home/u/.claude/plugins/cache/zagrosi/zagrosi-forge/0.7.34/scripts/zagrosi_skills.py"
    old = {"type": "command", "command": "python3",
           "args": ["-I", "-c", forge.hooks.LAUNCHER, helper, "hooks", "run", "scope", "--planning-dir", str(planning)]}
    settings.write_text(json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [old]}]}}), encoding="utf-8")
    code, payload = install(forge, capsys, root, planning, "claude")
    assert code == 0 and payload["replaced_forge_entries"] == 1 and helper not in payload["content"], payload
    code, out, _ = cli(forge, capsys, "hooks", "uninstall", "--host", "claude", "--target-dir", str(root))
    assert code == 0 and json.loads(out)["removed_forge_entries"] == 3


def test_codex_install_writes_project_hooks_json_with_regex_matchers(forge, project, capsys):
    root, planning = project
    code, payload = install(forge, capsys, root, planning, "codex")
    hooks = json.loads((root / ".codex/hooks.json").read_text(encoding="utf-8"))["hooks"]
    assert code == 0 and payload["written"] and "trust" in payload["next_steps"][0]
    assert hooks["PermissionRequest"][0]["matcher"] == "^Bash$" and hooks["SessionStart"][0]["matcher"] == "^compact$"
    command = hooks["UserPromptSubmit"][0]["hooks"][0]["command"]
    assert command == forge.output.pretty_command(forge.hooks.hook_argv("scope", planning))
    assert "Stop" not in hooks and not (root / ".claude").exists()


def test_install_refuses_user_config_missing_projects_and_unreadable_files(forge, project, capsys, tmp_path,
                                                                           monkeypatch):
    root, planning = project
    configured = tmp_path / "configured"
    configured.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(configured / ".claude"))
    monkeypatch.setenv("CODEX_HOME", str(configured / ".codex"))
    for target in (tmp_path / "home", configured):  # The home default stays refused beside a configured one.
        for host, folder in (("claude", ".claude"), ("codex", ".codex")):
            code, payload = install(forge, capsys, target, planning, host)
            assert code == 1 and "user" in payload["error"] and not (target / folder).exists()
    code, payload = install(forge, capsys, tmp_path / "typo", planning, "claude")
    assert code == 1 and "No project directory" in payload["error"] and not (tmp_path / "typo").exists()
    (root / ".claude").mkdir()
    (root / ".claude/settings.json").write_text("{\n  // comment\n}\n", encoding="utf-8")
    code, payload = install(forge, capsys, root, planning, "claude")
    assert code == 1 and (root / ".claude/settings.json").read_text(encoding="utf-8") == "{\n  // comment\n}\n"


@pytest.mark.parametrize("host, linked", [("claude", ".claude"), ("codex", ".codex"), ("claude", "target"),
                                          ("codex", "ancestor")])
def test_install_refuses_a_symbolic_link_anywhere_on_the_settings_path(forge, project, capsys, tmp_path, host, linked):
    root, planning = project
    real = tmp_path / "real"
    (real / "repo").mkdir(parents=True)
    link, target = {".claude": (root / ".claude", root), ".codex": (root / ".codex", root),
                    "target": (tmp_path / "linked-repo", tmp_path / "linked-repo"),
                    "ancestor": (tmp_path / "linked-parent", tmp_path / "linked-parent" / "repo")}[linked]
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks unavailable")
    before = sorted(real.rglob("*"))
    code, payload = install(forge, capsys, target, planning, host)
    assert code == 1 and "symbolic link" in payload["error"] and sorted(real.rglob("*")) == before


def test_install_and_self_test_refuse_a_folder_that_holds_no_forge_run(forge, project, capsys, tmp_path):
    root, planning = project
    empty = tmp_path / "not-a-run"
    empty.mkdir()
    code, payload = install(forge, capsys, root, empty, "claude")
    assert code == 1 and payload["error_code"] == "no-forge-run" and "--planning-dir" in payload["next_action"]
    assert not (root / ".claude").exists()
    assert install(forge, capsys, root, planning, "claude")[0] == 0
    shutil.rmtree(planning)  # A moved or deleted run leaves hooks that only ever stay silent.
    code, out, _ = cli(forge, capsys, "hooks", "self-test", "--host", "claude", "--target-dir", str(root))
    payload = json.loads(out)
    assert code == 1 and payload["error_code"] == "no-forge-run" and "hooks install" in payload["next_action"]


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_self_test_runs_each_installed_hook_and_flags_edits(forge, project, capsys, host):
    root, planning = project
    install(forge, capsys, root, planning, host, "--stop-gate")
    code, out, _ = cli(forge, capsys, "hooks", "self-test", "--host", host, "--target-dir", str(root))
    report = json.loads(out)
    assert code == 0, report
    assert {item["hook"]: item["passed"] for item in report["hooks"]} == dict.fromkeys(
        ("permission", "compact", "scope", "stop"), True)
    path = root / (".claude/settings.json" if host == "claude" else ".codex/hooks.json")
    document = json.loads(path.read_text(encoding="utf-8"))
    handler = document["hooks"]["UserPromptSubmit"][0]["hooks"][0]
    handler["timeout"] = 5
    path.write_text(json.dumps(document), encoding="utf-8")
    code, out, _ = cli(forge, capsys, "hooks", "self-test", "--host", host, "--target-dir", str(root))
    report = json.loads(out)
    assert code == 1 and [item["hook"] for item in report["hooks"] if not item["passed"]] == ["scope"]
    cli(forge, capsys, "hooks", "uninstall", "--host", host, "--target-dir", str(root))
    code, out, _ = cli(forge, capsys, "hooks", "self-test", "--host", host, "--target-dir", str(root))
    assert code == 1 and json.loads(out)["missing"] == ["compact", "permission", "scope"]


def test_launcher_turns_a_missing_helper_into_a_non_blocking_error(forge, tmp_path):
    result = subprocess.run([sys.executable, "-I", "-c", forge.hooks.LAUNCHER, str(tmp_path / "gone.py"),
                             "hooks", "run", "scope"], input="{}", capture_output=True, text=True, timeout=60)
    assert result.returncode == 1 and "FileNotFoundError" in result.stderr


def test_plugins_ship_no_hooks():
    for manifest in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json"):
        assert "hooks" not in json.loads((ROOT / manifest).read_text(encoding="utf-8"))
    assert not (ROOT / "hooks").exists()
    assert not any(name in os.listdir(ROOT / ".claude-plugin") for name in ("hooks.json", "hooks"))
