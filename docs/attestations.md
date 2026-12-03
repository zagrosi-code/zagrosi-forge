# Proof-carrying pull requests

A finished Forge run can ship an [in-toto Statement v1](https://github.com/in-toto/attestation/blob/main/spec/v1/statement.md)
that says how the change was built and binds that account to the exact source tree. A reviewer or CI
job checks it offline; GitHub can sign it without keys.

## What a statement proves

The subject is the Git tree of the commit without the statements under `.forge/evidence/`
(`gitTree` digest), so committing a statement does not change what it attests. Other files in that
folder stay source. The predicate, `https://github.com/zagrosi-code/zagrosi-forge/attestations/evidence/v1`,
records:

- the plan's requirements and manifest sections, and which sections cover each requirement;
- each section's red runs (failed captures and declared `red` events saved before its green run),
  late red runs (saved after it and before the integration run, such as Finish fixes), its green
  run, review verdict, recorded notes (deviations), compatibility mode and journeys;
- the integration run and the Finish whole-change rulings with the reviewer's model;
- the SHA-256 of every planning file and receipt it was lifted from.

A captured run carries its argv, exit code, times and digests of the source snapshot and output
tails. A declared red carries only the text it was saved with: for red evidence with an exit code,
run the failing test with `implement-verify --section` before the fix; its receipt is kept as red
when the passing capture replaces it. The schema is
[scripts/forge/schemas/forge-evidence-v1.schema.json](../scripts/forge/schemas/forge-evidence-v1.schema.json);
consumers ignore fields they do not know.

It does not prove that the tests are good or that the records are true. Receipts are local files an
agent wrote; a signature proves only which workflow published the statement from which commit.

## Build and verify locally

Build after Finish, once the integration receipt is current, the rulings are saved and every change
is committed. Compact plans only; state-first plans keep their own evidence.

```bash
python3 "{plugin_root}/scripts/zagrosi_skills.py" attest-build --planning-dir planning/feature --target-dir .
```

It writes `.forge/evidence/planning/feature.intoto.json`, mirroring the planning path, and refuses
with an `error_code`: `not-git`, `dirty-worktree`, `unsupported-plan`, `external-plan-file`,
`invalid-evidence-path` (a link on the way, or a planning path with characters other than letters,
digits, `.`, `_`, `-` and `/`), `incomplete-sections`, `stale-integration`, `missing-finish-review`,
`invalid-record`, `invalid-schema` (the schema file differs from its pinned digest),
`invalid-predicate`, `untracked-record` (some records committed, others not) or `converted-record`
(Git converts a committed record, such as its line endings, on checkout). Commit the statement with
the change. Building signs nothing and uses no network.

Statements are meant to be published. They hold commands, notes and rulings, never captured output;
a `private-path` warning names any string that contains this checkout's or your home folder's
path, such as an absolute interpreter in a recorded argv. Prefer relative argv like
`python3 -m pytest`.

```bash
python3 "{plugin_root}/scripts/zagrosi_skills.py" attest-verify --statement .forge/evidence/planning/feature.intoto.json
```

Verify reports each problem with a code. On the statement itself: `invalid-statement` (not a
regular file, repeated keys, `NaN` or a wrong envelope), `schema`, `invalid-time`, `unbuilt-section`,
`uncovered-requirement`, `failed-green`, `failed-integration`, `invalid-red` (a red run that
passed), `red-after-green` and `late-red-out-of-order`. Against the checkout: `tree-mismatch` when
HEAD's tree without statements differs from the subject, and `dirty-worktree` for changed files,
including skip-worktree and assume-unchanged ones. When the statement's planning folder is in the
checkout, verify rehashes every listed record (`missing-record`, `record-digest-mismatch`) and
recollects the predicate from them (`recollect-mismatch`); `records_checked` is true once it has.
Recollection needs the Forge release that built the statement; another release checks the digests
and warns `recollect-skipped`. A section without red runs warns `no-red-run`; a checkout without
the planning folder warns `records-not-checked`. `--require-records` turns `records-not-checked`
and `recollect-skipped` into errors. Verify only reads data: it never runs a recorded command.

`--changed-since REV` verifies every statement added or changed since the merge base with `REV`;
none is success. It refuses with `invalid-revision` when there is no merge base, and with
`invalid-statement-path` for a name outside the characters build allows, because signing splits
and expands such names. `--predicate-output FILE` writes the predicate of the single verified
statement for signing. Other refusals: `not-git`, `invalid-schema` and `predicate-output`.

Rebuild after any later commit, including merging the base branch: the tree, and usually the
integration receipt, change with it. Commit the whole planning folder, or none of it, if CI should
recheck records.

## Sign in GitHub Actions

Pull requests verify only, with read access. Pushes to the default branch verify, then sign. The
repository and Forge are checked out side by side, so the checked-out tree stays clean; pin Forge to
a commit you trust. Neither job runs code from the statement. `ubuntu-latest` has Python 3.11+.
Statements and records are hashed byte for byte, so stop Git from converting them: add
`/.forge/evidence/** -text` and, for committed planning folders, a line such as `/planning/** -text`
to `.gitattributes`.

```yaml
# .github/workflows/forge-evidence.yml
name: Forge evidence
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
        with: {repository: zagrosi-code/zagrosi-forge, ref: FORGE_COMMIT_SHA, path: forge, persist-credentials: false}
      - run: python3 forge/scripts/zagrosi_skills.py attest-verify --target-dir repo --changed-since "origin/$BASE_REF"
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
        with: {repository: zagrosi-code/zagrosi-forge, ref: FORGE_COMMIT_SHA, path: forge, persist-credentials: false}
      - id: verify
        env: {BEFORE: "${{ github.event.before }}"}
        run: |
          python3 forge/scripts/zagrosi_skills.py attest-verify --target-dir repo --changed-since "$BEFORE" --predicate-output "$RUNNER_TEMP/predicate.json" > "$RUNNER_TEMP/report.json"
          echo "statement=$(jq -r '.statements[0].statement // empty' "$RUNNER_TEMP/report.json")" >> "$GITHUB_OUTPUT"
      - if: steps.verify.outputs.statement != ''
        uses: actions/attest@v4
        with:
          subject-path: ${{ steps.verify.outputs.statement }}
          predicate-type: https://github.com/zagrosi-code/zagrosi-forge/attestations/evidence/v1
          predicate-path: ${{ runner.temp }}/predicate.json
```

Add `--require-records` to both commands if your planning folders are committed. No secrets are
needed: `id-token: write` lets the signing job obtain a short-lived Sigstore certificate for its own
workflow identity, and `attestations: write` stores the attestation. The subject is the statement
file's SHA-256, because GitHub signs file digests only; the signed predicate is the statement's own.
Sign one statement per push; a push carrying several fails, so merge them one at a time.

## Check a signed statement

At the commit that added the statement:

```bash
gh attestation verify .forge/evidence/planning/feature.intoto.json --repo OWNER/REPO \
  --predicate-type https://github.com/zagrosi-code/zagrosi-forge/attestations/evidence/v1 \
  --signer-workflow OWNER/REPO/.github/workflows/forge-evidence.yml --source-ref refs/heads/main
python3 "{plugin_root}/scripts/zagrosi_skills.py" attest-verify --statement .forge/evidence/planning/feature.intoto.json
```

Pin `--signer-workflow` and `--source-ref`: any workflow can sign any predicate, and pull-request
runs execute the pull request's own workflow file. Add `--deny-self-hosted-runners` if you sign only
on GitHub-hosted runners.

## Limits

- Private repositories need GitHub Enterprise Cloud for artifact attestations; public repositories
  work on every plan. Local build and verify need neither.
- A branch must be current with its base when it merges, or the merged tree differs from the
  subject and verification fails.
- A pull request without a changed statement passes `--changed-since`; require statements with a
  separate check if every change must carry one.
- Records are rechecked only where the planning folder is committed; otherwise verify checks the
  statement's internal consistency and its tree. Signed statements are public in public repositories.
- Verify cannot recheck that the integration run saw the attested tree: receipts hash
  machine-specific snapshots, such as absolute paths and file permissions. Build checks it before
  writing, so rebuild a statement rather than edit it.
