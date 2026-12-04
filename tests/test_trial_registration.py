"""Writers register only the plugin under test, get no other CLI's sign-in, and trial prompts name that plugin."""
import json
import os
import subprocess
import sys
import time

import pytest

from test_coding_trials import trials
from test_trial_hosts import fake_claude

from coding_trial_runner import (ClaudeTelemetry, changed_names, credentials, executable_path, registration,
                                 writer_environment)
import plugin_layout

BUILTIN = {"name": "hooks-helper", "path": "/opt/claude/plugins/hooks-helper", "source": "hooks-helper@builtin"}
CAVEMAN = {"name": "caveman", "path": "/home/operator/caveman", "source": "caveman@caveman"}
SUBSCRIPTION = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "max"}
# A fake writer signed in as FAKE_AUTH says, or with a subscription, that keeps a copy of the runner's group marker,
# announces the registration in FAKE_INIT, then works for a minute unless stopped.
REGISTERED_WRITER = r'''
import json, os, shutil, sys, time
if sys.argv[1:] == ["--version"]:
    sys.exit(print("2.1.322 (Claude Code)"))
if sys.argv[1:] == ["auth", "status"]:
    sys.exit(print(os.environ.get("FAKE_AUTH") or json.dumps({**SUBSCRIPTION, "email": "someone@example.com"})))
sys.stdin.read()
shutil.copy("../runner.pid", "../runner.pid.seen")
print(json.dumps({"type": "system", "subtype": "init", "tools": ["Read"], **json.loads(os.environ["FAKE_INIT"])}),
      flush=True)
time.sleep(60)
'''


def init(*plugins):
    return {"type": "system", "subtype": "init", "tools": ["Read"], "plugins": list(plugins),
            "apiKeySource": "none", "output_style": "default"}


def test_registration_lists_unexpected_plugins(tmp_path):
    root = tmp_path / "plugin"
    root.mkdir()
    inline = {"name": "nicodeen", "path": str(root), "source": "nicodeen@inline"}
    assert registration(init(BUILTIN, inline), str(root)) == {
        "plugins": ["hooks-helper", "nicodeen"], "unexpected_plugins": [], "api_key_source": "none",
        "output_style": "default"}
    # The plain arm loads no plugin, so its inline plugin would be unexpected.
    assert registration(init(BUILTIN, inline), None)["unexpected_plugins"] == ["nicodeen"]
    operator = {"name": "caveman", "path": str(tmp_path / "caveman"), "source": "caveman@caveman"}
    assert registration(init(BUILTIN, inline, operator), str(root))["unexpected_plugins"] == ["caveman"]
    assert registration({"type": "system", "subtype": "init"}, None) == {
        "plugins": [], "unexpected_plugins": [], "api_key_source": None, "output_style": None}
    telemetry = ClaudeTelemetry(str(root))
    assert telemetry.summary()["registration"] is None
    telemetry.observe(init(BUILTIN, inline), 0)
    assert telemetry.summary()["registration"]["plugins"] == ["hooks-helper", "nicodeen"]


def test_malformed_plugin_entries_are_unexpected():
    assert registration(init(BUILTIN, "caveman@caveman"), None)["unexpected_plugins"] == ["caveman@caveman"]
    for listed in (1, True, {"caveman": {}}):
        found = registration({**init(), "plugins": listed}, None)
        assert found["unexpected_plugins"] == found["plugins"] == [str(listed)]
    telemetry = ClaudeTelemetry()
    telemetry.observe({**init(), "plugins": 1}, 0)
    assert telemetry.summary()["registration"]["unexpected_plugins"] == ["1"]


def test_registration_matches_a_linked_plugin_root(tmp_path):
    root = tmp_path / "plugin"
    root.mkdir()
    try:
        (tmp_path / "linked").symlink_to(root, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks unavailable")
    inline = {"name": "nicodeen", "path": str(tmp_path / "linked"), "source": "nicodeen@inline"}
    assert registration(init(BUILTIN, inline), str(root))["unexpected_plugins"] == []


def test_stop_reason_names_why_a_writer_cannot_count(tmp_path):
    root = tmp_path / "plugin"
    root.mkdir()
    inline = {"name": "nicodeen", "path": str(root), "source": "nicodeen@inline"}
    assert ClaudeTelemetry(str(root)).stop_reason(True) is None
    for plugins, plugin_root, reason in (
            ((BUILTIN, inline), str(root), None), ((BUILTIN,), None, None),
            ((BUILTIN,), str(root), "Stopped: the writer did not register the trial's plugin"),
            ((BUILTIN, inline), None, "Stopped: the writer registered unexpected plugins: nicodeen"),
            ((BUILTIN, CAVEMAN), str(root), "Stopped: the writer registered unexpected plugins: caveman")):
        telemetry = ClaudeTelemetry(plugin_root)
        telemetry.observe(init(*plugins), 0)
        assert telemetry.stop_reason(True) == reason
    for source in ("ANTHROPIC_API_KEY", None):
        keyed = ClaudeTelemetry(str(root))
        keyed.observe({**init(BUILTIN, inline), "apiKeySource": source}, 0)
        assert keyed.stop_reason() is None
        assert keyed.stop_reason(True) == f"Stopped: the writer's API key source is {source!r}, not a subscription sign-in"


def run_writer(tmp_path, monkeypatch, fields, flags, environment=()):
    """Run the runner on the fake writer with only the given settings among credential ones; the finished runner."""
    for name in credentials(os.environ):
        monkeypatch.delenv(name)
    for name, value in dict(environment).items():
        monkeypatch.setenv(name, value)
    workspace = tmp_path / "trial/workspace"
    workspace.mkdir(parents=True)
    executable, _ = fake_claude(tmp_path)
    (tmp_path / "fake_claude.py").write_text(f"SUBSCRIPTION = {SUBSCRIPTION!r}\n" + REGISTERED_WRITER)
    monkeypatch.setenv("FAKE_INIT", json.dumps(fields))
    return subprocess.run([sys.executable, str(trials.ROOT / "tools/coding_trial_runner.py"), "--host", "claude",
                           "--model", "model", "--effort", "high", "--claude", str(executable), *flags],
                          cwd=workspace, input="task", capture_output=True, text=True, timeout=50)


@pytest.mark.skipif(os.name == "nt", reason="The fake writer uses a POSIX executable script")
@pytest.mark.parametrize(("fields", "flags", "stopped"), [
    ({"apiKeySource": "none", "plugins": [CAVEMAN]}, [], "unexpected plugins: caveman"),
    ({"apiKeySource": "ANTHROPIC_API_KEY", "plugins": [BUILTIN]}, ["--subscription-only"],
     "API key source is 'ANTHROPIC_API_KEY'")])
def test_runner_stops_a_writer_it_cannot_count(tmp_path, monkeypatch, fields, flags, stopped):
    start = time.monotonic()
    result = run_writer(tmp_path, monkeypatch, fields, flags)
    # The writer exits on SIGTERM; the runner kills it only after a 10-second grace period.
    assert result.returncode == 1 and time.monotonic() - start < 8, result.stderr
    assert stopped in result.stderr
    telemetry = json.loads((tmp_path / "trial/telemetry.json").read_text())
    found = telemetry["registration"]
    assert telemetry["returncode"] == 1 and stopped in found["error"]
    assert found["api_key_source"] == fields["apiKeySource"]
    assert found["unexpected_plugins"] == [plugin["name"] for plugin in fields["plugins"] if plugin is CAVEMAN]
    assert telemetry.get("sign_in") == (SUBSCRIPTION if flags else None)
    assert "someone@example.com" not in (tmp_path / "trial/telemetry.json").read_text()
    # The runner names its process group while the writer works and removes the marker when it ends.
    assert (tmp_path / "trial/runner.pid.seen").read_text() == f"{os.getpgrp()}\n"
    assert not (tmp_path / "trial/runner.pid").exists()


@pytest.mark.skipif(os.name == "nt", reason="The fake writer uses a POSIX executable script")
@pytest.mark.parametrize(("environment", "flags", "refused"), [
    ({"ANTHROPIC_BASE_URL": "https://gateway.example"}, ["--subscription-only"],
     "credential settings are set: ANTHROPIC_BASE_URL"),
    ({"FAKE_AUTH": json.dumps({**SUBSCRIPTION, "authMethod": "apiKey"})}, ["--subscription-only"],
     "the CLI is signed in with 'apiKey' through 'firstParty', not a claude.ai subscription"),
    ({}, ["--claude-version", "2.1.999"], "the CLI reports '2.1.322 (Claude Code)', not 2.1.999")])
def test_runner_refuses_a_writer_before_launch(tmp_path, monkeypatch, environment, flags, refused):
    result = run_writer(tmp_path, monkeypatch, {"apiKeySource": "none", "plugins": [BUILTIN]}, flags, environment)
    assert result.returncode == 1 and result.stderr == f"Stopped before launch: {refused}\n"
    telemetry = json.loads((tmp_path / "trial/telemetry.json").read_text())
    assert telemetry["returncode"] == 1 and telemetry["registration"]["error"] == f"Stopped before launch: {refused}"
    assert not (tmp_path / "trial/agent-events.jsonl").exists() and not (tmp_path / "trial/runner.pid").exists()
    assert "someone@example.com" not in (tmp_path / "trial/telemetry.json").read_text()


def test_claude_writers_get_no_codex_sign_in_or_openai_credentials():
    inherited = {"PATH": "/bin", "OPENAI_API_KEY": "key", "OPENAI_BASE_URL": "https://proxy",
                 "CODEX_HOME": "/home/.codex", "CODEX_COMPANION_SESSION_ID": "session"}
    environment, removed = writer_environment("claude", inherited)
    assert removed == ["CODEX_COMPANION_SESSION_ID", "CODEX_HOME", "OPENAI_API_KEY", "OPENAI_BASE_URL"]
    # A Codex CLI on PATH finds no sign-in, so a writer cannot start model runs outside the trial's budget.
    assert environment == {"PATH": "/bin", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CODEX_HOME": os.devnull}
    assert writer_environment("claude", {"PATH": "/bin"})[0]["CODEX_HOME"] == os.devnull
    assert writer_environment("codex", inherited) == (inherited, [])


def test_claude_writers_do_not_inherit_the_launching_folder():
    inherited = {"PATH": "/bin", "PWD": "/checkouts/nicodeen", "OLDPWD": "/checkouts"}
    environment, removed = writer_environment("claude", inherited)
    # A writer runs in its workspace; the launching shell's folders could name the checkout, and so the arm.
    assert removed == ["OLDPWD", "PWD"] and not {"PWD", "OLDPWD"} & environment.keys()
    assert writer_environment("codex", inherited) == (inherited, [])


def test_claude_writers_get_no_paths_into_the_launching_folder(tmp_path):
    folder, home = tmp_path / "checkout", tmp_path / "home"
    inherited = {"PWD": str(folder), "HOME": str(home), "VIRTUAL_ENV": str(folder / ".venv"), "VSCODE_CWD": str(folder),
                 "INIT_CWD": str(folder), "TOOLS": os.pathsep.join([str(folder / "bin"), str(home / "bin")]),
                 "PATH": os.pathsep.join([str(folder / ".venv/bin"), str(home / ".local/bin"), str(tmp_path / "bin")]),
                 "CLAUDE_CONFIG_DIR": str(folder / ".claude"), "NOTE": "checkout"}
    environment, removed = writer_environment("claude", inherited)
    # Paths into the folder the matrix was launched from could name the checkout, and so the arm.
    assert removed == ["INIT_CWD", "PWD", "VIRTUAL_ENV", "VSCODE_CWD"]
    assert environment["PATH"] == os.pathsep.join([str(home / ".local/bin"), str(tmp_path / "bin")])
    assert (environment["TOOLS"], environment["NOTE"], environment["HOME"]) == (str(home / "bin"), "checkout", str(home))
    assert environment["CLAUDE_CONFIG_DIR"] == str(folder / ".claude")
    # Launched from the home folder or above it, every path under home would go, the CLI's own included: none does.
    environment, removed = writer_environment("claude", {**inherited, "PWD": str(tmp_path)})
    assert removed == ["PWD"] and environment["VIRTUAL_ENV"] == str(folder / ".venv")
    assert writer_environment("codex", inherited) == (inherited, [])


def test_claude_writers_keep_paths_into_their_own_workspace(tmp_path):
    folder = tmp_path / "checkout"
    workspace = folder / "matrix/trial/workspace"
    inherited = {"PWD": str(folder), "HOME": str(tmp_path / "home"), "PYTHONPATH": str(workspace / "src"),
                 "PATH": os.pathsep.join([str(folder / ".venv/bin"), "/usr/bin"])}
    # A matrix under the launching folder keeps the harness's own paths into the workspace, whatever the layout.
    environment, removed = writer_environment("claude", inherited, str(workspace))
    assert (environment["PYTHONPATH"], environment["PATH"], removed) == (str(workspace / "src"), "/usr/bin", ["PWD"])
    # A trimmed list is named among the changed variables, so the record shows the writer's PATH differed.
    assert changed_names(inherited, environment) == ["PATH"]


@pytest.mark.skipif(os.name == "nt", reason="The fake writer uses a POSIX executable script")
def test_runner_starts_a_cli_found_only_through_a_path_entry_writers_do_not_get(tmp_path, monkeypatch):
    path = os.pathsep.join([str(tmp_path), os.environ["PATH"]])
    result = run_writer(tmp_path, monkeypatch, {"apiKeySource": "none", "plugins": [CAVEMAN]}, ["--claude", "claude"],
                        {"PWD": str(tmp_path), "PATH": path})
    # The writer started, from the CLI the version check ran, and the runner then stopped it for its plugin.
    assert result.returncode == 1 and "unexpected plugins: caveman" in result.stderr, result.stderr
    telemetry = json.loads((tmp_path / "trial/telemetry.json").read_text())
    assert telemetry["changed_environment"] == ["PATH"] and telemetry["command"][0] == str(tmp_path / "claude")


@pytest.mark.skipif(os.name == "nt", reason="The fake CLI is a POSIX executable script")
def test_a_cli_named_by_a_relative_path_keeps_its_place(tmp_path, monkeypatch):
    cli = tmp_path / "bin/claude"
    cli.parent.mkdir()
    cli.write_text("#!/bin/sh\n")
    cli.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    # A child started in another folder, such as a writer's workspace, runs the file the check found.
    found = executable_path("./bin/claude")
    assert os.path.isabs(found) and os.path.samefile(found, cli)
    assert executable_path("no-such-claude-cli") == "no-such-claude-cli"


def test_prompts_name_the_plugin(tmp_path):
    name = plugin_layout.plugin(trials.ROOT)
    assert name == "nicodeen"
    trials.prepare(tmp_path / "current", "summary", "lean")
    trials.prepare(tmp_path / "plain", "summary", "lean", plain_agent=True)
    current = (tmp_path / "current/prompt.md").read_text()
    plain = (tmp_path / "plain/prompt.md").read_text()
    assert f"Use {name} at lean depth from {trials.ROOT};" in current and f"applicable {name} skills" in current
    assert f"Do not read or invoke {name} skills/tools." in plain and f"Use {name}" not in plain
    assert f"applicable {name} skills" not in plain
    assert "Forge" not in current + plain
