## Windows readers join drive-rooted exhibit names outside the folder
applies_when: changing how exhibits.py names, records or reads exhibits
retire_when: readers refuse a name Windows reads as rooted (`PureWindowsPath(name).root`), such as `C:/x.png`, while `a:b.png` still records
A record made on POSIX can name `C:/x.png`; Windows joins it as an absolute path, and only the digest check limits what a reader takes. A check on every drive anchor was reverted: it refused `a:b.png`.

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
