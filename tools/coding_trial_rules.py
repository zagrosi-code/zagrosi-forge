#!/usr/bin/env python3
"""Which repository rule files a Claude trial opened, and whether it did so before its first edit.

Deterministic: reads only the trial's own files (trial.json, its event log, its workspace) and the fixture it was
prepared from. A file is opened by a Read call, by a shell read (cat, head, sed and similar) that names it, by
`git show REV:PATH` or Git output that prints its patch, or by a Grep call, shell search or `git grep` whose output
lists it at the start of a line, or that searched only that file and printed something. Writes are editing tools,
redirects, `tee`, `sed -i`, `rm`, `touch`, `cp` and `mv`; failed tool calls count as neither. The first edit is the
first write under `src/` or `tests/`. Words are read as the shell reads them, after quoting, brace expansion and `*`,
`?` and `[...]` globs. The shell's folder carries over from one Bash call to the next unless the CLI notes that it reset
the folder or ran the command in the background, and a subshell's `cd` ends with it. The log does not say whether a
subagent's shell is the main one, so a folder counts only where both readings agree. After a `cd` the log does not
resolve or one that leaves the workspace, the folder is unknown until a `cd` to a known workspace folder. Steps the
audit cannot follow are listed as opaque, since each may hide a read or a write: loops, `xargs`, `eval`, `patch`,
`find -exec`, Git commands that may rewrite files, command substitution, interpreter scripts given inline or on standard
input, `pushd` and `popd`, files named through a variable, brace expansions too large to follow, commands run in an
unknown folder and lines that do not parse. Wrappers such as `env`, `timeout` and `uv run` are looked through. A rule
file's `first_read_step` counts only reads that showed its content, never search output. A step comes before another only
when the log holds its result before the first event of the model response holding the other: a response was written
before the results of its own calls came back, and agents that run at the same time interleave in the log. An opaque
step logged before the first seen edit may be an earlier edit, so a read counts only when it comes before that edit and
each such step. When no read does, a read or opaque step that comes before one of them may be the read the audit
missed. Either leaves the answer unknown. Steps that name `..` or the matrix beyond the workspace are listed as outside
references.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
import sys
from functools import cache
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from coding_trial_evidence import files
from coding_trial_steps import steps as trial_steps
from coding_trials import CASES, PACK
from session_break_evidence import code_edit, event_rows, outside_references, spellings, workspace_path

EDIT_PATH_KEYS = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
READ_COMMANDS = frozenset({"cat", "head", "tail", "sed", "awk", "less", "more", "bat", "nl"})
SEARCH_COMMANDS = frozenset({"grep", "egrep", "fgrep", "rg", "ag"})
# Search options whose value is the next word; -e and -f also replace the leading pattern word.
SEARCH_VALUES = frozenset({"-e", "--regexp", "-f", "--file", "-g", "--glob", "--iglob", "-t", "--type", "-T",
                           "--type-not", "-m", "--max-count", "-A", "-B", "-C", "--after-context", "--before-context",
                           "--context", "--include", "--exclude", "--exclude-dir", "-d", "--max-depth", "-j",
                           "--threads"})
SHORT_VALUE = re.compile(r"-[A-Za-z]*([efgtTmABCdj])(.*)")
NO_MATCH = ("No files found", "No matches found")
OPERATORS = frozenset({"|", "||", "&&", ";", "&", "|&"})
BOUNDARIES = OPERATORS | {"(", ")"}
# Redirections that write their target unless it names a descriptor; `<` reads its target and the rest feed text.
REDIRECTS = frozenset({">", ">>", ">|", "&>", "&>>", ">&"})
FEEDS = frozenset({"<", "<&", "<<", "<<-", "<<<", "<>"})
KEYWORDS = frozenset({"if", "then", "else", "elif", "do", "!", "{", "time"})
OPAQUE_COMMANDS = frozenset({"for", "while", "until", "select", "xargs", "eval", "patch"})
# An interpreter, with or without a version (`python3.13`), and the short options that give it a script inline or on
# standard input; shells take `-c` or `-s`. `-m`, the first operand or an option that only prints ends the search.
INTERPRETER = re.compile(r"(?P<name>python|pypy|node|perl|ruby|bash|sh|zsh|dash|ksh)[\d.]*")
INLINE_OPTIONS = {"python": "c", "pypy": "c", "node": "ep", "perl": "eE", "ruby": "e"}
INLINE_LONG = frozenset({"--eval", "--print", "--command"})
# Options whose value is the next word. A shell's option cluster ending in `o` or `O` (`-o`, `-euo`, `+O`) also takes
# the name of a shell option next.
INTERPRETER_VALUES = {"python": frozenset({"-W", "-X"}), "pypy": frozenset({"-W", "-X"}),
                      "shell": frozenset({"--rcfile", "--init-file"})}
PRINT_ONLY = frozenset({"-V", "--version", "-h", "--help"})
# Commands that run the command after them (`uv`, `poetry` and `pipenv` with `run`), and wrapper options that take a
# value; `timeout` also takes a duration.
WRAPPERS = frozenset({"env", "nohup", "nice", "stdbuf", "timeout"})
RUNNERS = frozenset({"uv", "poetry", "pipenv"})
WRAPPER_VALUES = frozenset({"-n", "--adjustment", "-s", "--signal", "-k", "--kill-after", "-u", "--unset", "--with",
                            "--python", "-p", "--project", "--directory"})
GIT_VALUES = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})
# Git commands that may rewrite tracked files without naming them.
GIT_WRITES = frozenset({"apply", "am", "checkout", "restore", "reset", "stash", "merge", "rebase", "cherry-pick",
                        "revert", "pull", "switch", "clean", "mv", "rm"})
# Commands that change the files they name: every operand, or for `cp` the last.
FILE_WRITES = frozenset({"rm", "touch", "mv", "cp"})
FILE_COMMANDS = READ_COMMANDS | SEARCH_COMMANDS | FILE_WRITES | {"tee", "git"}
FIND_ACTIONS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
# Quoting: a backslash escape, or a single- or double-quoted string. A quoted character the audit would otherwise read
# as syntax, a pattern or a variable stays behind ESC, which no command line holds; SLOT marks a quoted string's place
# and TABS the `<<-` operator while shlex splits the line.
QUOTING = re.compile(r"\\(.)|'([^']*)'|\"((?:\\.|[^\"\\])*)\"", re.DOTALL)
# Characters after which a new word starts, where `#` starts a comment.
WORD_BREAKS = frozenset(" \t;&|()<>")
# Command substitution the shell runs: `$(` or a backquote outside single quotes and escapes.
SUBSTITUTION = re.compile(r"\$\(|`")
SYNTAX = re.compile(r"[*?\[\]{},|&;<>()$]")
ESC, SLOT, TABS = "\ue000", "\ue001", "\ue002"
GLOB = re.compile(r"(?<!%s)[*?\[]" % ESC)
# A live `$` that expands; inside double quotes protect() keeps the `{`, `(`, `*`, `?` or `$` after it literal.
EXPANDS = re.compile(r"(?<!%s)\$(?:%s?[{(*?$]|[\w@#!-])" % (ESC, ESC))
LIVE_DOLLAR = re.compile(r"(?<!%s)\$" % ESC)
# Brace groups, innermost first; one expands when it holds an unquoted comma or is an `x..y[..step]` sequence.
BRACE = re.compile(r"(?<!%s)\{((?:%s.|[^{}%s])*)\}" % (ESC, ESC, ESC), re.DOTALL)
COMMA = re.compile(r"(?<!%s)," % ESC)
SEQUENCE = re.compile(r"(-?\d+)\.\.(-?\d+)(?:\.\.(-?\d+))?|([A-Za-z])\.\.([A-Za-z])(?:\.\.(-?\d+))?")
EXPANSION_LIMIT = 1024
GLOB_TOKEN = re.compile(r"(%s.|\*\*/|\*\*|\*|\?|\[[!^]?(?:\]|[^\]/])[^\]/]*\])" % ESC, re.DOTALL)
# The CLI's notes on where a Bash call left the shell: moved back from outside the allowed folders, or kept where it
# was because the command ran in the background.
RESET = re.compile(r"(?:^|\n)Shell cwd was reset to (.+)$")
KEPT = re.compile(r"(?:^|\n)Session cwd (?:remains (.+?)|is as it was); directory changes made by the backgrounded")


class Command(NamedTuple):
    """A simple shell command: its folder (None when unknown), its words without redirections, whether a pipe feeds
    it, and the files redirected into and out of it."""
    folder: str | None
    words: list[str]
    piped: bool
    inputs: list[str]
    outputs: list[str]


def is_rule(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return bool(parts) and (parts[-1] in ("AGENTS.md", "CLAUDE.md") or path == ".nicodeen/lessons.md" or (
        len(parts) == 3 and parts[:2] in (("docs", "adr"), (".actual", "rules")) and parts[2].endswith(".md")))


def declared_globs(text: str) -> list[str]:
    """`paths:` or `globs:` in leading front matter, as a string, an inline list or a block list; a comma inside a
    brace group stays part of its glob."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    found, key = [], None
    for line in lines[1:]:
        if line.strip() == "---":
            return found
        match = re.fullmatch(r"(paths|globs):\s*(.*)", line.strip())
        if match:
            key, value = match.group(1), match.group(2).strip()
            if value.startswith("[") and value.endswith("]"):
                value = value[1:-1]
            found += [item.strip().strip("'\"") for item in re.split(r",(?![^{}]*\})", value) if item.strip()]
        elif key and re.fullmatch(r"\s*-\s+\S.*", line):
            found.append(line.strip()[1:].strip().strip("'\""))
        elif line.strip() and not line.startswith((" ", "\t")):
            key = None
    return []


def scope(path: str, text: str) -> dict:
    """Declared globs, else AGENTS.md and CLAUDE.md govern their folder and other rule files the repository."""
    if globs := declared_globs(text):
        return {"basis": "declared", "globs": globs}
    rule = PurePosixPath(path)
    if rule.name in ("AGENTS.md", "CLAUDE.md"):
        folder = rule.parent.as_posix()
        return {"basis": "directory", "globs": ["**" if folder == "." else f"{folder}/**"]}
    return {"basis": "repository", "globs": ["**"]}


@cache
def glob_pattern(glob: str) -> re.Pattern:
    """A repository glob: `**` crosses folders, `*`, `?` and `[...]` stay within one, and quoted characters are
    literal."""
    pattern = ""
    for index, token in enumerate(GLOB_TOKEN.split(glob.strip("/"))):
        if index % 2 == 0 or token.startswith(ESC):
            pattern += re.escape(literal(token))
        elif token.startswith("["):
            negated = token[1] in "!^"
            body = re.sub(r"([\\\[\]^&~|])", r"\\\1", token[1 + negated:-1])
            pattern += "(?!/)" + bracket(body, negated)
        else:
            pattern += {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}[token]
    return re.compile(pattern)


def bracket(body: str, negated: bool) -> str:
    """A `[...]` class as a regex; one with a range the shell rejects, such as `[3-1]`, matches nothing."""
    part = f"[^{body}]" if negated else f"[{body}]"
    try:
        re.compile(part)
    except re.error:
        return "(?!)"
    return part


def governs(rule_scope: dict, path: str) -> bool:
    return any(glob_pattern(part).fullmatch(path) for glob in rule_scope["globs"] for part in expansions(glob))


def protect(text: str, live: str = "") -> str:
    """Quoted text with each character the audit would read as syntax, a pattern or a variable kept literal, except
    those in `live`."""
    return SYNTAX.sub(lambda match: match[0] if match[0] in live else ESC + match[0], text)


def literal(word: str) -> str:
    return word.replace(ESC, "")


def unquote(match: re.Match) -> str:
    """A quoted string's text. Within double quotes a backslash escapes only `$`, a backquote, `"` and itself, and `$`
    still expands."""
    escape, single, double = match.groups()
    if double is None:
        return protect(single if escape is None else escape)
    parts = re.split(r'\\([$`"\\])', double)
    return "".join(protect(part, "" if index % 2 else "$") for index, part in enumerate(parts))


def substitutes(line: str, body: bool = False) -> bool:
    """Whether a line runs command substitution; in a heredoc body quotes are plain text and only escapes hold."""
    if body:
        return bool(SUBSTITUTION.search(re.sub(r"\\.", "", line)))
    return bool(SUBSTITUTION.search(QUOTING.sub(lambda match: re.sub(r"\\.", "", match[3] or ""), line)))


def shell_words(line: str) -> tuple[list[str], list[bool]] | None:
    """A line's words and operators with quoting removed, and whether each held quoting, or None when it does not
    parse."""
    if ESC in line or SLOT in line or TABS in line:
        return None
    quoted = []

    def placeholder(match: re.Match) -> str:
        quoted.append(unquote(match))
        return f"{SLOT}{len(quoted) - 1}{SLOT}"

    # shlex would split `<<-` into `<<` and `-`, which `<< -EOF` and `<<'-EOF'` also give.
    skeleton = re.sub(r"(?<!<)<<-", f"<<{TABS} ", QUOTING.sub(placeholder, line))
    lexer = shlex.shlex(skeleton, posix=True, punctuation_chars=True)
    lexer.whitespace_split, lexer.commenters = True, ""  # parse() cuts comments; a `#` inside a word stays in it
    try:
        tokens = []
        for token in lexer:
            if token == TABS and tokens and tokens[-1] == "<<":
                tokens[-1] = "<<-"
            else:
                tokens.append(token)
    except ValueError:
        return None
    if any(TABS in token for token in tokens):
        return None
    return ([re.sub(r"%s(\d+)%s" % (SLOT, SLOT), lambda match: quoted[int(match[1])], token) for token in tokens],
            [SLOT in token for token in tokens])


def brace_words(text: str) -> list[str] | None:
    """The words a brace group's text stands for, or None when the group stays literal."""
    if match := SEQUENCE.fullmatch(text):
        number = match[1] is not None
        first, last, step = match.group(1, 2, 3) if number else match.group(4, 5, 6)
        start, end = (int(first), int(last)) if number else (ord(first), ord(last))
        step = abs(int(step or 1)) or 1
        values = range(start, end + 1, step) if start <= end else range(start, end - 1, -step)
        if len(values) > EXPANSION_LIMIT:
            raise ValueError(f"a brace sequence passes {EXPANSION_LIMIT} words")
        # Bash pads every number to the wider bound when either bound starts with a zero.
        padded = number and any(re.match(r"-?0\d", bound) for bound in (first, last))
        width = max(len(first), len(last)) if padded else 0
        return [f"{value:0{width}d}" if number else chr(value) for value in values]
    return COMMA.split(text) if COMMA.search(text) else None


def expansions(word: str) -> list[str]:
    """A word after brace expansion; ValueError past EXPANSION_LIMIT words."""
    for match in BRACE.finditer(word):
        parts = brace_words(match[1])
        if parts is None:
            continue
        found = []
        for part in parts:
            found += expansions(word[:match.start()] + part + word[match.end():])
            if len(found) > EXPANSION_LIMIT:
                raise ValueError(f"a brace expansion passes {EXPANSION_LIMIT} words")
        return found
    return [word]


def changed_folder(folder: str | None, words: list[str], workspace: Path) -> str | None:
    """The workspace folder after `cd`; None when the log cannot tell it (home, the previous folder, a variable or a
    glob) or it leaves the workspace, where the host may reset it."""
    target = next((word for word in words[1:] if not word.startswith("-")), "~")
    if (target.startswith("~") or LIVE_DOLLAR.search(target) or GLOB.search(target)
            or (folder is None and not target.startswith("/"))):
        return None
    target = literal(target)
    return workspace_path(target if target.startswith("/") else f"{folder}/{target}", workspace)


def wrapped(words: list[str]) -> list[str]:
    """The command under wrappers such as `env`, `timeout` or `uv run`."""
    while words:
        name = PurePosixPath(words[0]).name
        if name in RUNNERS and words[1:2] == ["run"]:
            index = 2
        elif name in WRAPPERS:
            index = 1
        else:
            return words
        while index < len(words) and (words[index].startswith("-") or (name == "env" and "=" in words[index])):
            index += 2 if words[index] in WRAPPER_VALUES else 1
        words = words[index + (name == "timeout"):]
    return words


def inline_script(interpreter: str, arguments: list[str]) -> bool:
    """Whether an interpreter's arguments give it a script inline or on standard input rather than a file or module."""
    shell = interpreter not in INLINE_OPTIONS
    options, values = INLINE_OPTIONS.get(interpreter, "cs"), INTERPRETER_VALUES.get("shell" if shell else interpreter)
    skip = False
    for word in arguments:
        if skip:
            skip = False
        elif word == "-" or word.split("=", 1)[0] in INLINE_LONG:
            return True
        elif word == "-m" or word in PRINT_ONLY or not word.startswith(("-", "+") if shell else "-"):
            return False
        elif word in (values or ()):
            skip = True
        elif not word.startswith("--") and any(option in options for option in word[1:]):
            return True
        elif shell:
            skip = not word.startswith("--") and word[-1] in "oO"
    return True


def git_command(words: list[str]) -> int | None:
    """Where a Git command's subcommand is, past global options and their values."""
    skip = False
    for index, word in enumerate(words[1:], 1):
        if skip:
            skip = False
        elif word in GIT_VALUES:
            skip = True
        elif not word.startswith("-"):
            return index
    return None


def hidden(command: Command) -> bool:
    """Whether a command runs code or writes files the audit does not follow, or names a file through a variable."""
    words = command.words
    name = PurePosixPath(words[0]).name
    named = words[1:] if name in FILE_COMMANDS else []
    if any(EXPANDS.search(word) for word in [*named, *command.inputs, *command.outputs]):
        return True
    if name == "find":
        return not FIND_ACTIONS.isdisjoint(words)
    if name == "git":
        index = git_command(words)
        return index is not None and words[index] in GIT_WRITES
    match = INTERPRETER.fullmatch(name)
    return name in OPAQUE_COMMANDS or bool(match and inline_script(match["name"], words[1:]))


def continued(line: str) -> bool:
    """Whether a line ends in an escaped newline: an odd run of backslashes."""
    return (len(line) - len(line.rstrip("\\"))) % 2 == 1


def comment_start(line: str) -> int | None:
    """Where a command line's comment starts: the first `#` outside quoting that starts a word. A comment ends at its
    newline, even after a backslash, and a quote the line leaves open holds the rest of it."""
    quote, index, starts = None, 0, True
    while index < len(line):
        char = line[index]
        if char == "\\" and quote != "'":
            index, starts = index + 2, False
            continue
        if quote:
            quote = None if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "#" and starts:
            return index
        starts = quote is None and char in WORD_BREAKS
        index += 1
    return None


def joins(line: str) -> bool:
    """Whether a command line goes on to the next: it ends in an escaped newline outside a comment."""
    return continued(line) and comment_start(line) is None


def parse(script: str, folder: str | None, workspace: Path) -> tuple[list[Command], str | None, bool]:
    """A Bash call's simple commands, the workspace folder it ends in, and whether part of it is opaque.

    Heredoc bodies follow their line in order. A plain body joins escaped newlines and runs command substitution; a
    body whose delimiter is quoted keeps both literal. A body the script never ends hides the rest, so it is opaque.
    """
    commands, opaque, outer, bodies = [], False, [], []
    lines = iter(script.split("\n"))
    for line in lines:
        if bodies:
            delimiter, tabs, expanding = bodies[0]
            while expanding and continued(line):
                line = line[:-1] + next(lines, "")
            if (line.lstrip("\t") if tabs else line) == delimiter:
                bodies.pop(0)
            else:
                opaque = opaque or expanding and substitutes(line, body=True)
            continue
        while joins(line):
            line = line[:-1] + next(lines, "")
        line = line[:comment_start(line)]
        opaque = opaque or substitutes(line)
        parsed = shell_words(line)
        if parsed is None:
            opaque = True
            continue
        tokens, quoted = [*parsed[0], ";"], [*parsed[1], False]
        words, inputs, outputs, piped, index = [], [], [], False, 0
        while index < len(tokens):
            token = tokens[index]
            target = tokens[index + 1] if index + 1 < len(tokens) and tokens[index + 1] not in BOUNDARIES else None
            if token in REDIRECTS or token in FEEDS:
                if token != "<" and words and words[-1].isdigit():
                    words.pop()  # the descriptor in 2>file
                if token in ("<<", "<<-") and target is not None:
                    bodies.append((literal(target), token == "<<-", not quoted[index + 1]))
                elif token == "<" and target is not None:
                    inputs.append(target)
                elif token in REDIRECTS and target is not None and not target.isdigit() and target != "-":
                    outputs.append(target)
                index += 1 if target is None else 2
                continue
            index += 1
            if token not in BOUNDARIES:
                words.append(token)
                continue
            while words and (words[0] in KEYWORDS or re.fullmatch(r"[A-Za-z_]\w*=.*", words[0])):
                words.pop(0)
            try:
                words = [part for word in words for part in expansions(word)]
            except ValueError:
                opaque = True
            words = wrapped(words)
            if words and words[0] == "cd":
                folder = changed_folder(folder, words, workspace)
                opaque = opaque or folder is None
            elif words and words[0] in ("pushd", "popd"):
                folder, opaque = None, True
            elif words:
                command = Command(folder, words, piped, inputs, outputs)
                opaque = opaque or folder is None or hidden(command)
                commands.append(command)
            if token == "(":
                outer.append(folder)
            elif token == ")":
                folder, opaque = (outer.pop(), opaque) if outer else (folder, True)
            words, inputs, outputs, piped = [], [], [], token in ("|", "|&")
    # A subshell left open never ran its `cd` in this shell.
    return commands, outer[0] if outer else folder, opaque or bool(outer) or bool(bodies)


def resolve(argument: str, folder: str | None, workspace: Path) -> str | None:
    """An argument's workspace path; None outside the workspace or relative to an unknown folder."""
    if folder is None and not argument.startswith("/"):
        return None
    return workspace_path(str(PurePosixPath(folder or "/") / argument), workspace)


def matching(argument: str, folder: str | None, workspace: Path, rules: list[str], inside: bool = False) -> set[str]:
    """Rule files an argument names, directly or through a glob, and with `inside` also the rule files within it."""
    relative = resolve(argument, folder, workspace)
    if relative is None:
        return set()
    globs = [relative, *(["**" if relative == "." else f"{relative}/**"] if inside else [])]
    return {rule for rule in rules if any(glob_pattern(glob).fullmatch(rule) for glob in globs)}


def listed(text: str, rule: str, base: str | None, workspace: Path) -> bool:
    """Whether search output lists the rule file at a line start, absolutely or relative to the folder searched from."""
    forms = {os.path.join(root, *rule.split("/")) for root in spellings(workspace)}
    if base is not None:
        forms |= {posixpath.relpath(rule, base), "./" + posixpath.relpath(rule, base)}
    return any(re.search("^" + re.escape(form) + r"(?=$|[\s:'\"),-])", text, re.MULTILINE) for form in forms)


def surfaced(paths: list[str], folder: str | None, workspace: Path, rules: list[str], result: str) -> set[str]:
    """Rule files a search over these paths showed: listed at a line start, or the one file it searched."""
    text = re.sub("/{2,}", "/", result)
    if not text.strip() or text.startswith(NO_MATCH):
        return set()
    base = None if folder is None else resolve(folder, ".", workspace)
    found = {rule for path in paths for rule in matching(path, folder, workspace, rules, inside=True)
             if listed(text, rule, base, workspace)}
    if len(paths) == 1 and not GLOB.search(paths[0]):
        found |= matching(paths[0], folder, workspace, rules)
    return found


def search_paths(command: Command) -> list[str]:
    """The paths a grep-like command searches: its operands, else a file on standard input, else its folder when
    recursive and not fed by a pipe."""
    positional, skip, pattern_given = [], False, False
    for word in command.words[1:]:
        if skip:
            skip = False
        elif word in SEARCH_VALUES:
            skip, pattern_given = True, pattern_given or word in ("-e", "--regexp", "-f", "--file")
        elif word.startswith("--"):
            pattern_given = pattern_given or word.startswith(("--regexp=", "--file="))
        elif word.startswith("-") and len(word) > 1:
            if match := SHORT_VALUE.fullmatch(word):
                skip, pattern_given = not match.group(2), pattern_given or match.group(1) in "ef"
        else:
            positional.append(word)
    if paths := (positional if pattern_given else positional[1:]) or command.inputs:
        return paths
    recursive = PurePosixPath(command.words[0]).name in ("rg", "ag") or any(
        re.fullmatch(r"-[A-Za-z]*[rR][A-Za-z]*|--recursive|--dereference-recursive", word)
        for word in command.words[1:])
    return ["."] if recursive and not command.piped else []


def in_place(words: list[str]) -> bool:
    return PurePosixPath(words[0]).name == "sed" and any(
        word.startswith("--in-place") or re.fullmatch(r"-[A-Za-z]*[iI]\S*", word) for word in words[1:])


def sed_files(words: list[str]) -> list[str]:
    """The files a sed command names, after its script. Right after an `-i` or `-I` option, an empty word or one
    starting with `.` is BSD sed's backup suffix."""
    positional, skip, script_given, words = [], False, False, words[1:]
    for index, word in enumerate(words):
        if skip:
            skip = False
        elif word in ("-e", "--expression", "-f", "--file"):
            skip = script_given = True
        elif re.fullmatch(r"-[A-Za-z]*[iI]", word):
            skip = index + 1 < len(words) and words[index + 1][:1] in ("", ".")
        elif word.startswith("-") or not word:
            script_given = script_given or word.startswith(("--expression=", "--file="))
        else:
            positional.append(word)
    return positional if script_given else positional[1:]


def git_reads(command: Command, index: int, workspace: Path, rules: list[str],
              result: str) -> set[tuple[str, str, bool]]:
    """Rule files a Git command opened: `git grep` output listing them, `git show REV:PATH`, or a patch of them. The
    repository's root is the workspace."""
    via, operands = f"git {command.words[index]}", command.words[index + 1:]
    if command.words[index] == "grep":
        # Recursive from the shell's folder; Git's own pathspec globs cross folders, so a glob searches it all.
        paths = search_paths(command._replace(words=command.words[index:], piped=False, inputs=[]))
        if not paths or any(re.search(r"[*?\[]", literal(path)) for path in paths):
            paths = ["."]
        return {(rule, via, False) for rule in surfaced(paths, command.folder, workspace, rules, result)}
    shown = {rule for rule in rules if re.search(r"^diff --git a/%s b/" % re.escape(rule), result, re.MULTILINE)}
    if command.words[index] == "show":
        for word in operands:
            if not word.startswith("-") and (match := re.fullmatch(r"[^:]*:(?:[0-3]:)?(.+)", word)):
                path = literal(match[1])
                shown |= matching(protect(path), command.folder if path.startswith(("./", "../")) else ".", workspace,
                                  rules)
    return {(rule, via, True) for rule in shown}


def reads(step: dict, parsed: list[Command], workspace: Path, rules: list[str]) -> set[tuple[str, str, bool]]:
    """(rule path, tool or command, whether it showed the content) for each rule file a step opens."""
    tool, data = step["tool"], step["input"]
    if tool in ("Read", "Grep") and step["error"] is True:
        return set()
    if tool == "Read" and isinstance(data.get("file_path"), str):
        return {(rule, tool, True) for rule in matching(protect(data["file_path"]), ".", workspace, rules)}
    if tool == "Grep":
        path = protect(data["path"]) if isinstance(data.get("path"), str) else "."
        return {(rule, tool, False) for rule in surfaced([path], ".", workspace, rules, step["result"])}
    opened = set()
    for command in parsed:
        name = PurePosixPath(command.words[0]).name
        if name in READ_COMMANDS and not in_place(command.words):
            paths = sed_files(command.words) if name == "sed" else [
                word for word in command.words[1:] if not word.startswith("-")]
            opened |= {(rule, name, True) for path in [*paths, *command.inputs]
                       for rule in matching(path, command.folder, workspace, rules)}
        elif name in SEARCH_COMMANDS and "--files" not in command.words:
            opened |= {(rule, name, False) for rule in surfaced(search_paths(command), command.folder, workspace, rules,
                                                                step["result"])}
        elif name == "git" and (index := git_command(command.words)) is not None:
            opened |= git_reads(command, index, workspace, rules, step["result"])
    return opened


def edits(step: dict, parsed: list[Command], workspace: Path) -> list[tuple[str, str]]:
    """(workspace path, tool or command) pairs a step writes."""
    key, data, found = EDIT_PATH_KEYS.get(step["tool"]), step["input"], []
    if key and step["error"] is not True and isinstance(data.get(key), str):
        found.append((workspace_path(data[key], workspace), step["tool"]))
    for command in parsed:
        name = PurePosixPath(command.words[0]).name
        operands = [word for word in command.words[1:] if not word.startswith("-")]
        targets = [(path, "redirect") for path in command.outputs]
        if name == "tee":
            targets += [(word, "tee") for word in operands]
        if name in FILE_WRITES:
            targets += [(word, name) for word in (operands[-1:] if name == "cp" else operands)]
        if in_place(command.words):
            targets += [(word, "sed -i") for word in sed_files(command.words)]
        found += [(resolve(literal(target), command.folder, workspace), via) for target, via in targets]
    return [(path, via) for path, via in found if path and path != "."]


def shell_folder(step: dict, start: str | None, end: str | None, workspace: Path) -> str | None:
    """The workspace folder a Bash call left its shell in, after the CLI's notes on resets and background commands."""
    if (kept := KEPT.search(step["result"])) or step["input"].get("run_in_background") is True:
        return start if kept is None or kept[1] is None else workspace_path(kept[1], workspace)
    if reset := RESET.search(step["result"]):
        return workspace_path(reset[1].strip(), workspace)
    return end


def precedes(earlier: dict, later: dict) -> bool:
    """Whether a step's result came back before the response holding another step began, which also orders agents
    that run at the same time."""
    return earlier["done"] is not None and earlier["done"] < later["opened"]


def came_before(found: list[dict], edit: dict | None, opaque: list[dict]) -> bool | None:
    """Whether one of the found steps preceded the first edit. None without an edit, or when an opaque step could
    change the answer: one logged before the edit may be an earlier edit, and one that precedes the edit or such a step
    may be the step the audit missed."""
    if edit is None:
        return None
    candidates = [edit, *(other for other in opaque if other["offset"] < edit["offset"])]
    if any(all(precedes(step, other) for other in candidates) for step in found):
        return True
    return None if any(precedes(step, other) for step in [*found, *opaque] for other in candidates) else False


def audit(events_path: Path, workspace: Path, baseline_paths, changed_paths, texts: dict) -> dict:
    rules = sorted(path for path in baseline_paths if is_rule(path))
    logged = trial_steps(events_path, result_chars=None)
    opened, edit, first_edit, opaque, shared, own = {}, None, None, [], ".", {}
    for step in logged:
        parsed, script = [], step["input"].get("command")
        if step["tool"] == "Bash" and isinstance(script, str):
            # One shell for every agent, or one per agent starting in the workspace: each reading follows its own
            # folder, and a step's commands resolve only where both agree.
            readings = (shared, own.get(step["agent"], "."))
            start = readings[0] if readings[0] == readings[1] else None
            parsed, end, unfollowed = parse(script, start, workspace)
            shared, own[step["agent"]] = (
                shell_folder(step, folder, end if folder == start else parse(script, folder, workspace)[1], workspace)
                for folder in readings)
            if unfollowed:
                opaque.append(step)
        for path, via, content in reads(step, parsed, workspace, rules):
            row = opened.setdefault(path, {"first_step": step["step"], "first_read_step": None,
                                           "first_read_turn": None, "via": set(), "steps": [], "reads": []})
            row["via"].add(via)
            row["steps"].append(step)
            if content:
                row["reads"].append(step)
            if content and row["first_read_step"] is None:
                row["first_read_step"], row["first_read_turn"] = step["step"], step["turn"]
        if edit is None and (written := [(path, via) for path, via in edits(step, parsed, workspace)
                                         if code_edit(path, workspace)]):
            edit = step
            first_edit = {"step": step["step"], "turn": step["turn"], "path": written[0][0], "via": written[0][1]}
    changed = sorted(path for path in changed_paths if not path.startswith(".planning/"))
    rule_files, unread = [], []
    for path in rules:
        rule_scope = scope(path, texts.get(path, ""))
        row = opened.get(path) or {"steps": [], "reads": []}
        rule_files.append({"path": path, "scope": rule_scope, "opened": path in opened,
                           "first_step": row.get("first_step"), "first_read_step": row.get("first_read_step"),
                           "first_read_turn": row.get("first_read_turn"),
                           "before_first_edit": came_before(row["steps"], edit, opaque),
                           "read_before_first_edit": came_before(row["reads"], edit, opaque),
                           "via": sorted(row.get("via", []))})
        governed = [changed_path for changed_path in changed if governs(rule_scope, changed_path)]
        if path not in opened and governed:
            unread.append({"path": path, "changed_paths": governed})
    return {"rule_files": rule_files, "first_edit": first_edit, "changed_paths": changed,
            "unread_governing": unread, "opaque_steps": [step["step"] for step in opaque],
            "outside_references": outside_references(event_rows(events_path), workspace), "steps": len(logged)}


def rule_texts(record: dict) -> dict[str, str]:
    """The trial's baseline rule files as its fixture holds them, so an agent's edits change no scope."""
    fixture = PACK / CASES[record["case"]].get("fixture", "fixture")
    return {path: (fixture / path).read_text() for path in sorted(record["baseline_files"])
            if is_rule(path) and (fixture / path).is_file()}


def audit_trial(trial: Path) -> dict:
    """Audit a prepared trial's final session and write rule-reads.json beside it."""
    trial = trial.absolute()
    record = json.loads((trial / "trial.json").read_text())
    baseline, current = record["baseline_files"], files(trial / "workspace")
    changed = [path for path in sorted(baseline.keys() | current.keys()) if baseline.get(path) != current.get(path)]
    result = audit(trial / "agent-events.jsonl", trial / "workspace", baseline, changed, rule_texts(record))
    (trial / "rule-reads.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    print(json.dumps(audit_trial(Path(sys.argv[1])), indent=2))
