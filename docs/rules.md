# Path-scoped rules

nicodeen reads the rules a repository already keeps, selects those that cover the
files a change touches, and asks plan review and Finish for one verdict per binding
rule. It reads rule sources and never writes them. Every path below is relative to
the target folder, usually the repository root.

## Where rules come from

**Lessons.** An entry in `.nicodeen/lessons.md`, or a Forge-era `.forge/lessons.md`,
may open with rule lines directly under its title, before the first blank line or
other text:

```markdown
## Retry jobs must be idempotent
id: retry-idempotent
level: MUST NOT
paths: jobs/**, !jobs/legacy/**
applies_when: changing jobs/ or the retry queue
retire_when: the queue deduplicates deliveries itself
```

- `id`: up to 64 letters, digits, `.`, `_` or `-`, unique in the file.
- `level`: `MUST`, `MUST NOT`, `SHOULD` or `SHOULD NOT`, in any case; it needs an
  `id`. An entry without `level` stays advisory, as every entry was before.
- `paths`: comma-separated globs; `!` excludes.
- `superseded_by`: what replaced the entry; it no longer governs.

The `lessons` gate fails on a repeated or empty line, a malformed `id`, `level` or
path, or an `id` two entries share. A rule line further down an entry, or one
written in another case or indented, counts for nothing and warns. The 30-entry
and 12,000-byte caps are unchanged.

**ADRs.** The `*.md` files directly in `docs/adr/`, `doc/adr/` and
`docs/decisions/`, except README and index files and templates: `template.md`,
`adr-template.md` and `decision-template.md`, their variants such as
`adr-template-minimal.md`, and any of these after a number such as `0000-`. A
template whose own status would let it govern warns, as it may be a misnamed record;
a record about templates, such as `0003-use-template-engine.md`, counts as usual.
Subfolders are not read. The status comes from a front-matter `status:`, else a
`Status:` line before the first `##` heading (bulleted or bold too), else the first
paragraph of a `## Status` section. An ADR governs when its status is missing or
names accepted, active, approved or adopted, and none of superseded (or superceded),
deprecated, rejected, withdrawn, obsolete, abandoned, retired, proposed or draft. A
status naming one of the latter never governs; it warns when it also names one of
the former, and so does a status naming neither. The text of a Markdown link in a
status, such as the title of the ADR that replaced it, does not count, unless the
status is only links, as a badge is; a link's address never counts.

A governing ADR is one unscoped `MUST` rule. Its id is `ADR-` and the file name's
leading digits (`0007-use-postgresql.md` gives `ADR-0007`). ADRs without leading
digits, or sharing them as date-named ones can, take `ADR-` and the file name, with
each run of other characters than letters, digits, `.`, `_` and `-` made one `-`.
Its text is its title and up to 500 characters of its `## Decision` or
`## Decision Outcome` section, else of its body; `source` names the file to read
in full.

**Rule files.** Each `.actual/rules/*.md` file may open with a YAML header:

```markdown
---
metadata:
  scope:
    root: services/billing
    paths:
      - 'src/**'
      - '!src/legacy/**'
  actual:
    status: active
---
### Rules

- **R-BIL-001** MUST: Charge through the ledger service only.
- **R-BIL-002** SHOULD NOT: Log card numbers.
```

`root` is a folder, by default the target folder itself; `paths` are globs from the
root, and with none the rule covers the whole root; `status` works as an ADR's.
Rules are the `- **ID** LEVEL: statement` items under `### Rules`, indented up to
three spaces or nested in another item, up to the next heading of level three or
above; another indented line, a nested list item included, continues the statement.
The header is a YAML subset: block mappings and lists, plain or quoted values, flow
lists and comments. Inside double quotes `\"` stands for a quote, as `''` does
inside single quotes, so neither ends the value. Quote a path that starts with `!`.

A source that is a link or sits in a linked folder, cannot be read, is not UTF-8 or
is over 256 KiB, has a header outside the subset or nested over 32 levels, or names
a bad root or path is skipped with a warning naming it, as is an ADR or rules folder
that is a link or cannot be listed, each list item under `### Rules` that is not a
rule, unless it is nested in another item, and each one in a block quote. When
rules share an id, the first of rule files, then ADRs, then lessons keeps it, so a
lesson never hides a rule nicodeen only reads; each later one is skipped with a
warning.

Headings are read as CommonMark reads them: up to three spaces may come before the
`#`s, which a space, a tab or the line's end must follow, and closing `#`s are not
part of the title. In every source, HTML comments, fenced code and indented code,
such as an example entry, are never a heading, a status, a rule or a rule line, and
a lesson's text leaves out its comments. Each line is read inside the block quotes
and list items open around it, nested in either order: past each `>` marker and the
space after it, and past each item's content column. Fences, indented code, blank
lines and comments are measured there as others are from the margin, even on the
line that opens the quote or item. Three or more of one of `*`, `-` and `_` alone on
a line, with only spaces between, make a thematic break and never a list item, and a
line of `=`s or `-`s alone under a paragraph's text underlines it as a heading
first. Indented code starts four columns in anywhere but inside a paragraph: after a
blank line, a heading, a thematic break or a fence, or where its quote or item
opens. A line that leaves a quote or item, by a missing `>` or an indent short of
the item's content, ends the code or fence open inside it; only a paragraph's text
runs on past it. A fence closes only at a line of its own character, at least as
long as the opening, with nothing after it, a code span never runs past a blank
line, a heading, a thematic break or a fence opener, and nothing in code opens a
comment. A comment or fence that never closes runs to the end of the file and warns,
except in an ADR or rule file that does not govern.

## Globs

nicodeen matches globs itself, one path segment at a time, as Python's `fnmatch`
does with `[` taken literally. Only `*` and `?` are wildcards. They match within one
path segment, a whole `**` segment matches any number of segments (at least one when
it ends the pattern), and matching is case-sensitive. A pattern without wildcards
also covers everything under it: `src/jobs` covers `src/jobs/retry.py`. A trailing
`/` makes an empty segment, so such a path is refused.

## Selecting rules

```bash
python3 "{plugin_root}/scripts/zagrosi_skills.py" rules select --target-dir . --touched src/jobs/retry.py --words "retry queue"
python3 "{plugin_root}/scripts/zagrosi_skills.py" rules select --planning-dir "{planning_dir}" --stage plan
python3 "{plugin_root}/scripts/zagrosi_skills.py" rules select --planning-dir "{planning_dir}" --stage finish
```

`--touched` names a file and is repeatable. A folder, with a warning, selects each
rule whose paths could match a file under it, such as `src/jobs/*.py` for
`src/jobs`, unless an exclude covers the folder: some way of matching the folder's
segments leaves only one or more `**` segments, optionally followed by one that
matches any name, and an exclude without wildcards reads as one ending in `/**`. For
`src`, `!src`, `!src/**`, `!src/**/*` and `!**/*` cover it, while `!src/*`,
`!src/*/**` and `!src/**/*.py` do not. Touched folders, folders a section owns and
Finish's fallback to them read it alike. A path that leaves the target, by name or
through a linked folder, or runs through a link that loops, is refused. With a
planning directory, `--stage plan` adds every section's owned files and
`--stage finish` the change since implement setup: both sides of a rename, or only
the side outside the plan when a file moves into or out of it, and untracked files
Git does not ignore, but not edits or files already there at setup, which setup
snapshots, the lessons file, the plan's own files when the plan sits at the target
root, or nested repositories and the commits they record. Once
`integrity-scan --base` saves another base, as after a rebase, the change runs from
that commit instead. A file over 256 KiB counts by its path, without lines to quote;
setup leaves untracked ones out of its snapshot, so one already there counts as
added. When the change cannot be read, without a recorded base or Git, Finish uses
the owned files and warns why.

A rule with a root or paths covers a touched file under its root that one of its
paths matches and no `!` path does. Roots and excludes are hard limits. Its depth is
the root's segments plus the path's segments before its first wildcard, so
`src/jobs/**` outranks `src/**` for `src/jobs/retry.py`.

An unscoped rule, such as an ADR, matches when two of its title words, or its only
one, are among the words of the touched paths, `--words` and the plan's section
titles, each its first `#` heading outside comments and code. Words are case-folded
runs of letters. A title keeps its runs whole, so `PostgreSQL` there needs
`postgresql`; the words it is matched against also split each run where a lowercase
letter meets an uppercase one, so `userProfile` gives `userprofile`, `user` and
`profile`. Words under three letters and stopwords such as `use`, `add`, `for` and
`the` never count, a trailing `s` is dropped from words of four letters or more
unless another `s` precedes it, and a word of five letters or more also matches the
words it begins.

Rules rank MUST and MUST NOT first, then path matches before title matches, deeper
paths and more shared words first, then by level and source. `--limit` (1 to 50,
default 8) caps the list; the rest are under `omitted`, and `--limit all` lists
every match, so any number of MUST rules can take verdicts. Selection runs no
model and no network, and the same inputs print the same JSON. Refusals print an
`error_code`: `rules-path-outside`, `rules-bad-limit`, `rules-no-plan`,
`rules-bad-config` when the plan's implementation config cannot be read, and
`rules-bad-arguments` for a target that is not a folder or a planning directory
without a stage. At Finish, the integrity scan's own codes pass through when Git
cannot read the change.

## Checking verdicts

```bash
python3 "{plugin_root}/scripts/zagrosi_skills.py" rules check --planning-dir "{planning_dir}" --stage plan --verdicts "{planning_dir}/implementation/code_review/rule-verdicts.json"
```

`rules check` selects again, so give it the `--touched`, `--words` and `--limit`
that `rules select` had. The verdicts file holds exactly `{"verdicts": [...]}`, each
item `id`, `verdict`, `evidence` and an optional `ruling`, all strings, with no key
given twice. Keep it outside the target or in the planning directory, among the
plan's records such as `implementation/` when the plan sits at the target root: any
other file inside the target would be part of the change its quotes are checked
against, so it is refused. Finish keeps it as
`implementation/code_review/rule-verdicts.json`. Each
selected MUST or MUST NOT rule takes one verdict:

- `followed`: the evidence quotes at least 8 characters from one line of the plan,
  its section files or `sections/index.md` at plan stage (HTML comments do not
  count), or from one added or removed line of the change at Finish (the touched
  files' lines when the change cannot be read). Whitespace runs count as one space,
  and quote marks around the evidence are dropped. A quote that only repeats the
  rule's id, title or text does not count.
- `not_applicable`: the evidence gives the reason, in at least 8 characters.
- `conflicting` or `requires_decision`: blocked until `ruling` names a `DEC-*`
  decision-log row that the decision-log check accepts, linking a requirement the
  plan declares, decided by `user`, quoting the user's words in double quotes in its
  Rationale, and naming the rule id. The row sits in a decision log the plan
  postflight reads or, for Finish, which never edits the plan, in
  `implementation/code_review/rule-decisions.md`.

The status is `no_rules` (summary `no rules apply`, or `no MUST rules apply; N
advisory`), `blocked`, `not_checked` (a verdict is missing or a MUST rule is past
`--limit`), `ruled` or `conforming`. No rules apply and not checked never read as
conforming. Blocked and not checked exit 1. Verdicts for rules not checked here are
listed under `ignored`, with a warning when one is `conflicting` or
`requires_decision`. Refusals: `rules-bad-verdicts` for a file the change could hold,
the check's own record, over 1 MiB, not a regular file, not UTF-8 JSON, or with an
unknown key or verdict or a repeated key or id; `rules-unknown-rule` for an id no
governing rule has; and `rules-bad-rulings` for a Finish rulings log that is not a
regular UTF-8 file of at most 1 MiB.

At Finish, `rules check --stage finish` records the verdicts in
`implementation/code_review/rules.json`, with the base, words, limit (null for
`all`) and touched paths it selected with, and the side each `followed` quote lies on: an added or
removed line of the change, or a touched file's line, and refuses with
`rules-write-failed` when it cannot write them. The plan stage records nothing.

## The rules gate

The final implement postflight's required `rules` gate, after `lessons`, selects
again with the recorded words, limit and touched paths and checks the recorded
verdicts against the change as it then reads: a quoted line edited away, or left
only on another side than the one the check found it on, fails it. A lesson
written after the check, as Learn writes them, waits for the next run, and the
gate names it in a warning; a rule file or ADR added after the check governs at
once. Verdicts for rules that no longer bind are dropped, with a warning for each
`conflicting` or `requires_decision` one that no user ruling settles, and verdicts
recorded against another base count as missing. A record that is not a regular file
of at most 4 MiB, cannot be read or holds other fields fails the gate with
`rules-bad-record`. Without a record the gate
fails as not checked when a MUST rule is selected; a run set up before this gate
existed passes with a `pre-gate:` warning instead. Otherwise the gate's state is
the check's summary, and a failing gate's `next_action` says to run
`rules check --stage finish`. When no MUST or MUST NOT rule governs, the gate
passes as `no rules apply` without reading the change, so it runs no Git.

Text a rule file or ADR holds but nicodeen could not read may hold a rule, so the
gate fails closed on it: a rule file, ADR or folder skipped, a comment or fence that
never closes in one that governs, a list item under `### Rules` that is no rule, or
a rule skipped for a repeated id. Its state starts `blocked: N rule source
warnings may hide rules`, `unread` lists those warnings, and `next_action` says to
tell the user which file to fix, as nicodeen never edits one. A lesson's warnings
never block it, so no lessons file written before rule fields starts failing it, and
neither do a status that does not govern or a template's name, which are read
rather than missed; a run set up before this gate passes with the warnings. A
passing gate shows only its state, so the postflight lists the `lessons` and
`rules` gates' warnings, such as a lesson's field that does not count or a waiting
lesson, under `warnings`.

Learn never edits an ADR or rule file. When the user accepts a supersession, Learn
retires the lesson or marks it `superseded_by:` and names each ADR or rule file the
user should update.

## Limits

nicodeen reads headings only in their `#` form. A setext heading, text underlined
with `=`s or `-`s, ends the text above it, but it never names or ends a section:
rules after one under `### Rules` still count, and an ADR's setext `Status` heading
is not read, so its status reads as missing and the ADR governs. Write those
headings with `#`s.

A comment runs from `<!--` to the next `-->` wherever that is. Markdown shows an
opener inside a paragraph as text when nothing in the paragraph closes it, but
nicodeen still reads it as a comment: it hides the text up to a later `-->`, or to
the end of the file with a warning, which fails the rules gate in a rule file or
ADR. Write such an opener in backticks.

An exclude covers a folder only when a single way of matching the folder's
segments leaves the shape described under Selecting rules. One that covers it only
through several, such as `!**/*/*` for `src`, still selects the rule for that
folder; name the files instead of the folder.
