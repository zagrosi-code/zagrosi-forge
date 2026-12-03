## Redact each argument before quoting a command
applies_when: changing how review_packet.py renders commands or hides home, checkout or temp paths
retire_when: `_command` runs `_private` on each argv item before `shlex.join`, tested with a home path holding `'` and a forward-slash Windows path
`shlex.join` rewrites `'` as `'"'"'`, so a literal path match no longer finds a home or checkout path with an apostrophe in it.

## Exhibit records accept names their readers refuse
applies_when: changing how exhibits.py names, records or reads exhibits
retire_when: `add` checks the new entry with the reader's rules before writing, and readers refuse drive-anchored names
A POSIX file name holding `\` is recorded, then every reader refuses the record. A drive-anchor check on names was reverted: it refused valid POSIX names such as `a:b.png`.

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

## Plan commands wait while a capture holds the plan lock
applies_when: running review-findings or another plan-writing command during a background implement-verify capture
retire_when: plan commands that write only review records stop waiting on a capture's lock
`review-findings check` timed out on `.mutable-state.lock` while the full suite ran; run it after the capture ends.

## The packet lists only checked reviews
applies_when: changing how review_packet.py finds saved reviews, or where Finish saves them
retire_when: saved reviews follow a naming rule and the packet lists each unchecked one
A review saved under `code_review/` but never checked is not shown beside a checked one.
