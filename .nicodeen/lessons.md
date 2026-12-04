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

## The push rules read HEAD when the call starts
applies_when: changing force-push-default or how the guard finds the branch a push sends
retire_when: pushes follow branch switches in the same call, failed switches and both readings of one Codex call included
A fix that followed switches was reverted: a failed `git checkout -b tmp` joined by `;` or a newline let `git push -f origin HEAD` force the default branch, and `git checkout main --` switches branches.

## Shell syntax the guard reads must never hide later commands
applies_when: teaching guard_shell new syntax such as `[[ ]]`, `NAME=( )` or `(( ))`
retire_when: the parser reads those as bash does, and as dash does under `sh`
A reverted test mode started at a quoted `[[` or one after a redirect and swallowed the commands after it; process substitution inside `[[ ]]` and arrays runs, and dash runs `[[` and `((` as commands and subshells. Check each new form against the old reading's denials.

## A moved Git variable stays a guard-error for Git commands
applies_when: relaxing variables such as GIT_DIR or HOME for Git commands
retire_when: force-push-default reads the default branch of the repository a moved variable names
With push-remote disabled, a force push under a moved GIT_DIR to a default other than main or master passed, so that part of a fix was reverted.

## Clean filters can store a file's bytes as they are
applies_when: changing binary-commit for files with a `filter` attribute
retire_when: only pointer drivers such as Git LFS count as stored small
A driver like `cat` or git-crypt still commits the large binary.

## Guard gaps left open by the whole-change re-review
applies_when: changing the delete, push, secret or tamper rules of the guard
retire_when: each item below is fixed with a test
Remove-Item pipelines judge only the first operand of a feeding Get-ChildItem or Get-Item; URL push destinations compare remote URLs without insteadOf; wrappers with their own write options, such as `time -o`, are skipped; brace alternatives past the candidate cap go untested; `_GET_ITEM_VALUES` repeats `_REMOVE_ITEM_VALUES`; hooks.md still words the self-ignoring log folder loosely; the drift answer exits 1, so the call passes, on RecursionError or OSError while reading stdin.

## Mutation runs here regenerate the runtime manifest first
applies_when: running mutation-gate or another mutant run over scripts/forge modules
retire_when: the helper's runtime integrity check ignores mutation copies
The helper refuses modules whose hashes no longer match, so mutants die for that reason alone and the score overstates the tests. Start the test command with `python3 tools/update_runtime_manifest.py`.

## A folder or variable two outcomes disagree on is unknown
applies_when: changing how guard_shell joins state, or adding or changing a rule that resolves paths
retire_when: guard_shell carries every value a folder or variable may hold, and each rule judges each one
Every path rule must deny what an unknown folder or value may reach: marking states unknown first let secret-read and guard-tamper pass reads and writes the old reading denied, such as `[ -d ~/.aws ] && cd ~/.aws; cat credentials`. The cost is friction: after `source`, `.`, an unread `eval` or a `.ps1` script, relative deletes and reads and every Git command are denied, while a value naming no secret or guarded file still passes both rules.
