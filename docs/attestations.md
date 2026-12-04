# Proof-carrying pull requests

A finished nicodeen run can ship an [in-toto Statement v1](https://github.com/in-toto/attestation/blob/main/spec/v1/statement.md)
that says how the change was built and binds that account to the exact source tree. A reviewer or CI
job checks it offline; GitHub can sign it without keys.

## What a statement proves

The subject is the Git tree of the commit without the statements under `.nicodeen/evidence/` or
Forge-era `.forge/evidence/` (`gitTree` digest), so committing a statement does not change what it
attests. Other files in those folders stay source. The predicate, whose id keeps its Forge-era prefix,
`https://github.com/zagrosi-code/zagrosi-forge/attestations/evidence/v2`, records:

- the plan's requirements and manifest sections, and which sections cover each requirement;
- each section's red runs (failed captures and declared `red` events saved before its green run; a
  capture that exits 125, 126, 127 or 130, or that carries a capture error such as inputs changing
  while it ran, gave no verdict, so it is not red), late red runs (saved after it and before the
  integration run, such as Finish fixes), its green run, its red-run `waiver` if any (`kind`,
  `reason` and a refactor's `coverage`), `pre_gate` (true for a record saved before the red-run
  gate, with neither red run nor waiver), review verdict (`pass`, `fixed`, or `deferred` to the
  Finish review on a `lean` plan with several sections), recorded notes (deviations), compatibility
  mode, each compatibility re-anchor (`reanchors`: its reason, time, base commit, the source and
  check paths it added and dropped and any other declaration field it changed, while the receipt
  it superseded joins the digested records) and journeys;
- the integration run and the Finish whole-change rulings with the reviewer's model;
- the SHA-256 of every planning file and receipt it was lifted from.

A captured run carries its argv, exit code, times and digests of the source snapshot and output
tails. A declared red carries only the text it was saved with and proves no red run: capture the
failing test with `implement-verify --section` before the fix, then rerun the same argv after it;
its receipt is kept as red when the passing capture replaces it. The schema is
[scripts/forge/schemas/forge-evidence-v2.schema.json](../scripts/forge/schemas/forge-evidence-v2.schema.json);
consumers ignore fields they do not know. Statements built before the red-run gate are `.../evidence/v1`
([schema](../scripts/forge/schemas/forge-evidence-v1.schema.json)), without `pre_gate` or `waiver`;
verify still reads them.

It does not prove that the tests are good or that the records are true. Receipts are local files an
agent wrote; a signature proves only which workflow published the statement from which commit.
Records keep whole seconds, so a red run that ended in the second a manual green was recorded counts
as before it. A red run pairs with its green by argv, source digests and times; no run ID links the
two. A waiver, its coverage and a `pre_gate` label are the builder's word, and a v1 type reads every
section as pre-gate: recollection, which `--require-records` demands, shows only that the statement
matches its records.

## Build and verify locally

Before the run, stop Git from converting the bytes that get hashed: commit `/.nicodeen/evidence/** -text`
and, for committed planning folders, a line such as `/planning/** -text` in `.gitattributes`. Keep
`.nicodeen/evidence/` visible to Git: an ignored `planning/` also matches `.nicodeen/evidence/planning/`,
so write `/planning/` or add `!/.nicodeen/evidence/**` after it. Adding either later changes the tree,
so integration must be captured again. Use Python 3.11 or later.

Build after Finish, once the integration receipt is current, the rulings are saved as a
`Whole-change rulings:` note and every change is committed. Build in the checkout where the run
happened: records bind its paths, so a clone reports `incomplete-sections`. Compact plans only;
state-first plans keep their own evidence.

```bash
python3 "{plugin_root}/scripts/zagrosi_skills.py" attest-build --planning-dir planning/feature --target-dir .
```

It writes `.nicodeen/evidence/planning/feature.intoto.json`, mirroring the planning path, and refuses
with an `error_code` and the next step: `not-git`, `dirty-worktree`, `unsupported-plan`,
`external-plan-file`, `invalid-evidence-path` (a link on the way, a path Git ignores, or a planning
path with characters other than letters, digits, `.`, `_`, `-` and `/`), `unproven-sections`
(blocked or disputed sections, each named with its reason, wait for the user's ruling), `incomplete-sections`,
`failed-integration`, `stale-integration` (also when a red run or declared `red` event comes after
the integration run),
`missing-finish-review`, `invalid-record` (also a run that finishes before it starts),
`invalid-schema` (the schema file differs from its pinned digest), `invalid-predicate`,
`untracked-record` (some records committed, others not) or `converted-record` (Git converts a
committed record, such as its line endings, on checkout). Commit the statement on its own, after
the change. Building signs nothing and uses no network.

Statements are meant to be published. They hold commands, notes and rulings, never captured output.
A `private-path` warning gives the JSON pointer of each predicate string that contains this
checkout's or your home folder's path, such as an absolute interpreter in a recorded argv, so
capture with relative argv like `python3 -m pytest` from the first run. Receipts in a committed
planning folder also hold this checkout's absolute path.

```bash
python3 "{plugin_root}/scripts/zagrosi_skills.py" attest-verify --statement .nicodeen/evidence/planning/feature.intoto.json
```

Verify reports each problem with a code. On the statement itself: `invalid-statement` (missing, not
a regular file, over 16 MiB, nested deeper than 64 levels, repeated keys, `NaN` or out-of-range
numbers, or a wrong envelope), `schema`, `subject-mismatch` (anything but one subject whose only
digest is the `gitTree` in `source.tree`), `invalid-time` (a date the calendar lacks, or a run that
finishes before it starts), `duplicate-requirement` and `duplicate-section` (a name listed twice),
`unbuilt-section`, `unknown-section`, `uncovered-requirement`,
`unknown-requirement`, `failed-green`, `failed-integration`, `invalid-red` (a red run that passed or
gave no verdict), `no-red-run` (no waiver, and no captured red of the green's argv on another source
tree, or for a manual green no captured red at all), `unchanged-since-red` (a captured red of the
green's argv on the green's own tree), `invalid-waiver` (a waiver on a pre-gate section, or a
`manual` one beside a captured green), `red-after-green`, `late-red-out-of-order` and
`uncovered-deferred-review` (a `deferred` section the Finish rulings, saved after its record by a
review that ran, do not declare as `{model}: Reviewed: section-01-api, section-02-ui.`). Against the
checkout: `tree-mismatch` when HEAD's tree without statements differs from the subject,
`dirty-worktree` for changed files, including skip-worktree and assume-unchanged ones but not
untracked bytecode in `__pycache__/`, and `invalid-evidence-path` for a statement name that holds
a link or submodule. When the statement's
planning folder is in the checkout, verify rehashes every listed record (`missing-record`,
`record-digest-mismatch`; on every record, usually converted line endings; `invalid-record` or
`external-plan-file` when one cannot be read) and recollects the predicate from them
(`recollect-mismatch` names the differing entry, such as `sections/NAME`; `recollect-failed` when
the records no longer collect); `records_checked` says it did, and the errors say whether they
matched. Recollection needs the
release that built the statement; another release checks the digests and warns
`recollect-skipped`, though releases before the red-run gate refuse a v2 statement as
`invalid-statement`. Pre-gate sections only warn, labelled `(pre-gate)`: `no-red-run`
without any red run and `unchanged-since-red`. Sections that releases before the gate collected,
every v1 section and any without `pre_gate`, read as pre-gate, keep their reds' exact-time order
and only warn `invalid-red` for a red run that exited 125 or 130, as those releases collected
them; in v1, fields it does not define, such as `waiver`, go unread. This release builds only v2,
so recollection refuses a v1 statement that names it (`recollect-mismatch: predicateType`). A
checkout without the planning
folder warns `records-not-checked`. `--require-records` turns `records-not-checked` and
`recollect-skipped` into errors. Verify only reads data: it never runs a recorded command.

`--changed-since REV` verifies every statement added or changed since the merge base with `REV`;
none is success. It refuses with `invalid-revision` when there is no merge base, such as in a
shallow clone, and with `invalid-statement-path` for a name outside the characters build allows,
because signing splits and expands such names. `--predicate-output FILE` writes the predicate of
the single verified statement for signing. Other refusals: `not-git`, `invalid-schema` and
`predicate-output`. `--pretty` prints a readable report.

After any later commit, including a merge of the base branch, rebuild in the same checkout: the
tree, and with it the integration receipt, change. Capture integration again with
`implement-verify` without `--section`, commit the changed records, then build and commit the
statement. The saved rulings carry over. Commit the whole planning folder, or none of it, if CI
should recheck records.

## Sign in GitHub Actions

Pull requests verify only, with read access. Pushes to the default branch verify, then sign. The
repository and nicodeen are checked out side by side, so the checked-out tree stays clean. Pin
`NICODEEN_COMMIT_SHA` to the commit of the nicodeen release your team builds with: statements name it as
`builder.version`, so move the pin in the pull request that moves the team. Neither job runs code
from the statement.

```yaml
# .github/workflows/nicodeen-evidence.yml
name: nicodeen evidence
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  verify:
    if: github.event_name == 'pull_request'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with: {path: repo, fetch-depth: 0, persist-credentials: false}
      - uses: actions/checkout@v7
        with: {repository: zagrosi-code/nicodeen, ref: NICODEEN_COMMIT_SHA, path: nicodeen, persist-credentials: false}
      - run: python3 nicodeen/scripts/zagrosi_skills.py attest-verify --target-dir repo --require-records --changed-since "origin/$BASE_REF" --predicate-output "$RUNNER_TEMP/predicate.json"
        env: {BASE_REF: "${{ github.base_ref }}"}
  sign:
    if: github.event_name == 'push'
    runs-on: ubuntu-latest
    permissions:
      contents: read
      id-token: write
      attestations: write
    steps:
      - uses: actions/checkout@v7
        with: {path: repo, fetch-depth: 0, persist-credentials: false}
      - uses: actions/checkout@v7
        with: {repository: zagrosi-code/nicodeen, ref: NICODEEN_COMMIT_SHA, path: nicodeen, persist-credentials: false}
      - id: verify
        env: {BEFORE: "${{ github.event.before }}"}
        run: |
          python3 nicodeen/scripts/zagrosi_skills.py attest-verify --target-dir repo --require-records --changed-since "$BEFORE" --predicate-output "$RUNNER_TEMP/predicate.json" > "$RUNNER_TEMP/report.json" || { cat "$RUNNER_TEMP/report.json"; exit 1; }
          echo "statement=$(jq -r '.statements[0].statement // empty' "$RUNNER_TEMP/report.json")" >> "$GITHUB_OUTPUT"
          echo "type=$(jq -r '.statements[0].predicate_type // empty' "$RUNNER_TEMP/report.json")" >> "$GITHUB_OUTPUT"
      - if: steps.verify.outputs.statement != ''
        uses: actions/attest@v4
        with:
          subject-path: ${{ steps.verify.outputs.statement }}
          predicate-type: ${{ steps.verify.outputs.type }}
          predicate-path: ${{ runner.temp }}/predicate.json
```

The job signs each predicate as its statement's own type, which verify reports as `predicate_type`:
a statement built before the red-run gate stays `.../evidence/v1`. Releases before the gate report
no type and refuse v2 statements, so move the pin and this workflow together.
Both jobs run the same checks. `--require-records` makes CI recollect every predicate: without it, a
statement that names another release is checked only against record digests. Drop it only if
planning folders are not committed. `--predicate-output` allows one changed statement, so a pull
request carrying several fails before it merges. Make the pull-request job a required check and
require branches to be up to date: a branch merged behind its base, or batched by a merge queue,
has a tree no statement binds. When the sign job fails, nothing is signed and its log shows the
report; rebuild on the new base in the checkout where the run happened and merge the statement in
a new pull request.

No secrets are needed: `id-token: write` lets the signing job obtain a short-lived Sigstore
certificate for its own workflow identity, and `attestations: write` stores the attestation. GitHub
signs file digests only, so the signed attestation's subject is the statement file's SHA-256; its
predicate is the statement's own, whose `source.tree` names the Git tree.

## Check a signed statement

At the commit that last changed the statement (`git log -1 --format=%H -- STATEMENT`); the check
reads the statement's own type with `jq`:

```bash
gh attestation verify .nicodeen/evidence/planning/feature.intoto.json --repo OWNER/REPO \
  --predicate-type "$(jq -r .predicateType .nicodeen/evidence/planning/feature.intoto.json)" \
  --signer-workflow OWNER/REPO/.github/workflows/nicodeen-evidence.yml --source-ref refs/heads/main
python3 "{plugin_root}/scripts/zagrosi_skills.py" attest-verify --statement .nicodeen/evidence/planning/feature.intoto.json
```

Pin `--signer-workflow` and `--source-ref`: any workflow can sign any predicate, and pull-request
runs execute the pull request's own workflow file. Add `--deny-self-hosted-runners` if you sign only
on GitHub-hosted runners.

## Delivery certificates

A certificate turns a verified statement into one HTML page a client can read: what was delivered
(the Git tree, plan, nicodeen version and dates), each requirement with the work items (sections)
covering it, each work item's compatibility re-anchors with their reasons and changed paths, its
failing run before the change (or, first, the waiver recorded instead, or a pre-gate label), passing
run after it and late red runs, the integration run, the
Finish rulings with the reviewer's model, the records' SHA-256, and what the certificate does not
prove. A panel gives the statement's SHA-256 and the commands that
recheck it. The page embeds the statement as inert JSON, so the one file is both the report and
its proof.

```bash
python3 "{plugin_root}/scripts/zagrosi_skills.py" certificate build .nicodeen/evidence/planning/feature.intoto.json
python3 "{plugin_root}/scripts/zagrosi_skills.py" certificate verify ../repo-feature.certificate.html
```

Build runs every check `attest-verify --require-records` runs, so the planning folder must be in
the checkout, and refuses with an `error_code` and the next step: `not-git`, `invalid-statement`
(it cannot be read), `invalid-evidence-path` (a planning path the commands could not name safely),
`unverified-statement` (the checks failed; `errors` lists them), `non-canonical-statement` (the
bytes differ from those `attest-build` writes, so the SHA-256 would not match the committed or
signed file), `uncommitted-statement` (`HEAD` does not hold these bytes at
`.nicodeen/evidence/<planning path>.intoto.json`, where the certificate tells its reader to look),
`certificate-too-large` or `invalid-output`. It writes beside the checkout, as
`<checkout>-<plan>.certificate.html`, unless `--output` names another file, and refuses any path
inside the work tree: there the certificate would dirty the checkout or get committed and change
the tree its statement binds. Send the file; never commit it. Build repeats attest-build's
`private-path` warnings and warns `records-not-committed` when the planning folder is not
committed: a clone then needs a copy of it to recheck the certificate.

The page is the same bytes for the same statement and release, on any machine. It loads
nothing: no fonts, images, links or network, and a content security policy forbids scripts. It
prints on A4 and Letter and reads on a phone. Recorded strings are escaped as text; controls,
bidirectional overrides and other invisible characters show as `[U+XXXX]`, and paths in home
folders (`/Users/NAME`, `/home/NAME`, `/root`, `C:\Users\NAME`) show as `~/…/NAME`. The embedded
statement keeps them whole: build warns, as attest-build does, so capture with relative argv.

Verify reads the certificate (64 MiB at most), takes the embedded statement or the one
`--statement` names, runs the statement checks against the checkout with records required and,
only once they all pass, renders it again and compares bytes. Beside the statement's codes it reports
`invalid-certificate` (missing, not a regular file, too large, or not exactly one embedded
statement), `non-canonical-statement`, `invalid-evidence-path`, `renderer-mismatch` (another
release rendered it: verify with that release) and `certificate-mismatch` (any other edit,
including converted line endings), with `first_difference` naming the line. It never runs a
recorded command.

A client who gets the certificate can check it without trusting the sender: clone the repository,
check out the commit that last changed the statement, put the release that built the
statement beside it, and run the commands the certificate prints. Without a signature, the
certificate shows only that the evidence is consistent with the repository, not who produced it.

## Limits

- Private repositories need GitHub Enterprise Cloud for artifact attestations; public repositories
  work on every plan. Local build and verify need neither.
- A pull request without a changed statement passes `--changed-since`; require statements with a
  separate check if every change must carry one.
- The push that creates the default branch has no earlier commit, and a force push can leave
  `before` unreachable, so the sign job fails with `invalid-revision` and signs nothing.
- Sparse checkouts count as dirty: their skip-worktree files could hide edits.
- On Windows, run `git config core.longpaths true` before you add or check out planning records,
  including on CI runners. Receipt archives under `implementation/verification/history/` have
  64-character names, so a deep checkout passes the 260-character path limit. Without the setting,
  Git cannot add these files, and status reports them as changed.
- Verify ignores fields the schema does not name and cannot recheck `built_at`, yet a signature
  covers both.
- Records are rechecked only where the planning folder is committed; otherwise verify checks the
  statement's internal consistency and its tree. Signed statements are public in public repositories.
- Verify cannot recheck that the integration run saw the attested tree: receipts hash
  machine-specific snapshots, such as absolute paths and file permissions. A statement edited to
  name another tree still verifies; build checks the tree before writing, so rebuild a statement
  rather than edit it.
