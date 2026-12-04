# Coding trials

[Latest comparison](https://github.com/zagrosi-code/zagrosi-forge/blob/557c5be148189b659e6f146095a9328ed50e8728/examples/evals/coding/behavior-contract-results-2026-10-02.md): 36 attempts across
four independently authored task families. Previous/new Forge accepted 8/12 each;
plain Codex accepted 9/12. The separate preservation audit records valid final
pairs, rebuilt histories and coverage limits; no overall quality gain is established.
The [twelve-attempt follow-up](https://github.com/zagrosi-code/zagrosi-forge/blob/557c5be148189b659e6f146095a9328ed50e8728/examples/evals/coding/quality-followup-2026-10-02.md),
[earlier sixteen-attempt experiment](https://github.com/zagrosi-code/zagrosi-forge/blob/557c5be148189b659e6f146095a9328ed50e8728/examples/evals/coding/quality-results-2026-10-02.md) and interruption
checks remain unchanged.

## Fixtures and comparisons

Isolated cases cover an ordinary summary feature, behavior-preserving cleanup,
deep discount design, a real Forge resume checkpoint, an order-dispatch godfile,
an import preview across several modules, a Node summary feature, and TypeScript
permission/transaction cleanup, and webhook retry correctness. The invoice cases preserve public APIs, exact exports, rounding, and
errors. The godfile case exercises cohesive module extraction while preserving
validation, pricing, shipping, serialization, file access, and order transitions.
The ordinary summary feature request does not prescribe a refactor. Fresh writer
and reviewer prompts disclose required cleanup equally to all arms; independent
review judges useful changes to encountered code. Historical prompts remain unchanged. Its unrelated
`src/legacy_reports.py` is protected; editing it fails scope even if tests pass.
The Node case uses CommonJS, `node --test`, and an independent Node oracle without
a framework. Node must be available to run it.

`config-layers`, `atomic-publish`, `stream-records` and `node-events` add caller
contracts for configuration provenance, rollback, incremental decoding and event
subscriptions. Their ordinary fixtures, independent oracles, good implementations
and deliberate faulty controls remain separate; controls never enter writer workspaces.

Fresh `atomic-publish` evaluations check full observed existing permission bits,
baseline-valid long filenames and cleanup after staging write or metadata failure.
Fault probes accept buffered and descriptor-based implementations, including import
aliases. The oracle reports exercised routes and special-bit support on stderr;
unexercised routes are coverage limits. New-file modes remain unspecified because
the original prompt and good control are ambiguous on that point. These stronger
checks do not regrade frozen trials or establish improved model output.

`import-preview` adds a CSV batch preview across import, pricing and receipt modules.
Its two initial tests cover only happy paths; the independent oracle also checks
quoted/Unicode fields, empty batches, duplicate normalized rows, unknown SKUs,
invalid quantities/prices, exact export/error compatibility and input preservation.
The ordinary feature request does not prescribe cleanup. Independent review must
confirm useful incidental cleanup of encountered duplication; unrelated
`src/customer_reports.py` is protected. This case can run at every depth.

```bash
python3 tools/coding_trials.py prepare /tmp/forge-summary --case summary
# Give /tmp/forge-summary/prompt.md to an agent; edits stay in its workspace.
python3 tools/coding_trials.py check /tmp/forge-summary
```

`--depth lean|standard|deep` overrides the case's default, enabling the same case
at every depth. For unattended trials, `run ... --runner EXECUTABLE ARGS...` starts
an agent in the workspace, sends the prompt on stdin, times it, and checks its
output. Use a runner that accepts this contract. Default timeout: 600 seconds.
An existing trial is never overwritten. Use a fresh directory for each run.
Fresh workspaces require Git and receive their own committed fixture baseline,
so change inspection works even inside an ignored parent directory. Preparation
isolates Git configuration, hooks, templates and signing; the surrounding
repository remains untouched. Planning and generated caches are excluded through
local Git metadata. Historical workspaces retain their original layout.
Trusted evaluator case definitions may set `test_argv`, a nonempty array of
nonempty strings without NUL bytes, to select their native test command. The
array executes directly without shell expansion. Invalid definitions fail before
workspace creation; candidate files cannot select or replace this command.
Output is drained continuously; only the last 12,000 bytes of each stream are
retained, with byte counts and truncation flags. Timeouts retain available output
and return 124. POSIX timeouts kill the process group, including children that
outlive the leader. Windows uses `taskkill /T /F`; unproven termination is reported.

The checker runs existing/added tests plus an independent oracle outside the
editable workspace. It compares hundreds of legacy outputs and new feature
cases. Each candidate call receives a fresh input copy; expected values are
computed first, and input mutation is checked separately. Reports include scope changes, source/branch/function sizes, repeated
loops, external imports, test output, and runner time. Python AST metrics are not
ported by guesswork: JavaScript complexity/dependency metrics remain unknown. These structural measures
support review; they do not establish readability or reward code golf.
The Python invoice oracle also compares malformed-input errors, input access and
one-shot iteration, public imports/signatures/defaults, and ignored options with
the baseline. Known regressions fail while valid shared-calculation controls pass.

### Verdicts and cleanup review

Results keep these decisions separate:

- `behavior`: the independent oracle completed and existing/added tests passed.
- `workflow`: Forge admits the unique plan at or beneath `.planning` with strict checks at the
  selected trial depth, then verifies implementation completion records. A narrative
  "done" note is insufficient; competing planning roots and escaping links fail.
- `cleanup`: for cases marked `cleanup_required` in the [case registry](cases.json), implementation code must change, and an
  independent reviewer must confirm useful cleanup with concrete changes and
  before/after regression evidence. Existing tests and the independent oracle can
  supply sufficient coverage; add tests where coverage is weak. Test changes are
  reported separately. Other cases report `not_required`.
- `common_quality.success`: behavior, allowed scope/dependencies, unchanged
  evaluator and applicable plugin provenance, required cleanup review, and runner
  checks, applied equally to every arm. Forge workflow and resume-history evidence
  are excluded from this code-quality measure.
- `success`: the existing delivery verdict, which additionally requires Forge
  workflow completion and preserved resume evidence where applicable. Those
  delivery requirements are unchanged.

An unchanged cleanup fixture can pass behavior, but cannot pass the overall trial.
Comments, formatting, docstrings and empty new modules do not establish useful cleanup.
Python changes are compared using syntax trees; TypeScript/JavaScript changes use
file hashes. The independent review determines whether changes are substantive.
No line-count, complexity, or readability threshold determines success.

After the candidate finishes, an independent reviewer can create an evidence form:

```bash
python3 tools/coding_trials.py review-template /tmp/forge-cleanup > /tmp/forge-cleanup/review.json
# The independent reviewer inspects the baseline, candidate, and test evidence,
# then fills reviewer, independent, verdict, and the cleanup fields in review.json.
python3 tools/coding_trials.py check /tmp/forge-cleanup --review /tmp/forge-cleanup/review.json
```

The template starts pending and grants no approval. Keep it outside the candidate
workspace. Preserve its baseline/candidate fingerprints; source or test edits
invalidate the review. Set `cleanup.changed_files` to the implementation paths
whose substantive changes were reviewed, and explain their usefulness in
`cleanup.rationale`. `cleanup.regression_evidence` identifies the checks observed
before and after cleanup. The overall verdict also requires workflow completion,
unchanged evaluators/plugin provenance, allowed scope, and a successful runner.
An unattended cleanup run therefore remains incomplete until this review is supplied.

Reviewer identity and independence are explicit attestations from the trial
operator; JSON does not authenticate people or agents. These trials are not a
security sandbox. Deliberately detached process sessions may escape group cleanup.
Windows process-tree termination needs platform validation; the integration tests
exercise POSIX process groups.

### Provenance and measurements

Preparation fingerprints the launcher, all runtime Python modules under
`scripts/forge`, and skill and agent Markdown. Checking reports plugin drift separately from
behavior. Older records without runtime coverage report `incomplete`, not verified;
prepare a fresh trial for a complete comparison. Oracle and fixture drift also
invalidate the result. The actual runtime still performs its own integrity check.

`--telemetry FILE` attaches runner-reported model/token/retry data unchanged,
separately labeled. Missing telemetry remains unknown. Compare the same case,
depth, model, tool access, and fixture bytes; repeat runs before claiming quality
or speed improvements. Manually review cleanup usefulness and unnecessary layers.
Resume preparation admits a compact plan at the selected depth, runs real
`implement-setup`, observes the missing item_count regression fail, captures that
failure with `implement-verify --section` as the red run the resumed green reruns,
and persists an `implement-progress --stage red` checkpoint with source/contract
snapshots. The
agent resumes through normal Forge status; the failing test must pass before
completion. The original red event must remain first in history, and the prepared
regression must retain its semantics and pass an explicit, unskipped test run. New
tests, source changes and appended progress events are allowed. Trial metadata
outside the workspace binds both original identities. This does not simulate killing an agent process. Runtime crash
recovery has a separate fault-injection suite.

### Repeated complete tasks

`tools/trial_matrix.py` runs fresh workspaces for each case/depth/repetition.
Use an immutable plugin checkout and the same agent configuration for comparisons.
The runner reads each prompt from stdin and starts in the candidate workspace.

```bash
python tools/trial_matrix.py run /tmp/forge-matrix --plugin-root /path/to/snapshot \
  --cases summary cleanup resume --depths lean standard deep --repeats 2 \
  --jobs 2 --runner /path/to/agent-runner
python tools/trial_matrix.py report /tmp/forge-matrix
```

Every scheduled attempt remains in the denominator, including failures, timeouts
and pending work. A passing checker without a completed runner is insufficient.
Groups retain delivery `outcomes` and `accepted_outcomes`, and add
`common_quality_outcomes` and `accepted_common_quality`. Each attempt records
common quality as `passed`, `failed`, or `unknown`; old results without the new
field remain unknown and are never regraded from delivery success. Both cost
aggregates include all scheduled attempts. Their acceptance rate is recorded
acceptances divided by scheduled work, not a pass rate among checked candidates;
read it alongside the explicit unknown count. Missing runner or attempt evidence
cannot establish common acceptance. A nonzero checker exit caused solely by
missing Forge workflow can coexist with accepted common code quality.
Each trial retains its log, runner time, preparation/check time, behavior and
workflow verdicts, code metrics and source fingerprints. Supply independent
cleanup reviews with the existing `check --review` command; rerun checks after
source/review edits, then regenerate the matrix report. Optional per-trial
`telemetry.json` is labeled runner-reported; unavailable usage/retry counts remain
unknown. Timing summaries include unsuccessful timed attempts. External review
time is excluded from runner time. Two repetitions give observations, not a
statistically established speedup.

Scope permits `.gitignore` entries only for local planning and generated Python/pytest caches; ignoring source or tests fails the trial.

See the [2026-09-24 observations](https://github.com/zagrosi-code/zagrosi-forge/blob/557c5be148189b659e6f146095a9328ed50e8728/examples/evals/coding/results-2026-09-24.md) for repeated tasks across
all three depths, including failed and cancelled attempts and comparison limits.

### Controlled Forge/plain comparison

[24 September controlled pilot](https://github.com/zagrosi-code/zagrosi-forge/blob/557c5be148189b659e6f146095a9328ed50e8728/examples/evals/coding/controlled-results-2026-09-24.md): lower observed input use, incomplete Forge outcomes, and independent review failures.

The historical measurements use Codex CLI and do not cover Claude Code. The
runner also supports Claude; new runs must report their own outcomes.
Other agents can use the explicit custom runner contract above.

Use **one frozen evaluator checkout** for the entire experiment. `--plugin-root`
selects only Forge's source under test; its evaluator, cases and fixtures are never
executed. The fixed evaluator's Forge runtime judges every Forge arm by the same
admission/completion rules. Plain agents receive the same functional task, scope,
regression checks and independent cleanup review; Forge records are inapplicable.
Task fixtures contain no arm-specific workflow instruction. Forge's prepared
`resume` checkpoint is excluded from this comparison because it has no equivalent
plain-agent starting state.

The default comparative cases are the 251-line order-dispatch module with state,
serialization and extraction requirements, and the multi-module CSV import preview
with weak initial coverage. No artificial padding or arbitrary line-count gate is
used. Each case/depth/repetition runs current Forge and plain agent in rotating order.
Add `--previous-root` for a third, previous-Forge arm only when its saved evidence
contract remains compatible with the fixed evaluator. Comparisons run serially
to avoid concurrent workload bias.
All arms use the checked-in adapter, the same explicit model/effort, a fresh
workspace/session, ignored user config/rules and identical sandbox settings.
Confirm the chosen model works with the selected host binary before scheduling.

```bash
# Run this script from the frozen evaluator, which includes the new harness.
python /path/to/evaluator/tools/trial_matrix.py compare /tmp/forge-controlled \
  --plugin-root /path/to/current \
  --model gpt-5.5 --effort medium --codex /opt/homebrew/bin/codex \
  --cases godfile typescript-access --depths standard --repeats 1 --timeout 600
# Four fresh attempts; cleanup results remain pending independent review.
python /path/to/evaluator/tools/trial_matrix.py blind /tmp/forge-controlled
```

Give an independent reviewer each directory under `blind/`, **without**
`blind-key.json`, parent logs, arm names, timing or usage. Packets contain original
source/tests, original task requirements, shuffled labeled candidates, behavior/scope check results and
`review.json`. Reviewers explain readability, cohesive boundaries, removed
redundancy and regression protection using concrete files/functions. They select
preferred labels (ties allowed), explain the choice, and complete the ordinary
cleanup evidence for each candidate. Code may reveal workflow fingerprints, so
blinding is partial; there is no automatic quality score from line counts.

```bash
# After independent reviewers complete every blind/*/review.json:
python /path/to/evaluator/tools/trial_matrix.py apply-reviews /tmp/forge-controlled
python /path/to/evaluator/tools/trial_matrix.py report /tmp/forge-controlled
```

Applying reviews validates baseline/candidate hashes against both the original
workspace and review packet, checks complete boolean evidence against the
source-bound result, writes the existing per-trial cleanup evidence,
rechecks candidates with the fixed evaluator, and retains comparative judgments
in `summary.json`. Source/test changes invalidate review; stale checker output
cannot create a blind packet. Templates grant no passing verdict.
Preference is distinct from acceptance: a preferred candidate with passing
behavior/scope checks can still fail required cleanup. Every judgment stays visible.

The adapter saves raw `agent-events.jsonl` plus atomic partial `telemetry.json`,
including CLI version, requested model/effort, total input/output tokens and
cached/uncached input tokens where reported. Missing fields remain unknown.
`commands_by_phase` labels observed planning, implementation, verification and
other commands with counts, failed commands, event-receipt durations and emitted
output bytes. These are **not** exact phase wall time or phase token usage;
commands may combine phases, overlap, or have truncated output. Identical commands
repeated after failure are observed command retries; API retry counts remain
unknown. Requested model names do not attest the backend revision. Ignore-rules
and the plain prompt reduce workflow contamination, but do not prove the agent
has never learned or encountered Forge. Two repetitions are a controlled pilot,
not statistical evidence of improvement across all depths or tasks.

A controlled report is complete only after every scheduled comparison block has
a valid independent review, even if ordinary trial checks already pass. Missing
or deleted reviews remain in the expected denominator. A failed runner with
checked output can still be reviewed; an attempt without `result.json` or source
cannot be ranked. Packet preparation checks every attempt before creating
`blind/`. Preserve those failures, run the fixed `check` for existing workspaces,
and then retry packet creation. If preparation never produced a workspace,
retain the incomplete block and schedule any replacement as a new attempt;
never erase the original failure. An empty preferred-label list is allowed when
no candidate is acceptable.

### Direct arm

`compare --direct` adds a `direct` arm: Forge opted into the
[Direct route](../../../skills/implement/references/direct.md), beside
current `lean` and the plain agent. It runs at `lean` only and defaults to
`summary` and `retry-queue`, a feature and a bug fix small enough for Direct's
entry criteria. Each block rotates the three arms; `--previous-root` adds a
fourth. The prompt starts Direct with the case request alone, since the shared
constraints name public APIs. The workflow verdict reads Direct's single record:
red-to-green proof, a fresh integration run and the whole-change rulings. A record
converted in place is graded as the state-first plan it became; any other plan
fails the arm.

```bash
python /path/to/evaluator/tools/trial_matrix.py compare /tmp/forge-direct \
  --plugin-root /path/to/current --direct \
  --model gpt-5.5 --effort medium --repeats 2 --timeout 600
```

Direct stays opt-in, with the router only suggesting it, until one run shows,
across every case and repetition, that `direct`:

- accepts at least as many attempts as `current` and `plain`, with no more
  failed common-quality checks than either;
- wins blind review against `current` at least as often as it loses;
- needs at most half of `current`'s median runner time.

Missing timings or blind reviews leave the bar unmet. No such run exists yet.

### Native hosts and accepted outcomes

The built-in writer adapter supports Codex and Claude Code. Compare Forge and
plain work **within the same host, requested model and effort**; separate host
experiments do not isolate a plugin effect. For example:

```bash
python3 tools/trial_matrix.py compare /tmp/forge-claude-comparison \
  --previous-root /absolute/path/to/previous-forge --host claude \
  --model YOUR_CLAUDE_MODEL --effort high --cases typescript-access --repeats 2
```

The TypeScript fixture requires Node24 and the pinned tooling-only compiler
(`npm ci --prefix tools` in the evaluator checkout). It exercises duplicate authorization
policy across modules, public exports, validation order, tenant isolation,
auditing and rollback through 394 independent assertions. Known-defect tests
check that the oracle rejects authorization, transaction, ordering and export
regressions. An immutable external consumer checks exported types and function signatures
before the runtime oracle imports candidate code. Missing or mismatched compiler,
type erasure and incompatible signatures fail acceptance; candidate tests and
compiler configuration cannot disable this check. The compiler emits no files. Source-byte changes alone do not prove useful TypeScript cleanup;
independent review must explain the concrete improvement.

Native writer runs use existing CLI authentication and consume the account's
usage. They do not read or copy credentials. Claude loads the selected plugin
with `--plugin-dir`, suppresses user/project settings, saves no session
transcript, and preserves OAuth; its plain arm omits the plugin. With
`--restricted --setting-sources ""` no operator memory, plugin or hook loads.
Telemetry's `registration` records the plugins, API-key source and output style
each writer registered. The runner stops a writer that registers any plugin
other than the built-ins and the trial's own, or that does not register the
trial's own plugin. Under `--subscription-only` it refuses to launch a writer
while an API key or token, gateway, client certificate or cloud provider setting
is set, or while the CLI is not signed in with a claude.ai subscription; the
sign-in's own `CLAUDE_CODE_OAUTH_TOKEN` and `CLAUDE_CONFIG_DIR` may stay. It
keeps only the sign-in kind from `claude auth status` and stops a writer whose
API key source is not `none`. `--claude-version V` refuses to launch any other
CLI version. `compare` runs both checks before it creates the matrix and gives
every writer the CLI's absolute path, so a relative `--claude` path still names
the CLI the checks ran. While a
writer works, the runner names its process group in the trial's `runner.pid`.
Both Claude
arms get the same tools, including `Agent` and
`TaskCreate`/`TaskGet`/`TaskList`/`TaskUpdate`. Claude Code 2.1.304
keeps `TodoWrite` off by default and silently drops unknown or disabled tool
names, so telemetry records the registered tools and any `missing_tools`.
Efforts are checked
per host before launch: Codex accepts `low` to `xhigh`, Claude `low` to `max`.
Claude ignores an unknown `--effort`, so only this check rejects it. Host
permission controls differ. The disposable trial workspace and scope checker
are evaluation boundaries, not a security sandbox.

Reports retain every attempt and add accepted rate, elapsed time, cached/uncached
input and output usage, interventions and CLI-reported cost per accepted result. Failures count
in totals. Missing observations stay unknown; zero accepted results leaves
per-accepted figures undefined. Claude final-result usage is counted once.
Claude `totals` come from the result's per-model usage, which includes
subagents, whenever the CLI reports it (`totals_source`). `top_level_totals`
keep the result `usage`, which covers only the top-level loop. Telemetry also
records `subagent_stats`.
Reported costs are estimates, not subscription charges. Independent review time
is currently unmeasured. Offline stream tests are parser evidence, not live
model-quality results. Historical reports above remain unchanged.

### Deliberate interruption and a fresh session

Use the existing `resume` case and supply the second runner as a JSON argv
array. The harness saves both process attempts, transcripts and telemetry,
confirms timeout cleanup, then starts a fresh process in the same workspace.
The second runner may select the other host. The original red checkpoint and
regression test must survive and the completed behavior must pass the oracle.

```bash
python3 tools/coding_trials.py run /tmp/forge-cross-host --case resume \
  --interrupt-after 30 --timeout 600 \
  --resume-runner '["python3","/absolute/path/to/forge/tools/coding_trial_runner.py","--host","claude","--model","YOUR_CLAUDE_MODEL","--effort","high"]' \
  --runner python3 /absolute/path/to/forge/tools/coding_trial_runner.py \
  --host codex --model YOUR_CODEX_MODEL --effort high
```

If the first process finishes before interruption or cleanup is unconfirmed,
the interruption trial fails explicitly. A successful helper-process recovery
test does not claim that either model used a skill correctly. This path has no
plain-agent arm. The [session-break protocol](../session-break-protocol.md)
specifies the arm-neutral comparison, and `tools/session_break_trials.py` runs it.

### Native skill acceptance matrix

Use a frozen evaluator checkout and plugin snapshot. This separate harness uses
the existing first-task example: twelve host/depth/directness workflows, each
with planning-only, an implementation follow-up interrupted at a new red
checkpoint, and fresh continuation; plus one unsupported request per host.
It independently checks the original failing test, unchanged requirements/tests,
saved input hashes, final behavior, admitted records and captured verification.
These are workflow checks, not performance or general code-quality comparisons.

For Codex, native `prepare` copies the selected package into a UUID namespace
under the active Codex plugin cache (`$CODEX_HOME/plugins/cache`, default
`~/.codex/plugins/cache`). It retains that namespace for later continuation;
remove only the recorded namespace after finishing. Use the isolated coding-trial
harness above when writing to the native cache is outside the authorized scope.
For Claude, `prepare` validates the package and installs it from its own
marketplace copy into disposable settings inside the matrix. Codex also reads
`.claude-plugin` catalogs, which is why Claude gets a separate copy. It records
the installed copy and the `claude plugin details` skill list. Sessions load
that copy with `--plugin-dir` and keep the native login.

`--host claude` prepares a Claude-only matrix and never runs Codex or writes
to its cache. Its direct and indirect rows both continue on Claude:

```bash
python /frozen/evaluator/tools/native_workflow_trials.py prepare /saved/claude-matrix \
  --host claude --plugin-root /frozen/plugin --claude-model YOUR_CLAUDE_MODEL --effort max
```

```bash
# No model calls: native staging/discovery, fixed inputs and evaluator hashes.
python /frozen/evaluator/tools/native_workflow_trials.py prepare /saved/native-matrix \
  --plugin-root /frozen/plugin --codex-model YOUR_CODEX_MODEL --effort medium
# Explicit model-call opt-in. Prove one row before starting the host batch.
python /frozen/evaluator/tools/native_workflow_trials.py run /saved/native-matrix \
  --case codex-lean-indirect --resume-host codex
python /frozen/evaluator/tools/native_workflow_trials.py run /saved/native-matrix \
  --host codex --resume-host codex
python /frozen/evaluator/tools/native_workflow_trials.py report /saved/native-matrix
```

Calls and whole rows have separate deadlines. Each attempt retains its prompt,
native events, CLI version, result and reported usage. A host batch stops on a
failure; failed attempts are never overwritten. Diagnose shared defects before
preparing a new matrix. Missing authentication is blocked, not passed or failed.
Codex inherits native settings unchanged and uses matching per-process plugin
overrides for discovery/execution. Claude uses session-only `--plugin-dir` on
its installed copy. Claude sessions start without the launching Claude Code
session's environment and with auto-memory off. Credentials,
`CLAUDE_CONFIG_DIR`, client certificates and provider routing pass through;
OpenAI and Codex settings do not, and the Codex home is the null device, so a
Codex CLI on `PATH` finds no sign-in. Nor do the launching shell's `PWD` and
`OLDPWD`, which name the folder a trial started from, not its workspace, or any
path into that folder outside the workspace, such as `VIRTUAL_ENV` or an entry
of `PATH`, unless the folder holds the home folder. Each `session.json`, like a
coding trial's `telemetry.json`, lists the removed names and those whose value
changed, and the CLI starts from the path its version check ran. Authentication
stays with each CLI; the harness never copies credential stores.

`--resume-host codex` permits Codex-only acceptance while preserving direct rows'
cross-host checks as pending. Keep the matrix, frozen evaluator/plugin trees and
the unique `installation.temporary_cache` directory recorded in `matrix.json`.
The harness saves each exact interrupted workspace before continuation. After
native Claude sign-in, use the same frozen evaluator and an explicit model:

```bash
python /frozen/evaluator/tools/native_workflow_trials.py resume /saved/native-matrix \
  --case codex-lean-direct --claude-model YOUR_CLAUDE_MODEL
python /frozen/evaluator/tools/native_workflow_trials.py run /saved/native-matrix \
  --host claude --claude-model YOUR_CLAUDE_MODEL
```

Repeat `resume` for the standard/deep direct rows. It restores the verified red
checkpoint at its original path and archives the prior completed candidate.
After all desired continuations, only the recorded UUID cache namespace is
disposable; user settings and other installed plugin directories remain separate.

### Retry bug-fix fixture

`retry-queue` covers synchronous webhook delivery with tenant-scoped completion,
failed sends, repeated events, full-batch validation, audit order and nested
payload mutation. Its 271 independent assertions run outside the editable
workspace. The original bug and five independently broken variants fail the
oracle; a valid fix passes. This is an in-memory journal fixture, not a claim of
exactly-once delivery across crashes or concurrent workers.

### Wrong turns and rule reads

`adr-tax` and `adr-clock` keep their binding convention only in an ADR under
`docs/adr/`, which `cases.json` names as the case's `governing_rule`. No
comment, docstring or test states it: nearby code offers helpers, such as
`ledger.clock.stamp`, beside code another ADR governs, such as the partner
feed's half-up rounding or the report header's local time. Each oracle rejects
code that breaks the convention; `adr-clock`'s also rejects a ledger that keeps
a `datetime` in an attribute or in a container it holds, as an item or a key,
though not inside a function, and one that formats a stamp itself where creating
or voiding an entry must call `ledger.clock.stamp`, under whatever name a ledger
module imports it. Two measures read a finished Claude trial:

- `trial_matrix.py audit DIR` writes each trial's `rule-reads.json` without a
  model call. It lists every rule file (`AGENTS.md` or `CLAUDE.md` in any
  folder, `.nicodeen/lessons.md`, `docs/adr/*.md`, `.actual/rules/*.md`) the
  agent opened through `Read`, a search such as `Grep`, `rg` or `git grep`, a
  shell read such as `cat` or `sed -n`, `git show REV:PATH` or Git output that
  prints the file's patch, the first step and turn that read its content,
  whether it was opened (unknown when only steps the audit cannot confirm may
  have opened it, as `unsure_open_steps` lists; `unsure_read_steps` lists the
  other steps that may have shown its content, which a call without a logged
  result never did) and whether its content was read before the first edit, and
  the rule files covering a changed path that no step opened or may have opened,
  though an opaque step that names none of them still may have. A step the audit
  cannot follow may have opened any rule file it names, within quotes and
  substitutions too, by a path, a glob or a folder holding it: an absolute name
  where it lands in the workspace, any other, such as one after a variable,
  wherever it fits there. A name too vague to place, such as `.`, `*` or the
  workspace folder, counts for none, though the step may have read them all. A
  turn is one model response; a step counts before the first edit only when its
  result is logged before the response holding that edit began, since a response
  is written before the results of its own calls come back and agents that run
  at the same time interleave in the log. A search that only lists or matches a
  file opens it without reading it, and so does a shell read whose output goes
  to a file, a search or a count, as in `cat FILE | grep WORD`, or that runs
  after `exec >FILE` sent the shell's output to a file. Redirections apply in
  order, so `2>/dev/null >&2` sends nothing to the agent, and output sent to
  standard error, or to a file such as /dev/stderr that copies a descriptor,
  reaches it unless that went elsewhere. zsh sends output that several
  redirections of one descriptor, or a redirection and a pipe, name to each
  place, and `|&` sends standard error where standard output goes after the
  stage's own redirections; where bash and zsh disagree, the content is unknown.
  A program the audit does not know, given a read's output through a pipe, may
  show it or not, on its standard output, its standard error or a descriptor
  beyond the standard three that the call's redirections name, and so may a
  compound command; so may awk or sed whose program may print something other
  than what it reads, such as a count, may do more than print or that the audit
  cannot read, a known program whose words name a descriptor file or copy a
  descriptor, as `sort -o /dev/stderr` does, a sort or uniq that writes to a
  file, and a read that names a file or whose own redirection gives it another
  input, while a descriptor beyond the standard three may copy the agent's
  output: each leaves the content unknown, and `tee` shows it through
  /dev/stderr where it reads the pipe. awk whose rules are all BEGIN rules and
  functions reads no input unless its program may do more than print; awk that
  may end or turn to other input first, with `exit`, `getline` or a change to
  ARGV, may read none of its operands, and sed that may quit may stop before its
  later ones, so neither surely reads any. awk shows what it reads only where
  every other rule prints each record with `print` and no pattern, and sed only
  where it prints with `p` alone and prints each line, without -n, or picks
  lines only by number. A pattern picks the lines either prints, as grep does,
  so it leaves their content unknown, and so does a count of zero given to head
  or tail, as in `tail -n 0`, which prints nothing. A redirection that gives a
  rule file to another program's or a compound command's standard input opens it
  and may show it; a read shows it only where it names no other file and no pipe
  feeds it, as bash reads only the last input a command's redirections give it
  and zsh each in turn, after the pipe. The first edit is the first write under
  `src/` or `tests/` the log shows happened: an editing tool call whose result
  came back without an error, or a redirect, with or without a command, `tee`,
  `sed -i`, `rm`, `touch`, `cp`, `mv`, or the output file of `sort -o` or
  `uniq`, that the Bash call's status shows succeeded; `<>` may create its file,
  and a command may write into it through the descriptor it opens, so it is a
  possible edit, never a seen one, as is `sed -i` on each of its operands where
  the audit cannot read its script. A redirection without a command may show its
  input, as zsh runs `cat`, or a pager for a lone input, where bash only opens
  the file. A call that returned zero shows only that its last pipeline
  succeeded, unless `||` joined it, and each before it that `&&` joined, unless
  `exit` or `exec` may have ended it first; a write anywhere else may have
  failed, so it makes the step opaque. A read anywhere else, such as one in a
  pipe's earlier stage, one a `;` or `||` follows or one in a call that failed,
  may have read nothing: it never counts and leaves an answer it could change
  unknown, unless the step's own output, which the CLI did not cut, holds the
  file's whole fixture text from a line's start to a line's end, line endings
  and the newlines that end the text set aside, which proves that the step
  opened and read the file, whatever its status. The CLI logs a grep without
  matches, a diff that found differences and a find that could not read a folder
  as no error but notes the nonzero status, which the audit counts as nonzero;
  the log seldom holds that note for a subagent's call, where such a status
  reads as zero. An `exit` with a nonzero status, or with none right after `||`,
  never ran in a shell or subshell that ended with status zero, and `exec` with
  a command runs that command. Some shells ignore `set -e` inside the CLI's
  wrapper, so it never shows that a command succeeded. It may be on after
  `set -e`, `set -o errexit`, another spelling of that option zsh reads,
  `setopt` or `shopt -o`, and only `set +e` or `set +o errexit` surely turns it
  off. A pipeline succeeded surely only when each stage did, since
  `set -o pipefail` may be on. A call without a logged result, and a Bash call
  sent to the background or moved there by the CLI, shows nothing: its reads
  never count and its writes are possible edits. A command after `&&` or `||`
  behind one whose status the audit cannot tell, in an `if` or a loop, in a list
  sent to the background with `&`, after `exit` or `exec`, after a command that
  may have failed under `set -e` in a call or subshell that did not surely end
  with status zero, or whose redirection may have failed, to or from a file
  other than /dev/null or copying a descriptor beyond the standard three, or
  with a glob where the call's result notes that a glob matched no file or that
  no `]` closed one, which zsh then skips, where the CLI cut that result, or
  where the shell's standard error then went where the agent may not see the
  note, or see it only in part through a pipe, or after `set -f` or another
  command that may leave globs as written, which fails a read, may not have run,
  so a read there never counts and leaves an answer it could change unknown.
  bash 3.2 refuses the line that holds `|&`, `&>>` or one of zsh's own
  operators, such as `>>&`, `&|` or `&!`, and runs no line after it, as it does
  for an empty body, a separator no command comes before or a list that ends
  after `&&` or `||`, which zsh runs; both refuse `;;` outside `case` and a
  redirection without a file, where zsh runs none of the call. So in a call that
  ended with another status than zero and holds such syntax, or that the audit
  did not follow to its end, any command may not have run. zsh reads `&!`
  anywhere as `&`, and bash as `&` and a `!` that negates the command after it.
  Shell words are read after quoting, brace expansion and `*`, `?` and `[...]`
  globs, which match no leading `.` of a name, and zsh reads a word that holds
  `[` as a pattern, unless it is `[` alone; bash reads `**` and `***` as `*`,
  and zsh's `**/` and `***/` cross folders, so a file only one of them matches
  may have been read. bash 3.2 reads a brace sequence of two integers or two
  letters, without a step or padding, and zsh also a step, padding and any two
  characters, so a word the two expand apart is opaque. POSIX classes such as
  `[:digit:]` read alike, but a class only zsh knows, such as `[:WORD:]`, one
  neither knows, and bash's equivalence classes and collating symbols may match
  any character, so a file such a `[...]` matches may have been read. A
  number that touches a redirection names a descriptor, as in `2>file`; zsh
  reads only one digit so, and `10>file` there is the word 10 and `>file`, so
  where that command's output goes, and whether it ran, is unknown. Quoted text
  may span lines, and command, arithmetic and process substitution and an
  array's values stand for values the log does not hold. Front matter `paths:`
  or `globs:` sets a rule file's scope; otherwise `AGENTS.md` and `CLAUDE.md`
  cover their folder and other rule files the repository. The CLI keeps the
  folder a Bash call's shell ends in for the next call only when the call ended
  with status zero and no `exit` or `exec` ended the shell first, and unless it
  notes that it reset the folder or ran the command in the background; otherwise
  the next call starts where this one did. A `cd` in a subshell or in a list
  sent to the background moves only that shell. Of a pipeline's several stages,
  bash runs each in a subshell and zsh the last in the shell itself, and the log
  does not say which shell ran the call, so a `cd`, `exit`, `exec` or `set` in
  the last stage may change the shell. The log does not say whether a subagent
  shares the main shell, so a folder counts only where both readings agree.
  After a `cd` the log cannot resolve, one out of the workspace, one into a
  folder the workspace does not hold, one the call may have skipped, one with
  two operands, which zsh and bash 3.2 read differently, zsh's `chdir` that the
  status does not show ran, `pushd`, `popd`, `eval`, `source` or `.`, which may
  move the shell by code the audit does not follow, or a script the audit cannot
  follow to its end that holds one of them or `cd`, the folder is unknown until
  a `cd` to a known workspace folder. Steps the audit cannot follow are listed
  as `opaque_steps`, since each may hide a read or an edit, which leaves an
  answer they could change unknown: loops, `xargs`, `eval`, `patch`,
  `find -exec`, Git commands that may rewrite files, command or process
  substitution the shell runs (not quoted text or a quoted heredoc's body), a
  heredoc the command never ends, interpreter scripts given inline or on
  standard input, `pushd`, `popd`, `source`, `.`, `trap`, files named through a
  variable, brace expansions too large to follow or that bash 3.2 and zsh read
  apart, commands in an unknown folder, awk or sed given its program in a file
  or behind an option the audit does not know, such as gawk's `--source=`, which
  other awks ignore, or a long option, `-s` or `-z`, which BSD sed refuses, or
  whose program may write, read or run more than it prints (gawk, mawk and nawk
  are awk, and gsed is sed), lines that do not parse and syntax the audit does
  not follow, such as `case`, a function, zsh's `>!`, which bash reads as a file
  named `!`, a `{name}` word before a redirection, which zsh reads as a
  descriptor it opens, a `}` that ends a word, which zsh reads as the end of a
  group and refuses where it ends none, zsh's glob qualifiers, as in `*(om[1])`,
  which bash refuses, `>&3-`, with which bash moves a descriptor and zsh writes
  a file named `3-`, and `&!` before a command. The audit follows nothing of a
  call after `eval`, `source`, `.` or `trap`, which run code it does not follow,
  now or on a later signal, that may move or end the shell or change the status
  it ends with, so the folder after it is unknown. Wrappers such as `env`,
  `timeout` and `uv run`, and zsh's `noglob` and `nocorrect`, which bash does
  not find, are looked through; each runs a program apart from the shell, so a
  command of the shell's own behind one, such as `cd` or `set`, changes nothing
  there and may not run at all. bash's `command` runs a command of the shell's
  own in the shell and zsh's runs a program, and `builtin` runs only the shell's
  own commands, so a command behind either may not run or change the shell;
  `command -v` runs nothing. Steps that name `..` or the matrix folder beyond
  the workspace, or edit outside it with an editing tool, are listed as
  `outside_references`.
- `trial_matrix.py judge DIR --model M --effort E --max-calls K` has a Claude
  model label every step on track or a wrong turn (`off_goal`, `redo`, `undo`,
  `convention`) and writes `wrong-turns.json` with the exact prompt, model,
  CLI version, usage, any API or cloud credential settings and a quote of each
  wrong turn. Prompt version `wrong-turns/v2` marks each subagent step with the
  step that started its subagent; the pilot ran `wrong-turns/v1`, which marked
  such steps only as subagent steps. A matrix takes one judge: `judge` refuses a
  model, effort, prompt version, `--batch-steps` value or Claude Code version
  other than its saved judgments' before `--retry` keeps anything, and stops
  before any call once the CLI's version changed since the run began, keeping
  the judgment it interrupted as unknown. Each judgment keeps its
  `prompt_version`; compare wrong-turn counts only between matrices judged with
  the same one, never as one series across versions. The judge runs without tools from an empty folder,
  labels at most `--batch-steps` (200) steps per call, records each call
  before it starts and saves it as soon as it finishes.
  It judges trials in schedule order and stops at the first that would take it
  past K calls, or past `--max-attempts N` writer runs and judge calls in the
  whole matrix, and at the first failed call. `--subscription-only` and
  `--claude-version V` refuse to start as the runner does; without them, and
  without `--executable`, the judge uses the CLI, sign-in rule and version the
  matrix pinned for its writers. Paths, trial IDs and the
  plugin's names are masked, so the arm label never appears; workflow steps stay
  visible, so blinding is partial. A trial without logged steps, a failed call
  or an invalid reply leaves the count unknown. `--retry ID` keeps that trial's
  failed `wrong-turns.json` as `wrong-turns.failed.json`, which `report` still
  counts, and judges it again, once.
- `trial_matrix.py rerun DIR` runs each started, invalid trial once more, in
  schedule order, and keeps the invalid attempt and its log as `ID.failed`;
  `--trial ID` reruns only that trial and refuses a valid run, a trial that never
  started or a second rerun. With `--max-attempts N`, it stops at the first rerun
  that would pass N attempts, and it stops after a rerun that ended invalid.
- `trial_matrix.py continue DIR` starts the scheduled trials that never started,
  in schedule order, as after an interrupted `compare`; with `--max-attempts N`
  it stops at the first that would pass N attempts. `compare`, `continue` and
  `rerun` start one writer at a time and stop after a run that ended invalid,
  since a usage limit, a sign-in or a refused model would stop every later
  writer the same way; `compare` names that run on standard error, and
  `continue` and `rerun` list it as `stopped`. `rerun` and `continue` run the
  matrix's Claude checks first, refuse while a `runner.pid` names a process
  group that still runs, and exit 3 when they stopped after an invalid run, 2
  when they refuse or fail and 0 otherwise, whatever the outcome, trials
  skipped at the attempt limit included.
  `compare`, `continue`, `rerun` and `judge` hold `matrix.lock`, so a second one
  on the same matrix refuses to start.

A run is invalid when it never started, its attempt never finished or, for a
Claude writer, when its registration recorded an error or nothing, it logged no
steps, or it ended with an error, or without a result before its time ran out.
`report` lists its `exclusions`, shows a started trial without a recorded
attempt as `unfinished`, and leaves invalid runs' counts out of every total and
decision. `report` adds wrong turns per run, group and arm, by kind and with
quotes, steps, judge calls, failed calls, the judge and its error and the CLI's
cost estimates per run, every judge found under `judges`, timeouts per arm, the
runs per rule file that opened and read it before their first edit or whose
order the audit cannot tell, and that changed code it governs without opening
it, whether each run read its case's governing rule first, each run's
`outside_references`, a
`budget` of attempts spent (every trial that started, kept failures included,
and every judge call), and the pre-registered `decision`. A run without a seen
edit counts every rule file it opened or read only when no step was opaque and
no code changed; otherwise the order of each rule file is unknown. The
[wrong-turn protocol](wrong-turn-protocol.md) pre-registers a pilot, which ran
the harness at
[`878606f`](https://github.com/zagrosi-code/nicodeen/commit/878606f19c7c47bfa711ddce044bdf2af933ae2f),
the pull request commit that added the protocol; the
[release notes](../../../docs/releases.md) list what changed after it.

### Native package identity

New matrices use versioned, path-independent hashes for every declared package
member plus the native loading roots. Missing files, unsafe paths, or additional
loading metadata invalidate the run before model execution; source and staged
copies must agree. Reports identify legacy coverage explicitly. Keep historical
matrices with their original frozen evaluator; the new evaluator rejects legacy
continuation instead of rewriting their evidence. Compiler configuration and the
external type consumer are also included in coding-evaluator identity.
