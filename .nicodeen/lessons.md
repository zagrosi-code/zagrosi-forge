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

## Errored wrong versions lack an ignored-count test
applies_when: changing review_map._index_mutants counts for hand-written rows
retire_when: a test covers an errored wrong version counted only on the changed lines it edits
Tests cover the cap of 20 wrong versions and its refusal without a receipt, not this count.

## wrong_versions.rows shares its name with local lists
applies_when: editing wrong_versions._hunk or wrong_versions.apply
retire_when: the display helper is renamed, such as to diff_rows
Calling rows() inside those functions would hit the local list.

## A wrong version may pair a changed line with an unchanged one
applies_when: changing which lines wrong_versions.load accepts or how the review map credits hand-written rows
retire_when: load refuses edits away from the changed lines, or the map credits only edits killed on their own
Its kill can come from the unchanged line while the changed line reads proven.

## Other-language wrong versions without comment syntax skip the no-op control
applies_when: changing mutation._commented or the controls for non-Python wrong versions
retire_when: every non-Python file a wrong version edits gets a no-op control, or the gate refuses one it cannot mark
A suite that reads such a file's bytes would kill its wrong versions unnoticed.

## Native process tests fail under heavy machine load
applies_when: capturing the full suite while other sessions load the machine far beyond its cores
retire_when: the test_native_process reaping tests pass under that load
Two reaping tests failed at a load average near 100 and passed alone; capture again when the load drops.

## Keep large parameters out of pytest test IDs
applies_when: parametrizing a test with a long string or another large value
retire_when: the suite requires pytest 9 or later, which shortens long string IDs
pytest 8 puts a string parameter whole into the test ID, and PYTEST_CURRENT_TEST hands that ID to every child process; past 128 KiB Linux refuses to start them (E2BIG). Give such a case `pytest.param(..., id=...)`.

## Timing-bound tests can fail while another full suite runs
applies_when: a full-suite capture fails only in tests/test_team_*.py or a process-termination test, such as tests/test_mutation_gate.py::test_termination_stops_the_run_and_removes_the_copy, while another session runs its own suite on the same machine
retire_when: those tests pass under xdist on a machine already busy with another suite
Nineteen team tests failed at a load near 180 on 18 cores, and the termination test at a load near 100, then passed rerun alone and in the next captures; check `uptime` and capture again before suspecting the change.

## Sealed checks match unittest runs by spelling and words
applies_when: changing sealed.py discovery or its warning about a sealed test that starts the project's command again
retire_when: seal compares start folders by filesystem identity and runs a spawned command through discovery
Start folders compare by spelling after `resolve()`, so `-s Tests` on macOS or Windows is refused or warned about, never passed. The rerun warning matches a file's words and any skip in it, so it can miss a loop or flag a narrowed nested run.

## Amendments and re-anchors at Finish come from progress events alone
applies_when: changing `whole_change_review.amendments` or `whole_change_review.reanchors`, the review packet, or how `--stage amended` or `implement-reanchor` save events
retire_when: the Finish review reads each section's pair for both, with event fields type-checked before use
An amendment shows its section, finding and time, not which input changed, and an amended or reanchored event lost from progress drops out of the Finish review while the pair still holds it; the packet and statement read re-anchors from records. Progress validation checks only that events form a list, so joining events to pairs must check each field is a string before using it as a key: the 0.8.14 attempt did not, raised TypeError on a hand edit and was reverted.

## implement-setup --section activates before it checks context size
applies_when: running `implement-setup --section` on a section near the context word cap
retire_when: setup checks the context packet before it activates the compatibility pair
A packet over the cap fails setup after activation, so trimming the section is then a contract change that needs `implement-progress --stage amended`; keep sections well under the cap.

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
Every path rule must deny what an unknown folder or value may reach: marking states unknown first let secret-read and guard-tamper pass reads and writes the old reading denied, such as `[ -d ~/.aws ] && cd ~/.aws; cat credentials`. The cost is friction: after `source` or `.` of anything but a virtual environment's activate script, an unread `eval` or a `.ps1` script, relative deletes and reads and every Git command are denied, while a value naming no secret or guarded file still passes both rules.

## v1 statements may carry any extra section field
applies_when: changing attestation time checks or reading optional v2 section fields such as `reanchors`
retire_when: the v1 section schema closes additional properties or v1 statements are no longer verified
The v1 `section` schema leaves extra fields open, so code reading `reanchors` must check for v2 first. A 0.8.14 calendar check of `reanchored_at` read it on v1 too, raised KeyError on a crafted statement and was reverted, so re-anchor times keep only the schema's pattern check.

## Re-anchor base blobs follow the work tree's attributes
applies_when: changing how `implement-reanchor --base` reads source, or documenting it
retire_when: the re-anchor pins attributes to the base commit, such as with `--attr-source`
`git cat-file --filters` applies this repository's `.gitattributes` and filter config, as `git checkout <base> -- <path>` does, not what a clean clone of the base holds; an attribute changed since the base can change a hash and refuse a valid base.

## A missing superseded receipt reads as a generic read error
applies_when: changing how `attestation_records` reads re-anchor history
retire_when: a missing superseded receipt gets the named refusal a changed one gets
attest-build and review-packet name the archive path through `Cannot read`, not the re-anchor that needs it, and the disclosure test matches that text loosely.

## A singular check must not match its plural
applies_when: a test asserts how a count reads, such as `in 1 file` or `1 requirement`
retire_when: output tests compare whole rendered lines by default
`"in 1 file" in text` also passes on `in 1 files`; compare a whole line from `text.splitlines()`.

## Plan lock ignore file has open gaps
applies_when: changing storage.file_lock, _ignore_plan_locks, owns_plan_ignore, policy.PLAN_LOCKS, policy.FINDINGS_LOCK_SUFFIX or a plan lock path
retire_when: real plan commands in a Git repository leave no lock or temp file for `git add -A`, a failed ignore write has a test, and the writer decides ownership through `owns_plan_ignore`
`test_every_plan_lock_is_listed` sees call sites, not lock paths; only a failed read is tested, on POSIX; atomic-write temp files a killed process leaves are not ignored.

## Refused commands may add only lock machinery to a plan
applies_when: adding a file that taking a plan lock writes, or changing lock files under `implementation/`
retire_when: one shared test helper defines lock machinery for every no-mutation check
`test_team_workflows.files()` skips lock files and the lock ignore file; run tests/test_team_workflows.py in the section that changes locking, not only at Finish.

## Some counts beside zero-valued flags still read in the plural
applies_when: changing count messages in scoring.py, context.py or proof_inputs.py
retire_when: `score --max-files 0` says owns 1 file and a zero word budget says 1 word
They skip `output.plural`; proof_inputs keeps its internal `patches for files` invariant on purpose.

## build-report reads index errors by key
applies_when: changing the states `sections.check_section_progress` returns, or `build_measurements._sections`
retire_when: `_sections` falls back to a sentence when an `invalid_index` state carries no errors
Today the manifest parser always adds an error, so the KeyError cannot happen.

## Name a mutation survivor by its receipt entry
applies_when: proving that a test kills a mutation-gate survivor, or applying a survivor by hand
retire_when: the mutation gate's output lists each survivor's id and mutated line
The gate's survivor list gives only path, line and description, and one line can hold several mutants with the same description, such as two `or -> and` edits. Take the survivor's `id` and `mutated` line from the receipt's `mutants` and apply exactly that edit.
