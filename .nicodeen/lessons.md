## Leading Reviewed or Limits lists read as findings
applies_when: changing how review_findings.py parses reports, or the report format agents/reviewer.md asks for
retire_when: a report opening with `Reviewed:` or `Limits:` over a column-0 bullet or numbered list parses with no findings and keeps the reviewer's numbering
Only blank and indented lines under a leading label are skipped today.

## The exhibit read's swap guard has no test
applies_when: changing `exhibits.read_file` or another read that must not follow links
retire_when: a test replaces the file between `lstat` and `open` and expects `None`
Without `O_NOFOLLOW` (Windows), the `samestat` check alone stops a swapped file from being read.

## Attestations count no-verdict exits as failing-first runs
applies_when: changing attestation_records `_failures` or the attestation statement
retire_when: the statement counts only exits with a verdict (not 125 or 130) as failing first, with its format version raised
The review packet already leaves out 125, 126, 127 and 130.

## Packet check output can show temp paths
applies_when: changing how review_packet.py shows check output or which private paths it maps
retire_when: the packet maps the system temp folder, `pytest-of-<account>` included, as it maps home
A confirming check's last printed line can name `pytest-of-<account>`.

## Plan commands other than review-findings check wait on a capture
applies_when: running review-map, review-packet, review-findings confirm, implement-record-section or another command that writes plan state during a background implement-verify capture
retire_when: those commands report a running capture at once instead of waiting on its lock
`review-findings check` no longer waits; the others hold the plan's verification lock, which a capture holds for its whole run, so run them after it ends.

## The packet lists only checked reviews
applies_when: changing how review_packet.py finds saved reviews, or where Finish saves them
retire_when: saved reviews follow a naming rule and the packet lists each unchecked one
A review saved under `code_review/` but never checked is not shown beside a checked one.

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
The usage link then lands in the plan's ignored folder, which readers also read.

## Sealed release tests pin a version main may take first
applies_when: sealing tests for a requirement that names a release version
retire_when: sealed release tests derive the version from main and the version policy
Main took 0.8.4 and then 0.8.5 first, so this plan resealed its release test twice; the last one checks the policy, not a number.

## Git before 2.31 echoes --path-format
applies_when: running `git rev-parse` with `--path-format`, as delivery.py and tests still do
retire_when: nicodeen requires Git 2.31 or later
Older Git prints the unknown option ahead of its answer and exits 0. The usage store lookup asks without it and anchors a relative answer at the folder it ran in.
