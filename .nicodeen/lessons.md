## Attestations count no-verdict exits as failing-first runs
applies_when: changing attestation_records `_failures` or the attestation statement
retire_when: the statement counts only exits with a verdict (not 125 or 130) as failing first, with its format version raised
The review packet already leaves out 125, 126, 127 and 130.

## Plan commands other than review-findings check wait on a capture
applies_when: running review-map, review-packet, review-findings confirm, implement-record-section or another command that writes plan state during a background implement-verify capture
retire_when: those commands report a running capture at once instead of waiting on its lock
`review-findings check` no longer waits; the others hold the plan's verification lock, which a capture holds for its whole run, so run them after it ends.

## Codex sandboxes keep .git read-only
applies_when: a command writes under the Git common dir, such as the usage link store or a ledger
retire_when: Codex sandboxes allow writes under .git
The usage link falls back to the plan's self-ignoring `implementation/verification/usage/` folder on a permission or read-only error, and readers merge both stores.

## Read-only commands must not need a temporary file
applies_when: running Git or another child process from status, next-section, Finish or another viewer
retire_when: child_process.execute passes stdin without a temporary file
Sandboxes can refuse the temporary directory; `provenance.git` uses pipes only. A store lookup through `team_git._run` was reverted for this.

## JSON nested too deep raises RecursionError before Python 3.14
applies_when: parsing JSON nicodeen did not write, such as transcripts, telemetry, receipts or configs
retire_when: requires-python is 3.14 or later
Catch it beside ValueError; Python 3.14 raises ValueError instead, so a 3.14-only run never shows the gap.

## Find paths in JSON files by parsed value
applies_when: a test looks for a path inside a JSON file
retire_when: the suite stops running on Windows
Windows paths are escaped in JSON text, so a raw-text search never matches there.

## On Windows a replace fails while a reader holds the file
applies_when: writing a shared JSON store that commands read without its lock, such as nicodeen-usage.json
retire_when: readers take the store lock too
A write retries the replace there for up to 2 s; past that, the usage link lands in the plan's ignored folder, which readers also read.

## Sealed release tests pin a version main may take first
applies_when: sealing tests for a requirement that names a release version
retire_when: sealed release tests derive the version from main and the version policy
Main took 0.8.4 and then 0.8.5 first, so this plan resealed its release test twice; the last one checks the policy, not a number.

## Git before 2.31 echoes --path-format
applies_when: running `git rev-parse` with `--path-format`, as delivery.py and tests still do
retire_when: nicodeen requires Git 2.31 or later
Older Git prints the unknown option ahead of its answer and exits 0. The usage store lookup asks without it and anchors a relative answer at the folder it ran in.

## Keep large parameters out of pytest test IDs
applies_when: parametrizing a test with a long string or another large value
retire_when: the suite requires pytest 9 or later, which shortens long string IDs
pytest 8 puts a string parameter whole into the test ID, and PYTEST_CURRENT_TEST hands that ID to every child process; past 128 KiB Linux refuses to start them (E2BIG). Give such a case `pytest.param(..., id=...)`.

## Team tests can fail while another full suite runs
applies_when: a full-suite capture fails only in tests/test_team_*.py while another session runs its own suite on the same machine
retire_when: the team tests pass under xdist on a machine already busy with another suite
Nineteen failed at a load near 180 on 18 cores, then passed rerun alone at that load and in the next captures; check `uptime` and capture again before suspecting the change.

## Merge main into a branch a pilot ran from
applies_when: a pre-registration, pilot or report names a commit on a branch that main has moved past
retire_when: pre-registrations name a tag or a tree instead of a commit
Rebasing rewrote the commit that added the wrong-turn protocol, so the protocol's claim that the pilot ran the harness at that commit no longer held on the branch. Merge main instead, so the named commit stays in history.

## A judge prompt change takes a new prompt version
applies_when: changing what tools/coding_trial_judge.py sends the judge
retire_when: judgments record a hash of the prompt template instead of a version label
Each judgment records `PROMPT_VERSION`, `judge` refuses to mix versions in one matrix, and the protocol and sealed tests pin the registered one, so a prompt change needs a new version, a note on what changed and resealed pins.

## Build matrix test fixtures as valid runs
applies_when: writing tests that judge, audit or report trial matrices
retire_when: matrix test fixtures come from one shared helper that writes valid runs
The pre-registered validity rule excludes a run without the runner's records (`runner` in trial.json, a telemetry registration, a result), so a test that skips them sees the run excluded instead of judged. Six sealed tests did and were resealed.

## Audit a saved matrix again at its original path
applies_when: auditing a saved trial matrix again after the audit changes
retire_when: trial logs record paths relative to the workspace
Logs record absolute paths, so a copy at another path no longer matches its workspace and every read lands outside it. Move the copy back to the original path, or audit in place.
