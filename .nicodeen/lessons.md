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
