#!/usr/bin/env python3
"""Pinned native writer adapters; observed usage is not proof of accepted work."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

# Claude Code warns and ignores an unknown --effort, so the harness rejects it before launch.
EFFORTS = {"codex": ("low", "medium", "high", "xhigh"), "claude": ("low", "medium", "high", "xhigh", "max")}
EFFORT_CHOICES = tuple(dict.fromkeys(effort for efforts in EFFORTS.values() for effort in efforts))
# One list for --tools and --allowedTools. Claude Code 2.1.304 keeps TodoWrite off by default and drops
# unknown or disabled names silently, so telemetry compares the init event's tools with this list.
CLAUDE_TOOLS = "Read,Edit,Write,Bash,Glob,Grep,Skill,Agent,TaskCreate,TaskGet,TaskList,TaskUpdate"
# The init event reports the Agent tool as Task.
REQUESTED_CLAUDE_TOOLS = frozenset("Task" if name == "Agent" else name for name in CLAUDE_TOOLS.split(","))
# A writer started from inside Claude Code would inherit that session's variables: its session and messaging
# ids, entrypoint and plugin data, plus the effort and model aliases from its settings. Credentials, the config
# location, client certificates and provider routing (Bedrock, Vertex AI, Foundry, gateways) pass through.
CLAUDE_PASSTHROUGH = re.compile(
    r"ANTHROPIC_(API_KEY|AUTH_TOKEN|BASE_URL|CUSTOM_HEADERS|SMALL_FAST_MODEL_AWS_REGION|(BEDROCK|VERTEX|FOUNDRY|AWS)_\w+)"
    r"|CLAUDE_CONFIG_DIR|CLAUDE_CODE_(OAUTH_TOKEN|CLIENT_CERT|CLIENT_KEY|CLIENT_KEY_PASSPHRASE"
    r"|(USE|SKIP)_(BEDROCK|VERTEX|FOUNDRY|GATEWAY|MANTLE|ANTHROPIC_AWS|ANTHROPIC_GOOGLE_CLOUD)(_AUTH)?)")


# Passed-through settings that keep the CLI on its own sign-in; every other one routes or bills elsewhere.
SIGN_IN = frozenset({"CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN"})
# The sign-in kind `claude auth status` reports; its other fields name the account and are never kept.
AUTH_FIELDS = ("loggedIn", "authMethod", "apiProvider", "subscriptionType")


def credentials(environment) -> list[str]:
    """Set API keys, tokens, gateways and cloud-provider settings a Claude call would receive."""
    return sorted(name for name, value in environment.items()
                  if value and CLAUDE_PASSTHROUGH.fullmatch(name) and name not in SIGN_IN)


def sign_in(executable: str, environment: dict) -> dict:
    """The CLI's sign-in kind from `auth status`; every field is None when the status cannot be read."""
    try:
        status = json.loads(subprocess.run([executable, "auth", "status"], stdin=subprocess.DEVNULL,
                                           capture_output=True, text=True, env=environment, timeout=30).stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        status = None
    return {key: status.get(key) if isinstance(status, dict) else None for key in AUTH_FIELDS}


def subscription_problem(executable: str, environment: dict) -> tuple[str | None, dict]:
    """Why a Claude call would not run on a claude.ai subscription sign-in, if it would not, and the sign-in found."""
    found = sign_in(executable, environment)
    if names := credentials(environment):
        return f"credential settings are set: {', '.join(names)}", found
    if (found["loggedIn"], found["authMethod"], found["apiProvider"]) != (True, "claude.ai", "firstParty"):
        return (f"the CLI is signed in with {found['authMethod']!r} through {found['apiProvider']!r}, "
                "not a claude.ai subscription"), found
    return None, found


def version_problem(output: str, expected: str | None) -> str | None:
    """Why `--version` output is not the expected version, if it is not."""
    if expected is None or output.split()[:1] == [expected]:
        return None
    return f"the CLI reports {output.strip()!r}, not {expected}"


def require_effort(host: str, effort: str) -> str:
    if effort not in EFFORTS[host]:
        raise ValueError(f"{host} does not accept {effort!r} effort; choose one of {', '.join(EFFORTS[host])}")
    return effort


def within(path: str, folder: str) -> bool:
    """Whether an absolute path is a folder or lies inside it, as given or with links resolved."""
    if not os.path.isabs(path):
        return False
    for form in {os.path.normpath(path), os.path.realpath(path)}:
        for root in {os.path.normpath(folder), os.path.realpath(folder)}:
            try:
                if os.path.commonpath([form, root]) == root:
                    return True
            except ValueError:  # Another drive on Windows.
                continue
    return False


def executable_path(name: str) -> str:
    """A CLI's absolute path as the launching shell finds it, so a writer whose PATH lost that entry, or that starts
    in another folder, runs the CLI the version check ran. A name the shell does not find stays as given."""
    found = shutil.which(name)
    return os.path.abspath(found) if found else name


def writer_environment(host: str, environ, workspace: str | None = None) -> tuple[dict, list[str]]:
    """The writer's environment and the inherited names it drops.

    Claude auto-memory is on by default and keyed by the workspace path, so a second session in the same
    workspace would read what the first one saved; it stays off for every Claude writer. A Claude writer also gets
    no OpenAI or Codex settings and a Codex home on the null device, so a Codex CLI on PATH finds no sign-in and the
    writer cannot start model runs outside the trial's budget. The launching shell's PWD and OLDPWD stay out too: they
    name the folder the trial started from, not the workspace the writer runs in. So does every path into that folder,
    such as VIRTUAL_ENV, or an entry of a list like PATH, unless the folder holds the home folder, where the CLI's own
    paths live, or the path lies in the writer's own workspace, such as the harness's PYTHONPATH; passed-through Claude
    settings keep theirs.
    """
    if host != "claude":
        return dict(environ), []
    removed = [name for name in environ if name in ("PWD", "OLDPWD") or name.startswith(("OPENAI_", "CODEX_"))
               or (name.startswith(("CLAUDE", "ANTHROPIC_")) and not CLAUDE_PASSTHROUGH.fullmatch(name))]
    environment = {name: value for name, value in environ.items() if name not in removed}
    launched = environ.get("PWD", "")
    if os.path.isabs(launched) and not within(environ.get("HOME") or os.path.expanduser("~"), launched):
        for name, value in list(environment.items()):
            entries = value.split(os.pathsep)
            kept = [entry for entry in entries
                    if not within(entry, launched) or workspace is not None and within(entry, workspace)]
            if CLAUDE_PASSTHROUGH.fullmatch(name) or len(kept) == len(entries):
                continue
            if kept:
                environment[name] = os.pathsep.join(kept)
            else:
                del environment[name]
                removed.append(name)
    removed.sort()
    environment["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    environment["CODEX_HOME"] = os.devnull
    return environment, removed


def changed_names(environ, environment: dict) -> list[str]:
    """The inherited names a writer's environment gives another value, such as a list that lost entries."""
    return sorted(name for name, value in environment.items() if name in environ and environ[name] != value)


def loaded_plugin(record: dict) -> str | None:
    """The plugin root a writer loads: the trial's, except in the plain arm."""
    return record["plugin_root"] if record.get("plugin_root") and not record.get("plain_agent") else None


def plugin_entries(init_event: dict) -> list:
    listed = init_event.get("plugins")
    return listed if isinstance(listed, list) else [] if listed is None else [str(listed)]


def loads_root(item, root: str | None) -> bool:
    """Whether a registered plugin entry was loaded from root, a real path."""
    path = item.get("path") if isinstance(item, dict) else None
    return root is not None and isinstance(path, str) and os.path.realpath(path) == root


def registration(init_event: dict, plugin_root: str | None) -> dict:
    """What a Claude writer registered; a plugin is expected only when built in or loaded from plugin_root.

    An entry that is not a {name, path, source} object, or a plugins field that is not a list, is unexpected.
    """
    items = plugin_entries(init_event)
    root = os.path.realpath(plugin_root) if plugin_root else None

    def expected(item) -> bool:
        return isinstance(item, dict) and (str(item.get("source", "")).endswith("@builtin") or loads_root(item, root))

    def name(item) -> str:
        return str(item.get("name")) if isinstance(item, dict) else str(item)

    def text(key: str) -> str | None:
        return init_event[key] if isinstance(init_event.get(key), str) else None
    return {"plugins": sorted(name(item) for item in items),
            "unexpected_plugins": sorted(name(item) for item in items if not expected(item)),
            "api_key_source": text("apiKeySource"), "output_style": text("output_style")}


def input_totals(uncached, cached, written) -> dict:
    """Split input usage; a missing or invalid count stays unknown instead of zero."""
    valid = [type(value) is int and value >= 0 for value in (uncached, cached, written)]
    return {"input_tokens": uncached + cached + written if all(valid) else None,
            "cached_input_tokens": cached if valid[1] else None,
            "cache_creation_input_tokens": written if valid[2] else None,
            "uncached_input_tokens": uncached if valid[0] else None}


def model_usage_totals(model_usage) -> dict:
    """Sum the result's per-model usage, which also counts subagents; invalid values stay unknown."""
    rows = list(model_usage.values()) if isinstance(model_usage, dict) else []

    def total(key):
        values = [row.get(key) if isinstance(row, dict) else None for row in rows]
        return sum(values) if values and all(type(value) is int and value >= 0 for value in values) else None

    return {**input_totals(*map(total, ("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens"))),
            "output_tokens": total("outputTokens")}


def command_phase(command: str) -> str:
    if re.search(r"\b(plan-setup|lint-plan|lint-evidence)\b|--phase[ =]+plan\b", command):
        return "forge_planning"
    if re.search(r"\b(implement-setup|implement-record-section|implement-progress)\b|--phase[ =]+implement\b", command):
        return "forge_implementation"
    if re.search(r"\b(pytest|unittest|node --test|npm test|cargo test|go test)\b", command):
        return "verification"
    return "other"


class Telemetry:
    def __init__(self):
        self.usage = []
        self.events = 0
        self.started = {}
        self.failed = set()
        self.phases = defaultdict(Counter)
        self.command_retries = 0

    def observe(self, event: dict, elapsed: float):
        self.events += 1
        if event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
            self.usage.append(event["usage"])
        item = event.get("item", {})
        if item.get("type") != "command_execution":
            return
        identity = item.get("id")
        if event.get("type") == "item.started":
            self.started[identity] = elapsed
        elif event.get("type") == "item.completed":
            command = item.get("command", "")
            phase = self.phases[command_phase(command)]
            phase["commands"] += 1
            phase["observed_output_bytes"] += len(item.get("aggregated_output", "").encode())
            if identity in self.started:
                phase["observed_command_seconds"] += max(0, elapsed - self.started.pop(identity))
            else:
                phase["commands_without_start"] += 1
            if command in self.failed:
                self.command_retries += 1
            if item.get("exit_code") not in (None, 0):
                phase["failed_commands"] += 1
                self.failed.add(command)
            else:
                self.failed.discard(command)

    def summary(self) -> dict:
        totals = {}
        for key in ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens"):
            values = [row.get(key) for row in self.usage]
            totals[key] = sum(values) if values and all(type(v) is int and v >= 0 for v in values) else None
        input_tokens, cached = totals["input_tokens"], totals["cached_input_tokens"]
        totals["uncached_input_tokens"] = input_tokens - cached if input_tokens is not None and cached is not None and input_tokens >= cached else None
        return {"source": "codex exec JSONL", "usage": self.usage or None, "totals": totals,
                "events": self.events, "commands_by_phase": dict(self.phases),
                "observed_command_retries": self.command_retries, "api_retries": None,
                "limits": "Phases classify observed commands, not model thinking or phase tokens. Command durations are event receipt intervals and may overlap. Output byte counts cover emitted event text, which may be truncated by Codex. Retries count identical commands after a failed exit; API retries are unknown. Requested model identity is not an attested backend version."}


class ClaudeTelemetry(Telemetry):
    def __init__(self, plugin_root: str | None = None):
        super().__init__()
        self.commands = {}
        self.models = set()
        self.result = None
        self.tools = None
        self.plugin_root = plugin_root
        self.registration = None
        self.plugin_missing = False

    def observe(self, event: dict, elapsed: float):
        self.events += 1
        message = event.get("message")
        message = message if isinstance(message, dict) else {}
        if isinstance(message.get("model"), str):
            self.models.add(message["model"])
        if event.get("type") == "system" and event.get("subtype") == "init":
            if isinstance(event.get("tools"), list):
                self.tools = sorted({name for name in event["tools"] if isinstance(name, str)})
            self.registration = registration(event, self.plugin_root)
            root = os.path.realpath(self.plugin_root) if self.plugin_root else None
            self.plugin_missing = root is not None and not any(loads_root(item, root) for item in plugin_entries(event))
        if event.get("type") == "result":
            self.result = event
            self.usage = [event["usage"]] if isinstance(event.get("usage"), dict) else []
        for block in message.get("content", []) if isinstance(message.get("content"), list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("name") == "Bash":
                command = block.get("input")
                command = command.get("command") if isinstance(command, dict) else None
                if isinstance(block.get("id"), str) and isinstance(command, str):
                    self.commands[block["id"]] = (command, elapsed)
            elif block.get("type") == "tool_result" and isinstance(block.get("tool_use_id"), str) and block["tool_use_id"] in self.commands:
                command, started = self.commands.pop(block["tool_use_id"])
                phase = self.phases[command_phase(command)]
                phase["commands"] += 1
                phase["observed_command_seconds"] += max(0, elapsed - started)
                phase["observed_output_bytes"] += len(json.dumps(block.get("content", "")).encode())
                if command in self.failed:
                    self.command_retries += 1
                if block.get("is_error"):
                    phase["failed_commands"] += 1
                    self.failed.add(command)
                else:
                    self.failed.discard(command)

    def stop_reason(self, subscription_only: bool = False) -> str | None:
        """Why a registered writer must stop: a plugin it should not load, its own plugin missing, or, when only a
        subscription sign-in may run, any API key source."""
        found = self.registration
        if found is None:
            return None
        if found["unexpected_plugins"]:
            return f"Stopped: the writer registered unexpected plugins: {', '.join(found['unexpected_plugins'])}"
        if self.plugin_missing:
            return "Stopped: the writer did not register the trial's plugin"
        if subscription_only and found["api_key_source"] != "none":
            return f"Stopped: the writer's API key source is {found['api_key_source']!r}, not a subscription sign-in"
        return None

    def result_error(self) -> str | None:
        """The final result's error subtype and text when the CLI ended with an error."""
        if not (self.result or {}).get("is_error"):
            return None
        parts = [str(self.result[key]).strip() for key in ("subtype", "result") if self.result.get(key)]
        return ": ".join(parts)[:300] or "error"

    def summary(self) -> dict:
        summary = super().summary()
        usage = self.usage[-1] if self.usage else {}
        totals = summary["totals"]
        totals.update(input_totals(*(usage.get(key) for key in
                                     ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))))
        top_level = dict(totals)
        result = self.result or {}
        cost = result.get("total_cost_usd")
        model_usage = result.get("modelUsage") if isinstance(result.get("modelUsage"), dict) and result["modelUsage"] else None
        if model_usage:
            totals.update(model_usage_totals(model_usage))
        stats = result.get("subagent_stats")
        return {**summary, "source": "claude print stream-json", "observed_models": sorted(self.models),
                "reported_cost_usd": cost if type(cost) in (int, float) and math.isfinite(cost) and cost >= 0 else None,
                "cost_basis": "CLI estimate, not subscription billing", "result_received": self.result is not None,
                "permission_denials": result.get("permission_denials"),
                "totals_source": None if self.result is None else "modelUsage" if model_usage else "result usage",
                "top_level_totals": top_level, "model_usage": model_usage,
                "subagent_stats": stats if isinstance(stats, dict) else None, "registered_tools": self.tools,
                "missing_tools": None if self.tools is None else sorted(REQUESTED_CLAUDE_TOOLS - set(self.tools)),
                "registration": self.registration, "result_error": self.result_error(),
                "limits": "Final result usage only; assistant usage is not added twice. Totals use the result's per-model usage, which includes subagents, when the CLI reports it; top_level_totals keep the result usage of the top-level loop. Input totals include uncached, cache reads and cache writes. Command timing uses received tool events. Missing fields remain unknown. CLI costs are estimates, not charges; model names are reported, not independently attested."}


def writer_command(host: str, executable: str, model: str, effort: str, record: dict) -> list[str]:
    require_effort(host, effort)
    if host == "codex":
        return [executable, "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral", "--json",
                "--sandbox", "workspace-write", "--skip-git-repo-check", "--model", model,
                "-c", 'approval_policy="never"', "-c", f'model_reasoning_effort="{effort}"', "-"]
    # Verified on Claude Code 2.1.322: --restricted turns every setting source off and overrides any --setting-sources
    # value; "" also means none. A `user` or `project` source would load the operator's memory (~/.claude/CLAUDE.md
    # and rules for workspaces under $HOME), plugins and hooks, so the runner also stops a writer that registers a
    # plugin other than the built-ins and the trial's own.
    command = [executable, "--print", "--output-format", "stream-json", "--verbose", "--model", model,
               "--effort", effort, "--restricted", "--setting-sources", "", "--no-session-persistence", "--strict-mcp-config",
               "--mcp-config", '{"mcpServers":{}}', "--permission-mode", "acceptEdits",
               "--permission-prompts", "none", "--tools", CLAUDE_TOOLS, "--allowedTools", CLAUDE_TOOLS]
    if plugin_root := loaded_plugin(record):
        # --restricted keeps file tools inside working directories, and the plugin's skills read their references.
        command.extend(["--plugin-dir", plugin_root, "--add-dir", plugin_root])
    return command


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=("codex", "claude"), default="codex")
    parser.add_argument("--model", required=True)
    parser.add_argument("--effort", required=True, choices=EFFORT_CHOICES)
    parser.add_argument("--codex", default="codex")
    parser.add_argument("--claude", default="claude")
    parser.add_argument("--subscription-only", action="store_true",
                        help="Claude: launch only on a claude.ai subscription sign-in without credential settings, and "
                             "stop a writer whose API key source is not none")
    parser.add_argument("--claude-version", help="Claude: launch only this CLI version")
    args = parser.parse_args()
    trial = Path.cwd().parent
    record_path = trial / "trial.json"
    record = json.loads(record_path.read_text()) if record_path.exists() else {}
    executable = executable_path(args.claude if args.host == "claude" else args.codex)
    try:
        command = writer_command(args.host, executable, args.model, args.effort, record)
    except ValueError as exc:
        parser.error(str(exc))
    version = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=10)
    environment, removed = writer_environment(args.host, os.environ, str(Path.cwd()))
    telemetry = ClaudeTelemetry(loaded_plugin(record)) if args.host == "claude" else Telemetry()
    signed_in = None
    def persist(code=None):
        report = {**telemetry.summary(), "host": args.host, "model": args.model, "effort": args.effort,
                  "command": command, args.host + "_version": version.stdout.strip(), "returncode": code,
                  "removed_environment": removed, "changed_environment": changed_names(os.environ, environment),
                  **({"sign_in": signed_in} if signed_in else {})}
        temporary = trial / "telemetry.tmp"
        temporary.write_text(json.dumps(report) + "\n")
        temporary.replace(trial / "telemetry.json")

    if args.host == "claude":
        refused = version_problem(version.stdout, args.claude_version)
        if args.subscription_only and refused is None:
            refused, signed_in = subscription_problem(executable, environment)
        if refused:
            # Nothing ran, so the registration records only why the writer never started.
            telemetry.registration = {**registration({}, None), "error": f"Stopped before launch: {refused}"}
            print(telemetry.registration["error"], file=sys.stderr, flush=True)
            persist(1)
            return 1
    # The trial process starts the runner as a process group's leader; while the group lives, no rerun replaces it.
    marker = trial / "runner.pid"
    marker.write_text(f"{os.getpgrp() if os.name == 'posix' else os.getpid()}\n")
    start = time.monotonic()
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=environment)
    process.stdin.write(sys.stdin.read())
    process.stdin.close()
    stopped = False
    with (trial / "agent-events.jsonl").open("w") as log:
        for line in process.stdout:
            log.write(line)
            log.flush()
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            telemetry.observe(event, time.monotonic() - start)
            if args.host == "claude" and (reason := telemetry.stop_reason(args.subscription_only)):
                telemetry.registration["error"] = reason
                print(reason, file=sys.stderr, flush=True)
                persist(1)
                stopped = True
                process.terminate()
                break
            item = event.get("item") or {}
            if event.get("type") == "item.completed" and item.get("type") == "agent_message":
                print(item.get("text", ""), flush=True)
            elif args.host == "claude" and event.get("type") == "result":
                print(event.get("result", ""), flush=True)
            persist()
    if stopped:
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        code = 1
    else:
        code = process.wait()
        if args.host == "claude" and code == 0 and (telemetry.result is None or telemetry.result.get("is_error")):
            code = 1
    persist(code)
    marker.unlink(missing_ok=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
