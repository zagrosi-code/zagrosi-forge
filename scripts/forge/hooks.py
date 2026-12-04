"""Opt-in project hooks for Claude Code and Codex, answered from Forge records, never from a model.

Only the optional Stop gate blocks. The other hooks allow a read-only helper command or add context,
and stay silent when there is no Forge run.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import stat
import sys
from pathlib import Path
from typing import Any

from . import CLI_PATH
from . import command_args as _command_args
from . import output as _output
from . import policy as _policy
from . import storage as _storage

# Runs the helper by path. A missing helper (Forge updated, moved or removed) raises FileNotFoundError and
# exits 1, which both hosts report as a hook error and go on; `python3 <missing file>` exits 2, which
# UserPromptSubmit and Stop read as a block. It holds no quotes, so every shell passes it unchanged.
LAUNCHER = "import runpy,sys;sys.argv=sys.argv[1:];runpy.run_path(sys.argv[0],run_name=__name__)"
# Hook: the host event, its Claude Code matcher, its Codex matcher (a regular expression), timeout seconds.
HOOKS = {
    "permission": ("PermissionRequest", "Bash", "^Bash$", 30),
    "compact": ("SessionStart", "compact", "^compact$", 30),
    "scope": ("UserPromptSubmit", None, None, 30),
    "stop": ("Stop", None, None, 60),
}
SETTINGS = {"claude": (".claude", "settings.json"), "codex": (".codex", "hooks.json")}
READ_ONLY = (("status",), ("next-section",), ("resume",), ("team", "status"))
ENTRY = re.compile(r"zagrosi_skills\.py[\"']? hooks run (permission|compact|scope|stop)(?![\w-])")
BRIEF_LIMIT = 4000  # About 1k tokens; both hosts cap injected context at 10,000 characters.
COMMAND_LIMIT = 4096
INPUT_LIMIT = 4 * 1024 * 1024
JUNCTION = 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT; the stat module names it only on Windows.


class HookError(ValueError):
    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code, self.details = code, details


def add_commands(sub, invoke_command) -> None:
    parser = sub.add_parser("hooks", help=f"Install, test or remove {_policy.PRODUCT}'s opt-in project hooks.")
    actions = parser.add_subparsers(dest="hooks_action", required=True)
    for action, help_text in (("install", f"Merge {_policy.PRODUCT}'s hooks into the project's host settings."),
                              ("uninstall", f"Remove only {_policy.PRODUCT}'s hook entries."),
                              ("self-test", f"Run each installed {_policy.PRODUCT} hook and check its answer.")):
        command = actions.add_parser(action, help=help_text)
        command.add_argument("--host", choices=sorted(SETTINGS), required=True)
        command.add_argument("--target-dir", default=".", help="Project root that holds .claude/ or .codex/.")
        command.set_defaults(func=invoke_command, handler=("hooks", "run"))
        if action != "self-test":
            command.add_argument("--dry-run", action="store_true", help="Print the file without writing it.")
        if action == "install":
            command.add_argument("--planning-dir", required=True, help=f"The {_policy.PRODUCT} run the hooks read.")
            command.add_argument("--stop-gate", action="store_true",
                                 help="Also block stopping while sections are unrecorded or receipts are stale.")
    command = actions.add_parser("run", help="Answer one host event read from stdin; hosts call this.")
    command.add_argument("hook", choices=sorted(HOOKS))
    command.add_argument("--planning-dir")
    command.set_defaults(func=invoke_command, handler=("hooks", "run"))
    command = sub.add_parser("resume", help="Print the resume brief: section, next action, owned files and open rulings.")
    command.add_argument("--planning-dir", required=True)
    command.set_defaults(func=invoke_command, handler=("hooks", "resume"))


def run(args: argparse.Namespace) -> int:
    if args.hooks_action == "run":
        return _answer_event(args)
    try:
        return {"install": install, "uninstall": uninstall, "self-test": self_test}[args.hooks_action](args)
    except HookError as exc:
        return _output.print_json({"success": False, "error_code": exc.code, "error": str(exc), **exc.details}, 1)
    except (OSError, ValueError) as exc:
        return _output.print_json({"success": False, "error_code": "hooks-failed", "error": str(exc)}, 1)


def resume(args: argparse.Namespace) -> int:
    planning = _storage.absolute_path_no_follow(args.planning_dir)
    try:
        view = run_view(planning)
    except (OSError, ValueError) as exc:
        return _output.print_json({"success": False, "error_code": "resume-failed", "error": str(exc)}, 1)
    if view is None:
        return _output.print_json({"success": False, "error_code": "no-forge-run",
                                   "error": f"No {_policy.PRODUCT} records in {planning}."}, 1)
    return _output.print_json({"success": True, **view, "brief": brief_text(view)})


# Permission allowlist.

def _interpreters() -> tuple[tuple[str, ...], ...]:
    """The documented prefixes: python3, and on Windows also python or py -3."""
    return (("python3",), ("python",), ("py", "-3")) if os.name == "nt" else (("python3",),)


def _plain(char: str) -> bool:
    return char.isalnum() or char in " \"'/._-:=" or (os.name == "nt" and char == "\\")


def command_words(command: str) -> list[str] | None:
    """Split a Bash-tool command as POSIX shells and PowerShell both would, or None when either could read it
    otherwise: any metacharacter, expansion, glob, comment, escape, control character or open quote."""
    if not command or len(command) > COMMAND_LIMIT or not all(map(_plain, command)):
        return None
    if re.search(r"\\(?=[\"'\\]|$)", command):  # Shells disagree about these escapes.
        return None
    words: list[str] = []
    word: list[str] = []
    quote, started = "", False
    for char in command:
        if quote:
            if char == quote:
                quote = ""
            else:
                word.append(char)
        elif char in "\"'":
            quote, started = char, True
        elif char == " ":
            if started:
                words.append("".join(word))
                word, started = [], False
        else:
            word.append(char)
            started = True
    if quote:
        return None
    if started:
        words.append("".join(word))
    return words


def _same_path(word: str, path: Path) -> bool:
    def normal(value: str) -> str:
        return os.path.normcase(os.path.normpath(value))

    return os.path.isabs(word) and normal(word) in {normal(str(path)), normal(str(path.resolve()))}


def allows(command: str, helper: Path = CLI_PATH) -> bool:
    """Whether a command runs this helper with a read-only subcommand, matched word for word."""
    words = command_words(command)
    if not words:
        return False
    for interpreter in _interpreters():
        if tuple(words[:len(interpreter)]) == interpreter:
            rest = words[len(interpreter):]
            return (bool(rest) and _same_path(rest[0], helper)
                    and any(tuple(rest[1:1 + len(name)]) == name for name in READ_ONLY))
    return False


# Views of the run, from the same records status reads.

def _section_files(planning: Path, section: str) -> list[str]:
    from . import ownership

    path = planning / "sections" / f"{section}.md"
    return ownership.extract_section_owned_paths(_storage.read_text(path)) if path.is_file() else []


def _open_rulings(payload: dict[str, Any]) -> list[str]:
    from . import actions

    review = payload.get("whole_change_review") or {}
    rulings = [f"whole-change {note}" for note in review.get("notes", [])
               if review.get("state") == "fixing" and note.startswith(actions.WHOLE_CHANGE_FINDINGS)]
    resume = payload.get("resume") or {}
    if resume.get("verification_pending"):
        gates = ", ".join(map(str, resume.get("blocking_gates") or [])) or "none named"
        rulings.append(f"{resume.get('section')}: completion pending verification; blocking gates: {gates}")
    debug = payload.get("debug") or {}
    if debug.get("state") in {"escalate", "awaiting_user", "damaged"}:
        rulings.append(f"debug case {debug['state']}: {debug.get('next_action')}")
    rulings.extend(f"unproven {_output.unproven_summary(section, entry)}"
                   for section, entry in (payload.get("unproven_sections") or {}).items())
    return rulings


def run_view(planning: Path, *, check_fresh: bool = True) -> dict[str, Any] | None:
    """Section, next action, owned files and open rulings as status reads them; None without a Forge run.
    `check_fresh=False` skips hashing the source tree for a started section's next action in a section plan, which
    may then read a stale green as fresh; Direct and state-first status still hash the tree for their own checks."""
    from . import status

    if not planning.is_dir() or status.detached(str(planning)):
        return None
    payload = status.status_payload(str(planning), check_fresh=check_fresh)
    mode = payload.get("mode")
    if mode is None and not payload.get("files") and "debug" not in payload:
        return None
    resume = payload.get("resume") or {}
    section, owned = None, []
    if mode == "state-first":
        section = payload.get("next_section")
        owned = next((row.get("owns") or [] for row in payload.get("sections", []) if row.get("section") == section), [])
    elif mode == "direct":
        owned = list((payload.get("scope") or {}).get("files", []))
    else:
        section = resume.get("section") or (payload.get("next_section")
                                             if payload["files"].get("implementation_state") else None)
        owned = _section_files(Path(payload["planning_dir"]), section) if section else []
    return {"planning_dir": payload["planning_dir"], "mode": mode or "plan", "section": section,
            "stage": resume.get("stage"), "next_action": payload["next_action"], "owned_files": owned,
            "open_rulings": _open_rulings(payload), "unproven_sections": payload.get("unproven_sections") or {}}


def _listed(items: list[str], limit: int) -> str:
    return ", ".join(items[:limit]) + (f", +{len(items) - limit} more" if len(items) > limit else "")


def brief_text(view: dict[str, Any]) -> str:
    section = view["section"] or ("Direct change" if view["mode"] == "direct" else "none active")
    stage = f" (stage {view['stage']})" if view["stage"] else ""
    rulings = [ruling if len(ruling) <= 600 else ruling[:597] + "..." for ruling in view["open_rulings"][:5]]
    status = _output.shell_command(_command_args.command("status", "--path", view["planning_dir"]))
    lines = [f"{_policy.PRODUCT} records for {view['planning_dir']} ({view['mode']}):",
             f"- Section: {section}{stage}",
             f"- Next action: {view['next_action']}",
             f"- Owned files: {_listed(view['owned_files'], 40) or 'none recorded'}",
             f"- Open rulings: {'; '.join(rulings) or 'none recorded'}",
             f"- Full state: {status}"]
    text = "\n".join(lines)
    return text if len(text) <= BRIEF_LIMIT else text[:BRIEF_LIMIT - 3] + "..."


def scope_line(view: dict[str, Any]) -> str | None:
    section = view["section"] or ("Direct change" if view["mode"] == "direct" and view["owned_files"] else None)
    if section is None:
        return None
    owned = _listed(view["owned_files"], 20) or "no files recorded"
    entry = view["unproven_sections"].get(section)
    state = f", {entry.get('outcome')} and unproven until the user rules" if entry else ""
    return f"{_policy.PRODUCT} scope: {section} owns {owned} (run {view['planning_dir']}){state}."


def stop_check(planning: Path) -> tuple[str | None, str | None]:
    """Why the run cannot stop yet (sections worked on but unrecorded, stale or missing receipts, or deferred
    reviews no whole-change rulings declare), and a note naming unproven sections. Blocked and disputed sections
    are recorded outcomes waiting for the user's ruling, not unrecorded work, so they never block."""
    from . import actions, direct, mutable_inputs, state, state_first, status, verification

    if (not planning.is_dir() or status.detached(str(planning)) or direct.active(planning)
            or state_first.active(planning) or not state.implementation_state_path(planning).is_file()):
        return None, None
    target = mutable_inputs.target_directory(planning)
    recording = state.implementation_recording_status(planning, target_dir=target)
    unproven = recording["unproven_sections"]
    note = (f"{_policy.PRODUCT}: unproven sections wait for the user's ruling: "
            + ", ".join(f"{section} ({entry.get('outcome')})" for section, entry in unproven.items()) + "."
            if unproven else None)
    # Pending records, completions status no longer counts, progress events and receipts all show work.
    worked = {*recording["pending_sections"], *recording["invalid_completed_sections"]}
    progress = _storage.progress_path(planning / "implementation")
    if progress.is_file():
        events = state.validate_implementation_progress(_storage.load_json(progress), progress).get("events", [])
        # Only a hand edit saves a section that is not text, such as a list; it names no section.
        worked.update(section for event in events
                      if isinstance(event, dict) and isinstance(section := event.get("section"), str))
    receipts = planning / "implementation" / "verification"
    if receipts.is_dir():
        worked.update(path.stem for path in receipts.glob("*.json"))
    # Status's remaining sections are the plan's unrecorded ones, so integration or mutation receipts never match.
    unrecorded = sorted(worked.intersection(recording["remaining_sections"]).difference(unproven))
    stale = []
    for section in unrecorded:
        path = verification.receipt_path(planning, section)
        if path.is_file() and verification.receipt_error(_storage.load_json(path), planning, target, section):
            stale.append(section)
    integration = verification.integration_report(planning, target)
    # The run cannot finish before the user rules, so its integration receipt waits with the unproven sections.
    if not unproven and verification.receipt_path(planning).is_file() and not integration["success"]:
        stale.append("integration")
    missing = recording["sections_recorded_complete"] and integration["outcome"] == "missing"
    # As postflight's whole-change-review gate: once every section is recorded, deferred section reviews wait for
    # whole-change rulings that declare each section.
    uncovered = (actions.whole_change_review(planning).get("uncovered_sections") or []
                 if recording["sections_recorded_complete"] else [])
    if not (unrecorded or stale or missing or uncovered):
        return None, note
    found = [*([f"unrecorded sections: {', '.join(unrecorded)}"] if unrecorded else []),
             *([f"stale receipts: {', '.join(stale)}"] if stale else []),
             *(["no final integration receipt"] if missing else []),
             *([f"whole-change rulings must declare Reviewed: {', '.join(uncovered)}"] if uncovered else [])]
    postflight = actions.implementation_commands(planning, target_dir=target)["commands"]["postflight"]
    return (f"{_policy.PRODUCT} run {planning} is not finished ({'; '.join(found)}). Record each finished section, refresh "
            f"stale receipts, then run postflight: {_output.shell_command(postflight)}"), note


# Host events.

def answer(hook: str, event: dict[str, Any], planning: Path | None) -> dict[str, Any] | None:
    """The host JSON for one event, or None for no decision and no context."""
    name = HOOKS[hook][0]
    if event.get("hook_event_name") != name:
        return None
    if hook == "permission":
        tool_input = event.get("tool_input")
        command = tool_input.get("command") if isinstance(tool_input, dict) else None
        allowed = event.get("tool_name") == "Bash" and isinstance(command, str) and allows(command)
        return {"hookSpecificOutput": {"hookEventName": name, "decision": {"behavior": "allow"}}} if allowed else None
    if planning is None or (hook == "compact" and event.get("source") != "compact"):
        return None
    if hook == "stop":
        if event.get("stop_hook_active"):
            return None
        reason, note = stop_check(planning)
        if reason:
            return {"decision": "block", "reason": f"{reason} {note}" if note else reason}
        return {"systemMessage": note} if note else None  # A warning both hosts show; the stop goes ahead.
    view = run_view(planning, check_fresh=hook == "compact")  # The scope line shows no next action.
    text = (brief_text(view) if hook == "compact" else scope_line(view)) if view else None
    return {"hookSpecificOutput": {"hookEventName": name, "additionalContext": text}} if text else None


def _answer_event(args: argparse.Namespace) -> int:
    """Exit 1 on an error, which both hosts report without blocking; never exit 2, which can block."""
    try:
        stream = getattr(sys.stdin, "buffer", None)
        raw = stream.read(INPUT_LIMIT) if stream is not None else sys.stdin.read(INPUT_LIMIT).encode("utf-8")
        event = json.loads(raw.decode("utf-8"))
        if not isinstance(event, dict):
            raise ValueError("the hook input is not a JSON object")
        planning = _storage.absolute_path_no_follow(args.planning_dir) if args.planning_dir else None
        result = answer(args.hook, event, planning)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"{_policy.PRODUCT} {args.hook} hook: {exc}", file=sys.stderr)
        return 1
    if result is not None:
        print(json.dumps(result))
    return 0


# Project settings.

def _linked(path: Path) -> bool:
    """A symbolic link, or a Windows junction; either would send the write outside the named tree."""
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == JUNCTION


def _settings_path(args: argparse.Namespace) -> Path:
    """The host's project settings file, checked for links on every component before anything reads it."""
    folder, name = SETTINGS[args.host]
    target = _storage.absolute_path_no_follow(args.target_dir)
    path = target / folder / name
    if link := next((part for part in (path, *path.parents) if _linked(part)), None):
        raise ValueError(f"{path} passes through {link}, a symbolic link or junction; pass the real project "
                         "directory, or edit the file by hand.")
    if not target.is_dir():
        raise ValueError(f"No project directory at {target}.")
    return path


def _require_run(planning: Path, next_action: str) -> None:
    if run_view(planning) is None:
        raise HookError("no-forge-run", f"No {_policy.PRODUCT} run at {planning}, so the context hooks would stay silent.",
                        next_action=next_action)


def _user_config_dirs(host: str) -> set[Path]:
    """The host's user configuration: its home default and any directory the environment names."""
    if host == "claude":
        from .hosts import claude_config_dir

        configured = claude_config_dir()
    else:
        from .codex_config import default_codex_config_path

        configured = default_codex_config_path().parent
    return {(Path.home() / SETTINGS[host][0]).resolve(), configured.resolve()}


def _load(path: Path, host: str) -> tuple[dict[str, Any], str | None]:
    """The project file and its text; refuses user config and anything but a JSON object of hook lists."""
    if path.parent.resolve() in _user_config_dirs(host):
        raise ValueError(f"{path} is your user {host} configuration; {_policy.PRODUCT} hooks go only in project files.")
    if not path.exists():
        return {}, None
    text = path.read_text(encoding="utf-8-sig")
    document = json.loads(text)
    hooks = document.get("hooks", {}) if isinstance(document, dict) else None
    if not isinstance(hooks, dict) or not all(isinstance(groups, list) for groups in hooks.values()):
        raise ValueError(f"{path} must hold a JSON object whose hooks map each event to a list.")
    return document, text


def _hook_name(handler: Any) -> str | None:
    """Forge's entries run `hooks run <hook>` through the helper; nothing else is Forge's."""
    if not isinstance(handler, dict):
        return None
    args = handler.get("args") if isinstance(handler.get("args"), list) else []
    match = ENTRY.search(" ".join(part for part in (handler.get("command"), *args) if isinstance(part, str)))
    return match[1] if match else None


def _forge_entries(document: dict[str, Any]) -> list[tuple[str, Any, dict[str, Any], str]]:
    return [(event, group.get("matcher"), handler, name)
            for event, groups in document.get("hooks", {}).items() for group in groups
            if isinstance(group, dict) and isinstance(group.get("hooks"), list)
            for handler in group["hooks"] if (name := _hook_name(handler))]


def _without_forge(document: dict[str, Any]) -> dict[str, Any]:
    if "hooks" not in document:
        return document
    hooks: dict[str, list] = {}
    for event, groups in document["hooks"].items():
        kept = []
        for group in groups:
            handlers = group.get("hooks") if isinstance(group, dict) else None
            others = [handler for handler in handlers if not _hook_name(handler)] if isinstance(handlers, list) else None
            if others is None or len(others) == len(handlers):
                kept.append(group)
            elif others:
                kept.append({**group, "hooks": others})
        if kept or not groups:
            hooks[event] = kept
    if hooks or not document["hooks"]:
        return {**document, "hooks": hooks}
    return {key: value for key, value in document.items() if key != "hooks"}


def hook_argv(hook: str, planning: Path) -> list[str]:
    argv = [_command_args.INTERPRETER, "-I", "-c", LAUNCHER, str(CLI_PATH), "hooks", "run", hook]
    return argv if hook == "permission" else [*argv, "--planning-dir", str(planning)]


def _handler(host: str, hook: str, planning: Path) -> dict[str, Any]:
    argv, timeout = hook_argv(hook, planning), HOOKS[hook][3]
    if host == "claude":  # Exec form: no shell, so no quoting on any platform.
        return {"type": "command", "command": argv[0], "args": argv[1:], "timeout": timeout}
    return {"type": "command", "command": _output.pretty_command(argv), "timeout": timeout}


def _group(host: str, hook: str, planning: Path) -> dict[str, Any]:
    matcher = HOOKS[hook][1 if host == "claude" else 2]
    return {**({"matcher": matcher} if matcher else {}), "hooks": [_handler(host, hook, planning)]}


def _publish(args: argparse.Namespace, path: Path, original: str | None, document: dict[str, Any],
             summary: dict[str, Any]) -> int:
    content = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    changed = content != original and not (original is None and not document)
    if changed and not args.dry_run:
        _storage.write_bytes(path, content.encode("utf-8"))
    return _output.print_json({"success": True, "host": args.host, "path": str(path), "dry_run": args.dry_run,
                               "written": changed and not args.dry_run, "content": content if changed else None,
                               **summary})


def install(args: argparse.Namespace) -> int:
    path = _settings_path(args)
    planning = _storage.absolute_path_no_follow(args.planning_dir)
    _require_run(planning, "pass --planning-dir the run's planning directory, the one status reads, then install again")
    document, original = _load(path, args.host)
    hooks = [hook for hook in HOOKS if hook != "stop" or args.stop_gate]
    merged = _without_forge(document)
    events = dict(merged.get("hooks", {}))
    for hook in hooks:
        events[HOOKS[hook][0]] = [*events.get(HOOKS[hook][0], []), _group(args.host, hook, planning)]
    review = ("Claude Code runs project hooks once the folder is trusted; check them with /hooks."
              if args.host == "claude" else
              "Codex skips new or changed hooks until you trust them by hash: open /hooks to review them.")
    self_test = _output.shell_command(_command_args.command("hooks", "self-test", "--host", args.host,
                                                            "--target-dir", str(path.parents[1])))
    return _publish(args, path, original, {**merged, "hooks": events}, {
        "hooks": [{"hook": hook, "event": HOOKS[hook][0], "matcher": HOOKS[hook][1 if args.host == "claude" else 2]}
                  for hook in hooks],
        "replaced_forge_entries": len(_forge_entries(document)),
        "next_steps": [review, f"Prove the hooks answer: {self_test}"]})


def uninstall(args: argparse.Namespace) -> int:
    path = _settings_path(args)
    document, original = _load(path, args.host)
    return _publish(args, path, original, _without_forge(document),
                    {"removed_forge_entries": len(_forge_entries(document))})


def _installed_plan(handler: dict[str, Any]) -> Path | None:
    """The run an installed entry reads; the probe then requires the whole entry to match a fresh render."""
    command = handler.get("command") if isinstance(handler.get("command"), str) else ""
    words = handler["args"] if isinstance(handler.get("args"), list) else (
        [quoted or bare for quoted, bare in re.findall(r'"([^"]*)"|(\S+)', command)] if os.name == "nt"
        else shlex.split(command))
    return Path(words[-1]) if len(words) > 1 and words[-2] == "--planning-dir" else None


def _probe(args: argparse.Namespace, target: Path, entry: tuple[str, Any, dict[str, Any], str]) -> dict[str, Any]:
    from . import child_process

    event, matcher, handler, hook = entry
    planning = _installed_plan(handler) if hook != "permission" else None
    expected_handler = _handler(args.host, hook, planning or Path())
    report: dict[str, Any] = {"hook": hook, "event": event, "matcher": matcher, "problems": []}
    if (event, matcher) != (HOOKS[hook][0], HOOKS[hook][1 if args.host == "claude" else 2]):
        report["problems"].append(f"registered on {event} {matcher!r}, not {HOOKS[hook][0]}")
    if handler != expected_handler or (hook != "permission" and planning is None):
        report["problems"].append(f"differs from what this {_policy.PRODUCT} installs (moved, updated or edited); "
                                  "run hooks install again")
        return {**report, "passed": False}
    helper = f'{_command_args.INTERPRETER} "{CLI_PATH}"'
    cases = {
        "permission": [{"tool_name": "Bash", "tool_input": {"command": f'{helper} status --path "{target}"'}},
                       {"tool_name": "Bash", "tool_input": {"command": f'{helper} status --path "{target}" && rm -r x'}}],
        "compact": [{"source": "compact"}, {"source": "startup"}],
        "scope": [{"prompt": f"{_policy.PRODUCT} hooks self-test"}],
        "stop": [{"stop_hook_active": False}, {"stop_hook_active": True}],
    }[hook]
    for case in cases:
        payload = {"session_id": f"{_policy.PRODUCT}-self-test", "cwd": str(target), "hook_event_name": event, **case}
        expected = answer(hook, payload, planning)
        result = child_process.execute(hook_argv(hook, planning or Path()), target, prompt=json.dumps(payload),
                                       timeout=HOOKS[hook][3])
        stdout = result["stdout"].strip()
        try:
            actual = json.loads(stdout) if stdout else None
        except ValueError:
            actual = stdout
        if result["returncode"] != 0 or actual != expected:
            report["problems"].append({"input": case, "exit_code": result["returncode"], "expected": expected,
                                       "actual": actual, "stderr": result["stderr"][-500:]})
    return {**report, "passed": not report["problems"], "checks": len(cases)}


def self_test(args: argparse.Namespace) -> int:
    path = _settings_path(args)
    document, _ = _load(path, args.host)
    entries = _forge_entries(document)
    for planning in sorted({plan for entry in entries if (plan := _installed_plan(entry[2]))}):
        _require_run(planning, "run hooks install with --planning-dir set to the run's planning directory, "
                               "then hooks self-test again")
    reports = [_probe(args, path.parents[1], entry) for entry in entries]
    missing = sorted({"permission", "compact", "scope"} - {entry[3] for entry in entries})
    success = bool(entries) and not missing and all(report["passed"] for report in reports)
    payload: dict[str, Any] = {"success": success, "host": args.host, "path": str(path), "hooks": reports,
                               "missing": missing}
    if not success:
        payload["next_action"] = "run hooks install for this project, then hooks self-test again"
    return _output.print_json(payload, 0 if success else 1)
