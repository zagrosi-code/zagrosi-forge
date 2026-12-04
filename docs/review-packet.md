# Human review packet

One page for the person who approves a nicodeen change: what the run checked, what it could not, and
where to look first. `review-packet` composes it from records the run already saved, with no model
call and no network, so the same records give the same bytes, built with the same home and temp
folders, which the packet names by alias. Compact section plans only, as for
[attestations](attestations.md); state-first runs keep their checks in `status.json`. Commands below
run the helper in `{plugin_root}`, the installed plugin folder that holds
`scripts/zagrosi_skills.py`, and read relative paths from the current folder. A plan folder that
holds neither `sections/index.md` nor `status.json`, such as a mistyped one, is refused as
`missing-plan` before anything is written.

## Build it

Finish builds it after the review map and before the commit that holds both, so the attestation
statement built after that commit covers it:

```bash
python3 "{plugin_root}/scripts/zagrosi_skills.py" review-packet --planning-dir planning/feature --target-dir .
```

It writes `review-packet.md` beside `review-map.md` in `planning/feature/implementation/code_review/`.
It needs a current integration run and refuses with an `error_code`: `no-integration` (also for a
receipt it cannot read, named in the error), `failed-integration`, `stale-integration` (capture
integration again), `state-first`, `unsupported-plan` or `external-plan-file` (a plan that is not a
compact plan below the target root), or `invalid-record` (a record it cannot read, named in the
error). It holds the plan's verification lock, as a capture does for its whole run, and reads each
findings record under that record's lock, as a check holds it; when either stays held past 60
seconds it refuses `plan-busy`, so build it once any capture or check running in the background
ends.

The packet has five parts:

- **Needs human eyes**, most doubtful first: the unproven, then weak, lines of the review map's top
  five hotspots, and a note when the map measured no coverage; a review map that is not built, stale
  or malformed; findings that are unsupported, or confirmed (with the check that confirmed them and
  the last line it printed), reviews that changed since their check, saved reviews with no findings
  record, or else a note when no review was checked; an integrity scan that did not run or failed,
  and its flags with their justification; runs that passed on manual evidence; sections not
  recorded, whose record no longer holds, that waive their red run (with the kind and reason, taken
  on the builder's word; a garbled field shows as unreadable), or with no captured failing run
  before their passing run (a capture that exited 0, 125, 126, 127 or 130 shows no check failing),
  noting those recorded before red runs were required; each compatibility re-anchor with its finding
  and the paths it added and dropped, since it changes what the checks protect after work started
  and binds the contract as it then stood;
  each contract amendment with its finding, since an amendment can loosen a contract after the code
  exists; runtime exhibits to view, missing
  or changed; and the whole-change rulings recorded at Finish, cut at 600 characters.
- **Machines verified**, from captured runs and records that still hold: the integration run and its
  source digest, sections passing on a captured run, sections with a captured failing run first,
  acceptance journeys, the review map score with its coverage source and, when loaded, mutants, the
  integrity scan when it ran, and how many findings had each status when their review was checked.
- **Requirements**: one row per requirement with its sections, the files each section recorded (or
  else declared) with proven, weak and unproven line counts once a map is built, the passing run,
  failing runs before it (after `waived (KIND)` for a waiver) and after it, and journeys.
- **Runtime exhibits (non-verifying)**, when any are recorded, with whether each was scanned for
  secrets and where its file is.
- **Evidence links**, as paths in the repository: the review map; the attestation statement's path
  and the command that checks it offline; `certificate build` for the delivery certificate; and
  [`why REQ-ID`](intent-blame.md) for a requirement's history.

Paths under the checkout appear as `.`, paths under your home folder as `~`, and paths under the
system temp folder as `$TMPDIR`, each written with either slash, also escaped as a Python repr or
JSON text prints it, backslashes doubled and in JSON other letters as codes, and on Windows in any
case. A temp folder right
under the filesystem root, such as `/tmp`, names no account, so its paths stay as written; another
counts only where a path starts, so `src/var/tmp` keeps its name when the temp folder is `/var/tmp`.
Pytest's `pytest-of-<account>` folder appears as `pytest-of-$USER` wherever it is, and
secrets the captured-output filter knows are redacted, line by line, so the packet can be committed
or shared. Free text from records, such as finding summaries and rulings, appears as code, so no
link, image or HTML in it renders, and commands appear quoted as a shell takes them, with only a
leading `~/` left bare: `$TMPDIR` in one is text to replace by hand. Long ones are cut short. A
command recorded with another absolute path appears as recorded: capture with relative argv.
Machine-verified lines restate receipts: they show which recorded commands exited how on which
sources, not that the tests are good ([what a statement
proves](attestations.md#what-a-statement-proves)).

## Findings that carry evidence

The [reviewer](../agents/reviewer.md) numbers each finding, cites `path:line` or `path:start-end`
in the code (in a code span, a path may hold brackets, parentheses and spaces), and backs it with a
`- Quote:` copied from the cited file (at least 8 non-space characters; a fenced block right after
`- Quote:` quotes several lines) or a `- Receipt:` naming a captured run under
`implementation/verification/`, as a path from the checkout root. Quote the file as it now reads:
a quote copied from a diff with every line marked `+` also matches without the markers, and
removed code is backed by the nearest line that remains. A bullet that says `none` or `n/a`, even
with a note such as `none (quote only)`, cites nothing. Save each review verbatim in
`planning/feature/implementation/code_review/` as `NAME-review.md`, or `NAME-review.json` for a
saved provider-review result, which works as is. The packet lists each one there, in any letter
case, that no findings record covers, such as one check refused. Then check it:

```bash
python3 "{plugin_root}/scripts/zagrosi_skills.py" review-findings check --report planning/feature/implementation/code_review/whole-change-review.md --planning-dir planning/feature --target-dir .
```

It writes `whole-change-review.findings.json` beside the report. A finding is `supported` when its
location is a text file in the checkout, not one of the plan's own files (only its records when the
plan sits at the checkout root), with those lines, every quote
occurs in that file on consecutive lines (whitespace runs folded; the match nearest the cited line
is kept), and every receipt is a captured run of this plan. Otherwise it is `unsupported`, with
reasons in this order: `no-location`, `outside-target`, `plan-file`, `missing-file`, `not-text`,
`line-out-of-range`, `no-evidence`, `quote-too-short`, `quote-not-found`, `invalid-receipt`. The
severity is a tag that leads the text before or after the location, never a word in the prose,
and each summary keeps the reviewer's words after the location, without that tag. `Reviewed:` or
`Limits:` before the first finding is skipped with its indented lines and, when only emphasis
follows its colon, the top-level list that starts after it, up to the next blank line, such as the
files the reviewer read. An item citing `path:line` with a severity tag ends that list: a numbered
one is a finding all the same, and a bulleted one, like any top-level bullet citing a location, is
never read as a finding and counts in `unread_items`.
After the first finding, they close the list: numbered items after them, and top-level bullets
citing a location, are never read as findings, and the result counts them in `unread_items`; such
a bullet or a heading ends the finding above it, so a quote under it is never that finding's.

Check refuses `unparsed-report` for a review with no numbered findings that does not say only
`No findings.`, such as bullets under severity headings, or with a code fence never closed;
`report-outside-records` for one saved elsewhere; `missing-report`; and `invalid-report` for a link,
a findings record, text that is not UTF-8 or exceeds 4 MiB, or a provider review that did not
succeed. Rule the findings disputed as unsupported when check refuses `unparsed-report` or a
provider review that did not succeed; after `capture-running`, check it again once the capture or
other plan command running ends; after other refusals, save the review where and as the error says
and check it again. Check takes its findings record's own lock, not the plan's verification lock, so
it runs while a capture, such as a full-suite `implement-verify` in the background, holds that lock.
It refuses `capture-running` for a review citing a receipt still pending while a capture or another
plan command holds the plan's verification lock, since that receipt may yet be written. A pending
receipt cited while no command holds the lock, such as one whose capture stopped, is an
`invalid-receipt`, as are an archived copy under a `history/` folder and manual evidence.

Only findings in `fix_loop` are verified and fixed. Rule an unsupported finding disputed as
unsupported and never fix it, unless one fresh check confirms it:

```bash
python3 "{plugin_root}/scripts/zagrosi_skills.py" review-findings confirm --report planning/feature/implementation/code_review/whole-change-review.md --planning-dir planning/feature --target-dir . --finding F2 -- python3 -m pytest -q tests/test_labels.py
```

It runs the check after `--` once in the target, without a shell, holding the plan's verification
lock as a capture does, under `--timeout` (default 540 seconds) and any
[verification allowance](../skills/implement/references/verification.md). Only the
check's own nonzero exit code or a timeout confirms. Exit 0, 125 (a pass whose child processes
escaped cleanup), 126 (a shell could not run the command), 127 (the command never started) and
130 (cancelled) do not, nor does a timeout
the allowance cut short or a check that edits source files, which the error names. The check must
fail for the reason the finding names: read the result's `output_tail`, and rule an unrelated
failure, such as a usage or import error or a missing tool, disputed. Each run is kept in the record with its exit
code, timeout and redacted output tails; a run that confirms nothing exits 1 as `not-confirmed`.
The latest run for a finding decides, so a later run that confirms nothing withdraws an earlier
confirmation: run the right check to replace a wrong one. Checking an unchanged report again keeps
each run with its finding, matched by summary and place rather than number, and among findings
alike in both by their order; when their count changes, none of their runs is kept. Confirm refuses `missing-command` (also a check given without `--`), `invalid-timeout`,
`unchecked-report`, `invalid-record` (check the report again), `unknown-finding`, and
`changed-report` until a changed report is checked again, or when the report, or the finding the
ID names, changed during the run, whose result it then shows but does not save. A check script
saved in the repository
changes its sources, so the packet then needs integration captured again: keep it outside the
repository, or give the check inline.

Rule findings in the whole-change rulings that Finish saves with `implement-progress --stage review`;
the packet shows them as recorded.

A supported finding only quotes text that exists, maybe far from the cited line. Verify it before
fixing it.

## Runtime exhibits

A [user test](../skills/usertest/SKILL.md) may leave screenshots, transcripts, clips and saved
responses. Keep them outside the repository and record each one, bound to the requirements it shows
and the commit the test ran on:

```bash
python3 "{plugin_root}/scripts/zagrosi_skills.py" usertest-exhibit --planning-dir planning/feature --target-dir . --evidence-dir ~/nicodeen-evidence/feature --file home.png --req REQ-001
```

Repeat `--req` for more requirements; `--commit` names a commit other than `HEAD`, such as the one a
test ran on before later fixes. The entry in `implementation/code_review/exhibits.json` holds an ID
(`E1`, `E2`, …), the file name, kind, size, SHA-256, requirements, commit, the evidence folder (under
`~` when it is in your home folder) and the time. For `HEAD` it also notes whether the work tree had
uncommitted source edits (the plan's own records, lessons and attestation statements aside) and the
sources' digest, which the packet compares with the integration run's (`not compared` when
integration passed on manual evidence). Recording the same file again replaces its entry and keeps
its ID. A record that is malformed, such as a name that leaves its folder or a requirement that
is not a REQ ID, is refused by every reader; an exhibit whose folder was saved on
another system, such as `D:\evidence` read on macOS, is shown as missing.

Kinds follow the suffix: screenshots (`.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`), clips (`.mp4`,
`.webm`, `.mov`), transcripts (`.txt`, `.md`, `.log`) and responses (`.json`, `.html`, `.xml`).
Recording refuses `not-a-folder`, `evidence-inside-target` (a folder inside the repository that
holds the target), `not-a-file` (links, hard links, pipes, folders and names that leave the folder),
`invalid-name` (a name Windows reads differently: one holding a backslash, or starting with a drive such
as `C:/`),
`unsupported-exhibit`, `exhibit-too-large` (over 64 MiB), `unknown-requirement` and
`unknown-commit`. Transcripts and responses must be UTF-8 (`not-utf8`) and are scanned with the
filter that redacts captured output: `exhibit-secret` names up to five lines that look like secrets,
never the secrets; replace each secret with `[REDACTED]` and record the file again.

Exhibits verify nothing. No receipt, section record, journey, attestation or certificate reads
them; never record one as delivery acceptance or as verification evidence.

## Share exhibits with a reviewer

Exhibits stay where they are, so a clone or CI job sees only their names and digests. To give a
reviewer copies, bundle them with the packet into a new or empty folder outside the repository:

```bash
python3 "{plugin_root}/scripts/zagrosi_skills.py" review-packet --planning-dir planning/feature --target-dir . --bundle ~/review-bundles/feature
```

A bundle folder inside the repository, not empty, a link or left blank is refused as
`invalid-bundle`, as is a bundle it cannot write. Exhibits that are missing or changed since they
were recorded are left out, listed in `exhibits_not_here` and marked in the packet. It copies each
other exhibit to `exhibits/`, named by its ID and its file name with characters other than letters,
digits, `.`, `_` and `-` replaced, after checking the bytes against the recorded digest
(`exhibit-changed` when a file changes while it is bundled) and scanning transcripts and responses
again. It writes the copies and a packet that links them into a hidden folder beside the bundle, then
moves it into place, so a refusal or failure leaves no bundle and no folder it made; the packet in
the repository is written first. Like the packet's records, the folder and
its files are readable only by you. Screenshots and clips are never
scanned: the result lists them as `unscanned`, and the packet marks them `not scanned`, so look at
each one for tokens, personal data and other secrets before you share the folder. Nothing is
uploaded; how you share it is up to you.
