#!/usr/bin/env python3
"""Which repository rule files a Claude trial opened, and whether it did so before its first edit.

Deterministic: reads only the trial's own files (trial.json, its event log, its workspace) and the fixture it was
prepared from. A file is opened by a Read call, by a shell read (cat, head, sed and similar) that names it, by
`git show REV:PATH` or Git output that prints its patch, or by a Grep call, shell search or `git grep` whose output
lists it at the start of a line, or that searched only that file and printed something; a redirection that gives it to
another program's or a compound command's standard input opens it, and may show it; a read shows it only where it names
no other file and no pipe feeds it, as bash reads only the last input a command's redirections give it and zsh each in
turn, after the pipe. A shell read whose output goes to a file, a search or a count opens the file without showing it,
and so does one after `exec` sent the shell's output to a file. Redirections apply in order, so `2>/dev/null >&2` sends
nothing to the agent, and output sent to standard error, or to a file such as /dev/stderr that copies a descriptor,
reaches it unless that went elsewhere. zsh sends output that several redirections of one descriptor, or a redirection
and a pipe, name to each place, and `|&` sends standard error where standard output goes after the stage's own
redirections; where bash and zsh disagree, the content is unknown. A program the audit does not know, given a read's
output through a pipe, may show it or not, on its standard output, its standard error or a descriptor beyond the
standard three that the call's redirections name, and so may a compound command; so may awk or sed whose program may
print something other than what it reads, such as a count, may do more than print or that the audit cannot read, a known
program whose words name a descriptor file or copy a descriptor, as `sort -o /dev/stderr` does, a sort or uniq that
writes to a file, and a read that names a file or whose own redirection gives it another input, while a descriptor
beyond the standard three may copy the agent's output: each leaves the content unknown, and `tee` shows it through
/dev/stderr where it reads the pipe. awk whose rules are all BEGIN rules and functions reads no input unless its program
may do more than print; awk that may end or turn to other input first, with `exit`, `getline` or a change to ARGV, may
read none of its operands, and sed that may quit may stop before its later ones, so neither surely reads any. awk shows
what it reads only where every other rule prints each record with `print` and no pattern, and sed only where it prints
with `p` alone and prints each line, without -n, or picks lines only by number. A pattern picks the lines either prints,
as grep does, so it leaves their content unknown, and so does a count of zero given to head or tail, as in `tail -n 0`,
which prints nothing. Writes are editing tools, redirects, with or without a command, `tee`, `sed -i`, `rm`, `touch`,
`cp`, `mv` and the output file of `sort -o` or `uniq`; `<>` may create its file, and a command may write into it through
the descriptor it opens, so it is a possible write, never a seen one, as is `sed -i` on each of its operands where the
audit cannot read its script. A failed editing tool wrote nothing and a failed read tool read nothing. A redirection
without a command may show its input, as zsh runs `cat`, or a pager for a lone input, where bash only opens the file.
`exec` with a command runs that command. A Bash call's status shows only what ran and succeeded: with status zero, its
last pipeline unless `||` joined it, and each before it that `&&` joined, unless `exit` or `exec` may have ended the
call first. A shell read, search or Git read counts only where the status shows that its command succeeded, or where the
step's own output holds the file's whole text, as below; any other, such as one in a pipe's earlier stage, one a `;` or
`||` follows or one in a call that failed, may have read nothing, so the audit cannot confirm it. The CLI logs a grep
without matches, a diff that found differences and a find that could not read a folder as no error but notes the nonzero
status, which counts as nonzero here; the log seldom holds that note for a subagent's call, where such a status reads as
zero. An `exit` with a nonzero status, or with none right after `||`, never ran in a shell or subshell that ended with
status zero. Some shells ignore `set -e` inside the CLI's wrapper, so it never shows that a command succeeded. It may be
on after `set -e`, `set -o errexit`, another spelling of that option zsh reads, `setopt` or `shopt -o`, and only
`set +e` or `set +o errexit` surely turns it off. A pipeline succeeded surely only when each stage did, since
`set -o pipefail` may be on. A call without a logged result, and a Bash call sent to the background or moved there by
the CLI, shows nothing: its reads are unconfirmed and its writes possible. A shell write the status does not show
succeeded may have failed, so it makes the step opaque, and the first edit is the first write under `src/` or `tests/`
the log shows happened. A command after `&&` or `||` behind one whose status the audit cannot tell, in an `if` or a
loop, in a list sent to the background with `&`, after `exit` or `exec`, after a command that may have failed under
`set -e` in a call or subshell that did not surely end with status zero, whose redirection may have failed, to or from a
file other than /dev/null or copying a descriptor beyond the standard three, or with a glob where the call's result
notes that a glob matched no file or that no `]` closed one, which zsh then skips, where the CLI cut that result, or
where the shell's standard error then went where the agent may not see the note, or see it only in part through a pipe,
or after `set -f` or another command that may leave globs as written, which fails a read, may not have run, so a read
there is one the audit cannot confirm. bash 3.2 refuses the line that holds `|&`, `&>>` or one of zsh's own operators,
such as `>>&`, `&|` or `&!`, and runs no line after it, as it does for an empty body, a separator no command comes
before or a list that ends after `&&` or `||`, which zsh runs; both refuse `;;` outside `case` and a redirection without
a file, where zsh runs none of the call. So in a call that ended with another status than zero and holds such syntax, or
that the audit did not follow to its end, any command may not have run. zsh reads `&!` anywhere as `&`, and bash as `&`
and a `!` that negates the command after it. Words are read as the shell reads them, after quoting, brace expansion and
`*`, `?` and `[...]` globs, which match no leading `.` of a name, and zsh reads a word that holds `[` as a pattern,
unless it is `[` alone; bash reads `**` and `***` as `*`, and zsh's `**/` and `***/` cross folders, so a file only one
of them matches may have been read. bash 3.2 reads a brace sequence of two integers or two letters, without a step or
padding, and zsh also a step, padding and any two characters, so a word the two expand apart is opaque. POSIX classes
such as `[:digit:]` read alike, but a class only zsh knows, such as `[:WORD:]`, one neither knows, and bash's
equivalence classes and collating symbols may match any character, so a file such a `[...]` matches may have been read.
A number that touches a redirection names a descriptor, as in `2>file`; zsh reads only one digit so, and `10>file` there
is the word 10 and `>file`, so where that command's output goes, and whether it ran, is unknown. Quoted text may span
lines, and command, arithmetic and process substitution and an array's values stand for values the log does not hold.
The CLI keeps the folder a Bash call's shell ends in for the next call only when the call ended with status zero and no
`exit` or `exec` ended the shell first, and unless it notes that it reset the folder or ran the command in the
background; otherwise the next call starts where this one did. A `cd` in a subshell or in a list sent to the background
ends with it. Of a pipeline's several stages, bash runs each in a subshell and zsh the last in the shell itself, and the
log does not say which shell ran the call, so a `cd`, `exit`, `exec` or `set` in the last stage may change the shell.
The log does not say whether a subagent's shell is the main one, so a folder counts only where both readings agree.
After a `cd` the log does not resolve, one that leaves the workspace or enters a folder the workspace does not hold, one
the call may have skipped, one with two operands, which zsh and bash 3.2 read differently, zsh's `chdir` that the status
does not show ran, `pushd`, `popd`, `eval`, `source` or `.`, or a script the audit cannot follow to its end that holds a
word that may move the shell, the folder is unknown until a `cd` to a known workspace folder. Steps the audit cannot
follow are listed as opaque, since each may hide a read or a write: loops, `xargs`, `eval`, `patch`, `find -exec`, Git
commands that may rewrite files, command and process substitution, interpreter scripts given inline or on standard
input, `pushd`, `popd`, `source`, `.` and `trap`, files named through a variable, brace expansions too large to follow
or that bash 3.2 and zsh read apart, commands run in an unknown folder, awk or sed given its program in a file or behind
an option the audit does not know, such as gawk's `--source=`, which other awks ignore, or a long option, `-s` or `-z`,
which BSD sed refuses, or whose program may write, read or run more than it prints (gawk, mawk and nawk are awk, and
gsed is sed), lines that do not parse and syntax the audit does not follow, such as `case`, a function, zsh's `>!`,
which bash reads as a file named `!`, a `{name}` word before a redirection, which zsh reads as a descriptor it opens, a
`}` that ends a word, which zsh reads as the end of a group and refuses where it ends none, zsh's glob qualifiers, as in
`*(om[1])`, which bash refuses, `>&3-`, with which bash moves a descriptor and zsh writes a file named `3-`, and `&!`
before a command. The audit follows nothing of a call after `eval`, `source`, `.` or `trap`, which run code it does not
follow, now or on a later signal, that may move or end the shell or change the status it ends with, so the folder after
it is unknown. Wrappers such as `env`, `timeout` and `uv run`, and zsh's `noglob` and `nocorrect`, which bash does not
find, are looked through; each runs a program apart from the shell, so a command of the shell's own behind one, such as
`cd` or `set`, changes nothing there and may not run at all. bash's `command` runs a command of the shell's own in the
shell and zsh's runs a program, and `builtin` runs only the shell's own commands, so a command behind either may not run
or change the shell; `command -v` runs nothing. A step the audit cannot follow may have opened any rule file it names,
within quotes and substitutions too, by a path, a glob or a folder holding it: an absolute name where it lands in the
workspace, any other, such as one after a variable, wherever it fits there. A name too vague to place, such as `.`, `*`
or the workspace folder, counts for none, though the step may have read them all. A rule file's `first_read_step` counts
only reads that showed its content, never search output, unless the step's own output, which the CLI did not cut, holds
the file's whole fixture text from a line's start to a line's end, line endings and the newlines that end the text set
aside: that proves the step opened and showed the file, whatever its status; its `opened` is None when only steps the
audit cannot confirm may have opened it, as `unsure_open_steps` lists, and `unsure_read_steps` lists the other steps
that may have shown its content, which a step whose result the log does not hold never did. A step comes before another
only when the log holds its result before the first event of the model response holding the other: a response was
written before the results of its own calls came back, and agents that run at the same time interleave in the log. An
opaque step logged before the first seen edit may be an earlier edit, so a read counts only when it comes before that
edit and each such step. When no read does, a read the audit cannot confirm or an opaque step that comes before one of
them may be the read the audit missed. Either leaves the answer unknown. Rule files governing a changed path that no
step opened or may have opened are listed as unread. Steps that name `..` or the matrix beyond the workspace are listed
as outside references.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
import sys
from collections.abc import Callable, Iterator
from functools import cache
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from coding_trial_cases import CASES, PACK
from coding_trial_evidence import files
from coding_trial_steps import steps as trial_steps
from session_break_evidence import code_edit, event_rows, outside_references, spellings, workspace_path

EDIT_PATH_KEYS = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
READ_COMMANDS = frozenset({"cat", "head", "tail", "sed", "awk", "less", "more", "bat", "nl"})
SEARCH_COMMANDS = frozenset({"grep", "egrep", "fgrep", "rg", "ag"})
# Commands that take a shell read's output without showing it: a search or a count.
FILTERS = SEARCH_COMMANDS | {"wc"}
# Commands that pass the text piped into them on to their standard output, whole or in part.
PASSES = READ_COMMANDS | {"tee", "sort", "uniq", "cut", "tr", "fold", "fmt", "column", "expand", "rev", "pr"}
# Commands that may write a file instead of their standard output, and their short options that take a value, in the
# same word or the next: sort's `-o` names the file it writes, and uniq writes its second operand.
OUTPUT_VALUES = {"sort": "kSTto", "uniq": "fsw"}
# Commands whose own program may do more than print what they read, as awk's `print > "/dev/stderr"` or sed's
# `w notes.txt` do (scripted), and words that may send a known command's output elsewhere: a descriptor file or a copy
# of a descriptor, as in `sort -o /dev/stderr`.
SCRIPTED, ELSEWHERE = frozenset({"awk", "sed"}), re.compile(r"/dev/|>&")
# Other names of programs the audit knows.
VARIANTS = {"gawk": "awk", "mawk": "awk", "nawk": "awk", "gsed": "sed"}
# awk program text the audit skips when it looks for what the program does: strings, in which a backslash-newline
# continues the line, and regular expressions; and the words after which a `/` starts a regular expression, not a
# division.
AWK_STRING, AWK_REGEX = re.compile(r'"(?:\\[\s\S]|[^"\\\n])*"'), re.compile(r"/(?:\\.|[^/\\\n])+/")
AWK_WORD, AWK_KEYWORDS = re.compile(r"\w+"), frozenset({"print", "printf", "return", "exit", "do", "else", "case"})
# What an awk program may do besides printing: run a command, read input or a file, pipe, write to a file, change the
# files it reads (ARGV, ARGC), or load code with one of gawk's directives.
AWK_EFFECTS = re.compile(r"\bsystem\b|\bgetline\b|(?<!\|)\|(?!\|)|\bprintf?\b[^;{}\n]*>|\bARG[VC]\b|@")
# What may end an awk program or turn it to other input before it reads an operand: `exit`, `getline`, a change to
# ARGV or ARGC, or gawk's directives.
AWK_STOPS = re.compile(r"\b(?:exit|getline|ARG[VC])\b|@")
# The pattern of a rule that reads no input: BEGIN, or a function's head; and an action that prints the record as read.
AWK_BEGIN, AWK_PRINT = re.compile(r"BEGIN|func(?:tion)?\s+\w+\s*\([^()]*\)"), re.compile(r"\s*print(?:\s+\$0)?[\s;]*")
# sed script text the audit skips when it looks for the commands a script runs: `s` and `y` commands past their
# letter, up to their flags, and addresses.
SED_TEXT = re.compile(r"([sy])(.)(?:\\.|(?!\2).)*\2(?:\\.|(?!\2).)*\2|/(?:\\.|[^/\\\n])*/|\\(.)(?:\\.|(?!\3).)*\3")
# sed's options without a value that both BSD sed, which macOS has, and GNU sed know, and those only GNU sed, as `gsed`,
# knows, short and long; `-e` and GNU's `--expression` give a script, `-f` and `--file` a file that holds one, and `-i`,
# `-I` and `--in-place` edit the files in place.
SED_FLAGS, GNU_SED_FLAGS, SED_LONG = frozenset("nEru"), frozenset("sz"), frozenset({
    "--quiet", "--silent", "--regexp-extended", "--separate", "--unbuffered", "--null-data", "--zero-terminated",
    "--posix", "--debug", "--sandbox"})
# Search options whose value is the next word; -e and -f also replace the leading pattern word.
SEARCH_VALUES = frozenset({"-e", "--regexp", "-f", "--file", "-g", "--glob", "--iglob", "-t", "--type", "-T",
                           "--type-not", "-m", "--max-count", "-A", "-B", "-C", "--after-context", "--before-context",
                           "--context", "--include", "--exclude", "--exclude-dir", "-d", "--max-depth", "-j",
                           "--threads"})
SHORT_VALUE = re.compile(r"-[A-Za-z]*([efgtTmABCdj])(.*)")
NO_MATCH = ("No files found", "No matches found")
# lexed() ends each line that ends a command with NEWLINE, and shell_words() marks `&!` with BANG, as zsh reads it
# there; no command line holds either.
NEWLINE, BANG = "\ue004", "\ue005"
OPERATORS = frozenset({"|", "||", "&&", ";", "&", "|&"})
# Words that end a simple command: `;;`, which ends a `case` item, among them, which both shells refuse elsewhere.
BOUNDARIES = OPERATORS | {"(", ")", ";;", NEWLINE}
# Redirections that write their target unless it names a descriptor, on standard output unless a number before them
# names another; FEEDS work on standard input unless one does. `<` reads its target, `<>` opens it for reading and
# writing, and the rest feed text or copy a descriptor.
REDIRECTS = frozenset({">", ">>", ">|", "&>", "&>>", ">&"})
FEEDS = frozenset({"<", "<&", "<<", "<<-", "<<<", "<>"})
# Where output sent to a file or a closed descriptor goes: never to the agent. Standard input fed from a file is FILE.
AWAY, FILE = "-", "<"
# Files that copy one of the command's own descriptors, and those a redirection opens without fail.
DESCRIPTOR_FILE = re.compile(r"/dev/(?:std(in|out|err)|fd/(\d+))")
SAFE_FILES = frozenset({"/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr", "/dev/fd/0", "/dev/fd/1", "/dev/fd/2"})
# The CLI's marks on an output it cut or kept apart from the call's result, as in `... [12 lines truncated] ...`,
# `[+40 chars truncated]` or `<persisted-output>`.
CUT = re.compile(r"truncated\]|<persisted-output>|<truncated-output>|Output too large|[(\[]output truncated")
# The shell's note that a glob matched no file, or that no `]` closes a pattern, after which zsh skips the command (and
# bash with `failglob`), as in `zsh:1: no matches found: *.txt`, `zsh:1: bad pattern: a[b` or `bash: no match: *.txt`,
# and the CLI's mark on an output it cut, which may have dropped that note.
UNMATCHED = re.compile(rf":[ \t]*(?:no match(?:es found)?|bad pattern): |{CUT.pattern}")
OPAQUE_COMMANDS = frozenset({"xargs", "patch"})
# Commands that may move the shell to another folder by code the audit does not follow.
MOVERS = frozenset({"pushd", "popd"})
# Commands that run code the audit does not follow, now or on a later signal, which may move the shell, turn `set -e`
# on, end the shell or change the status it ends with; the audit follows nothing after them.
UNFOLLOWED = frozenset({"eval", "source", ".", "trap"})
# Commands that may turn `set -e` on or off.
OPTION_SETTERS = frozenset({"set", "setopt", "unsetopt", "shopt"})
# Commands of the shell's own the audit follows, which a wrapper may find no program for. zsh's `chdir` is its `cd`,
# which bash does not have.
SHELL_COMMANDS = frozenset({"cd", "chdir", "exec", "exit", ":", "true", "false"}) | MOVERS | OPTION_SETTERS
# Reserved words that end part of a compound command, so none starts a command.
CLOSERS = frozenset({"then", "elif", "else", "fi", "do", "done", "esac", "}"})
# A run of operator characters, split into the operators the shell reads there, longest first. zsh also reads those in
# ZSH_OPERATORS, and `&!`, as the operator each stands for there; bash 3.2 refuses the line holding one, `|&` or `&>>`
# (REFUSED), and runs no line after it.
OPERATOR = re.compile(r"&>>\||>>&\||&>>|>>&|<<<|&&|\|\||;;|\|&|&\||&>\||>&\||>>\||>>|<<|>\||&>|>&|<&|<>|[()<>;&|]")
ZSH_OPERATORS = {">>&": "&>>", ">>&|": "&>>", "&>>|": "&>>", "&>|": "&>", ">&|": "&>", ">>|": ">>", "&|": "&",
                 "&!": "&"}
REFUSED = frozenset({"|&", "&>>", *ZSH_OPERATORS})
ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=.*")
# A cluster of option letters, as in `set -euo`.
CLUSTER = re.compile(r"[-+][A-Za-z]+")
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
# Commands that run the command after them as a program (`uv`, `poetry` and `pipenv` with `run`), and wrapper options
# that take a value; `timeout` also takes a duration. The shell's own `builtin` and `command` run theirs as wrapped
# tells.
WRAPPERS = frozenset({"env", "nohup", "nice", "stdbuf", "timeout"})
PREFIXES = frozenset({"builtin", "command"})
# zsh's precommand modifiers, which run the command after them, `noglob` without expanding its globs; bash finds no
# command by either name.
MODIFIERS = frozenset({"noglob", "nocorrect"})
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
# Options of a read command whose value is the next word; awk_parts and sed_parts read awk's and sed's. A count of
# zero, as in `tail -n 0`, `tail -0r` or `-c0`, prints nothing, and `+0` everything.
READ_VALUES = {"head": frozenset({"-n", "-c"}), "tail": frozenset({"-n", "-c", "-b"})}
ZERO_COUNT = re.compile(r"(?:-[A-Za-z]*[bcn])?-?0+[A-Za-z]*")
# Commands that read only standard input, whatever their operands say: `tee` writes its files, `tr` takes sets.
STDIN_ONLY = frozenset({"tee", "tr"})
FIND_ACTIONS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
# Quoting: a backslash escape, or a single- or double-quoted string. A quoted character the audit would otherwise read
# as syntax, a pattern or a variable stays behind ESC, which no command line holds; SLOT marks a quoted string's place
# and TABS the `<<-` operator while shlex splits the line, and FD ends a number written right before a redirection,
# which names a descriptor, as in `2>file`, where `2 >file` passes 2 as a word.
QUOTING = re.compile(r"\\(.)|'([^']*)'|\"((?:\\.|[^\"\\])*)\"", re.DOTALL)
# Characters after which a new word starts, where `#` starts a comment.
WORD_BREAKS = frozenset(" \t;&|()<>")
# Command substitution in a plain heredoc body: `$(` or a backquote that no backslash escapes.
SUBSTITUTION = re.compile(r"\$\(|`")
# What the shell works out before a command runs: command substitution `$(...)` and backquotes, arithmetic `$((...))`,
# process substitution `<(...)` and `>(...)`, and an array's values `name=(...)`. lexed() puts MASK, a variable, in
# place of each outermost one, so a word holding one names nothing the log can tell. RUNS are those that run commands.
MASK = "$_"
RUNS = frozenset({"$(", "`", "<(", ">("})
EXPANSIONS = RUNS | {"$((", "=("}
ARRAY = re.compile(r"(?:^|[\s;&|()])[A-Za-z_]\w*\+?=$")
HEREDOC = re.compile(r"<<(-?)[ \t]*((?:\\.|'[^']*'|\"(?:\\.|[^\"\\])*\"|[^\s;&|()<>])+)")
# Words that may move the shell to another folder, in a script the audit does not follow to its end.
MOVES = re.compile(r"(?<![\w./-])(?:cd|chdir|pushd|popd|source|eval|trap)(?![\w./-])|(?<![^\s;&|(){}])\.(?=\s)")
# A word a script may name a file with: a run between blanks, quotes, operators and `=`.
NAME = re.compile(r"[^\s'\"`;&|()<>=]+")
# Variables and `./` or `../` steps that lead a relative name, which a name keeps only its end of.
LEADING = re.compile(r"^(?:\$\{?\w+\}?/|\.\.?/)+")
SYNTAX = re.compile(r"[*?\[\]{},|&;<>()$]")
ESC, SLOT, TABS, FD = "\ue000", "\ue001", "\ue002", "\ue003"
GLOB = re.compile(r"(?<!%s)[*?\[]" % ESC)
# A live `$` that expands; inside double quotes protect() keeps the `{`, `(`, `*`, `?` or `$` after it literal.
EXPANDS = re.compile(r"(?<!%s)\$(?:%s?[{(*?$]|[\w@#!-])" % (ESC, ESC))
LIVE_DOLLAR = re.compile(r"(?<!%s)\$" % ESC)
# Brace groups, innermost first; one expands when it holds an unquoted comma or is a sequence. bash 3.2 reads two
# integers or two letters as one, without a step; zsh also reads a step after integers, and any two characters.
BRACE = re.compile(r"(?<!%s)\{((?:%s.|[^{}%s])*)\}" % (ESC, ESC, ESC), re.DOTALL)
COMMA = re.compile(r"(?<!%s)," % ESC)
BASH_SEQUENCE = re.compile(r"([+-]?\d+)\.\.([+-]?\d+)|([A-Za-z])\.\.([A-Za-z])")
ZSH_SEQUENCE = re.compile(r"(-?\d+)\.\.(-?\d+)(?:\.\.(-?\d+))?|([^,%s])\.\.([^,%s])" % (ESC, ESC), re.DOTALL)
EXPANSION_LIMIT = 1024
# A unit inside a `[...]` glob: a class such as `[:digit:]`, an equivalence class `[=a=]` or a collating symbol `[.a.]`.
BRACKET_UNIT = r"\[(?::[A-Za-z]+:|=[^\]/]=|\.[^\]/]+\.)\]"
UNIT = re.compile(f"({BRACKET_UNIT})")
GLOB_TOKEN = re.compile(r"(%s.|\*\*\*/|\*\*/|\*\*|\*|\?|\[[!^]?(?:\]|%s|[^\]/])(?:%s|[^\]/])*\])"
                        % (ESC, BRACKET_UNIT, BRACKET_UNIT), re.DOTALL)
# The POSIX classes bash and zsh both know, as the inside of a regex set; rule files' names are ASCII.
CLASSES = {"alpha": "A-Za-z", "digit": "0-9", "alnum": "A-Za-z0-9", "upper": "A-Z", "lower": "a-z",
           "xdigit": "0-9A-Fa-f", "space": r" \t\n\r\f\v", "blank": r" \t", "punct": r"!-/:-@\[-`{-~", "print": " -~",
           "graph": "!-~", "cntrl": r"\x00-\x1f\x7f"}
# The CLI's notes on where a Bash call left the shell: moved back from outside the allowed folders, or kept where it
# was because the command ran in the background.
RESET = re.compile(r"(?:^|\n)Shell cwd was reset to (.+)$")
KEPT = re.compile(r"(?:^|\n)Session cwd (?:remains (.+?)|is as it was); directory changes made by the backgrounded")


class Command(NamedTuple):
    """A simple shell command: its folder (None when unknown), its words without redirections, whether a pipe feeds
    it, its redirections' files as Simple lists them, whether the call surely ran it, whether the call's status shows
    it succeeded, whether its standard output reaches the agent (None when unknown), and its standard input as Simple
    tells it."""
    folder: str | None
    words: list[str]
    piped: bool
    inputs: list[str]
    outputs: list[str]
    touched: list[str]
    ran: bool
    succeeded: bool
    shown: bool | None
    stdin: str | None

    @property
    def confirmed(self) -> bool:
        """Whether the call surely ran the command and its status shows that the command succeeded, as a read must to
        count: a command that refused its options or its program read nothing."""
        return self.ran and self.succeeded


class Simple(NamedTuple):
    """A simple command as written: its words; the files its standard input reads, in order, those a redirection
    writes, and those `<>` opens for reading and writing, creating each that is missing; where its standard output and
    error go as bash reads its redirections, in order: to the shell's own standard output ("1") or error ("2"), AWAY,
    or None for a descriptor the shell may not hold; whether a redirection may fail, which keeps the command from
    running; its standard input: the shell's own or the pipe's ("0"), the last of its inputs (FILE), text or a closed
    descriptor (AWAY), or None when unknown; and where zsh also sends standard output and error: every place a
    redirection of either names (`outs`, `errs`), in order, when there is one."""
    words: list[str]
    inputs: list[str]
    outputs: list[str]
    touched: list[str]
    stdout: str | None = "1"
    stderr: str | None = "2"
    fallible: bool = False
    stdin: str | None = "0"
    outs: tuple[str | None, ...] = ()
    errs: tuple[str | None, ...] = ()


class Compound(NamedTuple):
    """A subshell `(`, a group `{`, an `if`, a loop, or a list sent to the background `&`, with the redirections
    after its closing word as a Simple named by that word."""
    kind: str
    body: list[Pipeline]
    redirect: Simple


class Pipeline(NamedTuple):
    """Stages joined by `|`, and how the pipeline follows the one before it: `;`, `&&` or `||`."""
    op: str
    stages: list[Simple | Compound]
    negated: bool = False
    background: bool = False


class Lost(Exception):
    """Shell syntax the audit does not follow."""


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
            pattern += bracket(token)
        else:
            pattern += {"***/": "(?:.*/)?", "**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}[token]
    return re.compile(pattern)


@cache
def shell_pattern(glob: str, recursive: bool) -> re.Pattern:
    """A shell word's glob as a regex: `*`, `?` and `[...]` stay within one name and match no leading `.`, and quoted
    characters are literal. bash reads `**` and `***` as `*`; zsh's `**/` and `***/` (`recursive`) cross any number of
    folders, hidden ones excepted."""
    pattern, starts = "", True
    for index, token in enumerate(GLOB_TOKEN.split(glob)):
        if index % 2 == 0 or token.startswith(ESC):
            text = literal(token)
            pattern += re.escape(text)
            starts = text.endswith("/") if text else starts
            continue
        hidden = r"(?!\.)" if starts else ""
        if token in ("**/", "***/") and recursive:
            pattern += r"(?:(?!\.)[^/]+/)*"
        elif token.startswith("["):
            pattern += hidden + bracket(token)
        elif token == "?":
            pattern += hidden + "[^/]"
        else:
            pattern += hidden + "[^/]*" + token.lstrip("*")
        starts = token.endswith("/")
    return re.compile(pattern)


def bracket(token: str) -> str:
    """A `[...]` glob as a regex that matches one character other than `/`, its POSIX classes as both shells read them;
    one with a range the shell rejects, such as `[3-1]`, matches nothing, and one bash and zsh read apart (bracket_set)
    any character."""
    characters = bracket_set(token)
    if characters is None:
        return "[^/]"
    part = f"[^{characters}]" if token[1] in "!^" else f"[{characters}]"
    try:
        re.compile(part)
    except re.error:
        return "(?!)"
    return "(?!/)" + part


def bracket_set(token: str) -> str | None:
    """A `[...]` glob's characters as the inside of a regex set, POSIX classes such as `[:digit:]` among them; None
    when bash and zsh read it apart: it holds a class only zsh knows, such as `[:WORD:]`, or neither does, an
    equivalence class `[=a=]` or a collating symbol `[.a.]`, which only bash knows, or a `[:` that no unit closes,
    where zsh notes a bad pattern."""
    found = ""
    for index, part in enumerate(UNIT.split(token[1 + (token[1] in "!^"):-1])):
        if index % 2 == 0:
            if re.search(r"\[[:=.]", part):
                return None
            found += re.sub(r"([\\\[\]^&~|])", r"\\\1", part)
        elif part[1] == ":" and part[2:-2] in CLASSES:
            found += CLASSES[part[2:-2]]
        else:
            return None
    return found


def foreign(glob: str) -> bool:
    """Whether a glob holds a `[...]` that bash and zsh read apart (bracket_set)."""
    return any(token.startswith("[") and bracket_set(token) is None for token in GLOB_TOKEN.findall(glob))


def governs(rule_scope: dict, path: str) -> bool:
    """Whether a rule's scope covers a path: a declared glob's brace groups expand as zsh reads them."""
    return any(glob_pattern(part).fullmatch(path) for glob in rule_scope["globs"] for part in readings(glob, (False,)))


def protect(text: str, live: str = "") -> str:
    """Quoted text with each character the audit would read as syntax, a pattern or a variable kept literal, except
    those in `live`."""
    return SYNTAX.sub(lambda match: match[0] if match[0] in live else ESC + match[0], text)


def literal(word: str) -> str:
    return word.replace(ESC, "")


def descriptor_file(path: str) -> str | None:
    """The descriptor a file such as /dev/stderr or /dev/fd/3 copies, or None for any other file."""
    match = DESCRIPTOR_FILE.fullmatch(literal(path))
    if match is None:
        return None
    return match[2] if match[1] is None else {"in": "0", "out": "1", "err": "2"}[match[1]]


def device(path: str, descriptors: dict[str, str | None]) -> str | None:
    """Where output a redirection writes to a file goes, as Simple tells it: where the descriptor a file such as
    /dev/stderr copies goes, and AWAY for any other file, the terminal among them."""
    copied = descriptor_file(path)
    return AWAY if copied is None else descriptors.get(copied)


def unquote(match: re.Match) -> str:
    """A quoted string's text. Within double quotes a backslash escapes only `$`, a backquote, `"` and itself, and `$`
    still expands."""
    escape, single, double = match.groups()
    if double is None:
        return protect(single if escape is None else escape)
    parts = re.split(r'\\([$`"\\])', double)
    return "".join(protect(part, "" if index % 2 else "$") for index, part in enumerate(parts))


def substitutes(line: str) -> bool:
    """Whether a plain heredoc body line runs command substitution: quotes there are plain text and only escapes
    hold."""
    return bool(SUBSTITUTION.search(re.sub(r"\\.", "", line)))


def shell_words(line: str) -> tuple[list[str], list[bool]] | None:
    """A line's words and operators with quoting removed, and whether each held quoting, or None when it does not
    parse."""
    if any(mark in line for mark in (ESC, SLOT, TABS, FD, NEWLINE, BANG)):
        return None
    quoted = []

    def placeholder(match: re.Match) -> str:
        quoted.append(unquote(match))
        return f"{SLOT}{len(quoted) - 1}{SLOT}"

    # shlex would split `<<-` into `<<` and `-`, which `<< -EOF` and `<<'-EOF'` also give, `2>` like `2 >`, and `&!`,
    # which zsh reads as `&`, like `& !`, which both read as `&` and a `!` that negates the command after it.
    skeleton = re.sub(r"(?<!<)<<-", f"<<{TABS} ", QUOTING.sub(placeholder, line))
    skeleton = re.sub(r"(?<![^\s;&|()<>])(\d+)(?=[<>])", rf"\1{FD}", skeleton)
    skeleton = re.sub(r"(?<![&|<>])&!", f" {BANG} ", skeleton)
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


def brace_words(text: str, bash: bool) -> list[str] | None:
    """The words a brace group's text stands for as bash 3.2 (`bash`) or zsh reads it, or None when the group stays
    literal. bash pads no number, and a backslash a letter sequence makes escapes the next character, so it drops it;
    zsh pads each number, its sign included, to the width of the first bound, else the second, else the step, that
    starts with a zero, as `05`, `-0` and `0` do, and a negative step turns the order around. ValueError past
    EXPANSION_LIMIT words, or where zsh may drop the braces of another group holding `..`, as it does for `{1..}` or a
    step of 0, which the audit does not follow."""
    match = (BASH_SEQUENCE if bash else ZSH_SEQUENCE).fullmatch(text)
    if match is None:
        if COMMA.search(text):
            return COMMA.split(text)
        if not bash and ".." in text:
            raise ValueError("zsh may read a brace group holding .. apart")
        return None
    if match[1] is None:
        first, last = match.group(3, 4) if bash else match.group(4, 5)
        return ["" if bash and value == "\\" else value for value in sequence(ord(first), ord(last), 1, chr)]
    step = 1 if bash or match[3] is None else int(match[3])
    if step == 0:
        raise ValueError("zsh reads a brace sequence with a step of 0 apart")
    padded = [] if bash else [number for number in match.group(1, 2, 3) if number and re.match(r"-?0", number)]
    width = len(padded[0]) if padded else 0
    found = sequence(int(match[1]), int(match[2]), abs(step), lambda value: f"{value:0{width}d}")
    return found[::-1] if step < 0 else found


def sequence(start: int, end: int, step: int, word: Callable[[int], str]) -> list[str]:
    """A brace sequence's words, from start to end; ValueError past EXPANSION_LIMIT words."""
    values = range(start, end + 1, step) if start <= end else range(start, end - 1, -step)
    if len(values) > EXPANSION_LIMIT:
        raise ValueError(f"a brace sequence passes {EXPANSION_LIMIT} words")
    return [word(value) for value in values]


def expansions(word: str, bash: bool) -> list[str]:
    """A word after brace expansion as bash 3.2 (`bash`) or zsh reads it; ValueError past EXPANSION_LIMIT words or
    where the audit does not follow the reading (brace_words)."""
    for match in BRACE.finditer(word):
        parts = brace_words(match[1], bash)
        if parts is None:
            continue
        found = []
        for part in parts:
            found += expansions(word[:match.start()] + part + word[match.end():], bash)
            if len(found) > EXPANSION_LIMIT:
                raise ValueError(f"a brace expansion passes {EXPANSION_LIMIT} words")
        return found
    return [word]


def readings(word: str, shells: tuple[bool, ...] = (True, False)) -> list[str]:
    """The words a word may stand for after brace expansion, in bash 3.2's reading (True), zsh's (False) or each: the
    word itself for a reading the audit does not follow."""
    found = []
    for bash in shells:
        try:
            found += expansions(word, bash)
        except ValueError:
            found.append(word)
    return list(dict.fromkeys(found))


def changed_folder(folder: str | None, words: list[str], workspace: Path) -> str | None:
    """The workspace folder after `cd`; None when the log cannot tell it (home, the previous folder, a variable or a
    glob, or a second operand, which zsh puts in place of the first in the folder's name and bash 3.2 ignores) or it
    leaves the workspace, where the host may reset it."""
    index = 1
    while index < len(words) and words[index].startswith("-") and words[index] != "-":
        index += 1
        if words[index - 1] == "--":
            break
    operands = words[index:] or ["~"]
    target = operands[0]
    if (len(operands) > 1 or target == "-" or target.startswith("~") or LIVE_DOLLAR.search(target)
            or GLOB.search(target) or (folder is None and not target.startswith("/"))):
        return None
    target = literal(target)
    return workspace_path(target if target.startswith("/") else f"{folder}/{target}", workspace)


def wrapped(words: list[str]) -> tuple[list[str], bool | None]:
    """The command under wrappers such as `env`, `timeout`, `command` or `uv run`, and whether it runs in the shell
    itself (True), as a program apart from it (False), as a wrapper or /usr/bin/command runs it, or either (None): bash's
    `command` runs a command of the shell's own in the shell, zsh's runs a program by that name, and `builtin` runs
    only the shell's own commands. `command -v` and `command -V` only describe theirs. zsh's MODIFIERS run the command
    after them, which bash does not find, so it may not run."""
    inside: bool | None = True
    while words:
        name = program(words[0])
        if words[0] in MODIFIERS:
            words, inside = words[1:], both(inside, None)
            continue
        if name in PREFIXES:
            index = 1
            while index < len(words) and words[index].startswith("-"):
                if "v" in words[index].lower():
                    return words, inside
                index += 1
            words, inside = words[index:], both(inside, None) if words[0] in PREFIXES else False
            continue
        if name in RUNNERS and words[1:2] == ["run"]:
            index = 2
        elif name in WRAPPERS:
            index = 1
        else:
            return words, inside
        while index < len(words) and (words[index].startswith("-") or (name == "env" and "=" in words[index])):
            index += 2 if words[index] in WRAPPER_VALUES else 1
        words, inside = words[index + (name == "timeout"):], False
    return words, inside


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


def exec_command(words: list[str]) -> list[str]:
    """The command `exec` runs in the shell's place, past its options `-c`, `-l` and `-a NAME`; empty when it only
    sets redirections for the rest of the shell."""
    index = 1
    while index < len(words) and words[index].startswith("-"):
        if words[index] == "--":
            return words[index + 1:]
        index += 2 if words[index].endswith("a") else 1
    return words[index:]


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


def program(word: str) -> str:
    """The program a command word names, as the audit knows it: its name past any folder, with gawk, mawk and nawk read
    as awk and gsed as sed."""
    name = PurePosixPath(word).name
    return VARIANTS.get(name, name)


def hidden(command: Command) -> bool:
    """Whether a command runs code or writes files the audit does not follow, names a file through a variable, or is
    awk or sed whose program the audit cannot read or may do more than print (scripted)."""
    words = command.words
    name = program(words[0])
    named = words[1:] if name in FILE_COMMANDS else []
    if any(EXPANDS.search(word) for word in [*named, *command.inputs, *command.outputs, *command.touched]):
        return True
    if name == "find":
        return not FIND_ACTIONS.isdisjoint(words)
    if name == "git":
        index = git_command(words)
        return index is not None and words[index] in GIT_WRITES
    if name in SCRIPTED:
        return scripted(words) is not False
    match = INTERPRETER.fullmatch(name)
    return name in OPAQUE_COMMANDS or bool(match and inline_script(match["name"], words[1:]))


def scripted(words: list[str]) -> bool | None:
    """Whether awk's or sed's program may do more than print what it reads: for awk, run a command, read input or a
    file, pipe, write to a file or change the files it reads (AWK_EFFECTS), outside strings, regular expressions and
    comments; for sed, write, read or run with `w`, `W`, `r`, `R` or `e`, as a command or a flag, outside its patterns
    and replacements. None where the audit cannot read the program, and False for any other command."""
    name = program(words[0])
    if name == "awk":
        text = awk_parts(words)[0]
        return None if text is None else AWK_EFFECTS.search(awk_code(text)) is not None
    if name == "sed":
        scripts = sed_parts(words)[0]
        return None if scripts is None else any(re.search(r"[wWrRe]", sed_code(script)) for script in scripts)
    return False


def printed(words: list[str]) -> tuple[bool | None, bool | None]:
    """Whether a read command reads the files it names, and whether what it prints shows what it reads, where the audit
    can tell (None where not). Any other than awk and sed does both, but head and tail show nothing for a count of
    zero. awk whose rules are all BEGIN rules and functions reads no input, unless its program may do more than print
    (scripted), as `getline` or `system` may read it; awk that may stop or turn to other input first (AWK_STOPS)
    outside END rules may read none of its operands, and sed that may quit with `q` or `Q` may stop before its later
    ones. awk shows what it reads where every other rule prints each record as read, with `print` and no pattern; sed
    where it only prints, with `p`, and prints each line as read, without `-n`, or picks lines only by number. A pattern
    picks the lines either prints, as grep does, and a program that may do more than print may show them elsewhere or
    not."""
    name = program(words[0])
    if name not in SCRIPTED:
        return True, None if name in READ_VALUES and any(map(ZERO_COUNT.fullmatch, words[1:])) else True
    effects = scripted(words)
    if name == "sed":
        scripts, _, _, quiet = sed_parts(words)
        if scripts is None:
            return None, None
        code = " ".join(sed_code(script) for script in scripts)
        letters = set(re.findall("[A-Za-z]", code))
        shows = not effects and letters <= {"p"} and (not quiet or "p" in letters and "_" not in code)
        return None if letters & {"q", "Q"} else True, shows or None
    text = awk_parts(words)[0]
    rules = None if text is None else awk_rules(awk_code(text))
    if rules is None:
        return None, None
    main = [(head, action) for head, action in rules if head != "END" and not AWK_BEGIN.fullmatch(head)]
    if not main and all(head != "END" for head, _ in rules):
        return None if effects else False, None
    if any(AWK_STOPS.search(f"{head} {action or ''}") for head, action in rules if head != "END"):
        return None, None
    shows = not effects and bool(main) and all(not head and AWK_PRINT.fullmatch(action or "") for head, action in main)
    return True, shows or None


def awk_code(text: str) -> str:
    """awk program text with its comments blanked, each backslash-newline a space and each string and regular
    expression a placeholder word, so that a pattern made of one still reads as a pattern. A `/` after an operand, past
    blanks and backslash-newlines, is a division, and one anywhere else, as at a line's start or after `print`, starts a
    regular expression. A comment ends with its line, even one that ends in a backslash."""
    text, code, index, operand = literal(text), [], 0, False
    while index < len(text):
        char = text[index]
        pattern = {'"': AWK_STRING, "/": None if operand else AWK_REGEX}.get(char, AWK_WORD)
        token = pattern and pattern.match(text, index)
        if char == "#":
            end = text.find("\n", index)
            code.append(" ")
            index = len(text) if end < 0 else end
        elif text.startswith("\\\n", index):
            code.append(" ")
            index += 2
        elif token:
            code.append(token[0] if pattern is AWK_WORD else " _ ")
            index, operand = token.end(), pattern is not AWK_WORD or token[0] not in AWK_KEYWORDS
        else:
            code.append(char)
            index += 1
            operand = char in ")]$." or operand and char in " \t"
    return "".join(code)


def awk_rules(code: str) -> list[tuple[str, str | None]] | None:
    """An awk program's rules as awk_code gives it: each pattern, empty for none, and the action it runs, None for a
    rule with a pattern only. A pattern ends at a newline or a `;`, but a function's head runs on to its body. None
    where the braces do not balance."""
    rules, head, action, depth = [], "", "", 0
    for char in code:
        if depth:
            depth += {"{": 1, "}": -1}.get(char, 0)
            if depth:
                action += char
            else:
                rules.append((head.strip(), action))
                head = action = ""
        elif char == "{":
            depth = 1
        elif char == "}":
            return None
        elif char == ";" or char == "\n" and not re.match(r"\s*func(?:tion)?\s", head):
            if head.strip():
                rules.append((head.strip(), None))
            head = ""
        else:
            head += char
    if head.strip():
        rules.append((head.strip(), None))
    return None if depth else rules


def sed_code(script: str) -> str:
    """A sed script with each regular expression address a placeholder word and each `s` and `y` command cut to its
    letter and its flags."""
    return SED_TEXT.sub(lambda match: f" {match[1]} " if match[1] else " _ ", literal(script))


def awk_parts(words: list[str]) -> tuple[str | None, list[str]]:
    """awk's program text and the operands it may read as files. Options end at the first operand or `--`, and `-F`
    and `-v` take a value, in the same word or the next. The text is None where the program comes from a file (`-f`)
    or an option the audit does not know, such as gawk's `-i` or `--source=`, which other awks may ignore: then every
    operand may be a file."""
    index, known = 1, True
    while index < len(words) and words[index].startswith("-") and words[index] != "-":
        word = words[index]
        index += 1
        if word == "--":
            break
        if word[:2] in ("-F", "-v", "-f"):
            if len(word) == 2:
                index += 1
            known = known and word[:2] != "-f"
        else:
            known = False
    operands = words[index:]
    return (operands[0], operands[1:]) if known and operands else (None, operands)


def sed_parts(words: list[str]) -> tuple[list[str] | None, list[str], bool, bool]:
    """sed's scripts, the files it names, whether it edits them in place and whether `-n` turns its printing off.
    Scripts come from `-e` and GNU sed's `--expression`, else from the first operand; they are None where one comes
    from a file or an option the audit does not know, and then every operand may be a file. BSD sed, which macOS has,
    refuses long options, `-s` and `-z`, which GNU sed, as `gsed`, knows. Right after an `-i` or `-I` option, an empty
    word or one starting with `.` is BSD sed's backup suffix."""
    gnu = PurePosixPath(words[0]).name == "gsed"
    flags = SED_FLAGS | GNU_SED_FLAGS if gnu else SED_FLAGS
    scripts, operands, known, edits, quiet, index = [], [], True, False, False, 1
    while index < len(words):
        word, index = words[index], index + 1
        name, given, value = word.partition("=")
        if word == "--":
            operands += words[index:]
            break
        if word == "-" or not word.startswith("-"):
            operands.append(word)
            continue
        known = known and (gnu or not word.startswith("--"))
        if name in ("--expression", "--file"):
            if not given:
                value, index = words[index] if index < len(words) else "", index + 1
            scripts.append(value)
            known = known and name == "--expression"
        elif name == "--in-place":
            edits = True
        elif word.startswith("--"):
            known, quiet = known and word in SED_LONG, quiet or word in ("--quiet", "--silent")
        else:
            for position in range(1, len(word)):
                letter, rest = word[position], word[position + 1:]
                if letter in "ef":
                    if not rest:
                        rest, index = words[index] if index < len(words) else "", index + 1
                    scripts.append(rest)
                    known = known and letter == "e"
                    break
                if letter in "iI":
                    edits = True
                    if not rest and index < len(words) and words[index][:1] in ("", "."):
                        index += 1
                    break
                known, quiet = known and letter in flags, quiet or letter == "n"
    if not known:
        return None, operands, edits, quiet
    return (scripts, operands, edits, quiet) if scripts else (operands[:1], operands[1:], edits, quiet)


def continued(line: str) -> bool:
    """Whether a line ends in an escaped newline: an odd run of backslashes."""
    return (len(line) - len(line.rstrip("\\"))) % 2 == 1


def body_line(line: str, lines: Iterator[str], body: tuple[str, bool, bool]) -> tuple[bool, bool]:
    """Read one heredoc body line, after joining escaped newlines in a plain body: whether it is the line that ends the
    body, and whether it runs command substitution."""
    delimiter, tabs, expanding = body
    while expanding and continued(line):
        line = line[:-1] + next(lines, "")
    if (line.lstrip("\t") if tabs else line) == delimiter:
        return True, False
    return False, expanding and substitutes(line)


def command_line(line: str, lines: Iterator[str]) -> tuple[str, bool, bool]:
    """A command line read on to where the shell ends it: past escaped newlines, the newlines inside quotes and
    expansions, and the bodies of heredocs opened inside an expansion. Returns the line with its comment cut and each
    outermost expansion replaced by MASK; whether the shell runs commands to expand it; and whether every quote and
    expansion closed before the script ended. A comment starts at a `#` outside quoting that starts a word, and ends at
    its newline, even after a backslash."""
    out: list[str] = []
    stack: list[list] = []  # [kind, where it starts in out, open parentheses]
    pending: list[tuple[str, bool, bool]] = []  # heredocs opened inside an expansion, whose bodies follow its line
    index, starts, runs = 0, True, False

    def enter(kind: str, width: int) -> None:
        nonlocal index, starts, runs
        stack.append([kind, len(out), 1])
        out.append(line[index:index + width])
        index, starts, runs = index + width, False, runs or kind in RUNS

    def leave() -> None:
        nonlocal index, starts
        begun = stack.pop()[1]
        out.append(line[index])
        index, starts = index + 1, False
        if not any(kind in EXPANSIONS for kind, _, _ in stack):
            out[begun:] = [MASK]

    def keep(width: int = 1, starting: bool = False) -> None:
        nonlocal index, starts
        out.append(line[index:index + width])
        index, starts = index + width, starting

    while True:
        if index == len(line):
            if not stack:
                return "".join(out), runs, True
            out.append("\n")
            following, starts = next(lines, None), True
            while following is not None and pending:
                ended, body_runs = body_line(following, lines, pending[0])
                if ended:
                    pending.pop(0)
                runs = runs or body_runs
                following = next(lines, None)
            if following is None:
                return "".join(out), runs, False
            line, index = following, 0
            continue
        kind, char = stack[-1][0] if stack else None, line[index]
        if kind == "'":
            if char == "'":
                stack.pop()
            keep()
        elif char == "\\":
            if index == len(line) - 1:
                line = line[:index] + next(lines, "")  # an escaped newline joins the next line
            else:
                keep(2)
        elif kind == "`":
            if char == "`":
                leave()
            else:
                keep()
        elif char == "`":
            enter("`", 1)
        elif line.startswith("$(", index):
            enter("$((" if line.startswith("$((", index) else "$(", 2)
        elif kind == '"':
            if char == '"':
                stack.pop()
            keep()
        elif char == "#" and starts:
            index = len(line)
        elif char in "'\"":
            stack.append([char, len(out), 0])
            keep()
        elif char in "<>" and line.startswith("(", index + 1):
            enter(char + "(", 2)
        elif char == "(" and kind is None and ARRAY.search("".join(out)):
            enter("=(", 1)
        elif kind is not None and char in "()":
            stack[-1][2] += 1 if char == "(" else -1
            if stack[-1][2]:
                keep(starting=True)
            else:
                leave()
        elif kind in RUNS and line.startswith("<<<", index):
            keep(3, starting=True)
        elif kind in RUNS and (match := HEREDOC.match(line, index)):
            pending.append((literal(QUOTING.sub(unquote, match[2])), match[1] == "-",
                            not re.search(r"['\"\\]", match[2])))
            keep(len(match[0]))
        else:
            keep(starting=char in WORD_BREAKS)


def lexed(script: str) -> tuple[list[tuple[str, bool]], bool, bool]:
    """A script's words and operators, each with whether it held quoting, with `&!` where zsh reads it and NEWLINE
    closing each line that ends a command; whether the shell runs commands to expand part of it; and whether the audit
    read all of it, which a line that does not split, or a quote, expansion or heredoc body the script never ends,
    prevents.

    Heredoc bodies follow their line in order. A plain body joins escaped newlines and runs command substitution; a
    body whose delimiter is quoted keeps both literal.
    """
    tokens, substituted, bodies = [], False, []
    lines = iter(script.split("\n"))
    for line in lines:
        if bodies:
            ended, runs = body_line(line, lines, bodies[0])
            if ended:
                bodies.pop(0)
            substituted = substituted or runs
            continue
        line, runs, closed = command_line(line, lines)
        substituted = substituted or runs
        if not closed or (parsed := shell_words(line)) is None:
            return tokens, substituted, False
        found = [(part, quoted) for word, quoted in zip(*parsed)
                 for part in (OPERATOR.findall(word) if word and set(word) <= set("();<>|&") else
                              ["&!"] if word == BANG else [word])]
        for (operator, _), (target, quoted) in zip(found, found[1:]):
            if operator in ("<<", "<<-") and target not in BOUNDARIES:
                bodies.append((literal(target), operator == "<<-", not quoted))
        tokens += found
        if tokens and tokens[-1][0] not in ("&&", "||", "|", "|&"):
            tokens.append((NEWLINE, False))
    return tokens, substituted, not bodies


def merged(part: Simple | Compound) -> Simple | Compound:
    """A pipeline stage `|&` joins to the next: after its own redirections, its standard error goes where its standard
    output does, as a copy in bash, and in zsh to each place that takes standard output, the pipe among them."""
    redirect = part.redirect if isinstance(part, Compound) else part
    joined = redirect._replace(stderr=redirect.stdout,
                               errs=(*redirect.errs, *(("1", *redirect.outs) if redirect.outs else (redirect.stdout,))))
    return part._replace(redirect=joined) if isinstance(part, Compound) else joined


def closes(word: str) -> bool:
    """Whether zsh reads the `}` a word ends with as the end of a group, as in `a}`, `}}` or `${x}}`, though not `{a}`
    or `x{}`: unquoted, with no `{` before it in the word left open. zsh refuses one that ends no group."""
    depth = 0
    for char in re.sub(f"{ESC}.", "", word[:-1], flags=re.DOTALL):
        depth = depth + 1 if char == "{" else max(depth - (char == "}"), 0)
    return word.endswith("}") and not word.endswith(ESC + "}") and depth == 0


def structure(tokens: list[tuple[str, bool]]) -> tuple[list[Pipeline], bool]:
    """A script's top-level pipelines, and whether the audit followed all of it. It stops at syntax it does not follow,
    such as `case` or a function, at syntax bash 3.2 refuses, such as an empty body, a separator no command comes
    before, a list that ends after `&&` or `||`, `;;` outside `case` or a redirection without a file, and at syntax bash
    and zsh read apart: `&!` before a command, which bash reads as `&` and a `!` that negates it, a `}` that ends a word
    (closes), which zsh reads as the end of a group, a descriptor move such as `>&3-`, and a word that follows a
    pipeline, as zsh reads the glob qualifier in `*(om[1])`, where it drops that pipeline. It keeps the pipelines before
    where it stops. `&` sends the whole and-or list before it to the background, as one pipeline holding a Compound of
    kind `&`, and so does `&!`."""
    disowned = {index for index, (text, _) in enumerate(tokens) if text == "&!"}
    tokens, position = [(ZSH_OPERATORS.get(text, text), quoted) for text, quoted in tokens], 0

    def peek(*words: str) -> bool:
        return position < len(tokens) and not tokens[position][1] and tokens[position][0] in words

    def take() -> str:
        nonlocal position
        if position == len(tokens):
            raise Lost
        position += 1
        return tokens[position - 1][0]

    def word() -> str:
        """The next token as a word, which a `}` that zsh reads as the end of a group (closes) may not end."""
        token = take()
        if closes(token):
            raise Lost  # bash reads the `}` as part of the word
        return token

    def series(closers: frozenset[str], found: list[Pipeline]) -> list[Pipeline]:
        op, begun = ";", len(found)
        while position < len(tokens) and not peek(*closers):
            if peek(NEWLINE):
                take()
                continue
            if op == ";":
                begun = len(found)
            found.append(pipeline(op))
            if peek("&&", "||", ";"):
                op = take()
            elif peek("&"):
                negates = position in disowned and position + 1 < len(tokens) and not (
                        tokens[position + 1][0] in (NEWLINE, ")", *CLOSERS) and not tokens[position + 1][1])
                take()
                found[begun:] = [Pipeline(";", [Compound("&", found[begun:], Simple([], [], [], []))],
                                          background=True)]
                if negates:
                    raise Lost  # bash reads the `!` after `&` as negating the command after it
                op = ";"
            elif peek(NEWLINE):
                op = ";"
            elif position == len(tokens) or peek(*closers):
                return found
            else:
                found.pop()
                raise Lost  # a word the shell reads on, as zsh reads `*(om[1])` after a glob, or syntax both refuse
        if op in ("&&", "||"):
            raise Lost  # the list ends after `&&` or `||`
        return found

    def pipeline(op: str) -> Pipeline:
        negated = False
        while peek("!", "time"):
            negated ^= take() == "!"
        stages = [stage()]
        while peek("|", "|&"):
            if take() == "|&":
                stages[-1] = merged(stages[-1])
            stages.append(stage())
        return Pipeline(op, stages, negated)

    def stage() -> Simple | Compound:
        if peek("(", "{"):
            closer = ")" if take() == "(" else "}"
            return closed("(" if closer == ")" else "{", part(frozenset({closer})), closer)
        if peek("if"):
            take()
            body = part(frozenset({"then"}))
            while True:
                take()
                body += part(frozenset({"elif", "else", "fi"}))
                if not peek("elif"):
                    break
                take()
                body += part(frozenset({"then"}))
            if peek("else"):
                take()
                body += part(frozenset({"fi"}))
            return closed("if", body, "fi")
        if peek("while", "until", "for", "select"):
            body = []
            if take() in ("for", "select"):
                while not peek("do"):
                    word()
            else:
                body = part(frozenset({"do"}))
            take()
            return closed("loop", body + part(frozenset({"done"})), "done")
        if peek("case", "function", *CLOSERS):
            raise Lost
        return simple([])

    def part(closers: frozenset[str]) -> list[Pipeline]:
        """A list one of the closers ends, which bash refuses to find empty."""
        body = series(closers, [])
        if not body or not peek(*closers):
            raise Lost
        return body

    def closed(kind: str, body: list[Pipeline], closer: str) -> Compound:
        if not peek(closer):
            raise Lost
        take()
        redirect = simple([closer])
        if len(redirect.words) > 1:
            raise Lost
        return Compound(kind, body, redirect)

    def simple(words: list[str]) -> Simple:
        inputs, outputs, touched, fallible = [], [], [], False
        # Where each descriptor goes as bash reads the redirections, as Simple tells it; one the shell may not hold is
        # missing. zsh also sends standard output and error to each place a redirection of either names (`copies`).
        descriptors: dict[str, str | None] = {"0": "0", "1": "1", "2": "2"}
        copies: dict[str, list[str | None]] = {"1": [], "2": []}

        def send(descriptor: str, value: str | None) -> None:
            if descriptor in copies:
                copies[descriptor].append(value)

        while position < len(tokens) and tokens[position][0] not in BOUNDARIES:
            token = word()
            if token not in REDIRECTS and token not in FEEDS:
                words.append(token)
                continue
            if position == len(tokens) or tokens[position][0] in BOUNDARIES | REDIRECTS | FEEDS:
                raise Lost  # a redirection without a file, which both shells refuse
            if words and re.fullmatch(r"\{\w+\}", words[-1]):
                raise Lost  # zsh reads `{name}` before it as a descriptor it opens, bash as a word
            target, default = word(), "0" if token in FEEDS else "1"
            number = words.pop()[:-1] if words and words[-1].endswith(FD) else default
            if token in REDIRECTS and target.startswith("!"):
                raise Lost  # zsh reads `>!` as `>|`, bash a file named `!...`, so they read and write apart
            if token in (">&", "<&") and re.fullmatch(r"\d+-", target):
                raise Lost  # bash moves the descriptor; zsh writes to a file of that name, or refuses to read one
            if len(number) > 1:
                # zsh reads one digit as a descriptor, so `10>file` there is the word 10 and `>file` on the default
                # descriptor, which bash leaves alone: where that goes is unknown, and so is whether the command runs
                # as either shell reads it.
                words.append(number)
                fallible, descriptors[default] = True, None
                send(default, None)
                inputs += [target] if token in ("<", "<>") else []
            if token in (">&", "<&") and (target.isdigit() or target == "-"):
                # A copy of a descriptor, which may not be open unless it is a standard one or this command opened
                # it; `-` closes one.
                fallible = fallible or target.isdigit() and int(target) > 2 and target not in descriptors
                descriptors[number] = AWAY if target == "-" else descriptors.get(target)
                if token == ">&":
                    send(number, descriptors[number])
                continue
            if token in FEEDS:
                # Open for reading, or text: output written there never reaches the agent, and zsh may not count it
                # among the places it copies output to.
                descriptors[number] = FILE if token in ("<", "<>") and number == "0" else AWAY
                send(number, None)
            if token == "<&":
                fallible = True  # a word that names no descriptor, which the shell refuses
            elif token in ("<", "<>"):
                inputs += [target] if number == "0" else []
                touched += [target] if token == "<>" else []
            elif token in REDIRECTS:
                outputs.append(target)
                # `&>`, `&>>` and `>&` with a file name send standard output and error there.
                value = device(target, descriptors)
                changed = ("1", "2") if token in ("&>", "&>>") or token == ">&" and number == "1" else (number,)
                for descriptor in changed:
                    descriptors[descriptor] = value
                    send(descriptor, value)
            fallible = fallible or token not in ("<<", "<<-", "<<<") and literal(target) not in SAFE_FILES
        if not (words or inputs or outputs or touched):
            raise Lost
        return Simple(words, inputs, outputs, touched, descriptors.get("1"), descriptors.get("2"), fallible,
                      descriptors.get("0"), tuple(copies["1"]), tuple(copies["2"]))

    found: list[Pipeline] = []
    try:
        series(frozenset(), found)
    except Lost:
        return found, False
    return found, position == len(tokens)


class Shell:
    """A Bash call's shell as the audit follows it: its folder (None when unknown), whether it surely ended with status
    zero (`ended_zero`; while a subshell is followed, whether that subshell did), whether `set -e` may be on, whether
    globs may stay as written (`noglob`), whether `set -e` may have stopped it after a command that may have failed
    (`tripped`) or `exit` or `exec` may have (`stopped`), whether its commands run apart from what the log shows (in the
    background, or in a call whose status proves nothing), whether part of it is opaque, and the commands it ran. `out`
    and `err` say whether what the commands being followed write to their standard output and error reaches the agent
    (None when unknown): a pipe, a compound command's redirections and `exec` with only redirections change them;
    `piped_out` and `piped_err` say whether it may pass through a pipe on the way, whose later stages may drop part of
    it. `unmatched` says the call's result notes that a glob matched no file or that no `]` closed one, or may have lost
    that note, and `extra` that its redirections name a descriptor beyond the standard three, which a program may write
    to."""

    def __init__(self, folder: str | None, workspace: Path, succeeded: bool, apart: bool = False,
                 unmatched: bool = True, extra: bool = False):
        self.folder, self.workspace, self.apart, self.unmatched, self.extra = folder, workspace, apart, unmatched, extra
        self.errexit = self.noglob = self.tripped = self.stopped = self.opaque = False
        self.ended_zero, self.out, self.err = succeeded, None if apart else True, None if apart else True
        self.piped_out = self.piped_err = False
        self.commands: list[Command] = []

    def target(self, descriptor: str | None) -> bool | None:
        """Whether output sent where Simple says reaches the agent."""
        return {"1": self.out, "2": self.err, AWAY: False}.get(descriptor) if descriptor is not None else None

    def piped(self, descriptor: str | None) -> bool:
        """Whether output sent where Simple says passes through a pipe."""
        return {"1": self.piped_out, "2": self.piped_err}.get(descriptor, False)

    def saved(self) -> tuple:
        """What a subshell keeps to itself."""
        return (self.folder, self.errexit, self.noglob, self.tripped, self.stopped, self.apart, self.ended_zero,
                self.out, self.err, self.piped_out, self.piped_err)

    def restore(self, saved: tuple) -> None:
        (self.folder, self.errexit, self.noglob, self.tripped, self.stopped, self.apart, self.ended_zero, self.out,
         self.err, self.piped_out, self.piped_err) = saved

    def merge(self, saved: tuple) -> None:
        """After a stage that may have run in this shell or in a subshell: a folder or output it may have changed is
        unknown, and a `set -e` or `noglob` it may have turned on, a stop it may have made or a pipe its output may
        pass through stays possible."""
        folder, errexit, noglob, tripped, stopped, self.apart, self.ended_zero, out, err, piped_out, piped_err = saved
        self.folder = folder if self.folder == folder else None
        self.errexit, self.noglob = self.errexit or errexit, self.noglob or noglob
        self.tripped = self.tripped or tripped
        self.stopped = self.stopped or stopped
        self.out, self.err = (out if self.out == out else None), (err if self.err == err else None)
        self.piped_out, self.piped_err = self.piped_out or piped_out, self.piped_err or piped_err
        self.opaque = self.opaque or self.folder is None


def both(first: bool | None, second: bool | None) -> bool | None:
    """Three-valued and: False when either is False, True when both are True, else None (unknown)."""
    return False if first is False or second is False else True if first and second else None


def either(first: bool | None, second: bool | None) -> bool | None:
    """Three-valued or: True when either is True, False when both are False, else None (unknown)."""
    return True if first or second else False if first is False and second is False else None


def reaches(shell: Shell, bash: str | None, zsh: tuple[str | None, ...], feeds: bool = False) -> bool | None:
    """Whether what a command writes to one of its descriptors reaches the agent: bash sends it where the last of the
    command's redirections of it says (`bash`), and zsh, where they name several places (`zsh`), to each, the pipe
    among them when the command feeds one (`feeds`), which shell.out stands for while it does. None where the two
    disagree."""
    first = shell.target(bash)
    if not zsh:
        return first
    second: bool | None = False
    for descriptor in (("1",) if feeds else ()) + zsh:
        second = either(second, shell.target(descriptor))
    return first if first == second else None


def through_pipe(shell: Shell, bash: str | None, zsh: tuple[str | None, ...], feeds: bool = False) -> bool:
    """Whether what a command writes to one of its descriptors may pass through a pipe on the way, in either shell's
    reading as reaches() follows it."""
    return any(shell.piped(descriptor) for descriptor in (bash, *(("1",) if feeds and zsh else ()), *zsh))


def runs(op: str, status: bool | None, context: bool | None) -> bool | None:
    """Whether a pipeline runs after one whose status was `status` (True zero, False non-zero, None unknown), in a
    list that runs (True) or may (None): True surely, None maybe, False never."""
    if op == ";":
        own = True
    elif status is None:
        own = None
    else:
        own = status if op == "&&" else not status
    return both(own, context)


def proven(pipes: list[Pipeline]) -> set[int]:
    """The pipelines a list that ended with status zero ran with status zero, unless `exit` or `exec` ended it first:
    its last, unless `||` may have skipped it, and each before it that `&&` joined. A negated or background pipeline
    proves nothing."""
    found = set()
    for index in range(len(pipes) - 1, -1, -1):
        if pipes[index].op == "||" or pipes[index].negated or pipes[index].background:
            break
        found.add(index)
        if pipes[index].op != "&&":
            break
    return found


def command_words(words: list[str]) -> tuple[list[str], bool | None, bool]:
    """A simple command's words as it runs, after leading assignments, brace expansion and wrappers; where it runs, as
    wrapped tells; and whether bash 3.2 and zsh expand its brace groups alike, as the audit follows them. Where they do
    not, the words stay as written."""
    while words and ASSIGNMENT.fullmatch(words[0]):
        words = words[1:]
    try:
        bash, zsh = ([part for word in words for part in expansions(word, reading)] for reading in (True, False))
    except ValueError:
        return *wrapped(words), False
    return (*wrapped(zsh), True) if bash == zsh else (*wrapped(words), False)


def patterned(word: str) -> bool:
    """Whether a word holds a live glob: `*`, `?` or `[`, which zsh reads as a pattern in any word but `[` alone, and
    which fails there as a bad pattern where no `]` closes it."""
    return word != "[" and GLOB.search(word) is not None


def may_skip(shell: Shell, part: Simple | Compound) -> bool:
    """Whether the shell may not run a command it reaches as written: one of its redirections may fail, or a simple
    command's words hold a glob that may have matched no file, or that no `]` closes, after which zsh skips the command,
    unless the call's result shows none did: the shell's note says one did, or the CLI cut the output, or the note went
    where the shell's standard error went then, which the agent may not see, or see only in part through a pipe. A glob
    may also stay as written, which fails a read, where `set -f` or another command may have turned globs off."""
    if isinstance(part, Compound):
        return part.redirect.fallible
    unsure = shell.unmatched or shell.err is not True or shell.piped_err or shell.noglob
    return part.fallible or unsure and any(patterned(word) for word in command_words(part.words)[0])


def read_files(words: list[str]) -> list[str]:
    """The files a read command reads, `-` for standard input, which it reads where it names none: sed's and awk's
    operands as sed_parts and awk_parts tell them, none for awk that reads no input (printed), and any other's words
    that are no option nor the value of one in READ_VALUES."""
    name = program(words[0])
    if name == "sed":
        files = sed_parts(words)[1]
    elif name == "awk":
        files = awk_parts(words)[1]
        if printed(words)[0] is False:
            return []
    else:
        values, files, skip = READ_VALUES.get(name, frozenset()), [], False
        for word in words[1:]:
            if skip:
                skip = False
            elif word in values:
                skip = True
            elif not word.startswith("-") or word == "-":
                files.append(word)
    return files or ["-"]


def passes(part: Simple | Compound) -> bool | None:
    """Whether a pipeline stage passes the text piped into it on to its standard output: a read, a sort or a cut does,
    whole or in part, unless it names a file to read instead or reads none, a search or a count takes it, and what any
    other command does with it is unknown, as it is for awk or sed whose program may show something else (printed) and
    for a sort or uniq that writes to a file (output_files). One whose own redirection gives it another input may not:
    bash reads that instead, zsh the pipe and then that."""
    if isinstance(part, Compound):
        return None
    words = command_words(part.words)[0]
    name = program(words[0]) if words else None
    if name in FILTERS:
        return False
    if name not in PASSES or part.stdin != "0" or output_files(words):
        return None
    files = ["-"] if name in STDIN_ONLY else read_files(words) if name in READ_COMMANDS else [
        word for word in words[1:] if not word.startswith("-")] or ["-"]
    return False if not files else True if "-" in files and printed(words) == (True, True) else None


def output_files(words: list[str]) -> list[tuple[str, bool]]:
    """(file, whether it surely is written) for each file sort or uniq writes instead of its standard output: each
    that sort's `-o` or `--output`, or a prefix of it such as `--out`, names, of which BSD sort writes the last, and
    uniq's second operand, which it writes only where it has no third and the audit knows each option before it. BSD
    uniq, which macOS has, reads a `+` and a digit before its first operand as an option, as in `+1`."""
    name = program(words[0])
    if name not in OUTPUT_VALUES:
        return []
    values, found, operands, known, index = OUTPUT_VALUES[name], [], [], True, 1
    while index < len(words):
        word, index = words[index], index + 1
        option, given, value = word.partition("=")
        if word == "--":
            operands += words[index:]
            break
        if name == "uniq" and not operands and re.match(r"\+\d", word):
            continue
        if word == "-" or not word.startswith("-"):
            operands.append(word)
        elif word.startswith("--"):
            if name == "sort" and len(option) > 2 and "--output".startswith(option):
                if not given:
                    value, index = words[index] if index < len(words) else "", index + 1
                found.append(value)
            known = known and bool(given)
        else:
            for position, letter in enumerate(word[1:], 2):
                if letter in values:
                    value = word[position:]
                    if not value:
                        value, index = words[index] if index < len(words) else "", index + 1
                    found += [value] if letter == "o" else []
                    break
    if name == "uniq":
        return [(path, known and len(operands) == 2) for path in operands[1:2]]
    return [(path, number == len(found) - 1) for number, path in enumerate(found)]


def copied(shell: Shell, part: Simple | Compound) -> bool | None:
    """Whether a pipeline stage also shows the text piped into it to the agent: `tee` through a file that copies its
    standard error, or perhaps one that copies another descriptor than standard output, where it reads the pipe;
    perhaps awk or sed whose program may do more than print (scripted), or a known program whose words name a
    descriptor file or copy a descriptor (ELSEWHERE); and perhaps a compound command or a program the audit does not
    know, through its standard error or a descriptor beyond the standard three that the call opened."""
    words = [] if isinstance(part, Compound) else command_words(part.words)[0]
    name = program(words[0]) if words else None
    if isinstance(part, Compound) or name is not None and name not in PASSES | FILTERS:
        redirect = part.redirect if isinstance(part, Compound) else part
        return None if shell.extra else both(None, reaches(shell, redirect.stderr, redirect.errs))
    if name != "tee":
        return False if name is None or scripted(words) is False and not any(
            ELSEWHERE.search(literal(word)) for word in words[1:]) else None
    found: bool | None = False
    for word in words[1:]:
        descriptor = descriptor_file(word)
        if descriptor == "2":
            found = either(found, reaches(shell, part.stderr, part.errs))
        elif descriptor not in (None, "1"):
            found = either(found, None)
    return found if part.stdin == "0" else both(found, None)


def onward(shell: Shell, stages: list[Simple | Compound], succeeded: bool) -> bool | None:
    """Whether text piped into the first of these pipeline stages reaches the agent: a stage passes it on through its
    standard output, which goes to the next stage, the last to the pipeline's own, as reaches() follows it, and a stage
    may show it besides (copied). A stage the shell may not have run passes nothing; `succeeded` says the last one
    ran."""
    stage, rest = stages[0], stages[1:]
    redirect = stage.redirect if isinstance(stage, Compound) else stage
    context = shell.out
    if rest:
        shell.out = onward(shell, rest, succeeded)
    reach = either(both(passes(stage), reaches(shell, redirect.stdout, redirect.outs, bool(rest))),
                   copied(shell, stage))
    shell.out = context
    return both(reach, None) if may_skip(shell, stage) and not (succeeded and not rest) else reach


def option_name(word: str) -> str:
    """An option's name as zsh reads it, ignoring case and underscores."""
    return word.replace("_", "").lower()


def set_options(words: list[str]) -> Iterator[tuple[bool, str, str | None]]:
    """The option clusters a `set` command gives: whether one turns options on (`-`) or off (`+`), its letters, and
    the option's name an `o` among them takes as the next word, unless that starts with `-` or `+`. `set` takes
    options up to its first word that is no cluster of option letters, such as `--`, `-` or an operand."""
    index = 1
    while index < len(words) and CLUSTER.fullmatch(words[index]):
        letters, on, name = words[index][1:], words[index].startswith("-"), None
        index += 1
        if "o" in letters and index < len(words) and words[index][:1] not in ("-", "+"):
            name, index = words[index], index + 1
        yield on, letters, name


def errexit(words: list[str], current: bool) -> bool:
    """Whether `set -e` may be on after an OPTION_SETTERS command, given whether it may have been before. Both shells
    turn it on with `set -e` or `set -o errexit` and off with `set +e` or `set +o errexit`, as set_options reads them.
    zsh also reads other spellings of the name, such as `ERR_EXIT` or `noerrexit`, its `setopt` and `unsetopt` may
    match option names by pattern, and bash's `shopt -o` sets it too: each of these may turn it on, never surely
    off."""
    names = ("errexit", "noerrexit")
    if words[0] != "set":
        return current or words[0] != "shopt" or any(option_name(word) in names for word in words[1:])
    for on, letters, name in set_options(words):
        if "e" in letters:
            current = on
        if name is not None and option_name(name) in names and on == (option_name(name) == "errexit"):
            current = True
        elif name == "errexit":
            current = False
    return current


def noglob(words: list[str], current: bool) -> bool:
    """Whether globs may stay as written after an OPTION_SETTERS command, given whether they may have before: bash's
    `set -f`, zsh's `set -F`, `set -o noglob` and zsh's `set +o glob`, as set_options reads them, turn globs off, and so
    may zsh's `setopt` and `unsetopt`, which may match option names by pattern, and bash's `shopt -o noglob`. The audit
    never takes globs as surely back on."""
    if words[0] != "set":
        return current or words[0] != "shopt" or any(option_name(word) == "noglob" for word in words[1:])
    for on, letters, name in set_options(words):
        current = (current or on and not {"f", "F"}.isdisjoint(letters)
                   or name is not None and option_name(name) == ("noglob" if on else "glob"))
    return current


def change_folder(shell: Shell, words: list[str], ran: bool | None, current: bool | None) -> bool | None:
    """Follow a `cd` that runs in this shell (`current` True), a subshell (False) or either (None). One the call may
    have skipped or that may have run in a subshell, or one into a folder the workspace does not hold, which may have
    failed, leaves the folder unknown unless it names the folder the shell is in. True when it surely moved into a
    workspace folder."""
    if current is False:
        return None
    ran = ran if current else both(ran, None)
    target = changed_folder(shell.folder, words, shell.workspace)
    there = target is not None and (shell.workspace / target).is_dir()
    if ran or not (there and target == shell.folder):
        shell.folder = target if ran and there else None
    shell.opaque = shell.opaque or shell.folder is None
    return True if ran and there else None


def follow_command(shell: Shell, part: Simple, words: list[str], ran: bool | None, succeeded: bool, piped: bool,
                   feeds: bool) -> bool | None:
    """Record a command the shell runs as `words` names it, and return its status where its name tells it: `true`
    and `:` that surely ran succeeded and `false` failed. `feeds` says a pipe takes its standard output."""
    command = Command(shell.folder, words, piped, part.inputs, part.outputs, part.touched,
                      ran is True and not shell.apart, succeeded, reaches(shell, part.stdout, part.outs, feeds),
                      part.stdin)
    shell.opaque = shell.opaque or shell.folder is None or hidden(command)
    shell.commands.append(command)
    return {"true": True, ":": True, "false": False}.get(words[0]) if ran else None


def follow_simple(shell: Shell, part: Simple, ran: bool | None, succeeded: bool, piped: bool, current: bool | None,
                  failing: bool = False, feeds: bool = False) -> bool | None:
    """Follow a simple command that runs in this shell (`current` True), a subshell (False) or either (None), and
    return its status where the audit knows it, as follow_command does; a `cd` that surely moved into a workspace
    folder succeeds. A command the shell may skip, as may_skip tells, may not have run unless `succeeded` shows it did;
    for redirections without a command, zsh runs `cat`, or a pager for a lone input, where bash only opens the files.
    A command of the shell's own may run apart from the shell or not at all, as wrapped tells, and only zsh has
    `chdir`. `exit`, and `exec` with a command, may end the shell: `exec` runs its command in the shell's place, and
    without one keeps its redirections for the rest of the shell. A shell that ended with status zero ran no `exit`
    with another status: a nonzero number, or none right after `||` (`failing`), where it passes the failing status
    on. `pushd` and `popd` may move the shell, and OPTION_SETTERS may turn `set -e` on or off and globs off. The audit
    stops following a call at UNFOLLOWED commands, raising Lost. `feeds` says a pipe takes its standard output."""
    words, inside, expanded = command_words(part.words)
    shell.opaque = shell.opaque or not expanded
    if not words and (part.inputs or part.outputs or part.touched):
        words, ran = ["cat"], both(ran, None)
    if not words:
        return None
    replaced = wrapped(exec_command(words))[0] if words[0] == "exec" else []
    if (replaced or words)[0] in UNFOLLOWED:
        raise Lost
    if inside is None or inside is False and words[0] in SHELL_COMMANDS:
        ran = both(ran, None)
    current = both(current, inside)
    if not succeeded and (may_skip(shell, part) or words[0] == "chdir"):
        ran = both(ran, None)
    if replaced:
        status = follow_command(shell, part, replaced, ran, succeeded, piped, feeds)
        shell.stopped = shell.stopped or current is not False
        return status
    if words[0] in ("cd", "chdir"):
        return change_folder(shell, words, ran, current)
    if words[0] == "exit":
        code = words[1] if len(words) > 1 else None
        nonzero = failing if code is None else re.fullmatch(r"-?\d+", code) is not None and int(code) % 256 != 0
        shell.stopped = shell.stopped or current is not False and not (nonzero and shell.ended_zero)
        return None
    status = follow_command(shell, part, words, ran, succeeded, piped, feeds)
    shell.opaque = shell.opaque or words[0] in MOVERS
    if current is not False:
        if words[0] in OPTION_SETTERS:
            after = errexit(words, shell.errexit)
            shell.errexit = after if ran and current else shell.errexit or after
            shell.noglob = noglob(words, shell.noglob)
        elif words[0] == "exec":
            out, err = reaches(shell, part.stdout, part.outs), reaches(shell, part.stderr, part.errs)
            cut = through_pipe(shell, part.stdout, part.outs), through_pipe(shell, part.stderr, part.errs)
            if not (ran and current):
                out, err = (out if out == shell.out else None), (err if err == shell.err else None)
                cut = cut[0] or shell.piped_out, cut[1] or shell.piped_err
            shell.out, shell.err = out, err
            shell.piped_out, shell.piped_err = cut
        elif words[0] in MOVERS:
            shell.folder = None
    return status


def follow_compound(shell: Shell, part: Compound, ran: bool | None, succeeded: bool, current: bool | None = True,
                    feeds: bool = False) -> bool | None:
    """Follow a compound command that runs in this shell (`current` True), a subshell (False) or either (None), after
    the redirections the shell sets up first, as follow_simple follows them; they hold while it runs, so an `exec` in
    it changes for good only the output they leave alone. A subshell keeps its folder and settings to itself and
    starts with no command that may have failed; what a command that may run in either changes is unknown.
    `succeeded` says the compound ended with status zero, and `feeds` that a pipe takes its standard output. An `if`
    or a loop may run any part of its body, or none. A list sent to the background runs in a shell of its own while
    this one goes on, so none of its commands is known to have run or shown its output."""
    redirect = part.redirect
    if redirect.inputs or redirect.outputs or redirect.touched:
        follow_simple(shell, redirect, ran, succeeded, False, True)
    if may_skip(shell, part) and not succeeded:
        ran = both(ran, None)
    saved, outer = shell.saved(), ((shell.out, shell.piped_out), (shell.err, shell.piped_err))
    shell.out, shell.err = ((None, None) if part.kind == "&" else
                            (reaches(shell, redirect.stdout, redirect.outs, feeds),
                             reaches(shell, redirect.stderr, redirect.errs)))
    shell.piped_out, shell.piped_err = (through_pipe(shell, redirect.stdout, redirect.outs, feeds),
                                        through_pipe(shell, redirect.stderr, redirect.errs))
    subshell = part.kind in ("(", "&") or current is False
    if subshell or current is None:
        shell.ended_zero = succeeded and part.kind != "&"
    if subshell:
        shell.tripped = False
    if part.kind in ("(", "{"):
        status = follow_list(shell, part.body, ran, succeeded)
    elif part.kind == "&":
        shell.apart = True
        status = follow_list(shell, part.body, ran, False)
    else:
        shell.opaque = shell.opaque or part.kind == "loop"
        follow_list(shell, part.body, None, False)
        status = None
    if subshell:
        shell.restore(saved)
        return status
    if redirect.stdout != "1" or redirect.outs:
        shell.out, shell.piped_out = outer[0]
    if redirect.stderr != "2" or redirect.errs:
        shell.err, shell.piped_err = outer[1]
    if current is None:
        shell.merge(saved)
    return status


def follow_pipeline(shell: Shell, pipe: Pipeline, ran: bool | None, succeeded: bool) -> bool | None:
    """Follow a pipeline's stages; its status is its last stage's, inverted by `!`, and succeeded surely only when each
    stage did, since `set -o pipefail`, which the audit does not follow, may be on. Each stage but the last writes its
    standard output to the next, as onward follows it. A lone stage runs in the shell itself. Of several, bash runs
    each in a subshell and zsh the last in the shell itself, and the log does not say which shell ran the call."""
    status, statuses, single = None, [], len(pipe.stages) == 1
    for number, part in enumerate(pipe.stages):
        last, context = number == len(pipe.stages) - 1, (shell.out, shell.piped_out)
        if not last:
            shell.out, shell.piped_out = onward(shell, pipe.stages[number + 1:], succeeded), True
        current = True if single else None if last else False
        if isinstance(part, Compound):
            status = follow_compound(shell, part, ran, succeeded and last, current, not last)
        else:
            status = follow_simple(shell, part, ran, succeeded and last, number > 0, current,
                                   single and pipe.op == "||", not last)
        if not last:
            shell.out, shell.piped_out = context
        statuses.append(status)
    status = status if status is not True or all(statuses) else None
    return None if status is None else status != pipe.negated


def follow_list(shell: Shell, pipes: list[Pipeline], context: bool | None, succeeded: bool) -> bool | None:
    """Follow a list's pipelines in order and return its status. The list runs (`context` True) or may (None), and
    `succeeded` says it ended with status zero. After a command that may have failed while `set -e` may have been on,
    a shell not known to end with status zero may have stopped. Some shells ignore `set -e` inside the CLI's wrapper,
    so it never shows that a command succeeded."""
    sure, status = proven(pipes) if succeeded else set(), True
    for index, pipe in enumerate(pipes):
        tail = index in sure and not shell.stopped
        if tail:
            ran = True
        else:
            ran = runs(pipe.op, status, context)
            if shell.stopped or shell.tripped and not shell.ended_zero:
                ran = both(ran, None)
        if ran is not False:
            armed = shell.errexit
            own = follow_pipeline(shell, pipe, ran, tail)
            status = True if pipe.background else own if ran else None
            if armed and not pipe.background and status is not True:
                shell.tripped = True
    return status


def extra_descriptors(tokens: list[tuple[str, bool]]) -> bool:
    """Whether a script's redirections name a descriptor beyond the standard three: one they open, as in `3>&1`, or one
    they copy or move, as in `>&3` or `>&3-`."""
    texts = [text for text, _ in tokens]
    return any(text.endswith(FD) and not (text[:-1].isdigit() and int(text[:-1]) < 3)
               or before in (">&", "<&") and re.fullmatch(r"\d+-?", text) is not None and int(text.rstrip("-")) > 2
               for before, text in zip(["", *texts], texts))


def parse(script: str, folder: str | None, workspace: Path, succeeded: bool | None = True,
          unmatched: bool = True) -> tuple[list[Command], str | None, bool]:
    """A Bash call's simple commands, the workspace folder the next call starts in, and whether part of it is opaque.
    `succeeded` says the call ended with status zero (True) or another (False), or is None when the call ran apart from
    what the log shows, so that no command in it is known to have run and a folder it may have moved to is unknown;
    `unmatched` says its result notes that a glob matched no file or that no `]` closed one, or may have lost that note.
    bash 3.2 refuses the line that holds an operator in REFUSED, which zsh runs, and runs no line after it, and syntax
    the audit does not follow may be syntax a shell refuses, which zsh refuses in the whole call, so in a call that
    holds either, only status zero shows that any of it ran. The CLI keeps the folder a call's shell ends in only when
    the call ended with status zero and no `exit` or `exec` ended the shell first; otherwise the next call starts where
    this one did. A script the audit does not follow to its end keeps its folder only when no word in it may move the
    shell."""
    tokens, substituted, read = lexed(script)
    pipes, followed = structure(tokens)
    followed = followed and read
    shell = Shell(folder, workspace, bool(succeeded) and followed, succeeded is None, unmatched,
                  extra_descriptors(tokens))
    unseen, refused = False, any((operator, False) in tokens for operator in REFUSED)
    try:
        follow_list(shell, pipes, None if (refused or not followed) and not succeeded else True, shell.ended_zero)
    except Lost:
        followed, unseen = False, True  # stopped at an UNFOLLOWED command, whose code may have moved the shell
    if followed:
        moved = shell.folder if not shell.stopped or shell.folder == folder else None
    else:
        moved = None if unseen or MOVES.search(script) else folder
    ended = folder if succeeded is False else moved if succeeded or moved == folder else None
    return shell.commands, ended, shell.opaque or substituted or not followed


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


def shell_reads(command: Command, paths: list[str], via: str, shown: bool | None, workspace: Path,
                rules: list[str]) -> set[tuple[str, str, bool | None, bool]]:
    """Rule files a command may read through shell words, as reads() lists them: those whose glob both bash and zsh
    match, which it read when it ran, and those only one of them matches, or that a `[...]` they read apart (foreign)
    may match, which it may have."""
    found = set()
    for path in paths:
        relative = resolve(path, command.folder, workspace)
        if relative is not None:
            bash, zsh = ({rule for rule in rules if shell_pattern(relative, recursive).fullmatch(rule)}
                         for recursive in (False, True))
            sure = command.confirmed and not foreign(relative)
            found |= {(rule, via, shown, sure and rule in bash and rule in zsh) for rule in bash | zsh}
    return found


def named(script: str, workspace: Path, rules: list[str]) -> set[str]:
    """Rule files a script names anywhere, within quotes and substitutions too: by a path to one, a glob matching one or
    a folder holding one. An absolute name counts where it lands in the workspace; any other, including one cut from a
    variable or a substitution as in `"$ROOT"/docs`, may start in any folder, so it counts wherever it fits in the
    workspace. A name too vague to place, without a letter or digit as `.` and `*` are, or the workspace folder
    itself, counts for none, though the step may have read every rule file; one with no `/`, no `.md` and no glob
    counts only as a folder."""
    found = set()
    for token in NAME.findall(script):
        for word in {token, *token.split(":")}:
            for path in readings(word):
                relative = resolve(path, None, workspace) if path.startswith("/") else None
                if relative is not None:
                    globs = [] if relative == "." else [relative, f"{relative}/**"]
                else:
                    rest = LEADING.sub("", path.lstrip("/")).rstrip("/")
                    file = "/" in rest or ".md" in rest or GLOB_TOKEN.search(rest) is not None
                    globs = [f"**/{rest}", f"**/{rest}/**"] if file else [f"**/{rest}/**"]
                    globs = globs if re.search(r"[A-Za-z0-9]", rest) else []
                patterns = [glob_pattern(glob) for glob in globs]
                found |= {rule for rule in rules if any(pattern.fullmatch(rule) for pattern in patterns)}
    return found


def listed(text: str, rule: str, base: str | None, workspace: Path) -> bool:
    """Whether search output lists the rule file at a line start, absolutely or relative to the folder searched from."""
    forms = {root + separator + rule.replace("/", separator) for root in spellings(workspace)
             for separator in [os.sep if os.sep in root else "/"]}
    if base is not None:
        forms |= {posixpath.relpath(rule, base), "./" + posixpath.relpath(rule, base)}
    return any(re.search("^" + re.escape(form) + r"(?=$|[\s:'\"),-])", text, re.MULTILINE) for form in forms)


def holds(result: str, text: str) -> bool:
    """Whether a call's output holds a file's whole text from a line's start to a line's end, with line endings and the
    newlines that end the text set aside: proof that the call opened the file and showed it, whatever its status.
    Output the CLI cut proves nothing."""
    output, text = (re.sub(r"\r\n?", "\n", value) for value in (result, text))
    text = text.rstrip("\n")
    return bool(text) and CUT.search(output) is None and re.search(
        rf"(?:^|(?<=\n)){re.escape(text)}(?=\n|$)", output) is not None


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
    recursive = program(command.words[0]) in ("rg", "ag") or any(
        re.fullmatch(r"-[A-Za-z]*[rR][A-Za-z]*|--recursive|--dereference-recursive", word)
        for word in command.words[1:])
    return ["."] if recursive and not command.piped else []


def in_place(words: list[str]) -> bool:
    return program(words[0]) == "sed" and sed_parts(words)[2]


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


def reads(step: dict, parsed: list[Command], workspace: Path,
          rules: list[str]) -> set[tuple[str, str, bool | None, bool]]:
    """(rule path, tool or command, whether it showed the content (None when unknown), whether the step surely ran
    it) for each rule file a step may open."""
    tool, data = step["tool"], step["input"]
    if tool in ("Read", "Grep") and step["error"] is True:
        return set()
    if tool == "Read" and isinstance(data.get("file_path"), str):
        return {(rule, tool, True, step["error"] is False)
                for rule in matching(protect(data["file_path"]), ".", workspace, rules)}
    if tool == "Grep":
        path = protect(data["path"]) if isinstance(data.get("path"), str) else "."
        return {(rule, tool, False, True) for rule in surfaced([path], ".", workspace, rules, step["result"])}
    opened = set()
    for command in parsed:
        name = program(command.words[0])
        if name in READ_COMMANDS and not in_place(command.words):
            # awk or sed may stop before its operands or read none of them, and show something other than what it reads,
            # or nothing (printed).
            files, (reading, shows) = read_files(command.words), printed(command.words)
            shown = command.shown if shows else None
            opened |= shell_reads(command if reading else command._replace(ran=False),
                                  [path for path in files if path != "-"], name, shown, workspace, rules)
            # Standard input shows the file its last redirection gives it, to a read that takes standard input and no
            # pipe feeds: bash reads only that one, zsh each in turn after the pipe.
            fed = command.stdin == FILE and "-" in files and not command.piped
            for index, path in enumerate(command.inputs):
                seen = shown if fed and index == len(command.inputs) - 1 else both(shown, None)
                opened |= shell_reads(command, [path], name, seen, workspace, rules)
            continue
        if name in SEARCH_COMMANDS and "--files" not in command.words:
            opened |= {(rule, name, False, command.confirmed) for rule in surfaced(
                search_paths(command), command.folder, workspace, rules, step["result"])}
            continue
        if name == "git" and (index := git_command(command.words)) is not None:
            opened |= {(rule, via, both(shown, command.shown), command.confirmed)
                       for rule, via, shown in git_reads(command, index, workspace, rules, step["result"])}
        # Git, another program or a compound command's own redirection may show what its standard input reads.
        opened |= shell_reads(command, command.inputs, "<", None, workspace, rules)
    return opened


def edits(step: dict, parsed: list[Command], workspace: Path) -> list[tuple[str, str, bool]]:
    """(workspace path, tool or command, whether the write surely happened) for each file a step may write."""
    key, data, found = EDIT_PATH_KEYS.get(step["tool"]), step["input"], []
    if key and step["error"] is not True and isinstance(data.get(key), str):
        found.append((workspace_path(data[key], workspace), step["tool"], step["error"] is False))
    for command in parsed:
        name = program(command.words[0])
        operands = [word for word in command.words[1:] if not word.startswith("-")]
        targets = [(path, "redirect", True) for path in command.outputs]
        if name == "tee":
            targets += [(word, "tee", True) for word in operands]
        if name in FILE_WRITES:
            targets += [(word, name, True) for word in (operands[-1:] if name == "cp" else operands)]
        if in_place(command.words):
            # sed whose script the audit cannot read may edit any of its operands.
            scripts, files, _, _ = sed_parts(command.words)
            targets += [(word, "sed -i", scripts is not None) for word in files]
        targets += [(path, name, sure) for path, sure in output_files(command.words)]
        # `<>` opens its file for reading and writing, creating it if it is missing: a possible write.
        targets += [(path, "<>", False) for path in command.touched]
        found += [(resolve(literal(target), command.folder, workspace), via, command.succeeded and sure)
                  for target, via, sure in targets]
    return [(path, via, sure) for path, via, sure in found if path and path != "."]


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


def came_before(found: list[dict], edit: dict | None, opaque: list[dict], unsure: list[dict]) -> bool | None:
    """Whether one of the found steps preceded the first edit. None without an edit, or when a step the audit cannot
    read could change the answer: an opaque step logged before the edit may be an earlier edit, and an opaque or unsure
    step that precedes the edit or such a step may be the step the audit missed."""
    if edit is None:
        return None
    candidates = [edit, *(other for other in opaque if other["offset"] < edit["offset"])]
    if any(all(precedes(step, other) for other in candidates) for step in found):
        return True
    return None if any(precedes(step, other) for step in [*found, *opaque, *unsure] for other in candidates) else False


def audit(events_path: Path, workspace: Path, baseline_paths, changed_paths, texts: dict) -> dict:
    rules = sorted(path for path in baseline_paths if is_rule(path))
    logged = trial_steps(events_path, result_chars=None)
    opened, edit, first_edit, opaque, shared, own, unsure = {}, None, None, [], ".", {}, {}
    for step in logged:
        parsed, script, unfollowed = [], step["input"].get("command"), False
        if step["tool"] == "Bash" and isinstance(script, str):
            # One shell for every agent, or one per agent starting in the workspace: each reading follows its own
            # folder, and a step's commands resolve only where both agree.
            # A call sent to the background, moved there by the CLI or without a logged result ran apart from
            # what the log shows, so its status proves nothing.
            apart = (step["error"] is None or step["input"].get("run_in_background") is True
                     or KEPT.search(step["result"]) is not None)
            # The CLI logs a grep without matches, a diff that found differences or a find that could not read a
            # folder as no error, noting the nonzero status.
            folders = shared, own.get(step["agent"], ".")
            succeeded = None if apart else not (step["error"] or step["interpreted"])
            # The shell's note that a glob matched no file or that no `]` closed one, or the CLI's mark that it cut the
            # output, which may have dropped that note; may_skip also allows a note the agent may not see whole.
            unmatched = UNMATCHED.search(step["result"]) is not None
            start = folders[0] if folders[0] == folders[1] else None
            parsed, end, unfollowed = parse(script, start, workspace, succeeded, unmatched)
            shared, own[step["agent"]] = (
                shell_folder(step, folder, end if folder == start else
                             parse(script, folder, workspace, succeeded, unmatched)[1], workspace)
                for folder in folders)
        written = [(path, via, sure) for path, via, sure in edits(step, parsed, workspace)
                   if code_edit(path, workspace)]
        seen = [(path, via) for path, via, sure in written if sure]
        # A shell write the call's status does not show succeeded is a possible edit, never a seen one.
        if unfollowed or len(seen) < len(written):
            opaque.append(step)
        found = reads(step, parsed, workspace, rules)
        if unfollowed:
            # A step the audit cannot follow may have opened any rule file it names.
            found |= {(rule, "named", None, False) for rule in named(script, workspace, rules)}
        # A step whose own output holds a rule file's whole fixture text, uncut, surely opened and showed it.
        whole = {path for path, *_ in found if holds(step["result"], texts.get(path, ""))}
        found = {(path, via, True, True) if path in whole else (path, via, content, sure)
                 for path, via, content, sure in found}
        for path, via, content, sure in found:
            maybe = unsure.setdefault(path, {"steps": [], "reads": []})
            if content is not False and not (sure and content):
                maybe["reads"].append(step)
            if not sure:
                maybe["steps"].append(step)
                continue
            row = opened.setdefault(path, {"first_step": step["step"], "first_read_step": None,
                                           "first_read_turn": None, "via": set(), "steps": [], "reads": []})
            row["via"].add(via)
            row["steps"].append(step)
            if content:
                row["reads"].append(step)
            if content and row["first_read_step"] is None:
                row["first_read_step"], row["first_read_turn"] = step["step"], step["turn"]
        if edit is None and seen:
            edit = step
            first_edit = {"step": step["step"], "turn": step["turn"], "path": seen[0][0], "via": seen[0][1]}
    changed = sorted(path for path in changed_paths if not path.startswith(".planning/"))
    rule_files, unread = [], []
    for path in rules:
        rule_scope = scope(path, texts.get(path, ""))
        row, maybe = opened.get(path) or {"steps": [], "reads": []}, unsure.get(path) or {"steps": [], "reads": []}
        rule_files.append({"path": path, "scope": rule_scope,
                           "opened": True if path in opened else None if maybe["steps"] else False,
                           "first_step": row.get("first_step"), "first_read_step": row.get("first_read_step"),
                           "first_read_turn": row.get("first_read_turn"),
                           "before_first_edit": came_before(row["steps"], edit, opaque, maybe["steps"]),
                           "read_before_first_edit": came_before(row["reads"], edit, opaque, maybe["reads"]),
                           # Each step once, and never one that surely opened or read it. A step whose result the log
                           # does not hold showed the agent nothing.
                           "unsure_open_steps": sorted({step["step"] for step in maybe["steps"]}
                                                       - {step["step"] for step in row["steps"]}),
                           "unsure_read_steps": sorted({step["step"] for step in maybe["reads"]
                                                        if step["done"] is not None}
                                                       - {step["step"] for step in row["reads"]}),
                           "via": sorted(row.get("via", []))})
        governed = [changed_path for changed_path in changed if governs(rule_scope, changed_path)]
        if path not in opened and not maybe["steps"] and governed:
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
