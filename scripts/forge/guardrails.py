"""Opt-in safety guardrails: PreToolUse rules answered by code, never by a model.

The guard reads one host event and denies the call with a reason, or stays silent. It never allows or asks, so the
host's permissions and the other hooks decide everything it leaves alone. Shell analysis is best effort:
interpreters, scripts, MCP tools and calls a host never routes through PreToolUse stay unread, as the hooks
reference says.
"""

from __future__ import annotations

import fnmatch
import importlib
import json
import os
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from functools import cached_property
from itertools import product
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import unquote

from . import policy as _policy
from .guard_shell import (GIT_ENVIRONMENT, GLOB_LIMIT, NESTING_LIMIT, GuardError, Shell, ShellReader, Target,
                          Value, abbreviation, braces, find_parts, option_pairs, wild)

RULES = ("delete-outside-project", "push-remote", "force-push-default", "secret-read", "binary-commit",
         "guard-tamper")
ERROR_RULE = "guard-error"
SELF_TEST_SESSION = f"{_policy.PRODUCT}-self-test"
DEADLINE = 20.0  # Seconds, under the 30 s hook timeout install sets: a host timeout lets the call through.
INPUT_LIMIT = 32 * 1024 * 1024
CONFIG_LIMIT = 1024 * 1024
GIT_TIMEOUT = 10.0
LOGGED_INPUT = 2000
MAX_BYTES = 5 * 1024 * 1024
JUNCTION = 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT; the stat module names it only on Windows.
# Paths stay strings here: pathlib picks its flavor from `os.name` per call, and tests patch it to simulate Windows.
_HELPER = Path(__file__).resolve().parents[1] / "zagrosi_skills.py"


def linked(path: str | os.PathLike[str]) -> bool:
    """A symbolic link, or a Windows junction; either would send a write outside the named tree."""
    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == JUNCTION


def _runtime(name: str) -> ModuleType:
    """A sibling module that reads the package's `CLI_PATH`, which the verified entrypoint sets. This module is also
    importable on its own, with `scripts` on `sys.path`; the package then names the same helper file here."""
    package_name = __name__.rpartition(".")[0]
    package = sys.modules[package_name]
    if not hasattr(package, "CLI_PATH"):
        package.CLI_PATH = _HELPER
    return importlib.import_module(f"{package_name}.{name}")


def _sentence(text: object) -> str:
    text = " ".join(str(text).split()).rstrip(".")
    return f"{text}." if text else "no detail."


# Configuration.

@dataclass(frozen=True)
class Config:
    """`C`: per rule, whether it is on and what it allows. `error` says why an invalid file was ignored whole."""
    path: str
    rules: dict[str, dict[str, Any]] = field(default_factory=dict)
    error: str | None = None

    def enabled(self, rule: str) -> bool:
        return self.rules.get(rule, {}).get("enabled", True)

    def allow(self, rule: str) -> list[str]:
        return self.rules.get(rule, {}).get("allow", [])

    def max_bytes(self) -> int:
        return self.rules.get(RULES[4], {}).get("max_bytes", MAX_BYTES)


def config_path(target_dir: str | os.PathLike[str]) -> str:
    return os.path.join(os.fspath(target_dir), _policy.STATE_DIRS[0], "guardrails.json")


def _read_no_follow(path: str, limit: int) -> bytes:
    """A regular file's bytes, refusing a link at the file or its folder; a FIFO never blocks the read."""
    for part in (path, os.path.dirname(path)):
        if linked(part):
            raise ValueError(f"{part} is a symbolic link or junction")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError(f"{path} is not a regular file")
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path} is larger than {limit} bytes")
    return data


def _validated(document: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(document, dict):
        raise ValueError("the file must hold a JSON object")
    if unknown := sorted(set(document) - {"version", "rules"}):
        raise ValueError(f"unknown key {unknown[0]!r}")
    if type(document.get("version")) is not int or document["version"] != 1:
        raise ValueError('"version" must be 1')
    rules = document.get("rules", {})
    if not isinstance(rules, dict):
        raise ValueError('"rules" must be an object')
    for rule, settings in rules.items():
        if rule not in RULES:
            raise ValueError(f"unknown rule {rule!r}")
        if not isinstance(settings, dict):
            raise ValueError(f"rules.{rule} must be an object")
        keys = {"enabled", "allow", *(("max_bytes",) if rule == RULES[4] else ())}
        if unknown := sorted(set(settings) - keys):
            raise ValueError(f"unknown key rules.{rule}.{unknown[0]}")
        if not isinstance(settings.get("enabled", True), bool):
            raise ValueError(f"rules.{rule}.enabled must be true or false")
        allow = settings.get("allow", [])
        if not isinstance(allow, list) or not all(isinstance(item, str) and item.strip() for item in allow):
            raise ValueError(f"rules.{rule}.allow must be a list of non-empty strings")
        limit = settings.get("max_bytes", 0)
        if type(limit) is not int or limit < 0:
            raise ValueError(f"rules.{rule}.max_bytes must be a whole number of bytes")
    return rules


def load_config(target_dir: str | os.PathLike[str]) -> Config:
    """`C`, read on every call. An invalid file is ignored whole: every rule stays on, with nothing allowed."""
    path = config_path(target_dir)
    try:
        raw = _read_no_follow(path, CONFIG_LIMIT)
    except FileNotFoundError:
        return Config(path)
    except (OSError, ValueError) as exc:
        return Config(path, error=str(exc))
    try:
        return Config(path, _validated(json.loads(raw.decode("utf-8-sig"))))
    except RecursionError:  # Python 3.14 words it as a stack overflow, earlier versions as recursion.
        return Config(path, error="its JSON is nested too deep")
    except ValueError as exc:  # Invalid JSON, UTF-8 or settings.
        return Config(path, error=str(exc) or type(exc).__name__)


# Answers.

@dataclass(frozen=True)
class Finding:
    """One broken rule: why, as a sentence, and the change that would allow it, addressed to the user. `allow`
    holds the entries whose addition to the rule's `allow` would pass it, as `how` names them."""
    rule: str
    reason: str
    how: str
    allow: tuple[str, ...] = ()


def _error(detail: Any) -> Finding:
    return Finding(ERROR_RULE, f"the guard could not check this call: {_sentence(detail)}",
                   "the user fixes the cause, or removes the guard by running hooks uninstall --guardrails")


def _reason(tool: str, findings: list[Finding], config: Config | None, note: str) -> str:
    """`<product> guardrails denied this <tool> call:`, why `C` was ignored, one line per rule naming up to two more
    of its findings, then where the denial was logged."""
    lines = [f"{_policy.PRODUCT} guardrails denied this {tool} call:"]
    if config is not None and config.error:  # First, as it explains reasons that contradict the file.
        lines.append(f"config ignored: {_sentence(config.error)}")
    by_rule: dict[str, list[Finding]] = {}
    for finding in findings:
        by_rule.setdefault(finding.rule, []).append(finding)
    for rule, group in by_rule.items():
        # A finding no allow entry can pass leads, so its hint holds for the whole group.
        lead = next((finding for finding in group if not finding.allow), group[0])
        others = [finding.reason.rstrip(".") for finding in group if finding is not lead]
        if len(others) > 2:
            others[2:] = [f"and {len(others) - 2} more"]
        also = f" Also: {'; '.join(others)}." if others else ""
        lines.append(f"- {rule}: {lead.reason}{also} To allow: {lead.how}.")
    lines.append(note)
    return "\n".join(lines)


def _deny(reason: str) -> dict[str, Any]:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def _append(state: str, line: bytes) -> str:
    """One append to `<state>/guardrails/denials.jsonl`, refusing links on every component below the run or project."""
    folder = os.path.join(state, "guardrails")
    path = os.path.join(folder, "denials.jsonl")
    no_follow = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    for part in (state, folder):
        if linked(part):
            raise ValueError(f"{part} is a symbolic link or junction")
        try:
            os.mkdir(part)
        except FileExistsError:
            pass
        if linked(part) or not os.path.isdir(part):
            raise ValueError(f"{part} is not a folder")
    try:  # The folder ignores itself, so Git never lists the log.
        descriptor = os.open(os.path.join(folder, ".gitignore"), os.O_WRONLY | os.O_CREAT | os.O_EXCL | no_follow,
                             0o644)
    except FileExistsError:
        pass
    else:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(b"*\n")
    if linked(path):
        raise ValueError(f"{path} is a symbolic link or junction")
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | no_follow | getattr(os, "O_NONBLOCK", 0),
                         0o600)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError(f"{path} is not a regular file")
        os.write(descriptor, line)
    finally:
        os.close(descriptor)
    return path


def _record(event: dict[str, Any], findings: list[Finding], host: str | None) -> bytes:
    redact = _runtime("verification").redact
    tool_input = event.get("tool_input")
    text = json.dumps(tool_input, ensure_ascii=False) if tool_input is not None else ""
    record = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
              "host": host, "session": event.get("session_id"), "tool": event.get("tool_name"),
              "folder": event.get("cwd"), "rules": sorted({finding.rule for finding in findings}),
              "input": redact(text)[:LOGGED_INPUT]}
    return (json.dumps(record, default=str) + "\n").encode("ascii")  # Escaped: lone surrogates stay encodable.


def _log(event: dict[str, Any], target_dir: str | os.PathLike[str], findings: list[Finding], host: str | None,
         run_dir: Callable[[], Path | None] | None) -> str:
    if event.get("session_id") == SELF_TEST_SESSION:
        return "Not logged: self-test probe."
    try:
        run = run_dir() if run_dir else None
        state = (os.fspath(_runtime("storage").planning_state_dir(Path(run))) if run
                 else os.path.join(os.fspath(target_dir), _policy.STATE_DIRS[0]))
        return f"Logged to {_append(state, _record(event, findings, host))}."
    except Exception as exc:  # The deny stands; the reason says why nothing was logged.
        return f"Not logged: {_sentence(exc)}"


def decide(event: Any, target_dir: str | os.PathLike[str], *, host: str | None = None,
           run_dir: Callable[[], Path | None] | None = None) -> dict[str, Any] | None:
    """The host JSON for one event: a deny naming each broken rule, or None for no decision.

    `run_dir` runs only on a deny and returns the active run, whose state folder then holds the log.
    """
    config = None
    try:
        if not isinstance(event, dict):
            raise GuardError("the hook input is not a JSON object")
        if "hook_event_name" not in event:
            raise GuardError("the event names no hook_event_name")
        if event["hook_event_name"] != "PreToolUse":
            return None
        context = _Context(event, target_dir, host)
        config = context.config
        findings = context.findings()
    except Exception as exc:  # Fail closed: a call no rule can judge is denied.
        findings = [_error(exc)]
    if not findings:
        return None
    event = event if isinstance(event, dict) else {}
    tool = event.get("tool_name")
    return _deny(_reason(tool if isinstance(tool, str) else "tool", findings, config,
                         _log(event, target_dir, findings, host, run_dir)))


def run_event(target_dir: str | os.PathLike[str], *, host: str | None = None,
              run_dir: Callable[[], Path | None] | None = None, deadline: float = DEADLINE) -> int:
    """Answer one event from stdin within `deadline` seconds; exit 0 with a deny, or with nothing printed."""
    answers: list[dict[str, Any] | None] = []

    def work() -> None:
        try:
            stream = getattr(sys.stdin, "buffer", None)
            raw = (stream.read(INPUT_LIMIT + 1) if stream is not None
                   else sys.stdin.read(INPUT_LIMIT + 1).encode("utf-8"))
            if len(raw) > INPUT_LIMIT:
                raise GuardError(f"the hook input is larger than {INPUT_LIMIT} bytes")
            event = json.loads(raw.decode("utf-8"))
        except Exception as exc:  # Unreadable input is denied, never passed.
            failure = [_error(f"the hook input could not be read: {exc}")]
            answers.append(_deny(_reason("tool", failure, None, _log({}, target_dir, failure, host, run_dir))))
            return
        answers.append(decide(event, target_dir, host=host, run_dir=run_dir))

    worker = threading.Thread(target=work, name=f"{_policy.PRODUCT}-guard", daemon=True)
    worker.start()
    worker.join(deadline)
    if answers:
        answer = answers[0]
    else:
        detail = f"no answer within {deadline:g} s" if worker.is_alive() else "the check stopped without an answer"
        answer = _deny(_reason("tool", [_error(detail)], None, f"Not logged: {detail}."))
    if answer is not None:
        print(json.dumps(answer), flush=True)  # ASCII, so no console encoding can fail the deny.
    return 0


class _Context(ShellReader):
    """One event as the rules see it, with `C` and Git as they are now."""

    def __init__(self, event: dict[str, Any], target_dir: str | os.PathLike[str], host: str | None = None):
        self.config = load_config(target_dir)
        super().__init__(event, target_dir, host)
        self._git: dict[tuple, subprocess.CompletedProcess[bytes]] = {}
        self.inodes: dict[str, set[tuple[int, int]]] = {}
        self.identities: dict[str, tuple[frozenset[str], tuple[int, int] | None]] = {}

    def items(self, feed: Shell) -> list[Target]:
        return _piped_items(self, feed)

    def findings(self) -> list[Finding]:
        """Each enabled rule's findings, once each; a disabled rule is never checked. While every finding of a rule
        can be allowed, its hint names the entries all of them need."""
        found = list(dict.fromkeys(finding for rule, check in _CHECKS.items() if self.config.enabled(rule)
                                   for finding in check(self)))
        hints = {}
        for rule in dict.fromkeys(finding.rule for finding in found):
            group = [finding for finding in found if finding.rule == rule]
            if len(group) > 1 and all(finding.allow for finding in group):
                entries = dict.fromkeys(entry for finding in group for entry in finding.allow)
                hints[rule] = self.how_allow(rule, *entries)
        return [replace(finding, how=hints[finding.rule]) if finding.rule in hints else finding for finding in found]

    @cached_property
    def guarded(self) -> list[_Guarded]:
        return _guarded(self)

    @cached_property
    def pushes(self) -> list[_Push]:
        """Each `git push` and `git send-pack` the call runs, read once for both push rules, with HEAD and the
        upstreams of branches wherever the Git commands before it in the call may leave them: see `_Replay`. A
        reading lists only branches no earlier reading of the push lists."""
        calls = [(shell, self.git_call(shell)) for shell in self.commands] if self.shell_call else []
        if not any(call and call.command in ("push", "send-pack") for _, call in calls):
            return []
        found: list[_Push] = []
        earlier: list[tuple[Shell, _GitCall]] = []  # The Git commands before it that may move HEAD or upstreams.
        for shell, call in calls:
            if call is None:
                continue
            if call.command in ("push", "send-pack"):
                replay = _Replay(self, shell, call, earlier)
                seen: set[tuple[tuple[str, ...], str | None, str | None, bool]] = set()
                for head in replay.heads:
                    for push in _push(self, call, head, replay):
                        key = (tuple(push.urls or ()), push.remote)
                        push.branches = [branch for branch in push.branches if (*key, *branch) not in seen]
                        seen.update((*key, *branch) for branch in push.branches)
                        found.append(push)
            if call.command in _SHIFTERS:
                earlier.append((shell, call))
        return found

    def expand_home(self, text: str) -> str:
        return self.home + text[1:] if self.home and re.match(r"~(?:$|[\\/])", text) else text

    @cached_property
    def host_dirs(self) -> tuple[str | None, str | None]:
        """The user's Claude and Codex folders, found as `hosts.claude_config_dir` and
        `codex_config.default_codex_config_path` find them, in the event's path spelling."""
        found = []
        for variable, name in (("CLAUDE_CONFIG_DIR", ".claude"), ("CODEX_HOME", ".codex")):
            text = self.env.get(variable) or (self.path.join(self.home, name) if self.home else "")
            found.append(self.resolve(self.expand_home(text), None, follow=True) if text else None)
        return found[0], found[1]

    @cached_property
    def config_file(self) -> str:
        """`C` in the host's spelling, as hints name it."""
        return self.path.join(self.target, _policy.STATE_DIRS[0], "guardrails.json")

    def how_allow(self, rule: str, *entries: str) -> str:
        quoted = [json.dumps(entry) for entry in entries]
        listed = f"{', '.join(quoted[:-1])} and {quoted[-1]}" if len(quoted) > 1 else quoted[0]
        return f"the user adds {listed} to rules.{rule}.allow in {self.config_file}"

    def allows(self, rule: str, reason: str, *entries: str) -> Finding:
        """A finding the user can allow by adding `entries` to the rule's `allow`."""
        return Finding(rule, reason, self.how_allow(rule, *entries), entries)

    def how_user(self, rule: str, action: str = "runs it") -> str:
        return f"the user {action}, or sets rules.{rule}.enabled to false in {self.config_file}"

    def protected(self, path: str) -> str | None:
        """What a path deleting it would take with it: a root, `H`, `R` or a parent of either."""
        if self.is_root(path):
            return "a root folder"
        for name, folder in (("the home folder", self.home), ("the project root", self.target)):
            if folder and self.key(path) == self.key(folder):
                return name
            if folder and self.inside(folder, path, strict=True):
                return f"a parent of {name}"
        return None

    def allowed(self, rule: str, path: str) -> bool:
        """An `allow` entry of the rule names the path or a folder above it, or is a glob matching either. Entries
        start at `R` unless absolute or under `~`."""
        if not self.config.allow(rule):
            return False
        chain = [path]
        while (parent := self.path.dirname(chain[-1])) != chain[-1]:
            chain.append(parent)
        keys = [self.key(item) for item in chain]
        for entry in self.config.allow(rule):
            text = self.expand_home(entry)
            if wild(text):
                pattern = self.absolute(text, self.target)
                if pattern and any(fnmatch.fnmatchcase(key, self.key(self.path.normpath(pattern))) for key in keys):
                    return True
            elif (folder := self.resolve(text, self.target)) and self.key(folder) in keys:
                return True
        return False

    # Git.

    def git(self, call: _GitCall, *args: str, data: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
        """One read-only Git call, as `_git_command` gives it; it stops after GIT_TIMEOUT seconds. A result is reused
        within the event."""
        argv, environment = self._git_command(call, args)
        key = (tuple(argv), data)
        if key not in self._git:
            try:
                self._git[key] = subprocess.run(argv, input=data, capture_output=True, timeout=GIT_TIMEOUT,
                                                env=environment, check=False)
            except (OSError, subprocess.SubprocessError) as exc:
                raise GuardError(f"git {args[0]} did not finish: {exc}") from exc
        return self._git[key]

    def git_head(self, call: _GitCall, name: str, size: int) -> bytes:
        """The first bytes of the stored object `name`, of `size` bytes, as many as Git reads to tell binary content,
        without the rest, which may be large; it stops after GIT_TIMEOUT seconds. Fewer is a GuardError."""
        argv, environment = self._git_command(call, ("cat-file", "blob", name))
        want = min(size, _SNIFF)
        try:
            with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  env=environment) as process:
                timer = threading.Timer(GIT_TIMEOUT, process.kill)
                timer.start()
                try:
                    head = process.stdout.read(want) if process.stdout else b""
                finally:
                    timer.cancel()
                    process.kill()
        except OSError as exc:
            raise GuardError(f"git cat-file did not finish: {exc}") from exc
        if len(head) < want:
            raise GuardError(f"Git could not read the object {name}")
        return head

    def _git_command(self, call: _GitCall, args: Sequence[str]) -> tuple[list[str], dict[str, str]]:
        """The argv and environment of a read-only Git call in the command's folder and repository, reading pathspecs
        as the command does, by the options in `call.modes` alone. Of the command's `-c` settings only those naming
        push destinations and aliases apply, and the guard's own come last, so no setting of the command runs a
        program here."""
        if call.cwd is None:
            raise GuardError("the command runs Git in a folder the guard cannot resolve")
        pairs = list(zip(call.options[::2], call.options[1::2], strict=True))
        if any(name in ("-c", "--config-env") and _GIT_INCLUDES.match(value) for name, value in pairs):
            raise GuardError("the command includes Git configuration from a file the guard does not read")
        if found := next((value.partition("=")[0] for name, value in pairs
                          if name in ("-c", "--config-env") and _GIT_MATCHERS.match(value)), None):
            raise GuardError(f"the command sets {found} for Git, which the guard does not follow")
        options = [item for name, value in pairs
                   if name not in ("-c", "--config-env") or _GIT_SETTINGS.match(value) for item in (name, value)]
        inherited = {name: value for name, value in os.environ.items() if name.upper() not in _PATHSPEC_VARIABLES}
        environment = {**inherited, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
                       "LC_ALL": "C"}
        return ["git", "-C", call.cwd, *options, *call.modes, "-c", "core.fsmonitor=false", *args], environment

    def toplevel(self, cwd: str) -> str | None:
        try:
            top = _top(self, _GitCall(cwd, (), "rev-parse", []))
        except GuardError:
            return None
        return self.resolve(top, None, follow=True) if top else None

    def git_text(self, call: _GitCall, *args: str, data: bytes | None = None) -> str:
        result = self.git(call, *args, data=data)
        if result.returncode:
            detail = result.stderr.decode("utf-8", "replace").strip() or f"exit {result.returncode}"
            raise GuardError(f"git {args[0]} failed: {detail}")
        return result.stdout.decode("utf-8", "surrogateescape")

    def git_call(self, shell: Shell) -> _GitCall | None:
        """`git` with its global options read: the folder `-C` names, the options as (name, value) pairs, the subcommand
        after aliases, and the options that set what pathspecs match, those standing for the variables Git inherits
        first. A word only the shell knows before the subcommand, a shell alias, a variable the command sets that moves
        Git to another repository or configuration or changes what pathspecs match, or a misspelling Git may correct,
        is a GuardError."""
        if shell.program != "git":
            return None
        if "*" in shell.environment:
            raise GuardError("Git may run with variables the guard does not know, which may move it")
        if moved := sorted(name for name in shell.environment
                           if GIT_ENVIRONMENT.fullmatch(name) or name.upper() in _GIT_MATCHING):
            raise GuardError(f"the command sets {moved[0]} for Git, which the guard does not follow")
        words = [shell.text(index) for index in range(1, len(shell.argv))]
        cwd, options, modes, index = self._git_options(words, shell.cwd)
        call = _GitCall(cwd, tuple(options), words[index] if index < len(words) else None, shell.argv[index + 2:],
                        (*self._pathspec_modes(), *modes))
        for _ in range(NESTING_LIMIT):
            if call.command is None or call.command in _GIT_COMMANDS or call.cwd is None or self._known(call):
                return call
            text = self._alias(call, call.command)
            if text.startswith("!"):
                raise GuardError(f"the Git alias {call.command} runs a shell command the guard does not read")
            if not text.strip():
                correct = self.git(call, "config", "--get", "help.autocorrect").stdout.decode("utf-8", "replace")
                if correct.strip().lower() not in _NO_AUTOCORRECT:
                    raise GuardError(f"git {call.command} is no command Git knows, and help.autocorrect may run one")
                return call
            words = _git_alias_words(text, call.command)
            cwd, options, modes, index = self._git_options(words, call.cwd)
            call = replace(call, cwd=cwd, options=call.options + tuple(options), modes=call.modes + tuple(modes),
                           command=words[index] if index < len(words) else None,
                           args=[[Value(word)] for word in words[index + 1:]] + call.args)
        raise GuardError(f"Git aliases nest deeper than {NESTING_LIMIT} levels")

    def _alias(self, call: _GitCall, name: str) -> str:
        """The text of the alias Git runs for `name`: the last value, in the order Git reads its configuration, of
        `alias.<name>`, its name in any case, or of `alias.<name>.command`, its name as given; empty when none."""
        listed = self.git(call, "config", "--null", "--get-regexp", r"^alias\.")
        keys = {f"alias.{name}.command", *([f"alias.{name.lower()}"] if "." not in name else [])}
        text = ""
        for item in listed.stdout.decode("utf-8", "replace").split("\0") if not listed.returncode else []:
            key, _, value = item.partition("\n")
            text = value if key in keys else text
        return text

    def _git_options(self, words: Sequence[str | None], cwd: str | None
                     ) -> tuple[str | None, list[str], list[str], int]:
        """Git's global options at the start of `words`, as Git reads them from its command line or an alias: the
        folder `-C` moves to, the options the guard repeats in pairs, the pathspec modes it repeats, and where the
        subcommand starts."""
        options, modes, index = [], [], 0
        while index < len(words) and (text := words[index]) != "--":
            if text is None:
                raise GuardError("a word before Git's subcommand is a value only the shell knows")
            if not text.startswith("-"):
                break
            name, equals, attached = text.partition("=") if text.startswith("--") else (text, "", "")
            value = attached if equals else words[index + 1] if index + 1 < len(words) else None
            index += 1 if equals or name not in _GIT_VALUES else 2
            if name in _GIT_VALUES and value is None:
                raise GuardError(f"git {name} takes a value only the shell knows")
            if name == "-C":
                cwd = self.resolve(value or "", cwd, follow=True) if cwd else None
            elif name in _GIT_PATHSPECS:
                modes.append(name)
            elif name == "--attr-source":  # The tree whose attributes `:(attr:…)` pathspecs match.
                modes.append(f"{name}={value}")
            elif name in _GIT_VALUES and name != "--shallow-file":
                options += [name, value or ""]
        return cwd, options, modes, index

    def _pathspec_modes(self) -> list[str]:
        """The options standing for the pathspec variables Git inherits from the guard's environment. Git reads each
        as a boolean; a value spelled other than as a common one is a GuardError."""
        modes = []
        for name, option in _PATHSPEC_VARIABLES.items():
            value = self.env.get(name)
            if value is None or value.lower() in ("", "0", "false", "no", "off"):
                continue
            if value.lower() not in ("1", "true", "yes", "on"):
                raise GuardError(f"Git inherits {name} with a value the guard does not read")
            modes.append(option)
        return modes

    def _known(self, call: _GitCall) -> bool:
        """Whether Git runs the subcommand as itself, which no alias or correction replaces: a builtin, one of its
        own programs, or a git- program on PATH. Listing them reads no configuration."""
        listed = self.git(replace(call, options=()), "--list-cmds=builtins,main,others")
        if listed.returncode:
            return shutil.which(f"git-{call.command}") is not None  # A Git too old to list them.
        return call.command in listed.stdout.decode("utf-8", "replace").split()


@dataclass(frozen=True)
class _GitCall:
    cwd: str | None
    options: tuple[str, ...]
    command: str | None
    args: list[list[Value] | None]
    modes: tuple[str, ...] = ()  # Global options the guard passes: how Git matches pathspecs, or reads objects.

    def texts(self) -> list[str | None]:
        return [values[0].text if values and len(values) == 1 and values[0].feed is None else None
                for values in self.args]


def _git_alias_words(text: str, alias: str) -> list[str]:
    """The words Git splits an alias into: at runs of spaces, tabs and line ends outside quotes, with single and
    double quotes grouping and a backslash outside single quotes keeping the next character. An open quote or a
    backslash at the end, which Git rejects, is a GuardError."""
    words, quote, index = [""], "", 0
    while index < len(text):
        char = text[index]
        index += 1
        if not quote and char in " \t\n\r":
            while index < len(text) and text[index] in " \t\n\r":
                index += 1
            words.append("")
        elif not quote and char in "'\"" or char == quote:
            quote = "" if quote else char
        else:
            if char == "\\" and quote != "'":
                if index == len(text):
                    raise GuardError(f"the Git alias {alias} ends with a backslash, which Git rejects")
                char, index = text[index], index + 1
            words[-1] += char
    if quote:
        raise GuardError(f"the Git alias {alias} leaves a quote open, which Git rejects")
    return words


_GIT_VALUES = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--attr-source",
                         "--shallow-file"})
_GIT_PATHSPECS = frozenset({"--literal-pathspecs", "--no-literal-pathspecs", "--glob-pathspecs", "--noglob-pathspecs",
                            "--icase-pathspecs"})
_PATHSPEC_VARIABLES = {"GIT_LITERAL_PATHSPECS": "--literal-pathspecs", "GIT_GLOB_PATHSPECS": "--glob-pathspecs",
                       "GIT_NOGLOB_PATHSPECS": "--noglob-pathspecs", "GIT_ICASE_PATHSPECS": "--icase-pathspecs"}
# Variables that change what pathspecs match: their modes, and the attributes `:(attr:…)` reads.
_GIT_MATCHING = frozenset({*_PATHSPEC_VARIABLES, "GIT_ATTR_SOURCE", "GIT_ATTR_NOSYSTEM"})
_GIT_SETTINGS = re.compile(r"(?:remote|branch|push|url|alias)\.", re.IGNORECASE)  # The -c keys the guard repeats.
_GIT_INCLUDES = re.compile(r"include(?:if)?\.", re.IGNORECASE)  # -c keys that read another configuration file.
# -c keys that change which files a pathspec matches or `git add` takes: attributes, ignore rules and their case.
_GIT_MATCHERS = re.compile(r"core\.(?:attributesfile|excludesfile|ignorecase)(?:=|$)", re.IGNORECASE)
_NO_AUTOCORRECT = frozenset({"", "0", "false", "no", "off", "never", "show", "prompt"})
_GIT_COMMANDS = frozenset(
    "add am annotate apply archive bisect blame branch bundle cat-file check-attr check-ignore checkout cherry "
    "cherry-pick clean clone commit commit-tree config count-objects credential describe diff diff-files diff-index "
    "diff-tree difftool fetch filter-branch for-each-ref format-patch fsck gc grep hash-object help init lfs log "
    "ls-files ls-remote ls-tree maintenance merge merge-base mergetool mv name-rev notes prune pull push range-diff "
    "read-tree rebase reflog remote repack replace rerere reset restore rev-list rev-parse revert rm send-pack shortlog show "
    "show-ref sparse-checkout stage stash status submodule switch symbolic-ref tag update-index update-ref var "
    "verify-commit version whatchanged worktree write-tree".split())


def _negatable(*names: str) -> tuple[str, ...]:
    """Long options with the other form Git reads for each: `--no-NAME` for NAME, and NAME for `--no-NAME`."""
    return tuple(dict.fromkeys(form for name in names for form in (
        name, f"--{name[5:]}" if name.startswith("--no-") else f"--no-{name[2:]}")))


def _settled(pairs: Iterable[tuple[str | None, list[Value] | None]], aliases: Mapping[str, str] | None = None
             ) -> dict[str, list[Value] | None]:
    """Options as Git leaves them once it has read them all in order: a short option or another spelling counts as
    the long name `aliases` gives it, `--no-NAME` unsets NAME, and the last of each wins. Each option left set maps
    to its value, None for a flag."""
    settled: dict[str, list[Value] | None] = {}
    for option, values in pairs:
        if option is None:
            continue
        name, on = _resolved(option, aliases or {})
        if on:
            settled[name] = values
        else:
            settled.pop(name, None)
    return settled


def _resolved(option: str, aliases: Mapping[str, str]) -> tuple[str, bool]:
    """An option's long name once `aliases` and each `--no-` are read, and whether it sets rather than unsets it."""
    name, on = aliases.get(option, option), True
    while name.startswith("--no-"):
        name, on = aliases.get(f"--{name[5:]}", f"--{name[5:]}"), not on
    return name, on


def _quoted(path: str) -> str:
    return f'"{path}"'


def _git_paths(output: str) -> list[str]:
    return [path for path in output.split("\0") if path]


def _git_lines(output: str) -> list[str]:
    """The lines Git printed, each without its newline but with every other character, spaces included."""
    return output.removesuffix("\n").split("\n") if output else []


def _top(context: _Context, call: _GitCall) -> str | None:
    """The top of the command's work tree as Git prints it, spaces ending its name included, or None outside Git."""
    result = context.git(call, "rev-parse", "--show-toplevel")
    if result.returncode and b"not a git repository" in result.stderr:
        return None
    lines = _git_lines(context.git_text(call, "rev-parse", "--show-toplevel"))
    if len(lines) != 1 or not lines[0]:
        raise GuardError("Git did not name the top of the work tree")
    return lines[0]


def _acts(shell: Shell) -> bool:
    """Whether a command acts itself: one that wraps others runs them instead, except find, which also acts."""
    return not shell.wrapper or shell.program == "find"


# Rule delete-outside-project.

_DELETERS = frozenset({"rm", "remove-item", "ri", "del", "erase", "rd", "rmdir", "rimraf"})
_RM_LONG = ("--recursive", "--force", "--dir", "--interactive", "--one-file-system", "--preserve-root",
            "--no-preserve-root", "--verbose", "--help", "--version")
_PWSH_COMMON = ("erroraction", "warningaction", "informationaction", "progressaction", "errorvariable",
                "warningvariable", "informationvariable", "outvariable", "outbuffer", "pipelinevariable", "ea", "wa",
                "infa", "proga", "ev", "wv", "iv", "ov", "ob", "pv")  # Common parameters taking a value, and aliases.
_PWSH_SWITCHES = ("whatif", "confirm", "verbose", "debug", "wi", "cf", "vb", "db")
_PWSH_PATHS = ("path", "literalpath", "lp", "pspath")
_REMOVE_ITEM_VALUES = (*_PWSH_PATHS, "filter", "include", "exclude", "credential", "stream", *_PWSH_COMMON)
_REMOVE_ITEM = (*_REMOVE_ITEM_VALUES, "recurse", "force", *_PWSH_SWITCHES)
_GET_ITEM_VALUES = (*_PWSH_PATHS, "filter", "include", "exclude", "credential", "stream", *_PWSH_COMMON)
_GET_ITEM = (*_GET_ITEM_VALUES, "force", *_PWSH_SWITCHES)
_CHILD_FILTERS = ("filter", "include", "exclude", "attributes", "directory", "file", "hidden", "readonly", "system")
_GET_CHILD_ITEM_VALUES = (*_PWSH_PATHS, "filter", "include", "exclude", "attributes", "depth", *_PWSH_COMMON)
_GET_CHILD_ITEM = (*_GET_CHILD_ITEM_VALUES, "directory", "file", "hidden", "readonly", "system", "recurse", "force",
                   "name", "followsymlink", *_PWSH_SWITCHES)
_RSYNC_VALUES = frozenset((
    "--exclude --include --filter --rsh --files-from --exclude-from --include-from --backup-dir --temp-dir "
    "--partial-dir --log-file --log-file-format --password-file --chmod --chown --usermap --groupmap --suffix "
    "--max-size --min-size --max-delete --link-dest --compare-dest --copy-dest --port --timeout --contimeout "
    "--bwlimit --out-format --info --debug --iconv --sockopts --outbuf --modify-window --block-size "
    "--checksum-choice --compress-choice --compress-level --skip-compress --remote-option --rsync-path --address "
    "--protocol --checksum-seed --copy-as --early-input --stop-after --stop-at --write-batch --only-write-batch "
    "--read-batch").split())
_RSYNC_FLAGS = frozenset((
    "--archive --recursive --verbose --quiet --checksum --update --links --copy-links --hard-links --perms "
    "--executability --acls --xattrs --owner --group --devices --specials --times --atimes --crtimes "
    "--omit-dir-times --omit-link-times --super --fake-super --sparse --preallocate --dry-run --whole-file "
    "--one-file-system --existing --ignore-existing --remove-source-files --force --prune-empty-dirs --numeric-ids "
    "--ignore-times --size-only --compress --cvs-exclude --from0 --protect-args --secluded-args --stats "
    "--human-readable --progress --partial --itemize-changes --list-only --ipv4 --ipv6 --relative --backup "
    "--inplace --append --append-verify --dirs --mkpath --safe-links --munge-links --keep-dirlinks "
    "--copy-dirlinks --copy-unsafe-links --delay-updates --fuzzy --8-bit-output --blocking-io --ignore-errors "
    "--ignore-missing-args --old-args --implied-dirs --trust-sender --open-noatime --copy-devices --write-devices "
    "--help --version").split())


def _delete_operands(context: _Context, shell: Shell, name: str | None, pwsh: bool
                     ) -> tuple[bool, bool, list[list[Value] | None]]:
    """Whether a delete is recursive or forced, whether a word only the shell knows may make it so, and its
    operands, read as rm, Remove-Item and cmd read them. `pwsh` when Remove-Item binds them; del, erase and rd
    keep cmd's switches in any shell, since a Windows host may hand the command to cmd."""
    maybe = any(values is None or (len(values) > 1 and any(value.text[:1] in "-/" for value in values))
                for values in shell.argv[1:])
    forced = name == "rimraf"
    switches = shell.dialect == "cmd" or name in ("del", "erase", "rd")
    operands: list[list[Value] | None] = []
    index, options = 1, True
    while index < len(shell.argv):
        values, text = shell.argv[index], shell.text(index)
        index += 1
        lowered = (text or "").lower()
        if text is None or not options:
            operands.append(values)
        elif text == "--":
            options = False
        elif switches and re.fullmatch(r"(?:/[a-z])+|/[a-z]:\S*", lowered):
            forced |= bool(set(lowered.partition(":")[0][1::2]) & set("sqf"))  # rd /s, del /s/q /f.
        elif pwsh and lowered[:1] == "-" and lowered[:2] != "--" and (
                found := abbreviation(lowered[1:].partition(":")[0], _REMOVE_ITEM)):
            attached = text.partition(":")[2]
            forced |= found in ("recurse", "force")
            if found in _REMOVE_ITEM_VALUES:
                # PowerShell's file system provider reads a leading `~` in any path as the home folder.
                value = [Value(context.expand_home(attached))] if attached else (
                    shell.argv[index] if index < len(shell.argv) else None)
                index += 0 if attached else 1
                if found in _PWSH_PATHS:
                    operands.append(value)
        elif lowered.startswith("--"):
            forced |= abbreviation(lowered.partition("=")[0], _RM_LONG) in ("--recursive", "--force")
        elif lowered.startswith("-") and len(lowered) > 1:
            forced |= bool(re.fullmatch(r"-[a-z]*[rf][a-z]*", lowered))
        else:
            operands.append(values)
    return forced, maybe, operands


def _rsync_deleted(context: _Context, shell: Shell) -> list[Target]:
    """What `rsync --delete` may delete: everything inside its destination on this machine."""
    pairs = list(option_pairs(shell.argv, short="efBTM", long=_RSYNC_VALUES, start=1))
    if not any(option and option.startswith("--del") for option, _ in pairs):
        return []
    places = [position for position, (option, _) in enumerate(pairs) if option is None]
    if len(places) < 2:
        return []  # A lone operand only lists files.
    option, value = pairs[places[-1] - 1]
    if (option and option.startswith("--") and value is None and option not in _RSYNC_FLAGS
            and not option.startswith(("--no-", "--del"))):
        return [Target(None, f"the destination after {option}", contents=True)]  # It may be that option's value.
    destination = pairs[places[-1]][1]
    text = destination[0].text if destination and len(destination) == 1 else None
    if text is not None and (text.startswith("rsync://") or "::" in text or (
            re.match(r"[^/\\]+:", text) and not (context.nt and re.match(r"[A-Za-z]:", text)))):
        return []  # A remote destination: the rule guards this machine's files.
    return [replace(target, contents=True) for target in context.targets(destination, shell.cwd, follow=True)]


def _deleted(context: _Context, shell: Shell) -> list[Target]:
    """What a command deletes recursively or by force, or through `find`, `xargs` or `rsync --delete`."""
    name = shell.program
    if name == "find":
        deletes, targets = context.find_targets(shell)
        return targets if deletes else []
    if name == "rsync":
        return _rsync_deleted(context, shell)
    # PowerShell outside Windows runs rm and rmdir as programs, not as Remove-Item.
    native = shell.dialect == "posix" or (shell.dialect == "pwsh" and not context.nt and name in ("rm", "rmdir"))
    pwsh = (shell.dialect == "pwsh" and not native) or name in ("remove-item", "ri")
    if name in _DELETERS and not (name == "rmdir" and native):
        forced, maybe, operands = _delete_operands(context, shell, name, pwsh)
        if pwsh and forced and not operands and (source := context.items_source(shell.feed)) is not None:
            return _piped_items(context, source)  # Remove-Item deletes what its pipeline hands it.
    elif name is None and shell.argv:
        forced, _, operands = _delete_operands(context, shell, None, pwsh)  # An unknown command with delete flags.
        maybe = False
    else:
        return []
    fed = any(values and any(value.feed is not None for value in values) for values in operands)
    if not (forced or fed or maybe):
        return []
    if not (forced or fed):
        operands = [values for values in operands if values is not None]  # An unknown word may be the flag.
    return [target for values in operands for target in context.targets(values, shell.cwd)]


def _piped_items(context: _Context, feed: Shell) -> list[Target]:
    """What a lister hands on, through a pipe or as the output that fills a word: what find visits, the items
    Get-Item names, or those Get-ChildItem lists, which stand for their folder as a lone `*` does unless a filter
    picks among them; anything else is input the guard cannot resolve."""
    name = feed.program
    if not context.lister(feed):
        return [Target(None, "piped input")]
    if name == "find":
        return context.find_targets(feed)[1]
    if name in ("get-item", "gi"):
        paths = _pwsh_sources(context, feed, _GET_ITEM, _GET_ITEM_VALUES, first=True)
        return [target for values in paths for target in context.targets(values, feed.cwd)]
    if context.lists_children(feed):
        named, _ = _pwsh_arguments(context, feed, _GET_CHILD_ITEM, _GET_CHILD_ITEM_VALUES)
        if "name" not in named:  # -Name hands over names relative to the folder it lists.
            filtered = any(key in named for key in _CHILD_FILTERS)
            paths = _pwsh_sources(context, feed, _GET_CHILD_ITEM, _GET_CHILD_ITEM_VALUES, first=True)
            return [replace(target, contents=filtered) for values in paths or [[Value(".")]]
                    for target in context.targets(values, feed.cwd)]
    return [Target(None, "piped input")]


def _delete_finding(context: _Context, target: Target) -> Finding | None:
    rule = RULES[0]
    path = target.path
    if path is None:
        return Finding(rule, f"it deletes {target.shown}, a path the guard cannot resolve.", context.how_user(rule))
    kind = context.protected(path)
    if target.contents:
        if context.inside(path, context.target) or (kind is None and (
                context.in_temp(path, strict=False) or context.allowed(rule, path))):
            return None
    elif kind is None and (context.inside(path, context.target, strict=True) or context.in_temp(path)
                           or context.allowed(rule, path)):
        return None
    what = f"everything inside {_quoted(path)}" if target.contents else _quoted(path)
    if kind:
        return Finding(rule, f"it deletes {what}, {kind}.", context.how_user(rule))
    return context.allows(rule, f"it deletes {what}, outside the project.", path)


def _delete_rule(context: _Context) -> Iterator[Finding]:
    if not context.shell_call:
        return
    for shell in context.commands:
        if _acts(shell):
            for target in _deleted(context, shell):
                if finding := _delete_finding(context, target):
                    yield finding


# Rules push-remote and force-push-default.

_DEFAULTS = frozenset({"main", "master"})  # The branches a remote names no default for may use.


@dataclass(frozen=True)
class _Head:
    """A branch HEAD may name when a push runs, once `git <after>` earlier in the call moves it there: None for one
    the guard cannot name, which a push then reads as each default branch in turn, marked `unnamed`."""
    branch: str | None
    after: str
    unnamed: bool = False


@dataclass(frozen=True)
class _Tracks:
    """An upstream a branch may have when a push runs: the `remote` and `merge` an earlier Git command in the call
    gives it, both None once one unsets them, or, for `of`, the settings that branch has when the call starts, its
    push remote included; not `known` when the guard cannot tell it. `after` names the Git command that gives it."""
    remote: str | None = None
    merge: str | None = None
    of: str | None = None
    known: bool = True
    after: str = ""


_UNTOLD = _Tracks(known=False)
# The Git commands that may move HEAD or give a branch an upstream for a later push to read.
_SHIFTERS = frozenset({"switch", "checkout", "symbolic-ref", "branch", "rebase", "stash", "bisect", "push"})


@dataclass
class _Push:
    """One `git push` or `git send-pack`, with HEAD where it is when the call starts or at `head`: the URLs it
    reaches, the branches it forces or deletes, and why either is unknown. `upstream` names the Git command and
    branch whose upstream gives the branch it pushes, when an earlier command in the call sets that upstream."""
    urls: list[str] | None = None
    error: str | None = None
    remote: str | None = None
    branches: list[tuple[str | None, bool]] = field(default_factory=list)  # (branch or None for every, deletes)
    defaults: frozenset[str] = _DEFAULTS
    head: _Head | None = None
    upstream: tuple[str, str] | None = None


def _url(text: str, context: _Context, cwd: str | None, *, pattern: bool = False) -> str:
    """Network URLs use a folded host/path key. Local repositories keep their full native path."""
    if text.lower().startswith("file://"):
        # Git decodes a file URL before splitting it. Windows also accepts a drive or a UNC share after file://.
        location = unquote(text[7:], errors="surrogateescape")
        if context.nt:
            if location.startswith("/"):
                location = re.sub(r"^/(?=[A-Za-z]:/)", "", location)
            elif not re.match(r"[A-Za-z]:/", location):
                location = "//" + location
        else:
            _, slash, path = location.partition("/")
            location = slash + path
        return context.resolve(location, cwd, follow=True) or location
    if match := re.match(r"([A-Za-z][A-Za-z0-9+.-]*)://([^/?#\\]*)(.*)", text):
        authority, path = match[2], match[3]
        host = authority.rpartition("@")[2]
        host = host[:host.index("]") + 1] if host.startswith("[") and "]" in host else host.split(":")[0]
        text = f"{host}/{path}"
    elif (match := re.match(r"(?:[^@/\\]+@)?([^:/\\]+):(.*)", text)) and not (context.nt and len(match[1]) == 1):
        text = f"{match[1]}/{match[2]}"
    elif not pattern or re.match(r"[/.~]|[A-Za-z]:[\\/]|\\\\", text):
        text = context.expand_home(text) if pattern else text
        return context.resolve(text, cwd, follow=True) or text
    host, _, path = text.partition("/")
    path = posixpath.normpath("/" + path).lstrip("/")
    return f"{host}/{path}".rstrip("/").removesuffix(".git").rstrip("/").lower()


def _same_destination(url: str, other: str, context: _Context) -> bool:
    """A literal local entry can have another spelling only when the filesystem confirms its identity."""
    if url == other:
        return True
    if not context.path.isabs(url) or not context.path.isabs(other):
        return False
    identity = _identity(context, url)[1]
    return identity is not None and identity == _identity(context, other)[1]


def _url_allowed(url: str, patterns: list[str], context: _Context) -> bool:
    local = context.path.isabs(url)
    separator = context.path.sep if local else "/"
    segments = url.split(separator)
    for pattern in patterns:
        key = _url(pattern, context, context.target, pattern=True)
        if local != context.path.isabs(key):
            continue
        parts = key.split(separator)
        if len(parts) == len(segments) and all(map(fnmatch.fnmatchcase, segments, parts)):
            return True
        if local and not wild(key) and _same_destination(url, key, context):
            return True
    return False


def _instead_of(url: str, config: dict[str, list[str]], variable: str) -> str | None:
    """`url` with its longest prefix a `url.<base>.<variable>` setting names replaced by that base; None when no
    setting matches."""
    matches = [(len(prefix), key[4:-len(variable) - 1], prefix) for key, prefixes in config.items()
               if key.startswith("url.") and key.endswith(f".{variable}") for prefix in prefixes
               if prefix and url.startswith(prefix)]
    if not matches:
        return None
    _, base, prefix = max(matches)
    return base + url[len(prefix):]


def _refspec(spec: str | None, current: str | None, forced: bool, deletes: bool) -> tuple[str | None, bool, bool]:
    """(branch or None for every branch, forced, deletes) for one refspec; '' when it names no branch."""
    if spec is None:
        return None, forced, deletes
    plus = spec.startswith("+")
    source, colon, destination = spec.lstrip("+").partition(":")
    if colon and not source and not destination:
        return None, forced or plus, deletes  # `:` pushes every matching branch.
    branch = destination if colon and destination else source
    deletes = deletes or bool(colon and not source)
    if "*" in branch:
        return None, forced or plus, deletes
    if branch in ("HEAD", "@") or branch.startswith(("HEAD~", "HEAD^", "@{")):
        branch = current or ""
    branch = re.sub(r"^(?:refs/)?heads/", "", branch)  # Git reads heads/main as refs/heads/main.
    return ("" if branch.startswith("refs/") else branch), forced or plus, deletes


_PUSH_OPTIONS = ("--all", "--branches", "--mirror", "--tags", "--follow-tags", "--delete", "--dry-run", "--porcelain",
                 "--force", "--force-with-lease", "--force-if-includes", "--prune", "--repo", "--set-upstream",
                 "--thin", "--quiet", "--verbose", "--progress", "--receive-pack", "--exec", "--push-option",
                 "--signed", "--atomic", "--recurse-submodules", "--verify", "--ipv4", "--ipv6", "--stdin", "--remote")
_PUSH_NAMES = _negatable(*_PUSH_OPTIONS)
_PUSH_ALIASES = {"-n": "--dry-run", "-f": "--force", "-d": "--delete", "-u": "--set-upstream", "-q": "--quiet",
                 "-v": "--verbose"}
_TRUE = frozenset({"", "true", "yes", "on", "1"})


_BRANCH_VALUES = frozenset({"--set-upstream-to", "--contains", "--no-contains", "--with", "--without", "--merged",
                            "--no-merged", "--forked", "--sort", "--points-at", "--format", "--delete-merged"})
_BRANCH_NAMES = _negatable(*_BRANCH_VALUES, "--verbose", "--quiet", "--track", "--set-upstream", "--unset-upstream",
                           "--color", "--remotes", "--abbrev", "--all", "--delete", "--move", "--omit-empty", "--copy",
                           "--list", "--show-current", "--create-reflog", "--edit-description", "--dry-run", "--force",
                           "--column", "--ignore-case", "--recurse-submodules")
_REBASE_VALUES = frozenset({"--onto", "--trailer", "--whitespace", "--empty", "--exec", "--strategy",
                            "--strategy-option"})
_REBASE_NAMES = _negatable(*_REBASE_VALUES, "--keep-base", "--verify", "--quiet", "--verbose", "--stat", "--signoff",
                           "--committer-date-is-author-date", "--reset-author-date", "--ignore-date",
                           "--ignore-whitespace", "--force-rebase", "--ff", "--continue", "--skip", "--abort", "--quit",
                           "--edit-todo", "--show-current-patch", "--apply", "--merge", "--interactive",
                           "--preserve-merges", "--rerere-autoupdate", "--keep-empty", "--autosquash", "--update-refs",
                           "--gpg-sign", "--autostash", "--allow-empty-message", "--rebase-merges", "--fork-point",
                           "--root", "--reschedule-failed-exec", "--reapply-cherry-picks")
_BRANCH_ALIASES = {"-m": "--move", "-M": "--move", "-c": "--copy", "-C": "--copy", "-d": "--delete", "-D": "--delete",
                   "-u": "--set-upstream-to", "-t": "--track", "-f": "--force", "-l": "--list", "-a": "--all",
                   "-r": "--remotes", "-q": "--quiet", "-v": "--verbose"}
# The options with which `git branch NAME [START]` lists, deletes or edits branches rather than creating one.
_BRANCH_MODES = frozenset({"--list", "--all", "--remotes", "--delete", "--move", "--copy", "--edit-description",
                           "--set-upstream-to", "--unset-upstream", "--show-current", "--contains", "--merged",
                           "--points-at", "--set-upstream"})


def _named(command: str, name: str | None) -> _Head | None:
    """A move to branch `name`; `-` and `@{…}` name one by history, which the guard does not read. None for an empty
    name, which Git refuses."""
    return None if name == "" else _Head(None if name is None or name == "-" or "@{" in name else name, command)


def _derived(start: str | None) -> str | None:
    """The branch `--track` without a name creates from `start`, as Git derives it: what follows `refs/`, `remotes/`
    and the next slash. "" when nothing does, which Git refuses, and None for a start only the shell knows."""
    if start is None:
        return None
    _, slash, name = start.removeprefix("refs/").removeprefix("remotes/").partition("/")
    return name if slash else ""


def _moved(context: _Context, call: _GitCall) -> tuple[_Head, bool] | None:
    """Where a Git command may move HEAD: to a branch it names, creates or renames to, to the branch a stopped rebase
    returns to, or to one the guard cannot name, and whether it surely does once it succeeds. A checkout of one name
    without `--` checks out the file of that name instead when no branch has it, and a rename of two branches moves
    HEAD only when the first is HEAD's. None when it leaves HEAD on its branch, checks out paths or detaches HEAD,
    from where an implicit push stops."""
    command, head, sure = call.command or "", None, True
    if command in ("switch", "checkout"):
        options, words, paths = _split(call)
        if made := next((name for name in ("-b", "-B", "-c", "-C", "--create", "--force-create", "--orphan")
                         if name in options), None):
            head = _named(command, _single(options[made]))
        elif command == "checkout" and (paths or options.keys() & {"--patch", "-p", "--pathspec-from-file"}):
            return None
        elif options.keys() & {"--detach", "-d"}:
            return None
        elif "--track" in options:  # A branch named after the remote-tracking one it starts from.
            head = _named(command, _derived(words[0] if words else ""))
        elif words and (command == "switch" or len(words) == 1):
            head, sure = _named(command, words[0]), command == "switch" or "--" in call.texts()
    elif command == "symbolic-ref":
        names = _negatable("--quiet", "--delete", "--short", "--recurse")
        pairs = list(option_pairs(call.args, short="m", names=names))
        operands = [_single(values) for option, values in pairs if option is None]
        if "--delete" in _settled(pairs, {"-d": "--delete"}) or len(operands) != 2 or operands[0] not in ("HEAD", None):
            return None  # It reads or deletes a reference, or sets one other than HEAD.
        if (target := operands[1]) is not None and target.startswith("refs/heads/"):
            head = _Head(target.removeprefix("refs/heads/"), command)
        elif target is None or target.startswith("refs/"):
            head = _Head(None, command)
    elif command == "branch":
        pairs = _branch_pairs(call)
        operands = [_single(values) for option, values in pairs if option is None]
        # A rename of HEAD's branch moves HEAD with it; one of another branch counts too.
        if "--move" in _settled(pairs, _BRANCH_ALIASES) and 0 < len(operands) < 3:
            head, sure = _named(command, operands[-1]), len(operands) == 1
    elif command == "rebase":
        pairs = list(option_pairs(call.args, short="CxsX", optional="Sr", long=_REBASE_VALUES, names=_REBASE_NAMES))
        options = _settled(pairs)
        operands = [_single(values) for option, values in pairs if option is None]
        index = 0 if "--root" in options else 1  # The branch it switches to before it starts.
        if options.keys() & {"--continue", "--skip", "--abort"}:
            head = _rebased(context, call)
        elif len(operands) > index and not options.keys() & {"--quit", "--edit-todo", "--show-current-patch"}:
            head = _named(command, operands[index])
    elif command == "stash":
        _, words, _ = _split(call)
        head = _named(command, words[1]) if len(words) > 1 and words[0] == "branch" else None
    elif command == "bisect" and call.texts()[:1] in (["reset"], [None]):
        head = _Head(None, command)  # It returns HEAD to the branch the bisect started on.
    return (head, sure) if head else None


def _rebased(context: _Context, call: _GitCall) -> _Head | None:
    """The branch a stopped rebase returns HEAD to, as its state names it; None when it started detached or no rebase
    is stopped, so the command fails."""
    try:
        for line in _git_lines(context.git_text(call, "rev-parse", "--git-path", "rebase-merge/head-name",
                                                "--git-path", "rebase-apply/head-name")):
            if (path := context.resolve(line, call.cwd, follow=True)) and os.path.isfile(path):
                with open(path, encoding="utf-8", errors="surrogateescape") as handle:
                    name = handle.read().strip()
                return _Head(name.removeprefix("refs/heads/"), "rebase") if name.startswith("refs/heads/") else None
    except (GuardError, OSError):
        return _Head(None, "rebase")
    return None


def _repository(context: _Context, call: _GitCall) -> str | None:
    """The repository whose branches a Git command reads and moves, which its work trees share; None where the guard
    cannot tell or outside Git."""
    try:
        lines = _git_lines(context.git_text(call, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    except GuardError:
        return None
    path = context.resolve(lines[0], call.cwd, follow=True) if len(lines) == 1 else None
    return context.key(path) if path else None


class _Replay:
    """Where HEAD may be and which upstreams branches may have when a push runs, as the Git commands before it in the
    same reading of the call may leave them in its repository. A command may fail or not run, so each one
    adds to what may be, except a move the push needs to succeed, joined to it by `&&` alone, that surely lands on
    its target once it does: that move replaces where HEAD may be."""

    def __init__(self, context: _Context, shell: Shell, call: _GitCall, earlier: list[tuple[Shell, _GitCall]]):
        self.context = context
        self.heads: dict[_Head | None, None] = {None: None}  # None: where HEAD is when the call starts.
        self.tracks: dict[str | None, dict[_Tracks, None]] = {}  # Per branch, or None for any branch.
        self.gone: set[str | None] = set()  # Branches a command may delete or rename away; None for any.
        where: str | None = None
        for before, made in earlier:
            if before.reading != shell.reading:
                continue
            where = where or _repository(context, call)
            place = _repository(context, made)
            if None not in (place, where) and place != where:
                continue
            self.upstreams(made)
            if (moved := _moved(context, made)) is not None:
                head, sure = moved
                needed = sure and place is not None and place == where and before.step in shell.needs
                self.heads = {head: None} if needed else {**self.heads, head: None}

    def names(self, call: _GitCall) -> list[str | None]:
        """The branches HEAD may name now; None for one the guard cannot name, or a detached HEAD."""
        found: dict[str | None, None] = {}
        for head in self.heads:
            try:
                found[_head_branch(self.context, call) if head is None else head.branch] = None
            except GuardError:
                found[None] = None
        return list(found)

    def states(self, branch: str | None) -> tuple[_Tracks, ...]:
        """The upstreams `branch` may have now; for None, one the guard cannot tell."""
        if branch is None:
            return (_UNTOLD,)
        return tuple(self.tracks.get(branch) or (_Tracks(of=branch), *self.tracks.get(None, ())))

    def track(self, branch: str | None, states: Iterable[_Tracks]) -> None:
        """Let `branch`, or every branch for None, also have each of `states`."""
        added = dict.fromkeys(states)
        if branch is not None:
            self.tracks.setdefault(branch, dict.fromkeys(self.states(branch))).update(added)
            return
        self.tracks.setdefault(None, {})
        for kept in self.tracks.values():
            kept.update(added)

    def upstreams(self, call: _GitCall) -> None:
        """Add the upstreams a Git command may give branches: `git branch` setting, unsetting, renaming, copying or
        creating them, `git switch` and `git checkout` creating them, and `git push -u` naming each."""
        if call.command == "branch":
            pairs = _branch_pairs(call)
            operands = [_single(values) for option, values in pairs if option is None]
            options = _settled(pairs, _BRANCH_ALIASES)
            if options.keys() & {"--set-upstream-to", "--unset-upstream"}:
                states = (self.starts(call, _single(options["--set-upstream-to"]), "direct", "branch")
                          if "--set-upstream-to" in options else [_Tracks(after="branch")])
                for branch in operands[:1] or self.names(call):
                    self.track(branch, states)
            elif options.keys() & {"--move", "--copy"} and 0 < len(operands) < 3:
                sources = operands[:1] if len(operands) == 2 else self.names(call)
                for source in sources:  # Its settings, push remote included, go with it.
                    self.track(operands[-1], [replace(state, after="branch") for state in self.states(source)])
                if "--move" in options:
                    self.gone.update(sources)
            elif "--delete" in options:
                self.gone.update(operands or [None])
            elif 0 < len(operands) < 3 and not options.keys() & _BRANCH_MODES:
                self.created(call, operands[0], operands[1] if len(operands) == 2 else "HEAD", _track(pairs))
        elif call.command in ("switch", "checkout"):
            options, words, paths = _split(call)
            made = next((name for name in ("-b", "-B", "-c", "-C", "--create", "--force-create") if name in options),
                        None)
            if made:
                start = words[0] if words else "HEAD"
                self.created(call, _single(options[made]), start, _track(_rewriter_pairs(call)))
            elif paths or options.keys() & {"--orphan", "--detach", "-d", "--patch", "-p", "--pathspec-from-file"}:
                return  # It makes no branch, or checks out paths.
            elif "--track" in options:
                start = words[0] if words else ""
                if (branch := _derived(start)) != "":
                    self.created(call, branch, start, _track(_rewriter_pairs(call)))
            elif words and (call.command == "switch" or len(words) == 1):
                self.guessed(call, words[0])
        elif call.command == "push":
            self.pushed(call)

    def created(self, call: _GitCall, branch: str | None, start: str | None, track: str | None) -> None:
        """Add the upstream Git gives `branch` as a command creates it from `start` with tracking mode `track`, or
        else as branch.autoSetupMerge says, true by default."""
        if track is None:
            setting = (_config(self.context, call).get("branch.autosetupmerge") or ["true"])[-1]
            track = setting if setting in ("always", "inherit", "simple") else (
                "true" if setting.lower() in ("true", "yes", "on", "1") else
                "never" if setting.lower() in ("false", "no", "off", "0") else "")
        if track != "never":
            states = self.starts(call, start, track, call.command or "")
            self.track(branch, [state for state in states if track != "simple" or not state.known or branch is None
                                or state.merge == f"refs/heads/{branch}"])

    def starts(self, call: _GitCall, start: str | None, track: str, after: str) -> list[_Tracks]:
        """The upstreams a branch may get from `start` with tracking mode `track`: "direct" and "always" track a local
        or a remote-tracking branch, "true" and "simple" only a remote-tracking one, and "inherit" copies the local
        start's own upstream."""
        if not track or start is None:
            return [replace(_UNTOLD, after=after)]
        config = _config(self.context, call)
        found: list[_Tracks] = []
        for remote, merge in self.points(call, start, config):
            if remote is None:
                found.append(replace(_UNTOLD, after=after))
            elif remote != ".":
                found.extend([_Tracks(remote, merge, after=after)] if track != "inherit" else [])
            elif track == "inherit":  # It copies the remote and merge, not the push remote.
                found.extend(replace(state, after=after) if state.of is None else _Tracks(
                    _last(config, f"branch.{state.of}.remote"), _last(config, f"branch.{state.of}.merge"), after=after)
                    for state in self.states(merge))
            elif track in ("direct", "always"):
                found.append(_Tracks(".", f"refs/heads/{merge}", after=after))
        return found

    def points(self, call: _GitCall, start: str, config: dict[str, list[str]]) -> list[tuple[str | None, str]]:
        """What a start point names: (".", branch) for a local branch, (remote, branch there) for a remote-tracking
        one, by the fetch refspecs that map it, or (None, "") for one the guard cannot name. A name Git resolves
        when the call starts counts as that; one it does not, which a fetch or branch earlier in the call may make,
        as the remote-tracking branch of a remote it names or else a local branch."""
        if start in ("HEAD", "@"):
            return [(".", name) if name else (None, "") for name in self.names(call)]
        if start == "-" or "@{" in start:
            return [(None, "")]
        result = self.context.git(call, "rev-parse", "--symbolic-full-name", "--verify", "-q", "--end-of-options",
                                  start)
        full = result.stdout.decode("utf-8", "surrogateescape").strip() if not result.returncode else ""
        if not result.returncode and not full.startswith(("refs/heads/", "refs/remotes/")):
            return []  # A tag or commit, from which Git tracks nothing.
        if not full:
            name = start.removeprefix("refs/")
            full = f"refs/{name}" if name.startswith(("heads/", "remotes/")) else (
                f"refs/remotes/{name}" if f"remote.{name.partition('/')[0]}.url" in config else f"refs/heads/{name}")
        if full.startswith("refs/heads/"):
            return [(".", full.removeprefix("refs/heads/"))]
        return [(remote, merge) for key, specs in config.items() if key.startswith("remote.") and key.endswith(".fetch")
                for remote in [key[7:-6]] for spec in specs if (merge := _mapped(spec, full, back=True)) is not None]

    def guessed(self, call: _GitCall, name: str | None) -> None:
        """Add the upstream `git switch NAME` gives the branch it creates when no local branch has that name: the
        remote-tracking branch of that name, from any remote that fetches one, as a fetch earlier in the call may
        bring it. Its upstream keeps its name. A name only the shell knows may be any branch's."""
        if name == "-" or name is not None and "@{" in name:
            return  # A branch HEAD was on.
        ref = f"refs/heads/{name or ''}"
        if name is not None and name not in self.gone and None not in self.gone and not self.context.git(
                call, "rev-parse", "--verify", "-q", "--end-of-options", ref).returncode:
            return  # The branch is there, and nothing earlier in the call deletes it.
        self.track(name, [_Tracks(key[7:-6], None if name is None else ref, after=call.command or "")
                          for key, specs in _config(self.context, call).items()
                          if key.startswith("remote.") and key.endswith(".fetch") and any(
                              _mapped(spec, ref) is not None or name is None and spec.lstrip("+").startswith(
                                  "refs/heads/") for spec in specs)])

    def pushed(self, call: _GitCall) -> None:
        """Add the upstreams `git push -u` gives the local branches its refspecs name: each remote branch it updates.
        Without refspecs it pushes HEAD's branch to the remote's branch of the same name or its upstream, which
        leaves the push reaching where it already does."""
        pairs = _push_pairs(call)
        options = _settled(pairs, _PUSH_ALIASES)
        operands = [_single(values) for option, values in pairs if option is None]
        if "--set-upstream" not in options or "--dry-run" in options:
            return
        for spec in operands[1:]:
            if spec is None or "*" in spec:
                self.track(None, [replace(_UNTOLD, after="push")])
                continue
            source, colon, destination = spec.removeprefix("+").partition(":")
            merge = destination if colon else source
            merge = merge if merge.startswith("refs/") else f"refs/heads/{merge.removeprefix('heads/')}"
            if source and merge.startswith("refs/heads/"):
                state = _Tracks(operands[0], merge, after="push") if operands[0] is not None else replace(
                    _UNTOLD, after="push")
                for branch in self.names(call) if source in ("HEAD", "@") else [source.removeprefix("refs/heads/")]:
                    self.track(branch, [state])


def _branch_pairs(call: _GitCall) -> list[tuple[str | None, list[Value] | None]]:
    return list(option_pairs(call.args, short="u", optional="t", long=_BRANCH_VALUES, names=_BRANCH_NAMES))


def _push_pairs(call: _GitCall) -> list[tuple[str | None, list[Value] | None]]:
    return list(option_pairs(call.args, short="o", long=frozenset({"--repo", "--push-option", "--receive-pack",
                                                                    "--exec"}), names=_PUSH_NAMES))


def _track(pairs: Iterable[tuple[str | None, list[Value] | None]]) -> str | None:
    """How a command creating a branch sets up its upstream, as its last `--track` or `--no-track` says: "direct",
    "inherit" or "never"; None when neither is given, so branch.autoSetupMerge decides, and "" for a mode only the
    shell knows."""
    track = None
    for option, values in pairs:
        if option in ("-t", "--track"):
            track = "direct" if values is None else _single(values) or ""
        elif option == "--no-track":
            track = "never"
    return track


def _mapped(spec: str, ref: str, *, back: bool = False) -> str | None:
    """The ref a fetch refspec maps `ref` to, from the remote's side to the remote-tracking one or, `back`, the other
    way; None when it maps none there, as a negative refspec or one without a destination does."""
    source, colon, destination = spec.removeprefix("+").partition(":")
    if spec.startswith("^") or not colon:
        return None
    match, into = (destination, source) if back else (source, destination)
    if "*" not in match:
        return into if ref == match else None
    head, _, tail = match.partition("*")
    if len(ref) < len(head) + len(tail) or not ref.startswith(head) or not ref.endswith(tail):
        return None
    return into.replace("*", ref[len(head):len(ref) - len(tail)], 1)


def _config(context: _Context, call: _GitCall) -> dict[str, list[str]]:
    """The Git settings a command reads, each with its values in order."""
    config: dict[str, list[str]] = {}
    for entry in context.git_text(call, "config", "-z", "--list").split("\0"):
        key, _, value = entry.partition("\n")
        if key:
            config.setdefault(key, []).append(value)
    return config


def _last(config: dict[str, list[str]], key: str) -> str | None:
    values = config.get(key)
    return values[-1] if values else None


def _head_branch(context: _Context, call: _GitCall) -> str | None:
    """The branch HEAD names when the call starts; None when HEAD is detached."""
    found = context.git(call, "symbolic-ref", "--short", "-q", "HEAD")
    return found.stdout.decode("utf-8", "surrogateescape").strip() if not found.returncode else None


def _push(context: _Context, call: _GitCall, head: _Head | None, replay: _Replay) -> list[_Push]:
    """The destination and branches of a `git push` or `git send-pack` with HEAD where it is when the call starts, or
    at `head`, one reading per upstream `replay` says the branch may have where the push follows upstreams. A `head`
    the guard cannot name counts as each default branch of the remote and, where the push follows upstreams, each
    branch with one. The implicit remote must not depend on the branch or its upstream. No reading for a dry run,
    which sends nothing."""
    pairs = _push_pairs(call)
    options = _settled(pairs, _PUSH_ALIASES)
    if "--dry-run" in options:
        return []
    operands = [_single(values) for option, values in pairs if option is None]
    explicit = "--repo" in options
    repository = _single(options["--repo"]) if explicit else None
    send = call.command == "send-pack"  # Its first operand is the destination; it reads no remote settings.
    force = bool(options.keys() & {"--force", "--force-with-lease", "--mirror", "--prune"})
    deletes = "--delete" in options
    every = bool(options.keys() & {"--all", "--branches", "--mirror", "--stdin"})
    tags = "--tags" in options  # It pushes tags alone unless refspecs name more.
    if operands:
        repository, explicit = operands[0], True
    push = _Push(head=head)
    unnamed = head is not None and head.branch is None
    current: str | None = None
    config: dict[str, list[str]] = {}
    try:
        if explicit and repository is None:
            raise GuardError("the destination is a value only the shell knows")
        config = _config(context, call)
        current = _head_branch(context, call) if head is None else head.branch
        remotes = {key[7:-4] for key in config if key.startswith("remote.") and key.endswith(".url")}
        if not explicit:
            # A branch the guard cannot name may be any configured one, any an earlier command gives an upstream, or
            # one with no settings ("").
            branches = ["", *{key[7:].rpartition(".")[0] for key in config if key.startswith("branch.")},
                        *filter(None, replay.tracks)] if unnamed else [current]
            reached = {_push_remote(config, branch, state) for branch in branches for state in replay.states(branch)}
            if len({name or "origin" for name in reached}) > 1:
                raise GuardError(f"the remote depends on the branch git {head.after} moves HEAD to, which the guard "
                                 f"cannot name" if head and unnamed else
                                 "the remote depends on the upstream a Git command earlier in the call may set")
            repository = next((name for name in reached if name), None)
            if repository is None and "origin" not in remotes:
                raise GuardError("no push destination is configured")
            repository = repository or "origin"
        repository = repository or ""
        if any("\n" in text for text in (repository, *config.get(f"remote.{repository}.url", []),
                                          *config.get(f"remote.{repository}.pushurl", []))):
            raise GuardError(f"a URL of {repository} holds a line break, which the guard does not read")
        if repository in remotes and not send:
            push.remote = repository
            urls = _git_lines(context.git_text(call, "remote", "get-url", "--push", "--all", repository))
            if (config.get(f"remote.{repository}.mirror") or ["false"])[-1].lower() in _TRUE:
                force = every = True  # A mirror remote pushes as --mirror does.
        elif (pushed := _instead_of(repository, config, "pushinsteadof")) is not None:
            urls = [pushed]  # A URL Git rewrites for pushes only, which ls-remote does not show.
        else:
            urls = _git_lines(context.git_text(call, "ls-remote", "--get-url", repository))
        push.urls = [_url(url, context, call.cwd) for url in urls if url.strip()]
        # A URL reaches the remotes configured with it, so their default branches count.
        named = [push.remote] if push.remote else []
        if not push.remote:
            for name in sorted(remotes):
                configured = (_url(raw, context, call.cwd) for key in ("url", "pushurl")
                              for raw in config.get(f"remote.{name}.{key}", []) if raw.strip())
                if any(_same_destination(url, destination, context) for url in configured for destination in push.urls):
                    named.append(name)
        if named:
            push.defaults = frozenset().union(*(_default_branches(context, call, name) for name in named))
    except GuardError as exc:
        push.error, current, config = str(exc), None, {}
    specs = operands[1:] or ([] if tags else config.get(f"remote.{push.remote}.push", []) if push.remote else [])
    mode = "matching" if send else (config.get("push.default") or ["simple"])[-1].lower()
    follows = mode in ("upstream", "tracking") and not specs and not every and not tags  # Each to its upstream.
    names: list[str | None] = [current]
    if unnamed:  # An unnamed branch counts as each default one, and as each with an upstream that may name one.
        names = sorted(push.defaults | ({key[7:-6] for key in config if key.startswith("branch.")
                                         and key.endswith(".merge")} | set(filter(None, replay.tracks))
                                        if follows else set()))
    readings = []
    for branch in names:
        for state in replay.states(branch) if follows and branch else (None,):
            destinations = [_refspec(spec, branch, force, deletes) for spec in specs]
            if every:
                destinations.append((None, force, deletes))
            if not specs and not every and not tags:
                if mode == "matching":
                    destinations.append((None, force, deletes))
                elif mode != "nothing" and branch:
                    merge = _merge(config, state) if state else ""  # None for one the guard cannot tell.
                    destinations.append((merge if merge != "" else branch, force, deletes))
                elif mode != "nothing" and push.error:
                    destinations.append((None, force, deletes))  # Git failed, so the pushed branch stays unknown.
            readings.append(replace(
                push, head=replace(head, branch=branch, unnamed=True) if head and unnamed else head,
                upstream=(state.after, branch or "") if state and state.after else None,
                branches=[(name, removes) for name, forced, removes in destinations
                          if (forced or removes) and name != ""]))
    return readings


def _push_remote(config: dict[str, list[str]], branch: str | None, tracks: _Tracks | None = None) -> str | None:
    """The remote an implicit push from `branch` reaches, as Git picks it: its push remote, remote.pushdefault, then
    its remote, as `tracks` leaves them; None for origin. A detached HEAD, `branch` None, has remote.pushdefault
    alone. A GuardError for a remote the guard cannot tell."""
    tracks = tracks or _Tracks(of=branch)
    owner = branch if tracks.of is None else tracks.of  # Whose push remote counts.
    found = (config.get(f"branch.{owner}.pushremote") if owner is not None else None) or config.get(
        "remote.pushdefault")
    if found or branch is None:
        return found[-1] if found else None
    if not tracks.known:
        raise GuardError("the remote depends on an upstream a Git command earlier in the call sets, which the guard "
                         "cannot tell")
    return _last(config, f"branch.{tracks.of}.remote") if tracks.of is not None else tracks.remote


def _merge(config: dict[str, list[str]], tracks: _Tracks) -> str | None:
    """The branch an upstream names on its remote, "" for none and None for one the guard cannot tell."""
    if not tracks.known:
        return None
    merge = _last(config, f"branch.{tracks.of}.merge") if tracks.of is not None else tracks.merge
    return (merge or "").removeprefix("refs/heads/")


def _default_branches(context: _Context, call: _GitCall, remote: str) -> frozenset[str]:
    """The branch a remote's HEAD names, as Git last recorded it, or main and master when it names none."""
    result = context.git(call, "symbolic-ref", "-q", f"refs/remotes/{remote}/HEAD")
    name = result.stdout.decode("utf-8", "surrogateescape").strip()
    return frozenset({name.removeprefix(f"refs/remotes/{remote}/")}) if not result.returncode and name else _DEFAULTS


def unlisted_origin_urls(target_dir: str | os.PathLike[str]) -> list[str]:
    """Origin's push URLs as push-remote reads them, less those `C` already allows; a GuardError when Git cannot
    read them, as without a repository or `origin`."""
    context = _Context({"tool_name": "Bash", "tool_input": {}}, target_dir)
    lines = _git_lines(context.git_text(_GitCall(context.target, (), "remote", []), "remote", "get-url", "--push",
                                        "--all", "origin"))
    urls = dict.fromkeys(_url(line, context, context.target) for line in lines if line.strip())
    return [url for url in urls if not _url_allowed(url, context.config.allow(RULES[1]), context)]


def _push_remote_rule(context: _Context) -> Iterator[Finding]:
    rule = RULES[1]
    for push in context.pushes:
        if push.urls is None or not push.urls:
            detail = push.error or "Git names no push URL"
            yield Finding(rule, f"it pushes to a destination the guard cannot resolve: {_sentence(detail)}",
                          context.how_user(rule))
            continue
        for url in push.urls:
            if not _url_allowed(url, context.config.allow(rule), context):
                yield context.allows(rule, f"it pushes to {_quoted(url)}, which rules.{rule}.allow does not list.", url)


def _force_allowed(context: _Context, push: _Push, name: str) -> bool:
    """Whether entries allow forcing or deleting branch `name`: one written as a branch pattern alone, at every
    destination, or ones written `<url pattern>:<branch>` matching each push URL. Git allows no `:` in branch
    names."""
    scopes = []
    for entry in context.config.allow(RULES[2]):
        where, scoped, branch = entry.rpartition(":")
        if fnmatch.fnmatchcase(name, branch):
            if not scoped:
                return True
            scopes.append(where)
    urls = push.urls or []
    return bool(urls) and all(_url_allowed(url, scopes, context) for url in urls)


def _force_push_rule(context: _Context) -> Iterator[Finding]:
    rule = RULES[2]
    for push in context.pushes:
        where = f"the default branch of {push.remote}" if push.remote else "a default branch"
        if push.upstream:  # Read as the upstream an earlier Git command in the call may give HEAD's branch.
            where += f" and the upstream git {push.upstream[0]} may give {_quoted(push.upstream[1])}"
        if push.head:  # Read with HEAD where an earlier Git command in the call may move it.
            where += f", if git {push.head.after} moves HEAD to {_quoted(push.head.branch or '')}" + (
                ", which the guard cannot rule out" if push.head.unnamed else "")
        urls = push.urls or []
        for branch, removes in push.branches:
            names = sorted(push.defaults) if branch is None else [branch] if branch in push.defaults else []
            for name in names:
                if _force_allowed(context, push, name):
                    continue
                verb = "deletes" if removes else "force-pushes"
                what = f"every branch, including {_quoted(name)}" if branch is None else _quoted(name)
                # The hint scopes the entry to this destination; a bare branch would allow every remote's.
                reason = f"it {verb} {what}, {where}."
                yield (context.allows(rule, reason, *(f"{url}:{name}" for url in urls)) if urls
                       else Finding(rule, reason, context.how_user(rule)))


# Rule secret-read.

_SECRET_NAME = re.compile(r"\.env(?!\.(?:example|sample|template)$).*|.+\.env|id_(?:rsa|dsa|ecdsa|ed25519)(?:_sk)?"
                          r"|.+\.(?:pem|key|p12|pfx|p8|jks|keystore|ppk)|[._]netrc|\.git-credentials|\.pgpass|\.pypirc",
                          re.IGNORECASE)
_HOME_SECRET_DIRS = (".aws", ".azure", ".config/gcloud", ".gnupg")
_HOME_SECRET_FILES = (".kube/config", ".docker/config.json", ".npmrc", ".yarnrc.yml", ".config/gh/hosts.yml",
                      ".terraform.d/credentials.tfrc.json", ".vault-token", ".codex/auth.json",
                      ".claude/.credentials.json")
_SSH_PUBLIC = re.compile(r".*\.pub|known_hosts.*|config|authorized_keys.*", re.IGNORECASE)
_READERS = frozenset({"cat", "tac", "nl", "bat", "batcat", "less", "more", "most", "head", "tail", "strings", "xxd",
                      "hexdump", "od", "vi", "vim", "nvim", "view", "nano", "emacs", "ed", "ex", "base64", "base32",
                      "openssl", "gpg", "7z", "type", "diff", "cmp", "sort", "cut", "uniq", "comm", "paste"})
_PATTERN_READERS = {  # A pattern or script comes first unless an option gives it; letters take a value.
    "grep": ("efmABCdD", {"--regexp", "--file", "--max-count", "--after-context", "--before-context", "--context",
                          "--devices", "--directories", "--label", "--exclude-dir", "--binary-files", "--include",
                          "--exclude", "--exclude-from"}),
    "rg": ("efgtTmABCjMrE", {"--regexp", "--file", "--glob", "--iglob", "--type", "--type-not", "--max-count",
                             "--after-context", "--before-context", "--context", "--threads", "--max-columns",
                             "--replace", "--encoding", "--max-depth", "--max-filesize", "--type-add", "--sort",
                             "--sortr", "--pre", "--pre-glob"}),
    "sed": ("efl", {"--expression", "--file", "--line-length"}),
    "awk": ("fvF", {"--file", "--assign", "--field-separator"}),
    "jq": ("fL", {"--from-file", "--arg", "--argjson", "--indent", "--slurpfile", "--rawfile"}),
    "yq": ("", set()),
}
_PATTERN_READERS.update(egrep=_PATTERN_READERS["grep"], fgrep=_PATTERN_READERS["grep"], ugrep=_PATTERN_READERS["grep"],
                        gawk=_PATTERN_READERS["awk"], nawk=_PATTERN_READERS["awk"], mawk=_PATTERN_READERS["awk"],
                        ag=("GmABC", set()))
_SEARCH_GLOBS = frozenset({"-g", "--glob", "--iglob", "--include"})  # rg and grep options that pick files by glob.
_PATTERN_OPTIONS = frozenset({"-e", "--regexp", "--expression"})
_FILE_OPTIONS = frozenset({"-f", "--file", "--from-file", "--slurpfile", "--rawfile"})
_COPIERS = {  # Short and long options that take a value.
    "cp": ("tS", frozenset({"--target-directory", "--suffix", "--sparse", "--no-preserve"})),
    "scp": ("cFiJlPoSDX", frozenset()), "rsync": ("efBTM", _RSYNC_VALUES)}
_COPIERS["mv"] = _COPIERS["cp"]
_PWSH_COPIERS = frozenset({"copy-item", "cpi", "copy", "move-item", "mi", "move"})
_COPY_ITEM_VALUES = (*_PWSH_PATHS, "destination", "filter", "include", "exclude", "credential", "tosession",
                     "fromsession", *_PWSH_COMMON)
_COPY_ITEM = (*_COPY_ITEM_VALUES, "container", "force", "recurse", "passthru", *_PWSH_SWITCHES)
_GET_CONTENT_VALUES = (*_PWSH_PATHS, "readcount", "totalcount", "first", "head", "tail", "last", "delimiter",
                       "encoding", "filter", "include", "exclude", "credential", "stream", *_PWSH_COMMON)
_GET_CONTENT = (*_GET_CONTENT_VALUES, "raw", "wait", "force", "asbytestream", *_PWSH_SWITCHES)
_SELECT_STRING_VALUES = ("pattern", *_PWSH_PATHS, "encoding", "context", "exclude", "include", "culture",
                         *_PWSH_COMMON)
_SELECT_STRING = (*_SELECT_STRING_VALUES, "simplematch", "casesensitive", "quiet", "list", "notmatch", "allmatches",
                  "raw", "noemphasis", *_PWSH_SWITCHES)
_TAR_VALUES = frozenset({"--file", "--directory", "--exclude", "--exclude-from", "--files-from", "--transform",
                         "--use-compress-program", "--owner", "--group", "--mode", "--mtime", "--newer",
                         "--blocking-factor", "--format", "--label", "--tape-length", "--volno-file", "--strip-components"})
_GIT_READERS = frozenset({"show", "diff", "log", "blame", "annotate", "cat-file", "grep", "archive", "difftool"})
_FIND_NAMES = frozenset({"-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename"})


def _home_secret(context: _Context, path: str) -> bool:
    if not context.home or not context.inside(path, context.home, strict=True):
        return False
    relative = context.key(path)[len(context.key(context.home)):].strip("\\/")
    return _secret_location(relative.replace("\\", "/").lower())


def _secret_location(relative: str) -> bool:
    """Whether a path below a home folder, lowercased with `/` between names, is a credential file or folder."""
    if relative == ".ssh" or relative in _HOME_SECRET_DIRS:
        return True  # Reading the folder reads what it holds.
    if relative.startswith(".ssh/"):
        return not _SSH_PUBLIC.fullmatch(relative.rsplit("/", 1)[-1])
    return (relative in _HOME_SECRET_FILES or relative.startswith(".cargo/credentials")
            or any(relative.startswith(folder + "/") for folder in _HOME_SECRET_DIRS))


def _secret_folders(context: _Context) -> list[str]:
    """Credential locations outside `H`'s fixed list: Windows gcloud and the hosts' own credential files."""
    claude, codex = context.host_dirs
    folders = [context.path.join(claude, ".credentials.json") if claude else None,
               context.path.join(codex, "auth.json") if codex else None]
    if context.nt and (appdata := context.env.get("APPDATA")):
        folders.append(context.resolve(context.path.join(appdata, "gcloud"), None, follow=True))
    return [folder for folder in folders if folder]


def _secret(context: _Context, path: str) -> bool:
    """Whether a path names a secret: by name in any case, under `H`, as the target of a link, or as another
    name of an existing secret file."""
    forms = {path, context.resolve(path, None, follow=True) or path}
    for form in forms:
        if _SECRET_NAME.fullmatch(context.path.basename(form.rstrip("\\/"))) or _home_secret(context, form):
            return True
        if any(context.inside(form, folder) for folder in _secret_folders(context)):
            return True
    if context.remote(path):
        return False
    try:
        info = os.stat(path)
    except (OSError, ValueError):
        return False
    folder = context.path.dirname(path)
    return stat.S_ISREG(info.st_mode) and (info.st_dev, info.st_ino) in _secret_inodes(context, folder)


def _secret_inodes(context: _Context, folder: str) -> set[tuple[int, int]]:
    """Device and inode of existing secret files: under `H`, at the top of `R` and in `folder`."""
    def scan(directory: str, keep: Callable[[str], object]) -> list[str]:
        try:
            with os.scandir(directory) as entries:
                return [entry.path for entry in entries if keep(entry.name)]
        except OSError:
            return []

    def identities(paths: list[str]) -> set[tuple[int, int]]:
        found = set()
        for path in paths:
            try:
                info = os.stat(path)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                found.add((info.st_dev, info.st_ino))
        return found

    cache = context.inodes
    if "" not in cache:
        paths = scan(context.target, _SECRET_NAME.fullmatch)
        if context.home:
            home = context.home
            paths += [context.path.join(home, *relative.split("/")) for relative in _HOME_SECRET_FILES]
            paths += scan(context.path.join(home, ".ssh"), lambda name: not _SSH_PUBLIC.fullmatch(name))
            paths += scan(context.path.join(home, ".cargo"), lambda name: name.startswith("credentials"))
            for relative in _HOME_SECRET_DIRS:
                paths += scan(context.path.join(home, *relative.split("/")), bool)
        cache[""] = identities(paths)
    if folder not in cache:
        cache[folder] = cache[""] | identities(scan(folder, _SECRET_NAME.fullmatch))
    return cache[folder]


def _single(values: list[Value] | None) -> str | None:
    return values[0].text if values and len(values) == 1 and values[0].feed is None else None


def _within(context: _Context, values: list[Value] | None, folder: str | None) -> list[Value] | None:
    """Values read from `folder`, as `tar -C` reads the operands after it."""
    if values is None or folder is None:
        return values
    join = context.path.join
    return [replace(value, text=join(folder, value.text), pattern=value.pattern and join(folder, value.pattern))
            if value.feed is None else value for value in values]


def _tar_values(context: _Context, shell: Shell) -> Iterator[list[Value] | None]:
    """The paths tar reads: the operands, from the folder the `-C` options before them name, as written so that a
    folder only the shell knows leaves them unknown."""
    folder: str | None = None
    known = True
    for option, values in option_pairs(shell.argv, short="fCXTbHgIKLNV", long=_TAR_VALUES, start=1):
        if option in ("-C", "--directory"):
            text = _single(values)
            folder = (context.path.join(folder, text) if folder else text) if text and known else None
            known = folder is not None
        elif option in ("-T", "--files-from"):
            yield values  # The list of names is read too.
        elif option is None:
            yield _within(context, values, folder) if known else None


def _zip_values(shell: Shell) -> Iterator[list[Value] | None]:
    excluded = False
    for index in range(1, len(shell.argv)):
        text = shell.text(index)
        if text is not None and text.startswith("-"):
            excluded = text in ("-x", "--exclude")
        elif not excluded:
            yield shell.argv[index]


def _pwsh_arguments(context: _Context, shell: Shell, names: tuple[str, ...], takes: tuple[str, ...]
                    ) -> tuple[dict[str, list[list[Value] | None]], list[list[Value] | None]]:
    """A cmdlet's arguments as PowerShell binds them: each named parameter, cut to a unique prefix of one in `names`
    or not, with its values, then the positional arguments. Parameters in `takes` take a value, after `:` or in the
    next argument; the file system provider reads a leading `~` in an attached path as the home folder. Elements a
    comma lists after an argument join it as values it may hold."""
    named: dict[str, list[list[Value] | None]] = {}
    positional: list[list[Value] | None] = []
    joins: list[list[Value] | None] | None = None  # Where the argument before went.
    index = 1
    while index < len(shell.argv):
        values, text = shell.argv[index], shell.text(index)
        index += 1
        if index - 1 in shell.listed and joins:
            joins[-1] = None if joins[-1] is None or values is None else [*joins[-1], *values]
            continue
        if text == "--":
            positional.extend(shell.argv[index:])
            break
        if text is None or len(text) < 2 or text[0] != "-":
            positional.append(values)
            joins = positional
            continue
        parameter, _, attached = text[1:].partition(":")
        name = abbreviation(parameter.lower(), names) or parameter.lower()
        entries = named.setdefault(name, [])
        joins = None
        if name in takes:
            entries.append([Value(context.expand_home(attached))] if attached else (
                shell.argv[index] if index < len(shell.argv) else None))
            index += 0 if attached else 1
            joins = entries
    return named, positional


def _pwsh_sources(context: _Context, shell: Shell, names: tuple[str, ...], takes: tuple[str, ...],
                  first: bool) -> list[list[Value] | None]:
    """The paths a cmdlet reads: its named paths, then its first positional argument, or every one."""
    named, positional = _pwsh_arguments(context, shell, names, takes)
    paths = [values for key in _PWSH_PATHS for values in named.get(key, [])]
    return paths + (positional[:0 if paths else 1] if first else positional)


def _reader_values(context: _Context, shell: Shell) -> Iterator[list[Value] | None]:
    """The arguments a reading command may read as files."""
    name = shell.program
    windows_alias = shell.dialect == "pwsh" and context.nt  # PowerShell on Windows aliases cat, cp and mv.
    if name in _PATTERN_READERS:
        short, long = _PATTERN_READERS[name]
        pairs = list(option_pairs(shell.argv, short=short, long=frozenset(long), start=1))
        given = any(option in _PATTERN_OPTIONS or option in _FILE_OPTIONS for option, _ in pairs)
        operands = [values for option, values in pairs if option is None]
        yield from operands[0 if given else 1:]
        yield from (values for option, values in pairs if option in _FILE_OPTIONS)
    elif name in ("select-string", "sls"):
        named, positional = _pwsh_arguments(context, shell, _SELECT_STRING, _SELECT_STRING_VALUES)
        yield from (values for key in _PWSH_PATHS for values in named.get(key, []))
        yield from positional[0 if "pattern" in named else 1:]  # Pattern, then path, by position.
    elif name == "findstr":
        operands, named_pattern = [], False
        for index in range(1, len(shell.argv)):
            text = shell.text(index)
            if text is not None and text.startswith("/"):
                named_pattern |= text.lower().startswith(("/c:", "/g:"))
                if text.lower().startswith(("/g:", "/f:")):
                    yield [Value(text[3:])]
            else:
                operands.append(shell.argv[index])
        yield from operands[0 if named_pattern else 1:]
    elif name == "type" and shell.dialect == "posix":
        return  # The shell builtin names commands; it reads no file.
    elif name in ("get-content", "gc") or (shell.dialect == "pwsh" and name == "type") or (
            windows_alias and name == "cat"):
        yield from _pwsh_sources(context, shell, _GET_CONTENT, _GET_CONTENT_VALUES, first=False)
    elif name in _READERS:
        for option, values in option_pairs(shell.argv, start=1):
            if option is None or values is not None:  # A flag holds no path.
                yield values
    elif name == "tar":
        yield from _tar_values(context, shell)
    elif name == "zip":
        yield from _zip_values(shell)
    elif name in _PWSH_COPIERS or (windows_alias and name in ("cp", "mv")):
        yield from _pwsh_sources(context, shell, _COPY_ITEM, _COPY_ITEM_VALUES, first=True)
    elif name in _COPIERS:
        short, long = _COPIERS[name]
        pairs = list(option_pairs(shell.argv, short=short, long=long, names=long, start=1))
        operands = [values for option, values in pairs if option is None]
        targeted = name in ("cp", "mv") and any(option in ("-t", "--target-directory") for option, _ in pairs)
        yield from operands if targeted else operands[:-1]  # With a target folder every operand is a source.
    elif name == "dd":
        for index in range(1, len(shell.argv)):
            if (text := shell.text(index)) and text.startswith("if="):
                yield [Value(text[3:])]


# Network clients: what curl, wget and PowerShell's web cmdlets read from the disk and send on. Where the guard can't
# tell what one reads, such as a URL, a file to send or a config file only the shell knows, it denies.

_CURL_VALUES = frozenset((  # curl 8's long options taking a value. One missing makes the guard read its value as a
    # URL too, at no cost; one taking no value would hide the URL after it.
    "abstract-unix-socket alt-svc aws-sigv4 cacert capath cert cert-type ciphers config connect-timeout connect-to "
    "continue-at cookie cookie-jar create-file-mode crlfile curves data data-ascii data-binary data-raw "
    "data-urlencode delegation dns-interface dns-ipv4-addr dns-ipv6-addr dns-servers doh-url dump-header ech "
    "egd-file engine etag-compare etag-save expect100-timeout form form-string ftp-account ftp-alternative-to-user "
    "ftp-method ftp-port ftp-ssl-ccc-mode happy-eyeballs-timeout-ms haproxy-clientip header hostpubmd5 "
    "hostpubsha256 hsts interface ip-tos ipfs-gateway json keepalive-time key key-type krb libcurl limit-rate "
    "local-port login-options mail-auth mail-from mail-rcpt max-filesize max-redirs max-time netrc-file noproxy "
    "oauth2-bearer output output-dir parallel-max pass pinnedpubkey preproxy proto proto-default proto-redir proxy "
    "proxy-cacert proxy-capath proxy-cert proxy-cert-type proxy-ciphers proxy-crlfile proxy-header proxy-key "
    "proxy-key-type proxy-pass proxy-pinnedpubkey proxy-service-name proxy-tls13-ciphers proxy-tlsauthtype "
    "proxy-tlspassword proxy-tlsuser proxy-user proxy1.0 pubkey quote random-file range rate referer request "
    "request-target resolve retry retry-delay retry-max-time sasl-authzid service-name sigalgs socks4 socks4a "
    "socks5 socks5-gssapi-service socks5-hostname speed-limit speed-time ssl-sessions stderr telnet-option "
    "tftp-blksize time-cond tls-max tls13-ciphers tlsauthtype tlspassword tlsuser trace trace-ascii trace-config "
    "unix-socket upload-file upload-flags url url-query user user-agent variable vlan-priority write-out").split())
_CURL_SHORT = {**dict.fromkeys("ACDEPQUXYcemortuxyz", ""), "b": "cookie", "d": "data", "F": "form",
               "H": "header", "K": "config", "T": "upload-file", "w": "write-out"}  # Short options taking a value.
_CURL_AT = frozenset({"data", "data-ascii", "data-binary", "json", "header", "proxy-header", "write-out"})
_CURL_NAMED = frozenset({"data-urlencode", "url-query", "variable"})  # @file and name@file read; name=text doesn't.
_CURL_FILES = frozenset({"upload-file", "etag-compare"})
_CURL_READS = _CURL_AT | _CURL_NAMED | _CURL_FILES | {"form", "cookie", "config", "url", "proto-default",
                                                     "proto-redir"}
_CURL_VARIABLES = ("CURL_HOME", "XDG_CONFIG_HOME", "HOME")
_WGET_READS = frozenset({"input-file", "post-file", "body-file", "load-cookies", "input-metalink", "config",
                         "execute"})
_WGET_SHORT = {**dict.fromkeys("aBoOPQtTUwlARDIXn", ""), "e": "execute", "i": "input-file"}
_WGETRC_READS = frozenset({"input", "postfile", "bodyfile", "loadcookies", "inputmetalink"})  # Without case, - or _.
_SYSTEM_WGETRC = ("/etc/wgetrc", "/usr/local/etc/wgetrc", "/opt/homebrew/etc/wgetrc")
_IPV6 = re.compile(r"\[(?:[0-9A-Fa-f.]*:[0-9A-Fa-f:.]*(?:%[\w.~-]+)?)?\]")  # Or `[]`: curl's glob leaves both.
_RANGE = re.compile(r"\[(?:([A-Za-z])-([A-Za-z])|(\d+)-[ \t]*(\d+))(?::(\d+))?\]")
_WEB_CMDLETS = frozenset({"invoke-webrequest", "iwr", "invoke-restmethod", "irm"})
_WEB_VALUES = ("uri", "method", "custommethod", "body", "infile", "outfile", "headers", "contenttype", "form",
               "websession", "sessionvariable", "sv", "credential", "certificate", "certificatethumbprint",
               "useragent", "proxy", "proxycredential", "timeoutsec", "connectiontimeoutseconds",
               "operationtimeoutseconds", "maximumredirection", "maximumretrycount", "retryintervalsec",
               "transferencoding", "authentication", "token", "sslprotocol", "httpversion", "unixsocket",
               "responseheadersvariable", "statuscodevariable", "maximumfollowrellink", *_PWSH_COMMON)
_WEB = (*_WEB_VALUES, "usebasicparsing", "usedefaultcredentials", "noproxy", "proxyusedefaultcredentials",
        "disablekeepalive", "skipcertificatecheck", "skipheadervalidation", "skiphttperrorcheck", "passthru",
        "preserveauthorizationonredirect", "allowunencryptedauthentication", "resume", "allowinsecureredirect",
        "preservehttpmethodonredirect", "followrellink", *_PWSH_SWITCHES)


@dataclass
class _Fetch:
    """What a network client may read from the disk and send on: the arguments naming files, and why it may read
    one the guard can't tell, each of which denies."""
    files: list[list[Value] | None] = field(default_factory=list)
    opaque: list[str] = field(default_factory=list)


def _fetches(context: _Context, shell: Shell) -> _Fetch:
    fetch, name = _Fetch(), shell.program
    if name == "curl":
        _Curl(context, shell, fetch).read()
    elif name == "wget":
        _wget(context, shell, fetch)
    alias = shell.dialect == "pwsh" and context.nt and name in ("curl", "wget")  # Windows PowerShell's aliases.
    if alias or name in _WEB_CMDLETS:
        _web_cmdlet(context, shell, fetch, alias=alias)
    return fetch


class _Curl:
    """One curl command's local reads, as curl 8 reads its arguments, config files and URLs. An older curl also
    takes a unique prefix of a long option, so a prefix reads as each option it may stand for as well."""

    def __init__(self, context: _Context, shell: Shell, fetch: _Fetch):
        self.context, self.shell, self.fetch = context, shell, fetch
        self.urls: list[tuple[list[Value] | None, str | None]] = []  # Each URL's values and its known start.
        self.as_file = False  # --proto-default file makes a URL without a scheme a file: URL.
        self.depth = 0  # Config files read inside one another.

    def read(self) -> None:
        first = self.shell.text(1) if len(self.shell.argv) > 1 else None
        if not first or not (first.startswith("-q") or first == "--disable"):
            for body in _default_configs(self.context, self.shell, self.fetch, _curl_variables(self.context),
                                         _curlrc_paths(self.context), {".curlrc", "_curlrc", "curlrc"}):
                self.config(body)
        self.arguments()
        for values, head in self.urls:
            self.url(values, head)

    def deny(self, reason: str) -> None:
        self.fetch.opaque.append(reason)

    def head(self, index: int) -> str | None:
        return self.shell.heads[index] if index < len(self.shell.heads) else None

    def arguments(self) -> None:
        """The command's words, as curl reads them: `--` ends options, and every word not an option is a URL."""
        words, index, options = self.shell.argv, 1, True
        while index < len(words):
            values, text, head = words[index], self.shell.text(index), self.head(index)
            index += 1
            if not options or (text is not None and not text.startswith("-")):
                self.urls.append((values, head))
            elif text == "--":
                options = False
            elif text is None:
                self.unknown(values, head)
            elif text.startswith("--"):
                index = self.long(text[2:], index)
            else:
                index = self.short(text[1:], index)

    def unknown(self, values: list[Value] | None, head: str | None) -> None:
        """A word where an option may stand that only the shell knows, or that may take several values."""
        if values is not None:
            if any(value.feed is None and value.text.startswith("-") for value in values):
                self.deny("it gives curl an option only the shell knows, which may read a file holding secrets.")
            else:
                self.urls.append((values, head))
        elif head and head.startswith("-"):
            if not (len(head) > 1 and _CURL_SHORT.get(head[1]) == ""):  # Unless a value for an option reading none.
                self.deny("it gives curl an option only the shell knows, which may read a file holding secrets.")
        else:
            self.urls.append((None, head))

    def long(self, name: str, index: int) -> int:
        """A long option, which takes the word after it when it takes a value."""
        words, expand = self.shell.argv, name.startswith("expand-")
        name = name.removeprefix("expand-")
        given = (words[index], self.head(index)) if index < len(words) else None
        if name in _CURL_VALUES:
            if given:
                self.option(name, *given, expand=expand)
            return index + 1
        for option in sorted(_CURL_VALUES):
            if given and name and option.startswith(name):  # The word after stays a URL as well.
                self.option(option, *given, expand=expand)
        return index

    def short(self, letters: str, index: int) -> int:
        """Short options run together: the first taking a value takes the rest of the word, or the next word."""
        words = self.shell.argv
        for position, letter in enumerate(letters, 1):
            if (name := _CURL_SHORT.get(letter)) is None:
                continue
            if rest := letters[position:]:
                self.option(name, [Value(rest)], rest)
                return index
            if index < len(words):
                self.option(name, words[index], self.head(index))
            return index + 1
        return index

    def option(self, name: str, values: list[Value] | None, head: str | None, *, expand: bool = False) -> None:
        """What an option reads. With --expand-, curl fills a value's `{{name}}` from its variables, so such a value
        is unknown."""
        if name not in _CURL_READS:
            return
        if expand and values and any(value.feed is None and "{{" in value.text for value in values):
            values, head = None, values[0].text.partition("{{")[0] if len(values) == 1 else None
        if name == "url":
            self.urls.append((values, head))
            for value in values or []:
                if value.feed is None and value.text.startswith("@"):
                    self.url_file(value.text[1:])
        elif name == "proto-default":
            self.as_file |= values is None or any(value.text.lower() == "file" for value in values)
        elif name == "proto-redir":
            if values is None or any(_redirects_to_file(value.text) for value in values):
                self.deny("it lets curl follow redirects to file: URLs, which may read secrets.")
        elif values is None:
            if not _curl_known(name, head):
                self.deny(f"it gives curl --{name} a value only the shell knows, which may name a file holding "
                          "secrets.")
        else:
            for value in values:
                if value.feed is not None:  # What find or a pipe hands on.
                    if value.feed.program == "find":
                        self.fetch.files.append([value])
                    else:
                        self.deny(f"it gives curl --{name} values another command hands on, which may name a file "
                                  "holding secrets.")
                elif name == "config":
                    self.config_file(value)
                else:
                    for text in _curl_files(name, value.text):
                        self.file(name, value if text == value.text else Value(text))

    def file(self, name: str, value: Value) -> None:
        """A file an option reads; `-`, or `.` for -T, is standard input, which the guard reads on its own."""
        if value.text == "-" or (name == "upload-file" and value.text == "."):
            return
        found = [value]
        if name == "upload-file":  # curl globs what it uploads.
            if (expanded := _curl_globs(value.text)) is None:
                self.deny(f"it gives curl {_quoted(value.text)}, a glob of more files than the guard reads, which "
                          "may read secrets.")
                return
            found += [Value(text) for text in expanded if text != value.text]
        self.fetch.files.append(found)

    def url_file(self, text: str) -> None:
        """A file of URLs, which a newer curl reads for --url @file."""
        if text == "-":
            self.deny("it gives curl URLs on input the guard can't read, which may be file: URLs reading secrets.")
            return
        self.fetch.files.append([Value(text)])
        if (body := _client_config(self.context, self.shell, self.fetch, text, "the URL file")) is not None:
            for line in body.split("\n"):
                if (line := line.strip(" \t\r")) and not line.startswith("#"):
                    self.urls.append(([Value(line)], line))

    def config_file(self, value: Value) -> None:
        """A -K config file. For `-`, its input: a here-document or here-string, or a file `<` redirects."""
        text = value.text
        if text == "-":
            redirected = [values for operator, values in self.shell.redirects if operator == "<"]
            if redirected and (source := _single(redirected[-1])) is not None:
                text = source
            elif not redirected and self.shell.stdin and len(self.shell.stdin) == 1:
                self.config(self.shell.stdin[0].text)
                return
            else:
                self.deny("it gives curl a config on input the guard can't read, which may make curl read secrets.")
                return
        self.fetch.files.append([value if text == value.text else Value(text)])
        if (body := _client_config(self.context, self.shell, self.fetch, text, "the config file")) is not None:
            self.config(body)

    def config(self, body: str) -> None:
        """The options a config file gives, as curl's parseconfig reads each line: `option = value`, the option
        named with or without dashes."""
        if self.depth >= NESTING_LIMIT:
            self.deny("it nests curl config files deeper than the guard reads, which may make curl read secrets.")
            return
        self.depth += 1
        for option, param in _curl_config(body):
            if option.startswith("-") and not option.startswith("--"):
                for position, letter in enumerate(option[1:], 2):
                    if (name := _CURL_SHORT.get(letter)) is not None:
                        if (given := option[position:] or param) is not None:
                            self.option(name, [Value(given)], given)
                        break
            elif param is not None:  # An option taking a value fails without one.
                name = option.removeprefix("--")
                expand = name.startswith("expand-")
                name = name.removeprefix("expand-")
                for match in [name] if name in _CURL_VALUES else [
                        candidate for candidate in sorted(_CURL_VALUES) if name and candidate.startswith(name)]:
                    self.option(match, [Value(param)], param, expand=expand)
        self.depth -= 1

    def url(self, values: list[Value] | None, head: str | None) -> None:
        """The files a URL reads: a file: URL's, or with --proto-default file, those of a URL without a scheme."""
        nt = self.context.nt
        if values is None:
            if _url_scheme(head or "", nt) in (None, "file"):
                self.deny("it gives curl a URL only the shell knows, which may be a file: URL reading secrets.")
            return
        for value in values:
            if value.feed is not None:
                if value.feed.program != "find":
                    self.deny("it gives curl URLs another command hands on, which may be file: URLs reading secrets.")
                elif self.as_file:
                    self.fetch.files.append([value])
                continue
            if _url_scheme(value.text, nt) not in (None, "file"):
                continue
            if (expanded := _curl_globs(value.text)) is None:
                self.deny(f"it gives curl {_quoted(value.text)}, a glob of more URLs than the guard reads, which may "
                          "read secrets.")
                continue
            paths = [path for url in dict.fromkeys([value.text, *expanded])
                     for path in _file_url_paths(url, nt, self.as_file)]
            if paths:
                self.fetch.files.append([Value(path) for path in dict.fromkeys(paths)])


def _curl_files(name: str, text: str) -> list[str]:
    """The files a curl option reads given its value."""
    if name in _CURL_AT:
        return [text[1:]] if text.startswith("@") else []
    if name in _CURL_NAMED:
        cut = re.search("[@=]", text.removeprefix("+" if name == "url-query" else "%"))
        return [text[text.index("@") + 1:]] if cut and cut[0] == "@" else []
    if name == "form":
        return _form_files(text)
    if name == "cookie":
        return [] if "=" in text else [text]
    return [text] if name in _CURL_FILES else []


def _curl_known(name: str, head: str | None) -> bool:
    """Whether the known start of a value only the shell knows shows that a curl option reads no file with it."""
    if not head:
        return False
    if name in _CURL_AT:
        return not head.startswith("@")
    if name in _CURL_NAMED:
        cut = re.search("[@=]", head.removeprefix("+" if name == "url-query" else "%"))
        return bool(cut) and cut[0] == "="
    return name == "cookie" and "=" in head


def _form_files(text: str) -> list[str]:
    """The files a curl form field reads: its `@` files, a comma between several, its `<` file, and a `headers=@`
    or `headers=<` file, each before the `;` parameters after it, quoted or not."""
    content = text.partition("=")[2]
    pieces: list[tuple[str, str]] = []  # Each piece with the separator before it.
    piece, separator, quoted, index = "", "", False, 0
    while index < len(content):
        char = content[index]
        index += 1
        if quoted and char == "\\" and index < len(content):
            piece += content[index]
            index += 1
        elif char == '"':
            quoted = not quoted
        elif char in ";," and not quoted:
            pieces.append((separator, piece))
            piece, separator = "", char
        else:
            piece += char
    pieces.append((separator, piece))
    files, listed = [], content.startswith("@")
    for position, (separator, piece) in enumerate(pieces):
        if position == 0 and piece[:1] in ("@", "<"):
            files.append(piece[1:])
        elif separator == "," and listed:
            files.append(piece)
        elif separator == ";" and (match := re.fullmatch(r"\s*headers\s*=\s*[@<](.*)", piece, re.IGNORECASE)):
            files.append(match[1])
    return [file.strip() for file in files if file.strip()]


def _redirects_to_file(text: str) -> bool:
    """Whether a --proto-redir list lets a redirect reach a file: URL. curl starts from its default protocols, file
    not among them, and reads each item in turn: `=` sets, `-` removes, `+` or none adds, and `all` is every one."""
    allowed = False
    for item in text.lower().split(","):
        item = item.strip()
        mode, name = (item[0], item[1:]) if item[:1] in ("+", "-", "=") else ("+", item)
        if name in ("all", "file"):
            allowed = mode != "-"
        elif mode == "=":
            allowed = False
    return allowed


def _curl_config(text: str) -> Iterator[tuple[str, str | None]]:
    """A curl config file's options with their values, as curl's parseconfig reads each line: blank lines and
    lines starting `#`, `/` or `*` are comments; an option is a word, ended by `=` or `:` unless it starts with a
    dash; a quoted value reads escapes, and an unquoted one ends at a space."""
    for line in text.split("\n"):
        line = line.lstrip(" \t\v\f\r")
        if not line or line[0] in "#/*":
            continue
        dashed = line.startswith("-")
        option = re.match(r"[^ \t\v\f\r]+" if dashed else r"[^ \t\v\f\r=:]+", line)
        if option is None:
            continue
        rest = line[option.end():].lstrip(" \t\v\f\r" if dashed else " \t\v\f\r=:")
        if rest.startswith('"'):
            value, index = "", 1
            while index < len(rest) and rest[index] != '"':
                if rest[index] == "\\" and index + 1 < len(rest):
                    index += 1
                    value += {"t": "\t", "n": "\n", "r": "\r", "v": "\v"}.get(rest[index], rest[index])
                else:
                    value += rest[index]
                index += 1
            yield option[0], value
        else:
            yield option[0], re.split(r"[ \t\v\f\r]", rest, maxsplit=1)[0] or None


def _url_scheme(text: str, nt: bool) -> str | None:
    """The scheme curl reads a URL by, lowercased: letters, digits, `+`, `-` or `.` before `:/`. On Windows a drive
    letter is no scheme."""
    if nt and re.match(r"[A-Za-z]:[\\/]", text):
        return None
    match = re.match(r"([A-Za-z][A-Za-z0-9+.-]*):/", text)
    return match[1].lower() if match else None


def _file_url_paths(url: str, nt: bool, as_file: bool) -> list[str]:
    """The local paths a curl file: URL reads, both with `.` and `..` folded as curl folds them and as written: its
    host empty, localhost or 127.0.0.1, on Windows a drive or a UNC host too; its query and fragment dropped and
    `%XX` decoded. A URL without a scheme reads as one only when `as_file`, under --proto-default file. On Windows
    each path also stays as written, since Git Bash turns an argument such as /c/Users into C:/Users before curl
    reads it."""
    scheme = _url_scheme(url, nt)
    if scheme == "file":
        rest = url[5:]
    elif scheme is None and as_file:
        rest = "//" + url
    else:
        return []
    rest = re.split(r"[?#]", rest, maxsplit=1)[0]
    if rest.startswith("//"):
        after = rest[2:]
        if re.match(r"[A-Za-z][:|](?:[\\/]|$)", after):
            if not nt:
                return []
            rest = after
        elif host := re.match(r"(?:localhost|127\.0\.0\.1)(?=/)", after, re.IGNORECASE):
            rest = after[host.end():]
        elif after.startswith("/"):
            rest = after
        elif nt and re.match(r'[^\\/:*?"<>|]+/', after):
            rest = "//" + after  # A UNC path.
        else:
            return []
    if nt:
        rest = re.sub(r"^/?([A-Za-z])[:|](?=[\\/]|$)", r"\1:", rest)
    elif re.match(r"/?[A-Za-z][:|](?:[\\/]|$)", rest):
        return []  # curl takes a drive letter only on Windows.
    found = []
    for form in dict.fromkeys((rest, _dedotted(rest))):
        text = unquote(form, errors="surrogateescape")
        if text and "\0" not in text:
            found += [text, text.replace("/", "\\")] if nt else [text]
    return found


def _dedotted(path: str) -> str:
    """A URL path without `.` and `..` segments, as curl folds them before the system reads the path."""
    kept: list[str] = []
    for segment in path.split("/"):
        if segment == "..":
            if len(kept) > 1 or (kept and kept[0]):
                kept.pop()
        elif segment != ".":
            kept.append(segment)
    return "/".join(kept) or ("/" if path.startswith("/") else "")


def _curl_globs(text: str) -> list[str] | None:
    """The texts curl's globbing makes of a URL or upload: `{a,b}` sets and `[1-9]`, `[01-10]` or `[a-z]` ranges
    with an optional `:step`, a backslash escaping a brace or bracket, and an IPv6 literal or `[]` left alone. None
    past GLOB_LIMIT; a glob curl rejects stays as written."""
    parts: list[tuple[int, Callable[[int], str]]] = []
    literal, index = "", 0
    while index < len(text):
        char = text[index]
        if char == "\\" and text[index + 1:index + 2] in ("{", "}", "[", "]"):
            literal += text[index + 1]
            index += 2
        elif char == "[" and (skip := _IPV6.match(text, index)):
            literal += skip[0]
            index = skip.end()
        elif char in "{[":
            found = _glob_set(text, index) if char == "{" else _glob_range(text, index)
            if found is None:
                return [text]
            count, show, index = found
            parts += [(1, lambda _, text=literal: text), (count, show)]
            literal = ""
        elif char in "}]":
            return [text]
        else:
            literal += char
            index += 1
    parts.append((1, lambda _, text=literal: text))
    total = 1
    for count, _ in parts:
        total *= count
        if total > GLOB_LIMIT:
            return None
    return ["".join(show(place) for (_, show), place in zip(parts, places))
            for places in product(*(range(count) for count, _ in parts))]


def _glob_set(text: str, index: int) -> tuple[int, Callable[[int], str], int] | None:
    """A `{a,b}` set from its brace: how many items, the item at each place and where it ends. curl rejects `{}`
    and a brace or bracket inside one."""
    items, item, index = [], "", index + 1
    if text.startswith("}", index):
        return None
    while index < len(text):
        char = text[index]
        index += 1
        if char in "{[]":
            return None
        if char in ",}":
            items.append(item)
            item = ""
            if char == "}":
                return len(items), lambda place: items[place], index
        elif char == "\\" and index < len(text):
            item += text[index]
            index += 1
        else:
            item += char
    return None


def _glob_range(text: str, index: int) -> tuple[int, Callable[[int], str], int] | None:
    """A `[a-z]` or `[1-10]` range from its bracket, with an optional `:step` and the zero padding of a first number
    written with leading zeros: how many items, the item at each place and where it ends."""
    match = _RANGE.match(text, index)
    if match is None:
        return None
    letter, last_letter, first, last, step = match.groups()
    low, high = (ord(letter), ord(last_letter)) if letter else (int(first), int(last))
    by = int(step) if step is not None else 1
    if not by or (low == high and by != 1) or (low != high and (low > high or by > high - low)) or (
            letter and high - low > 25):
        return None
    numbers = range(low, high + 1, by)
    if letter:
        return len(numbers), lambda place: chr(numbers[place]), match.end()
    pad = len(first) if first.startswith("0") else 0
    return len(numbers), lambda place: str(numbers[place]).zfill(pad), match.end()


def _curl_variables(context: _Context) -> tuple[str, ...]:
    return (*_CURL_VARIABLES, *(("USERPROFILE", "APPDATA") if context.nt else ()))


def _curlrc_paths(context: _Context) -> list[str]:
    """The default config files curl may read: .curlrc in $CURL_HOME, $XDG_CONFIG_HOME and the home folder, and
    curlrc in a .config folder there; on Windows also _curlrc, in %APPDATA% and beside curl.exe."""
    env, join = context.env, context.path.join
    folders = [*(env.get(name) for name in _curl_variables(context)), context.home]
    if context.nt and (profile := env.get("USERPROFILE")):
        folders += [join(profile, "Application Data"), *_program_dirs(context, "curl")]
    names = (".curlrc", "_curlrc") if context.nt else (".curlrc",)
    found = [join(folder, name) for folder in folders if folder for name in names]
    for folder in (env.get("XDG_CONFIG_HOME"), *(join(home, ".config") for home in (
            env.get("CURL_HOME"), env.get("HOME"), context.home) if home)):
        found += [join(folder, "curlrc"), join(folder, ".curlrc")] if folder else []
    return _local_paths(context, found)


def _wgetrc_paths(context: _Context) -> list[str]:
    """The default config files wget may read: $WGETRC, .wgetrc in the home folder, the system wgetrc, and on
    Windows wget.ini or .wgetrc beside wget.exe."""
    join = context.path.join
    found = [context.env.get("WGETRC"), context.home and join(context.home, ".wgetrc")]
    found += [] if context.nt else list(_SYSTEM_WGETRC)
    found += [join(folder, name) for folder in _program_dirs(context, "wget") for name in ("wget.ini", ".wgetrc")]
    return _local_paths(context, found)


def _local_paths(context: _Context, paths: Iterable[str | None]) -> list[str]:
    """Absolute paths, each once, without UNC paths, which would wait on the network."""
    resolved = (context.resolve(path, None) for path in paths if path)
    return [path for path in dict.fromkeys(resolved) if path and not context.remote(path)]


def _program_dirs(context: _Context, name: str) -> list[str]:
    """On Windows, the folders on PATH holding `name`.exe."""
    if not context.nt:
        return []
    folders = (context.env.get("PATH") or "").split(";")
    return [folder for folder in folders if folder and not context.remote(folder)
            and os.path.isfile(context.path.join(folder, f"{name}.exe"))]


def _config_text(path: str) -> str | None:
    """A regular file's text, or None when it doesn't exist or can't be read; past CONFIG_LIMIT bytes, a
    GuardError."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return None
        with open(path, "rb") as handle:
            data = handle.read(CONFIG_LIMIT + 1)
    except (OSError, ValueError):
        return None
    if len(data) > CONFIG_LIMIT:
        raise GuardError(f"{path!r} holds more than the {CONFIG_LIMIT} bytes the guard reads")
    return data.decode("utf-8", errors="surrogateescape")


def _client_config(context: _Context, shell: Shell, fetch: _Fetch, text: str, what: str) -> str | None:
    """The text of a file a network client reads options or URLs from, or None after a deny: when the guard can't
    place or read it, or another command in the call may write it first."""
    path = context.resolve(text, shell.cwd)
    body = _config_text(path) if path is not None and not context.remote(path) else None
    if path is None or body is None:
        fetch.opaque.append(f"it gives {shell.program} {what} {_quoted(text)}, which the guard can't read and which "
                            f"may make {shell.program} read secrets.")
        return None
    if _written(context, shell, [path], {context.path.basename(path).lower()}):
        fetch.opaque.append(f"it may change {_quoted(text)} before {shell.program} reads it, which may make "
                            f"{shell.program} read secrets.")
        return None
    return body


def _default_configs(context: _Context, shell: Shell, fetch: _Fetch, variables: tuple[str, ...],
                     paths: list[str], names: set[str]) -> list[str]:
    """The texts of the default config files a network client reads, or none after a deny: when the call sets a
    variable that moves them, or another command in it may write one first."""
    given = {name.upper() for name in shell.environment} if context.nt else shell.environment
    if moved := next((name for name in variables if name in given), None):
        fetch.opaque.append(f"it runs {shell.program} where the call sets {moved}, which moves the config files "
                            f"{shell.program} reads and may make it read secrets.")
        return []
    if _written(context, shell, paths, names):
        fetch.opaque.append(f"it may change a {shell.program} config file before {shell.program} reads it, which "
                            f"may make {shell.program} read secrets.")
        return []
    return [body for path in paths if (body := _config_text(path)) is not None]


def _written(context: _Context, client: Shell, paths: list[str], names: set[str]) -> bool:
    """Whether another command of the call's reading may write a config file a client reads: output redirected into
    one, or a command other than a plain reader with a word holding one's name, as a copy or an interpreter's code
    may; while the call names one, also a redirect or such a command with a word only the shell knows. `names` are
    lowercase file names."""
    named = any(name in text for text in _outside_messages(context) for name in names)
    keys = {context.key(path) for path in paths}
    for shell in context.commands:
        if shell is client or shell.reading != client.reading:
            continue
        for operator, values in shell.redirects:
            for target in context.targets(values, shell.cwd) if _WRITES.fullmatch(operator) else []:
                if (target.path is None and named) or (target.path and context.key(target.path) in keys):
                    return True
        if _acts(shell) and not _tamper_safe(context, shell) and any(
                (word is None and named) or (word and any(name in word for name in names))
                for word in _words(shell)):
            return True
    return False


def _wget(context: _Context, shell: Shell, fetch: _Fetch) -> None:
    """wget's local reads: the files its options name, what `-e` and its config files run, and its default config
    files unless --no-config. A long option cut to a prefix reads as each option it may stand for. wget takes no
    file: URLs."""
    words, configs, defaults = shell.argv, [], True
    index, options = 1, True
    while index < len(words):
        values, text = words[index], shell.text(index)
        head = shell.heads[index] if index < len(shell.heads) else None
        index += 1
        given: tuple[list[Value] | None, str | None] | None = None
        names: list[str] = []
        if not options or (text is not None and not text.startswith("-")) or text == "-":
            continue
        if text == "--":
            options = False
        elif text is None:
            if (any(value.feed is None and value.text.startswith("-") for value in values) if values is not None
                    else not _wget_known(head)):
                fetch.opaque.append("it gives wget an argument only the shell knows, which may be an option reading "
                                    "a file holding secrets.")
        elif text.startswith("--"):
            name, equals, value = text[2:].partition("=")
            defaults &= name != "no-config"
            names = [name] if name in _WGET_READS else [
                option for option in sorted(_WGET_READS) if name and option.startswith(name)]
            if names and equals:
                given = ([Value(value)], value)
            elif names and index < len(words):
                given = (words[index], shell.heads[index] if index < len(shell.heads) else None)
                index += 1
        else:
            for position, letter in enumerate(text[1:], 2):
                if (name := _WGET_SHORT.get(letter)) is None:
                    continue
                names = [name] if name else []
                if rest := text[position:]:
                    given = ([Value(rest)], rest)
                elif index < len(words):
                    given = (words[index], shell.heads[index] if index < len(shell.heads) else None)
                    index += 1
                break
        for name in names:
            if given is not None:
                configs += _wget_option(context, fetch, name, given[0])
    if defaults:
        for body in _default_configs(context, shell, fetch, ("WGETRC", "HOME"), _wgetrc_paths(context),
                                     {".wgetrc", "wgetrc", "wget.ini"}):
            fetch.files.extend([Value(path)] for path in _wgetrc_reads(context, body))
    for text in configs:
        if (body := _client_config(context, shell, fetch, text, "the config file")) is not None:
            fetch.files.extend([Value(path)] for path in _wgetrc_reads(context, body))


def _wget_option(context: _Context, fetch: _Fetch, name: str, values: list[Value] | None) -> list[str]:
    """What one wget option reads; the config files it names, to read once all are known."""
    if values is None:
        fetch.opaque.append(f"it gives wget --{name} a value only the shell knows, which may name a file holding "
                            "secrets.")
        return []
    configs = []
    for value in values:
        if value.feed is not None:
            if value.feed.program == "find" and name != "execute":
                fetch.files.append([value])
            else:
                fetch.opaque.append(f"it gives wget --{name} values another command hands on, which may name a "
                                    "file holding secrets.")
        elif name == "execute":
            fetch.files.extend([Value(path)] for path in _wgetrc_reads(context, value.text))
        elif value.text != "-":  # Standard input: URLs, which wget reads no file by.
            fetch.files.append([value])
            configs += [value.text] if name == "config" else []
    return configs


def _wget_known(head: str | None) -> bool:
    """Whether the known start of a word only the shell knows shows wget reads no file by it: a URL, or a value
    given to an option reading none."""
    if not head:
        return False
    if not head.startswith("-"):
        return True
    if head.startswith("--"):
        name, equals, _ = head[2:].partition("=")
        return bool(equals and name) and not any(option.startswith(name) for option in _WGET_READS)
    return len(head) > 1 and _WGET_SHORT.get(head[1]) == ""


def _wgetrc_reads(context: _Context, text: str) -> list[str]:
    """The files a wgetrc, or one `-e` command, reads: input, post_file, body_file, load_cookies and
    input_metalink, named without regard to case, `-` or `_`."""
    found = []
    for line in text.split("\n"):
        match = re.fullmatch(r"[ \t]*([\w-]+)[ \t]*=[ \t]*(.*?)[ \t\r]*", line)
        if match and match[2] and re.sub("[-_]", "", match[1].lower()) in _WGETRC_READS:
            found.append(context.expand_home(match[2]))
    return found


def _web_cmdlet(context: _Context, shell: Shell, fetch: _Fetch, *, alias: bool) -> None:
    """What PowerShell's web cmdlets send from the disk: the -InFile, the files a -Form names, and on Windows, where
    Windows PowerShell reads file: URIs and rooted paths, the -Uri. Called by a curl or wget alias, arguments the
    cmdlet doesn't take make it fail."""
    named, positional = _pwsh_arguments(context, shell, _WEB, _WEB_VALUES)
    if alias and any(name not in _WEB for name in named):
        return
    for values in named.get("infile", []):
        if values is None:
            fetch.opaque.append("it gives a web cmdlet an -InFile only the shell knows, which may name a file "
                                "holding secrets.")
        else:
            fetch.files.append(values)
    if "form" in named:
        fetch.files.append(None)  # A form's files show only by name: see `_named_secret`.
    for values in [*named.get("uri", []), *positional] if context.nt else []:
        if values is None or any(value.feed is not None for value in values):
            fetch.opaque.append("it gives a web cmdlet a URI only the shell knows, which may be a file holding "
                                "secrets.")
        elif paths := [path for value in values for path in _uri_paths(value.text)]:
            fetch.files.append([Value(path) for path in paths])


def _uri_paths(text: str) -> list[str]:
    """The local paths Windows PowerShell's web cmdlets read for a URI: a file: URI's, or a path from a drive or a
    UNC share, which they take as one."""
    if re.match(r"file:[A-Za-z][:|]", text, re.IGNORECASE):
        text = "file:///" + text[5:]
    if re.match(r"file:", text, re.IGNORECASE):
        return _file_url_paths(text, True, False)
    return [text] if re.match(r"[A-Za-z]:[\\/]|[\\/]{2}", text) else []


def _search_globs(shell: Shell) -> Iterator[str]:
    """The globs a search command picks files by: rg -g, --glob and --iglob, grep --include."""
    if shell.program in _PATTERN_READERS:
        short, long = _PATTERN_READERS[shell.program]
        for option, values in option_pairs(shell.argv, short=short, long=frozenset(long), start=1):
            if option in _SEARCH_GLOBS:  # Only a program's value-taking options come with values.
                yield from (value.text for value in values or [] if value.feed is None)


def _find_patterns(shell: Shell) -> Iterator[str]:
    """The name and path patterns a `find` picks files by."""
    for index in range(1, len(shell.argv) - 1):
        if shell.text(index) in _FIND_NAMES and (text := shell.text(index + 1)) is not None:
            yield text


def _glob_finding(context: _Context, rule: str, pattern: str) -> Finding | None:
    """A search limited to files a glob picks: denied when the glob picks secret names and no ordinary ones."""
    if pattern.startswith("!") or not _names_secrets(pattern) or any(
            fnmatch.fnmatchcase(pattern, entry) for entry in context.config.allow(rule)):
        return None
    return context.allows(rule, f"it searches files matching {_quoted(pattern)}, which may hold secrets.", pattern)


def _git_read_paths(call: _GitCall) -> Iterator[str]:
    pairs = list(option_pairs(call.args, short="ef" if call.command == "grep" else ""))
    texts = [values[0].text for option, values in pairs if option is None and values and len(values) == 1]
    if call.command == "grep" and not any(option in ("-e", "-f") for option, _ in pairs):
        texts = texts[1:]  # The pattern.
    for text in texts:
        yield text.rsplit(":", 1)[-1] if ":" in text and not re.match(r"[A-Za-z]:[\\/]", text) else text


def _secret_rule(context: _Context) -> Iterator[Finding]:
    rule = RULES[3]
    reads: list[str] = []
    unplaced: list[str] = []  # Paths in a folder the guard cannot resolve.
    unknown = False  # A read of a value only the shell knows.
    opaque: list[str] = []  # Why a network client may read a file the guard can't tell.
    patterns: list[str] = []
    if context.tool == "Read" and isinstance(path := context.data.get("file_path"), str):
        reads.append(context.resolve(path, context.cwd) or path)
    elif context.tool == "Grep":
        if isinstance(path := context.data.get("path"), str) and path:
            reads.append(context.resolve(path, context.cwd) or path)
        if isinstance(pattern := context.data.get("glob"), str):
            patterns.append(pattern)
    elif context.shell_call:
        for shell in context.commands:
            arguments = [values for operator, values in shell.redirects if operator in ("<", "<>")]
            if not shell.wrapper:
                arguments.extend(_reader_values(context, shell))
                patterns.extend(_search_globs(shell))
                fetch = _fetches(context, shell)
                arguments.extend(fetch.files)
                opaque.extend(fetch.opaque)
            for values in arguments:
                for value in values or []:
                    if value.feed is not None and value.feed.program == "find":
                        patterns.extend(_find_patterns(value.feed))  # What find -exec or xargs reads.
                    elif value.feed is not None:
                        unknown = True  # Items a cmdlet hands on, which only words naming them may show.
                for target in context.targets(values, shell.cwd):
                    if target.path is not None:
                        reads.append(target.path)
                    elif target.unplaced:
                        unplaced.append(target.shown)
                    else:
                        unknown = True
            call = context.git_call(shell)
            if call and call.command in _GIT_READERS:
                for path in _git_read_paths(call):
                    if call.cwd is None and context.absolute(path, None) is None:
                        unplaced.append(path)
                    else:
                        reads.append(context.resolve(path, call.cwd) or path)
    for pattern in dict.fromkeys(patterns):
        if finding := _glob_finding(context, rule, pattern):
            yield finding
    for path in dict.fromkeys(reads):
        if _secret(context, path) and not context.allowed(rule, path):
            yield context.allows(rule, f"it reads {_quoted(path)}, which may hold secrets.", path)
    for text in dict.fromkeys(unplaced):  # Any folder may be a credential folder, such as ~/.aws.
        yield Finding(rule, f"it reads {_quoted(text)} in a folder the guard cannot resolve, which may hold secrets.",
                      context.how_user(rule))
    for text in dict.fromkeys(opaque):
        yield Finding(rule, text, context.how_user(rule))
    if unknown and (named := next(filter(None, map(_named_secret, _outside_messages(context))), None)):
        yield Finding(rule, f"it reads a value only the shell knows, and the command names {_quoted(named)}, which "
                            "may hold secrets.", context.how_user(rule))


def _named_secret(text: str) -> str | None:
    """A word of the command naming a secret file: by name, or as a credential file or folder below any home."""
    for word in re.split(r"[\s'\"`;|&()<>=,{}$]+", text):
        names = [name for name in re.split(r"[\\/]", word) if name not in ("", ".", "~")]
        if names and (_SECRET_NAME.fullmatch(names[-1]) or any(
                _secret_location("/".join(names[index:]).lower()) for index in range(len(names)))):
            return word
    return None


def _names_secrets(pattern: str) -> bool:
    """A search glob with a brace alternative that matches secret file names and no ordinary ones."""
    samples = (".env", ".env.local", "prod.env", "id_rsa", "id_ed25519", "server.pem", "server.key", ".netrc")
    ordinary = ("main.py", "README.md", "index.ts", "settings.json")
    for option in braces(pattern):
        last = option.replace("\\", "/").rsplit("/", 1)[-1]
        if (any(fnmatch.fnmatch(sample, last) for sample in samples)
                and not any(fnmatch.fnmatch(sample, last) for sample in ordinary)):
            return True
    return False


# Rule binary-commit.

_MEDIA = re.compile(r".+\.(?:png|jpe?g|gif|webp|bmp|tiff?|heic|heif|avif|mov|mp4|m4v|webm|mkv|avi)", re.IGNORECASE)
_COMMIT_VALUES = frozenset({"--message", "--file", "--reuse-message", "--reedit-message", "--fixup", "--squash",
                            "--author", "--date", "--template", "--cleanup", "--trailer", "--pathspec-from-file"})
_COMMIT_NAMES = _negatable(*_COMMIT_VALUES, "--all", "--include", "--only", "--dry-run", "--patch", "--interactive",
                           "--amend", "--edit", "--signoff", "--verify", "--allow-empty", "--allow-empty-message",
                           "--reset-author", "--short", "--branch", "--porcelain", "--long", "--null",
                           "--untracked-files", "--verbose", "--quiet", "--status", "--gpg-sign", "--post-rewrite",
                           "--pathspec-file-nul")
_COMMIT_ALIASES = {"-a": "--all", "-i": "--include", "-o": "--only", "-p": "--patch"}
_ADD_NAMES = _negatable("--all", "--update", "--force", "--dry-run", "--chmod", "--pathspec-from-file",
                        "--pathspec-file-nul", "--intent-to-add", "--refresh", "--ignore-errors", "--ignore-missing",
                        "--ignore-removal", "--renormalize", "--sparse", "--verbose", "--patch", "--interactive",
                        "--edit", "--warn-embedded-repo")
_ADD_ALIASES = {"-n": "--dry-run", "-v": "--verbose", "-i": "--interactive", "-p": "--patch", "-e": "--edit",
                "-f": "--force", "-u": "--update", "-N": "--intent-to-add", "-A": "--all",
                "--ignore-removal": "--no-all"}
_DIFF = ("--no-relative", "--no-ext-diff", "--no-textconv")  # Paths from the top; no program the config names.
_SNIFF = 8000  # The bytes Git reads to tell binary content when no attribute decides: a NUL among them.


def _commit_pairs(call: _GitCall) -> list[tuple[str | None, list[Value] | None]]:
    """A `git commit`'s arguments; -u and -S take only an attached value."""
    return list(option_pairs(call.args, short="mFCct", optional="uS", long=_COMMIT_VALUES, names=_COMMIT_NAMES))


def _sniffed(path: str) -> tuple[int, bool]:
    """A work-tree file's size and whether Git would call it binary: a NUL byte in its first _SNIFF bytes."""
    info = os.stat(path)
    with open(path, "rb") as handle:
        return info.st_size, b"\0" in handle.read(_SNIFF)


def _index_of(context: _Context, call: _GitCall) -> tuple[str, ...] | None:
    """The work tree, repository and index a Git command uses, after -C, --git-dir, --work-tree and the
    environment; None outside Git, where the command fails on its own."""
    query = ("rev-parse", "--show-toplevel", "--absolute-git-dir", "--git-path", "index")
    result = context.git(call, *query)
    if result.returncode and b"not a git repository" in result.stderr:
        return None
    lines = _git_lines(context.git_text(call, *query))
    found = tuple(context.key(path) for line in lines if (path := context.resolve(line, call.cwd, follow=True)))
    if len(lines) != 3 or len(found) != 3:
        raise GuardError("Git did not name the work tree, repository and index a command uses")
    return found


def _staged(context: _Context, call: _GitCall, spec: list[str]) -> dict[str, tuple[bool, int, bool]]:
    """What the index stores anew against HEAD among the paths `spec` matches: (new, size, binary) per path. Git
    reads each size by object ID, which no file name can split, and each object as stored, which the commit keeps
    whatever `git replace` shows for it; a size it cannot read is a GuardError. An object at or above `max_bytes` is
    binary by its content alone, which no attribute changes, and a smaller one never counts as binary."""
    call = replace(call, modes=(*call.modes, "--no-replace-objects"))
    entries = _git_paths(context.git_text(call, "diff", *_DIFF, "--cached", "--raw", "-z", "--no-abbrev",
                                          "--find-renames=100%", *spec))
    staged: list[tuple[str, str, str]] = []  # (status, path, object ID)
    index = 0
    while index < len(entries):
        fields = entries[index].split(" ")  # ":old-mode new-mode old-ID new-ID status", then its path or paths.
        if len(fields) != 5:
            raise GuardError("Git listed staged changes in a form the guard does not read")
        if fields[4][0] in "RC":
            index += 3  # An exact rename stores nothing new.
            continue
        if fields[4] not in ("D", "U") and fields[1] != "160000":  # A submodule's entry names a commit, not a file.
            staged.append((fields[4], entries[index + 1], fields[3]))
        index += 2
    if not staged:
        return {}
    names = "".join(f"{name}\n" for *_, name in staged)
    listed = context.git_text(call, "cat-file", "--batch-check", data=names.encode())
    sizes = {found[1]: int(found[2]) for line in _git_lines(listed)
             if (found := re.fullmatch(r"([0-9a-f]+) blob (\d+)", line))}
    if unread := next((path for _, path, name in staged if name not in sizes), None):
        raise GuardError(f"Git could not read the size of {_quoted(unread)}")
    limit = context.config.max_bytes()
    binary = {path for _, path, name in staged
              if sizes[name] >= limit and b"\0" in context.git_head(call, name, sizes[name])}
    return {path: (code == "A", sizes[name], path in binary) for code, path, name in staged}


def _changed(context: _Context, call: _GitCall, spec: list[str], *, deleted: bool = True) -> list[str]:
    """Tracked paths `spec` matches whose work-tree content differs from what is staged, relative to the top; those
    deleted from the work tree only when `deleted`."""
    return _git_paths(context.git_text(call, "diff", *_DIFF, "--name-only", "-z", "--no-renames",
                                       *([] if deleted else ["--diff-filter=d"]), *spec))


def _others(*, ignored: bool) -> list[str]:
    """The `git ls-files` options that list untracked files, ignored ones too when `ignored`."""
    return ["--others", *([] if ignored else ["--exclude-standard"])]


def _untracked(context: _Context, call: _GitCall, spec: list[str], *, ignored: bool) -> list[str]:
    """Untracked files `spec` matches, relative to the top; ignored ones too when `ignored`."""
    return _git_paths(context.git_text(call, "ls-files", "-z", "--full-name", *_others(ignored=ignored), *spec))


def _whole(call: _GitCall, spec: list[str]) -> tuple[_GitCall, list[str]]:
    """The call and pathspec that list what `spec` matches, or the whole tree where it names nothing, as Git reads an
    add or interactive pick that names no path from any folder: `:/`, which Git reads as magic only without
    --literal-pathspecs, so with no pathspec option."""
    return (call, spec) if spec else (replace(call, modes=()), ["--", ":/"])


def _unstaged_paths(context: _Context, call: _GitCall, index: tuple[str, ...], *, added: bool) -> list[str] | None:
    """Paths a successful index removal clears of new content. Let Git match its pathspecs from the original
    directory and index. With partial, interactive or unfamiliar options, keep every candidate."""
    if call.command == "rm":
        pairs = list(option_pairs(call.args, long=frozenset({"--pathspec-from-file"}), names=_GIT_RM_NAMES))
        options = _settled(pairs, _GIT_RM_ALIASES)
        if "--cached" not in options or options.keys() - {"--cached", "-r", "-f", "--force", "-q", "--quiet"}:
            return None
        paths = [_single(values) for option, values in pairs if option is None]
    else:
        options, words, after = _split(call)
        if call.command == "restore":
            if options.keys() != {"--staged"}:
                return None
        elif options or not (words[:1] == ["HEAD"] or not words and after):
            return None  # Only a reset of the named paths to HEAD.
        paths = (words if call.command == "restore" else words[1:]) + after
    if not paths or any(path is None or path.startswith(":") for path in paths):
        return None
    if _index_of(context, call) != index:
        return None
    # A sparse checkout can omit paths even when other paths in the command are unstaged.
    sparse = context.git(call, "config", "--bool", "--get", "core.sparseCheckout")
    if sparse.returncode != 1 and not (sparse.returncode == 0 and sparse.stdout.strip() == b"false"):
        return None
    # An earlier add may stage a file that is still untracked when the hook runs.
    listed = ["--cached", *(["--others"] if added else [])]
    entries = _git_paths(context.git_text(call, "ls-files", "-t", "-z", "--full-name", *listed, "--", *paths))
    return [entry[2:] for entry in entries if entry.startswith(("H ", "? "))]


def _commit_candidates(context: _Context, call: _GitCall, top: str, adds: list[tuple[_GitCall, bool]],
                       unstages: list[_GitCall]) -> dict[str, tuple[bool, int, bool]]:
    """Each path a `git commit` would record, relative to `top`: (new, size, binary). It records what is staged: with
    -a after every tracked change, with --include after the tracked changes its pathspecs match, and with --patch or
    --interactive after what it picks among the changes they match. Naming paths otherwise, or with --only, it records
    HEAD with what the work tree holds for the paths its pathspecs match among those the index lists by then, an
    earlier `git add` into the same index included. Where a pick, or an add that may not run, chooses between what is
    staged and what the work tree holds, either may count."""
    pairs = _commit_pairs(call)
    options = _settled(pairs, _COMMIT_ALIASES)
    if "--pathspec-from-file" in options:
        raise GuardError("--pathspec-from-file names paths the guard does not read")
    pathspecs: list[str] = []
    for option, values in pairs:
        if option is None:
            if (text := _single(values)) is None:
                raise GuardError("a pathspec is a value only the shell knows")
            pathspecs.append(text)
    every, include = "--all" in options, "--include" in options
    picks = bool(options.keys() & {"--patch", "--interactive"})
    partial = bool(pathspecs or "--only" in options) and not (every or include or picks)
    if partial and not pathspecs:
        return {}  # --only naming no path records what HEAD holds, where Git runs it at all.
    spec = ["--", *pathspecs] if pathspecs and not every else []
    found = _staged(context, call, spec if partial else [])
    worktree: dict[str, bool] = {}  # path -> new, for what the work tree holds in place of what is staged
    maybe: dict[str, bool] = {}  # The same, for what the work tree holds beside what is staged.
    if every or (pathspecs and not picks):
        worktree.update(dict.fromkeys(_changed(context, call, spec), False))
    if picks:  # It may take any change, and with --interactive a new file too.
        maybe.update(dict.fromkeys(_changed(context, call, spec), False))
        maybe.update(dict.fromkeys(_untracked(context, *_whole(call, spec), ignored=False), True))
    if (index := _index_of(context, call)) is None:
        raise GuardError("Git finds no work tree for the commit")
    news: list[tuple[str, dict[str, bool]]] = []  # Untracked files an earlier add stages, and where they count.
    intents: list[str] = []  # New paths `git add -N` records with no content.
    forced = False  # Whether an earlier add may stage an ignored file.
    for add, sure in adds:
        if (staging := _index_of(context, add)) is None or staging[-1] != index[-1]:
            continue  # It fails, or stages into another index, so what this commit records stays as it is.
        if staging != index:
            raise GuardError("an earlier git add stages another work tree's files into this index")
        pairs = list(option_pairs(add.args, long=frozenset({"--chmod", "--pathspec-from-file"}), names=_ADD_NAMES))
        options = _settled(pairs, _ADD_ALIASES)
        operands = [values for option, values in pairs if option is None]
        paths = [text for values in operands if (text := _single(values)) is not None]
        if "--pathspec-from-file" in options or len(paths) != len(operands):
            raise GuardError("an earlier git add names paths the guard cannot resolve")
        # Git runs -i and -p, and then -e, before it reads the other options, so naming no path they pick from the
        # whole tree: -i among the tracked changes and the untracked files, -p and -e among the tracked changes.
        picking = bool(options.keys() & {"--interactive", "--patch"})
        if picking or "--edit" in options:
            if picking and "--dry-run" in options:
                continue  # Git refuses a dry run of an interactive add; -e ignores --dry-run.
        elif options.keys() & {"--dry-run", "--refresh", "--ignore-missing"} or options.keys() >= {
                "--all", "--update"} or not (paths or options.keys() & {"--all", "--update"}):
            continue  # Nothing staged: a dry run, `--refresh`, which updates only the index's file stats, or
            # `--ignore-missing` without --dry-run and -A with -u, which Git refuses.
        add, add_spec = _whole(add, ["--", *paths] if paths else [])
        forced = forced or "--force" in options
        tracked = "--interactive" not in options if picking or "--edit" in options else bool(
            options.keys() & {"--update", "--renormalize"})  # It stages tracked files only.
        untracked = [] if tracked else _untracked(context, add, add_spec, ignored="--force" in options)
        if tracked and intents:  # The files it takes include the new ones an earlier `git add -N` records.
            untracked = [path for path in _untracked(context, add, add_spec, ignored=True) if path in intents]
        if "--intent-to-add" in options and not (picking or "--edit" in options):
            intents.extend(untracked)
            continue
        # A path that matches nothing stops the add before it stages anything, and so does a file --renormalize
        # finds deleted, while a commit after `;` or `||` still runs.
        listed = ["--cached", *([] if tracked else _others(ignored="--force" in options))]
        stops = bool(paths) and bool(context.git(add, "ls-files", "--error-unmatch", *listed, *add_spec).returncode)
        definite = sure and not stops and not options.keys() & {"--patch", "--interactive", "--edit", "--renormalize"}
        found_by = worktree if definite else maybe
        if not partial:  # A partial commit reads the tracked paths it names itself.
            # It stages a deletion with -u or -A, and naming paths unless --no-all or --ignore-removal comes last.
            deleted = bool(options.keys() & {"--update", "--all"}) or ("--all", False) not in (
                _resolved(option, _ADD_ALIASES) for option, _ in pairs if option is not None)
            found_by.update(dict.fromkeys(_changed(context, add, add_spec, deleted=deleted), False))
        news.extend((path, found_by) for path in untracked)
    # A file staged only now counts where the commit's pathspecs match it: in a partial commit, and as an
    # intent-to-add entry, which only -a, a pathspec or a pick records.
    matched = set(_untracked(context, call, spec, ignored=forced)) if spec and (intents or (partial and news)) else None
    for path, found_by in news:
        if not partial or matched is None or path in matched:
            found_by[path] = True
    if every or pathspecs or picks:
        (maybe if picks else worktree).update(
            {path: True for path in intents if (matched is None or path in matched) and path not in worktree})
    for path in {**maybe, **worktree}:
        absolute = context.path.join(top, *path.split("/"))
        if not os.path.isfile(absolute):
            if path in worktree:
                found.pop(path, None)  # Git surely stages what stands there instead: no file, or a link or folder.
            continue
        size, is_binary = _sniffed(absolute)
        was = found.get(path)
        new = worktree.get(path, maybe.get(path)) or bool(was and was[0])
        found[path] = (new, size, is_binary) if path in worktree or was is None else (
            new, max(size, was[1]), is_binary or was[2])
    if found and not (every or include or partial or picks):
        for unstage in unstages:  # Newest first, up to a command whose effect on this index is uncertain.
            paths = _unstaged_paths(context, unstage, index, added=bool(news))
            if paths is None:
                break
            for path in paths:
                found.pop(path, None)
    return found


_INDEX_MARKS = frozenset({"--assume-unchanged", "--no-assume-unchanged", "--skip-worktree", "--no-skip-worktree",
                          "--fsmonitor-valid", "--no-fsmonitor-valid", "--force-remove"})  # update-index: no content.
_INDEX_QUIET = frozenset({"--refresh", "--really-refresh", "-q", "--ignore-missing", "--unmerged",
                          "--ignore-submodules", "--split-index", "--no-split-index", "--untracked-cache",
                          "--no-untracked-cache", "--test-untracked-cache", "--force-untracked-cache", "--fsmonitor",
                          "--no-fsmonitor", "--verbose"})  # update-index options that stage no content.


_APPLY_STAGING = ("--cached", "--index", "--3way", "--intent-to-add")  # git apply options that write the index.
_RESOLVERS = frozenset({"merge", "pull", "cherry-pick", "revert", "rebase", "am", "merge-index", "merge-one-file",
                        "mergetool", "rerere"})  # They may stop, or finish, with a result staged and no commit.
_STAGERS = frozenset({"apply", "update-index", "read-tree", "stash", "checkout", "reset", "restore", *_RESOLVERS})


def _stages_unread(context: _Context, call: _GitCall) -> bool:
    """Whether a Git command may stage content the guard doesn't read: a patch applied to the index, update-index
    writing entries, read-tree, content checkout, reset or restore copy in from a tree other than HEAD's, a stash
    applied, and a merge, pull, pick, revert, rebase, am or conflict resolver, but for --abort and --quit. What
    stages nothing new, such as `git rm --cached`, `git mv`, unstaging, a switch or a patch applied to the work tree
    alone, passes. A value only the shell knows that decides it is a GuardError."""
    command, texts = call.command or "", call.texts()
    if command in _RESOLVERS:
        return texts[:1] not in (["--abort"], ["--quit"])
    if command == "apply":
        longs = [text.partition("=")[0] for text in texts if text and text.startswith("--") and len(text) > 2]
        shorts = {char for text in texts if text and text[:1] == "-" and text[1:2] not in ("", "-")
                  for char in re.split("[pC]", text[1:], maxsplit=1)[0]}  # -p and -C take a value.
        if None in texts:
            raise GuardError("git apply takes a word only the shell knows")
        listing = bool({"--check", "--stat", "--numstat", "--summary"} & set(longs)) and not any(
            "--apply".startswith(name) for name in longs)  # It lists instead of applying, unless --apply.
        return not listing and bool(shorts & {"3", "N"} or any(
            option.startswith(name) for name in longs for option in _APPLY_STAGING))  # Long options may be cut.
    if command == "update-index":
        marking, words = False, iter(texts)
        for text in words:
            if text is None:
                raise GuardError("git update-index takes a word only the shell knows")
            if text == "--":
                return not marking and next(words, None) is not None
            if text in _INDEX_MARKS:
                marking = True  # The paths after it get a mark and keep their content.
            elif text == "--index-version":
                next(words, None)
            elif (not marking and not text.startswith("-")) or (text.startswith("-") and text not in _INDEX_QUIET):
                return True
        return False
    if command == "read-tree":
        return not {"-n", "--dry-run"} & set(texts)
    if command == "stash":
        return (texts[0] if texts else "push") in (None, "apply", "pop", "branch")
    if command not in ("checkout", "reset", "restore"):
        return False
    options, words, after = _split(call)
    if command == "checkout" and options.keys() & {"-b", "-B", "--orphan"}:
        return False  # A switch to a new branch, which keeps what is staged.
    if command == "restore":
        if None in words:
            raise GuardError("git restore takes a word only the shell knows, which may be --staged or --source")
        if "--staged" not in options:
            return False  # It writes the work tree alone.
        revision = _single(options["--source"]) if "--source" in options else "HEAD"
    elif after or len(words) > 1 or options.keys() & {"--pathspec-from-file", "--patch", "-p"}:
        revision = words[0] if words else "HEAD"
        if not after and words and _commit(context, call, words[0], "tree") is None:
            revision = "HEAD"  # Every word names a path, which Git reads from the index, or HEAD for reset.
    else:
        return False  # A switch, a reset of HEAD, or paths read from the index or HEAD.
    return _commit(context, call, revision, "tree") != _commit(context, call, "HEAD", "tree")


def _unread_before(context: _Context, call: _GitCall, before: list[_GitCall]) -> str | None:
    """Why a commit is denied when a Git command before it in the call may stage content the guard doesn't read
    into its index; None when none may."""
    index = _index_of(context, call) if any(earlier.command in _STAGERS for earlier in before) else None
    for earlier in before:
        if earlier.command not in _STAGERS:
            continue
        why = f"it commits after `git {earlier.command}`, which may stage content the guard doesn't read"
        try:
            if _index_of(context, earlier) == index and _stages_unread(context, earlier):
                return f"{why}."
        except GuardError as exc:
            return f"{why}: {_sentence(exc)}"
    return None


def _binary_rule(context: _Context) -> Iterator[Finding]:
    rule = RULES[4]
    if not context.shell_call:
        return
    adds: dict[str, list[tuple[_GitCall, bool]]] = {}  # Per reading of the call, the adds read so far.
    others: dict[str, list[_GitCall]] = {}  # Per reading, the other Git commands read so far.
    limit = context.config.max_bytes()
    removals: list[tuple[Shell, _GitCall]] = []  # Consecutive index removals, with only git status between them.
    for shell in context.commands:
        call = context.git_call(shell)
        if call is None or call.command not in ("rm", "reset", "restore", "status", "commit"):
            removals.clear()  # An intervening command could stage a file again.
        if call is None:
            continue
        if call.command in ("add", "stage"):
            adds.setdefault(shell.reading, []).append((call, shell.sure))
            continue
        if call.command != "commit":
            if call.command in ("rm", "reset", "restore"):
                removals.append((shell, call))
            others.setdefault(shell.reading, []).append(call)
            continue
        unstages = []
        for before, removal in reversed(removals):
            if before.reading != shell.reading or before.step not in shell.needs:
                break
            unstages.append(removal)
        removals.clear()
        if "--dry-run" in _settled(_commit_pairs(call)):
            continue
        try:
            if (top := _top(context, call)) is None:
                continue  # Outside Git the commit fails on its own.
            if why := _unread_before(context, call, others.get(shell.reading, [])):
                yield Finding(rule, why, context.how_user(rule))
                continue
            candidates = _commit_candidates(context, call, top, adds.get(shell.reading, []), unstages)
        except (GuardError, OSError) as exc:
            yield Finding(rule, f"Git could not list what it commits: {_sentence(exc)}", context.how_user(rule))
            continue
        for path, (new, size, is_binary) in sorted(candidates.items()):
            absolute = context.path.join(top, *path.split("/"))
            media = new and bool(_MEDIA.fullmatch(path.rsplit("/", 1)[-1]))
            if not (media or (is_binary and size >= limit)) or context.allowed(rule, absolute):
                continue
            entry = path if context.key(top) == context.key(context.target) else absolute
            what = "a new screenshot or media file" if media else (
                f"a {size / 2 ** 20:.1f} MiB binary at or above the {limit / 2 ** 20:.1f} MiB limit")
            yield context.allows(rule, f"it commits {_quoted(path)}, {what}.", entry)


# Rule guard-tamper.

_TAMPER_SAFE = frozenset({"cat", "bat", "batcat", "less", "more", "head", "tail", "strings", "od", "grep", "egrep",
                          "fgrep", "rg", "jq", "wc", "get-content", "gc", "type", "select-string", "sls", "findstr",
                          "echo", "printf", "ls", "dir", "stat", "test", "[", "file", "diff", "cmp", "cd", "chdir",
                          "pushd", "popd", "set-location", "sl", "push-location", "pop-location", "pwd",
                          "get-location", "true", "false", "write-output", "write-host", "test-path", "get-item",
                          "get-childitem", "gci", "realpath", "readlink", "basename", "dirname", "mkdir", "md",
                          "[[", "for", "select", "case", "esac", "read", "shift", ":", "sleep", "wait", "unset",
                          "where", "which", "get-command", "gcm"})
# Bash evaluates an array subscript, running any `$(…)` or backquote in it, where these take a name or number.
_SUBSCRIPTED = frozenset({"[[", "[", "test", "printf", "read", "unset", "wait", "shift"})
_TAMPER_GIT = frozenset({"status", "diff", "log", "show", "blame", "add", "commit"})
_WRITES = re.compile(r"&?>>?[|&!]?|<>")  # Redirections that write a file: >, >>, >|, >!, >&, &>, &>> and <>.
_REWRITERS = {  # Per command: short options taking a value, long ones taking a value, every other long option, and
    # the long name of each short option the guard reads.
    "stash": ("m", ("--message", "--pathspec-from-file"), (
        "--patch", "--staged", "--keep-index", "--include-untracked", "--all", "--quiet", "--pathspec-file-nul",
        "--index", "--only-untracked"), {"-u": "--include-untracked", "-a": "--all"}),
    "reset": ("", ("--pathspec-from-file",), (
        "--hard", "--soft", "--mixed", "--merge", "--keep", "--quiet", "--recurse-submodules", "--intent-to-add",
        "--pathspec-file-nul", "--refresh", "--patch"), {}),
    "checkout": ("bB", ("--orphan", "--conflict", "--pathspec-from-file"), (
        "--quiet", "--progress", "--force", "--ours", "--theirs", "--track", "--guess", "--detach",
        "--ignore-skip-worktree-bits", "--merge", "--patch", "--ignore-other-worktrees", "--overwrite-ignore",
        "--recurse-submodules", "--overlay", "--pathspec-file-nul"), {"-f": "--force", "-t": "--track"}),
    "switch": ("cC", ("--create", "--force-create", "--orphan", "--conflict"), (
        "--detach", "--guess", "--force", "--discard-changes", "--merge", "--quiet", "--progress", "--track",
        "--ignore-other-worktrees", "--recurse-submodules"), {"-f": "--force", "-t": "--track"}),
    "restore": ("s", ("--source", "--conflict", "--pathspec-from-file"), (
        "--patch", "--worktree", "--staged", "--quiet", "--progress", "--ours", "--theirs", "--merge",
        "--ignore-unmerged", "--ignore-skip-worktree-bits", "--recurse-submodules", "--overlay",
        "--pathspec-file-nul"), {"-s": "--source", "-S": "--staged", "-W": "--worktree"}),
    "clean": ("e", ("--exclude",), ("--dry-run", "--force", "--interactive", "--quiet"), {"-n": "--dry-run"}),
}
_STASH_READS = frozenset({"list", "show", "drop", "clear", "create", "store", "apply", "pop", "branch"})
_PLAIN_VARIABLES = re.compile(r"LC_\w+|LANG|LANGUAGE|TZ|TERM|COLUMNS|LINES|NO_COLOR|CLICOLOR(?:_FORCE)?|FORCE_COLOR"
                              r"|GREP_COLORS?", re.IGNORECASE)  # Set on a reader, they make it run no program.
_READER_PROGRAMS = {"rg": ("--pre",), "bat": ("--pager",), "batcat": ("--pager",), "less": ("+",)}  # Options that do.
_CLI_FLAGS = ("--pretty", "--full-output")  # The helper's CLI drops them wherever they stand.
_HOOKS_ACTION = r"\bhooks(?:\W+--(?:pretty|full-output))*\W+{}\b"
_INSTALL_VALUES = ("--host", "--target-dir", "--planning-dir")  # The hooks install options that take a value.
_PATHEXT = ".COM;.EXE;.BAT;.CMD;.VBS;.VBE;.JS;.JSE;.WSF;.WSH;.MSC"  # Windows' default.


@dataclass(frozen=True)
class _Guarded:
    """A host settings file whose hook keys the rule protects."""
    path: str
    toml: bool
    project: bool


def _tamper_safe(context: _Context, shell: Shell) -> bool:
    """A plain reader, or Git reading or staging in its own repository, without settings, options or variables that
    run a program or write a file: a variable such as PATH, PAGER or GIT_EXTERNAL_DIFF can make a reader run one, and
    a word holding `$(` can run in an array subscript bash evaluates."""
    if any(not _PLAIN_VARIABLES.fullmatch(name) for name in shell.environment):
        return False
    if not shell.argv:
        return True  # Redirections alone run nothing; the write check reads them.
    if shell.program in _SUBSCRIPTED and any(values is None or any("$(" in value.text or "`" in value.text
                                                                   for value in values) for values in shell.argv[1:]):
        return False
    texts = [shell.text(index) for index in range(1, len(shell.argv))]
    if shell.program == "find":  # A find that wraps runs its -exec and -ok commands as commands of their own.
        acts = ("-delete", "-fprint", "-fls") if shell.wrapper else ("-delete", "-exec", "-ok", "-fprint", "-fls")
        return not any(text and text.startswith(acts) for text in texts)
    if prefixes := _READER_PROGRAMS.get(shell.program or ""):
        return not any(text and text.startswith(prefixes) for text in texts)
    call = context.git_call(shell)
    if call is None:
        return shell.program in _TAMPER_SAFE
    moved = {"-c", "--config-env", "--git-dir", "--work-tree"} & set(call.options[::2])
    return (call.command in _TAMPER_GIT and not moved
            and not any(text and text.startswith(("--output", "--ext-diff")) for text in call.texts()))


def _hook_settings(text: str | None, toml: bool) -> dict[str, Any]:
    """The hook keys of a settings file: top-level keys and `[features]` keys naming hooks."""
    if text is None:
        return {}
    text = text.removeprefix("\ufeff")  # Hosts read a file with a byte order mark as one without.
    if toml:
        import tomllib
        document: Any = tomllib.loads(text)
    else:
        document = json.loads(text)
    if not isinstance(document, dict):
        raise ValueError("the file does not hold an object")
    found = {key: value for key, value in document.items() if "hook" in key.lower()}
    if isinstance(features := document.get("features"), dict):
        found["features"] = {key: value for key, value in features.items() if "hook" in key.lower()}
    return found


def _current(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except FileNotFoundError:
        return None


def _straight(text: str) -> str:
    return text.translate(str.maketrans("‘’“”", "''\"\""))


def _edited(text: str | None, edits: list[tuple[str, str, bool]]) -> str | None:
    """A file after Claude's string edits; the host rejects edits that do not apply, leaving it as it was."""
    original = text
    for old, new, every in edits:
        if old == "":
            if text is not None:
                return original
            text = new
            continue
        if text is None:
            return original
        if old not in text and (start := _straight(text).find(_straight(old))) >= 0:
            old = text[start:start + len(old)]  # The host matches curly quotes as straight ones, then edits as written.
        count = text.count(old)
        if count == 0 or (count > 1 and not every):
            return original
        text = text.replace(old, new) if every else text.replace(old, new, 1)
    return text


def _patch(patch: str) -> list[tuple[str, str, str | None, list]]:
    """Codex patch operations as (kind, path, move target, hunks); a hunk is (context, old, new, end of file)."""
    lines = [line.removesuffix("\r") for line in patch.strip().split("\n")]
    if not lines or lines[0].strip() != "*** Begin Patch" or lines[-1].strip() != "*** End Patch":
        raise ValueError("the patch lacks its Begin Patch and End Patch lines")
    operations: list[tuple[str, str, str | None, list]] = []
    for line in lines[1:-1]:
        if match := re.match(r"\*\*\* (Add|Delete|Update) File: (.+)", line):
            operations.append((match[1], match[2].strip(), None, []))
        elif match := re.match(r"\*\*\* Move to: (.+)", line):
            if not operations or operations[-1][0] != "Update":
                raise ValueError("Move to follows no Update File")
            kind, path, _, hunks = operations[-1]
            operations[-1] = (kind, path, match[1].strip(), hunks)
        elif not operations:
            raise ValueError(f"unexpected patch line {line!r}")
        elif operations[-1][0] == "Add":
            if not line.startswith("+"):
                raise ValueError(f"an added file's line does not start with +: {line!r}")
            operations[-1][3].append(line[1:])
        elif line.startswith("@@"):
            operations[-1][3].append([line[2:].strip(), [], [], False])
        elif line.strip() == "*** End of File" and operations[-1][3]:
            operations[-1][3][-1][3] = True
        elif line[:1] in (" ", "-", "+", "") and operations[-1][0] == "Update":
            if not operations[-1][3]:
                operations[-1][3].append(["", [], [], False])
            hunk = operations[-1][3][-1]
            body = line[1:]
            if line[:1] != "+":
                hunk[1].append(body)
            if line[:1] != "-":
                hunk[2].append(body)
        else:
            raise ValueError(f"unexpected patch line {line!r}")
    return operations


def _seek(lines: list[str], wanted: list[str], start: int, end: bool) -> int | None:
    """Where `wanted` starts, matched as Codex does: exactly, then ignoring trailing, then surrounding spaces."""
    for compare in (lambda a, b: a == b, lambda a, b: a.rstrip() == b.rstrip(), lambda a, b: a.strip() == b.strip()):
        if end and len(lines) >= len(wanted):
            index = len(lines) - len(wanted)
            if all(compare(lines[index + offset], line) for offset, line in enumerate(wanted)):
                return index
        for index in range(start, len(lines) - len(wanted) + 1):
            if all(compare(lines[index + offset], line) for offset, line in enumerate(wanted)):
                return index
    return None


def _updated(text: str, hunks: list) -> str:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    position, changes = 0, []
    for context, old, new, end in hunks:
        if context:
            found = _seek(lines, [context], position, False)
            if found is None:
                raise ValueError(f"the patch context {context!r} is not in the file")
            position = found + 1
        if not old:
            changes.append((len(lines), 0, new))
            continue
        found = _seek(lines, old, position, end)
        if found is None and old[-1] == "":
            old, new = old[:-1], new[:-1] if new and new[-1] == "" else new
            found = _seek(lines, old, position, end)
        if found is None:
            raise ValueError("a patch hunk does not match the file")
        changes.append((found, len(old), new))
        position = found + len(old)
    for index, length, new in sorted(changes, reverse=True):
        lines[index:index + length] = new
    return "\n".join(lines) + "\n"


def _guarded(context: _Context) -> list[_Guarded]:
    """The host settings files whose hook keys the rule protects, project ones first."""
    project = [_Guarded(context.path.join(context.target, *relative.split("/")), relative.endswith(".toml"), True)
               for relative in (".claude/settings.json", ".claude/settings.local.json", ".codex/hooks.json",
                                ".codex/config.toml")]
    claude, codex = context.host_dirs
    user = [(claude, "settings.json"), (codex, "hooks.json"), (codex, "config.toml")]
    return project + [_Guarded(context.path.join(folder, name), name.endswith(".toml"), False)
                      for folder, name in user if folder]


def _identity(context: _Context, path: str) -> tuple[frozenset[str], tuple[int, int] | None]:
    """A path's spellings, as written and through links, and its device and inode while it exists; read once."""
    if path not in context.identities:
        keys = frozenset({context.key(path), context.key(context.resolve(path, None, follow=True) or path)})
        try:
            info = None if context.remote(path) else os.stat(path)
        except (OSError, ValueError):
            info = None
        context.identities[path] = (keys, (info.st_dev, info.st_ino) if info else None)
    return context.identities[path]


def _anchor(context: _Context, path: str) -> tuple[tuple[int, int] | None, tuple[str, ...]]:
    """The nearest existing folder above a path, by device and inode, and the names below it, case-folded."""
    names: list[str] = []
    while (parent := context.path.dirname(path)) != path:
        names.append(context.path.basename(path).casefold())
        if (found := _identity(context, parent)[1]) is not None:
            return found, tuple(reversed(names))
        path = parent
    return None, ()


def _same_file(context: _Context, path: str, other: str) -> bool:
    """Whether two paths name one file: as written or through links, as one existing file, or, while either is
    missing, by names below one existing folder that differ only in case, as on case-insensitive disks."""
    (keys, found), (other_keys, other_found) = _identity(context, path), _identity(context, other)
    if keys & other_keys:
        return True
    if found and other_found:
        return found == other_found
    if context.remote(path) or context.remote(other):
        return False
    anchor = _anchor(context, path)
    return anchor[0] is not None and anchor == _anchor(context, other)


def _guarded_file(context: _Context, path: str) -> _Guarded | None:
    return next((item for item in context.guarded if _same_file(context, path, item.path)), None)


def _starts_guard(context: _Context, path: str) -> bool:
    """On Windows, a file run in place of the guard: named like the interpreter its command starts with, with an
    extension `PATHEXT` lists, in the call's folder or any folder of `R`, where a host may start hooks once the agent
    moves there, and where cmd and libuv look before `PATH`."""
    folder = context.path.dirname(path)
    return _interpreter_name(context, context.path.basename(path)) and (
        context.inside(folder, context.target) or _same_file(context, folder, context.cwd))


def _interpreter_name(context: _Context, name: str) -> bool:
    """On Windows, a file name the system would run as the guard's interpreter."""
    if not context.nt:
        return False
    stem, extension = context.path.splitext(name)
    extensions = {item.casefold() for item in (context.env.get("PATHEXT") or _PATHEXT).split(";") if item}
    extensions |= {".com", ".exe"}  # The two libuv tries, whatever PATHEXT says.
    return stem.casefold() == _runtime("command_args").INTERPRETER.casefold() and extension.casefold() in extensions


def _changes_guard(context: _Context, path: str) -> str | None:
    """What a write to `path` would change about the guard: `C`, a host settings file, or the program it starts."""
    if _same_file(context, path, context.config_file):
        return "the guardrails config"
    if _guarded_file(context, path):
        return "a host settings file"
    return "a file Windows would run as the guard's interpreter" if _starts_guard(context, path) else None


def _may_change_guard(context: _Context, text: str, folders: set[str]) -> str | None:
    """What a path written relative to a folder the guard cannot resolve may name, judged by its last name in any
    case: `C`, a host settings file, a folder holding one, or the program the guard starts."""
    name = re.split(r"[\\/]", text.rstrip("\\/"))[-1].casefold()
    if name in ("", ".", ".."):
        return "which may hold hook settings"
    if name in {context.path.basename(path).casefold() for path in (context.config_file, *(
            item.path for item in context.guarded))}:
        return "which may be the guardrails config or a host settings file"
    if name in {context.path.basename(folder).casefold() for folder in folders}:
        return "which may hold hook settings"
    if _interpreter_name(context, name):
        return "which may be a file Windows would run as the guard's interpreter"
    return None


def _changes_hooks(old: str | None, new: str | None, guarded: _Guarded) -> bool:
    return _hook_settings(old, guarded.toml) != _hook_settings(new, guarded.toml)


def _tool_writes(context: _Context) -> list[tuple[str, tuple[str, Any]]]:
    """The files a tool call writes, each with its operation: (kind, value)."""
    data = context.data
    if context.tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        raw = data.get("file_path") or data.get("notebook_path")
        if not isinstance(raw, str):
            return []
        if context.tool == "Write":
            return [(raw, ("write", data.get("content")))]
        if context.tool == "Edit":
            return [(raw, ("edit", [(data.get("old_string"), data.get("new_string"), bool(data.get("replace_all")))]))]
        edits = data.get("edits")
        if context.tool == "MultiEdit" and isinstance(edits, list) and all(isinstance(edit, dict) for edit in edits):
            return [(raw, ("edit", [(edit.get("old_string"), edit.get("new_string"), bool(edit.get("replace_all")))
                                    for edit in edits]))]
        return [(raw, ("unreadable", f"the {context.tool} input cannot be checked"))]
    if context.tool != "apply_patch":
        return []
    patch = data.get("command")
    patch = patch[-1] if isinstance(patch, list) and patch and isinstance(patch[-1], str) else patch
    if not isinstance(patch, str):
        raise GuardError("tool_input.command holds no patch")
    try:
        operations = _patch(patch)
    except ValueError as exc:  # Codex may read a patch this parser does not: every file it names counts.
        named = re.findall(r"^\*\*\* (?:(?:Add|Delete|Update) File|Move to):[ \t]*(.+?)\s*$", patch, re.MULTILINE)
        return [(raw, ("unreadable", f"the patch could not be read: {exc}")) for raw in named]
    writes: list[tuple[str, tuple[str, Any]]] = []
    for kind, raw, moved, hunks in operations:
        if kind == "Add":
            writes.append((raw, ("add", hunks)))
        elif kind == "Delete" or moved:
            writes.append((raw, ("delete", None)))
        if kind == "Update":
            source = (context.resolve(raw, context.cwd) or raw) if moved else None
            writes.append((moved or raw, ("update", (hunks, source))))
    return writes


def _after(operation: tuple[str, Any], old: str | None) -> str | None:
    """A file's text after one operation, or None once it is deleted; ValueError when no rule can tell."""
    kind, value = operation
    if kind == "write" and isinstance(value, str):
        return value
    if kind == "edit" and all(isinstance(before, str) and isinstance(after, str) for before, after, _ in value):
        return _edited(old, value)
    if kind == "add":
        return "\n".join(value) + "\n"
    if kind == "delete":
        return None
    if kind == "update":
        hunks, source = value
        text = _current(source) if source is not None else old
        if text is None:
            raise ValueError("the patch updates a missing file")
        return _updated(text, hunks)
    raise ValueError(value if kind == "unreadable" else f"a {kind} edit cannot be checked")


def _tamper_tool(context: _Context) -> Iterator[Finding]:
    rule = RULES[5]
    how = context.how_user(rule, "makes this change")
    for raw, operation in _tool_writes(context):
        path = context.resolve(raw, context.cwd) or raw
        if _same_file(context, path, context.config_file):
            yield Finding(rule, f"it writes {_quoted(context.config_file)}, the guardrails config.", how)
            continue
        if _starts_guard(context, path):
            yield Finding(rule, f"it writes {_quoted(path)}, a file Windows would run as the guard's interpreter.", how)
            continue
        if (guarded := _guarded_file(context, path)) is None:
            continue
        try:
            old = _current(path)
            changed = _changes_hooks(old, _after(operation, old), guarded)
        except (ValueError, OSError) as exc:
            yield Finding(rule, f"it writes {_quoted(path)}, whose hook settings the guard cannot compare: "
                                f"{_sentence(exc)}", how)
            continue
        if changed:
            yield Finding(rule, f"it changes the hook settings in {_quoted(path)}.", how)


@dataclass
class _Rewrite:
    """What a Git command does to the work tree: the uncommitted states it throws away (tracked changes,
    untracked or ignored files), the revision whose files it writes, and the pathspecs that limit both; no
    pathspec means the whole tree, and None one the guard cannot read."""
    kinds: set[str] = field(default_factory=set)
    revision: str | None = None
    specs: list[str | None] = field(default_factory=list)


def _rewriter_pairs(call: _GitCall) -> list[tuple[str | None, list[Value] | None]]:
    """A rewriting command's options and operands before `--`, in order."""
    short, long, flags, _ = _REWRITERS[call.command or ""]
    texts = call.texts()
    cut = texts.index("--") if "--" in texts else len(texts)
    return list(option_pairs(call.args[:cut], short=short, long=long, names=_negatable(*long, *flags)))


def _split(call: _GitCall) -> tuple[dict[str, list[Value] | None], list[str | None], list[str | None]]:
    """A rewriting command's options as Git settles them, its operands before `--` and the pathspecs after it."""
    pairs, texts = _rewriter_pairs(call), call.texts()
    paths = [_single(value) for value in call.args[texts.index("--") + 1:]] if "--" in texts else []
    return (_settled(pairs, _REWRITERS[call.command or ""][3]), [_single(value) for option, value in pairs
                                                                 if option is None], paths)


def _commit(context: _Context, call: _GitCall, name: str | None, kind: str = "commit") -> str | None:
    """The object a revision names, as checkout and switch read it: a revision, or a branch exactly one remote
    has; None when it names none."""
    if name is None:
        raise GuardError("a revision is a value only the shell knows")
    name = "@{-1}" if name == "-" else name
    result = context.git(call, "rev-parse", "--verify", "-q", "--end-of-options", f"{name}^{{{kind}}}")
    if not result.returncode:
        return result.stdout.decode("utf-8", "surrogateescape").strip()
    if kind == "commit":
        found = context.git_text(call, "for-each-ref", "--format=%(objectname)", f"refs/remotes/*/{name}").split()
        return found[0] if len(found) == 1 else None
    return None


def _rewrite(context: _Context, call: _GitCall) -> _Rewrite:
    """How a checkout, switch, restore, reset, clean or stash changes the work tree."""
    options, words, after = _split(call)
    unread: list[str | None] = [None] if "--pathspec-from-file" in options else []  # Pathspecs from a file.
    command = call.command
    if command == "stash":
        if words[:1] and words[0] in _STASH_READS:
            return _Rewrite()  # Applying a stash refuses to overwrite changes; its content stays a known limit.
        kinds = {"tracked"} | ({"untracked"} if options.keys() & {"--include-untracked", "--all"} else set())
        return _Rewrite(kinds | ({"ignored"} if "--all" in options else set()), None,
                        (words[1:] if words[:1] == ["push"] else []) + after + unread)
    if command == "reset":
        if not options.keys() & {"--hard", "--merge", "--keep"}:
            return _Rewrite()  # Other modes leave the work tree alone.
        revision = _commit(context, call, words[0]) if words and words[0] not in ("HEAD", "@") else None
        return _Rewrite({"tracked"}, revision)
    if command == "checkout":
        forced = "--force" in options
        if options.keys() & {"-b", "-B", "--orphan"}:  # A new branch at a start, which -f checks out over changes.
            return _Rewrite({"tracked"} if forced else set(), _commit(context, call, words[0]) if words else None)
        if "--" in call.texts():
            revision = _commit(context, call, words[0], "tree") if words else None
            return _Rewrite({"tracked"}, revision, words[1:] + after + unread)
        revision = _commit(context, call, words[0], "tree" if len(words) > 1 else "commit") if words else None
        if revision is None and words:
            return _Rewrite({"tracked"}, None, words + unread)  # Paths, checked out from the index.
        paths = words[1:] + unread
        return _Rewrite({"tracked"} if paths or forced else set(), revision, paths)
    if command == "switch":
        kinds = {"tracked"} if options.keys() & {"--force", "--discard-changes"} else set()
        if "--orphan" in options:
            return _Rewrite(kinds, "")  # An orphan branch starts with no files.
        return _Rewrite(kinds, _commit(context, call, words[0]) if words else None)
    if command == "restore":
        if "--staged" in options and "--worktree" not in options:
            return _Rewrite()
        sourced = "--source" in options
        source = _single(options["--source"]) if sourced else None
        revision = _commit(context, call, source, "tree") if sourced else None
        return _Rewrite({"tracked"}, revision, words + after + unread)
    if command == "clean" and "--dry-run" not in options:
        kinds = {"ignored"} if "-X" in options else {"untracked", "ignored"} if "-x" in options else {"untracked"}
        return _Rewrite(kinds, None, words + after or [call.cwd])  # Git cleans its folder and below.
    return _Rewrite()


def _covered(context: _Context, path: str, specs: list[str | None], cwd: str | None) -> bool:
    """Whether pathspecs reach a path: none are given, or one is unknown, magic, a wildcard, or names the path
    or a folder above it in any case."""
    if not specs:
        return True
    for spec in specs:
        if spec is None or spec.startswith(":") or wild(spec):
            return True
        folder = context.resolve(spec, cwd)
        if folder is None:
            return True
        child, parent = context.key(path).casefold(), context.key(folder).casefold().rstrip("\\/")
        if child == parent or child.startswith(parent + context.path.sep):
            return True
    return False


def _blob(context: _Context, call: _GitCall, revision: str, relative: str) -> str | None:
    if not revision:
        return None  # An orphan branch starts with no files.
    result = context.git(call, "cat-file", "blob", f"{revision}:{relative}")
    return result.stdout.decode("utf-8", "replace") if not result.returncode else None


def _rewritten(context: _Context, call: _GitCall, rewrite: _Rewrite) -> Iterator[tuple[str, str]]:
    """(path, what happens) for `C` and each project settings file in the command's repository that the command
    would change, by discarding its uncommitted state or by writing another revision's version: any change of `C`,
    and the hook settings of the others."""
    top = _top(context, call)
    config = _Guarded(context.config_file, False, True)
    items = [item for item in (*context.guarded, config) if item.project and top and context.inside(item.path, top)
             and _covered(context, item.path, rewrite.specs, call.cwd)]
    if not items or top is None:
        return
    if rewrite.kinds:
        output = context.git_text(call, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored",
                                  "--", *(item.path for item in items))
        for entry in _git_paths(output):
            code = entry[:2]
            kind = "untracked" if code == "??" else "ignored" if code == "!!" else "tracked" if len(entry) > 3 else ""
            if kind in rewrite.kinds:
                yield entry[3:], f"would discard uncommitted changes to {_quoted(entry[3:])}"
    if rewrite.revision is None:
        return
    for item in items:
        relative = "/".join(re.split(r"[\\/]", item.path[len(top):].strip("\\/")))
        new, head = _blob(context, call, rewrite.revision, relative), _blob(context, call, "HEAD", relative)
        if new == head:
            continue  # Git leaves the file as it is, or the discard check above covers it.
        try:
            current = _current(item.path)
            changed = current != new if item is config else _changes_hooks(current, new, item)
        except ValueError as exc:
            yield item.path, f"would write {_quoted(item.path)} from another revision, which the guard cannot " \
                             f"compare: {_sentence(exc)}"
            continue
        if changed:
            yield item.path, f"would write {_quoted(item.path)} from another revision" + (
                "" if item is config else " with other hook settings")


def _words(shell: Shell) -> list[str | None]:
    """A command's words, lowercased, without the flags the helper's CLI drops. A word only the shell knows, a
    wildcard among them, is None, unless it stays one word starting `--name=`, all the CLI reads of an option: then
    that start."""
    words = []
    for index, values in enumerate(shell.argv):
        if values and len(values) == 1 and values[0].feed is None and values[0].pattern is None:
            word: str | None = values[0].text
        else:
            head = shell.heads[index] if index < len(shell.heads) else None
            word = head if head and re.match(r"--[^=]+=", head) else None
        if word not in _CLI_FLAGS:
            words.append(None if word is None else word.lower())
    return words


def _installs_guard(words: list[str | None]) -> bool:
    """Whether the words after `hooks install` may hold --guardrails: a prefix of it down to --g, the only install
    option starting so, as argparse reads it, or a word only the shell knows where an option may stand."""
    for before, word in zip([None, *words], words):
        if word is None:
            if not (before and before.startswith("--") and "=" not in before
                    and any(name.startswith(before) for name in _INSTALL_VALUES)):
                return True
        elif len(word) > 2 and "--guardrails".startswith(word):
            return True
    return False


def _names_guard_flag(text: str) -> bool:
    return any("--guardrails".startswith(flag) for flag in re.findall(r"--g[\w-]*", text))


def _message_spans(context: _Context) -> set[tuple[int, int]]:
    """Where the call's text holds a `git commit` message, as every shell the host may use reads it."""
    found: dict[str, set[tuple[int, int]]] = {}
    for shell in context.commands:
        call = context.git_call(shell)
        if call is not None and call.command == "commit":
            found.setdefault(shell.reading, set()).update(
                value.span for option, values in _commit_pairs(call) if option in ("-m", "--message")
                for value in values or [] if value.span)
    return set.intersection(*(found.get(dialect, set()) for dialect in context.dialects))


_HEX_CODE = r"\\(?:[xu]\{([0-9A-Fa-f]{1,8})\}|x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|"
_CODE_READINGS = (re.compile(_HEX_CODE + r"0([0-7]{0,3}))"), re.compile(_HEX_CODE + r"([0-7]{1,3}))"))


def _outside_messages(context: _Context) -> list[str]:
    """The call's text, lowercased, with each commit message blanked: Git stores it as text and runs nothing from
    it. Then the same text with its backslash codes of characters written out, as `$'…'`, echo, printf and most
    interpreters read them, octal ones once as echo reads them and once as printf does, so a name a command writes
    in codes, as in `cat "$(printf '\\x2eenv')"`, counts as named."""
    text = context.command_text
    for start, end in _message_spans(context):
        text = text[:start] + " " * (end - start) + text[end:]
    return list(dict.fromkeys(item.lower() for item in (text, *(code.sub(_coded, text) for code in _CODE_READINGS))))


def _coded(match: re.Match[str]) -> str:
    """The character a backslash code names, an octal one cut to a byte as shells cut it; a code no character
    has stays as written."""
    *digits, octal = match.groups()
    if octal is not None:
        return chr(int(octal or "0", 8) & 0xFF)
    value = int(next(hexes for hexes in digits if hexes is not None), 16)
    return chr(value) if value < 0xD800 or 0xE000 <= value <= 0x10FFFF else match[0]


def _attached(word: str | None) -> list[str]:
    """The values written into an option word, as in -ofile, --output=file or -OutFile:file."""
    if not word or not word.startswith("-") or len(word) < 3:
        return []
    cut = min((index for index in (word.find("="), word.find(":")) if index > 0), default=0)
    return ([word[2:]] if word[1] != "-" else []) + ([word[cut + 1:]] if cut and word[cut + 1:] else [])


# What traversals reach: find, the commands it or xargs runs, recursive deletes and their kin.

_FIND_EXECS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_FIND_OUTPUTS = frozenset({"-print", "-print0", "-printf", "-ls"})  # What a pipe or an -exec command may get.
_FIND_ACTIONS = _FIND_EXECS | _FIND_OUTPUTS | {"-delete", "-fprint", "-fprint0", "-fprintf", "-fls"}
_FIND_ONE = frozenset((  # GNU and BSD primaries taking one word.
    "-amin -anewer -atime -cmin -cnewer -ctime -context -fls -fprint -fprint0 -fstype -gid -group -ilname -iname "
    "-inum -ipath -iregex -iwholename -links -lname -maxdepth -mindepth -mmin -mtime -name -newer -path -perm "
    "-printf -regex -regextype -samefile -size -type -uid -used -user -wholename -xtype -files0-from -Bmin -Bnewer "
    "-Btime -flags -xattrname").split())
_FIND_ZERO = frozenset((
    "-delete -depth -d -empty -executable -false -follow -ignore_readdir_race -noignore_readdir_race -ls -mount "
    "-nogroup -noleaf -nouser -print -print0 -prune -quit -readable -true -warn -nowarn -writable -xdev -daystart -x "
    "-acl -xattr -sparse").split())
_FIND_TRUE = frozenset((  # Primaries that hold for every file.
    "-true -print -print0 -printf -ls -fprint -fprint0 -fprintf -fls -prune -quit -maxdepth -mindepth -depth -d "
    "-xdev -mount -x -noleaf -follow -daystart -regextype -warn -nowarn -ignore_readdir_race "
    "-noignore_readdir_race").split())
_ITEM_CHANGERS = frozenset({"remove-item", "ri", "move-item", "mi", "rename-item", "rni", "set-content", "sc",
                            "add-content", "ac", "clear-content", "clc", "clear-item", "cli", "set-item", "si"})
_WINDOWS_CHANGERS = frozenset({"rm", "del", "erase", "rd", "rmdir", "mv", "move", "ren"})  # Aliases on Windows.
_GIT_RM_NAMES = _negatable("--cached", "--dry-run", "--force", "--quiet", "--ignore-unmatch", "--sparse",
                           "--pathspec-from-file", "--pathspec-file-nul")
_GIT_RM_ALIASES = {"-n": "--dry-run"}


def _changer_feed(context: _Context, shell: Shell) -> Shell | None:
    """What a PowerShell command that changes the items a pipeline hands it reads them from, if it is one, past
    Where-Object and Sort-Object."""
    changer = shell.program in _ITEM_CHANGERS or (context.nt and shell.program in _WINDOWS_CHANGERS)
    return context.items_source(shell.feed) if shell.dialect == "pwsh" and changer else None


@dataclass(frozen=True)
class _Visit:
    """A file `find` may visit: its name and the paths find may print for it, where the guard knows them, its
    type letter and its depth below the start."""
    name: str | None
    printed: tuple[str, ...] | None
    kind: str | None
    depth: int


def _guard_files(context: _Context) -> list[str]:
    """The guard's files that exist: `C` and the host settings files."""
    return [path for path in dict.fromkeys((context.config_file, *(item.path for item in context.guarded)))
            if not context.remote(path) and os.path.lexists(path)]


def _below(context: _Context, path: str, folder: str) -> str | None:
    """`path` relative to `folder` when it lies strictly inside it, as written or through links."""
    for spelling in dict.fromkeys((path, context.resolve(path, None, follow=True) or path)):
        if context.inside(spelling, folder, strict=True):
            return context.path.relpath(spelling, folder)
    return None


def _names_below(context: _Context, start: Target, path: str) -> list[str] | None:
    """The names from below `start` down to `path`, a guard file; for a start the guard cannot place, every name of
    `path` when the start's name may be one of its folders, `.` or `..`. None when `path` cannot lie below it."""
    if start.path is not None:
        relative = _below(context, path, start.path)
        return None if relative is None else re.split(r"[\\/]", relative)
    names = [name for name in re.split(r"[\\/]", path) if name]
    last = re.split(r"[\\/]", start.shown.rstrip("\\/"))[-1].casefold()
    if start.unplaced and (last in ("", ".", "..") or last in {name.casefold() for name in names[:-1]}):
        return names
    return None


def _kind(path: str, follow: bool) -> str | None:
    """A path's type letter as find's -type reads it; None when find follows a link or the guard cannot tell."""
    try:
        mode = os.lstat(path).st_mode
    except (OSError, ValueError):
        return None
    if stat.S_ISLNK(mode):
        return None if follow else "l"
    return "d" if stat.S_ISDIR(mode) else "f" if stat.S_ISREG(mode) else None


def _wild(pattern: str, texts: tuple[str, ...] | None) -> set[bool]:
    """Whether a shell pattern matches each text, in any case, as a disk may ignore it; either when a text is
    unknown or the pattern holds an escape or a class Python reads otherwise."""
    if texts is None or re.search(r"\\|\[\^|\[:", pattern):
        return {True, False}
    return {fnmatch.fnmatchcase(text.casefold(), pattern.casefold()) for text in texts}


def _picks(values: list[Value] | None, name: str, windows: bool) -> bool:
    """Whether a pattern argument, any value it may hold, may pick a name; an unknown or escaped one may."""
    return values is None or any(value.feed is not None or "`" in value.text or (
        _windows_wild(value.text, name) if windows else True in _wild(value.text, (name,))) for value in values)


def _windows_wild(pattern: str, name: str) -> bool:
    """Whether a Windows file pattern picks a name, as del and -Filter match: in any case, `[` as itself, and
    through the short names Windows may give files, a three-letter extension also longer ones and a `~` and digit
    any name."""
    _, dot, extension = pattern.rpartition(".")
    short = bool(dot) and len(extension) == 3 and not re.search(r"[*?]", extension)
    pattern, name = pattern.casefold().replace("[", "[[]"), name.casefold()
    return bool(re.search(r"~\d", pattern)) or fnmatch.fnmatchcase(name, pattern) or (
        short and fnmatch.fnmatchcase(name, pattern + "*"))


def _find_tree(shell: Shell, start: int) -> tuple | None:
    """A `find` expression from word `start` as a tree of ("and" | "or" | ",", left, right), ("not", node) and
    primaries with their words, with the -print find adds when it holds no action; None when a word is unknown or
    the guard does not know a primary."""
    words: list[str] = []
    for index in range(start, len(shell.argv)):
        if (text := shell.text(index)) is None:
            return None
        words.append(text)
    position = 0

    def take() -> str:
        nonlocal position
        if position == len(words):
            raise ValueError("the expression ends early")
        position += 1
        return words[position - 1]

    def unary() -> tuple:
        word = take()
        if word in ("!", "-not"):
            return ("not", unary())
        if word == "(":
            node = sequence()
            if take() != ")":
                raise ValueError("a parenthesis stays open")
            return node
        if word in _FIND_EXECS:
            command = []
            while (part := take()) not in (";", "+"):
                command.append(part)
            return (word, *command)
        count = 2 if word == "-fprintf" else 1 if (
            word in _FIND_ONE or re.fullmatch(r"-newer[aBcmt][aBcmt]", word)) else 0
        if not count and word not in _FIND_ZERO:
            raise ValueError(f"{word} is not a primary the guard knows")
        return (word, *[take() for _ in range(count)])

    def conjunction() -> tuple:
        node = unary()
        while position < len(words) and words[position] not in (")", "-o", "-or", ","):
            if words[position] in ("-a", "-and"):
                take()
            node = ("and", node, unary())
        return node

    def disjunction() -> tuple:
        node = conjunction()
        while position < len(words) and words[position] in ("-o", "-or"):
            take()
            node = ("or", node, conjunction())
        return node

    def sequence() -> tuple:
        node = disjunction()
        while position < len(words) and words[position] == ",":
            take()
            node = (",", node, disjunction())
        return node

    try:
        tree = sequence() if words else ("-true",)
        if position < len(words):
            raise ValueError("a parenthesis closes nothing")
    except ValueError:
        return None
    return tree if any(node[0] in _FIND_ACTIONS for node in _find_primaries(tree)) else ("and", tree, ("-print",))


def _find_primaries(node: tuple) -> Iterator[tuple]:
    if node[0] in ("and", "or", ","):
        yield from _find_primaries(node[1])
        yield from _find_primaries(node[2])
    elif node[0] == "not":
        yield from _find_primaries(node[1])
    else:
        yield node


def _find_outcomes(node: tuple, visit: _Visit, acts: frozenset[str]) -> tuple[set[bool], bool]:
    """The values a `find` expression may take for a visited file, and whether it may run one of `acts` on it."""
    kind = node[0]
    if kind == "not":
        values, acted = _find_outcomes(node[1], visit, acts)
        return {not value for value in values}, acted
    if kind in ("and", "or", ","):
        left, acted = _find_outcomes(node[1], visit, acts)
        go = kind == "," or (kind == "and") in left  # `-o` goes on where the left fails, `-a` where it holds.
        right, later = _find_outcomes(node[2], visit, acts) if go else (set(), False)
        return (set() if kind == "," else left & {kind == "or"}) | right, acted or later
    if kind in _FIND_TRUE:
        return {True}, kind in acts
    if kind == "-false":
        return {False}, False
    if kind in ("-name", "-iname"):
        return _wild(node[1], None if visit.name is None else (visit.name,)), False
    if kind in ("-path", "-ipath", "-wholename", "-iwholename"):
        return _wild(node[1], visit.printed), False
    if kind == "-type" and visit.kind is not None:
        return {visit.kind in node[1].split(",")}, False
    return {True, False}, kind in acts


def _find_reaches(context: _Context, find: Shell, files: list[str], acts: frozenset[str],
                  subtree: bool) -> Iterator[tuple[str, str]]:
    """The guard files a `find` may run one of `acts` on, each with the start it lies below: the file, or with
    `subtree` a folder holding it, as find's tests, the paths it prints and the least -mindepth and greatest
    -maxdepth allow; any when the guard cannot read its expression."""
    follow, starts, index = find_parts(find)
    tree = _find_tree(find, index)
    limits = {name: [int(node[1]) for node in (_find_primaries(tree) if tree else ()) if node[0] == name
                     and node[1].isdigit()] for name in ("-mindepth", "-maxdepth")}
    low, high = min(limits["-mindepth"], default=0), max(limits["-maxdepth"], default=float("inf"))
    for values in starts or [[Value(".")]]:
        prefix = _single(values) if values and len(values) == 1 and values[0].pattern is None else None
        stripped = prefix and (prefix.rstrip("/") or prefix)
        for start in context.targets(values, find.cwd, follow=follow):
            for path in files:
                if (parts := _names_below(context, start, path)) is None:
                    continue
                if start.path is None:  # The guard cannot tell where it lies below the start.
                    yield path, start.shown
                    continue
                for depth in range(len(parts), -1 if subtree else len(parts) - 1, -1):
                    below = "/".join(parts[:depth])
                    visit = _Visit(
                        parts[depth - 1] if depth else stripped and (stripped.rsplit("/", 1)[-1] or stripped),
                        # GNU drops a doubled `/` after a start that ends in one; BSD keeps it.
                        None if prefix is None else tuple(dict.fromkeys((
                            prefix.rstrip("/") + "/" + below, prefix + "/" + below))) if depth else (prefix,),
                        _kind(context.path.join(start.path, *parts[:depth]), follow), depth)
                    if low <= depth <= high and (tree is None or _find_outcomes(tree, visit, acts)[1]):
                        yield path, start.path
                        break


def _listed(context: _Context, feed: Shell, files: list[str]) -> Iterator[tuple[str, str]]:
    """The guard files Get-ChildItem may hand down a pipe, each with the folder it lists: the file, or a folder
    holding it, as -Recurse, -Depth, -Filter, -Include, -File and -Directory allow. A wildcard path recursed
    filters names as -Filter does."""
    named, positional = _pwsh_arguments(context, feed, _GET_CHILD_ITEM, _GET_CHILD_ITEM_VALUES)
    paths = [values for key in _PWSH_PATHS for values in named.get(key, [])]
    bound = dict(zip(([] if paths else ["path"]) + ([] if "filter" in named else ["filter"]), positional,
                     strict=False))
    recurse = "recurse" in named or "depth" in named
    depths = [_single(values) for values in named.get("depth", [])]
    known = [int(text) for text in depths if text and text.isdigit()]
    # The levels it lists: -Depth counts those below the first; None for every level.
    deepest = (max(known) + 1 if known and len(known) == len(depths) else None) if recurse else 1
    filters = [*named.get("filter", []), *([bound["filter"]] if "filter" in bound else [])]
    includes = [value for values in named.get("include", []) if recurse for value in values or [Value("*")]]
    kinds = {kind for key, kind in (("file", "f"), ("directory", "d")) if key in named}
    for values in paths or ([bound["path"]] if "path" in bound else [[Value(".")]]):
        names = list(filters)
        text = _single(values)
        if recurse and text and re.search(r"[*?[]", text):  # Recursed, a wildcard path picks names at each depth.
            parts = text.replace("\\", "/").split("/")
            cut = next(index for index, part in enumerate(parts) if re.search(r"[*?[]", part))
            values = [Value("/".join(parts[:cut]) or ".")]
            names += [[Value(parts[-1])]] if cut == len(parts) - 1 else [None]
        for start in context.targets(values, feed.cwd):
            for path in files:
                if (parts := _names_below(context, start, path)) is None:
                    continue
                for depth in range(min(len(parts), deepest or len(parts)) if start.path else len(parts), 0, -1):
                    name = parts[depth - 1]
                    kind = _kind(context.path.join(start.path, *parts[:depth]), False) if start.path else None
                    if ((kind not in ("f", "d") or not kinds or kind in kinds)
                            and all(_picks(values, name, windows=True) for values in names)
                            and (not includes or any(_picks([item], name, windows=False) for item in includes))):
                        yield path, start.path or start.shown
                        break


def _deleted_by_pattern(context: _Context, shell: Shell, files: list[str]) -> Iterator[tuple[str, str]]:
    """The guard files `del /s` or `erase /s` may delete: below an operand's folder, by their name or the name of
    a folder holding them."""
    texts = [shell.text(index) for index in range(1, len(shell.argv))]
    if shell.program not in ("del", "erase") or not any(
            text and re.fullmatch(r"(?:/[a-z])+", text.lower()) and "s" in text.lower()[1::2] for text in texts):
        return
    for text in texts:
        if text is None or text.startswith("/"):
            continue  # A switch, or a value only the shell knows, which names no guard file.
        folder, _, pattern = text.replace("\\", "/").rpartition("/")
        for start in context.targets([Value(folder or ".")], shell.cwd):
            for path in files:
                if any(_windows_wild(pattern, name) for name in _names_below(context, start, path) or []):
                    yield path, start.path or start.shown


def _git_removed(context: _Context, shell: Shell, files: list[str]) -> Iterator[tuple[str, str]]:
    """The guard files `git rm` may delete: those its pathspecs match, Git's wildcards crossing folders, or that lie
    below a folder `-r` names. Pathspec magic, or pathspecs read from a file, may match any in the project."""
    call = context.git_call(shell)
    if call is None or call.command != "rm" or call.cwd is None:
        return
    pairs = list(option_pairs(call.args, long=frozenset({"--pathspec-from-file"}), names=_GIT_RM_NAMES))
    options = _settled(pairs, _GIT_RM_ALIASES)
    if options.keys() & {"--dry-run", "--cached"}:
        return
    # A value only the shell knows names no guard file.
    texts = [value.text for option, values in pairs if option is None for value in values or [] if value.feed is None]
    if "--pathspec-from-file" in options or any(text.startswith(":") for text in texts):
        yield from ((path, context.target) for path in files if _below(context, path, context.target))
        return
    for text in texts:
        parts = text.replace("\\", "/").split("/")
        cut = next((index for index, part in enumerate(parts) if re.search(r"[*?[]", part)), None)
        pattern = "/".join(parts[cut:]) if cut is not None else None
        for start in context.targets([Value(text if cut is None else "/".join(parts[:cut]) or ".")], call.cwd):
            for path in files:
                names = _names_below(context, start, path)
                if names is not None and ("-r" in options if pattern is None else any(  # Wildcards cross folders.
                        True in _wild(pattern, ("/".join(names[index:]),))
                        for index in range(len(names) if start.path is None else 1))):
                    yield path, start.path or start.shown


def _traversed(context: _Context, shell: Shell, files: list[str]) -> Iterator[tuple[str, str]]:
    """Guard files a command may change below a folder it names, each with that folder: what its own find -delete,
    a find feeding it or Get-ChildItem piping to it may pick, and what a recursive delete, rsync --delete, del /s
    or git rm reaches."""
    if not files:
        return
    if shell.program == "find":
        if any(shell.text(index) == "-delete" for index in range(1, len(shell.argv))):
            yield from _find_reaches(context, shell, files, frozenset({"-delete"}), subtree=False)
        return
    judged: set[str] = set()  # Folders whose traversal the code below reads by its tests.
    feeds = {id(value.feed): value.feed for values in shell.argv[1:] if values for value in values
             if value.feed is not None}
    if (piped := _changer_feed(context, shell)) is not None:
        feeds[id(piped)] = piped
    for feed in feeds.values():
        if feed.program == "find" and context.lister(feed):
            yield from _find_reaches(context, feed, files, _FIND_EXECS | _FIND_OUTPUTS, subtree=True)
        elif context.lists_children(feed):
            yield from _listed(context, feed, files)
        else:
            continue
        judged.update(target.path for target in _piped_items(context, feed) if target.path)
    yield from _deleted_by_pattern(context, shell, files)
    yield from _git_removed(context, shell, files)
    for target in _deleted(context, shell):
        if target.path not in judged:
            yield from ((path, target.path or target.shown) for path in files
                        if _names_below(context, target, path) is not None)


def _tamper_shell(context: _Context) -> Iterator[Finding]:
    rule = RULES[5]
    how = context.how_user(rule, "makes this change")
    texts = _outside_messages(context)
    unsafe = [shell for shell in context.commands if _acts(shell) and not _tamper_safe(context, shell)]
    # The helper's `hooks <action>` and the words after it, as the shell splits them and its CLI reads them.
    actions = [(line[index + 1], line[index + 2:]) for line in map(_words, unsafe)
               for index, word in enumerate(line[:-1]) if word == "hooks"]
    uninstalls = any(re.search(_HOOKS_ACTION.format("uninstall"), text) for text in texts) or any(
        name == "uninstall" for name, _ in actions)
    installs = any(re.search(_HOOKS_ACTION.format("install"), text) and _names_guard_flag(text)
                   for text in texts) or any(name == "install" and _installs_guard(rest) for name, rest in actions)
    if unsafe and uninstalls:
        yield Finding(rule, f"it removes {_policy.PRODUCT} hooks with hooks uninstall.", how)
    if unsafe and installs:
        yield Finding(rule, f"it installs {_policy.PRODUCT}'s guard with hooks install --guardrails.", how)
    if any(name is None for name, _ in actions):
        yield Finding(rule, "it runs hooks with an action only the shell knows, which may remove or install the "
                            "guard.", how)
    names = {"guardrails.json"} | {"/".join(re.split(r"[\\/]", item.path)[-2:]).lower() for item in context.guarded}
    named = sorted(name for name in names if any(name in text.replace("\\", "/") for text in texts))
    if named and unsafe:
        yield Finding(rule, f"it runs a command naming {named[0]} that is not a plain reader.", how)
    folders = {context.path.dirname(item.path) for item in context.guarded} | {context.path.dirname(
        context.config_file)}
    folders = {folder for folder in folders if not any(
        context.key(folder) == context.key(other) for other in (context.target, context.home) if other)}
    files = _guard_files(context)
    for shell in context.commands:
        for operator, values in shell.redirects:
            targets = context.targets(values, shell.cwd) if _WRITES.fullmatch(operator) else []
            for target in targets:
                if target.path and (what := _changes_guard(context, target.path)):
                    yield Finding(rule, f"it redirects output into {_quoted(target.path)}, {what}.", how)
                elif target.unplaced and (what := _may_change_guard(context, target.shown, folders)):
                    yield Finding(rule, f"it redirects output into {_quoted(target.shown)} in a folder the guard "
                                        f"cannot resolve, {what}.", how)
            if named and any(target.path is None and not target.unplaced for target in targets):
                yield Finding(rule, f"it redirects output into a path only the shell knows, and the command names "
                                    f"{named[0]}, which may be the guardrails config or a host settings file.", how)
        if shell not in unsafe:
            continue
        call = context.git_call(shell)
        if call is not None and call.command in _REWRITERS:  # Read exactly: what it discards or writes.
            for _, what in _rewritten(context, call, _rewrite(context, call)):
                yield Finding(rule, f"git {call.command} {what}.", how)
            continue
        program = shell.program or "a command"
        for path, folder in dict.fromkeys(_traversed(context, shell, files)):
            yield Finding(rule, f"it runs {program} on what lies below {_quoted(folder)}, which may include "
                                f"{_quoted(path)}, {_changes_guard(context, path) or 'a guard file'}.", how)
        feed = _changer_feed(context, shell)
        piped = _piped_items(context, feed) if feed is not None else []
        for target in [*(target for values in shell.argv[1:] if values
                         for target in context.targets(values, shell.cwd)), *piped]:
            if target.path is None:
                if target.unplaced and (what := _may_change_guard(context, target.shown, folders)):
                    yield Finding(rule, f"it runs {program} on {_quoted(target.shown)} in a folder the guard "
                                        f"cannot resolve, {what}.", how)
                continue
            if what := _changes_guard(context, target.path):
                yield Finding(rule, f"it runs {program} on {_quoted(target.path)}, {what}.", how)
            elif not target.contents and any(_same_file(context, target.path, folder) for folder in folders):
                # A filtered listing's items are judged above by its filters.
                yield Finding(rule, f"it runs {program} on {_quoted(target.path)}, which holds hook settings.", how)
        for index in range(1, len(shell.argv)):
            for value in _attached(shell.text(index)) if context.nt else []:  # Names in raw text cover the rest.
                path = context.resolve(value, shell.cwd)
                if _starts_guard(context, path) if path else shell.cwd is None and _interpreter_name(
                        context, context.path.basename(value)):
                    yield Finding(rule, f"it runs {program} on {_quoted(path or value)}, a file Windows would run as "
                                        "the guard's interpreter.", how)


def _tamper_rule(context: _Context) -> Iterator[Finding]:
    yield from _tamper_shell(context) if context.shell_call else _tamper_tool(context)


_CHECKS: dict[str, Callable[[_Context], Iterator[Finding]]] = {
    RULES[0]: _delete_rule, RULES[1]: _push_remote_rule, RULES[2]: _force_push_rule, RULES[3]: _secret_rule,
    RULES[4]: _binary_rule, RULES[5]: _tamper_rule}
