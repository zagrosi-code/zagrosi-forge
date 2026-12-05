"""Shell commands read far enough for the guardrails: programs, arguments, redirections and nested commands.

Bash, zsh and dash syntax, PowerShell and cmd.exe are parsed, then each word is expanded to the values it can take
from the environment, the variables and folders earlier commands set, and the files its wildcards match. Reading is
best effort: interpreters, scripts and output only running a command would produce stay unknown.
"""

from __future__ import annotations

import base64
import fnmatch
import glob
import ntpath
import os
import posixpath
import re
from collections.abc import Callable, Collection, Generator, Iterable, Iterator
from dataclasses import dataclass, field, replace
from functools import cached_property
from itertools import dropwhile, islice, product, takewhile
from math import prod
from typing import Any, ClassVar

NESTING_LIMIT = 8
LOOP_PASSES = 4  # Passes of a loop body past the first before the guard stops following its state.
CANDIDATES = 64  # Values one word may take before it counts as unresolvable.
GLOB_LIMIT = 4096  # Paths one wildcard may match before it counts as unresolvable.
PRINTED_LIMIT = 1024 * 1024  # Characters printf may pipe into a shell for the guard to read.
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DECLARATIONS = frozenset({"export", "declare", "typeset", "local", "readonly"})
_STACK_COMMANDS = frozenset({"pushd", "popd", "dirs", "push-location", "pop-location"})
_LOCATION_SWITCHES = frozenset({"-path", "-literalpath", "-lp", "-pspath", "-passthru"})  # PowerShell's, read.
# POSIX builtins that set or unset the variables they name, and the ones they always set.
_SETTERS = {"read": (), "unset": (), "mapfile": ("MAPFILE",), "readarray": ("MAPFILE",),
            "getopts": ("OPTARG", "OPTIND"), "vared": ()}
_DEFAULTING = re.compile(r"\$\{([A-Za-z_]\w*)(::?=|=)")  # `${NAME=…}`, `${NAME:=…}` and zsh's `${NAME::=…}`.
_CASE_ENDS = (";;", ";&", ";;&")  # `;&` runs the next branch too; `;;&` tests its pattern.
_SCOPE_WORDS = frozenset({"if", "then", "elif", "else", "fi", "while", "until", "do", "done", "{", "}"})
_CHILD_LISTERS = frozenset({"get-childitem", "gci", "dir"})  # Get-ChildItem's names; on Windows `ls` too.
_PASSERS = frozenset({"where-object", "where", "?", "sort-object"})  # Cmdlets handing on the items they get, or some.
_FOREACH = frozenset({"foreach-object", "%", "foreach"})
_PARAMETER = re.compile(r"\$(?:([0-9@*])|\{([0-9@*])\})")  # A positional parameter, `$@` or `$*`.
_ITEM_PATH = re.compile(r"\.(?:FullName|PSPath)", re.IGNORECASE)  # The properties holding an item's path.
GIT_ENVIRONMENT = re.compile(  # Variables that move Git to another repository or configuration.
    r"GIT_(?:DIR|WORK_TREE|COMMON_DIR|INDEX_FILE|NAMESPACE|CEILING_DIRECTORIES|OBJECT_DIRECTORY"
    r"|ALTERNATE_OBJECT_DIRECTORIES|DISCOVERY_ACROSS_FILESYSTEM|CONFIG\w*)|HOME|XDG_CONFIG_HOME", re.IGNORECASE)
# A virtual environment's activate script, per dialect, and the variables it sets: PATH, its own and the prompt's.
_ACTIVATE_SCRIPTS = {"posix": ("activate",), "pwsh": ("activate.ps1",), "cmd": ("activate.bat", "activate")}
_VENV_VARIABLES = ("PATH", "VIRTUAL_ENV", "VIRTUAL_ENV_PROMPT", "PYTHONHOME", "PS1", "PROMPT", "_OLD_VIRTUAL_PATH",
                   "_OLD_VIRTUAL_PYTHONHOME", "_OLD_VIRTUAL_PS1", "_OLD_VIRTUAL_PROMPT")


class GuardError(Exception):
    """A call no rule can judge; the guard denies it rather than guess."""


# Shell text, parsed far enough to find programs, arguments, redirections and nested commands.

class _ParseError(ValueError):
    """Shell text the parser cannot read; the caller then splits it on blanks and operators."""


@dataclass
class Word:
    """A word before expansion, as (kind, value) parts: lit (quoted or escaped text), raw (unquoted text, where
    globs, braces and a leading ~ apply), var (a quoted variable name), uvar (an unquoted one, whose value splits
    at blanks and globs), sub and usub (a nested script whose output fills the word, quoted or not), block (a
    nested script whose value no rule knows) and dyn (text only running it would expand).
    `span` is where it stands in the text the hook received, when it stands there whole; `splits` is whether its
    expansions or wildcards may make several words of it; `listed` is whether a PowerShell comma joins it to the
    word before as one more element of that argument."""
    parts: list[tuple[str, Any]] = field(default_factory=list)
    span: tuple[int, int] | None = field(default=None, compare=False)
    splits: bool = field(default=True, compare=False)
    listed: bool = field(default=False, compare=False)

    def scripts(self) -> Iterator[list]:
        yield from (value for kind, value in self.parts if kind in ("sub", "usub", "block"))

    def plain(self) -> str | None:
        """The text of a word without expansions."""
        if all(kind in ("lit", "raw") for kind, _ in self.parts):
            return "".join(value for _, value in self.parts)
        return None


@dataclass
class Command:
    words: list[Word]
    redirects: list[tuple[str, Word]]
    dialect: str
    stdin: Word | None = None  # A here-document or here-string.
    nested: list[list] = field(default_factory=list)  # Scripts an unquoted here-document's expansions run.
    stdin_expands: bool = False  # The here-document's body holds text the shell expands before the command reads it.
    called: bool = False  # PowerShell's call operator `&` runs it.

    def _all_words(self) -> tuple[Word, ...]:
        return (*self.words, *(target for _, target in self.redirects), *((self.stdin,) if self.stdin else ()))

    def scripts(self) -> Iterator[list]:
        for word in self._all_words():
            yield from word.scripts()
        yield from self.nested

    def defaulted(self) -> set[tuple[str, str]]:
        """The variables its expansions may assign as they expand, such as `${NAME:=…}`, with the operator."""
        return {found for word in self._all_words() for kind, value in word.parts
                if kind == "dyn" and isinstance(value, str) for found in _DEFAULTING.findall(value)}


class Pipeline(list):
    """Commands joined by pipes. `operator` follows it: `&&` or `||`, after which the next runs only if this one
    succeeds or fails, `&`, which runs it in the background, or None. `keywords` are the POSIX words read before
    it that open, split or close a compound command whose body may not run, such as `then`, `do` or `}`; a `)`
    starts a case branch and `;;`, `;&` or `;;&` ends one. `certain` is False for text no parser read, whose
    operators stay unknown, `negated` True when `!` inverts its status, and `coprocess` True when `coproc` runs it
    beside the shell, which goes on at once with status 0."""

    def __init__(self, commands: Iterable = (), operator: str | None = None, keywords: Iterable[str] = (),
                 certain: bool = True, negated: bool = False, coprocess: bool = False):
        super().__init__(commands)
        self.operator, self.keywords, self.certain, self.negated = operator, tuple(keywords), certain, negated
        self.coprocess = coprocess

    @property
    def chained(self) -> bool:
        """`&&` follows and neither `!` nor `coproc` cuts it off, so the commands after it run only if it succeeds."""
        return self.operator == "&&" and not self.negated and not self.coprocess

    def __eq__(self, other: object) -> bool:
        return (isinstance(other, Pipeline) and list.__eq__(self, other) is True
                and (self.operator, self.keywords, self.certain, self.negated, self.coprocess)
                == (other.operator, other.keywords, other.certain, other.negated, other.coprocess))


@dataclass
class Group:
    """A subshell: directory and variable changes inside do not last."""
    body: list


def _merged(parts: list[tuple[str, Any]]) -> list[tuple[str, Any]]:
    merged: list[tuple[str, Any]] = []
    for kind, value in parts:
        if merged and kind in ("lit", "raw") and merged[-1][0] == kind:
            merged[-1] = (kind, merged[-1][1] + value)
        else:
            merged.append((kind, value))
    return merged


_ANSI_C = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "v": "\v",
           "\\": "\\", "'": "'", '"': '"', "?": "?"}  # The escapes bash and zsh both read in `$'…'`.
_ANSI_C_CODE = re.compile(r"x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|([0-7]{1,3})")


def _ansi_c(text: str, start: int) -> tuple[str, int]:
    """The value of `$'…'` from just inside the quote, and the index after it. Bash and zsh read `\\x`, `\\u`, `\\U`
    and octal codes of ASCII characters alike, octal ones cut to a byte. A backslash before another character bash
    keeps and zsh drops, reading `\\C-` and `\\M-` itself; shells read a code past ASCII by version and locale; and
    bash cuts the quote at a NUL that zsh keeps; so a quote holding any of them is a GuardError."""
    value, index = [], start
    while index < len(text):
        char = text[index]
        if char == "'":
            if "\0" in (found := "".join(value)):
                raise GuardError("a $'…' quote makes a NUL character, where bash and zsh cut the word apart")
            return found, index + 1
        if char == "\\" and index + 1 < len(text):
            if (following := text[index + 1]) in _ANSI_C:
                value.append(_ANSI_C[following])
                index += 2
                continue
            if not (match := _ANSI_C_CODE.match(text, index + 1)):
                raise GuardError(f"a $'…' quote holds \\{following}, which bash and zsh read differently")
            code = int(match[4], 8) & 0xFF if match[4] else int(match[1] or match[2] or match[3], 16)
            if code > 0x7F:
                raise GuardError(f"a $'…' quote holds \\{match[0]}, a code past ASCII, which shells read by version "
                                 "and locale")
            value.append(chr(code))
            index = match.end()
            continue
        value.append(char)
        index += 1
    raise _ParseError("open $' quote")


class _Parser:
    dialect = ""
    BREAK = frozenset()

    def __init__(self, text: str, depth: int, spans: bool = False, start: int = 0, ansi_c: bool = True):
        """`spans` when `text` is the hook's own command, so each word records where it stands; `start` is where
        reading begins; `ansi_c` whether the shell surely reads `$'…'` quotes, which dash, one sh, doesn't."""
        self.text, self.pos, self.depth, self.spans, self.ansi_c = text, start, depth, spans, ansi_c
        self.complete: tuple[list, int] = ([], start)  # The pipelines of the whole lines read so far, and their end.

    def _word(self) -> Word:
        start = self.pos
        word = self._read_word()
        if self.spans:
            word.span = (start, self.pos)
        return word

    def _read_word(self) -> Word:
        raise NotImplementedError

    def _nested(self, closer: str) -> list:
        self.depth += 1
        if self.depth > NESTING_LIMIT:
            raise GuardError(f"commands nest deeper than {NESTING_LIMIT} levels")
        try:
            return self.parse(closer)
        finally:
            self.depth -= 1

    def _match(self, index: int, opener: str, closer: str) -> int:
        """The index of the closer that balances the opener at `index`, skipping quoted text."""
        level, quote = 0, ""
        while index < len(self.text):
            char = self.text[index]
            if quote:
                if char == quote:
                    quote = ""
                elif char == "\\" and quote == '"':
                    index += 1
            elif char in "'\"":
                quote = char
            elif char == "\\":
                index += 1
            elif char == opener:
                level += 1
            elif char == closer:
                level -= 1
                if level == 0:
                    return index
            index += 1
        raise _ParseError(f"no closing {closer}")

    def parse(self, closer: str | None = None) -> list:
        raise NotImplementedError


class _Posix(_Parser):
    """POSIX shell syntax, as bash, zsh and dash read it."""
    dialect = "posix"
    BREAK = frozenset(" \t\n;&|()<>")
    SKIPPED = frozenset({"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!", "{", "}", "time",
                         "function", "coproc"})
    REDIRECT = re.compile(r"(?:\d+|&)?(?:<<<|<<-|<<|<>|<&|>>!|>>|>&|>\||>!|>|<)")  # zsh's >! and >>! clobber.
    OPERATORS = ("&&", "||", ";;&", ";;", ";&", "|&", ";", "&", "|")
    # A compound command after `coproc`, perhaps after the name bash then gives the coprocess.
    COPROCESS = re.compile(r"[ \t]*(?:\w+[ \t]*)?"
                           r"(?:\(|(?:\{|\[\[)(?=\s)|(?:if|while|until|for|case|select)(?![^\s;&|()<>]))")

    def __init__(self, text: str, depth: int, spans: bool = False, start: int = 0, ansi_c: bool = True):
        super().__init__(text, depth, spans, start, ansi_c)
        self.heredocs: list[tuple[Command, str, bool, bool]] = []

    def parse(self, closer: str | None = None) -> list:
        text = self.text
        pipelines: list = []
        pipeline: list = []
        command = Command([], [], self.dialect)
        cases, patterns, skipped = 0, False, ""  # Open `case`s, a case pattern being read, the keyword just skipped.
        keywords: list[str] = []  # Compound keywords read since the last pipeline.
        negated = coprocess = False  # A `!` or `coproc` starts the pipeline.

        def end_command() -> None:
            nonlocal command
            if command.words or command.redirects or command.stdin is not None or command.nested:
                pipeline.append(command)
            command = Command([], [], self.dialect)

        def end_pipeline(operator: str | None = None) -> None:
            nonlocal pipeline, negated, coprocess
            end_command()
            if pipeline:
                pipelines.append(Pipeline(pipeline, operator, keywords, negated=negated, coprocess=coprocess))
                keywords.clear()
            pipeline, negated, coprocess = [], False, False

        def finish() -> list:
            end_pipeline()
            if keywords:  # Keywords after the last command, such as a closing `done`, still close their scope.
                pipelines.append(Pipeline((), None, keywords))
            return pipelines

        while True:
            while self.pos < len(text) and (text[self.pos] in " \t" or text.startswith("\\\n", self.pos)):
                self.pos += 2 if text[self.pos] == "\\" else 1
            if self.pos >= len(text):
                if closer:
                    raise _ParseError(f"no closing {closer}")
                return finish()
            char = text[self.pos]
            if char == ")" and patterns:
                self.pos += 1  # A case pattern ends; its words were no command, but their substitutions run.
                command, patterns = Command([], [], self.dialect, nested=list(command.scripts())), False
                keywords.append(")")
                continue
            if closer and char == closer:
                self.pos += 1
                return finish()
            if char == "#":
                newline = text.find("\n", self.pos)
                self.pos = len(text) if newline < 0 else newline
                continue
            if char == "\n":
                self.pos += 1
                end_pipeline()
                self._heredoc_bodies()
                if closer is None:
                    self.complete = (list(pipelines), self.pos)
                continue
            if text.startswith(("<(", ">("), self.pos):
                self.pos += 2
                command.words.append(Word([("block", self._nested(")"))]))
                continue
            if match := self.REDIRECT.match(text, self.pos):
                self.pos = match.end()
                self._redirect(command, match.group().lstrip("0123456789"))
                continue
            if operator := next((op for op in self.OPERATORS if text.startswith(op, self.pos)), None):
                self.pos += len(operator)
                if operator in ("|", "|&"):
                    end_command()
                    continue
                end_pipeline(operator if operator in ("&&", "||", "&") else None)
                if cases > 0 and operator in _CASE_ENDS:  # A case branch ends; the next pattern follows.
                    patterns = True
                    keywords.append(operator)
                continue
            if char == "(":
                self.pos += 1
                if command.words or skipped == "name":  # `name()` or `function name()` declares a function.
                    while self.pos < len(text) and text[self.pos] in " \t":
                        self.pos += 1
                    if not text.startswith(")", self.pos):
                        raise _ParseError("unexpected (")
                    self.pos += 1
                    if command.words:
                        name = command.words[0].plain() if len(command.words) == 1 else None
                        keywords.append(f"function {name or ''}")
                    command, skipped = Command([], [], self.dialect), ""
                    continue
                pipeline.append(Group(self._nested(")")))
                continue
            if char == ")":
                raise _ParseError("unbalanced )")
            word = self._word()
            plain = word.plain()
            if not command.words and not command.redirects:
                if skipped == "function":  # `function name`: the name is no command.
                    keywords.append(f"function {plain or ''}")
                    skipped = "name"
                    continue
                if plain in self.SKIPPED or (skipped == "time" and plain == "-p"):
                    skipped = plain or ""
                    negated ^= plain == "!"
                    if plain == "coproc":
                        if self.COPROCESS.match(text, self.pos):  # Its body would run beside the shell.
                            raise GuardError("coproc runs a compound command, which the guard does not follow")
                        coprocess = True
                    if plain in _SCOPE_WORDS:
                        keywords.append(plain)
                    continue
            skipped = ""
            if not command.words and plain in ("case", "esac"):
                cases += 1 if plain == "case" else -1
                patterns = False
                keywords.append(plain)
            elif plain == "in" and len(command.words) == 2 and command.words[0].plain() == "case":
                patterns = True  # Patterns follow `case WORD in`, each ending at `)`.
            command.words.append(word)

    def _arithmetic(self, index: int) -> int | None:
        """The index after `((…))` at `index` when bash reads it as arithmetic: the parenthesis closing the inner
        one comes right before the one closing the outer. Otherwise it is a subshell inside parentheses."""
        if not self.text.startswith("((", index):
            return None
        inner, end = self._match(index + 1, "(", ")"), self._match(index, "(", ")")
        return end + 1 if end == inner + 1 else None

    def _redirect(self, command: Command, operator: str) -> None:
        while self.pos < len(self.text) and self.text[self.pos] in " \t":
            self.pos += 1
        if self.text.startswith(("<(", ">("), self.pos):  # A process substitution: the file is its pipe.
            self.pos += 2
            command.nested.append(self._nested(")"))
            return
        target = self._word()
        if not target.parts:
            raise _ParseError(f"{operator} has no target")
        if operator in ("<<", "<<-"):
            delimiter = target.plain()
            if not delimiter:
                raise _ParseError("a here-document needs a plain delimiter")
            expands = all(kind == "raw" for kind, _ in target.parts)  # A quoted delimiter keeps the body literal.
            self.heredocs.append((command, delimiter, operator == "<<-", expands))
        elif operator == "<<<":
            command.stdin = target
        elif not (operator in ("<&", ">&") and re.fullmatch(r"\d*-?", target.plain() or "x")):
            command.redirects.append((operator, target))  # Duplicating a descriptor names no file.

    def _heredoc_bodies(self) -> None:
        text = self.text
        for command, delimiter, strip_tabs, expands in self.heredocs:
            lines = []
            while self.pos < len(text):
                end = text.find("\n", self.pos)
                line = text[self.pos:] if end < 0 else text[self.pos:end]
                self.pos = len(text) if end < 0 else end + 1
                if strip_tabs:
                    line = line.lstrip("\t")
                if line == delimiter:
                    break
                lines.append(line)
            body = "\n".join(lines) + "\n"
            command.stdin = Word([("lit", body)])
            command.stdin_expands = expands and any(char in body for char in "$`\\")
            if expands:  # The shell expands the body, running its command substitutions whoever reads it.
                parts: list[tuple[str, Any]] = []
                _Posix(body, self.depth, ansi_c=self.ansi_c)._double(parts, heredoc=True)
                command.nested.extend(Word(parts).scripts())
        self.heredocs = []

    def _read_word(self) -> Word:
        """One word; it splits when an expansion outside double quotes, a wildcard or braces may make several."""
        text, parts, splits = self.text, [], False
        while self.pos < len(text):
            char = text[self.pos]
            if char in self.BREAK:
                break
            if char == "\\":
                if self.pos + 1 < len(text) and text[self.pos + 1] != "\n":
                    parts.append(("lit", text[self.pos + 1]))
                self.pos += 2
            elif char == "'":
                end = text.find("'", self.pos + 1)
                if end < 0:
                    raise _ParseError("open ' quote")
                parts.append(("lit", text[self.pos + 1:end]))
                self.pos = end + 1
            elif char == '"':
                self.pos += 1
                self._double(parts)
            elif char == "$":
                count = len(parts)
                self._dollar(parts, quoted=False)
                splits = splits or any(kind != "lit" for kind, _ in parts[count:])
            elif char == "`":
                parts.append(("usub", self._backtick()))
                splits = True
            else:
                start = self.pos
                while self.pos < len(text) and text[self.pos] not in self.BREAK and text[self.pos] not in "\\'\"$`":
                    self.pos += 1
                parts.append(("raw", text[start:self.pos]))
                splits = splits or wild(parts[-1][1]) or "{" in parts[-1][1]
        return Word(_merged(parts), splits=splits)

    def _double(self, parts: list[tuple[str, Any]], *, heredoc: bool = False) -> None:
        """A double-quoted string from just inside the quote; with `heredoc`, a whole here-document body, where
        quotes are plain text."""
        text = self.text
        escapes, stops = ('$`\\\n', '\\$`') if heredoc else ('$`"\\\n', '"\\$`')
        while True:
            if self.pos >= len(text):
                if heredoc:
                    return
                raise _ParseError('open " quote')
            char = text[self.pos]
            if char == '"' and not heredoc:
                self.pos += 1
                return
            if char == "\\" and self.pos + 1 < len(text) and text[self.pos + 1] in escapes:
                if text[self.pos + 1] != "\n":
                    parts.append(("lit", text[self.pos + 1]))
                self.pos += 2
            elif char == "$":
                self._dollar(parts, quoted=True)
            elif char == "`":
                parts.append(("sub", self._backtick()))
            else:
                start = self.pos
                self.pos += 1
                while self.pos < len(text) and text[self.pos] not in stops:
                    self.pos += 1
                parts.append(("lit", text[start:self.pos]))

    def _inner(self, inner: str) -> list[tuple[str, Any]]:
        """The command substitutions inside a `${…}` or `$((…))`, which run however the rest expands."""
        parts: list[tuple[str, Any]] = []
        _Posix(inner, self.depth, ansi_c=self.ansi_c)._double(parts, heredoc=True)
        return [("block", value) for kind, value in parts if kind in ("sub", "block")]

    def _dollar(self, parts: list[tuple[str, Any]], *, quoted: bool) -> None:
        text, start = self.text, self.pos
        after = start + 1
        if end := self._arithmetic(after):
            parts.append(("dyn", text[start:end]))
            parts.extend(self._inner(text[after + 2:end - 2]))
            self.pos = end
        elif text.startswith("(", after):
            self.pos = after + 1
            parts.append(("sub" if quoted else "usub", self._nested(")")))
        elif text.startswith("{", after):
            end = self._match(after, "{", "}")
            inner = text[after + 1:end]
            if _NAME.fullmatch(inner):
                parts.append(("var" if quoted else "uvar", inner))
            else:
                parts.append(("dyn", text[start:end + 1]))
                parts.extend(self._inner(inner))
            self.pos = end + 1
        elif not quoted and text.startswith("'", after):
            if not self.ansi_c:
                raise GuardError("a sh script holds a $'…' quote, which dash, a sh without them, reads as $ and a "
                                 "plain quote")
            value, self.pos = _ansi_c(text, after + 1)
            parts.append(("lit", value))
        elif not quoted and text.startswith('"', after):
            raise GuardError('a $"…" quote reads as its translation in bash, which expands what the locale\'s '
                             "message catalog holds, and as $ and a quote in zsh and dash")
        elif match := _NAME.match(text, after):
            parts.append(("var" if quoted else "uvar", match.group()))
            self.pos = match.end()
        elif after < len(text) and text[after] in "@*#?$!-0123456789":
            parts.append(("dyn", text[start:after + 1]))
            self.pos = after + 1
        else:
            parts.append(("lit", "$"))
            self.pos = after

    def _backtick(self) -> list:
        text, index, chars = self.text, self.pos + 1, []
        while index < len(text) and text[index] != "`":
            if text[index] == "\\" and index + 1 < len(text) and text[index + 1] in "`\\$":
                index += 1
            chars.append(text[index])
            index += 1
        if index >= len(text):
            raise _ParseError("open ` quote")
        self.pos = index + 1
        return parse("".join(chars), self.dialect, self.depth + 1, ansi_c=self.ansi_c)


class _Pwsh(_Parser):
    """PowerShell syntax, far enough to find commands, parameters and nested script blocks."""
    dialect = "pwsh"
    BREAK = frozenset(" \t\r\n;|&(){},<>")
    REDIRECT = re.compile(r"(?:[1-6*])?>>?(?:&[12])?|<")
    ESCAPES: ClassVar[dict[str, str]] = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "a": "\a", "b": "\b",
                                         "f": "\f", "v": "\v"}
    CODE = re.compile(r"u\{[0-9A-Fa-f]{1,6}\}")  # PowerShell 7's code point.

    def _escaped(self) -> str:
        """The character the backtick at `self.pos` makes, moving past it: one of ESCAPES or the next character
        itself. Windows PowerShell reads `e and `u{…} as letters and PowerShell 7 as an escape and a code point,
        and programs cut an argument at a NUL, so any of them is a GuardError."""
        text, following = self.text, self.text[self.pos + 1]
        if (match := self.CODE.match(text, self.pos + 1)) or following == "e":
            raise GuardError(f"a PowerShell escape `{match[0] if match else following} reads one way in Windows "
                             "PowerShell and another in PowerShell 7")
        char, self.pos = self.ESCAPES.get(following, following), self.pos + 2
        if char == "\0":
            raise GuardError("a PowerShell escape makes a NUL character, where programs cut an argument")
        return char

    def parse(self, closer: str | None = None) -> list:
        text = self.text
        pipelines: list = []
        pipeline: list = []
        command = Command([], [], self.dialect)
        listed = False  # A comma came last, so the next word is one more element of the argument before it.

        def end_command() -> None:
            nonlocal command, listed
            if command.words or command.redirects:
                pipeline.append(command)
            command, listed = Command([], [], self.dialect), False

        def end_pipeline(operator: str | None = None) -> None:
            nonlocal pipeline
            end_command()
            if pipeline:
                pipelines.append(Pipeline(pipeline, operator))
            pipeline = []

        while True:
            while self.pos < len(text) and (text[self.pos] in " \t\r" or text.startswith("`\n", self.pos)):
                self.pos += 2 if text[self.pos] == "`" else 1
            if self.pos >= len(text):
                if closer:
                    raise _ParseError(f"no closing {closer}")
                end_pipeline()
                return pipelines
            char = text[self.pos]
            if closer and char == closer:
                self.pos += 1
                end_pipeline()
                return pipelines
            if text.startswith("<#", self.pos):
                end = text.find("#>", self.pos + 2)
                self.pos = len(text) if end < 0 else end + 2
            elif char == "#":
                newline = text.find("\n", self.pos)
                self.pos = len(text) if newline < 0 else newline
            elif char in "\n;" or text.startswith(("&&", "||"), self.pos):
                operator = None if char in "\n;" else text[self.pos:self.pos + 2]
                self.pos += 1 if operator is None else 2
                end_pipeline(operator)
            elif char == "|":
                self.pos += 1
                end_command()
            elif char == "&":
                self.pos += 1  # The call operator before a command; after one, a background job.
                if command.words:
                    end_pipeline("&")
                else:
                    command.called = True
            elif char == ",":
                self.pos += 1
                listed = bool(command.words)
            elif match := self.REDIRECT.match(text, self.pos):
                self.pos = match.end()
                if not match.group().endswith(("&1", "&2")):
                    while self.pos < len(text) and text[self.pos] in " \t":
                        self.pos += 1
                    target = self._word()
                    if not target.parts:
                        raise _ParseError(f"{match.group()} has no target")
                    command.redirects.append((match.group().lstrip("123456*"), target))
            elif char in "({":  # A parenthesis' output fills the argument; a script block is a value.
                self.pos += 1
                command.words.append(Word([("sub", self._nested(")")) if char == "(" else ("block", self._nested("}"))],
                                          listed=listed))
                listed = False
            elif char in ")}":
                raise _ParseError(f"unbalanced {char}")
            elif text.startswith("--%", self.pos):
                end = text.find("\n", self.pos)
                rest = text[self.pos + 3:] if end < 0 else text[self.pos + 3:end]
                command.words.extend(Word([("lit", part)]) for part in rest.split())
                self.pos = len(text) if end < 0 else end
            else:
                word = self._word()
                word.listed, listed = listed, False
                command.words.append(word)

    def _read_word(self) -> Word:
        text, parts = self.text, []
        if text.startswith(("@'\n", "@'\r\n", '@"\n', '@"\r\n'), self.pos):
            quote = text[self.pos + 1]
            end = text.find(f"\n{quote}@", self.pos)
            if end < 0:
                raise _ParseError("open here-string")
            body = text[text.index("\n", self.pos) + 1:end].removesuffix("\r")
            self.pos = end + 3
            if quote == "'":
                return Word([("lit", body)])
            _Pwsh(body, self.depth)._double(parts, heredoc=True)  # A double-quoted here-string expands.
            return Word(_merged(parts))
        if text.startswith(("@(", "@{"), self.pos):  # An array's elements are its script's output; a hash is a value.
            self.pos += 2
            return Word([("sub", self._nested(")")) if text[self.pos - 1] == "(" else ("block", self._nested("}"))])
        if match := re.compile(r"@\w+").match(text, self.pos):
            self.pos = match.end()
            return Word([("dyn", match.group())])  # Splatting: arguments only running it knows.
        if text[self.pos:self.pos + 1] in ("–", "—", "―"):
            parts.append(("raw", "-"))  # PowerShell reads an en dash, em dash or bar as a parameter's dash.
            self.pos += 1
        while self.pos < len(text):
            char = text[self.pos]
            if char in self.BREAK:
                break
            if char == "`":
                if self.pos + 1 < len(text) and text[self.pos + 1] != "\n":
                    parts.append(("lit", self._escaped()))
                else:
                    self.pos += 2
            elif char == "'":
                value, index = [], self.pos + 1
                while True:
                    end = text.find("'", index)
                    if end < 0:
                        raise _ParseError("open ' quote")
                    value.append(text[index:end])
                    if not text.startswith("''", end):
                        break
                    value.append("'")
                    index = end + 2
                parts.append(("lit", "".join(value)))
                self.pos = end + 1
            elif char == '"':
                self.pos += 1
                self._double(parts)
            elif char == "$":
                self._dollar(parts)
            else:
                start = self.pos
                while self.pos < len(text) and text[self.pos] not in self.BREAK and text[self.pos] not in "`'\"$":
                    self.pos += 1
                parts.append(("raw", text[start:self.pos]))
        merged = _merged(parts)  # PowerShell never splits text at blanks, but an expansion alone may be an array.
        return Word(merged, splits=all(kind not in ("lit", "raw") for kind, _ in merged))

    def _double(self, parts: list[tuple[str, Any]], *, heredoc: bool = False) -> None:
        """A double-quoted string from just inside the quote; with `heredoc`, a whole here-string body."""
        text = self.text
        while True:
            if self.pos >= len(text):
                if heredoc:
                    return
                raise _ParseError('open " quote')
            char = text[self.pos]
            if char == '"' and not heredoc:
                if text.startswith('""', self.pos):
                    parts.append(("lit", '"'))
                    self.pos += 2
                    continue
                self.pos += 1
                return
            if char == "`" and self.pos + 1 < len(text):
                parts.append(("lit", self._escaped()))
            elif char == "$":
                self._dollar(parts)
            else:
                start = self.pos
                self.pos += 1
                while self.pos < len(text) and text[self.pos] not in '"`$':
                    self.pos += 1
                parts.append(("lit", text[start:self.pos]))

    def _dollar(self, parts: list[tuple[str, Any]]) -> None:
        text, after = self.text, self.pos + 1
        if text.startswith("(", after):
            self.pos = after + 1
            parts.append(("sub", self._nested(")")))
        elif text.startswith("{", after):
            end = text.find("}", after)
            if end < 0:
                raise _ParseError("open ${")
            parts.append(("var", text[after + 1:end]))
            self.pos = end + 1
        elif match := re.compile(r"(?:[A-Za-z_]\w*:)?\w+|[$?^_]").match(text, after):
            parts.append(("var", match.group()))
            self.pos = match.end()
        else:
            parts.append(("lit", "$"))
            self.pos = after


class _Cmd(_Parser):
    """cmd.exe syntax, as `cmd /c` reads its command line."""
    dialect = "cmd"
    BREAK = frozenset(" \t\r\n&|<>()")
    REDIRECT = re.compile(r"\d?>>?(?:&\d)?|\d?<")

    def parse(self, closer: str | None = None) -> list:
        text = self.text
        pipelines: list = []
        pipeline: list = []
        command = Command([], [], self.dialect)
        # What an `if`, `else` or a for's `do` runs may not run: the rest of its line, from `inline` parentheses deep,
        # or the parentheses that follow it, `groups` deep.
        depth, inline, groups, pending = 0, None, [], False

        def end_command() -> None:
            nonlocal command, inline, pending
            if command.words:
                conditional = False
                while command.words:  # As in `else if exist x …` or `do if …`.
                    command.words, found = _cmd_body(command.words)
                    if not found:
                        break
                    conditional = True
                pending = conditional and not command.words
                inline = depth if conditional and command.words and inline is None else inline
            if command.words or command.redirects:
                pipeline.append(command)
            command = Command([], [], self.dialect)

        while self.pos <= len(text):
            while self.pos < len(text) and text[self.pos] in " \t\r":
                self.pos += 1
            if self.pos >= len(text) or text[self.pos] in "\n&()" or text.startswith("||", self.pos):
                operator = text[self.pos:self.pos + 2] if text.startswith(("&&", "||"), self.pos) else None
                char = text[self.pos] if self.pos < len(text) else "\n"
                self.pos += 2 if operator else 1  # A single & runs the next command after this one.
                end_command()
                if pipeline:
                    pipelines.append(Pipeline(pipeline, operator, certain=inline is None and not groups))
                pipeline = []
                if char == "(":
                    depth += 1
                    groups += [depth] if pending else []
                elif char == ")":
                    groups = [group for group in groups if group < depth]
                    inline = None if inline is not None and inline >= depth else inline
                    depth = max(depth - 1, 0)
                elif char == "\n" and inline is not None and inline >= depth:
                    inline = None
                pending = pending and char not in "()\n"
            elif text[self.pos] == "|":
                self.pos += 1
                end_command()
            elif match := self.REDIRECT.match(text, self.pos):
                self.pos = match.end()
                if not re.search(r"&\d$", match.group()):
                    while self.pos < len(text) and text[self.pos] in " \t":
                        self.pos += 1
                    command.redirects.append((match.group().lstrip("0123456789"), self._word()))
            else:
                command.words.append(self._word())
        return pipelines

    def _read_word(self) -> Word:
        text, parts, quoted = self.text, [], False
        while self.pos < len(text):
            char = text[self.pos]
            if char == '"':
                quoted = not quoted
                self.pos += 1
            elif not quoted and char in self.BREAK:
                break
            elif char == "^" and not quoted and self.pos + 1 < len(text):
                parts.append(("lit", text[self.pos + 1]))
                self.pos += 2
            elif char == "%" and (match := re.compile(r"%([A-Za-z_][\w()]*)%").match(text, self.pos)):
                parts.append(("var", match[1]))
                self.pos = match.end()
            elif char == "%" and (match := re.compile(r"%~?[\w$:]+").match(text, self.pos)):
                parts.append(("dyn", match.group()))
                self.pos = match.end()
            elif char == "!" and (match := re.compile(r"![^!\s]+!").match(text, self.pos)):
                parts.append(("dyn", match.group()))  # Delayed expansion, which `cmd /v:on` turns on.
                self.pos = match.end()
            else:
                parts.append(("lit" if quoted else "raw", char))
                self.pos += 1
        return Word(_merged(parts))


_CMD_TESTS = frozenset({"exist", "defined", "errorlevel", "cmdextversion"})  # `if` tests that take one value.
_CMD_COMPARES = frozenset({"==", "equ", "neq", "lss", "leq", "gtr", "geq"})


def _cmd_body(words: list[Word]) -> tuple[list[Word], bool]:
    """The command an `if`, an `else` or a for's `do` runs, past the condition, and whether it is one of those."""
    # Each word's text, with \0 for what only cmd knows, so that `%A%==` still ends with `==`.
    texts = ["".join(value if kind in ("lit", "raw") else "\0" for kind, value in word.parts).lower() for word in words]
    if texts[0] in ("else", "do"):
        return words[1:], True
    if texts[0] != "if":
        return words, False
    index = 1 + (texts[1:2] == ["/i"])
    index += texts[index:index + 1] == ["not"]
    if texts[index:index + 1] and texts[index] in _CMD_TESTS:
        index += 2
    elif texts[index + 1:index + 2] and texts[index + 1] in _CMD_COMPARES:
        index += 3
    elif texts[index:index + 1] and texts[index].endswith("==") or texts[index + 1:index + 2] and texts[
            index + 1].startswith("=="):
        index += 2
    else:
        index += 1  # As in `a==b`, one word.
    return words[index:], True


_PARSERS = {"posix": _Posix, "pwsh": _Pwsh, "cmd": _Cmd}
_REPARSES = 32  # How often `parse` reads the text again after a line it cannot read.
_SPECIAL = {"posix": "$'\"`\\", "pwsh": "$'\"`@", "cmd": "%\"^!"}  # Characters that quote or expand.


def parse(text: str, dialect: str, depth: int, *, spans: bool = False, ansi_c: bool = True) -> list:
    """Pipelines of commands; with `spans`, each word records where it stands in `text`. From the first line no
    parser reads, the text is also split on blanks and operators, where a word holding a quote or an expansion
    stays unknown, and the lines after each line it cannot read are parsed again, so a quoted script there counts."""
    if depth > NESTING_LIMIT:
        raise GuardError(f"commands nest deeper than {NESTING_LIMIT} levels")
    found: list = []
    start = 0
    for attempt in range(_REPARSES):
        parser = _PARSERS[dialect](text, depth, spans, start, ansi_c)
        try:
            return found + parser.parse()
        except _ParseError:
            pipelines, end = parser.complete  # The whole lines before the one it cannot read stand as parsed.
            found += pipelines + (_fallback(text[end:], dialect) if attempt == 0 else [])
            start = text.find("\n", end) + 1
            if not start:
                break
    return found


def _fallback(text: str, dialect: str) -> list:
    """Text no parser reads, split on blanks and operators: a word holding a quote or an expansion stays unknown,
    POSIX keywords that open or close a block are skipped, and `<`, `>` and `>>` read as redirections."""
    pipelines = []
    for segment in re.split(r"[;&|()\n`]+", text):
        command, operator = Command([], [], dialect), ""
        for item in segment.split():
            if match := _Posix.REDIRECT.match(item):
                operator, item = match.group().lstrip("0123456789"), item[match.end():]
                if not item:
                    continue
            word = Word([("dyn" if any(char in _SPECIAL[dialect] for char in item) else "raw", item)])
            if operator:
                if operator not in ("<<", "<<-", "<<<") and not (
                        operator in ("<&", ">&") and re.fullmatch(r"\d*-?", item)):
                    command.redirects.append((operator, word))
                operator = ""
            elif command.words or dialect != "posix" or item not in _Posix.SKIPPED:
                command.words.append(word)
        if command.words or command.redirects:
            pipelines.append(Pipeline([command], certain=False))
    return pipelines


# Expansion: every word becomes the values it can take, following directory changes and variables in order.

@dataclass(frozen=True, eq=False)
class Value:
    """One value a word can take: its text, its glob pattern while unquoted wildcards remain, for `{}` or piped
    input the command whose output fills it, and the span of the word it comes from in the hook's text."""
    text: str
    pattern: str | None = None
    feed: Any = None
    span: tuple[int, int] | None = None


@dataclass(eq=False)
class Shell:
    """One simple command after expansion: each argument holds its possible values, or None when none is known.
    `feed` is the command whose output it reads, through a pipe or as the `find` or `xargs` that runs it."""
    argv: list[list[Value] | None]
    redirects: list[tuple[str, list[Value] | None]]
    cwd: str | None
    dialect: str
    feed: Shell | None = None
    stdin: list[Value] | None = None
    wrapper: bool = False  # Runs the commands unwrapped after it rather than acting itself.
    environment: frozenset[str] = frozenset()  # Variables it gets set: as a prefix, through env, or exported.
    prefixed: frozenset[str] = frozenset()  # Of those, the ones its prefix or a wrapper sets; "*" all after env -i.
    heads: tuple[str | None, ...] = ()  # Per argument, the text an unknown one that stays one word starts with.
    listed: frozenset[int] = frozenset()  # The arguments a PowerShell comma joins to the one before.
    pwd: tuple[str, ...] = ()  # The names the shell that runs it gives its folder: see `_Place`.
    # It runs whenever the call does: not after `&&` or `||`, in a branch, loop, function, block, substitution or
    # background list, and not as what find or xargs runs.
    sure: bool = True
    # The pipeline whose status is its own, when it is that pipeline's one command, and the pipelines that must
    # succeed before it runs, as `a && b` runs b only after a succeeds: see `walk`.
    step: object | None = None
    needs: frozenset[object] = frozenset()
    # The dialect of the reading of the call it belongs to, nested commands included: a Codex Bash call on Windows
    # is read once as a POSIX shell and once as PowerShell, and what one reading's commands do never holds in the
    # other.
    reading: str = ""

    @property
    def program(self) -> str | None:
        """The command word's basename, lowercased and without `.exe`; None while it is unknown or ambiguous."""
        text = self.text(0)
        return _program(text) if text is not None else None

    def text(self, index: int) -> str | None:
        """The one known value of an argument."""
        values = self.argv[index] if index < len(self.argv) else None
        return values[0].text if values and len(values) == 1 and values[0].feed is None else None

    def texts(self, start: int = 1) -> list[str] | None:
        """The known values of the arguments from `start`, or None when any is unknown."""
        texts = []
        for index in range(start, len(self.argv)):
            if (text := self.text(index)) is None:
                return None
            texts.append(text)
        return texts


# A folder and the names a shell in it may give it, which `cd ..` folds before links resolve: its physical path,
# unless a link lies on the way. All unknown when the folder is None; when no name is known, so is `cd ..`.
_Place = tuple[str | None, tuple[str, ...]]
_NOWHERE: _Place = (None, ())


@dataclass
class _State:
    cwd: str | None
    variables: dict[str, list[str] | None] = field(default_factory=dict)
    exported: set[str] = field(default_factory=set)  # Names later commands get in their environment; "*" any.
    stack: list[_Place] = field(default_factory=list)  # Folders pushd saved, newest last; more may lie below.
    functions: dict[str, tuple[list, ...]] = field(default_factory=dict)  # "dialect name": the bodies it may run.
    opaque: bool = False  # Code the guard did not read ran in this shell: see `obscure`.
    pwd: tuple[str, ...] = ()  # The names the shell may give its folder.
    ansi_c: bool = True  # The shell surely reads `$'…'` quotes, which dash, one sh, doesn't.

    @property
    def place(self) -> _Place:
        return (self.cwd, self.pwd) if self.cwd else _NOWHERE

    def move(self, place: _Place) -> None:
        self.cwd, self.pwd = place if place[0] else _NOWHERE

    def copy(self) -> _State:
        return _State(self.cwd, dict(self.variables), set(self.exported), list(self.stack), dict(self.functions),
                      self.opaque, self.pwd, self.ansi_c)

    def adopt(self, other: _State) -> None:
        """Become `other`, for callers that hold this state."""
        self.cwd, self.variables, self.exported, self.pwd = other.cwd, other.variables, other.exported, other.pwd
        self.stack, self.functions, self.opaque, self.ansi_c = other.stack, other.functions, other.opaque, other.ansi_c

    def obscure(self) -> None:
        """Forget the folder, the saved folders and every variable, and take any variable the script sets no value
        to afterwards, and any it exports, as unknown: code the guard did not read may have changed them, or
        defined a function under any command's name, so every command after it obscures the state again."""
        self.move(_NOWHERE)
        self.stack, self.opaque = [], True
        self.variables = {name: None for name in self.variables}
        self.exported = self.exported | {"*"}

    def join(self, *others: _State) -> _State:
        """What this state and the others agree on, when the shell may be in any of them: a folder, variable or
        saved folder they disagree on is unknown, a folder they share may have any name one gives it, a name any
        of them exports stays exported, and a function name may run the body any of them gives it, or nothing
        where one gives none. Saved folders count from the newest, and below the fewest any folder may lie."""
        joined = self.copy()
        for other in others:
            if joined.cwd != other.cwd:
                joined.move(_NOWHERE)
            elif joined.pwd != other.pwd:
                joined.pwd = tuple(sorted({*joined.pwd, *other.pwd})) if joined.pwd and other.pwd else ()
            for name in joined.variables.keys() | other.variables.keys():
                if joined.variables.get(name, _UNSET) != other.variables.get(name, _UNSET):
                    joined.variables[name] = None
            joined.exported |= other.exported
            joined.opaque |= other.opaque
            if joined.stack != other.stack:
                depth = min(len(joined.stack), len(other.stack))
                joined.stack = [mine if mine == theirs else _NOWHERE for mine, theirs in
                                zip(joined.stack[len(joined.stack) - depth:], other.stack[len(other.stack) - depth:])]
            for name in joined.functions.keys() | other.functions.keys():
                bodies = joined.functions.get(name, ([],))
                joined.functions[name] = bodies + tuple(body for body in other.functions.get(name, ([],))
                                                       if body not in bodies)
        return joined


_UNSET = object()  # A variable the script never set.


@dataclass
class _Scope:
    """An open compound command whose body may not run: a branch, a loop, a case, a function body or a brace group,
    which always runs. A position is a (pipeline, keyword) index pair in the script."""
    kind: str
    entry: _State | None = None  # The state its current body starts from, once that is known.
    ends: list[_State] = field(default_factory=list)  # The states the branches it closed end in.
    otherwise: bool = False  # It has an `else`, so one of its branches runs.
    opened: bool = False  # A function whose body has started.
    name: str = ""  # A function's name.
    start: tuple[int, int] = (0, 0)  # Where a loop's condition, or a function's body, starts.
    restart: _State | None = None  # The state a loop's condition starts from.
    body: tuple[int, int] = (0, 0)  # Where a loop's body starts.
    stop: tuple[int, int] = (0, 0)  # Where it closed,
    end: _State | None = None  # and the state its body left there.


_CLOSERS = {"fi": ("if",), "done": ("loop",), "esac": ("case",), "}": ("{", "function")}


class _Scopes(list[_Scope]):
    """The compound commands open at a point of a script, innermost last. Unbalanced keywords, which leave the
    script unrunnable, change nothing."""

    def _top(self, *kinds: str) -> _Scope | None:
        return self[-1] if self and self[-1].kind in kinds else None

    def unopened(self) -> _Scope | None:
        """A function declared but given no `{` body yet."""
        return scope if (scope := self._top("function")) and not scope.opened else None

    def enter(self, keyword: str, state: _State, at: tuple[int, int]) -> tuple[_State, _Scope | None]:
        """The state after `keyword` at `at`, which opens, splits or closes a compound command, and the loop or
        function it closes."""
        if self.unopened() and keyword != "{":
            raise GuardError("it declares a function whose body is not { … } or ( … )")
        if keyword in ("while", "until"):
            self.append(_Scope("loop", start=at, restart=state.copy()))
        elif keyword in ("if", "case"):
            self.append(_Scope(keyword))
        elif keyword.startswith("function "):
            if not keyword[9:]:
                raise GuardError("it declares a function whose name only the shell knows")
            if re.fullmatch(r"TRAP[A-Z0-9]+", keyword[9:]):
                raise GuardError("it declares a zsh trap function, which runs at points the guard cannot follow")
            self.append(_Scope("function", state.copy(), name=keyword[9:]))
        elif keyword in ("then", "do"):  # A body starts after its condition; `for` and `select` open no scope.
            kind = "if" if keyword == "then" else "loop"
            scope = self._top(kind)
            if scope is None or (kind == "loop" and scope.entry is not None):
                scope = _Scope(kind, start=at, restart=state.copy())
                self.append(scope)
            scope.entry, scope.body = state.copy(), at
        elif keyword in ("elif", "else") and (scope := self._top("if")) and scope.entry:
            scope.ends.append(state)
            scope.otherwise = keyword == "else"
            return scope.entry.copy(), None
        elif keyword == ")":
            if (scope := self._top("case")) is None:
                scope = _Scope("case")
                self.append(scope)
            if scope.entry is None:
                scope.entry = state.copy()
        elif keyword in _CASE_ENDS and (scope := self._top("case")) and scope.entry:
            scope.ends.append(state)  # A branch ended; after `;&` or `;;&` the next may start there too.
            return (scope.entry.copy() if keyword == ";;" else scope.entry.join(state)), None
        elif keyword == "{":
            if scope := self.unopened():
                scope.opened, scope.start = True, at
            else:
                self.append(_Scope("{"))
        elif keyword in _CLOSERS and (scope := self._top(*_CLOSERS[keyword])):
            self.pop()
            if scope.kind != "{" and scope.entry is not None:
                scope.stop, scope.end = at, state
                skipped = [] if scope.otherwise else [scope.entry]  # No branch, loop pass or call ran.
                return state.join(*scope.ends, *skipped), scope if scope.kind in ("loop", "function") else None
        return state, None


def _slice(script: list, start: tuple[int, int], stop: tuple[int, int]) -> list:
    """The part of `script` from the keyword at `start` to the one at `stop`: the pipelines between them, the first
    with only its keywords from `start` on, then the keywords before `stop`, whose pipeline runs after the part."""
    (first, offset), (last, position) = start, stop
    if start >= stop:
        return []
    head, tail = script[first], script[last]
    if not isinstance(head, Pipeline) or not isinstance(tail, Pipeline):
        raise GuardError("a compound command the guard cannot follow")
    if first == last:
        return [Pipeline((), None, head.keywords[offset:position])]
    return [Pipeline(head, head.operator, head.keywords[offset:], head.certain, head.negated, head.coprocess),
            *script[first + 1:last],
            Pipeline((), None, tail.keywords[:position])]


def _value(command: Command) -> bool:
    """Whether a PowerShell command is a script block or hash table alone, a value it prints without running."""
    return (command.dialect == "pwsh" and not command.called and not command.redirects and len(command.words) == 1
            and [kind for kind, _ in command.words[0].parts] == ["block"])


def _pwsh_function(command: Command) -> tuple[str, list] | None:
    """The name and body a PowerShell `function NAME { … }` or `filter NAME { … }` declares."""
    if command.dialect != "pwsh" or len(command.words) < 3:
        return None
    keyword, name, body = command.words[0].plain(), command.words[1].plain(), command.words[-1].parts
    if (keyword or "").lower() not in ("function", "filter") or not name or len(body) != 1 or body[0][0] != "block":
        return None
    return name.rpartition(":")[2].lower(), body[0][1]  # A scope such as `global:` is not part of the name.


# Homebrew installs GNU tools on macOS with a g prefix.
_GNU = frozenset(f"g{name}" for name in (
    "rm", "rmdir", "find", "xargs", "env", "timeout", "nice", "nohup", "stdbuf", "cp", "mv", "cat", "tac", "nl", "head",
    "tail", "od", "strings", "base64", "base32", "sed", "grep", "egrep", "fgrep", "awk", "tar", "dd", "sort", "cut",
    "uniq", "comm", "paste", "diff", "cmp", "ls", "stat", "wc", "echo", "printf", "readlink", "realpath", "basename",
    "dirname", "mkdir"))


def _reorders(shell: Shell) -> bool:
    """Whether pushd, popd, dirs or a PowerShell location command does more than save, restore or list folders or
    change to one: it has an option or `+N` the guard does not read."""
    words = [shell.text(index) for index in range(1, len(shell.argv))]
    if shell.dialect == "pwsh":
        return any(word is not None and word.startswith("-") and word.lower() not in _LOCATION_SWITCHES
                   for word in words)
    return shell.dialect == "posix" and any(word is not None and word[:1] in ("-", "+") for word in words)


def _unfollowed(shell: Shell) -> str | None:
    """Why the guard cannot follow a POSIX builtin: a trap or mapfile's callback runs commands at points it cannot
    see, and alias, enable and disable change what later command names run."""
    name, texts = shell.program, shell.texts()
    if name == "trap":
        index = 0
        while texts and index < len(texts) and re.fullmatch(r"-[lpP]+", texts[index]):
            index += 1
        rest = None if texts is None else texts[index + (texts[index:index + 1] == ["--"]):]
        if rest is None or (len(rest) > 1 and rest[0] not in ("", "-") and not rest[0].isdigit()):
            return "it sets a trap, whose commands run at points the guard cannot follow"
    elif name in ("mapfile", "readarray") and any(text.startswith("-") and "C" in text for text in texts or []):
        return f"{name} -C runs a callback at points the guard cannot follow"
    elif name in ("alias", "enable", "disable") and (texts is None or any(
            "=" in text if name == "alias" else not text.startswith("-") for text in texts)):
        return f"{name} changes what later command names run, which the guard does not follow"
    return None


def _set_names(shell: Shell) -> list[str]:
    """The variables a POSIX builtin that sets or unsets them by name changes: the names among its words and the
    ones it always sets, or the target of printf's or print's -v. A word only the shell knows may name any."""
    name, texts = shell.program or "", shell.texts()
    if name in ("printf", "print"):
        for index in range(1, len(shell.argv)):
            text = shell.text(index)
            if text is None or text == "--" or not text.startswith("-"):
                break
            if "v" in text[1:]:  # -v NAME, -vNAME, or a cluster such as print's -rv NAME.
                target = text[text.index("v") + 1:] or shell.text(index + 1)
                if target is None:
                    raise GuardError(f"{name} -v sets a variable whose name only the shell knows")
                return [target] if _NAME.fullmatch(target) else []
        return []
    if texts is None:
        raise GuardError(f"{name} sets a variable whose name only the shell knows")
    return [text for text in texts if _NAME.fullmatch(text)] + list(_SETTERS[name])


def _piped_read(pipeline: list) -> str | None:
    """The variable `… | while read NAME` sets to each line the command before it prints: NAME, or REPLY without
    one. None for any other pipeline, or a read that splits the line or reads elsewhere."""
    if not isinstance(pipeline, Pipeline) or len(pipeline) < 2 or pipeline.keywords[-1:] != ("while",):
        return None
    command = pipeline[-1]
    if not isinstance(command, Command) or command.redirects or command.stdin:
        return None
    texts = [word.plain() for word in dropwhile(_assignment, command.words)]
    if texts[:1] != ["read"] or None in texts:
        return None
    names, index = [], 1
    while index < len(texts):
        text = texts[index] or ""
        if re.fullmatch(r"-[rse]*d", text):  # -d takes the delimiter that ends a line.
            index += 1
        elif not re.fullmatch(r"-[rse]+", text):
            if text.startswith("-"):
                return None  # Such as -u, which reads another file, or -a and -n, which split the line.
            names.append(text)
        index += 1
    return None if len(names) > 1 or not all(map(_NAME.fullmatch, names)) else names[0] if names else "REPLY"


_ENV_ESCAPES = {"f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", '"': '"', "#": "#", "$": "$", "'": "'",
                "\\": "\\"}


def _env_split(text: str, value: Callable[[str], str | None]) -> list[str | None]:
    """The words `env -S` splits text into, as GNU and BSD env do: with quotes and backslash escapes, `\\_` parting
    words, and `#` at a word's start or `\\c` ending the text. `${NAME}` takes the variable's `value`; a word built
    from one the guard doesn't know is None."""
    words: list[str] = []
    unknown: set[int] = set()  # The words an unknown `${NAME}` builds.
    single = double = False
    new = True  # The next character starts a word.
    index = 0
    while index < len(text):
        char, after = text[index], text[index + 1:index + 2]
        index += 1
        part: str | None = char
        if char == "'" and not double or char == '"' and not single:
            single, double, part = single != (char == "'"), double != (char == '"'), ""
        elif char in " \t\n\v\f\r" and not (single or double):
            new = True
            continue
        elif char == "#" and new:
            break
        elif char == "\\" and not (single and after not in ("\\", "'")):
            index += 1
            if after in ("_", "c") and not double:
                if after == "c":
                    break
                new = True
                continue
            if after not in _ENV_ESCAPES and after != "_":
                raise GuardError(f"env -S text holds an escape env rejects: \\{after}")
            part = " " if after == "_" else _ENV_ESCAPES[after]
        elif char == "$" and not single:
            if not (found := re.match(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", text[index:])):
                raise GuardError("env -S text expands more than ${NAME}")
            index += found.end()
            part = value(found[1])
        if new:
            words.append("")
            new = False
        if part is None:
            unknown.add(len(words) - 1)
        else:
            words[-1] += part
    else:
        if single or double:
            raise GuardError("env -S text leaves a quote open")
    return [None if position in unknown else word for position, word in enumerate(words)]


def _program(text: str) -> str:
    """A command word as the program it runs: its basename in lowercase, without `.exe`, zsh's `=` prefix, npx's
    `@version` or Homebrew's g prefix of a GNU tool."""
    name = re.split(r"[\\/]", text.lstrip("="))[-1].lower()
    name = name[:1] + name[1:].split("@", 1)[0]
    for suffix in (".exe", ".cmd", ".bat", ".com"):
        name = name.removesuffix(suffix)
    return name[1:] if name in _GNU else name


def wild(text: str) -> bool:
    return any(char in text for char in "*?[")


def _assignment(word: Word) -> tuple[str, Word | None] | None:
    """`NAME=value` before a POSIX command: the name and the value's word, or None as the value of `NAME+=…`."""
    first = word.parts[0] if word.parts else ("", "")
    if first[0] != "raw" or not (match := re.match(r"([A-Za-z_]\w*)(\+?)=", first[1])):
        return None
    rest = word.parts[0][1][match.end():]
    return match[1], None if match[2] else Word(([("raw", rest)] if rest else []) + word.parts[1:])


def _split_top(text: str, separator: str) -> list[str]:
    parts, level, start = [], 0, 0
    for index, char in enumerate(text):
        level += {"{": 1, "}": -1}.get(char, 0)
        if char == separator and level == 0:
            parts.append(text[start:index])
            start = index + 1
    return [*parts, text[start:]]


def braces(text: str) -> list[str]:
    """Bash brace expansion of comma lists; ranges and lone braces stay literal."""
    level, start = 0, -1
    for index, char in enumerate(text):
        if char == "{":
            start = index if level == 0 else start
            level += 1
        elif char == "}" and level:
            level -= 1
            if level == 0 and len(options := _split_top(text[start + 1:index], ",")) > 1:
                head, tail = text[:start], text[index + 1:]
                return [expanded for option in options for expanded in braces(head + option + tail)][:CANDIDATES + 1]
    return [text]


def _brace_words(parts: list[tuple[str, Any]]) -> list[list[tuple[str, Any]]]:
    """A POSIX word's brace expansion across its parts, which bash runs before any other: quoted text and
    expansions stand whole inside each alternative."""
    if not any(kind == "raw" and "{" in value for kind, value in parts) or any(
            isinstance(value, str) and "\0" in value for _, value in parts):
        return [parts]
    template = "".join(value if kind == "raw" else f"\0{index}\0" for index, (kind, value) in enumerate(parts))
    found = []
    for option in braces(template):
        pieces = option.split("\0")
        found.append(_merged([parts[int(piece)] if position % 2 else ("raw", piece)
                              for position, piece in enumerate(pieces) if position % 2 or piece]))
    return found


def _windows_path(text: str) -> str | None:
    """A Windows path in one spelling: device prefixes, MSYS `/c/…`, forward slashes, stream suffixes, and the
    trailing dots and spaces Windows ignores, all removed, and a drive's administrative share on this machine, as
    in `\\\\localhost\\c$`, read as the drive. A device path naming no drive, such as a volume GUID, is None."""
    if match := re.match(r"[\\/]{2}[?.][\\/](UNC[\\/])?", text, re.IGNORECASE):
        text = ("\\\\" if match[1] else "") + text[match.end():]
        if not match[1] and not re.match(r"[A-Za-z]:", text):
            return None
    elif match := re.match(r"/(?:cygdrive/)?([A-Za-z])(?=/|$)", text):
        text = f"{match[1].upper()}:{text[match.end():] or '/'}"
    if (share := re.match(r"[\\/]{2}([^\\/]+)[\\/]([A-Za-z])\$(?=[\\/]|$)", text)) and _this_machine(share[1]):
        rest = text[share.end():] or "\\"
        text = f"{share[2].upper()}:{rest}"
    drive, rest = ntpath.splitdrive(text.replace("/", "\\"))
    parts = [part if part in (".", "..") else part.split(":")[0].rstrip(". ") for part in rest.split("\\")]
    return drive + "\\".join(parts)



def _this_machine(host: str) -> bool:
    """Whether a UNC host names this machine: localhost, a 127.x.x.x address, ::1 as Windows writes it in a UNC
    path, or the computer's name, alone or with its domain."""
    host, name = host.lower(), os.environ.get("COMPUTERNAME", "").lower()
    return bool(re.fullmatch(r"localhost|127(?:\.\d{1,3}){3}|0--1\.ipv6-literal\.net", host)) or bool(
        name and (host == name or host.startswith(name + ".")))

@dataclass(frozen=True)
class Target:
    """A path a command acts on, or None when no value is known; `contents` means only what lies inside it, and
    `unplaced` a path written relative to a folder the guard cannot resolve."""
    path: str | None
    shown: str
    contents: bool = False
    unplaced: bool = False


_FIND_NON_TESTS = frozenset({"-delete", "-print", "-print0", "-printf", "-ls", "-prune", "-quit", "-depth", "-d",
                             "-xdev", "-mount", "-x", "-follow", "-noleaf", "-ignore_readdir_race",
                             "-noignore_readdir_race", "-warn", "-nowarn", "-daystart", "-not", "-a", "-and", "-o",
                             "-or", "-true"})


def option_pairs(args: list[list[Value] | None], *, short: str = "", optional: str = "",
                 long: Collection[str] = frozenset(), names: Collection[str] = (),
                 start: int = 0) -> Iterator[tuple[str | None, list[Value] | None]]:
    """GNU-style arguments as (option, value) pairs; operands come as (None, values). Short options in `short`
    and long options in `long` take a value, attached or in the next argument; those in `optional` take only an
    attached one. `--` ends options. A long option cut to a unique prefix of one in `names` stands for it, as Git
    and GNU tools read it."""
    index, options = start, True
    while index < len(args):
        values = args[index]
        text = values[0].text if values and len(values) == 1 and values[0].feed is None else None
        span = values[0].span if values else None  # An attached value keeps its word's.
        index += 1
        if not options or text is None or text == "-" or not text.startswith("-"):
            yield None, values
        elif text == "--":
            options = False
        elif text.startswith("--"):
            name, equals, value = text.partition("=")
            name = abbreviation(name, names) or name
            if equals:
                yield name, [Value(value, span=span)]
            elif name in long and index < len(args):
                yield name, args[index]
                index += 1
            else:
                yield name, None
        else:
            for position, char in enumerate(text[1:], 2):
                if char in short or char in optional:
                    rest = text[position:]
                    if rest:
                        yield f"-{char}", [Value(rest, span=span)]
                    elif char in short and index < len(args):
                        yield f"-{char}", args[index]
                        index += 1
                    else:
                        yield f"-{char}", None
                    break
                yield f"-{char}", None


def abbreviation(prefix: str, names: Collection[str]) -> str | None:
    """The one name a prefix stands for, as PowerShell parameters and Git or GNU long options resolve; None when
    no name or several start with it."""
    matches = [name for name in names if name.startswith(prefix)]
    return prefix if prefix in names else matches[0] if len(matches) == 1 else None


_CLASSES = {  # What each POSIX class matches in ASCII, as a bracket's body fnmatch reads, with no `/`, `\` or
    # `:`, which no file name holds and Windows paths split at.
    "alpha": "a-zA-Z", "upper": "A-Z", "lower": "a-z", "digit": "0-9", "xdigit": "0-9A-Fa-f", "alnum": "0-9A-Za-z",
    "word": "0-9A-Za-z_", "punct": '"-.;-@[-`{-~!', "graph": '"-~!', "print": " -~", "space": " \t\n\v\f\r",
    "blank": " \t", "cntrl": "\x01-\x1f\x7f"}
_LOCALE = "\x80-" + chr(0x10FFFF)  # What a locale may add past ASCII.
_ANY = "\x01-" + chr(0x10FFFF)
_BRACKET = re.compile(r"\[([!^]?)(\]?(?:\[(?::[^:\]\0]*:|=[^=\]\0]*=|\.[^.\]\0]*\.)\]|[^\]\0])*)\]")
_BRACKET_ITEM = re.compile(r"\[(?::([^:\]]*):|=([^=\]]*)=|\.([^.\]]*)\.)\]|(.)", re.DOTALL)


def _bash_brackets(pattern: str) -> str:
    """A bash glob's bracket expressions as fnmatch reads them: one negated with `^` as with `!`, and a POSIX
    class, equivalence class or collating symbol as the characters it may match, ASCII ones exactly and, outside a
    negated bracket, any past ASCII a locale may add, so the guard matches at least what bash matches."""
    out, index = [], 0
    while index < len(pattern):
        if not (found := _BRACKET.match(pattern, index)):
            out.append(pattern[index])
            index += 1
            continue
        negated, body = bool(found[1]), ""
        for item in _BRACKET_ITEM.finditer(found[2]):
            name, same, symbol, char = item.groups()
            if char is not None:
                body += char
            elif name in _CLASSES:
                body += _CLASSES[name] + ("" if negated or name in ("digit", "xdigit") else _LOCALE)
            elif name is None and len(text := same if same is not None else symbol) == 1 and text not in "/\\:":
                body += text + ("" if negated else _LOCALE)
            elif not negated:  # An unknown class or a named symbol may match anything.
                body += _ANY
        out.append(f"[{'!' if negated else ''}{body}]" if body else "?")  # Excluding nothing matches anything.
        index = found.end()
    return "".join(out)


def _dot_parts(part: str) -> list[str]:
    """The names `.` and `..` a glob part matches in bash before 5.2, where later versions skip them: those it
    matches when it starts with a literal dot, as `.*`, `.?` and `.[.]` do."""
    if not part.startswith(".") or not any(char in part for char in "*?["):
        return []
    return [name for name in (".", "..") if fnmatch.fnmatchcase(name, part)]


def _shell_glob(pattern: str, root_dir: str | None = None) -> Iterator[str]:
    """What a POSIX shell's glob matches: glob's matches, and those reached through a `.` or `..` that bash before
    5.2 matches for a part that starts with a literal dot, so `.[.]/x` may name `../x`."""
    yield from glob.iglob(pattern, root_dir=root_dir)
    parts = re.split(r"([\\/])", pattern)
    choices = [[part, *_dot_parts(part)] if index % 2 == 0 else [part] for index, part in enumerate(parts)]
    if prod(len(choice) for choice in choices) > CANDIDATES:
        raise GuardError("a glob holds more parts that may match . or .. than the guard reads")
    for picked in islice(product(*choices), 1, None):  # The first pick is the pattern itself.
        yield from glob.iglob("".join(picked), root_dir=root_dir)


class ShellReader:
    """One host event's shell command or path, read with paths in the host's flavor and the environment as it
    is now: every simple command it runs, nested ones included, with the values its words can take."""

    SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "mksh", "ash", "fish"})
    BARE_SHELLS = frozenset({"sh", "dash", "ash"})  # Shells that may read no `$'…'` quote, as dash doesn't.

    WRAPPERS: ClassVar[dict[str, set[str]]] = {  # Each wrapper's options that take a value.
        "sudo": {"-a", "-c", "-u", "-g", "-C", "-D", "-h", "-p", "-r", "-R", "-t", "-T", "-U", "--auth-type",
                 "--login-class", "--user", "--group", "--chdir", "--chroot", "--host", "--prompt", "--role",
                 "--type", "--close-from", "--command-timeout", "--other-user"},
        "doas": {"-a", "-u", "-C"}, "command": set(), "builtin": set(), "exec": {"-a"}, "nohup": set(),
        "env": {"-a", "-u", "-C", "-L", "-P", "-S", "-U", "--argv0", "--unset", "--chdir", "--split-string",
                "--env0-from"},
        "time": {"-f", "-o", "--format", "--output"}, "nice": {"-n", "--adjustment"},
        "ionice": {"-c", "-n", "-p", "-P", "-u", "--class", "--classdata", "--pid", "--pgid", "--uid"},
        "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
        "timeout": {"-s", "-k", "--signal", "--kill-after"}, "caffeinate": {"-t", "-w"}, "chronic": set(),
        "unbuffer": set(), "busybox": set(), "setsid": set(),
        "npx": {"-c", "-C", "-p", "-w", "--call", "--package", "--prefix", "--workspace"},
        "bunx": {"-p", "--cwd", "--package"}, "pnpx": {"-C", "--dir", "--package"},
        "flock": {"-w", "-E", "-c", "--timeout", "--wait", "--conflict-exit-code", "--command"},
        "watch": {"-n", "-q", "--interval", "--equexit"},
        "xargs": {"-a", "-d", "-E", "-I", "-J", "-L", "-n", "-P", "-R", "-S", "-s", "--arg-file", "--delimiter",
                  "--max-args", "--max-procs", "--max-chars", "--process-slot-var"},
    }

    OPERAND_WRAPPERS: ClassVar[dict[str, int]] = {"timeout": 1, "flock": 1}  # Operands before the wrapped command: a duration, a lock file.
    # Options a value only joins.
    OPTIONAL_VALUES: ClassVar[dict[str, set[str]]] = {"xargs": {"-i", "-e", "-l"}, "watch": {"-d"}}
    FOLDER_WRAPPERS = frozenset({"sudo", "env", "npx", "pnpx"})  # Wrappers an option of which may move the folder.
    OPEN_WRAPPERS = frozenset({"npx", "pnpx", "bunx"})  # They read npm, pnpm or bun settings, which may take values.

    def __init__(self, event: dict[str, Any], target_dir: str | os.PathLike[str], host: str | None = None):
        self.host = host
        self.nt = os.name == "nt"
        self.path = ntpath if self.nt else posixpath
        self.env = {key.upper(): value for key, value in os.environ.items()} if self.nt else dict(os.environ)
        tool, data = event.get("tool_name"), event.get("tool_input")
        if not isinstance(tool, str) or not isinstance(data, dict):
            raise GuardError("the event holds no tool_name and tool_input object")
        self.event, self.tool, self.data = event, tool, data
        target = self.resolve(os.fspath(target_dir), None, follow=True)
        if target is None:
            raise GuardError(f"the project root {os.fspath(target_dir)!r} is not an absolute path")
        self.target = target
        cwd = event.get("cwd")
        self.cwd = (self.resolve(cwd, None, follow=True) if isinstance(cwd, str) and cwd else None) or target
        home = ((self.env.get("USERPROFILE") or self.env.get("HOMEDRIVE", "") + self.env.get("HOMEPATH", ""))
                if self.nt else self.env.get("HOME") or os.path.expanduser("~"))
        self.home = self.resolve(home, None, follow=True) if home else None
        # A shell may name the folder it starts in as the host does, as an inherited PWD does, or by its path.
        self.pwd = self._names(self.cwd, [cwd, self.env.get("PWD")])
        self._temps: list[str] | None = None
        self._fed: dict[str, Shell] = {}  # The value standing for each item a lister hands a loop: see `_sentinel`.

    @property
    def shell_call(self) -> bool:
        return self.tool in ("Bash", "PowerShell")

    def toplevel(self, cwd: str) -> str | None:
        """The top of the Git work tree holding `cwd`, as Git reports it; None when the reader runs no Git."""
        return None

    # Paths.

    def absolute(self, text: str, cwd: str | None) -> str | None:
        """An absolute path in the host's flavor, or None when it depends on an unknown folder. On Windows a
        PowerShell drive or provider other than the file system's is unknown too."""
        if self.nt:
            text = re.sub(r"(?i)^(?:Microsoft\.PowerShell\.Core\\)?FileSystem::", "", text)
            if re.match(r"[A-Za-z][\w.-]*::|[A-Za-z][\w-]+:", text):
                return None
            text = _windows_path(text) or ""
        if not text or "\0" in text:
            return None
        if not self.path.isabs(text) or (self.nt and not ntpath.splitdrive(text)[0]):
            if cwd is None:
                return None
            text = self.path.join(cwd, text)
        return text

    def resolve(self, text: str, cwd: str | None, *, follow: bool = False) -> str | None:
        """Absolute, with `..` folded and links resolved; a final link resolves only when `follow` is set or a
        trailing separator or `/.` makes the system follow it."""
        absolute = self.absolute(text, cwd)
        if absolute is None or self.remote(absolute):
            return absolute and self.path.normpath(absolute)
        stripped = absolute.rstrip("/\\") or absolute
        head, tail = self.path.split(stripped)
        if follow or stripped != absolute or tail in ("", ".", ".."):
            return self.path.realpath(absolute)
        return self.path.join(self.path.realpath(head), tail)

    def remote(self, path: str) -> bool:
        """A Windows UNC path, compared as written: resolving or globbing it would wait on the network."""
        return self.nt and path.startswith("\\\\")

    def key(self, path: str) -> str:
        return self.path.normcase(path)

    def inside(self, child: str, parent: str, *, strict: bool = False) -> bool:
        child, parent = self.key(child), self.key(parent)
        if child == parent:
            return not strict
        return child.startswith(parent if parent.endswith(self.path.sep) else parent + self.path.sep)

    def is_root(self, path: str) -> bool:
        return self.path.splitdrive(path)[1] in ("", "/", "\\")

    def temps(self) -> list[str]:
        """Temp folders, read at call time; one that is a root, `H` or a parent of `H` is ignored."""
        if self._temps is None:
            names = [self.env.get(name) for name in ("TMPDIR", "TEMP", "TMP")]
            self._temps = [path for name in [*names, *(() if self.nt else ("/tmp", "/private/tmp"))]
                           if name and (path := self.resolve(name, None, follow=True))
                           and not self.is_root(path) and not (self.home and self.inside(self.home, path))]
        return self._temps

    def in_temp(self, path: str, *, strict: bool = True) -> bool:
        return any(self.inside(path, temp, strict=strict) for temp in self.temps())

    # Paths a command acts on.

    def targets(self, values: list[Value] | None, cwd: str | None, *, follow: bool = False) -> list[Target]:
        """The paths one argument names: each value, globs expanded, and the start paths of a feeding `find`.
        `follow` resolves a final link, for a command that follows it."""
        if values is None:
            return [Target(None, "a value only the shell knows")]
        found: list[Target] = []
        for value in values:
            if value.feed is not None:
                found.extend(self.items(value.feed))
            elif value.pattern is None:
                found.append(self._target(value.text, cwd, follow))
            else:
                found.extend(self._globbed(value, cwd, follow))
        return found

    def items(self, feed: Shell) -> list[Target]:
        """What the input or output of `feed` stands for: what a find visits, or input the guard cannot resolve."""
        return self.find_targets(feed)[1] if feed.program == "find" else [Target(None, "piped input")]

    def _target(self, text: str, cwd: str | None, follow: bool) -> Target:
        path = self.resolve(text, cwd, follow=follow)
        unplaced = path is None and cwd is None and self.absolute(text, self.target) is not None
        return Target(path, text, unplaced=unplaced)

    def _globbed(self, value: Value, cwd: str | None, follow: bool) -> list[Target]:
        """A glob whose last part is only wildcards names its folder; others match on disk, or stand as written."""
        separators = "\\/" if self.nt else "/"
        text, pattern = value.text.rstrip(separators), (value.pattern or "").rstrip(separators)
        tail = re.split(f"[{re.escape(separators)}]", pattern)[-1]
        if text == value.text and re.fullmatch(r"(?:\*+|\?|\[[^\]]*\])+", tail):
            cut, pattern_cut = (max(item.rfind(separator) for separator in separators) for item in (text, pattern))
            folder = Value(text[:cut + 1] if cut >= 0 else ".", pattern[:pattern_cut + 1] if pattern_cut >= 0 else ".")
            return [Target(target.path, value.text, unplaced=target.unplaced)
                    for target in self._globbed(folder, cwd, follow)]
        absolute = self.absolute(value.pattern or value.text, cwd)
        matches = list(islice(_shell_glob(absolute), GLOB_LIMIT + 1)) if absolute and not self.remote(absolute) else []
        if len(matches) > GLOB_LIMIT:
            return [Target(None, value.text)]
        if not matches:
            return [self._target(value.text, cwd, follow)]
        return [Target(self.resolve(match, None, follow=follow), match) for match in sorted(matches)]

    def find_targets(self, shell: Shell) -> tuple[bool, list[Target]]:
        """Whether a `find` deletes, and what it visits: its start paths, or only what lies inside one once tests
        filter what it finds and the start cannot be among it."""
        follow, starts, index = find_parts(shell)
        deletes = tested = deep = mixed = False
        named: list[tuple[str, str]] = []  # -name, -iname and -type tests with their values.
        while index < len(shell.argv):
            text = shell.text(index)
            index += 1
            if text in ("-exec", "-execdir", "-ok", "-okdir"):
                while index < len(shell.argv) and shell.text(index) not in (";", "+"):
                    index += 1
                index += 1
            elif text == "-delete":
                deletes = True
            elif text == "-files0-from":
                starts.append(None)  # Start paths from a file the guard does not read.
                index += 1
            elif text == "-mindepth":
                deep |= shell.text(index) not in ("0", None)
                index += 1
            elif text in ("-name", "-iname", "-type"):
                value = shell.text(index)
                index += 1
                tested, mixed = True, mixed or value is None
                named += [(text, value)] if value is not None else []
            elif text in ("-maxdepth", "-regextype", "-fprint", "-fprint0", "-fls", "-fprintf"):
                index += 2 if text == "-fprintf" else 1
            elif text in ("-o", "-or", ",", "!", "-not"):
                mixed = True  # The start may pass another branch.
            elif text and text.startswith("-") and text not in _FIND_NON_TESTS:
                tested = True
        targets = [target for values in starts or [[Value(".")]]
                   for target in self.targets(values, shell.cwd, follow=follow)]
        return deletes, [replace(target, contents=deep or (tested and self._skips_start(target, mixed, named)))
                         for target in targets]

    def _skips_start(self, target: Target, mixed: bool, named: list[tuple[str, str]]) -> bool:
        """Whether `find` leaves a start path itself alone: it cannot delete `.`, and a name or type test the start
        fails keeps it out."""
        if target.shown in (".", "./"):
            return True
        if mixed or target.path is None:
            return False
        name = self.path.basename(target.path.rstrip("\\/"))
        return any(value.count("d") == 0 and os.path.isdir(target.path) if test == "-type"
                   else not fnmatch.fnmatchcase(*((name.lower(), value.lower()) if test == "-iname" else (name, value)))
                   for test, value in named)

    # Files a lister hands on.

    def lists_children(self, shell: Shell) -> bool:
        """Whether a PowerShell command is Get-ChildItem, by a name or alias."""
        return shell.dialect == "pwsh" and (shell.program in _CHILD_LISTERS or (self.nt and shell.program == "ls"))

    def lister(self, shell: Shell) -> bool:
        """Whether a command hands on the files it finds, each a line or item: find, Get-ChildItem or Get-Item.
        PowerShell on Windows runs find.exe, which searches text."""
        if shell.program == "find":
            return not (self.nt and shell.dialect == "pwsh")
        return self.lists_children(shell) or (shell.dialect == "pwsh" and shell.program in ("get-item", "gi"))

    @staticmethod
    def items_source(feed: Shell | None) -> Shell | None:
        """The command whose items a PowerShell pipeline hands on, past Where-Object and Sort-Object."""
        while feed is not None and feed.feed is not None and feed.dialect == "pwsh" and feed.program in _PASSERS:
            feed = feed.feed
        return feed

    def _sentinel(self, feed: Shell) -> str:
        """The value of a variable a loop or `sh -c` sets to each file `feed` lists in turn. No shell value holds a
        NUL, and every reader of variables but `_handed` takes it as unknown."""
        text = next((text for text, shell in self._fed.items() if shell is feed), f"\0{len(self._fed)}\0")
        self._fed[text] = feed
        return text

    def _plain(self, found: list[str] | None) -> list[str] | None:
        """A variable's values; None while it stands for the files a lister finds."""
        return None if found is None or any(text in self._fed for text in found) else found

    def _handed(self, word: Word, state: _State, dialect: str) -> list[Value] | None:
        """The files a lister finds, for a word that is all of its output: a whole `$(find …)`, backquoted find or
        PowerShell `(Get-ChildItem …)`, or a variable a loop or `sh -c` sets to each of them in turn, or such an
        item's FullName or PSPath. None for any other word."""
        parts = word.parts
        if len(parts) == 1 and parts[0][0] in ("sub", "usub"):
            script = parts[0][1]
            if len(script) == 1 and len(script[0]) == 1 and isinstance(script[0][0], Command):
                shell = self.expand(script[0][0], state.copy(), None)
                if shell is not None and self.lister(shell):
                    return [Value("{}", feed=shell)]
            return None
        key = None
        if dialect == "posix" and len(parts) == 1 and parts[0][0] in ("var", "uvar"):
            key = parts[0][1]
        elif dialect == "posix" and len(parts) == 1 and parts[0][0] == "dyn":
            key = (match[1] or match[2]) if (match := _PARAMETER.fullmatch(parts[0][1])) else None
        elif dialect == "pwsh" and parts and parts[0][0] == "var" and (
                len(parts) == 1 or (len(parts) == 2 and parts[1][0] == "raw" and _ITEM_PATH.fullmatch(parts[1][1]))):
            lowered = parts[0][1].lower()
            key = None if lowered.startswith("env:") else "pwsh:" + lowered.split(":", 1)[-1]
        found = state.variables.get(key) if key else None
        return [Value("{}", feed=self._fed[found[0]])] if found and len(found) == 1 and found[0] in self._fed else None

    def _each_item(self, command: Command, feed: Shell | None, state: _State) -> dict[str, list[str]]:
        """The variables a PowerShell command's script blocks see set to each file a lister finds: ForEach-Object's
        `$_` and `$PSItem` after a lister, and the variable of `foreach ($NAME in …)` over a lister."""
        name = (command.words[0].plain() or "").lower() if command.dialect == "pwsh" and command.words else ""
        if name not in _FOREACH:
            return {}
        if (source := self.items_source(feed)) is not None:
            return dict.fromkeys(("pwsh:_", "pwsh:psitem"), [self._sentinel(source)]) if self.lister(source) else {}
        header = command.words[1].parts if name == "foreach" and len(command.words) == 3 else []
        script = header[0][1] if len(header) == 1 and header[0][0] == "sub" else []
        words = script[0][0].words if len(script) == 1 and len(script[0]) == 1 and isinstance(
            script[0][0], Command) else []
        if (len(words) < 3 or (words[1].plain() or "").lower() != "in" or len(words[0].parts) != 1
                or words[0].parts[0][0] != "var" or ":" in words[0].parts[0][1]):
            return {}
        listed = self._handed(words[2], state, "pwsh") if len(words) == 3 else None
        shell = listed[0].feed if listed else self.expand(Command(words[2:], [], "pwsh"), state.copy(), None)
        if shell is None or not self.lister(shell):
            return {}
        return {"pwsh:" + words[0].parts[0][1].lower(): [self._sentinel(shell)]}

    # Shell commands.

    @cached_property
    def commands(self) -> list[Shell]:
        """Every simple command the shell call runs, read in each dialect the host may use, each marked with the
        reading it belongs to."""
        command = self.data.get("command")
        if isinstance(command, list) and command and all(isinstance(word, str) for word in command):
            argv = [Word([("lit", word)]) for word in command]
            readings: Iterable[tuple[str, list]] = [("posix", [[Command(argv, [], "posix")]])]
        elif isinstance(command, str):
            readings = ((dialect, parse(command, dialect, 0, spans=True)) for dialect in self.dialects)
        else:
            raise GuardError("tool_input.command is not a string or a list of strings")
        found = []
        for dialect, script in readings:
            for shell in self.walk(script, _State(self.cwd, pwd=self.pwd)):
                shell.reading = dialect
                found.append(shell)
        return found

    @property
    def dialects(self) -> tuple[str, ...]:
        """The shells a command string may run in: Claude Code's Bash tool runs Git Bash on Windows; another host's
        may run PowerShell."""
        return (("pwsh",) if self.tool == "PowerShell" else ("posix", "pwsh") if self.nt and self.host != "claude"
                else ("posix",))

    @property
    def command_text(self) -> str:
        command = self.data.get("command")
        return " ".join(command) if isinstance(command, list) else str(command)

    def walk(self, script: list, state: _State, depth: int = 0) -> Iterator[Shell]:
        """Every simple command in order, nested ones included, with the folder and variables it sees; `state` ends
        as the script leaves it. What a command that may not run or may fail changes, after `&&` or `||`, in a
        compound command's body or in text no parser read, leaves only what both outcomes agree on; a list run in
        the background, or by `coproc`, changes nothing. Each command learns the pipelines `&&` makes it wait for:
        those joined to it by `&&` alone, with no keyword between, back to the start of its list or the pipeline
        after a `||`, each of one command whose status shows it ran and succeeded."""
        if depth > NESTING_LIMIT:
            raise GuardError(f"commands nest deeper than {NESTING_LIMIT} levels")
        scopes, current, before = _Scopes(), state, None  # `before`: the operator before this pipeline.
        start = succeeded = failed = current  # The state its list started from, and where the list stands so far.
        chain: frozenset[object] = frozenset()  # The steps the next pipeline needs, if `&&` joins it to this one.
        for index, pipeline in enumerate(script):
            operator, keywords, certain = ((pipeline.operator, pipeline.keywords, pipeline.certain)
                                           if isinstance(pipeline, Pipeline) else (None, (), True))
            member = before in ("&&", "||")  # It runs only once the pipeline before it succeeds, or fails.
            if member:
                current = (succeeded if before == "&&" else failed).copy()
            for position, keyword in enumerate(keywords):
                current, closed = scopes.enter(keyword, current, (index, position))
                if closed is not None and closed.kind == "loop":
                    current = yield from self._repeat(script, closed, current, depth)
                    for name in filter(None, map(_piped_read, _slice(script, closed.start, closed.body))):
                        current.variables[name] = None  # A pipeline's loop ran in a subshell, or read failed.
                elif closed is not None:
                    current.functions[f"posix {closed.name}"] = (_slice(script, closed.start, closed.stop),)
            if (function := scopes.unopened()) is not None:  # `name() ( … )`: a subshell is its body.
                scopes.pop()
                if not pipeline or not isinstance(pipeline[0], Group):
                    raise GuardError("it declares a function whose body is not { … } or ( … )")
                current.functions[f"posix {function.name}"] = ([Pipeline(pipeline[:1])],)
            if not member:
                start = current.copy()
            prior = current.copy()
            coprocess = isinstance(pipeline, Pipeline) and pipeline.coprocess  # It runs in a subshell of its own.
            sure = (not member and certain and not coprocess and all(scope.kind == "{" for scope in scopes)
                    and _list_end(script, index) != "&")
            needs = chain if before == "&&" and not keywords and certain else frozenset()
            step = object() if _stepped(pipeline, before) else None
            chain = needs | {step} if step else needs
            for shell in self._pipeline(pipeline, current.copy() if coprocess else current, depth, step):
                shell.sure &= sure
                shell.needs |= needs
                yield shell
            if not certain:
                current = start.join(current)
            if isinstance(pipeline, Pipeline) and pipeline.negated:  # `!` swaps its outcomes, so take both.
                current = prior.join(current)
            # A cd `&&` follows is taken to succeed, but one into a missing folder may fail and stay put.
            missing = (operator == "&&" and current.cwd not in (None, prior.cwd) and not self.remote(current.cwd)
                       and not os.path.isdir(current.cwd))
            fails = prior.join(current) if missing else current
            if before == "&&":
                succeeded, failed = current, failed.join(fails)
            elif before == "||":
                succeeded, failed = succeeded.join(current), fails
            else:
                succeeded, failed = current, fails
            if operator not in ("&&", "||"):  # The list ends.
                current = start if operator == "&" else succeeded if succeeded is failed else succeeded.join(failed)
            before = operator
        state.adopt(current)

    def _repeat(self, script: list, loop: _Scope, stopped: _State, depth: int) -> Generator[Shell, None, _State]:
        """A loop's condition and body may run again from where its body ended: walk them again from each state an
        earlier pass could leave, until a pass adds none, and return the states the loop may stop in."""
        restart, end = loop.restart, loop.end
        if restart is None or end is None:
            return stopped
        condition, body = _slice(script, loop.start, loop.body), _slice(script, loop.body, loop.stop)
        for _ in range(LOOP_PASSES):
            widened = restart.join(end)
            if widened == restart:
                return stopped
            restart, tested = widened, widened.copy()
            yield from _unsure(self.walk(condition, tested, depth + 1))
            end = tested.copy()
            yield from _unsure(self.walk(body, end, depth + 1))
            stopped = stopped.join(tested, end)
        raise GuardError(f"a loop changes its folder or variables on more than {LOOP_PASSES + 1} passes")

    def _call(self, shell: Shell, state: _State, depth: int) -> Iterator[Shell]:
        """A command that names a function runs its body in this shell, leaving `state` where a body it may run
        ends; one whose name only the shell knows may run any function, or none."""
        prefix, values = f"{shell.dialect} ", shell.argv[0] if shell.argv else None
        if values is None:
            names = [name for name in state.functions if name.startswith(prefix)]
            bodies = [body for name in names for body in state.functions[name]] + [[]] if names else []
        else:
            names = [prefix + (value.text.lower() if shell.dialect == "pwsh" else value.text) for value in values]
            bodies = ([body for name in names for body in state.functions.get(name, ([],))]
                      if any(name in state.functions for name in names) else [])
        ends = []
        for body in bodies:
            ran = state.copy()
            shells = self.walk(body, ran, depth + 1)
            yield from shells if len(bodies) == 1 else _unsure(shells)
            ends.append(ran)
        if ends:
            state.adopt(ends[0].join(*ends[1:]))

    def _pipeline(self, pipeline: list, state: _State, depth: int, step: object | None = None) -> Iterator[Shell]:
        """The commands of one pipeline, changing `state`, its one command marked with `step`. In a longer pipeline
        each command runs in a subshell, but zsh runs the last in the shell itself, so what that one changes may
        last."""
        feed, member = None, state
        chained = isinstance(pipeline, Pipeline) and pipeline.chained
        for position, item in enumerate(pipeline):
            member = state if len(pipeline) == 1 else state.copy()
            if isinstance(item, Group):
                yield from self.walk(item.body, member.copy(), depth + 1)
                feed = None
                continue
            each = self._each_item(item, feed, member)
            for nested in item.scripts():
                inner = member.copy()
                inner.variables.update(each)
                yield from _unsure(self.walk(nested, inner, depth + 1))
                if item.dialect == "pwsh":  # Its blocks and subexpressions run in this scope, when they run at all.
                    member.adopt(member.join(inner))
            if (function := _pwsh_function(item)) is not None:
                member.functions[f"pwsh {function[0]}"] = (function[1],)
            # A lone `$_` or `(Get-ChildItem …)` hands its items down the pipe; read it before the command runs.
            lone = item.dialect == "pwsh" and len(item.words) == 1
            handed = self._handed(item.words[0], member, "pwsh") if lone else None
            if (shell := self.expand(item, member, feed)) is None:
                continue
            shell.step = step
            yield shell
            yield from self.unwrap(shell, depth + 1, member)
            if not _value(item):
                self.effects(shell, member, chained and position == len(pipeline) - 1)
            if member.functions:
                yield from self._call(shell, member, depth)
            if member.opaque:  # Any command may be a function code the guard did not read defined.
                member.obscure()
            feed = handed[0].feed if handed else shell
        if member is not state:
            state.adopt(state.join(member))
        if (name := _piped_read(pipeline)) and feed is not None and feed.feed is not None and self.lister(feed.feed):
            state.variables[name] = [self._sentinel(feed.feed)]  # Each line the lister prints, in the loop's body.

    def expand(self, command: Command, state: _State, feed: Shell | None) -> Shell | None:
        """The command with its words expanded; assignments alone change `state` and run nothing."""
        words, prefixed = list(command.words), set()
        if command.dialect == "posix":
            for name, operator in command.defaulted():  # `${NAME:=…}` assigns NAME while it is unset or empty.
                found = self.variable(name, state, "posix")
                if operator == "::=" or found is None or (operator == ":=" and not all(found)):
                    state.variables[name] = None
            assignments = []
            while words and (assignment := _assignment(words[0])):
                assignments.append(assignment)
                words.pop(0)
            if not words:
                for name, value in assignments:
                    self._set(name, value, state)
                if not command.redirects:
                    return None
            prefixed = {name for name, _ in assignments}
            if words and (builtin := words[0].plain()) in _DECLARATIONS:
                # Their assignments expand as assignments do, so a leading ~ is the home folder.
                options = [plain for word in words[1:] if (plain := word.plain() or "").startswith("-")]
                if builtin != "export" and any("n" in option for option in options):
                    raise GuardError(f"{builtin} -n declares a name reference, which the guard does not follow")
                exports = builtin == "export" or any(re.fullmatch(r"-\w*x\w*", option) for option in options)
                functions = any(re.fullmatch(r"-\w*f\w*", option) for option in options)
                for word in words[1:]:
                    assignment = _assignment(word)
                    if assignment:
                        self._set(*assignment, state)
                    name = assignment[0] if assignment else self._declared(word, builtin, state)
                    if exports and _NAME.fullmatch(name):
                        state.exported.add(f"function {name}" if functions else name)
        elif (command.dialect == "pwsh" and len(words) >= 2 and words[1].plain() == "="
              and len(words[0].parts) == 1 and words[0].parts[0][0] == "var"):
            values = self.values(words[2], state, "pwsh") if len(words) == 3 else None
            self.assign(words[0].parts[0][1], [item.text for item in values] if values else None, state, "pwsh")
            return None
        redirects = [(operator, self.values(target, state, command.dialect)) for operator, target in command.redirects]
        argv: list[list[Value] | None] = []
        heads: list[str | None] = []
        listed: set[int] = set()
        for word in words:
            items = self._handed(word, state, command.dialect) if argv else None  # An argument, not the name.
            fields = [items] if items else self.fields(word, state, command.dialect)
            head = self._head(word, state, command.dialect) if None in fields else None
            if word.listed and fields:
                listed.add(len(argv))
            argv.extend(fields)
            heads.extend(head if values is None else None for values in fields)
        # The kernel finds a POSIX command's paths from the physical folder, while PowerShell's own commands and
        # Windows fold `..` against the folder's name first, so past a link their relative paths are unknown.
        cwd = state.cwd if state.pwd == (state.cwd,) or command.dialect == "posix" and not self.nt else None
        return Shell(argv, redirects, cwd, command.dialect, feed,
                     self.values(command.stdin, state, command.dialect) if command.stdin else None,
                     environment=frozenset(prefixed | state.exported), heads=tuple(heads), prefixed=frozenset(prefixed),
                     listed=frozenset(listed), pwd=state.place[1])

    def _declared(self, word: Word, builtin: str, state: _State) -> str:
        """The name a declaration's word other than a plain assignment gives. A quoted or expanded NAME=value
        assigns its text, and local, declare or typeset NAME leaves NAME unknown: unset, in a function."""
        found = self.values(word, state, "posix")
        if found is None or len(found) != 1:
            raise GuardError(f"{builtin} names a variable only the shell knows")
        name, equals, value = found[0].text.partition("=")
        if equals and _NAME.fullmatch(base := name.removesuffix("+")):
            state.variables[base] = None if name.endswith("+") else [value]
            self._inherited(base, state)
            return base
        if builtin in ("local", "declare", "typeset") and _NAME.fullmatch(name):
            state.variables[name] = None
        return name

    def _head(self, word: Word, state: _State, dialect: str) -> str | None:
        """The text an unknown word surely starts with while it stays one word: the value of its text before the
        first expansion."""
        if word.splits:
            return None
        values = self.values(Word(list(takewhile(lambda part: part[0] in ("lit", "raw"), word.parts))), state, dialect)
        return values[0].text if values and len(values) == 1 and values[0].pattern is None else None

    def _set(self, name: str, value: Word | None, state: _State) -> None:
        """A POSIX assignment; `NAME+=…` leaves the value unknown."""
        values = self.values(value, state, "posix") if value is not None else None
        state.variables[name] = [item.text for item in values] if values else None
        self._inherited(name, state)

    def _inherited(self, name: str, state: _State) -> None:
        """A variable the shell got from its environment stays exported when it is set, so later commands get it."""
        if (name.upper() if self.nt else name) in self.env:
            state.exported.add(name)

    def values(self, word: Word, state: _State, dialect: str) -> list[Value] | None:
        """The values a word can take, or None when any part is unknown."""
        found = self._expanded(word, state, dialect, split=False)
        return None if found is None else [Value(text, pattern if wild else None, span=word.span)
                                           for text, pattern, wild in found]

    def fields(self, word: Word, state: _State, dialect: str) -> list[list[Value] | None]:
        """The arguments a word makes. An unquoted expansion splits at blanks, and one that comes to nothing
        leaves no argument; a word that would split differently for different values is one unknown argument."""
        if dialect != "posix" or not any(kind in ("uvar", "usub") for kind, _ in word.parts):
            return [self.values(word, state, dialect)]
        found = self._expanded(word, state, dialect, split=True)
        if found is None:
            return [None]
        quoted = any(kind == "lit" for kind, _ in word.parts)
        if not any("\0" in text for text, _, _ in found):
            if not quoted and all(text == "" for text, _, _ in found):
                return []  # It comes to nothing, so it makes no argument.
            return [[Value(text, pattern if wild else None, span=word.span) for text, pattern, wild in found]]
        if len(found) > 1:
            return [None]
        text, pattern, _ = found[0]
        fields: list[list[Value] | None] = [
            [Value(piece, piece_pattern if piece_pattern != glob.escape(piece) else None)]
            for piece, piece_pattern in zip(text.split("\0"), pattern.split("\0"), strict=True) if piece]
        return fields or ([[Value("")]] if quoted else [])

    def _expanded(self, word: Word, state: _State, dialect: str, *, split: bool) -> list[tuple[str, str, bool]] | None:
        """(text, glob pattern, holds an unquoted wildcard) for each value of a word, braces expanded first across
        its parts; None when any part is unknown. With `split`, a NUL marks each run of blanks in an unquoted
        expansion, where the shell splits the word."""
        found: list[tuple[str, str, bool]] = []
        for parts in _brace_words(word.parts) if dialect == "posix" else [word.parts]:
            results = [("", "", False)]
            for index, (kind, value) in enumerate(parts):
                if kind == "lit":
                    pieces = [(value, glob.escape(value), False)]
                elif kind == "raw":
                    pieces = self._raw(value, index == 0, state, dialect)
                elif kind in ("var", "uvar", "sub", "usub"):
                    texts = (self.variable(value, state, dialect) if kind in ("var", "uvar")
                             else self._substitution(value, state))
                    expanded = [] if texts is None else [
                        (text, glob.escape(text), False) if kind in ("var", "sub") else self._unquoted(text, state, split)
                        for text in texts]
                    pieces = [piece for piece in expanded if piece is not None]
                    pieces = None if texts is None or len(pieces) < len(expanded) else pieces
                else:
                    pieces = None
                if pieces is None:
                    return None
                results = [(text + piece, pattern + piece_pattern, wild or piece_wild)
                           for text, pattern, wild in results for piece, piece_pattern, piece_wild in pieces]
                if len(results) > CANDIDATES:
                    return None
            found.extend((text, _bash_brackets(pattern), wild) if dialect == "posix" else (text, pattern, wild)
                         for text, pattern, wild in results)
            if len(found) > CANDIDATES:
                return None
        return found

    @staticmethod
    def _unquoted(text: str, state: _State, split: bool) -> tuple[str, str, bool] | None:
        """An unquoted expansion's value, whose wildcards glob. With `split`, a NUL marks each run of blanks, and
        a field separator the call sets leaves it unknown."""
        if split:
            if state.variables.get("IFS", [" \t\n"]) != [" \t\n"]:
                return None
            text = re.sub(r"[ \t\n]+", "\0", text)
        return text, text, wild(text)

    def _raw(self, text: str, first: bool, state: _State, dialect: str) -> list[tuple[str, str, bool]] | None:
        if self.nt and "%" in text:
            found = {name: self._cmd_variable(name, state) for name in re.findall(r"%([A-Za-z_][\w()]*)%", text)}
            if None in found.values():
                return None
            text = re.sub(r"%([A-Za-z_][\w()]*)%", lambda match: found[match[1]] or "", text)
        heads: list[str] | None = [""]
        if first and dialect in ("posix", "pwsh") and text.startswith("~"):
            if re.match(r"~(?:$|/)" if not self.nt else r"~(?:$|[/\\])", text):
                home = self._home(state)
                heads, text = None if home is None else [home], text[1:]
            elif dialect == "posix" and re.match(r"~\+(?:$|/)", text):
                heads, text = self.variable("PWD", state, "posix"), text[2:]
            elif dialect == "posix":
                return None  # ~user and ~- name folders the guard cannot know.
        if not heads:
            return None
        return [(head + text, glob.escape(head) + text, wild(text)) for head in heads]

    def variable(self, name: str, state: _State, dialect: str) -> list[str] | None:
        return self._plain(self._variable(name, state, dialect))

    def _variable(self, name: str, state: _State, dialect: str) -> list[str] | None:
        if dialect == "pwsh":
            lowered = name.lower()
            if lowered.startswith("env:"):
                if lowered in state.variables:
                    return state.variables[lowered]
                found = None if state.opaque else self.env.get(name[4:].upper() if self.nt else name[4:])
                return None if found is None else [found]
            key = "pwsh:" + lowered.split(":", 1)[-1]
            if key in state.variables:
                return state.variables[key]
            return {"pwsh:home": [self.home] if self.home else None,
                    "pwsh:pwd": list(state.place[1]) or None}.get(key)
        if name in state.variables:
            return state.variables[name]
        if name == "PWD":
            return list(state.place[1]) or None
        found = None if state.opaque else self.env.get(name.upper() if self.nt else name)
        return None if found is None else [found]

    def _cmd_variable(self, name: str, state: _State) -> str | None:
        """A `%NAME%` value: as the shell that started cmd exported it, or from the environment, since cmd expands
        a line before its own `set` runs."""
        if (key := "env:" + name.lower()) in state.variables:
            found = state.variables[key]
            return found[0] if found and len(found) == 1 else None
        return None if state.opaque else self.env.get(name.upper())

    def _home(self, state: _State) -> str | None:
        """The folder `~` names: HOME as the command set it, or as the guard found it."""
        if "HOME" in state.variables:
            found = self._plain(state.variables["HOME"])
            return found[0] if found and len(found) == 1 else None
        return None if state.opaque else self.home

    def _exported(self, name: str, state: _State) -> list[str] | None:
        """The value a shell passes on for a variable it exports: as it set it, in whichever dialect, or as it got
        it."""
        wanted = {name.lower(), "env:" + name.lower()} if self.nt else {name, "env:" + name.lower()}
        found = [self._plain(value) for key, value in state.variables.items()
                 if (key.lower() if self.nt else key) in wanted]
        if found:
            return found[0] if all(value == found[0] for value in found) else None
        value = None if state.opaque else self.env.get(name.upper() if self.nt else name)
        return None if value is None else [value]

    @staticmethod
    def assign(name: str, values: list[str] | None, state: _State, dialect: str) -> None:
        if dialect == "pwsh":
            lowered = name.lower()
            if lowered.startswith("env:"):
                state.exported.add(name[4:])
            name = lowered if lowered.startswith("env:") else "pwsh:" + lowered.split(":", 1)[-1]
        state.variables[name] = values

    def _substitution(self, script: list, state: _State) -> list[str] | None:
        """`$(pwd)` gives each name the shell may give its folder; `$(git rev-parse --show-toplevel)` the project
        root, when Git finds it from the current folder and the command exports no variable that moves Git; and
        `$(cat <<'EOF' … EOF)` gives a here-document or here-string that expands nothing, trailing newlines cut.
        Other output is unknown."""
        if len(script) == 1 and len(script[0]) == 1 and isinstance(script[0][0], Command):
            command = script[0][0]
            words = [word.plain() for word in command.words]
            if len(words) == 1 and words[0] and _program(words[0]) in ("pwd", "get-location", "gl"):
                return list(state.place[1]) or None
            if (words == ["git", "rev-parse", "--show-toplevel"] and not command.redirects and not command.stdin
                    and state.cwd and not state.opaque
                    and not any(name == "*" or GIT_ENVIRONMENT.fullmatch(name) for name in state.exported)
                    and (top := self.toplevel(state.cwd)) and self.key(top) == self.key(self.target)):
                return [self.target]  # A nested repository or submodule stays unknown.
            stdin = command.stdin.parts if command.stdin else []
            if (words == ["cat"] and not command.redirects and not command.stdin_expands and len(stdin) == 1
                    and stdin[0][0] == "lit"):
                return [stdin[0][1].rstrip("\n")]
        return None

    def effects(self, shell: Shell, state: _State, chained: bool) -> None:
        """What a command changes for the commands after it: the folder, the folders pushd saved and variables.
        `chained` when `&&` follows it. A command whose name only the shell knows, a sourced file, a PowerShell
        script and a batch file may change anything, so they obscure the state, except a virtual environment's
        activate script, which sets only PATH and its own variables."""
        name, texts = shell.program, shell.texts() or []
        if name in ("builtin", "command") and shell.dialect == "posix":
            for inner in self._wrapped(shell, name, state):  # They run their command in this shell.
                self.effects(inner, state, chained)
        elif shell.argv and (name is None or name in ("source", ".")
                             or shell.dialect == "pwsh" and name.endswith(".ps1")
                             or shell.dialect == "cmd" and (name == "call" or name.endswith((".bat", ".cmd")))):
            if self._activates(shell):
                for variable in _VENV_VARIABLES:
                    state.variables[variable if shell.dialect == "posix" else "env:" + variable.lower()] = None
                    state.exported.add(variable)
            else:
                state.obscure()
        elif shell.dialect == "posix" and (reason := _unfollowed(shell)):
            raise GuardError(reason)
        elif ((name in _STACK_COMMANDS or shell.dialect == "pwsh" and name in ("cd", "chdir", "set-location", "sl"))
              and _reorders(shell)):
            state.stack = []  # +N and -N rotate or drop saved folders, -c clears them and -StackName picks a stack;
            if name != "dirs" and not (shell.dialect == "posix" and "-n" in texts):  # -n leaves the folder.
                self._moved(shell, state, _NOWHERE)
        elif name in ("pushd", "push-location") and len(shell.argv) == 1:
            if shell.dialect == "posix":  # Alone, pushd swaps the folder with the newest saved one.
                saved = state.stack[-1] if state.stack else _NOWHERE
                state.stack = [*state.stack[:-1], state.place] if state.stack else state.stack
                self._moved(shell, state, saved)
            elif shell.dialect == "pwsh":  # Push-Location saves the folder and stays; cmd's pushd lists them.
                state.stack.append(state.place)
        elif name in ("cd", "chdir", "pushd", "set-location", "sl", "push-location"):
            if name in ("pushd", "push-location"):
                state.stack.append(state.place)
            self._moved(shell, state, self._directory(shell, state, chained))
        elif name in ("popd", "pop-location"):
            self._moved(shell, state, state.stack.pop() if state.stack else _NOWHERE)
        elif shell.dialect == "posix" and name in (*_SETTERS, "printf", "print"):
            for variable in _set_names(shell):
                state.variables[variable] = None
                if name != "unset":
                    self._inherited(variable, state)
            if name == "unset" and "-v" not in texts:  # Without -v, unset may remove a function of the name.
                for text in texts:
                    if (key := f"posix {text}") in state.functions:
                        state.functions[key] = ([],) if "-f" in texts else (*state.functions[key], [])
        elif shell.dialect == "cmd" and name == "set" and texts and "=" in texts[0]:
            key, _, value = texts[0].partition("=")
            state.variables[key] = [value]
            state.exported.add(key)
        elif shell.dialect == "posix" and name in ("for", "select") and len(shell.argv) > 1:
            variable = shell.text(1)
            if variable and _NAME.fullmatch(variable):
                state.variables[variable] = self._loop_values(shell, state)
                self._inherited(variable, state)

    def _activates(self, shell: Shell) -> bool:
        """Whether a sourced, dot-sourced or called script is a virtual environment's activate script: one the
        command names by a path, in a `bin` or `Scripts` folder whose parent holds `pyvenv.cfg`."""
        text = shell.text(1) if shell.program in ("source", ".", "call") else shell.text(0)
        if not text or not re.search(r"[\\/]" if self.nt else "/", text):
            return False  # A bare name may be found on PATH.
        path = self.resolve(text, shell.cwd)
        if path is None or self.remote(path):
            return False
        folder = self.path.dirname(path)
        return (self.path.basename(path).lower() in _ACTIVATE_SCRIPTS[shell.dialect]
                and self.path.basename(folder).lower() in ("bin", "scripts")
                and os.path.isfile(self.path.join(self.path.dirname(folder), "pyvenv.cfg")))

    def _loop_values(self, shell: Shell, state: _State) -> list[str] | None:
        """The values `for NAME in …` steps through; `for NAME` alone steps through "$@". A lister's output alone
        sets NAME to each file it finds."""
        if len(shell.argv) == 2:
            found = state.variables.get("@")
            return found if found and found[0] in self._fed else None
        if shell.text(2) != "in":
            return None
        listed = shell.argv[3] if len(shell.argv) == 4 else None
        if listed and (feed := listed[0].feed) is not None and all(value.feed is feed for value in listed):
            return [self._sentinel(feed)] if self.lister(feed) else None
        values: list[str] = []
        for index in range(3, len(shell.argv)):
            found = shell.argv[index]
            if found is None or any(value.feed is not None for value in found):
                return None
            for value in found:
                if value.pattern and state.cwd:
                    values.extend(sorted(_shell_glob(value.pattern, state.cwd)) or [value.text])
                else:
                    values.append(value.text)
        return values[:CANDIDATES] if len(values) <= CANDIDATES else None

    def _moved(self, shell: Shell, state: _State, place: _Place) -> None:
        """Enter `place`. The shell's PWD then names it again, and a POSIX shell sets OLDPWD to the name it gave
        the folder it left, unless the script set PWD itself, which shells read differently."""
        if shell.dialect == "pwsh":
            state.variables.pop("pwsh:pwd", None)
        elif shell.dialect == "posix":
            left = list(state.pwd) if state.cwd and state.pwd and "PWD" not in state.variables else None
            state.variables.pop("PWD", None)
            state.variables["OLDPWD"] = left if place[0] else None
            self._inherited("OLDPWD", state)
        state.move(place)

    def _directory(self, shell: Shell, state: _State, chained: bool) -> _Place:
        """Where a cd goes, and the names the shell may then give the folder. cd folds `..` against the folder's
        name before links resolve, unless -P sends it along the physical path, which a POSIX shell also takes
        after `set -P` or zsh's CHASE_LINKS, and bash and zsh where the folded one fails, as after a name that is
        no folder. On Windows that path folds `..` before links, as Windows and Cygwin do, or after them, as zsh's
        CHASE_LINKS and WSL's bash do. A folder the ways reach differently is unknown. So is one that does not
        exist or cannot be entered, since the commands after a failed cd still run, unless `&&` follows. So are
        `-`, the last folder, zsh's `+N` and `cd old new`, which read the saved folders or the path, an option the
        guard does not read, and a name CDPATH may find elsewhere."""
        operands: list[str | None] = []
        physical = False
        for index in range(1, len(shell.argv)):
            text = shell.text(index)
            lowered = (text or "").lower()
            if shell.dialect == "posix" and text is not None and re.fullmatch(r"-[LPe@]+|--", text):
                physical = re.findall("[LP]", text)[-1] == "P" if re.search("[LP]", text) else physical
            elif not (shell.dialect == "pwsh" and lowered in _LOCATION_SWITCHES
                      or shell.dialect == "cmd" and lowered == "/d"):
                operands.append(text)
        if not operands:
            if shell.dialect == "cmd":
                return state.place
            operands = [self._home(state)]
        text = operands[0]
        if (len(operands) > 1 or text is None or text[:1] in ("-", "+") or shell.dialect == "cmd" and text[:1] == "/"
                or shell.dialect == "posix" and self._searched(text, state)):
            return _NOWHERE
        entered: list[tuple[str, str]] = []  # Each folder it may enter, with the name the shell then gives it.
        sure = True  # Each way surely enters its folder.
        if physical or shell.dialect == "posix":
            path = self.absolute(text, state.cwd)
            if path is None:
                return _NOWHERE
            folder = self.resolve(path, None, follow=True) or path
            entered.append((folder, folder))
            if self.nt and shell.dialect == "posix" and not self.remote(path):
                entered.append((chased := self._chased(path), chased))
            sure = self.remote(folder) or self._enterable(path)
        if not physical:
            bases = [None] if self.absolute(text, None) else state.pwd
            if not bases:
                return _NOWHERE  # The folder's name is unknown, so where `..` climbs is too.
            for base in bases:
                path = self.absolute(text, base)
                if path is None:
                    return _NOWHERE
                name = self.path.normpath(path)
                folder = self.resolve(name, None, follow=True) or name
                entered.append((folder, name))
                sure = sure and (self.remote(folder) or self._enterable(name)
                                 and (shell.dialect != "posix" or self._climbs(path)))
        # A cd that may fail leaves the folder unknown, unless the commands after it run only once it succeeds,
        # as when an earlier command makes the folder.
        if not sure and not chained or len({self.key(folder) for folder, _ in entered}) != 1:
            return _NOWHERE
        return entered[0][0], tuple(sorted({self._canonical(name) for _, name in entered}))

    def _chased(self, path: str) -> str:
        """A Windows path as a POSIX system resolves it: each `..` climbs from where the links before it lead."""
        parts = re.split(r"[\\/]+", path)
        current = parts[0] + self.path.sep
        for part in parts[1:]:
            if part == "..":
                current = self.path.dirname(self.path.realpath(current))
            elif part not in ("", "."):
                current = self.path.join(current, part)
        return self.path.realpath(current)

    @staticmethod
    def _enterable(path: str) -> bool:
        """Whether the system enters the folder `path` names, resolving it as it goes."""
        return os.path.isdir(path) and os.access(path, os.X_OK)

    def _climbs(self, path: str) -> bool:
        """Whether each `..` in an absolute path follows a folder, as bash and zsh check before they fold it."""
        parts = re.split(r"[\\/]+" if self.nt else "/+", path)
        current = parts[0] + self.path.sep
        for part in parts[1:]:
            if part == "..":
                if not os.path.isdir(current):
                    return False
                current = self.path.dirname(current)
            elif part not in ("", "."):
                current = self.path.join(current, part)
        return True

    def _names(self, folder: str | None, texts: Iterable[Any]) -> tuple[str, ...]:
        """The names a shell in `folder` may give it: its path, and each absolute path among `texts`, such as the
        PWD it inherits, that names the same folder."""
        if folder is None:
            return ()
        names = {folder}
        for text in texts:
            if isinstance(text, str) and (path := self.absolute(text, None)) and not self.remote(path):
                name = self.path.normpath(path)
                if self.key(self.path.realpath(name)) == self.key(folder):
                    names.add(self._canonical(name))
        return tuple(sorted(names))

    def _canonical(self, name: str) -> str:
        """The physical path of the folder `name` names when `..` climbs through the same folders from both, as it
        does unless a link or junction lies on the way; otherwise `name`."""
        if self.remote(name):
            return name
        logical, real = name, (physical := self.path.realpath(name))
        while self.key(self.path.realpath(logical)) == self.key(real):
            parent, real_parent = self.path.dirname(logical), self.path.dirname(real)
            if parent == logical or real_parent == real:  # A root.
                return physical if parent == logical and real_parent == real else name
            logical, real = parent, real_parent
        return name

    def _searched(self, text: str, state: _State) -> bool:
        """Whether cd may find a relative name through CDPATH, or zsh's cdpath, rather than in the folder."""
        if text.startswith("/") or text in (".", "..") or text.startswith(("./", "../")):
            return False
        for name in ("CDPATH", "cdpath"):
            found = (self._plain(state.variables[name]) if name in state.variables else None if state.opaque
                     else [self.env.get(name.upper() if self.nt else name) or ""])
            if found is None or any(found):
                return True
        return False

    def unwrap(self, shell: Shell, depth: int, state: _State) -> Iterator[Shell]:
        """The commands a wrapper, shell or interpreter of shell text runs, which rules judge like any other.
        `state` is the calling shell's: eval and Invoke-Expression run in it, and a new shell gets the variables it
        exports. Shell text arrives walked, its nested commands included."""
        name = shell.program
        walked = name not in self.WRAPPERS and name != "find"
        if name in self.WRAPPERS:
            inner = self._wrapped(shell, name, state)
        elif name == "find":
            inner = self._find_commands(shell)
        elif name in ("eval", "invoke-expression", "iex"):
            inner = self._evaluated(shell, depth, state)
        else:
            dialect, texts = self._interpreted(shell)
            inner = self._script(shell, texts, dialect, depth, state)
        if inner:
            if depth > NESTING_LIMIT:  # Shell text checks its depth as it parses; wrappers count here.
                raise GuardError(f"commands nest deeper than {NESTING_LIMIT} levels")
            shell.wrapper = True
        for command in inner:
            command.sure &= shell.sure and name not in ("find", "xargs")  # They may run it on nothing.
            yield command
            if not walked and (command.cwd is not None or command.argv):
                yield from self.unwrap(command, depth + 1, state)

    def _interpreted(self, shell: Shell) -> tuple[str, list[str]]:
        """The dialect and text of the shell text a shell runs, once for each way shells may print it; none when
        there is none to read."""
        name = shell.program
        if name in self.SHELLS:
            return "posix", self._shell_scripts(shell)
        dialect, text = ("pwsh", self._pwsh_script(shell)) if name in ("pwsh", "powershell") else (
            ("cmd", self._cmd_script(shell)) if name == "cmd" else ("posix", None))
        return dialect, [] if text is None else [text]

    def _evaluated(self, shell: Shell, depth: int, state: _State) -> list[Shell]:
        """What eval or Invoke-Expression runs in the calling shell, changing `state`. Prefix assignments last
        while it runs, exported, with values the guard leaves unknown; text it cannot read may change anything."""
        texts = shell.texts()
        posix = shell.program == "eval"
        text = (None if texts is None else " ".join(texts)) if posix else self._pwsh_script(shell)
        if text is None:
            state.obscure()
            return []
        for name in shell.prefixed:
            state.variables[name] = None
        state.exported = state.exported | shell.prefixed
        return list(self.walk(parse(text, "posix" if posix else "pwsh", depth, ansi_c=state.ansi_c), state, depth))

    def _script(self, shell: Shell, texts: list[str], dialect: str, depth: int, state: _State) -> list[Shell]:
        """The commands of shell text a new shell runs, from the state `_child` gives it; of each text when shells
        may print what it reads in more than one way, none of them sure to run."""
        commands: list[Shell] = []
        for text in texts:
            child = self._child(shell, state, dialect)
            commands += self.walk(parse(text, dialect, depth, ansi_c=child.ansi_c), child, depth)
        for command in commands if len(texts) > 1 else []:
            command.sure = False
        return commands

    def _child(self, shell: Shell, state: _State, dialect: str) -> _State:
        """A new shell's state: the folder `shell` runs in and the variables the caller exports, with the values
        it gave them, the functions `export -f` passes, which only bash surely reads, and the parameters that
        stand for the files a lister finds. A value a prefix or wrapper sets stays unknown; after `env -i`, sudo or
        code the guard did not read, so does any variable the command sets no value to, and when bash first runs
        the file BASH_ENV names, everything. It names its folder as its caller did, by the PWD it inherits when
        that names the folder, or by the folder's path."""
        folder = shell.cwd or (self.resolve(shell.pwd[0], None, follow=True) if shell.pwd else None)
        inherited = None if "PWD" in shell.prefixed else (
            self._variable("PWD", state, "posix") if shell.dialect == "posix" else self._exported("PWD", state))
        child = _State(folder, exported=set(shell.environment),
                       pwd=() if inherited is None else self._names(folder, [*shell.pwd, *inherited]),
                       ansi_c=shell.program not in self.BARE_SHELLS)
        for name in shell.environment - {"*"}:
            if name.startswith("function "):
                if dialect == "posix" and (bodies := state.functions.get(f"posix {name[9:]}")):
                    child.functions[f"posix {name[9:]}"] = bodies if shell.program == "bash" else (*bodies, [])
                continue
            value = None if name in shell.prefixed else self._exported(name, state)
            child.variables[name if dialect == "posix" else "env:" + name.lower()] = value
        child.opaque = "*" in shell.environment
        if shell.program in self.SHELLS:
            child.variables.update(self._positional(shell))
        found = child.variables.get("BASH_ENV", [self.env.get("BASH_ENV") or ""])
        if shell.program == "bash" and (child.opaque or found is None or any(found)):
            child.obscure()
        return child

    def _wrapped(self, shell: Shell, name: str, state: _State) -> list[Shell]:
        """The command after a wrapper's options, with the folder `sudo -D` or `env -C` sets and the variables
        env and sudo set; after sudo or `env -i`, any variable may differ from the shell's. The folder is unknown
        where it may be another: after `sudo -i`, an npm workspace or an option only the shell knows. Where an
        npx, pnpx or bunx option may take the next word as its value, both readings count, neither surely."""
        options, operands, cwd, index = self.WRAPPERS[name], self.OPERAND_WRAPPERS.get(name, 0), shell.cwd, 1
        optional = self.OPTIONAL_VALUES.get(name, set())
        placeholder, split, environment = None, None, set(shell.environment)
        escaped = login = False  # sudo -s and -i, and doas -s, hand it to a shell; -i in the user's home.
        joined = name == "watch"  # It runs its words joined into shell text, unless -x; so does pnpx -c.
        starts: list[int] = []  # Where the command starts in the readings that take an open option as a flag.
        if name in ("sudo", "doas"):
            environment.add("*")
        while index < len(shell.argv) and split is None:
            text = shell.text(index)
            if text is None:  # An option only the shell knows may move the folder or clear the environment.
                cwd = None if name in self.FOLDER_WRAPPERS else cwd
                if name == "env":
                    environment.add("*")
                break
            if text == "--":
                index += 1
                break
            if name == "env" and text == "-":  # A lone dash clears the environment, as -i does.
                environment.add("*")
                index += 1
                continue
            if text.startswith("-") and len(text) > 1:
                index += 1
                after = index
                pairs: list[tuple[str, str | None]] = []
                if text.startswith("--"):
                    option, equals, attached = text.partition("=")
                    pairs.append((option, attached if equals else shell.text(index) if option in options else None))
                    index += 1 if option in options and not equals else 0
                for position in range(1, len(text)) if not text.startswith("--") else ():
                    option, rest = f"-{text[position]}", text[position + 1:]
                    if option in options or option in optional:  # It takes the rest of the word, or the next.
                        pairs.append((option, rest if rest or option in optional else shell.text(index)))
                        index += 0 if rest or option in optional else 1
                        break
                    pairs.append((option, None))
                if (name in self.OPEN_WRAPPERS and index == after and all(value is None for _, value in pairs)
                        and (word := shell.text(index)) is not None and not word.startswith("-")):
                    starts.append(index)  # The option may be a flag, or take this word as its value.
                    index += 1
                for option, value in pairs:
                    if name in ("sudo", "env") and option in ("-D", "--chdir", "-C"):
                        cwd = self.resolve(value, shell.cwd, follow=True) if value else None
                    if name == "sudo" and option in ("-R", "--chroot") and (value is None or (root := self.resolve(
                            value, shell.cwd, follow=True)) is None or self.path.dirname(root) != root):
                        raise GuardError("sudo --chroot runs the command under another root, which the guard does not "
                                         "follow")
                    if option in {"sudo": ("-s", "--shell", "-i", "--login"), "doas": ("-s",)}.get(name, ()):
                        escaped, login = True, login or option in ("-i", "--login")
                    if option in {"npx": ("-C", "-w", "--prefix", "--workspace", "--workspaces", "--ws"),
                                  "pnpx": ("-C", "-w", "--dir", "--workspace-root"), "bunx": ("--cwd",)}.get(name, ()):
                        cwd = None  # npm, pnpm or bun may run it in that folder, or in a workspace's.
                    if name == "xargs" and option in ("-I", "-J", "-i", "--replace"):
                        placeholder = value or "{}"
                    if name == "env" and option in ("-S", "--split-string"):  # env reads on, options included.
                        given = self._given(shell, state, environment)
                        words = [None] if value is None else [None if word is None else [Value(word)]
                                                               for word in _env_split(value, given)]
                        shell, index = replace(shell, argv=[shell.argv[0], *words, *shell.argv[index:]]), 1
                    if name == "env" and option in ("-u", "--unset", "-i", "--ignore-environment", "--env0-from"):
                        environment.add(value if option in ("-u", "--unset") and value else "*")
                    if option in {"flock": ("-c", "--command"), "npx": ("-c", "--call")}.get(name, ()):
                        split = self._shell_call(value, windows=self.nt and name == "npx")
                    if option in {"watch": ("-x", "--exec"), "pnpx": ("-c", "--shell-mode")}.get(name, ()):
                        joined = name == "pnpx"
                    if name == "command" and option in ("-v", "-V"):
                        return []  # It names the command, never runs it.
                continue
            if name in ("env", "sudo") and re.fullmatch(r"[A-Za-z_]\w*=.*", text, re.DOTALL):
                environment.add(text.partition("=")[0])
                index += 1
                continue
            if operands:
                operands -= 1
                index += 1
                continue
            break
        commands, cwd = [], None if login else cwd
        readings = [shell.argv[start:] for start in starts] + [(split or []) + shell.argv[index:]]
        for argv in readings:
            if escaped:  # The shell expands `$` and joins lines, which sudo leaves unescaped.
                argv = [None if words is None or any("$" in value.text or "\n" in value.text for value in words)
                        else words for words in argv] or [[Value("sh")]]
            while name == "env" and argv and (word := argv[0]) and len(word) == 1 and re.fullmatch(
                    r"[A-Za-z_]\w*=.*", word[0].text, re.DOTALL):
                environment.add(word[0].text.partition("=")[0])
                argv = argv[1:]
            if name == "xargs":
                argv = argv or [[Value("echo")]]
                fed = [Value("{}", feed=shell.feed or Shell([], [], None, shell.dialect))]
                argv = [_placed(values, placeholder, fed) for values in argv] if placeholder else [*argv, fed]
            if joined and argv:
                texts = Shell(argv, [], None, shell.dialect).texts(0)
                argv = self._shell_call(None if texts is None else " ".join(texts), windows=self.nt and name == "pnpx")
            if argv:
                commands.append(Shell(argv, [], cwd, shell.dialect, shell.feed, shell.stdin,
                                      environment=frozenset(environment),
                                      prefixed=shell.prefixed | (environment - shell.environment),
                                      pwd=shell.pwd if cwd == shell.cwd else (cwd,) if cwd else (),
                                      sure=len(readings) == 1))
        return commands

    def _given(self, shell: Shell, state: _State, environment: set[str]) -> Callable[[str], str | None]:
        """A variable's one value in the environment env gets, before the options it has read so far, which BSD
        env applies at once, unset or clear it; None when it may be another."""
        child, touched = self._child(shell, state, "posix"), environment - shell.environment

        def value(name: str) -> str | None:
            found = None if "*" in touched or name in touched else self._variable(name, child, "posix")
            return found[0] if found and len(found) == 1 else None
        return value

    @staticmethod
    def _shell_call(text: str | None, *, windows: bool = False) -> list[list[Value] | None]:
        """The words that run shell text: sh's, or on Windows cmd's, which npm and pnpm use there."""
        script = None if text is None else [Value(text)]
        return [[Value("cmd")], [Value("/d")], [Value("/s")], [Value("/c")], script] if windows else [
            [Value("sh")], [Value("-c")], script]

    def _positional(self, shell: Shell) -> dict[str, list[str]]:
        """The parameters `sh -c SCRIPT NAME ARG…` sets to each file a lister finds: `$0` for NAME, `$1` on for
        the arguments, one for each that find -exec or xargs fills with them, and when that one comes last, since
        `+` and xargs hand on several, every later one and `$@` and `$*` once they hold only such files."""
        found = _shell_operands(shell)
        if found is None or "c" not in found[1]:
            return {}
        arguments = shell.argv[found[0] + 1:]  # $0 and on, after the script.
        bound: dict[str, list[str]] = {}
        for number, values in enumerate(arguments[:10]):
            feed = values[0].feed if values and len(values) == 1 else None
            if feed is not None and self.lister(feed):
                last = number == len(arguments) - 1
                names = [*map(str, range(number, 10 if last else number + 1)), *(("@", "*") if last and number < 2
                                                                                   else ())]
                bound.update(dict.fromkeys(names, [self._sentinel(feed)]))
        return bound

    @staticmethod
    def _shell_scripts(shell: Shell) -> list[str]:
        """The text `sh -c` runs, its first operand whatever options come between, or the script a shell reads
        from stdin, given no operand or `-s`: a here-document, or `cat` of one or `echo` or `printf` of known
        words piped into it, once for each way shells print those. None when there is none to read."""
        if (found := _shell_operands(shell)) is None:
            return []
        (index, flags), feed = found, shell.feed
        if "c" in flags:
            text = shell.text(index)
        elif index < len(shell.argv) and "s" not in flags:
            return []  # A script file stays unread.
        elif shell.stdin:
            text = shell.stdin[0].text if len(shell.stdin) == 1 else None
        elif feed is None or (words := feed.texts()) is None:
            return []
        elif feed.program == "echo":
            return _echoed(words)
        elif feed.program == "printf":
            text = _printed(words)
        elif feed.program == "cat" and not words and feed.stdin and len(feed.stdin) == 1:
            text = feed.stdin[0].text
        else:
            return []
        return [] if text is None else [text]

    @staticmethod
    def _pwsh_script(shell: Shell) -> str | None:
        texts, index = shell.texts(), 1
        if texts is None:
            return None
        if shell.program in ("invoke-expression", "iex"):
            return " ".join(text for text in texts if text.lower() != "-command")
        while index <= len(texts):
            lowered = texts[index - 1].lower()
            rest = texts[index:]
            if re.fullmatch(r"[-/](c|co|com|comm|comma|comman|command)", lowered):
                script = " ".join(rest)
                if script == "-" and shell.stdin and len(shell.stdin) == 1:
                    return shell.stdin[0].text
                return script
            if re.fullmatch(r"[-/](e|ec|en|enc|enco|encod|encode|encoded|encodedc\w*)", lowered):
                try:
                    return base64.b64decode(rest[0]).decode("utf-16-le") if rest else None
                except (ValueError, UnicodeDecodeError) as exc:
                    raise GuardError(f"an encoded PowerShell command does not decode: {exc}") from exc
            if re.fullmatch(r"[-/](f|fi|fil|file)", lowered):
                return None  # A script file stays unread.
            if lowered.startswith(("-", "/")):
                index += 2 if re.fullmatch(r"[-/](ex\w*|ep|w\w*|wd|configurationname|version|v|inputformat|"
                                           r"outputformat|of|if|settingsfile|custompipename)", lowered) else 1
                continue
            return " ".join(texts[index - 1:])
        return None

    @staticmethod
    def _cmd_script(shell: Shell) -> str | None:
        texts = shell.texts()
        if texts is None:
            return None
        for index, text in enumerate(texts):
            if text.lower() in ("/c", "/k", "/r"):
                rest = texts[index + 1:]
                # cmd strips the quotes around a lone argument; other quoted parts stay one word each.
                return rest[0] if len(rest) == 1 else " ".join(f'"{part}"' if " " in part else part for part in rest)
        return None

    def _find_commands(self, shell: Shell) -> list[Shell]:
        """The commands `find -exec`, `-execdir`, `-ok` and `-okdir` run, with `{}` standing for what it finds.
        `-execdir` and `-okdir` run theirs in the folder of each file found, which stays unknown."""
        commands, index = [], 1
        while index < len(shell.argv):
            if (action := shell.text(index)) in ("-exec", "-execdir", "-ok", "-okdir"):
                end = index + 1
                while end < len(shell.argv) and shell.text(end) not in (";", "+"):
                    end += 1
                argv = [_placed(shell.argv[position], "{}", [Value("{}", feed=shell)])
                        for position in range(index + 1, end)]
                near = action in ("-execdir", "-okdir")
                if argv:
                    commands.append(Shell(argv, [], None if near else shell.cwd, shell.dialect, shell, shell.stdin,
                                          pwd=() if near else shell.pwd))
                index = end
            index += 1
        return commands


def find_parts(shell: Shell) -> tuple[bool, list[list[Value] | None], int]:
    """Whether a `find` follows links, its start paths, and where its expression starts."""
    index, follow, starts = 1, False, []
    while (text := shell.text(index)) in ("-H", "-L", "-P", "-E", "-X", "-s", "-x", "-d", "-D", "-f") or (
            text and re.fullmatch(r"-O\d", text)):
        follow = text in ("-H", "-L") or (follow and text != "-P")
        if text == "-f":  # BSD find names a start path with -f.
            starts.append(shell.argv[index + 1] if index + 1 < len(shell.argv) else None)
        index += 2 if text in ("-D", "-f") else 1
    while index < len(shell.argv) and not ((text := shell.text(index)) and text[:1] in ("-", "(", "!", ")")):
        starts.append(shell.argv[index])
        index += 1
    return follow, starts, index


def _shell_operands(shell: Shell) -> tuple[int, str] | None:
    """Where a shell's operands start, after its options, which `--` or a lone `-` ends, and the letters of the
    options it sets: `c` makes the first operand the script it runs, and `s` reads it from stdin before operands.
    None when an option is a value only the shell knows."""
    index, flags = 1, ""
    while index < len(shell.argv):
        text = shell.text(index)
        if text is None:
            return None
        if text in ("--", "-"):
            return index + 1, flags
        if not text.startswith(("-", "+")) or text == "+":
            break
        letters = "" if text.startswith("--") else text[1:]
        flags += letters if text.startswith("-") else ""
        index += 2 if text in ("--rcfile", "--init-file") else 1 + sum(letter in "oO" for letter in letters)
    return index, flags


_ESCAPES = {"\\": "\\", "a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}
_CONVERSION = re.compile(r"%[-+ #0]*(?:\*|\d*)(?:\.(?:\*|\d*))?.?", re.DOTALL)
_INTEGER = re.compile(r"%([-+ 0]*)(\d{0,4})(?:\.(\d{0,4}))?([diu])")


def _piped(reason: str) -> GuardError:
    """Why the guard cannot read the text echo or printf pipes into a shell, and what to do instead."""
    return GuardError(f"{reason}; write the command directly")


def _echoed(words: list[str]) -> list[str]:
    """What echo of known words prints, once for each way shells print it: bash takes leading `-n`, `-e` and `-E`
    options and reads escapes after `-e`; zsh takes those and a lone `-` and reads escapes unless `-E`; dash
    takes only a first `-n`, and a POSIX sh such as macOS's none, both reading escapes."""
    printed: dict[str, None] = {}
    for shell in ("bash", "zsh", "dash", "sh"):
        index, escapes = 0, shell != "bash"
        while shell in ("bash", "zsh") and index < len(words):
            if shell == "zsh" and words[index] == "-":
                index += 1
                break
            if not re.fullmatch(r"-[neE]+", words[index]):
                break
            if switches := words[index][1:].replace("n", ""):
                escapes = switches[-1] == "e"
            index += 1
        if shell == "dash" and words[:1] == ["-n"]:
            index = 1
        text = " ".join(words[index:])
        printed[_unescaped(text, argument=True)[0] if escapes else text] = None
    return list(printed)


def _printed(words: list[str]) -> str:
    """What printf of known words prints, for formats bash, zsh and dash print alike: escapes, `%%` and the
    conversions `_converted` reads, the format repeated while arguments remain. An option is a GuardError."""
    if words[:1] == ["--"]:
        words = words[1:]
    elif words[:1] and words[0].startswith("-"):
        raise _piped(f"printf takes {words[0]} before text it pipes into a shell, which shells read differently")
    template, arguments = (words[0], words[1:]) if words else ("", [])
    parts, text, start = [], "", 0  # Each conversion and the text before it.
    for found in _CONVERSION.finditer(template):
        text += _unescaped(template[start:found.start()], argument=False)[0]
        start = found.end()
        if found[0] == "%%":
            text += "%"
        else:
            parts.append((text, found[0]))
            text = ""
    out, size = [], 0
    for piece in _formatted(parts, text + _unescaped(template[start:], argument=False)[0], arguments):
        if (size := size + len(piece)) > PRINTED_LIMIT:
            raise _piped(f"printf pipes over {PRINTED_LIMIT} characters into a shell, more than the guard reads")
        out.append(piece)
    return "".join(out)


def _formatted(parts: list[tuple[str, str]], tail: str, arguments: list[str]) -> Iterator[str]:
    """The pieces printf prints: each conversion after the text before it, then the format's tail, the format
    repeated while arguments remain, until `\\c` in a `%b` argument ends the output."""
    used = 0
    while True:
        before = used
        for text, conversion in parts:
            argument = arguments[used] if used < len(arguments) else ""
            used = min(used + 1, len(arguments))
            printed, stopped = _converted(conversion, argument)
            yield from (text, printed)
            if stopped:
                return
        yield tail
        if used in (before, len(arguments)):
            return


def _converted(conversion: str, argument: str) -> tuple[str, bool]:
    """What one printf conversion prints of its argument, as bash, zsh and dash all print it, and whether `\\c` in
    a `%b` argument ends the output: `%s` with a width or precision, `%b`, `%c` and `%d`, `%i` or `%u`. Another
    conversion or argument is a GuardError."""
    if conversion == "%b":
        return _unescaped(argument, argument=True)
    if re.fullmatch(r"%-?\d{0,4}(?:\.\d{0,4})?s", conversion):
        return conversion % argument, False
    if re.fullmatch(r"%-?\d{0,4}c", conversion):
        if not argument or not argument[0].isascii():  # zsh and dash print a NUL for none; each prints one byte.
            raise _piped(f"printf pipes {conversion} of an empty or non-ASCII argument into a shell, which the guard "
                         "does not read")
        return f"{conversion[:-1]}s" % argument[0], False
    if found := _INTEGER.fullmatch(conversion):
        return _integer(*found.groups(), argument), False
    raise _piped(f"printf pipes text into a shell with {conversion}, which the guard does not read")


def _integer(flags: str, width: str, precision: str | None, kind: str, argument: str) -> str:
    """A plain decimal number as C's printf, and so each shell, prints it: a precision pads its digits with zeros
    and turns the 0 flag off, a zero one prints no digit of 0, `%u` takes no sign, and no argument reads as 0.
    Another argument, which zsh reads in decimal and the others in octal or hex, or not at all, is a GuardError."""
    if not re.fullmatch(r"\+?(?:0|[1-9]\d{0,17})" if kind == "u" else r"[-+]?(?:0|[1-9]\d{0,17})", argument or "0"):
        raise _piped(f"printf pipes {argument!r} through %{kind} into a shell, which shells read differently")
    value, places = int(argument or "0"), int(precision or "0")
    digits = "" if precision is not None and not places and not value else str(abs(value)).zfill(places)
    sign = "-" if value < 0 else "" if kind == "u" else "+" if "+" in flags else " " if " " in flags else ""
    size = int(width or "0")
    if "-" in flags:
        return (sign + digits).ljust(size)
    if "0" in flags and precision is None:
        return sign + digits.zfill(size - len(sign))
    return (sign + digits).rjust(size)


def _unescaped(text: str, *, argument: bool) -> tuple[str, bool]:
    """`text` with the backslash escapes bash, zsh and dash print alike replaced, and whether `\\c` ends the output
    in it. In printf's format 1 to 3 octal digits follow the backslash; in echo's text or a `%b` argument `\\0`
    leads 0 to 3, and `\\c` ends the output. Other letters keep their backslash, but one those shells print
    differently, or a NUL character, which they read differently, is a GuardError."""
    out, index = [], 0
    while index < len(text):
        char, after = text[index], text[index + 1:index + 2]
        index += 1
        if char != "\\" or not after:
            out.append(char)
        elif after in _ESCAPES:
            out.append(_ESCAPES[after])
            index += 1
        elif after == "c" and argument:
            return "".join(out), True
        elif found := re.match(r"0([0-7]{0,3})" if argument else r"([0-7]{1,3})", text[index:]):
            if not (value := int(found[1] or "0", 8) & 0xFF):
                raise _piped("echo or printf pipes a NUL character into a shell, which shells read differently")
            out.append(chr(value))
            index += found.end()
        elif after in "1234567cxuUeE'\"?":
            raise _piped(f"echo or printf pipes \\{after} into a shell, which shells print differently")
        else:
            out.append(char)  # The backslash stays, and the next character reads as usual.
    return "".join(out), False


def _list_end(script: list, index: int) -> str | None:
    """The operator ending the and-or list that holds the pipeline at `index`; `&` runs the list in the background."""
    for pipeline in script[index:]:
        operator = pipeline.operator if isinstance(pipeline, Pipeline) else None
        if operator not in ("&&", "||"):
            return operator
    return None


def _stepped(pipeline: list, before: str | None) -> bool:
    """Whether a pipeline's success shows that its one command ran and succeeded, so the commands `&&` joins after
    it need it: no `!`, `coproc` or text no parser read stands between, no `||` comes before it, and it follows no
    keyword closing a compound command, whose operator the parser drops."""
    return (isinstance(pipeline, Pipeline) and len(pipeline) == 1 and not isinstance(pipeline[0], Group)
            and pipeline.certain and not pipeline.negated and not pipeline.coprocess and before != "||"
            and not _CLOSERS.keys() & set(pipeline.keywords))


def _unsure(shells: Iterable[Shell]) -> Iterator[Shell]:
    """Commands that may not run when the call does."""
    for shell in shells:
        shell.sure = False
        yield shell


def _placed(values: list[Value] | None, placeholder: str, fed: list[Value]) -> list[Value] | None:
    """An argument once `find -exec` or `xargs -I` puts each input in for the placeholder: the input, when the
    placeholder starts it and no `..` leaves it, or else a value only running it knows."""
    texts = [value.text for value in values] if values else []
    if not any(placeholder in text for text in texts):
        return values
    if all(text.startswith(placeholder) and ".." not in re.split(r"[\\/]", text) for text in texts):
        return fed
    return None
