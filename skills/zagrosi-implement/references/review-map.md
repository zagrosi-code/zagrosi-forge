# Review map

The review map shows which changed lines the tests prove, which they only run,
and which nothing runs. Ordinary section plans only. Build it once at Finish,
after the [whole-change rulings](finish-review.md#review-map), from the last
integration capture. It reports proof; it never gates completion.

## Status

- **proven**: a green test runs the line and every mutant there is detected, by
  the normal suite or by sealed acceptance tests. A covered line with no mutant
  is proven only when mutation results bound to the receipt's sources mutated
  its whole file: no operator-level edit there goes unnoticed.
- **weak**: tests run the line, but a mutant there survives, errored or is
  stale, or no current mutation results cover the file.
- **unproven**: no green test runs the line.

Blank lines, comments and Python docstrings are not measured; a continuation
line takes the status of its statement's first line. Tests, prose, lockfiles,
binaries, deletions, renames, removals and configuration that no report
instruments are listed as not scored. Each surviving mutant is shown as a diff
that passes every test, or as its description when the tool gave no
replacement text.

Hotspots rank weak and unproven ranges by gap × complexity × sensitivity: gap is
the line count (halved when weak), complexity is 1 + decision points, and
sensitivity is 1 + 2 per matched category: auth, money, migrations,
concurrency. Tags come from identifiers in paths and code, so treat them as a
triage aid; every range stays listed.

## Coverage

Reports are recognized by content: coverage.py JSON, Istanbul
`coverage-final.json` or lcov. Choose one source:

1. **Integration** (no second suite run): make the integration capture also
   write a report into `{planning_dir}/implementation/code_review/coverage/`,
   which receipts ignore, then pass it with `--coverage`. Keep coverage data
   out of the target too, or the receipt goes stale. For pytest with pytest-cov:

   ```bash
   COVERAGE_FILE="{planning_dir}/implementation/code_review/coverage/.coverage" python3 "{plugin_root}/scripts/zagrosi_skills.py" implement-verify --planning-dir "{planning_dir}" --target-dir "{target_dir}" -- {test command} --cov=. --cov-report=json:{planning_dir}/implementation/code_review/coverage/coverage.json
   ```

   A report written during the current passing capture is labelled
   `integration`; any other report is `supplied`. Add `--cov-context=test` and
   coverage.py's `json` `show_contexts = true` to list proving tests per line.
2. **Captured**: `review-map` runs the argv after `--`. `{coverage_dir}` becomes
   the coverage folder, which is emptied first; `COVERAGE_FILE` and
   `FORGE_COVERAGE_DIR` point there, and `.coverage*` data files are never read
   as reports. The run must exit 0 and leave the sources unchanged. Its time is
   charged to the plan's verification allowance; `--allowance-seconds` extends
   it as with `implement-verify`. It runs the suite again.
3. **None**: every changed code line is unproven.

PROJECT_CONFIG may declare `coverage_command`, a JSON array of strings. Plan
text never runs: given no source, `review-map` fails and returns the explicit
command as `next_command`. Check that argv before you run it.

If no changed code file appears in the reports, the map says so: report paths
must be relative to the target or absolute inside it.

## Mutation results

Pass `--mutations FILE`; otherwise
`{planning_dir}/implementation/verification/mutation.json` is read when present.
Results use `kind: forge-mutation-results`. A mutant whose `original` text no
longer matches its lines is stale, and results whose `snapshot.source_digest`
differs from the receipt's are stale as a whole. Stale and errored mutants
prove nothing.

## Run

```bash
python3 "{plugin_root}/scripts/zagrosi_skills.py" review-map --planning-dir "{planning_dir}" --target-dir "{target_dir}" --base origin/main --coverage "{report}"
```

`--base` names the branch the change targets; the map compares its merge base
with the working tree, untracked files included, and leaves out the planning
folder. The command needs a current passing integration receipt. It saves
`review-map.json`, `review-map.md` and `review-map-pr.md` under
`{planning_dir}/implementation/code_review/`, which receipts ignore. Add
`review-map-pr.md` to the PR body and report the score and top hotspot with the
Finish summary. If the command fails, report the error; do not rerun it with
weaker inputs.

The saved map binds the integration receipt's digest and run.
`review_map.attestation_summary()` returns its digest-bound summary for
evidence attestations, or nothing once that receipt changes.
