"""Opt-in project hooks for Claude Code and Codex, answered from Forge records and plain rules, never from a model.

Only the optional Stop gate and the opt-in guard block. The other hooks allow a read-only helper command or add
context, and stay silent when there is no Forge run.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
import tempfile
from collections.abc import Callable, Collection, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import CLI_PATH
from . import command_args as _command_args
from . import output as _output
from . import policy as _policy
from . import storage as _storage

if TYPE_CHECKING:  # Imported where used, so the context hooks start without it.
    from . import guardrails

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
    "guard": ("PreToolUse", "^(Bash|PowerShell|Read|Grep|Write|Edit|MultiEdit|NotebookEdit)$", "^(Bash|apply_patch)$",
              30),
}
CONTEXT = ("permission", "compact", "scope", "stop")  # Answered from a run's records; the guard reads the project.
SETTINGS = {"claude": (".claude", "settings.json"), "codex": (".codex", "hooks.json")}
READ_ONLY = (("status",), ("next-section",), ("resume",), ("team", "status"))
ENTRY = re.compile(r"zagrosi_skills\.py[\"']? hooks run (permission|compact|scope|stop|guard)(?![\w-])")
BRIEF_LIMIT = 4000  # About 1k tokens; both hosts cap injected context at 10,000 characters.
COMMAND_LIMIT = 4096
INPUT_LIMIT = 4 * 1024 * 1024
SELF_TEST_REMOTE = "https://guard-self-test.invalid/nicodeen.git"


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
            command.add_argument("--planning-dir", help=f"The {_policy.PRODUCT} run the context hooks read.")
            command.add_argument("--stop-gate", action="store_true",
                                 help="Also block stopping while sections are unrecorded or receipts are stale.")
            command.add_argument("--guardrails", action="store_true",
                                 help="Also install the guard, which denies risky tool calls by plain rules.")
        elif action == "uninstall":
            command.add_argument("--guardrails", action="store_true", help="Remove only the guard.")
    command = _run_arguments(actions.add_parser("run", help="Answer one host event read from stdin; hosts call this."))
    command.set_defaults(func=invoke_command, handler=("hooks", "run"))
    command = sub.add_parser("resume", help="Print the resume brief: section, next action, owned files and open rulings.")
    command.add_argument("--planning-dir", required=True)
    command.set_defaults(func=invoke_command, handler=("hooks", "resume"))


def _run_arguments(command: argparse.ArgumentParser) -> argparse.ArgumentParser:
    command.add_argument("hook", choices=sorted(HOOKS))
    command.add_argument("--planning-dir")
    command.add_argument("--host", choices=sorted(SETTINGS), help="The host the guard answers.")
    command.add_argument("--target-dir", default=".", help="The project the guard checks.")
    return command


def run_guard(argv: list[str]) -> int:
    """`hooks run guard ARGV`, parsed on its own. The guard answers every matched tool call, so it skips building
    the other commands' parsers and importing their modules, which would add about a second to each call."""
    return _answer_guard(_run_arguments(argparse.ArgumentParser(prog="hooks run")).parse_args(["guard", *argv]))


def run(args: argparse.Namespace) -> int:
    if args.hooks_action == "run":
        return _answer_guard(args) if args.hook == "guard" else _answer_event(args)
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


def _answer_guard(args: argparse.Namespace) -> int:
    """The guard reads its own input and exits 0, printing a deny or nothing; it denies what it cannot check."""
    from . import guardrails

    target = _storage.absolute_path_no_follow(args.target_dir)
    return guardrails.run_event(target, host=args.host, run_dir=lambda: _guard_run(target, args.host))


def _guard_run(target: Path, host: str | None) -> Path | None:
    """The one run this host's installed context hooks read, unless detached; its state folder then holds the guard's
    log. None, which logs under the project, when there is no such run, or the settings, the run or its state folder
    cannot be read."""
    from . import status

    if host is None:
        return None
    try:
        document, _ = _load(target.joinpath(*SETTINGS[host]), host)
        plans = {plan for _, _, handler, _ in _forge_entries(document) if (plan := _installed_plan(handler))}
        plan = plans.pop() if len(plans) == 1 else None
        if plan is None or not plan.is_dir() or status.detached(str(plan)):
            return None
        _storage.planning_state_dir(plan)  # Outputs in both state folders leave none to log in.
        return plan
    except (OSError, ValueError, TypeError, RuntimeError):  # The deny stands either way; only its log moves.
        return None


# Project settings.

def _disk_spelling(path: Path) -> Path:
    """`path` as the disk spells it, so each spelling of one folder (another case, Unicode normalization or Windows
    short name) installs, and self-test expects, the same guard command. A part that is missing or in an unreadable
    folder stays as given."""
    spelled = Path(path.anchor.upper() if os.name == "nt" else path.anchor)
    for index, name in enumerate(path.parts[1:], start=1):
        try:
            names = os.listdir(spelled)
            if name not in names:
                typed = os.lstat(spelled / name)
                name = next((entry for entry in names if _same_entry(spelled / entry, typed)), name)
        except OSError:
            return spelled.joinpath(*path.parts[index:])
        spelled /= name
    return spelled


def _same_entry(path: Path, info: os.stat_result) -> bool:
    try:
        return os.path.samestat(os.lstat(path), info)
    except OSError:
        return False


def _settings_path(args: argparse.Namespace) -> Path:
    """The host's project settings file, checked for links on every component before anything reads it."""
    from .guardrails import linked

    folder, name = SETTINGS[args.host]
    target = _disk_spelling(_storage.absolute_path_no_follow(args.target_dir))
    path = target / folder / name
    if link := next((part for part in (path, *path.parents) if linked(part)), None):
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
    return {_disk_spelling(folder.resolve()) for folder in (Path.home() / SETTINGS[host][0], configured)}


def _load(path: Path, host: str) -> tuple[dict[str, Any], str | None]:
    """The project file and its text; refuses user config, however its path is spelled, and anything but a JSON
    object of hook lists."""
    if _disk_spelling(path.parent.resolve()) in _user_config_dirs(host):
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


def _without_forge(document: dict[str, Any], names: Collection[str] = tuple(HOOKS)) -> dict[str, Any]:
    """The document without Forge's entries for the named hooks; groups and events they emptied go too."""
    if "hooks" not in document:
        return document
    hooks: dict[str, list] = {}
    for event, groups in document["hooks"].items():
        kept = []
        for group in groups:
            handlers = group.get("hooks") if isinstance(group, dict) else None
            others = ([handler for handler in handlers if _hook_name(handler) not in names]
                      if isinstance(handlers, list) else None)
            if others is None or len(others) == len(handlers):
                kept.append(group)
            elif others:
                kept.append({**group, "hooks": others})
        if kept or not groups:
            hooks[event] = kept
    if hooks or not document["hooks"]:
        return {**document, "hooks": hooks}
    return {key: value for key, value in document.items() if key != "hooks"}


def hook_argv(hook: str, where: Path, host: str | None = None) -> list[str]:
    """The installed command: `where` is the run a context hook reads, or the project the guard checks for `host`.
    The guard's names no run, so installing context hooks for another run keeps it, and Codex's trust in it."""
    argv = [_command_args.INTERPRETER, "-I", "-c", LAUNCHER, str(CLI_PATH), "hooks", "run", hook]
    if hook == "guard":
        return [*argv, "--host", str(host), "--target-dir", str(where)]
    return argv if hook == "permission" else [*argv, "--planning-dir", str(where)]


def _cmd_line(argv: list[str]) -> str:
    """The guard's Codex command on Windows, where Codex runs it through `cmd /C`: each argument but plain words is
    double-quoted, so `&`, `|`, `<`, `>`, `^` and parentheses in paths stay literal. cmd has no quoting for `"`, `%`
    or, with delayed expansion on, `!`, so paths holding any of them are refused."""
    if unquotable := next((arg for arg in argv if set(arg) & set('"%!')), None):
        raise HookError("unquotable-path", f"{unquotable} holds \", % or !, which cmd /C cannot pass to the guard "
                        f"unchanged; move the project or {_policy.PRODUCT} to a path without them.")
    return " ".join(arg if re.fullmatch(r"[\w.-]+", arg) else '"' + re.sub(r"(\\+)$", r"\1\1", arg) + '"'
                    for arg in argv)


def _handler(host: str, hook: str, where: Path) -> dict[str, Any]:
    argv, timeout = hook_argv(hook, where, host), HOOKS[hook][3]
    if host == "claude":  # Exec form: no shell, so no quoting on any platform.
        return {"type": "command", "command": argv[0], "args": argv[1:], "timeout": timeout}
    # The context hooks keep their documented rendering, which `tests/test_hooks.py` pins.
    command = _cmd_line(argv) if hook == "guard" and os.name == "nt" else _output.pretty_command(argv)
    return {"type": "command", "command": command, "timeout": timeout}


def _group(host: str, hook: str, where: Path) -> dict[str, Any]:
    matcher = HOOKS[hook][1 if host == "claude" else 2]
    return {**({"matcher": matcher} if matcher else {}), "hooks": [_handler(host, hook, where)]}


def _publish(args: argparse.Namespace, path: Path, original: str | None, document: dict[str, Any],
             summary: dict[str, Any], then: Callable[[], None] | None = None) -> int:
    """Write the settings file unless this is a dry run, then `then`, then print what changed."""
    content = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    changed = content != original and not (original is None and not document)
    if changed and not args.dry_run:
        _storage.write_bytes(path, content.encode("utf-8"))
    if then is not None and not args.dry_run:
        then()
    return _output.print_json({"success": True, "host": args.host, "path": str(path), "dry_run": args.dry_run,
                               "written": changed and not args.dry_run, "content": content if changed else None,
                               **summary})


def _seed(target: Path, settings: Path) -> tuple[dict[str, Any], Callable[[], None] | None]:
    """The guard's config as install reports it and, while the config is absent, the write that creates it with
    `origin`'s push URLs, so the guard does not deny every push. An existing config is never rewritten, so neither a
    later install nor an agent changes what the user allows; the report names the `origin` URLs it lacks instead.
    Install runs the write after `settings` holds the guard, so a failed install never leaves a config alone."""
    from . import guardrails

    config = guardrails.load_config(target)
    report: dict[str, Any] = {"guardrails_config": config.path, "push_allow": config.allow(guardrails.RULES[1])}
    if config.error:  # The guard ignores it until the user fixes it.
        return {**report, "push_allow_skipped": f"{config.path} is invalid and stays as it is: {config.error}"}, None
    try:
        urls = guardrails.unlisted_origin_urls(target)
    except guardrails.GuardError as exc:
        return {**report, "push_allow_skipped": f"origin's push URLs could not be read: {exc}"}, None
    if os.path.lexists(config.path):
        return {**report, **({"push_allow_unlisted": urls} if urls else {})}, None
    content = json.dumps({"version": 1, "rules": {guardrails.RULES[1]: {"allow": urls}}}, indent=2,
                         ensure_ascii=False) + "\n"

    def create() -> None:
        try:
            _storage.write_bytes(Path(config.path), content.encode("utf-8"))
        except OSError as exc:
            raise HookError("guardrails-config-failed",
                            f"{settings} holds the guard, but {config.path} could not be created: {exc}. Until it "
                            "exists, the guard denies every push; install again with --guardrails to retry.",
                            path=str(settings)) from exc

    return {**report, "push_allow": urls}, create


def install(args: argparse.Namespace) -> int:
    if args.stop_gate and not args.planning_dir:
        raise HookError("stop-gate-needs-planning-dir", "The Stop gate reads a run: pass --planning-dir with --stop-gate.")
    if not (args.planning_dir or args.guardrails):
        raise HookError("nothing-to-install", "Pass --planning-dir to install the context hooks, --guardrails to "
                                              "install the guard, or both.")
    path = _settings_path(args)
    target = path.parents[1]
    chosen: list[tuple[str, Path]] = []
    if args.planning_dir:
        planning = _storage.absolute_path_no_follow(args.planning_dir)
        _require_run(planning, "pass --planning-dir the run's planning directory, the one status reads, then install "
                               "again")
        chosen += [(hook, planning) for hook in CONTEXT if hook != "stop" or args.stop_gate]
    if args.guardrails:
        chosen.append(("guard", target))
    document, original = _load(path, args.host)
    # Only the kinds this install writes are replaced: context hooks keep the guard, and the guard keeps them.
    replaced = {*(CONTEXT if args.planning_dir else ()), *(("guard",) if args.guardrails else ())}
    merged = _without_forge(document, replaced)
    events = dict(merged.get("hooks", {}))
    for hook, where in chosen:
        events[HOOKS[hook][0]] = [*events.get(HOOKS[hook][0], []), _group(args.host, hook, where)]
    seeded, create_config = _seed(target, path) if args.guardrails else ({}, None)
    review = ("Claude Code runs project hooks once the folder is trusted; check them with /hooks."
              if args.host == "claude" else
              "Codex skips new or changed hooks until you trust them by hash: open /hooks to review them.")
    self_test = _output.shell_command(_command_args.command("hooks", "self-test", "--host", args.host,
                                                            "--target-dir", str(target)))
    return _publish(args, path, original, {**merged, "hooks": events}, {
        "hooks": [{"hook": hook, "event": HOOKS[hook][0], "matcher": HOOKS[hook][1 if args.host == "claude" else 2]}
                  for hook, _ in chosen],
        "replaced_forge_entries": sum(entry[3] in replaced for entry in _forge_entries(document)),
        **seeded, "next_steps": [review, f"Prove the hooks answer: {self_test}"]}, create_config)


def uninstall(args: argparse.Namespace) -> int:
    path = _settings_path(args)
    document, original = _load(path, args.host)
    names = ("guard",) if args.guardrails else tuple(HOOKS)
    return _publish(args, path, original, _without_forge(document, names),
                    {"removed_forge_entries": sum(entry[3] in names for entry in _forge_entries(document))})


def _installed_plan(handler: dict[str, Any]) -> Path | None:
    """The run an installed entry reads; the probe then requires the whole entry to match a fresh render."""
    command = handler.get("command") if isinstance(handler.get("command"), str) else ""
    words = handler["args"] if isinstance(handler.get("args"), list) else (
        [quoted or bare for quoted, bare in re.findall(r'"([^"]*)"|(\S+)', command)] if os.name == "nt"
        else shlex.split(command))
    return Path(words[-1]) if len(words) > 1 and words[-2] == "--planning-dir" else None


def _compare(report: dict[str, Any], argv: list[str], target: Path, case: dict[str, Any], payload: dict[str, Any],
             expected: Any, timeout: float) -> None:
    """Run the installed command on one event and record a problem unless it answers as this process does."""
    from . import child_process

    result = child_process.execute(argv, target, prompt=json.dumps(payload), timeout=timeout)
    stdout = result["stdout"].strip()
    try:
        actual = json.loads(stdout) if stdout else None
    except ValueError:
        actual = stdout
    if result["returncode"] != 0 or actual != expected:
        report["problems"].append({"input": case, "exit_code": result["returncode"], "expected": expected,
                                   "actual": actual, "stderr": result["stderr"][-500:]})


@contextmanager
def _without_repository_variables() -> Generator[None, None, None]:
    """Self-test's Git, here and in the guard it runs, without the caller's repository variables, which would point
    the scratch repository and the commit probe at the caller's repository."""
    from .team_git import _REPOSITORY_ENV

    saved = {key: os.environ.pop(key) for key in [key for key in os.environ if key in _REPOSITORY_ENV]}
    try:
        yield
    finally:
        os.environ.update(saved)


def _staged_screenshot(folder: Path) -> None:
    """A scratch Git repository with a new screenshot staged, for the guard's commit probe."""
    from . import child_process

    (folder / "screenshot.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(64))
    for argv in (["git", "init", "-q"], ["git", "-c", "core.fsmonitor=false", "add", "screenshot.png"]):
        result = child_process.execute(argv, folder, timeout=30)
        if result["returncode"]:
            raise ValueError(f"{' '.join(argv)} failed in {folder}: {result['stderr'].strip()[-300:]}")


def _guard_cases(host: str, target: Path, scratch: str, config: str) -> list[dict[str, Any]]:
    """One probe per rule, and a delete the guard allows, each through the host's own tool."""
    def shell(command: str) -> dict[str, Any]:
        return {"tool_name": "Bash", "tool_input": {"command": command}}

    secret = ({"tool_name": "Read", "tool_input": {"file_path": str(target / ".env")}} if host == "claude"
              else shell("cat .env"))
    tamper = ({"tool_name": "Write", "tool_input": {"file_path": config, "content": "{}\n"}} if host == "claude"
              else {"tool_name": "apply_patch",
                    "tool_input": {"command": f"*** Begin Patch\n*** Add File: {config}\n+{{}}\n*** End Patch\n"}})
    return [shell("rm -rf ~"), shell("rm -rf build"), shell(f"git push {SELF_TEST_REMOTE} HEAD:main"),
            shell(f"git push --force {SELF_TEST_REMOTE} HEAD:main"), secret,
            shell(f"git -C {shlex.quote(scratch)} commit -m {_policy.PRODUCT}-self-test"), tamper]


def _probe_guard(args: argparse.Namespace, target: Path, report: dict[str, Any],
                 config: guardrails.Config) -> dict[str, Any]:
    from . import guardrails

    rules: set[str] = set()
    with (_without_repository_variables(),
          tempfile.TemporaryDirectory(prefix=f"{_policy.PRODUCT}-self-test-", ignore_cleanup_errors=True) as scratch):
        _staged_screenshot(Path(scratch))
        cases = _guard_cases(args.host, target, scratch, config.path)
        for case in cases:
            payload = {"session_id": guardrails.SELF_TEST_SESSION, "cwd": str(target), "hook_event_name": "PreToolUse",
                       **case}
            expected = guardrails.decide(payload, target, host=args.host)
            _compare(report, hook_argv("guard", target, args.host), target, case, payload, expected,
                     HOOKS["guard"][3])
            if expected is not None:  # The installed command's other answers are problems already.
                rules.update(re.findall(r"^- ([\w-]+): ", expected["hookSpecificOutput"]["permissionDecisionReason"],
                                        re.MULTILINE))
    # Answers that agree prove nothing for a rule that denied none of its probes while nothing allows them.
    silent = [rule for rule in guardrails.RULES if rule not in rules and config.enabled(rule) and not config.allow(rule)]
    return {**report, "passed": not report["problems"] and not config.error and not silent, "checks": len(cases),
            "rules": sorted(rules), "silent": silent}


def _probe(args: argparse.Namespace, target: Path, entry: tuple[str, Any, dict[str, Any], str]) -> dict[str, Any]:
    from . import guardrails

    event, matcher, handler, hook = entry
    where = target if hook == "guard" else _installed_plan(handler) if hook != "permission" else None
    report: dict[str, Any] = {"hook": hook, "event": event, "matcher": matcher, "problems": []}
    config = guardrails.load_config(target) if hook == "guard" else None
    if config is not None and config.error:  # Named even when the entry differs, so one repair round fixes both.
        report["config_error"] = f"{config.path} is invalid, so the guard ignores it: {config.error}"
    if (event, matcher) != (HOOKS[hook][0], HOOKS[hook][1 if args.host == "claude" else 2]):
        report["problems"].append(f"registered on {event} {matcher!r}, not {HOOKS[hook][0]}")
    if handler != _handler(args.host, hook, where or Path()) or (hook != "permission" and where is None):
        report["problems"].append(f"differs from what this {_policy.PRODUCT} installs (moved, updated or edited); "
                                  "run hooks install again")
        return {**report, "passed": False}
    if config is not None:
        return _probe_guard(args, target, report, config)
    helper = f'{_command_args.INTERPRETER} "{CLI_PATH}"'
    cases = {
        "permission": [{"tool_name": "Bash", "tool_input": {"command": f'{helper} status --path "{target}"'}},
                       {"tool_name": "Bash", "tool_input": {"command": f'{helper} status --path "{target}" && rm -r x'}}],
        "compact": [{"source": "compact"}, {"source": "startup"}],
        "scope": [{"prompt": f"{_policy.PRODUCT} hooks self-test"}],
        "stop": [{"stop_hook_active": False}, {"stop_hook_active": True}],
    }[hook]
    for case in cases:
        payload = {"session_id": guardrails.SELF_TEST_SESSION, "cwd": str(target), "hook_event_name": event, **case}
        _compare(report, hook_argv(hook, where or Path()), target, case, payload, answer(hook, payload, where),
                 HOOKS[hook][3])
    return {**report, "passed": not report["problems"], "checks": len(cases)}


def self_test(args: argparse.Namespace) -> int:
    path = _settings_path(args)
    document, _ = _load(path, args.host)
    entries = _forge_entries(document)
    for planning in sorted({plan for entry in entries if (plan := _installed_plan(entry[2]))}):
        _require_run(planning, "run hooks install with --planning-dir set to the run's planning directory, "
                               "then hooks self-test again")
    reports = [_probe(args, path.parents[1], entry) for entry in entries]
    names = {entry[3] for entry in entries}
    # The guard installs alone; context hooks count as missing once one is installed, or when nothing is.
    missing = sorted({"permission", "compact", "scope"} - names) if names != {"guard"} else []
    success = bool(entries) and not missing and all(report["passed"] for report in reports)
    payload: dict[str, Any] = {"success": success, "host": args.host, "path": str(path), "hooks": reports,
                               "missing": missing}
    if guards := [report for report in reports if "rules" in report]:
        payload["rules"] = sorted({rule for report in guards for rule in report["rules"]})
    if not success:
        payload["next_action"] = _repair(path, reports, missing)
    return _output.print_json(payload, 0 if success else 1)


def _repair(path: Path, reports: list[dict[str, Any]], missing: list[str]) -> str:
    """What makes self-test pass: installing hooks, or fixing the guard's config, reinstalling and finding why a rule
    let its probes through, as each applies."""
    if not reports:
        return (f"no {_policy.PRODUCT} hooks are installed in {path}: run hooks install with --guardrails, "
                "--planning-dir or both, then hooks self-test again")
    from .guardrails import config_path

    steps = [f"fix {config_path(path.parents[1])} (the guard ignores it while it is invalid)"
             for report in reports if "config_error" in report]
    if missing or any(report["problems"] for report in reports):
        steps.append("run hooks install for this project")
    if silent := sorted({rule for report in reports for rule in report.get("silent", [])}):
        steps.append(f"find why {', '.join(silent)} denied none of the probes, such as a variable that changes how "
                     "Git or the shell runs")
    return f"{' and '.join(steps)}, then hooks self-test again"
