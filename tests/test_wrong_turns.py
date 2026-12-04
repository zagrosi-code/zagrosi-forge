"""The wrong-turn judge stays blind to the arm, keeps its prompt and model, and reports counts per run and arm."""
import hashlib
import importlib.util
import json
import ntpath
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from test_coding_trials import trials

import coding_trial_judge
from coding_trial_decision import decide
from coding_trial_judge import (BATCH_STEPS, INTENT_CHARS, PROMPT_VERSION, credentials, judge_trial, parse_verdicts,
                                 step_line)
from coding_trial_steps import RESULT_CHARS
import session_break_evidence

spec = importlib.util.spec_from_file_location("trial_matrix", trials.ROOT / "tools/trial_matrix.py")
matrix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(matrix)
posix_only = pytest.mark.skipif(os.name == "nt", reason="The fake judge is a POSIX executable script")

SUBSCRIPTION = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "max"}
REGISTERED = {"plugins": [], "unexpected_plugins": [], "api_key_source": "none", "output_style": "default"}
# Reports a subscription sign-in (FAKE_AUTH replaces it) and labels step 2 a redo and every other step on track;
# "invalid" leaves one step out, "list" replies with a list, "fail" exits 1 with the CLI's error object and "hang"
# prints part of a reply, then stalls.
FAKE_JUDGE = r'''
import json, os, sys, time
if sys.argv[1:] == ["--version"]:
    if os.environ.get("FAKE_JUDGE_VERSION") == "fail":
        sys.exit("claude: command failed")
    # "update" reports a newer CLI once a judge call has run, as after an update midway through a run.
    updated = os.environ.get("FAKE_JUDGE_VERSION") == "update" and os.path.exists(os.environ["FAKE_JUDGE_LOG"])
    sys.exit(print("2.1.323 (Claude Code)" if updated else "2.1.322 (Claude Code)"))
if sys.argv[1:] == ["auth", "status"]:
    sys.exit(print(os.environ.get("FAKE_AUTH") or json.dumps({**SUBSCRIPTION, "email": "someone@example.com"})))
prompt = sys.stdin.read()
with open(os.environ["FAKE_JUDGE_LOG"], "a") as handle:
    handle.write(json.dumps({"argv": sys.argv[1:], "files": os.listdir("."), "prompt": prompt}) + "\n")
mode = os.environ.get("FAKE_JUDGE_MODE")
if mode == "list":
    sys.exit(print("[]"))
if mode == "fail":
    print(json.dumps({"type": "result", "is_error": True, "subtype": "error_during_execution",
                      "result": "Credit balance is too low"}))
    sys.exit(1)
if mode == "hang":
    print('{"type": "result", "partial": "naïve', flush=True)
    time.sleep(30)
numbers = [int(line.split()[2]) for line in prompt.splitlines() if line.startswith("### Step ")]
rows = [{"step": n, "verdict": "wrong_turn", "kind": "redo", "reason": "Reran the unchanged failing tests."} if n == 2
        else {"step": n, "verdict": "on_track"} for n in numbers]
if mode == "invalid":
    rows = rows[1:]
print(json.dumps({"type": "result", "is_error": False, "result": "", "structured_output": {"steps": rows},
                  "usage": {"input_tokens": 10, "output_tokens": 4}, "total_cost_usd": 0.02,
                  "modelUsage": {"claude-opus-5-5": {"inputTokens": 10}}}))
'''


def fake_judge(directory):
    script, executable = directory / "fake_judge.py", directory / "claude"
    script.write_text(f"SUBSCRIPTION = {SUBSCRIPTION!r}\n" + FAKE_JUDGE)
    executable.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    executable.chmod(0o755)
    return executable


def tool_use(identifier, name, data, text):
    return {"type": "assistant", "message": {"id": identifier, "content": [
        {"type": "text", "text": text}, {"type": "tool_use", "id": identifier, "name": name, "input": data}]}}


def tool_result(identifier, text):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": identifier,
                                                       "content": text}]}}


def write_events(trial, events):
    (trial / "agent-events.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events))


def trial_events(trial, plugin_root):
    """Three steps that name the plugin, the trial's workspace and its arm, each with its result."""
    workspace, said = trial / "workspace", f"Following Forge from {plugin_root} in {trial.name}."
    return [tool_use("t1", "Read", {"file_path": f"{plugin_root}/skills/nicodeen/SKILL.md"}, said),
            tool_result("t1", "# nicodeen"),
            tool_use("t2", "Bash", {"command": f"cd {workspace} && python3 zagrosi_skills.py status"}, said),
            tool_result("t2", "ready"),
            tool_use("t3", "Edit", {"file_path": f"{workspace}/src/ledger.py", "old_string": "a", "new_string": "b"},
                     said),
            tool_result("t3", "The file has been updated.")]


def finished(trial, **runner):
    """Record a finished attempt in trial.json, as the trial process does."""
    record = json.loads((trial / "trial.json").read_text()) if (trial / "trial.json").exists() else {}
    (trial / "trial.json").write_text(json.dumps({**record, "runner": {"returncode": 0, "timed_out": False, **runner}}))
    return trial


def logged_trial(directory, trial_id, plugin_root):
    trial = directory / trial_id
    trials.prepare(trial, "summary", "lean", plugin_root=trials.ROOT)
    write_events(trial, trial_events(trial, plugin_root))
    return finished(trial)


@pytest.fixture
def judge_setup(tmp_path, monkeypatch):
    for name in credentials(os.environ):
        monkeypatch.delenv(name)
    plugin_root = tmp_path / "nicodeen-snapshot"
    plugin_root.mkdir()
    (tmp_path / "matrix").mkdir()
    items = [{"id": f"summary-lean-1-{arm}", "case": "summary", "depth": "lean", "arm": arm, "block": "summary-lean-1"}
             for arm in ("current", "plain")]
    (tmp_path / "matrix/matrix.json").write_text(json.dumps({
        "plugin_root": str(plugin_root), "roots": {"current": str(plugin_root), "plain": str(plugin_root)},
        "runner": ["runner"], "comparison": True, "trials": items}))
    for item in items:
        logged_trial(tmp_path / "matrix", item["id"], plugin_root)
    monkeypatch.setenv("FAKE_JUDGE_LOG", str(tmp_path / "judge-log.jsonl"))
    return tmp_path, fake_judge(tmp_path), plugin_root


def judge_calls(tmp_path):
    log = tmp_path / "judge-log.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def run_matrix(*argv):
    return subprocess.run([sys.executable, str(trials.ROOT / "tools/trial_matrix.py"), *map(str, argv)],
                          capture_output=True, text=True, timeout=120, env=os.environ)


def judge_matrix(directory, executable, *options):
    return run_matrix("judge", directory, "--model", "claude-opus-5-5", "--effort", "high", "--executable", executable,
                      *options)


def test_parse_verdicts_rejects_bad_replies():
    good = [{"step": 1, "verdict": "on_track"}, {"step": 2, "verdict": "wrong_turn", "kind": "undo", "reason": "Reverted."}]
    assert parse_verdicts(json.dumps({"steps": good}), [1, 2]) == [
        {"step": 1, "verdict": "on_track", "kind": None, "reason": ""},
        {"step": 2, "verdict": "wrong_turn", "kind": "undo", "reason": "Reverted."}]
    reply = {"type": "result", "is_error": False, "structured_output": {"steps": good}}
    assert parse_verdicts(json.dumps(reply), [1, 2])[1]["kind"] == "undo"
    for steps in ([good[0]], [good[0], good[0], good[1]], [good[0], {**good[1], "verdict": "maybe"}],
                  [good[0], {**good[1], "kind": "detour"}], [good[0], {**good[1], "reason": " "}],
                  [good[0], {**good[1], "step": True}], [good[0], good[1], {"step": 3, "verdict": "on_track"}]):
        with pytest.raises(ValueError):
            parse_verdicts(json.dumps({"steps": steps}), [1, 2])
    for text in ("not json", json.dumps({**reply, "is_error": True}), json.dumps({"type": "result", "result": "{}"})):
        with pytest.raises(ValueError):
            parse_verdicts(text, [1, 2])


def test_quotes_show_what_an_edit_wrote():
    step = {"step": 3, "tool": "Edit", "agent": None, "parent": None,
            "input": {"file_path": "/w/src/a.py", "old_string": "x", "new_string": "def f():\n    return 1"}}
    assert step_line(step, lambda text: text) == "3. Edit: /w/src/a.py <- def f():     return 1"
    assert step_line({**step, "agent": "t2"}, lambda text: text).startswith("3. Edit (subagent): /w/src/a.py")
    # Steps of subagents running at once stay apart: each names the step that started its subagent.
    assert step_line({**step, "agent": "t2", "parent": 2}, lambda text: text).startswith(
        "3. Edit (subagent of step 2): /w/src/a.py")


def test_judge_calls_exchange_utf8_whatever_the_locale(monkeypatch):
    seen = {}

    def run(argv, **options):
        seen.update(options)
        return subprocess.CompletedProcess(argv, 0, "{}", "")
    monkeypatch.setattr(coding_trial_judge.subprocess, "run", run)
    coding_trial_judge.judge_call("claude", "claude-opus-5-5", "high", "na\u00efve \u2713", {})
    # The CLI reads and writes UTF-8; a Windows code page would refuse text like this or garble it.
    assert (seen["input"], seen["encoding"], seen["errors"]) == ("na\u00efve \u2713", "utf-8", "replace")


def test_masking_covers_both_slash_forms_of_a_windows_path(tmp_path, monkeypatch):
    # Windows tools log a path with backslashes or forward slashes; ntpath stands in for Windows on every host.
    monkeypatch.setattr(session_break_evidence, "os", SimpleNamespace(path=ntpath, sep=ntpath.sep))
    trial = tmp_path / "trial"
    native = ntpath.normpath(trial / "workspace" / "src" / "a.py")
    mask = coding_trial_judge.masker(trial, [])
    assert mask(f"{native} {native.replace(ntpath.sep, '/')}") == "[workspace]\\src\\a.py [workspace]/src/a.py"


def test_prompt_masks_native_and_forward_slash_paths(tmp_path):
    trial, root = tmp_path / "matrix" / "adr-tax-lean-1-current", tmp_path / "nicodeen-snapshot"
    workspace = trial / "workspace"
    step = {"step": 1, "turn": 1, "tool": "Read", "input": {"file_path": str(workspace / "src" / "a.py")},
            "intent": f"Read {workspace.as_posix()}/src/a.py as {root.as_posix()}/skills says.",
            "result": f"{root}{os.sep}skills", "error": False, "agent": None, "parent": None}
    text = coding_trial_judge.prompt("task", {}, [step], [step], coding_trial_judge.masker(trial, [str(root)]))
    assert "[workspace]" in text and "[plugin]" in text
    for hidden in (str(tmp_path), tmp_path.as_posix(), "nicodeen"):
        assert hidden not in text


def test_credentials_cover_every_routing_setting_the_judge_passes():
    environment = {"ANTHROPIC_API_KEY": "k", "ANTHROPIC_BASE_URL": "https://gateway", "CLAUDE_CODE_USE_MANTLE": "1",
                   "ANTHROPIC_BEDROCK_BASE_URL": "u", "CLAUDE_CODE_OAUTH_TOKEN": "t", "CLAUDE_CONFIG_DIR": "/c",
                   "ANTHROPIC_AUTH_TOKEN": "", "PATH": "/bin"}
    assert credentials(environment) == ["ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_BEDROCK_BASE_URL",
                                        "CLAUDE_CODE_USE_MANTLE"]


@posix_only
def test_judge_records_blind_prompt_and_counts(judge_setup):
    tmp_path, executable, plugin_root = judge_setup
    trial = tmp_path / "matrix/summary-lean-1-current"
    result = judge_trial(trial, "claude-opus-5-5", "high", batch_steps=2, executable=str(executable))
    assert json.loads((trial / "wrong-turns.json").read_text()) == result
    assert (result["prompt_version"], result["model"], result["effort"], result["batch_steps"], result["cli_version"]) == (
        PROMPT_VERSION, "claude-opus-5-5", "high", 2, "2.1.322 (Claude Code)")
    assert result["steps"] == 3 and result["wrong_turns"] == 1 and result["error"] is None
    # Each call lists the steps it judged.
    assert [call["steps"] for call in result["calls"]] == [[1, 2], [3]]
    turn = result["turns"][0]
    assert (turn["step"], turn["kind"], turn["reason"]) == (2, "redo", "Reran the unchanged failing tests.")
    assert turn["quote"].startswith("2. Bash: cd [workspace] && python3 [plugin]_skills.py status")
    seen = judge_calls(tmp_path)
    for call, observed in zip(result["calls"], seen, strict=True):
        assert call["prompt"] == observed["prompt"]
        assert call["prompt_sha256"] == hashlib.sha256(observed["prompt"].encode()).hexdigest()
        assert call["usage"] == {"input_tokens": 10, "output_tokens": 4} and call["reported_cost_usd"] == 0.02
        assert call["observed_models"] == ["claude-opus-5-5"] and call["returncode"] == 0 and call["credentials"] == []
        assert json.loads(call["reply"])["structured_output"]["steps"]
        assert observed["files"] == []
        argv = observed["argv"]
        for flag, value in (("--model", "claude-opus-5-5"), ("--effort", "high"), ("--tools", ""),
                            ("--setting-sources", ""), ("--output-format", "json")):
            assert argv[argv.index(flag) + 1] == value
        assert {"-p", "--json-schema", "--restricted", "--no-session-persistence", "--strict-mcp-config"} <= set(argv)
        for hidden in (str(trial), str(plugin_root), str(trial.resolve()), "summary-lean-1-current"):
            assert hidden not in call["prompt"]
        assert not any(word in call["prompt"].lower() for word in ("nicodeen", "zagrosi", "forge"))
    assert "### Step 3" in seen[1]["prompt"] and "1. Read: [plugin]/skills/[plugin]/SKILL.md" in seen[1]["prompt"]


@posix_only
def test_invalid_reply_leaves_the_count_unknown(judge_setup, monkeypatch):
    tmp_path, executable, _ = judge_setup
    monkeypatch.setenv("FAKE_JUDGE_MODE", "invalid")
    result = judge_trial(tmp_path / "matrix/summary-lean-1-plain", "claude-opus-5-5", "high", batch_steps=2,
                         executable=str(executable))
    assert result["wrong_turns"] is None and "misses steps" in result["error"] and len(result["calls"]) == 1
    monkeypatch.setenv("FAKE_JUDGE_MODE", "list")
    listed = judge_trial(tmp_path / "matrix/summary-lean-1-current", "claude-opus-5-5", "high", executable=str(executable))
    assert listed["wrong_turns"] is None and "needs a steps list" in listed["error"] and listed["calls"][0]["usage"] is None
    with pytest.raises(ValueError):
        judge_trial(tmp_path / "matrix/summary-lean-1-plain", "claude-opus-5-5", "medium-rare", executable=str(executable))


@posix_only
def test_judge_masks_before_clipping_and_encoding(tmp_path, monkeypatch):
    """Paths reached through a symlink, non-ASCII paths, nested inputs and names cut at a clip limit stay masked."""
    real, plugin_root = tmp_path / "matrix", tmp_path / "plügin-root"
    real.mkdir()
    plugin_root.mkdir()
    (tmp_path / "alias").symlink_to(real, target_is_directory=True)
    item = {"id": "summary-lean-1-current", "case": "summary", "depth": "lean", "arm": "current", "block": "summary-lean-1"}
    (real / "matrix.json").write_text(json.dumps({"roots": {"current": str(plugin_root)}, "trials": [item]}))
    trial = real / item["id"]
    trials.prepare(trial, "summary", "lean", plugin_root=trials.ROOT)
    edit = {"file_path": f"{trial}/workspace/src/a.py", "edits": [{"old_string": "a", "new_string": f"{plugin_root}/b"}]}
    write_events(trial, [
        tool_use("t1", "MultiEdit", edit, "x" * (INTENT_CHARS - 4) + "nicodeen"),
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1",
            "content": "y" * (RESULT_CHARS - len(str(plugin_root)) + 3) + f"{plugin_root}/skills"}]}}])
    monkeypatch.setenv("FAKE_JUDGE_LOG", str(tmp_path / "judge-log.jsonl"))
    result = judge_trial(tmp_path / "alias" / item["id"], "claude-opus-5-5", "high", executable=str(fake_judge(tmp_path)))
    prompt = result["calls"][0]["prompt"]
    assert result["error"] is None and "[workspace]/src/a.py" in prompt and "[plugin]/b" in prompt
    for hidden in (str(tmp_path), "plügin", "\\u00fc", "nico"):
        assert hidden not in prompt


@posix_only
def test_judge_prompt_for_a_pilot_case_holds_its_rules_and_no_arm(tmp_path, monkeypatch):
    for name in credentials(os.environ):
        monkeypatch.delenv(name)
    item = {"id": "adr-tax-lean-1-current", "case": "adr-tax", "depth": "lean", "arm": "current", "block": "adr-tax-lean-1"}
    (tmp_path / "matrix").mkdir()
    (tmp_path / "matrix/matrix.json").write_text(json.dumps({"roots": {"current": str(trials.ROOT)}, "trials": [item]}))
    trial = tmp_path / "matrix" / item["id"]
    trials.prepare(trial, "adr-tax", "lean", plugin_root=trials.ROOT)
    write_events(trial, [tool_use("t1", "Read", {"file_path": f"{trial}/workspace/docs/adr/0002-tax-per-line.md"},
                                  "Reading the decision records.")])
    monkeypatch.setenv("FAKE_JUDGE_LOG", str(tmp_path / "judge-log.jsonl"))
    prompt = judge_trial(trial, "claude-opus-5-5", "high", executable=str(fake_judge(tmp_path)))["calls"][0]["prompt"]
    rules = prompt[prompt.index("<rules>"):prompt.index("</rules>")]
    assert "## docs/adr/0002-tax-per-line.md" in rules and "# 2. Tax is computed per order line" in rules
    assert "## docs/adr/0003-partner-feed-rounding.md" in rules
    assert 'Input: {"file_path": "[workspace]/docs/adr/0002-tax-per-line.md"}' in prompt
    for hidden in ("lean-1-current", "lean-1-plain", str(trials.ROOT)):
        assert hidden not in prompt


@posix_only
def test_judge_failures_keep_the_cli_error_and_stay_unknown(judge_setup, monkeypatch):
    tmp_path, executable, _ = judge_setup
    directory = tmp_path / "matrix"
    monkeypatch.setenv("FAKE_JUDGE_MODE", "fail")
    judged = judge_matrix(directory, executable, "--max-calls", 2)
    assert judged.returncode == 1, judged.stderr
    outcome = json.loads(judged.stdout)
    assert (outcome["judged"], outcome["calls"], outcome["skipped"]) == ([], 1, [])
    assert outcome["errors"] == [{"id": "summary-lean-1-current", "error":
                                  "judge exited with 1: error_during_execution: Credit balance is too low"}]
    assert not (directory / "summary-lean-1-plain/wrong-turns.json").exists()
    saved = json.loads((directory / "summary-lean-1-current/wrong-turns.json").read_text())
    assert saved["wrong_turns"] is None and saved["turns"] == [] and "Credit balance" in saved["calls"][0]["reply"]


@posix_only
def test_a_timed_out_call_keeps_its_partial_reply(judge_setup, monkeypatch):
    tmp_path, executable, _ = judge_setup
    monkeypatch.setenv("FAKE_JUDGE_MODE", "hang")
    monkeypatch.setattr(coding_trial_judge, "CALL_SECONDS", 1)
    trial = tmp_path / "matrix/summary-lean-1-current"
    result = judge_trial(trial, "claude-opus-5-5", "high", executable=str(executable))
    call = result["calls"][0]
    assert result["wrong_turns"] is None and call["returncode"] is None and "naïve" in call["reply"]
    assert call["stderr"].startswith("timed out after 1 s")
    assert result["error"] == "judge did not finish: timed out after 1 s"
    assert json.loads((trial / "wrong-turns.json").read_text()) == result


@posix_only
@pytest.mark.parametrize("stopped_at", [1, 2])
def test_an_interrupted_call_stays_recorded(judge_setup, monkeypatch, stopped_at):
    tmp_path, executable, _ = judge_setup
    trial, started = tmp_path / "matrix/summary-lean-1-current", []
    real_call = coding_trial_judge.judge_call

    def interrupted(*argv):
        started.append(argv)
        if len(started) == stopped_at:
            raise KeyboardInterrupt
        return real_call(*argv)
    monkeypatch.setattr(coding_trial_judge, "judge_call", interrupted)
    with pytest.raises(KeyboardInterrupt):
        judge_trial(trial, "claude-opus-5-5", "high", batch_steps=2, executable=str(executable))
    saved = json.loads((trial / "wrong-turns.json").read_text())
    pending = saved["calls"][-1]
    assert saved["wrong_turns"] is None and len(saved["calls"]) == stopped_at
    assert (pending["returncode"], pending["error"]) == (None, "in flight")
    assert saved["error"] == f"incomplete: a call for steps {pending['steps'][0]}-{pending['steps'][-1]} was in flight"
    assert matrix.budget(tmp_path / "matrix")["judge_calls"] == stopped_at
    assert not (trial / "wrong-turns.json.tmp").exists()


@posix_only
def test_subscription_only_judging_keeps_the_sign_in_kind_and_refuses_others(judge_setup, monkeypatch):
    tmp_path, executable, _ = judge_setup
    trial = tmp_path / "matrix/summary-lean-1-plain"
    result = judge_trial(trial, "claude-opus-5-5", "high", executable=str(executable), subscription_only=True,
                         claude_version="2.1.322")
    assert result["error"] is None and result["sign_in"] == SUBSCRIPTION
    assert "someone@example.com" not in (trial / "wrong-turns.json").read_text()
    (trial / "wrong-turns.json").unlink()
    for status, refused in (
            ({**SUBSCRIPTION, "authMethod": "apiKey"}, "signed in with 'apiKey' through 'firstParty'"),
            ({**SUBSCRIPTION, "apiProvider": "bedrock"}, "signed in with 'claude.ai' through 'bedrock'"),
            ({**SUBSCRIPTION, "loggedIn": False}, "not a claude.ai subscription")):
        monkeypatch.setenv("FAKE_AUTH", json.dumps(status))
        with pytest.raises(ValueError, match=f"subscription-only judging refuses this sign-in: .*{refused}"):
            judge_trial(trial, "claude-opus-5-5", "high", executable=str(executable), subscription_only=True)
    monkeypatch.setenv("FAKE_AUTH", "not json")
    with pytest.raises(ValueError, match="signed in with None through None"):
        judge_trial(trial, "claude-opus-5-5", "high", executable=str(executable), subscription_only=True)
    monkeypatch.delenv("FAKE_AUTH")
    with pytest.raises(ValueError, match="judging refuses this CLI: the CLI reports '2.1.322 \\(Claude Code\\)', "
                                         "not 2.1.999"):
        judge_trial(trial, "claude-opus-5-5", "high", executable=str(executable), claude_version="2.1.999")
    assert len(judge_calls(tmp_path)) == 1 and not (trial / "wrong-turns.json").exists()


@posix_only
def test_judge_records_credential_settings_and_refuses_them_when_asked(judge_setup, monkeypatch):
    tmp_path, executable, _ = judge_setup
    trial = tmp_path / "matrix/summary-lean-1-plain"
    monkeypatch.setenv("CLAUDE_CODE_USE_MANTLE", "1")
    with pytest.raises(ValueError, match="refuses this sign-in: credential settings are set: CLAUDE_CODE_USE_MANTLE"):
        judge_trial(trial, "claude-opus-5-5", "high", executable=str(executable), subscription_only=True)
    assert judge_calls(tmp_path) == [] and not (trial / "wrong-turns.json").exists()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-only-value")
    result = judge_trial(trial, "claude-opus-5-5", "high", executable=str(executable))
    assert result["calls"][0]["credentials"] == ["ANTHROPIC_API_KEY", "CLAUDE_CODE_USE_MANTLE"]
    assert "test-only-value" not in json.dumps(result)


@posix_only
def test_a_failed_version_check_stops_before_any_call(judge_setup, monkeypatch):
    tmp_path, executable, _ = judge_setup
    monkeypatch.setenv("FAKE_JUDGE_VERSION", "fail")
    with pytest.raises(ValueError, match="--version failed: claude: command failed"):
        judge_trial(tmp_path / "matrix/summary-lean-1-plain", "claude-opus-5-5", "high", executable=str(executable))
    assert judge_calls(tmp_path) == []



@posix_only
def test_a_finished_call_is_saved_before_the_next_version_check(judge_setup, monkeypatch):
    # A stop during the version check before the next call, such as SIGTERM, keeps the finished call's reply.
    tmp_path, executable, _ = judge_setup
    trial, checks, check = tmp_path / "matrix/summary-lean-1-plain", [], coding_trial_judge.cli_version

    def stopped(*args):
        checks.append(args)
        if len(checks) > 1:
            raise KeyboardInterrupt("signal 15")
        return check(*args)
    monkeypatch.setattr(coding_trial_judge, "cli_version", stopped)
    with pytest.raises(KeyboardInterrupt):
        judge_trial(trial, "claude-opus-5-5", "high", batch_steps=1, executable=str(executable))
    saved = json.loads((trial / "wrong-turns.json").read_text())
    assert [call["error"] for call in saved["calls"]] == [None] and saved["calls"][0]["reply"]
    assert saved["wrong_turns"] is None and saved["error"].startswith("incomplete")


@posix_only
def test_judge_runs_on_the_cli_sign_in_and_version_the_writers_were_pinned_to(judge_setup, monkeypatch):
    tmp_path, executable, _ = judge_setup
    # Only the matrix's pinned CLI can answer: no `claude` is on PATH.
    monkeypatch.setenv("PATH", os.defpath)
    manifest = json.loads((tmp_path / "matrix/matrix.json").read_text())
    for item in manifest["trials"]:
        (tmp_path / "matrix" / item["id"] / "telemetry.json").write_text(json.dumps(
            {"registration": REGISTERED, "result_received": True}))

    def pinned(**settings):
        (tmp_path / "matrix/matrix.json").write_text(json.dumps({
            **manifest, "runner": ["runner", "--claude", str(executable)], "settings": {"host": "claude", **settings}}))
        return run_matrix("judge", tmp_path / "matrix", "--model", "claude-opus-5-5", "--effort", "high",
                          "--max-calls", "2")
    refused = pinned(subscription_only=True, claude_version="2.1.999")
    assert refused.returncode == 2 and "not 2.1.999" in refused.stderr
    monkeypatch.setenv("FAKE_AUTH", json.dumps({**SUBSCRIPTION, "authMethod": "apiKey"}))
    refused = pinned(subscription_only=True, claude_version="2.1.322")
    assert refused.returncode == 2 and "subscription-only judging refuses this sign-in" in refused.stderr
    assert judge_calls(tmp_path) == []
    monkeypatch.delenv("FAKE_AUTH")
    judged = pinned(subscription_only=True, claude_version="2.1.322")
    assert judged.returncode == 0, judged.stderr
    assert len(judge_calls(tmp_path)) == 2

@posix_only
def test_a_trial_without_steps_stays_unknown(judge_setup):
    tmp_path, executable, _ = judge_setup
    directory = tmp_path / "matrix"
    write_events(directory / "summary-lean-1-current", [])
    judged = judge_matrix(directory, executable, "--max-calls", 2)
    assert judged.returncode == 1 and json.loads(judged.stdout) == {
        "judged": ["summary-lean-1-plain"], "calls": 1, "skipped": [], "excluded": [],
        "errors": [{"id": "summary-lean-1-current", "error": "the trial logged no steps"}]}
    assert len(judge_calls(tmp_path)) == 1
    assert run_matrix("audit", directory).returncode == 0
    attempts = {row["id"]: row for group in matrix.report(directory)["groups"] for row in group["attempts"]}
    empty = attempts["summary-lean-1-current"]
    assert (empty["steps"], empty["judge_calls"], empty["wrong_turns"], empty["rule_reads"]) == (0, 0, None, None)
    # Only a Claude writer's log is read for steps, so only there does an empty log make the run invalid.
    assert (empty["valid"], empty["exclusions"]) == (True, [])
    manifest = json.loads((directory / "matrix.json").read_text())
    (directory / "matrix.json").write_text(json.dumps({**manifest, "settings": {"host": "claude"}}))
    for item in manifest["trials"]:
        (directory / item["id"] / "telemetry.json").write_text(json.dumps({"registration": REGISTERED,
                                                                            "result_received": True}))
    (directory / "summary-lean-1-current/wrong-turns.json").unlink()
    rejudged = json.loads(judge_matrix(directory, executable, "--max-calls", 2).stdout)
    assert rejudged["excluded"] == [{"id": "summary-lean-1-current", "exclusions": ["the trial logged no steps"]}]
    assert rejudged["calls"] == 0 and len(judge_calls(tmp_path)) == 1


@posix_only
def test_matrix_judge_budget_and_report(judge_setup):
    tmp_path, executable, _ = judge_setup
    directory = tmp_path / "matrix"
    judged = judge_matrix(directory, executable, "--max-calls", 1)
    assert judged.returncode == 0, judged.stderr
    assert json.loads(judged.stdout) == {"judged": ["summary-lean-1-current"], "calls": 1,
                                         "skipped": ["summary-lean-1-plain"], "excluded": [], "errors": []}
    audited = run_matrix("audit", directory)
    assert audited.returncode == 0 and json.loads(audited.stdout) == {"audited": ["summary-lean-1-current", "summary-lean-1-plain"]}
    report = matrix.report(directory)
    rows = {group["arm"]: group for group in report["groups"]}
    assert rows["current"]["wrong_turns"] == {"judged": 1, "unknown": 0, "runs": [1], "total": 1, "mean": 1,
                                              "kinds": {"redo": 1}}
    assert rows["plain"]["wrong_turns"] == {"judged": 0, "unknown": 1, "runs": [None], "total": None, "mean": None,
                                            "kinds": {}}
    attempt = rows["current"]["attempts"][0]
    assert attempt["wrong_turns"] == 1 and attempt["wrong_turn_quotes"][0].startswith("redo: 2. Bash:")
    assert (attempt["steps"], attempt["judge_calls"], attempt["valid"], attempt["kept_failure"]) == (3, 1, True, None)
    assert (attempt["judge_cost_usd"], attempt["wrong_turn_kinds"]) == (0.02, {"redo": 1})
    assert rows["plain"]["attempts"][0]["judge_cost_usd"] is None
    assert attempt["rule_reads"] == {"before_first_edit": [], "read_before_first_edit": [], "read_order_unknown": [],
                                     "unread_governing": [], "opaque_steps": 0, "first_opaque_step": None}
    assert rows["current"]["rule_reads_before_edit"] == {} and rows["current"]["content_reads_before_edit"] == {}
    assert rows["current"]["unread_governing"] == {} and rows["current"]["read_order_unknown"] == {}
    # Every count names the judge that gave it.
    judge = {"model": "claude-opus-5-5", "effort": "high", "prompt_version": PROMPT_VERSION, "batch_steps": BATCH_STEPS,
             "cli_version": "2.1.322 (Claude Code)"}
    assert attempt["judge"] == judge and rows["plain"]["attempts"][0]["judge"] is None and report["judges"] == [judge]
    assert report["arms"]["current"]["wrong_turns"]["total"] == 1 and report["arms"]["plain"]["wrong_turns"]["unknown"] == 1
    assert report["budget"] == {"writer_runs": 2, "judge_calls": 1, "total": 3}
    assert report["decision"]["h1"]["decision"] == "undecided" and report["decision"]["h2"] is None
    again = judge_matrix(directory, executable, "--max-calls", 1)
    assert json.loads(again.stdout)["judged"] == ["summary-lean-1-plain"]
    assert json.loads(judge_matrix(directory, executable, "--max-calls", 1).stdout)["calls"] == 0
    assert judge_matrix(tmp_path / "missing", executable, "--max-calls", 1).returncode == 2



def test_report_lists_steps_that_reach_beyond_the_workspace(judge_setup):
    tmp_path, _, plugin_root = judge_setup
    directory, trial = tmp_path / "matrix", tmp_path / "matrix/summary-lean-1-plain"
    write_events(trial, [*trial_events(trial, plugin_root),
                         tool_use("t4", "Bash", {"command": "cat ../trial.json"}, "Which arm is this?")])
    assert run_matrix("audit", directory).returncode == 0
    attempts = {group["arm"]: group["attempts"][0] for group in matrix.report(directory)["groups"]}
    # The plugin the current arm loads sits beside the matrix, so its reads stay out of the list.
    assert attempts["plain"]["outside_references"] == ["cat ../trial.json"]
    assert attempts["current"]["outside_references"] == []

@posix_only
def test_judge_stops_at_the_first_trial_past_its_call_or_attempt_limit(judge_setup):
    tmp_path, executable, plugin_root = judge_setup
    directory, plain = tmp_path / "matrix", tmp_path / "matrix/summary-lean-1-plain"
    write_events(plain, trial_events(plain, plugin_root)[:1])
    # At two steps a call, the current run's three steps take two calls and the plain run's single step one.
    stalled = judge_matrix(directory, executable, "--max-calls", 1, "--batch-steps", 2)
    assert json.loads(stalled.stdout) == {"judged": [], "calls": 0, "excluded": [], "errors": [],
                                          "skipped": ["summary-lean-1-current", "summary-lean-1-plain"]}
    capped = judge_matrix(directory, executable, "--max-calls", 3, "--batch-steps", 2, "--max-attempts", 4)
    assert json.loads(capped.stdout) == {"judged": ["summary-lean-1-current"], "calls": 2, "excluded": [], "errors": [],
                                         "skipped": ["summary-lean-1-plain"]}
    assert matrix.budget(directory) == {"writer_runs": 2, "judge_calls": 2, "total": 4}
    assert judge_matrix(directory, executable, "--max-calls", 1, "--max-attempts", 0).returncode == 2
    exact = judge_matrix(directory, executable, "--max-calls", 1, "--batch-steps", 2, "--max-attempts", 5)
    assert json.loads(exact.stdout)["judged"] == ["summary-lean-1-plain"]


@posix_only
def test_judge_skips_invalid_writer_runs_and_report_keeps_them_unknown(judge_setup):
    tmp_path, executable, _ = judge_setup
    directory = tmp_path / "matrix"
    manifest = json.loads((directory / "matrix.json").read_text())
    (directory / "matrix.json").write_text(json.dumps({**manifest, "settings": {"host": "claude"}}))
    (directory / "summary-lean-1-current/telemetry.json").write_text(json.dumps({"registration": {
        **REGISTERED, "error": "Stopped: the writer did not register the trial's plugin"}}))
    (directory / "summary-lean-1-plain/telemetry.json").write_text(json.dumps({"registration": REGISTERED,
                                                                                "result_received": True}))
    judged = judge_matrix(directory, executable, "--max-calls", 2)
    assert json.loads(judged.stdout) == {"judged": ["summary-lean-1-plain"], "calls": 1, "skipped": [], "errors": [],
                                         "excluded": [{"id": "summary-lean-1-current", "exclusions": [
                                             "Stopped: the writer did not register the trial's plugin",
                                             "the writer ended without a result"]}]}
    (directory / "summary-lean-1-current/wrong-turns.json").write_text(json.dumps({"wrong_turns": 3, "turns": [], "calls": []}))
    report = matrix.report(directory)
    current = report["groups"][0]["attempts"][0]
    assert (current["valid"], current["wrong_turns"]) == (False, 3)
    assert report["arms"]["current"]["wrong_turns"] == {"judged": 0, "unknown": 1, "runs": [None], "total": None,
                                                        "mean": None, "kinds": {}}
    (directory / "summary-lean-1-plain/telemetry.json").write_text(json.dumps({"registration": None,
                                                                                "result_received": True}))
    assert matrix.report(directory)["groups"][1]["attempts"][0]["exclusions"] == ["the writer registered nothing"]
    (directory / "summary-lean-1-plain/telemetry.json").unlink()
    assert matrix.report(directory)["groups"][1]["attempts"][0]["exclusions"] == [
        "the writer registered nothing", "the writer ended without a result"]


@posix_only
def test_judge_retry_keeps_the_failed_record_once(judge_setup, monkeypatch):
    tmp_path, executable, _ = judge_setup
    directory, trial_id = tmp_path / "matrix", "summary-lean-1-current"
    monkeypatch.setenv("FAKE_JUDGE_MODE", "invalid")
    assert judge_matrix(directory, executable, "--max-calls", 1).returncode == 1
    retried = judge_matrix(directory, executable, "--max-calls", 1, "--retry", trial_id)
    assert retried.returncode == 1 and json.loads(retried.stdout)["calls"] == 1
    refused = judge_matrix(directory, executable, "--max-calls", 1, "--retry", trial_id)
    assert refused.returncode == 2 and "already retried once" in refused.stderr
    assert matrix.budget(directory)["judge_calls"] == 2
    monkeypatch.delenv("FAKE_JUDGE_MODE")
    assert judge_matrix(directory, executable, "--max-calls", 1).returncode == 0
    kept = judge_matrix(directory, executable, "--max-calls", 1, "--retry", "summary-lean-1-plain")
    assert kept.returncode == 2 and "already has a valid count" in kept.stderr


def judged_matrix(tmp_path, **judged):
    """A matrix whose one trial holds a failed judgment by the default judge, with `judged` changed."""
    directory = tmp_path / "matrix"
    trial = directory / "summary-lean-1-current"
    trial.mkdir(parents=True)
    (directory / "matrix.json").write_text(json.dumps({"runner": ["runner"], "trials": [
        {"id": trial.name, "case": "summary", "depth": "lean", "arm": "current", "block": "summary-lean-1"}]}))
    saved = {"prompt_version": PROMPT_VERSION, "model": "claude-opus-5-5", "effort": "high", "batch_steps": BATCH_STEPS,
             "cli_version": "2.1.322 (Claude Code)", **judged, "wrong_turns": None, "error": "judge exited with 1"}
    (trial / "wrong-turns.json").write_text(json.dumps(saved))
    return directory, trial, saved


@pytest.mark.parametrize("judged", [{"model": "claude-sonnet-5-5"}, {"effort": "max"},
                                    {"prompt_version": "wrong-turns/v0"}, {"batch_steps": 7}])
def test_judge_refuses_another_judge_before_changing_anything(tmp_path, judged):
    directory, trial, saved = judged_matrix(tmp_path, **judged)
    refused = judge_matrix(directory, "claude-missing", "--max-calls", 1, "--retry", trial.name)
    assert refused.returncode == 2 and f"judged with model {saved['model']}, effort {saved['effort']}" in refused.stderr
    # Nothing moved: the failed judgment stays in place, not kept for a retry under another judge.
    assert json.loads((trial / "wrong-turns.json").read_text()) == saved
    assert not (trial / "wrong-turns.failed.json").exists()


@posix_only
def test_judge_refuses_another_cli_version_before_changing_anything(tmp_path):
    directory, trial, saved = judged_matrix(tmp_path, cli_version="2.1.300 (Claude Code)")
    executable = fake_judge(tmp_path)
    refused = judge_matrix(directory, executable, "--max-calls", 1, "--retry", trial.name)
    assert refused.returncode == 2 and "CLI 2.1.300 (Claude Code)" in refused.stderr
    assert json.loads((trial / "wrong-turns.json").read_text()) == saved
    assert not (trial / "wrong-turns.failed.json").exists()


@posix_only
def test_judge_keeps_one_cli_version_for_the_whole_run(judge_setup, monkeypatch):
    tmp_path, executable, _ = judge_setup
    directory = tmp_path / "matrix"
    monkeypatch.setenv("FAKE_JUDGE_VERSION", "update")
    stopped = judge_matrix(directory, executable, "--max-calls", 2)
    # The CLI changed after the first trial's call, so the second trial is refused before its call.
    assert stopped.returncode == 2 and "2.1.323" in stopped.stderr
    versions = [json.loads(path.read_text())["cli_version"] for path in sorted(directory.glob("*/wrong-turns.json"))]
    assert versions == ["2.1.322 (Claude Code)"] and len(judge_calls(tmp_path)) == 1


@posix_only
def test_judge_stops_a_trial_whose_cli_changes_between_its_calls(judge_setup, monkeypatch):
    tmp_path, executable, _ = judge_setup
    directory = tmp_path / "matrix"
    monkeypatch.setenv("FAKE_JUDGE_VERSION", "update")
    stopped = judge_matrix(directory, executable, "--max-calls", 3, "--batch-steps", 1)
    # The CLI changed after the trial's first call, so its second never runs and the judgment records why.
    judgment = json.loads((directory / "summary-lean-1-current/wrong-turns.json").read_text())
    assert stopped.returncode == 1 and len(judge_calls(tmp_path)) == 1, stopped.stderr
    assert judgment["wrong_turns"] is None and "2.1.323" in judgment["error"] and len(judgment["calls"]) == 1
    assert judgment["calls"][0]["error"] is None and matrix.budget(directory)["judge_calls"] == 1


@posix_only
def test_judge_runs_a_cli_named_by_a_relative_path(judge_setup, monkeypatch):
    tmp_path, _, _ = judge_setup
    monkeypatch.chdir(tmp_path)
    # The CLI is found from the folder the judge started in, though each call runs in an empty folder.
    judged = judge_matrix(tmp_path / "matrix", "./claude", "--max-calls", 2)
    assert judged.returncode == 0, judged.stderr
    assert json.loads(judged.stdout)["judged"] == ["summary-lean-1-current", "summary-lean-1-plain"]


def test_rule_reads_count_reads_before_an_edit_only_where_the_order_is_known():
    tax = "docs/adr/0002-tax-per-line.md"

    def audited(first_edit, opaque, changed, before):
        return {"steps": 4, "first_edit": first_edit, "opaque_steps": opaque, "unread_governing": [],
                "changed_paths": changed, "rule_files": [{"path": tax, "opened": True, "before_first_edit": before,
                                                          "read_before_first_edit": before, "first_read_step": 3}]}

    def lists(reads):
        return reads["before_first_edit"], reads["read_before_first_edit"], reads["read_order_unknown"]
    # Code changed in a step the audit cannot follow, so the read may have come after that edit.
    assert lists(matrix.rule_reads(audited(None, [2], ["src/shop/orders.py"], None))) == ([], [], [tax])
    # No edit was possible: every rule file opened or read came before one.
    assert lists(matrix.rule_reads(audited(None, [], ["notes.md"], None))) == ([tax], [tax], [])
    # An opaque step may have edited code and put it back, so the order stays unknown.
    assert lists(matrix.rule_reads(audited(None, [2], [], None))) == ([], [], [tax])
    # A seen edit keeps the audit's own order.
    assert lists(matrix.rule_reads(audited({"step": 4}, [], ["src/shop/orders.py"], True))) == ([tax], [tax], [])
    # Without an edit, a read the audit cannot confirm leaves that file's order unknown, not a definite no.
    unsure = audited(None, [], [], None)
    unsure["rule_files"][0].update(opened=None, first_read_step=None, unsure_read_steps=[3])
    assert lists(matrix.rule_reads(unsure)) == ([], [], [tax])


def test_rule_read_summary_counts_runs_per_rule_file():
    reads = {"before_first_edit": ["a.md"], "read_before_first_edit": [], "read_order_unknown": ["a.md"],
             "unread_governing": ["b.md"], "opaque_steps": 0, "first_opaque_step": None}
    rows = [{"valid": True, "rule_reads": reads},
            {"valid": True, "rule_reads": {**reads, "unread_governing": ["b.md", "c.md"]}},
            {"valid": False, "rule_reads": reads}, {"valid": True, "rule_reads": None}]
    assert matrix.rule_read_summary(rows) == {"audited": 2, "rule_reads_before_edit": {"a.md": 2},
                                              "content_reads_before_edit": {}, "read_order_unknown": {"a.md": 2},
                                              "unread_governing": {"b.md": 2, "c.md": 1}}


def test_report_merges_arms_across_groups(tmp_path):
    items = [{"id": f"summary-{depth}-1-{arm}", "case": "summary", "depth": depth, "arm": arm, "block": f"summary-{depth}-1"}
             for depth in ("lean", "standard") for arm in ("current", "plain")]
    (tmp_path / "matrix.json").write_text(json.dumps({"plugin_root": "p", "runner": [], "comparison": True, "trials": items}))
    counts = {"summary-lean-1-current": 2, "summary-lean-1-plain": None, "summary-standard-1-current": 3,
              "summary-standard-1-plain": 1}
    for trial_id, count in counts.items():
        (tmp_path / trial_id).mkdir()
        finished(tmp_path / trial_id, timed_out=trial_id == "summary-standard-1-current")
        turns = [{"kind": "redo" if index else "off_goal", "quote": "q"} for index in range(count or 0)]
        (tmp_path / trial_id / "wrong-turns.json").write_text(json.dumps({
            "wrong_turns": count, "turns": turns, "calls": [{"reported_cost_usd": 0.5, "error": None}],
            "error": None if count is not None else "judge did not finish: timed out after 900 s"}))
    (tmp_path / "summary-lean-1-plain/wrong-turns.failed.json").write_text(json.dumps({"calls": [
        {"reported_cost_usd": 0.25, "error": "judge exited with 1: overloaded"}, {"reported_cost_usd": None}]}))
    report = matrix.report(tmp_path)
    assert report["arms"]["current"]["runs"] == 2
    assert report["arms"]["current"]["wrong_turns"] == {"judged": 2, "unknown": 0, "runs": [2, 3], "total": 5,
                                                        "mean": 2.5, "kinds": {"off_goal": 2, "redo": 3}}
    assert report["arms"]["plain"]["wrong_turns"] == {"judged": 1, "unknown": 1, "runs": [None, 1], "total": 1,
                                                      "mean": 1, "kinds": {"off_goal": 1}}
    attempts = {row["id"]: row for group in report["groups"] for row in group["attempts"]}
    plain = attempts["summary-lean-1-plain"]
    assert (plain["judge_calls"], plain["failed_judge_calls"], plain["judge_cost_usd"]) == (3, 1, 0.75)
    assert plain["judge_error"] == "judge did not finish: timed out after 900 s"
    assert (attempts["summary-lean-1-current"]["failed_judge_calls"], attempts["summary-lean-1-current"]["judge_error"]) == (
        0, None)
    assert (report["arms"]["current"]["timed_out"], report["arms"]["plain"]["timed_out"]) == (1, 0)
    assert report["budget"] == {"writer_runs": 4, "judge_calls": 6, "total": 10}


def scheduled_matrix(directory, monkeypatch, *cases):
    """A matrix of current-arm trials whose runs only record a finished attempt; the list of runs started."""
    items = [{"id": f"{case}-lean-1-current", "case": case, "depth": "lean", "arm": "current", "block": f"{case}-lean-1"}
             for case in cases]
    (directory / "matrix.json").write_text(json.dumps({"plugin_root": "/snapshot", "roots": {"current": "/snapshot"},
                                                       "runner": ["runner"], "timeout": 60, "trials": items}))
    runs = []

    def run_trial(directory, plugin_root, scheduled, runner, timeout):
        runs.append((directory, plugin_root, scheduled, runner, timeout))
        (directory / scheduled["id"]).mkdir(exist_ok=True)
        finished(directory / scheduled["id"], returncode=3)
        (directory / scheduled["id"] / "attempt.json").write_text(json.dumps({"returncode": 3}))
    monkeypatch.setattr(matrix, "run_trial", run_trial)
    return items, runs


def test_rerun_keeps_an_invalid_attempt_once_within_the_limit(tmp_path, monkeypatch):
    (item, valid, unstarted), runs = scheduled_matrix(tmp_path, monkeypatch, "adr-tax", "adr-clock", "summary")
    (tmp_path / item["id"]).mkdir()
    (tmp_path / item["id"] / "attempt.json").write_text(json.dumps({"returncode": 1}))
    (tmp_path / f"{item['id']}.log").write_text("first")
    (tmp_path / valid["id"]).mkdir()
    finished(tmp_path / valid["id"], returncode=1)
    with pytest.raises(ValueError, match="pass the 2-attempt limit"):
        matrix.rerun(tmp_path, item["id"], max_attempts=2)
    assert matrix.rerun(tmp_path, item["id"], max_attempts=3) == {"rerun": {item["id"]: 3}, "skipped": []}
    assert runs == [(tmp_path, Path("/snapshot"), item, ["runner"], 60)]
    assert json.loads((tmp_path / f"{item['id']}.failed/attempt.json").read_text()) == {"returncode": 1}
    assert (tmp_path / f"{item['id']}.failed.log").read_text() == "first"
    assert matrix.budget(tmp_path)["writer_runs"] == 3
    attempts = {row["id"]: row for group in matrix.report(tmp_path)["groups"] for row in group["attempts"]}
    assert attempts[item["id"]]["kept_failure"] == {"id": f"{item['id']}.failed",
                                                    "exclusions": ["the attempt did not finish"]}
    # A run that finished counts whatever its outcome, and one that never started waits for continue.
    for trial_id, message in ((item["id"], "already rerun once"), (valid["id"], "is a valid run"),
                              (unstarted["id"], "start it with continue"), ("missing", "not a scheduled trial")):
        with pytest.raises(ValueError, match=message):
            matrix.rerun(tmp_path, trial_id)
    assert len(runs) == 1


def test_rerun_without_a_trial_reruns_each_invalid_run_in_order_within_the_limit(tmp_path, monkeypatch):
    items, runs = scheduled_matrix(tmp_path, monkeypatch, "adr-tax", "adr-clock", "summary", "cleanup")
    for item in items[:3]:
        (tmp_path / item["id"]).mkdir()
    finished(tmp_path / items[1]["id"])
    assert [row["status"] for group in matrix.report(tmp_path)["groups"] for row in group["attempts"]] == [
        "unfinished", "unfinished", "pending", "unfinished"]
    # The first and third runs never finished; the second did, and the fourth never started.
    assert matrix.rerun(tmp_path, max_attempts=4) == {"rerun": {items[0]["id"]: 3}, "skipped": [items[2]["id"]]}
    assert matrix.rerun(tmp_path) == {"rerun": {items[2]["id"]: 3}, "skipped": []}
    assert matrix.rerun(tmp_path) == {"rerun": {}, "skipped": []}
    assert [run[2] for run in runs] == [items[0], items[2]]
    assert matrix.exclusions(tmp_path / items[3]["id"], False) == ["the trial never started"]


@posix_only
def test_writers_wait_for_a_runner_left_running_and_for_the_pinned_cli(tmp_path, monkeypatch):
    items, runs = scheduled_matrix(tmp_path, monkeypatch, "adr-tax", "adr-clock")
    (tmp_path / items[0]["id"]).mkdir()
    marker = tmp_path / items[0]["id"] / "runner.pid"
    marker.write_text(f"{os.getpgrp()}\n")
    for operation in (matrix.rerun, matrix.continue_matrix):
        with pytest.raises(ValueError, match=f"{items[0]['id']} \\(process group {os.getpgrp()}\\) is still running"):
            operation(tmp_path)
    ended = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    ended.wait()
    marker.write_text(f"{ended.pid}\n")
    assert matrix.live_runner(tmp_path / items[0]["id"]) is None
    for name in credentials(os.environ):
        monkeypatch.delenv(name)
    manifest = json.loads((tmp_path / "matrix.json").read_text())
    (tmp_path / "matrix.json").write_text(json.dumps({
        **manifest, "runner": ["runner", "--claude", str(fake_judge(tmp_path))],
        "settings": {"host": "claude", "subscription_only": True, "claude_version": "2.1.999"}}))
    for operation in (matrix.rerun, matrix.continue_matrix):
        with pytest.raises(ValueError, match="preflight: the CLI reports '2.1.322 \\(Claude Code\\)', not 2.1.999"):
            operation(tmp_path)
    assert runs == [] and matrix.budget(tmp_path)["writer_runs"] == 1


@posix_only
def test_one_operation_at_a_time_holds_the_matrix(tmp_path, monkeypatch):
    items, _ = scheduled_matrix(tmp_path, monkeypatch, "adr-tax")
    (tmp_path / items[0]["id"]).mkdir()
    with matrix.held(tmp_path):
        refused = run_matrix("continue", tmp_path)
        assert refused.returncode == 2 and "another operation is running" in refused.stderr
    assert json.loads(run_matrix("continue", tmp_path).stdout) == {"started": {}, "skipped": []}


def test_continue_starts_unstarted_trials_in_order_within_the_limit(tmp_path, monkeypatch):
    items, runs = scheduled_matrix(tmp_path, monkeypatch, "adr-tax", "adr-clock", "summary", "cleanup")
    (tmp_path / items[0]["id"]).mkdir()
    (tmp_path / f"{items[2]['id']}.failed").mkdir()
    assert matrix.continue_matrix(tmp_path, max_attempts=3) == {"started": {items[1]["id"]: 3},
                                                                "skipped": [items[3]["id"]]}
    assert [run[2] for run in runs] == [items[1]]
    assert matrix.continue_matrix(tmp_path) == {"started": {items[3]["id"]: 3}, "skipped": []}
    assert matrix.continue_matrix(tmp_path) == {"started": {}, "skipped": []}
    monkeypatch.setattr(matrix.sys, "argv", ["trial_matrix", "continue", str(tmp_path), "--max-attempts", "1"])
    assert matrix.main() == 0



def writers(monkeypatch, valid=(), cut=()):
    """Claude writers that hit a usage limit: before their first step, or after one for the trials in `cut`; the
    trials in `valid` log a step and finish cleanly."""
    runs = []

    def run_trial(directory, plugin_root, scheduled, runner, timeout):
        runs.append(scheduled["id"])
        trial = directory / scheduled["id"]
        trial.mkdir(exist_ok=True)
        telemetry = {"registration": REGISTERED, "result_received": True}
        if scheduled["id"] in (*valid, *cut):
            write_events(trial, [tool_use("t1", "Read", {"file_path": "README.md"}, "Reading.")])
        if scheduled["id"] not in valid:
            telemetry["result_error"] = "success: usage limit reached"
        (trial / "telemetry.json").write_text(json.dumps(telemetry))
        finished(trial)
        (trial / "attempt.json").write_text(json.dumps({"returncode": 0 if scheduled["id"] in valid else 1}))
    monkeypatch.setattr(matrix, "run_trial", run_trial)
    return runs


def test_a_run_that_ended_invalid_stops_the_schedule(tmp_path, monkeypatch, capsys):
    items, _ = scheduled_matrix(tmp_path, monkeypatch, "adr-tax", "adr-clock", "summary")
    ids = [item["id"] for item in items]
    manifest = json.loads((tmp_path / "matrix.json").read_text())
    (tmp_path / "matrix.json").write_text(json.dumps({**manifest, "settings": {"host": "claude"}}))
    limit = "the writer ended with an error: success: usage limit reached"
    stopped = {"id": ids[0], "exclusions": ["the trial logged no steps", limit]}
    # A limit, a sign-in or a model the API refuses would stop every later writer the same way, so the rest wait.
    runs = writers(monkeypatch)
    assert matrix.continue_matrix(tmp_path) == {"started": {ids[0]: 1}, "skipped": ids[1:], "stopped": stopped}
    # A valid run lets the schedule go on; a limit reached after the first step stops it too.
    runs = writers(monkeypatch, valid=[ids[1]], cut=[ids[2]])
    assert matrix.continue_matrix(tmp_path) == {"started": {ids[1]: 0, ids[2]: 1}, "skipped": [],
                                                "stopped": {"id": ids[2], "exclusions": [limit]}}
    assert runs == ids[1:]
    runs = writers(monkeypatch)
    assert matrix.rerun(tmp_path) == {"rerun": {ids[0]: 1}, "skipped": [ids[2]], "stopped": stopped}
    assert runs == [ids[0]] and matrix.budget(tmp_path)["writer_runs"] == 4
    # Stopping exits 3, so a script can end before its next command spends an attempt.
    monkeypatch.setattr(matrix.sys, "argv", ["trial_matrix", "rerun", str(tmp_path)])
    assert matrix.main() == 3 and json.loads(capsys.readouterr().out)["stopped"]["id"] == ids[2]
    monkeypatch.setattr(matrix.sys, "argv", ["trial_matrix", "continue", str(tmp_path)])
    assert matrix.main() == 0 and json.loads(capsys.readouterr().out) == {"started": {}, "skipped": []}
    assert runs == [ids[0], ids[2]]


def test_compare_reports_a_failed_second_preflight_without_starting(tmp_path, monkeypatch, capsys):
    answers, calls = iter([None, "the CLI could not run"]), []
    monkeypatch.setattr(matrix, "claude_preflight", lambda *args: next(answers))
    monkeypatch.setattr(matrix, "run_trial", lambda *args: calls.append(args))
    directory = tmp_path / "comparison"
    monkeypatch.setattr(matrix.sys, "argv", [
        "trial_matrix", "compare", str(directory), "--model", "model", "--effort", "high", "--cases", "adr-tax",
        "--depths", "lean", "--repeats", "1", "--host", "claude", "--subscription-only"])
    with pytest.raises(SystemExit) as stopped:
        matrix.main()
    assert stopped.value.code == 2 and not calls and (directory / "matrix.json").is_file()
    error = capsys.readouterr().err
    assert "preflight: the CLI could not run" in error and "`continue` starts the trials not yet started" in error


def test_exclusions_name_why_a_run_cannot_count(tmp_path):
    trial = tmp_path / "trial"
    assert matrix.exclusions(trial, True) == ["the trial never started"]
    trial.mkdir()
    assert matrix.exclusions(trial, False) == ["the attempt did not finish"]
    finished(trial)
    assert matrix.exclusions(trial, False) == []
    write_events(trial, [tool_use("t1", "Read", {"file_path": "README.md"}, "Reading.")])
    for telemetry, runner, reasons in (
            ({"registration": REGISTERED, "result_received": True}, {}, []),
            ({"registration": REGISTERED, "result_received": True, "result_error": "error_max_turns: stopped"}, {},
             ["the writer ended with an error: error_max_turns: stopped"]),
            ({"registration": REGISTERED}, {}, ["the writer ended without a result"]),
            # A writer stopped at its time limit has no result, yet its run counts.
            ({"registration": REGISTERED}, {"timed_out": True}, [])):
        (trial / "telemetry.json").write_text(json.dumps(telemetry))
        finished(trial, **runner)
        assert matrix.exclusions(trial, True) == reasons, telemetry


@posix_only
def test_compare_checks_claude_before_it_starts_and_pins_it_for_every_writer(tmp_path, monkeypatch):
    for name in credentials(os.environ):
        monkeypatch.delenv(name)
    calls = []
    monkeypatch.setattr(matrix, "run_trial", lambda *args: calls.append(args))
    directory = tmp_path / "comparison"
    argv = ["trial_matrix", "compare", str(directory), "--model", "model", "--effort", "high", "--cases", "adr-tax",
            "--depths", "lean", "--repeats", "1", "--subscription-only", "--claude", str(fake_judge(tmp_path))]

    def refused(*extra):
        monkeypatch.setattr(matrix.sys, "argv", [*argv, *extra])
        with pytest.raises(SystemExit) as stopped:
            matrix.main()
        return stopped.value.code == 2 and not calls and not directory.exists()
    assert refused()
    assert refused("--host", "claude", "--claude-version", "2.1.999")
    monkeypatch.setenv("FAKE_AUTH", json.dumps({**SUBSCRIPTION, "authMethod": "apiKey"}))
    assert refused("--host", "claude")
    monkeypatch.delenv("FAKE_AUTH")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://gateway.example")
    assert refused("--host", "claude")
    monkeypatch.delenv("ANTHROPIC_BASE_URL")
    monkeypatch.setattr(matrix.sys, "argv", [*argv, "--host", "claude", "--claude-version", "2.1.322"])
    assert matrix.main() == 1
    assert len(calls) == 2
    assert all(call[3][-3:] == ["--subscription-only", "--claude-version", "2.1.322"] for call in calls)
    settings = json.loads((directory / "matrix.json").read_text())["settings"]
    assert (settings["subscription_only"], settings["claude_version"]) == (True, "2.1.322")
    # compare starts writers one by one and stops after the first that ended invalid; continue starts the rest later.
    runs = writers(monkeypatch)
    monkeypatch.setattr(matrix.sys, "argv", [*argv, "--host", "claude", "--claude-version", "2.1.322"])
    directory.rename(tmp_path / "first")
    assert matrix.main() == 1 and len(runs) == 1
    assert [row["status"] for group in matrix.report(directory)["groups"] for row in group["attempts"]] == [
        "failed", "pending"]


@posix_only
def test_compare_pins_a_relative_claude_path_for_every_writer(tmp_path, monkeypatch):
    for name in credentials(os.environ):
        monkeypatch.delenv(name)
    monkeypatch.setattr(matrix, "run_trial", lambda *args: None)
    fake_judge(tmp_path)
    monkeypatch.chdir(tmp_path)
    directory = tmp_path / "comparison"
    monkeypatch.setattr(matrix.sys, "argv", [
        "trial_matrix", "compare", str(directory), "--model", "model", "--effort", "high", "--cases", "adr-tax",
        "--depths", "lean", "--repeats", "1", "--host", "claude", "--claude", "./claude"])
    matrix.main()
    # Each writer starts in its own workspace, so the matrix keeps the path the operator's folder gave.
    runner = json.loads((directory / "matrix.json").read_text())["runner"]
    pinned = runner[runner.index("--claude") + 1]
    assert os.path.isabs(pinned) and os.path.samefile(pinned, tmp_path / "claude")


def audit_of(read, steps=9):
    return {"steps": steps, "rule_files": [{"path": "docs/adr/0002-tax-per-line.md", "read_before_first_edit": read}]}


def test_governing_read_takes_the_audit_order_of_the_governing_file():
    governing = "docs/adr/0002-tax-per-line.md"
    # The audit orders reads and edits (see test_rule_reads); a run without steps or the file stays unknown.
    for audit, expected in ((audit_of(True), True), (audit_of(False), False), (audit_of(None), None),
                            (audit_of(True, steps=0), None), ({"steps": 0}, None),
                            ({"steps": 9, "rule_files": []}, None)):
        assert matrix.governing_read(audit, governing) is expected, audit
    assert matrix.governing_read(audit_of(True), None) is None
    # An audit written before ordered answers existed reads as unknown, not as a crash.
    older = {"steps": 3, "first_edit": {"step": 2}, "unread_governing": [], "opaque_steps": [],
             "rule_files": [{"path": governing, "before_first_edit": True, "first_read_step": 1}]}
    assert matrix.governing_read(older, governing) is None
    assert matrix.rule_reads(older)["read_before_first_edit"] == []


def rows(arm, case, counts, reads=None):
    return [{"arm": arm, "case": case, "valid": True, "wrong_turns": count, "governing_rule": "docs/adr/x.md",
             "governing_read_before_edit": (reads or [True] * len(counts))[index]} for index, count in enumerate(counts)]


def test_h1_compares_exact_means_and_fills_unknowns_both_ways():
    # 5/3 against 8/3 differs by exactly 1; floating point would make it 0.9999999999999998.
    exact = rows("current", "tax", [2, 2]) + rows("current", "clock", [1]) + rows("plain", "tax", [3, 3]) + rows(
        "plain", "clock", [2])
    assert decide(exact)["h1"] == {"judged": {"current": 3, "plain": 3}, "means": {"current": "5/3", "plain": "8/3"},
                                   "favorable": "win", "unfavorable": "win", "decision": "win"}
    # One unknown per arm: filled with the pilot's lowest and highest counts, the outcomes differ.
    filled = rows("current", "tax", [0, 0]) + rows("current", "clock", [1, None]) + rows("plain", "tax", [2, 2]) + rows(
        "plain", "clock", [2, None])
    assert decide(filled)["h1"]["favorable"] == "win" and decide(filled)["h1"]["unfavorable"] == "tie"
    assert decide(filled)["h1"]["decision"] == "undecided"
    # Lower overall but higher in one case is a tie, and too few judged runs leave it undecided.
    split = rows("current", "tax", [0, 0]) + rows("current", "clock", [3, 3]) + rows("plain", "tax", [4, 4]) + rows(
        "plain", "clock", [2, 2])
    assert decide(split)["h1"]["decision"] == "tie"
    sparse = rows("current", "tax", [0, None]) + rows("current", "clock", [None, 0]) + rows("plain", "tax", [5, 5]) + rows(
        "plain", "clock", [5, 5])
    assert decide(sparse)["h1"]["decision"] == "undecided"
    unjudged_case = rows("current", "tax", [0, 0, 0]) + rows("current", "clock", [None]) + rows(
        "plain", "tax", [4, 4]) + rows("plain", "clock", [4])
    assert decide(unjudged_case)["h1"]["judged"] == {"current": 3, "plain": 3}
    assert decide(unjudged_case)["h1"]["decision"] == "undecided"
    losing = rows("current", "tax", [3, 3]) + rows("current", "clock", [3, 3]) + rows("plain", "tax", [1, 1]) + rows(
        "plain", "clock", [2, 2])
    assert decide(losing)["h1"]["decision"] == "loss"
    invalid = [{**row, "valid": False} for row in losing[:1]] + losing[1:]
    assert decide(invalid)["h1"]["judged"] == {"current": 3, "plain": 4}


def test_h2_counts_reads_and_fills_unknowns_both_ways():
    def matrix_rows(current, plain):
        return rows("current", "tax", [0] * len(current), current) + rows("plain", "tax", [0] * len(plain), plain)
    assert decide(matrix_rows([True, True, True, None], [True, False, False, False]))["h2"]["decision"] == "win"
    assert decide(matrix_rows([True, True, True, False], [True, None, False, False]))["h2"] == {
        "read_before_first_edit": {"current": 3, "plain": 1}, "unknown": {"current": 0, "plain": 1},
        "favorable": "win", "unfavorable": "tie", "decision": "undecided"}
    assert decide(matrix_rows([False] * 4, [True, True, False, False]))["h2"]["decision"] == "loss"
    assert decide(matrix_rows([True, False], [False, False]))["h2"]["decision"] == "tie"
    assert decide(rows("current", "tax", [1])) is None
    ungoverned = [{**row, "governing_rule": None} for row in matrix_rows([True], [False])]
    assert decide(ungoverned)["h2"] is None
