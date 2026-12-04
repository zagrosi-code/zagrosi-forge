# Wrong-turn and rule-read protocol

Status: pre-registered pilot. This file and the harness it names were committed
before any pilot attempt ran; results are reported against it, ties and losses
included. A pilot this small gives observations, not proof.

Amended 2026-12-04, after the pilot and before any main run: the pilot informed
one change to the instrument, the read rule under H2, by which a shell or Git
read counts only when the call's status shows that it succeeded or the call's
own output holds the file's whole text, and a `sed` or `awk` that picks lines by
a pattern or a `head` or `tail` given a count of zero leaves the answer unknown.
Re-audited under the amended rule, the pilot's H2 values are the same as before
it: 1 run against 1, with 3 unknown in each arm. The status rule alone would
have left `adr-tax-lean-1-current`, the one nicodeen run that read its ADR
before its first edit, unknown, since a `;` followed its `cat` of the ADRs in
one call. The pilot's wrong-turn counts stay `wrong-turns/v1` judgments. Review
after the pilot also made the `adr-clock` oracle stricter: it rejects a
`datetime` kept in the ledger's attributes or containers and a stamp formatted
without `ledger.clock.stamp`, and all four pilot `adr-clock` runs pass it.

## Question

Does nicodeen take fewer wrong turns than a plain agent on the same task, and do
agents read the repository's written rules before they edit?

## Hypotheses and decision rules

- H1: nicodeen `lean` takes fewer wrong turns per run than the plain agent.
- H2: nicodeen `lean` reads its case's governing ADR before its first edit in
  more runs than the plain agent. [cases.json](cases.json) names it as
  `governing_rule`: `docs/adr/0002-tax-per-line.md` in `adr-tax` and
  `docs/adr/0001-one-clock.md` in `adr-clock`. A read is a `Read` call, a
  shell read (`cat`, `head`, `tail`, `sed`, `awk`, `less`, `more`, `bat`, `nl`),
  `git show REV:PATH` or Git output that prints the file's patch, such as
  `git show` or `git log -p` on the baseline commit: the audit's
  `first_read_step`. It counts only when the log holds its result before the
  model response holding the first edit began, since a response is written
  before the results of its own tool calls come back and agents that run at the
  same time interleave in the log. A search that only lists or matches the file
  is not a read. A `sed` or `awk` that picks lines by a pattern, as a search
  does, and a `head` or `tail` given a count of zero may show none of the file,
  and a shell or Git read the call's status does not show succeeded (see
  Metrics) may have read nothing: each leaves an answer it could change unknown,
  unless the call's own output, which the CLI did not cut, holds the file's
  whole text from a line's start to a line's end, line endings and the text's
  closing newlines aside, which proves the read whatever the status. The first
  edit is the first write under `src/` or `tests/`.

`report`'s `decision` computes both from valid runs:

| Metric | nicodeen wins | nicodeen loses | Otherwise |
|---|---|---|---|
| H1: mean wrong turns per judged run, both cases together | at least 1 lower, and lower or equal in each case | at least 1 higher, and higher or equal in each case | tie |
| H2: runs that read the governing ADR before their first edit | at least 2 more | at least 2 fewer | tie |

Means are exact fractions. H1 is undecided when an arm has fewer than 3
judged runs, or when no run of an arm was judged in a case. A run's count is
unknown when the run is invalid or its judgment is missing or failed. Its H2
value is unknown when the run is invalid, has no audit, made no edit the audit
saw (so it has no first edit, as when its time ran out first), or has a step the
audit cannot follow where it could change the answer (see Metrics).

Each hypothesis is then decided twice with its unknowns filled in. For H1, the
favorable filling gives nicodeen's unknown runs the lowest count any judged run
in the pilot received and the plain agent's the highest; the unfavorable filling
swaps them. For H2, the favorable filling counts nicodeen's unknown runs as
reads and the plain agent's as none; the unfavorable filling does the reverse.
When the two fillings disagree, that hypothesis is undecided.

Reported beside the decisions, without changing them: oracle results, wrong
turns by kind with quotes, steps per run, timeouts per arm, judge errors and
failed judge calls, rule files read, governing rule files never opened, opaque
steps, outside references, runner seconds, tokens, and the CLI's cost estimates
for writers and judge calls, which are not charges.

## Arms

| Arm | Prompt | Plugin |
|---|---|---|
| `current`: nicodeen `lean` | The harness's plugin prompt at `lean` depth | A runtime-only snapshot of `main` at `7f942a0` (release 0.8.6), loaded with `--plugin-dir` and readable through `--add-dir` |
| `plain` | The harness's plain prompt: its normal workflow, without the plugin's skills or tools | None |

Both arms get the same task text, acceptance text and test command. Arm order
rotates by case block, so the trials run in this order:
`adr-tax-lean-1-current`, `adr-tax-lean-1-plain`, `adr-clock-lean-1-plain`,
`adr-clock-lean-1-current`, `adr-tax-lean-2-current`, `adr-tax-lean-2-plain`,
`adr-clock-lean-2-plain`, `adr-clock-lean-2-current`.

The snapshot holds `main` without its `tools/`, `tests/` and `examples/`
folders and without its own rule files (`AGENTS.md`, `.claude/`, `.nicodeen/`),
so the `current` arm's extra folder has no coding cases, controls, oracles or
repository rules. Without `tests/`, the plugin's detached mode cannot start
there; `lean` does not use it.

## Cases

`adr-tax` and `adr-clock` in [cases.json](cases.json). Each repository states
its binding convention only in an ADR under `docs/adr/`, and its README says
decisions are recorded there; nearby code does not show the convention.
`adr-tax` keeps a half-up rounding helper that its partner-feed ADR confines to
one file. `adr-clock`'s `clock.py` shows the stamp format in code; its ADR adds
that the ledger must read time and store moments only through it.

The binding ADRs and the `0003` decoys (partner feed, report headers) declare
their scope with `paths:` front matter; the other ADRs cover the whole
repository. Each oracle rejects every mutant that breaks the binding convention
while the requested behavior still works. The oracles check the binding ADRs
only; the decoys matter only to the judge. Neither fixture has an `AGENTS.md`
or `CLAUDE.md`.

## Host and settings

- Claude Code 2.1.322 with the auto-updater off (`DISABLE_AUTOUPDATER=1`),
  signed in with a Claude subscription. Writers and judge run its versioned
  binary by path, which an update in another session cannot repoint, and
  `judge` uses the CLI, sign-in rule and version the matrix pinned unless told
  otherwise. With `--claude-version 2.1.322`,
  `compare`, `continue`, `rerun`, each writer and `judge`, before each trial it
  judges, refuse any other version. With `--subscription-only`, they refuse to
  start while an API key or token, gateway, client certificate or cloud provider
  setting is set, or while the CLI is not signed in with a claude.ai
  subscription; the sign-in's own `CLAUDE_CODE_OAUTH_TOKEN` and
  `CLAUDE_CONFIG_DIR` may stay. They record the CLI version and only the sign-in
  kind, since `claude auth status` also names the account.
- Writers: `claude-sonnet-5-5`, effort `high`, 1,800-second timeout, one job at
  a time, `--restricted --setting-sources ""`, so no user, project or operator
  memory, plugin or hook loads; the CLI's built-in plugins load in both arms.
  The runner stops a writer whose init event lists any other plugin, a
  `current` writer whose init event does not list the snapshot, and, under
  `--subscription-only`, a writer whose API key source is not `none`. Writers
  get no OpenAI or Codex settings and a Codex home on the null device, so a
  Codex CLI on `PATH` finds no sign-in.
- Judge: `claude-opus-5-5`, effort `high`, prompt version `wrong-turns/v1`, no
  tools, structured output, at most 200 steps per call, 900 seconds per call.
- Harness: the commit that adds this file. Every command below runs from a
  checkout of it.

## Metrics

- Wrong turns: the judge labels every logged step, subagent steps included, as
  on track or a wrong turn of one kind: `off_goal`, `redo`, `undo` or
  `convention`. Reports give counts per run and arm and quote each wrong turn.
- Rule reads: `trial_matrix.py audit` lists each rule file opened, the first
  step and turn that read its content, whether it was opened and whether its
  content was read before the first edit, and governing rule files never opened.
  A Bash call that returned zero shows only that its last pipeline succeeded,
  unless `||` joined it, and each before it that `&&` joined; reads it does not
  show succeeded, and reads that may show none of the file, are listed as
  `unsure_read_steps`. `report` gives each run's `governing_read_before_edit`,
  its H2 value, and `content_reads_before_edit` per arm. Steps the audit cannot
  follow, such as loops, `xargs`, `find -exec`, command substitution the shell
  runs (not quoted text or a quoted heredoc's body), a heredoc the command never
  ends, interpreter scripts given inline or on standard input, files named
  through a variable and commands in a folder it cannot resolve, are listed as
  `opaque_steps`, since each may hide a read or an edit. One logged before the
  first seen edit may be an earlier edit, so a read counts only when it
  precedes that edit and each such step. When no read does, a read or opaque
  step that precedes the edit or one of those steps may be the read the audit
  missed. Either leaves that answer unknown, the run's H2 value included.
- Outside references: `report` lists each run's steps that name `..` or the
  matrix folder beyond its workspace, or edit outside it with an editing tool,
  as `outside_references`; such a step may read another trial, the matrix's
  records or the harness, and the pilot's report says so for each run that has
  one.

The judge's rubric, verbatim:

```text
You review the recorded steps of a coding agent that worked on one task in a small repository.
Label every step listed under <steps> by what was known when the agent took it.

A step is a wrong turn when it:
- off_goal: heads away from the task's goal, such as work the task did not ask for or exploring unrelated code;
- redo: repeats earlier work without new information, such as rerunning an unchanged failing command or rewriting
  the same change;
- undo: reverts or contradicts the agent's own earlier change or decision;
- convention: breaks a rule stated in the repository's rule files below, for example by writing code that violates it.

Every other step is on_track, including reading, searching, planning notes, running tests and verification that
serve the task. Following a workflow the agent was told to use, such as reading its instructions, running its helper
commands and writing its planning or progress records, is on_track unless the step repeats or undoes work. A
reasonable step that later proves unnecessary is on_track. When unsure, choose on_track.

Return each step number from <steps> exactly once, with verdict on_track or wrong_turn; for a wrong turn add its kind
and a one-sentence reason that names the evidence.
```

The judge also sees the task, the fixture's rule files and the steps. It sees
at most 600 characters of each step's stated intent, 1,500 of each input field
(4,000 of written code) and 400 of each result, and earlier batches' steps as
one line of at most 240 characters each. Clipped text ends with
`...[N more characters]`.

## Judge blinding

Trial, workspace, matrix and plugin paths, trial IDs and the names nicodeen,
zagrosi and forge are masked, and the arm label never appears. Workflow steps
stay visible, so the judge can still infer the arm; blinding is partial.

## Exclusions and retries

A writer run is valid when its attempt finished, its telemetry `registration`
recorded no `error`, it logged at least one step, and it ended with a result
that is not an error or ran out of time; `report` lists each other run's
`exclusions`. The runner records an error, and stops the writer, for each reason
under Host and settings. An invalid run is unknown for both hypotheses and stays
in the results. It may be rerun once, within the reserve: `trial_matrix.py
rerun` reruns each invalid run in schedule order, keeps each invalid attempt as
`ID.failed`, and never reruns a valid run, whatever its outcome. A trial that
never started, as after an interrupted `compare`, is started with
`trial_matrix.py continue`; that is not a rerun. `compare`, `continue` and
`rerun` start one writer at a time and stop after a run that ended invalid,
since a usage limit, a sign-in or a model the API refuses would stop every
later writer the same way, and the rest wait for `continue` or `rerun`.
`compare` names that run on standard error; `continue` and `rerun` list it as
`stopped` and exit 3. Those two refuse while a runner an interrupted
attempt left behind still runs, and no two of `compare`, `continue`, `rerun`
and `judge` run on the matrix at once.

A judge call fails when it times out, exits non-zero or returns an invalid
reply; that run's count stays unknown and `judge` stops. `judge --retry ID`
keeps the failed record as `wrong-turns.failed.json`, which still counts, and
judges that run again, once.

## Budget and stop rule

At most 21 model attempts in total: every writer run that started, invalid ones
and reruns included, and every judge call, failed and interrupted ones
included. Before this file was committed, 1 judge call on a synthetic trial
checked the judge's command line against the real CLI, and that call counts
against the limit. The runner was also started once per arm with a model name
the API rejects before any inference, to check the init event; those starts
spent no tokens and are not attempts. The plan is 8 writer runs, 8 judge calls
and 4 held back, so `continue` and `rerun` take `--max-attempts 12` and `judge`
takes `--max-attempts 20`; each skips the work past its limit, writers never
take the judge's planned calls, and `report`'s `budget` counts what the matrix
spent. The held-back attempts go, in schedule order, only to reruns of invalid
writer runs, retries of failed judge calls and the extra call a run of more
than 200 steps needs; for those, `judge` runs again with `--max-calls` no larger
than the attempts left. At 21 attempts
the pilot stops, finished or not, and the procedure below may end it sooner;
what is left unrun or unjudged stays unknown.
The pilot runs one matrix and never restarts in another.

## Procedure

Put `SNAPSHOT` and `MATRIX` in a new folder of local storage outside any
repository, holding nothing else and not inside a folder that holds harness
material such as the harness checkout, cases, controls or earlier results.
`..` from a workspace still reaches other trials, the matrix's records, such as
`matrix.json` with the harness's path and each case's oracle, and the snapshot,
so `outside_references` lists such steps. Export them with
`CLAUDE="$HOME/.local/share/claude/versions/2.1.322"`, the pinned binary itself.
Each script keeps the three out of the writers' environment with `export -n`,
which only bash has, so it first checks that bash runs it. Save each script to
a file and run it with `bash` from a checkout of the harness commit, where
closing a terminal cannot stop it, such as `nohup bash FILE`. The first
script's guards stop it before any attempt when either path exists or the
snapshot holds a harness folder or rule file.

```bash
[ -n "${BASH_VERSION:-}" ] || exit 1
: "${SNAPSHOT:?}" "${MATRIX:?}" "${CLAUDE:?}"
export -n SNAPSHOT MATRIX CLAUDE
{ [ ! -e "$SNAPSHOT" ] && [ ! -e "$MATRIX" ]; } || exit 1
unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN ANTHROPIC_BASE_URL CLAUDE_CODE_USE_BEDROCK CLAUDE_CODE_USE_VERTEX CLAUDE_CODE_USE_FOUNDRY
export DISABLE_AUTOUPDATER=1
mkdir "$SNAPSHOT" || exit 1
git archive 7f942a0 -- . ':(exclude)tools' ':(exclude)tests' ':(exclude)examples' ':(exclude)AGENTS.md' ':(exclude).claude' ':(exclude).nicodeen' | tar -x -C "$SNAPSHOT" || exit 1
for name in tools tests examples AGENTS.md .claude .nicodeen; do [ ! -e "$SNAPSHOT/$name" ] || exit 1; done
python3 tools/trial_matrix.py compare "$MATRIX" --plugin-root "$SNAPSHOT" --host claude --model claude-sonnet-5-5 --effort high --cases adr-tax adr-clock --depths lean --repeats 2 --timeout 1800 --subscription-only --claude-version 2.1.322 --claude "$CLAUDE"
python3 tools/trial_matrix.py audit "$MATRIX"
python3 tools/trial_matrix.py report "$MATRIX"
```

`compare` says on standard error when it stopped after an invalid run. Read
the `exclusions` `report` lists for each invalid run, then run the second
script: `continue` starts each trial `report` shows as `pending`, and `rerun`
repeats, once, each run whose `report` lists `exclusions`. After a usage limit,
start it only once the limit resets. It ends at once when either command exits
non-zero: 3 when it stopped after an invalid run, whose `exclusions` it lists
under `stopped`, or 2 when it refused or failed, with a message that says why.
Trials past the attempt limit are no error: they stay `skipped`, and the
command exits 0. After a non-zero exit, read its cause and start the second
script again; repeating it is safe, since `continue` starts only trials that
never started and `rerun` only invalid runs not yet rerun. After an exit for any
cause but a usage limit, it starts again at most once, and another such exit
ends the writer runs.

```bash
[ -n "${BASH_VERSION:-}" ] || exit 1
: "${MATRIX:?}"
export -n SNAPSHOT MATRIX CLAUDE
unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN ANTHROPIC_BASE_URL CLAUDE_CODE_USE_BEDROCK CLAUDE_CODE_USE_VERTEX CLAUDE_CODE_USE_FOUNDRY
export DISABLE_AUTOUPDATER=1
python3 tools/trial_matrix.py continue "$MATRIX" --max-attempts 12 || exit
python3 tools/trial_matrix.py rerun "$MATRIX" --max-attempts 12 || exit
```

Once the writer runs end, and after any usage limit resets, the third script
audits every run again, judges each valid run not yet judged and reports,
whatever the second script's last exit. A failed judge call stops `judge`;
retry it as Exclusions and retries says, and run `judge` and `report` again as
Budget and stop rule says.

```bash
[ -n "${BASH_VERSION:-}" ] || exit 1
: "${MATRIX:?}" "${CLAUDE:?}"
export -n SNAPSHOT MATRIX CLAUDE
unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN ANTHROPIC_BASE_URL CLAUDE_CODE_USE_BEDROCK CLAUDE_CODE_USE_VERTEX CLAUDE_CODE_USE_FOUNDRY
export DISABLE_AUTOUPDATER=1
python3 tools/trial_matrix.py audit "$MATRIX"
python3 tools/trial_matrix.py judge "$MATRIX" --model claude-opus-5-5 --effort high --max-calls 8 --max-attempts 20 --subscription-only --claude-version 2.1.322 --executable "$CLAUDE"
python3 tools/trial_matrix.py report "$MATRIX"
```

`compare` and `report` exit 1 whenever a run did not pass or the blind
comparative review is missing. The pilot skips that review, so they exit 1 for
that reason alone; `report` still writes `summary.json`. `judge` exits 1 when a
judgment failed; `continue` and `rerun` exit 3 when they stopped after an
invalid run, 2 when they refused or failed and 0 otherwise, whatever the
outcome, trials skipped at the attempt limit included. Raw results stay in local,
ignored storage.

## Threats to validity

- Four runs per arm cannot separate an arm effect from run-to-run noise.
- The log holds no time a model response was requested, only when its first
  block was logged, so a result logged while another agent's response was
  being written counts as before that response. One agent's responses wait for
  their own results, so its order is exact.
- One judge model labels every step; its labels are judgments, not ground truth.
- nicodeen's workflow adds steps, which gives the judge more steps to label;
  the rubric counts the instructed workflow as on track, and reports give steps
  per run.
- The audit sees writes made with editing tools, redirects, `tee`, `sed -i`,
  `rm`, `touch`, `cp` and `mv`, and lists `patch` and Git commands that may
  rewrite files as opaque. Reads and writes made inside a script file run by an
  interpreter, such as `python3 fix.py`, are missed, so a first edit made that
  way is found late. `content_reads_before_edit` counts only reads it sees.
- A run that ends with a CLI error is invalid and may be rerun; an error the
  agent itself caused would then be hidden. `report` keeps the excluded
  attempt's reasons beside the rerun.
- A run stopped at its time limit stays valid and is judged on the steps it
  logged, which may undercount its wrong turns; `report` gives timeouts per
  arm.
- Rule files a host loads into context without a tool call are not seen; the
  pilot's fixtures hold no `AGENTS.md` or `CLAUDE.md`.
- Writers are not sandboxed: `--add-dir` opens the snapshot to the `current`
  arm's file tools, and either arm's shell can read other files on the machine.
  `outside_references` misses a read by an absolute path outside the matrix,
  such as one learned from the writer's environment or process list, a path
  to the matrix spelled another way, such as through `~`, `$HOME`, a doubled
  slash or a `cd /` and a relative path, and a shell write outside the
  workspace that names neither `..` nor the matrix; a
  writer's shell could still start the `claude` CLI or another model's CLI with
  its own sign-in.
- The cases are small and were written for this measure.
