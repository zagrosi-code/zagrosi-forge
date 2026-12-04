# Build measurements

Use `build-report` to see what nicodeen measured while a plan was being implemented. It reads the selected plan and any observations you explicitly supply. It does not run a check, contact a provider, or inspect your chat history.

```sh
python3 scripts/zagrosi_skills.py build-report --planning-dir plans/import
python3 scripts/zagrosi_skills.py build-report --planning-dir plans/import --section section-01-parse
python3 scripts/zagrosi_skills.py build-report --planning-dir plans/import --group pr-42-verified.json
```

Pass `--group` again for more groups in the same plan. The committed plan digest must match and the checkout must contain the recorded commit and tree. The report adds a row for each named pull request. A PR row counts the group checks explicitly bound to that PR and telemetry explicitly assigned to its `pr:<identifier>` scope. Its separate `section_history` field describes local work on member sections, which may also belong to other PRs. Each group row identifies its checks, commit, tree and target. The overall summary counts a unique execution once across all scopes. Selecting one member of a larger group excludes that group-wide check and whole-PR telemetry. Imported handoff history does not add executions.

## Checks and time

Each captured command gets a unique execution ID. A command captured once for both a section and integration counts once in the summary and appears under both scopes. Running the same command twice produces two IDs. `repeated_checks` counts invocations after the first for each exact argument list, and `repeated_commands` identifies those commands. Failed and timed-out checks count as work. The exit code and any group snapshot failure determine their outcome.

`check_seconds` adds command durations. `check_wall_span_seconds` measures time between the earliest recorded start and the latest finish, including gaps between checks. Parallel checks may overlap. These intervals cover recorded checks only. Missing duration or clock data leaves the corresponding total unknown.

Ordinary capture history, compatibility pairs and their prior attempts, state-first checks and a Direct record's checks all contribute. A Direct record's red runs, baseline and green check count under `section-01-direct` and its final suite under `integration`. State-first plans and Direct records write a small measurement record alongside their local verification receipts so a retry survives replacement of the visible status. A manual attestation or reported command has no measured execution. An interrupted capture without an execution ID, a legacy receipt, or a section with no retained measurement leaves the relevant total `null`. Fields beginning with `observed_` give the amount established by the supplied evidence. Deleting local records can reduce this amount.

## Attribute reviews and context

Pass the section name and file for each review or usage observation. Use `integration` for work spanning the plan. When a group names a PR, use `--review pr:42 pr-review.json` or `--usage pr:42 writer.jsonl` to attribute a whole session directly to PR 42. A dedicated review file contributes both review and usage observations. Only attribute a review session containing the review you intend to count.

```sh
python3 scripts/zagrosi_skills.py build-report --planning-dir plans/import \
  --usage section-01-parse writer.jsonl \
  --review section-01-parse provider-review.json
```

Supported files include nicodeen's `provider-review` JSON, native Codex execution JSONL with a thread ID and turn results, Codex rollout JSONL with session metadata, cumulative token usage and task completion, Claude JSON or stream JSONL with a session ID, and Claude Code session transcripts, where a subagent's transcript is its own session. A forked or spawned Codex rollout that repeats its parent's session metadata reads as its own thread, and token counts copied with its parent's history stay the parent's. Claude result totals use per-model usage when available, including cache reads and writes. Codex input tokens already include cached inputs. Cached inputs are a subset of `input_tokens`. Aggregate context usage expresses tokens processed across requests, not peak context-window occupancy.

Repeated copies of a native session, cumulative checkpoints, or streaming updates to one Claude message count once. A provider review with a native session ID can be paired with its original transcript. Contradictory session totals, interrupted runs, missing provider fields or missing section attribution leave complete totals unknown. The same session cannot be charged to two sections. Older nicodeen review files without a unique execution ID can establish an observed review, while their exact round count stays unknown. The report never includes conversation text or provider output.

## Usage lines

`status` and Finish add `usage`: one line per stage and per delegated role. Finish is the final `postflight --phase implement`, a state-first plan's full-suite `implement-verify` or a Direct record's review. `next-section` adds the same lines for state-first plans and Direct records, whose status it returns.

```text
plan: 812,430 in (91% cached), 12,040 out, 38m 12s, claude-opus-5-5
section-01-parse: 1,204,118 in (94% cached), 20,512 out, 41m 03s, claude-opus-5-5
section-01-parse reviewer: 96,211 in (72% cached), 3,804 out, 2m 40s, claude-sonnet-5-5
section-02-store (open): 230,960 in (88% cached), 4,102 out, 9m 15s, claude-opus-5-5
```

Input counts every input token, cached ones included, and the percentage is the cached share, so a cache-heavy stage explains itself. Wall time is the stage's span; for a role, from its first request to its last. Stages come from the plan's own records: `plan` runs from plan setup to implementation setup, each section from the previous stage's end to its record, and `finish` from there to Finish, or to now until Finish runs. Sections whose work started inside the previous section's stage, such as parallel sections, share one stage named `a + b`. A state-first plan has a stage per section, the first from plan setup, and `finish`; a section reopened after it was done is open again; a Direct record has one `direct` stage, which ends at its review, or now before it.

Usage comes from the host's own transcripts on this machine: Claude Code session transcripts with their subagents, and Codex rollouts with the threads they spawned. Each plan command run inside Claude Code or Codex (`plan-setup`, `implement-setup`, `implement-progress`, `implement-verify`, `implement-record-section`, `direct` and the implement postflight) links its session to the plan in `nicodeen-usage.json` in the Git common directory of the planning directory, else of the target, which every worktree of a clone shares and Git never commits. Where `.git` refuses writes, as in Codex's sandbox, the link goes to `implementation/verification/usage/` in the planning directory, a folder whose own `.gitignore` keeps it out of Git. Without a Git repository, no session is linked. Finish and `implement-record-section` link their session before counting, so a session whose first plan command is Finish still counts; a link that fails adds a `partial` note. Links stay on this machine: they are never committed, the plan's records never name a session, and the lines never show session IDs, transcript paths or conversation text. `status` and `next-section` link nothing, so a session that never ran a plan command, such as one that only reviewed code, is not counted.

The lines never guess. Without a linked session, `usage` says `unavailable`. An open stage without requests yet reads `no usage recorded yet`. A closed stage that no transcript of a linked session or of its delegated agents covers, such as one run before 0.8.6, reads `unavailable (no linked transcript covers it)`; until their own record closes them, `finish` and `direct` close at the time of reading. A linked session without a transcript here, or transcript lines that cannot be read, add a `partial` note. A request repeated across lines, the history a resumed session or a forked Codex thread copied, and an archived rollout count once. Stages are time windows, so other work a linked session does meanwhile counts toward the stage it falls in. Provider reviews run as separate processes stay with `build-report --review`, and detached runs have no usage lines.

### Budgets

An optional `.nicodeen/config.json` in the target sets a token budget per section for each depth:

```json
{"budgets": {"lean": {"section_tokens": 2000000}, "standard": {"section_tokens": 4000000}}}
```

A section's tokens are its input, cached included, plus output, from the writer and every delegated agent while the section was open. A section over its depth's budget gets a warning in `status`, at Finish and in its `implement-record-section` output; a shared stage gets one budget per section. State-first plans use the `lean` budget; Direct records have none. Budgets only warn: they never stop work or change an exit code. Without a budget, recording a section reads no transcript. Receipts observe the target's files, so changing the config after `implement-verify` means capturing that check again, as after any edit, unless Git ignores `.nicodeen/`.
