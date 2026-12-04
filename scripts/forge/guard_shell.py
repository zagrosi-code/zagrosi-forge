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
import shlex
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass, field, replace
from functools import cached_property
from itertools import islice, takewhile
from typing import Any, ClassVar

NESTING_LIMIT = 8
CANDIDATES = 64  # Values one word may take before it counts as unresolvable.
GLOB_LIMIT = 4096  # Paths one wildcard may match before it counts as unresolvable.
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DECLARATIONS = frozenset({"export", "declare", "typeset", "local", "readonly"})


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
    expansions or wildcards may make several words of it."""
    parts: list[tuple[str, Any]] = field(default_factory=list)
    span: tuple[int, int] | None = field(default=None, compare=False)
    splits: bool = field(default=True, compare=False)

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

    def scripts(self) -> Iterator[list]:
        for word in (*self.words, *(target for _, target in self.redirects), *((self.stdin,) if self.stdin else ())):
            yield from word.scripts()
        yield from self.nested


class Pipeline(list):
    """Commands joined by pipes; `chained` when `&&` follows, so the commands after it run only if it succeeds."""

    def __init__(self, commands: Iterable = (), chained: bool = False):
        super().__init__(commands)
        self.chained = chained


@dataclass
class Group:
    body: list
    isolated: bool  # A subshell: directory and variable changes inside do not last.


def _merged(parts: list[tuple[str, Any]]) -> list[tuple[str, Any]]:
    merged: list[tuple[str, Any]] = []
    for kind, value in parts:
        if merged and kind in ("lit", "raw") and merged[-1][0] == kind:
            merged[-1] = (kind, merged[-1][1] + value)
        else:
            merged.append((kind, value))
    return merged


def _ansi_c(text: str, start: int) -> tuple[str, int]:
    """The value of `$'…'` from just inside the quote, and the index after it."""
    escapes = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f",
               "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
    value, index = [], start
    while index < len(text):
        char = text[index]
        if char == "'":
            return "".join(value), index + 1
        if char == "\\" and index + 1 < len(text):
            following = text[index + 1]
            if following in escapes:
                value.append(escapes[following])
                index += 2
                continue
            if match := re.compile(r"x([0-9A-Fa-f]{1,2})|([0-7]{1,3})").match(text, index + 1):
                value.append(chr(int(match[1], 16) if match[1] else int(match[2], 8)))
                index = match.end()
                continue
        value.append(char)
        index += 1
    raise _ParseError("open $' quote")


class _Parser:
    dialect = ""
    BREAK = frozenset()

    def __init__(self, text: str, depth: int, spans: bool = False, start: int = 0):
        """`spans` when `text` is the hook's own command, so each word records where it stands; `start` is where
        reading begins."""
        self.text, self.pos, self.depth, self.spans = text, start, depth, spans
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
    OPERATORS = ("&&", "||", ";;", ";&", "|&", ";", "&", "|")

    def __init__(self, text: str, depth: int, spans: bool = False, start: int = 0):
        super().__init__(text, depth, spans, start)
        self.heredocs: list[tuple[Command, str, bool, bool]] = []

    def parse(self, closer: str | None = None) -> list:
        text = self.text
        pipelines: list = []
        pipeline: list = []
        command = Command([], [], self.dialect)
        cases, patterns, skipped = 0, False, ""  # Open `case`s, a case pattern being read, the keyword just skipped.

        def end_command() -> None:
            nonlocal command
            if command.words or command.redirects or command.stdin is not None or command.nested:
                pipeline.append(command)
            command = Command([], [], self.dialect)

        def end_pipeline(chained: bool = False) -> None:
            nonlocal pipeline
            end_command()
            if pipeline:
                pipelines.append(Pipeline(pipeline, chained))
            pipeline = []

        while True:
            while self.pos < len(text) and (text[self.pos] in " \t" or text.startswith("\\\n", self.pos)):
                self.pos += 2 if text[self.pos] == "\\" else 1
            if self.pos >= len(text):
                if closer:
                    raise _ParseError(f"no closing {closer}")
                end_pipeline()
                return pipelines
            char = text[self.pos]
            if char == ")" and patterns:
                self.pos += 1  # A case pattern ends; its words were no command.
                command, patterns = Command([], [], self.dialect), False
                continue
            if closer and char == closer:
                self.pos += 1
                end_pipeline()
                return pipelines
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
                end_pipeline(operator == "&&")
                patterns = patterns or (cases > 0 and operator in (";;", ";&"))
                continue
            if char == "(":
                self.pos += 1
                if command.words:  # `name()` declares a function; its body follows as commands.
                    while self.pos < len(text) and text[self.pos] in " \t":
                        self.pos += 1
                    if not text.startswith(")", self.pos):
                        raise _ParseError("unexpected (")
                    self.pos += 1
                    command = Command([], [], self.dialect)
                    continue
                pipeline.append(Group(self._nested(")"), isolated=True))
                continue
            if char == ")":
                raise _ParseError("unbalanced )")
            word = self._word()
            plain = word.plain()
            if not command.words and not command.redirects:
                if skipped == "function":  # `function name`: the name is no command.
                    skipped = ""
                    continue
                if plain in self.SKIPPED or (skipped == "time" and plain == "-p"):
                    skipped = plain or ""
                    continue
            skipped = ""
            if not command.words and plain in ("case", "esac"):
                cases += 1 if plain == "case" else -1
                patterns = False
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
                _Posix(body, self.depth)._double(parts, heredoc=True)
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
        _Posix(inner, self.depth)._double(parts, heredoc=True)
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
            value, self.pos = _ansi_c(text, after + 1)
            parts.append(("lit", value))
        elif not quoted and text.startswith('"', after):
            self.pos = after  # `$"…"` reads as "…".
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
        return parse("".join(chars), self.dialect, self.depth + 1)


class _Pwsh(_Parser):
    """PowerShell syntax, far enough to find commands, parameters and nested script blocks."""
    dialect = "pwsh"
    BREAK = frozenset(" \t\r\n;|&(){},<>")
    REDIRECT = re.compile(r"(?:[1-6*])?>>?(?:&[12])?|<")
    ESCAPES: ClassVar[dict[str, str]] = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "a": "\a", "b": "\b",
                                         "e": "\x1b", "f": "\f", "v": "\v"}

    def parse(self, closer: str | None = None) -> list:
        text = self.text
        pipelines: list = []
        pipeline: list = []
        command = Command([], [], self.dialect)

        def end_command() -> None:
            nonlocal command
            if command.words or command.redirects:
                pipeline.append(command)
            command = Command([], [], self.dialect)

        def end_pipeline(chained: bool = False) -> None:
            nonlocal pipeline
            end_command()
            if pipeline:
                pipelines.append(Pipeline(pipeline, chained))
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
                self.pos += 1 if char in "\n;" else 2
                end_pipeline(text.startswith("&&", self.pos - 2))
            elif char == "|":
                self.pos += 1
                end_command()
            elif char == "&":
                self.pos += 1  # The call operator before a command; after one, a background job.
                if command.words:
                    end_pipeline()
            elif char == ",":
                self.pos += 1
            elif match := self.REDIRECT.match(text, self.pos):
                self.pos = match.end()
                if not match.group().endswith(("&1", "&2")):
                    while self.pos < len(text) and text[self.pos] in " \t":
                        self.pos += 1
                    target = self._word()
                    if not target.parts:
                        raise _ParseError(f"{match.group()} has no target")
                    command.redirects.append((match.group().lstrip("123456*"), target))
            elif char in "({":
                self.pos += 1
                command.words.append(Word([("block", self._nested(")" if char == "(" else "}"))]))
            elif char in ")}":
                raise _ParseError(f"unbalanced {char}")
            elif text.startswith("--%", self.pos):
                end = text.find("\n", self.pos)
                rest = text[self.pos + 3:] if end < 0 else text[self.pos + 3:end]
                command.words.extend(Word([("lit", part)]) for part in rest.split())
                self.pos = len(text) if end < 0 else end
            else:
                command.words.append(self._word())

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
        if text.startswith(("@(", "@{"), self.pos):
            self.pos += 2
            return Word([("block", self._nested(")" if text[self.pos - 1] == "(" else "}"))])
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
                    parts.append(("lit", self.ESCAPES.get(text[self.pos + 1], text[self.pos + 1])))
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
        return Word(_merged(parts))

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
                parts.append(("lit", self.ESCAPES.get(text[self.pos + 1], text[self.pos + 1])))
                self.pos += 2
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
        while self.pos <= len(text):
            while self.pos < len(text) and text[self.pos] in " \t\r":
                self.pos += 1
            if self.pos >= len(text) or text[self.pos] in "\n&()" or text.startswith("||", self.pos):
                chained = text.startswith("&&", self.pos)
                self.pos += 2 if text.startswith(("&&", "||"), self.pos) else 1
                if command.words or command.redirects:
                    pipeline.append(command)
                if pipeline:
                    pipelines.append(Pipeline(pipeline, chained))
                command, pipeline = Command([], [], self.dialect), []
            elif text[self.pos] == "|":
                self.pos += 1
                if command.words or command.redirects:
                    pipeline.append(command)
                command = Command([], [], self.dialect)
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


_PARSERS = {"posix": _Posix, "pwsh": _Pwsh, "cmd": _Cmd}
_REPARSES = 32  # How often `parse` reads the text again after a line it cannot read.
_SPECIAL = {"posix": "$'\"`\\", "pwsh": "$'\"`@", "cmd": "%\"^!"}  # Characters that quote or expand.


def parse(text: str, dialect: str, depth: int, *, spans: bool = False) -> list:
    """Pipelines of commands; with `spans`, each word records where it stands in `text`. From the first line no
    parser reads, the text is also split on blanks and operators, where a word holding a quote or an expansion
    stays unknown, and the lines after each line it cannot read are parsed again, so a quoted script there counts."""
    if depth > NESTING_LIMIT:
        raise GuardError(f"commands nest deeper than {NESTING_LIMIT} levels")
    found: list = []
    start = 0
    for attempt in range(_REPARSES):
        parser = _PARSERS[dialect](text, depth, spans, start)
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
            pipelines.append([command])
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
    heads: tuple[str | None, ...] = ()  # Per argument, the text an unknown one that stays one word starts with.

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


@dataclass
class _State:
    cwd: str | None
    variables: dict[str, list[str] | None] = field(default_factory=dict)
    exported: set[str] = field(default_factory=set)  # Names later commands get in their environment.
    stack: list[str | None] = field(default_factory=list)  # Folders pushd saved.

    def copy(self) -> _State:
        return _State(self.cwd, dict(self.variables), set(self.exported), list(self.stack))


# Homebrew installs GNU tools on macOS with a g prefix.
_GNU = frozenset(f"g{name}" for name in (
    "rm", "rmdir", "find", "xargs", "env", "timeout", "nice", "nohup", "stdbuf", "cp", "mv", "cat", "tac", "nl", "head",
    "tail", "od", "strings", "base64", "base32", "sed", "grep", "egrep", "fgrep", "awk", "tar", "dd", "sort", "cut",
    "uniq", "comm", "paste", "diff", "cmp", "ls", "stat", "wc", "echo", "printf", "readlink", "realpath", "basename",
    "dirname", "mkdir"))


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
    trailing dots and spaces Windows ignores, all removed. A device path naming no drive, such as a volume GUID,
    is None."""
    if match := re.match(r"[\\/]{2}[?.][\\/](UNC[\\/])?", text, re.IGNORECASE):
        text = ("\\\\" if match[1] else "") + text[match.end():]
        if not match[1] and not re.match(r"[A-Za-z]:", text):
            return None
    elif match := re.match(r"/(?:cygdrive/)?([A-Za-z])(?=/|$)", text):
        text = f"{match[1].upper()}:{text[match.end():] or '/'}"
    drive, rest = ntpath.splitdrive(text.replace("/", "\\"))
    parts = [part if part in (".", "..") else part.split(":")[0].rstrip(". ") for part in rest.split("\\")]
    return drive + "\\".join(parts)


@dataclass(frozen=True)
class Target:
    """A path a command acts on, or None when no value is known; `contents` means only what lies inside it."""
    path: str | None
    shown: str
    contents: bool = False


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


class ShellReader:
    """One host event's shell command or path, read with paths in the host's flavor and the environment as it
    is now: every simple command it runs, nested ones included, with the values its words can take."""

    SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "mksh", "ash", "fish"})

    WRAPPERS: ClassVar[dict[str, set[str]]] = {
        "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-T", "-U", "--user", "--group", "--chdir",
                 "--host", "--prompt", "--role", "--type", "--close-from", "--command-timeout", "--other-user"},
        "doas": {"-u", "-C"}, "env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"}, "command": set(),
        "builtin": set(), "exec": {"-a"}, "nohup": set(), "time": {"-f", "-o", "--format", "--output"},
        "nice": {"-n", "--adjustment"}, "ionice": {"-c", "-n", "-p", "-t"}, "stdbuf": {"-i", "-o", "-e"},
        "timeout": {"-s", "-k", "--signal", "--kill-after"}, "caffeinate": {"-t", "-w"}, "chronic": set(),
        "unbuffer": set(), "busybox": set(), "setsid": set(), "npx": {"-p", "--package"}, "bunx": set(),
        "pnpx": set(), "flock": {"-w", "-E", "-c", "--timeout", "--conflict-exit-code", "--command"},
        "xargs": {"-a", "-d", "-E", "-I", "-J", "-L", "-n", "-P", "-R", "-S", "-s", "--arg-file", "--delimiter",
                  "--eof", "--max-lines", "--max-args", "--max-procs", "--max-chars", "--process-slot-var"},
    }

    OPERAND_WRAPPERS: ClassVar[dict[str, int]] = {"timeout": 1, "flock": 1}  # Operands before the wrapped command: a duration, a lock file.
    OPTIONAL_VALUES: ClassVar[dict[str, set[str]]] = {"xargs": {"-i", "-e", "-l"}}  # Options a value only joins.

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
        self._temps: list[str] | None = None

    @property
    def shell_call(self) -> bool:
        return self.tool in ("Bash", "PowerShell")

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
                found.extend(self.find_targets(value.feed)[1] if value.feed.program == "find"
                             else [Target(None, "piped input")])
            elif value.pattern is None:
                found.append(Target(self.resolve(value.text, cwd, follow=follow), value.text))
            else:
                found.extend(self._globbed(value, cwd, follow))
        return found

    def _globbed(self, value: Value, cwd: str | None, follow: bool) -> list[Target]:
        """A glob whose last part is only wildcards names its folder; others match on disk, or stand as written."""
        separators = "\\/" if self.nt else "/"
        text, pattern = value.text.rstrip(separators), (value.pattern or "").rstrip(separators)
        tail = re.split(f"[{re.escape(separators)}]", pattern)[-1]
        if text == value.text and re.fullmatch(r"(?:\*+|\?|\[[^\]]*\])+", tail):
            cut, pattern_cut = (max(item.rfind(separator) for separator in separators) for item in (text, pattern))
            folder = Value(text[:cut + 1] if cut >= 0 else ".", pattern[:pattern_cut + 1] if pattern_cut >= 0 else ".")
            return [Target(target.path, value.text) for target in self._globbed(folder, cwd, follow)]
        absolute = self.absolute(value.pattern or value.text, cwd)
        matches = list(islice(glob.iglob(absolute), GLOB_LIMIT + 1)) if absolute and not self.remote(absolute) else []
        if len(matches) > GLOB_LIMIT:
            return [Target(None, value.text)]
        if not matches:
            return [Target(self.resolve(value.text, cwd, follow=follow), value.text)]
        return [Target(self.resolve(match, None, follow=follow), match) for match in sorted(matches)]

    def find_targets(self, shell: Shell) -> tuple[bool, list[Target]]:
        """Whether a `find` deletes, and what it visits: its start paths, or only what lies inside one once tests
        filter what it finds and the start cannot be among it."""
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

    # Shell commands.

    @cached_property
    def commands(self) -> list[Shell]:
        """Every simple command the shell call runs, read in each dialect the host may use."""
        command = self.data.get("command")
        if isinstance(command, list) and command and all(isinstance(word, str) for word in command):
            argv = [Word([("lit", word)]) for word in command]
            return list(self.walk([[Command(argv, [], "posix")]], _State(self.cwd)))
        if not isinstance(command, str):
            raise GuardError("tool_input.command is not a string or a list of strings")
        return [shell for dialect in self.dialects
                for shell in self.walk(parse(command, dialect, 0, spans=True), _State(self.cwd))]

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
        """Every simple command in order, nested ones included, with the folder and variables it sees."""
        if depth > NESTING_LIMIT:
            raise GuardError(f"commands nest deeper than {NESTING_LIMIT} levels")
        for pipeline in script:
            feed = None
            chained = isinstance(pipeline, Pipeline) and pipeline.chained
            for position, item in enumerate(pipeline):
                if isinstance(item, Group):
                    yield from self.walk(item.body, state.copy() if item.isolated else state, depth + 1)
                    feed = None
                    continue
                for nested in item.scripts():
                    yield from self.walk(nested, state.copy(), depth + 1)
                if (shell := self.expand(item, state, feed)) is None:
                    continue
                yield shell
                yield from self.unwrap(shell, depth + 1)
                self.effects(shell, state, chained and position == len(pipeline) - 1)
                feed = shell

    def expand(self, command: Command, state: _State, feed: Shell | None) -> Shell | None:
        """The command with its words expanded; assignments alone change `state` and run nothing."""
        words, prefixed = list(command.words), set()
        if command.dialect == "posix":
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
                exports = builtin == "export" or any(re.fullmatch(r"-\w*x\w*", word.plain() or "") for word in words)
                for word in words[1:]:
                    assignment = _assignment(word)
                    if assignment:
                        self._set(*assignment, state)
                    if exports and (name := assignment[0] if assignment else word.plain()) and _NAME.fullmatch(name):
                        state.exported.add(name)
        elif (command.dialect == "pwsh" and len(words) >= 2 and words[1].plain() == "="
              and len(words[0].parts) == 1 and words[0].parts[0][0] == "var"):
            values = self.values(words[2], state, "pwsh") if len(words) == 3 else None
            self.assign(words[0].parts[0][1], [item.text for item in values] if values else None, state, "pwsh")
            return None
        redirects = [(operator, self.values(target, state, command.dialect)) for operator, target in command.redirects]
        argv: list[list[Value] | None] = []
        heads: list[str | None] = []
        for word in words:
            fields = self.fields(word, state, command.dialect)
            head = self._head(word, state, command.dialect) if None in fields else None
            argv.extend(fields)
            heads.extend(head if values is None else None for values in fields)
        return Shell(argv, redirects, state.cwd, command.dialect, feed,
                     self.values(command.stdin, state, command.dialect) if command.stdin else None,
                     environment=frozenset(prefixed | state.exported), heads=tuple(heads))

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
        fields = [[Value(piece, piece_pattern if piece_pattern != glob.escape(piece) else None)]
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
                    texts = self.variable(value, state, dialect) if kind in ("var", "uvar") else (
                        None if (output := self._substitution(value, state)) is None else [output])
                    pieces = None if texts is None else [
                        (text, glob.escape(text), False) if kind in ("var", "sub") else self._unquoted(text, state, split)
                        for text in texts]
                    pieces = None if pieces is None or None in pieces else pieces
                else:
                    pieces = None
                if pieces is None:
                    return None
                results = [(text + piece, pattern + piece_pattern, wild or piece_wild)
                           for text, pattern, wild in results for piece, piece_pattern, piece_wild in pieces]
                if len(results) > CANDIDATES:
                    return None
            found.extend(results)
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
            names = re.findall(r"%([A-Za-z_][\w()]*)%", text)
            if any(self.env.get(name.upper()) is None for name in names):
                return None
            text = re.sub(r"%([A-Za-z_][\w()]*)%", lambda match: self.env[match[1].upper()], text)
        head = ""
        if first and dialect in ("posix", "pwsh") and text.startswith("~"):
            if re.match(r"~(?:$|/)" if not self.nt else r"~(?:$|[/\\])", text):
                if self.home is None:
                    return None
                head, text = self.home, text[1:]
            elif dialect == "posix" and re.match(r"~\+(?:$|/)", text) and state.cwd:
                head, text = state.cwd, text[2:]
            elif dialect == "posix":
                return None  # ~user and ~- name folders the guard cannot know.
        return [(head + text, glob.escape(head) + text, wild(text))]

    def variable(self, name: str, state: _State, dialect: str) -> list[str] | None:
        if dialect == "pwsh":
            lowered = name.lower()
            if lowered.startswith("env:"):
                if lowered in state.variables:
                    return state.variables[lowered]
                found = self.env.get(name[4:].upper() if self.nt else name[4:])
                return None if found is None else [found]
            key = "pwsh:" + lowered.split(":", 1)[-1]
            if key in state.variables:
                return state.variables[key]
            return {"pwsh:home": [self.home] if self.home else None,
                    "pwsh:pwd": [state.cwd] if state.cwd else None}.get(key)
        if name in state.variables:
            return state.variables[name]
        if name == "PWD":
            return [state.cwd] if state.cwd else None
        found = self.env.get(name.upper() if self.nt else name)
        return None if found is None else [found]

    @staticmethod
    def assign(name: str, values: list[str] | None, state: _State, dialect: str) -> None:
        if dialect == "pwsh":
            lowered = name.lower()
            if lowered.startswith("env:"):
                state.exported.add(name[4:])
            name = lowered if lowered.startswith("env:") else "pwsh:" + lowered.split(":", 1)[-1]
        state.variables[name] = values

    @staticmethod
    def _substitution(script: list, state: _State) -> str | None:
        """`$(pwd)` names the current folder, and `$(cat <<'EOF' … EOF)` gives a here-document or here-string that
        expands nothing, trailing newlines cut; other command output is unknown."""
        if len(script) == 1 and len(script[0]) == 1 and isinstance(script[0][0], Command):
            command = script[0][0]
            words = [word.plain() for word in command.words]
            if len(words) == 1 and words[0] and _program(words[0]) in ("pwd", "get-location", "gl"):
                return state.cwd
            stdin = command.stdin.parts if command.stdin else []
            if (words == ["cat"] and not command.redirects and not command.stdin_expands and len(stdin) == 1
                    and stdin[0][0] == "lit"):
                return stdin[0][1].rstrip("\n")
        return None

    def effects(self, shell: Shell, state: _State, chained: bool) -> None:
        """What a command changes for the commands after it: the folder, the folders pushd saved and variables.
        `chained` when `&&` follows it."""
        name, texts = shell.program, shell.texts() or []
        if name in ("builtin", "command") and shell.dialect == "posix":
            for inner in self._wrapped(shell, name, 0):  # They run their command in this shell.
                self.effects(inner, state, chained)
        elif name in ("pushd", "push-location") and len(shell.argv) == 1 and shell.dialect == "posix":
            if state.stack:  # Alone, pushd swaps the two newest folders.
                state.cwd, state.stack[-1] = state.stack[-1], state.cwd
        elif name in ("cd", "chdir", "pushd", "set-location", "sl", "push-location"):
            if name in ("pushd", "push-location"):
                state.stack.append(state.cwd)
            state.cwd = self._directory(shell, state, chained)
        elif name in ("popd", "pop-location"):
            state.cwd = state.stack.pop() if state.stack else None
        elif shell.dialect == "posix" and name in ("unset", "read"):
            for text in texts:
                if _NAME.fullmatch(text):
                    state.variables[text] = None
                    if name == "read":
                        self._inherited(text, state)
        elif shell.dialect == "cmd" and name == "set" and texts and "=" in texts[0]:
            key, _, value = texts[0].partition("=")
            state.variables[key] = [value]
            state.exported.add(key)
        elif shell.dialect == "posix" and name in ("for", "select") and len(shell.argv) > 1:
            variable = shell.text(1)
            if variable and _NAME.fullmatch(variable):
                state.variables[variable] = self._loop_values(shell, state)
                self._inherited(variable, state)

    def _loop_values(self, shell: Shell, state: _State) -> list[str] | None:
        if shell.text(2) != "in":
            return None
        values: list[str] = []
        for index in range(3, len(shell.argv)):
            found = shell.argv[index]
            if found is None:
                return None
            for value in found:
                if value.pattern and state.cwd:
                    values.extend(sorted(glob.glob(value.pattern, root_dir=state.cwd)) or [value.text])
                else:
                    values.append(value.text)
        return values[:CANDIDATES] if len(values) <= CANDIDATES else None

    def _directory(self, shell: Shell, state: _State, chained: bool) -> str | None:
        """Where a cd goes: `..` folds before links resolve, as cd does unless -P. A folder that does not exist
        leaves the folder unknown, since the commands after a failed cd still run, unless `&&` follows."""
        operands, physical = [], False
        index = 1
        while index < len(shell.argv):
            text = shell.text(index)
            lowered = (text or "").lower()
            if shell.dialect == "pwsh" and lowered in ("-path", "-literalpath", "-lp"):
                index += 1
                continue
            if text is None or not (re.fullmatch(r"-[LPe@]+|--", text) or lowered in ("/d", "-passthru")):
                operands.append(index)
            elif shell.dialect == "posix" and re.search("[LP]", text):
                physical = re.findall("[LP]", text)[-1] == "P"
            index += 1
        if not operands:
            return state.cwd if shell.dialect == "cmd" else self.home
        text = shell.text(operands[0])
        absolute = self.absolute(text, state.cwd) if text not in (None, "-") else None
        if absolute is None:
            return None
        folder = self.resolve(absolute if physical else self.path.normpath(absolute), None, follow=True)
        if folder is None or (not chained and not self.remote(folder) and not os.path.isdir(folder)):
            return None
        return folder

    def unwrap(self, shell: Shell, depth: int) -> Iterator[Shell]:
        """The commands a wrapper, shell or interpreter of shell text runs, which rules judge like any other."""
        name = shell.program
        inner: list[Shell] = []
        if name in self.WRAPPERS:
            inner = self._wrapped(shell, name, depth)
        elif name in self.SHELLS:
            inner = self._script(shell, self._shell_script(shell), "posix", depth)
        elif name == "eval":
            inner = self._script(shell, " ".join(shell.texts() or []) if shell.texts() is not None else None,
                                 "posix", depth)
        elif name in ("pwsh", "powershell", "invoke-expression", "iex"):
            inner = self._script(shell, self._pwsh_script(shell), "pwsh", depth)
        elif name == "cmd":
            inner = self._script(shell, self._cmd_script(shell), "cmd", depth)
        elif name == "watch":
            texts, index = shell.texts(), 0
            while texts and index < len(texts) and texts[index].startswith("-"):
                index += 2 if texts[index] in ("-n", "--interval", "-q", "--equexit") else 1
            inner = self._script(shell, " ".join(texts[index:]) if texts and index < len(texts) else None, "posix",
                                 depth)
        elif name == "find":
            inner = self._find_commands(shell)
        if inner:
            if depth > NESTING_LIMIT:  # Shell text checks its depth as it parses; wrappers count here.
                raise GuardError(f"commands nest deeper than {NESTING_LIMIT} levels")
            shell.wrapper = True
        for command in inner:
            yield command
            if command.cwd is not None or command.argv:
                yield from self.unwrap(command, depth + 1)

    def _script(self, shell: Shell, text: str | None, dialect: str, depth: int) -> list[Shell]:
        if text is None:
            return []
        state = _State(shell.cwd, exported=set(shell.environment))
        return list(self.walk(parse(text, dialect, depth), state, depth))

    def _wrapped(self, shell: Shell, name: str, depth: int) -> list[Shell]:
        """The command after a wrapper's options, with the folder `sudo -D` or `env -C` sets and the variables
        env and sudo set."""
        options, operands, cwd, index = self.WRAPPERS[name], self.OPERAND_WRAPPERS.get(name, 0), shell.cwd, 1
        optional = self.OPTIONAL_VALUES.get(name, set())
        placeholder, split, environment = None, None, set(shell.environment)
        while index < len(shell.argv) and split is None:
            text = shell.text(index)
            if text is None:
                break
            if text == "--":
                index += 1
                break
            if text.startswith("-") and len(text) > 1:
                index += 1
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
                for option, value in pairs:
                    if name in ("sudo", "env") and option in ("-D", "--chdir", "-C"):
                        cwd = self.resolve(value, shell.cwd, follow=True) if value else None
                    if name == "xargs" and option in ("-I", "-J", "-i", "--replace"):
                        placeholder = value or "{}"
                    if name == "env" and option in ("-S", "--split-string"):
                        try:  # The string splits into the command and its first arguments.
                            split = [[Value(word)] for word in shlex.split(value or "")]
                        except ValueError as exc:
                            raise GuardError(f"env -S text does not split: {exc}") from exc
                    if name == "flock" and option in ("-c", "--command"):
                        return self._script(shell, value, "posix", depth)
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
        argv = (split or []) + (shell.argv[index:] if index < len(shell.argv) else [])
        while name == "env" and argv and (word := argv[0]) and len(word) == 1 and re.fullmatch(
                r"[A-Za-z_]\w*=.*", word[0].text, re.DOTALL):
            environment.add(word[0].text.partition("=")[0])
            argv = argv[1:]
        if name == "xargs":
            argv = argv or [[Value("echo")]]
            fed = [Value("{}", feed=shell.feed or Shell([], [], None, shell.dialect))]
            argv = [_placed(values, placeholder, fed) for values in argv] if placeholder else [*argv, fed]
        return [Shell(argv, [], cwd, shell.dialect, shell.feed, environment=frozenset(environment))] if argv else []

    @staticmethod
    def _shell_script(shell: Shell) -> str | None:
        """The text `sh -c` runs, its first operand whatever options come between, or the script a shell reads
        from stdin: a here-document, or `cat` of one or `echo` of known words piped into it."""
        index, command = 1, False
        while index < len(shell.argv):
            text = shell.text(index)
            if text is None:
                return None
            if text == "--":
                index += 1
                break
            if not text.startswith(("-", "+")) or text in ("-", "+"):
                break
            letters = "" if text.startswith("--") else text[1:]
            command |= text.startswith("-") and "c" in letters
            index += 2 if text in ("--rcfile", "--init-file") else 1 + sum(letter in "oO" for letter in letters)
        if command:
            return shell.text(index)
        if index < len(shell.argv):
            return None  # A script file stays unread.
        if shell.stdin:
            return shell.stdin[0].text if len(shell.stdin) == 1 else None
        feed = shell.feed
        if feed is not None and feed.program == "cat" and feed.stdin and len(feed.stdin) == 1 and len(feed.argv) == 1:
            return feed.stdin[0].text
        if feed is not None and feed.program in ("echo", "printf") and (words := feed.texts()) is not None:
            return " ".join(word for word in words if not (feed.program == "echo" and re.fullmatch(r"-[neE]+", word)))
        return None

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
        """The commands `find -exec`, `-execdir`, `-ok` and `-okdir` run, with `{}` standing for what it finds."""
        commands, index = [], 1
        while index < len(shell.argv):
            if shell.text(index) in ("-exec", "-execdir", "-ok", "-okdir"):
                end = index + 1
                while end < len(shell.argv) and shell.text(end) not in (";", "+"):
                    end += 1
                argv = [_placed(shell.argv[position], "{}", [Value("{}", feed=shell)])
                        for position in range(index + 1, end)]
                if argv:
                    commands.append(Shell(argv, [], shell.cwd, shell.dialect, shell))
                index = end
            index += 1
        return commands


def _placed(values: list[Value] | None, placeholder: str, fed: list[Value]) -> list[Value] | None:
    """An argument once `find -exec` or `xargs -I` puts each input in for the placeholder: the input, when the
    placeholder starts it and no `..` leaves it, or else a value only running it knows."""
    texts = [value.text for value in values] if values else []
    if not any(placeholder in text for text in texts):
        return values
    if all(text.startswith(placeholder) and ".." not in re.split(r"[\\/]", text) for text in texts):
        return fed
    return None
