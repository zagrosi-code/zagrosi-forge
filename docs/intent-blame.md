# Intent blame

`why` answers "why is this line here?" for code nicodeen wrote. It follows a line from plain `git blame` to the section that wrote it, then to that section's requirements, decision-log entries, red and green checks, verification receipt, tests and review rulings. Ask the other way round to list the lines, tests and receipts behind a requirement.

```sh
python3 scripts/zagrosi_skills.py why src/app.py:42
python3 scripts/zagrosi_skills.py why REQ-12 --planning-dir plans/import
python3 scripts/zagrosi_skills.py --pretty why src/app.py:42
```

JSON is the default; `--pretty` prints the same answer as text. Without `--planning-dir`, `why` reads every map the repository holds that Git does not ignore. Name planning directories kept elsewhere; repeat the option for several plans. `--target-dir` selects the repository, which defaults to the current directory.

## The provenance map

Finish records the map. When the final `postflight --phase implement` passes with every section recorded, it writes `implementation/provenance.json` in the planning directory, beside the section records, and reports it under `provenance`. A map failure is reported there without failing Finish. Receipts ignore the map, so writing it never makes a receipt stale.

The map holds, for each recorded section, the hunks it added since the base: the base Finish's `integrity-scan --base` saved after upstream work was merged or rebased in, else the `base_commit` the first Implement setup saved, unless a recorded section commit comes before it; else the commit before the earliest recorded section commit; else the merge base with `origin/HEAD`, `main` or `master`. A line belongs to a section when `git blame` names that section's recorded commit (`commit`, or `shared-commit` when several sections recorded the commit and own the file). Uncommitted lines, and lines from other commits after the base, belong to the sections that own the file (`ownership`, or `shared-ownership` for several owners). Lines from default-branch commits merged in after the base belong to no section. A section owns the files its record lists as changed or tested and the paths its section file declares.

Each hunk stores fingerprints, never source text: a 16-hex sha256 digest of every non-blank line with whitespace runs collapsed, a sha256 digest of the whole block, and digests of up to three non-blank lines before and after it. The section entry adds its REQ and DEC IDs, its commit, its files and a digest of its verification result; the map adds requirement summaries and the decision-log rows those sections cite. Paths are repository-relative. Planning records, binary files, links and files over 2 MiB are never mapped; files `git blame` cannot read are listed under `skipped`.

Digests are not encryption: anyone holding the code, or guessing a short line, can confirm a match. Share a map only where you would share the code it describes.

When Finish runs again after a rebase or squash rewrote the history a map recorded, it keeps that map, because the section commits are gone. To record or replace a map for a finished plan whose records remain, run:

```sh
python3 scripts/zagrosi_skills.py provenance-record --planning-dir plans/import --base main
```

`--base` takes any revision, or `root` to count every commit.

## Attest a map

`digest` is the sha256 of the map's canonical JSON without its `digest` and `recorded_at` fields: keys sorted, separators `,` and `:`, UTF-8 without ASCII escaping. Recording the same code from the same records gives the same digest, so an attestation can sign it. `why` checks it on every read and reports the map as `consistent` or `modified`. A consistent digest shows the map is unchanged since someone computed it, not who did; an attestation adds that.

## Matching and confidence

`why` compares digests, not commits, so answers survive squash merges, rebases and cherry-picks that discard the section commits. Each answer names its match:

- `exact`: the line is unchanged in its recorded file.
- `moved`: the line is unchanged in another file, and its recorded file lost it.
- `edited`: the line replaced a recorded line between surviving lines of the same block, or between its recorded context.

Confidence adds up the evidence: two points for a run of two or more matching lines, or one for a single line with at least twelve letters or digits, and one point each for the whole block surviving, the recorded context above, the recorded context below and the recorded file. Four points or more is `high`, two or three `medium`, fewer `low`. An edit held on both sides is `medium`, on one side `low`.

Each recorded line goes to one place. `why` looks around lines that are rare in the file and around the recorded context; where copies compete, the one its recorded context surrounds wins, then the longer and nearer one, so a pasted copy stays its author's. Below, a strong line has twelve or more letters or digits.

In the recorded file, a match runs from the block's first line to its last between the recorded context above and below it, or holds a strong line and either one recorded context or a second matching line; a one-line block needs only its strong line. A lone `}`, or a neighbour's closing lines beside one recorded context, never match.

Only the lines the recorded file no longer holds unchanged are looked for elsewhere, so the part of a module moved to another file is followed while the rest stays, even past a wrapper or re-export left in its place. Another file qualifies if it changed since the map was recorded or is untracked and not ignored, and a match there needs two strong lines the file gained since then: three of them, or one no other changed file holds. It also needs half the lost lines, or the block's full recorded context: three lines, so the top or bottom of a file never anchors. Lines a file already held when the map was recorded stay their authors', however alike. When the map's head commit is gone, as after a squash merge that deleted the branch, `why` compares with the map's base instead, so lines a file gained between the base and the head can read as moved in; when both are gone, every file Git tracks or does not ignore qualifies and every line counts as gained. The search indexes at most 2,000 files and 64 MiB per query, and warns when it stops early. Planning directories are never searched.

A requirement the source brief no longer declares answers `deleted`, with the lines still implementing it. Plans number their own requirements, so an ID that several plans cite answers `ambiguous`, with each plan's sections; pass `--planning-dir` to choose one. A recorded commit missing from the current history answers `not-in-history`.

## Lines nicodeen did not write

A line no map holds answers `no nicodeen provenance; plain git blame: ...` with the commit, author, date and summary, or `untracked file` or `not committed yet`. Links, binary files and files over 2 MiB answer `no nicodeen provenance (not a text file nicodeen maps)`. Blank lines, inserted lines and deleted code have no provenance.

## Limits

The map records the lines present at Finish. Code a section wrote and a later section replaced belongs to the later section. Direct, state-first and detached plans record no map, and plans finished with an earlier release answer no nicodeen provenance until `provenance-record` writes one. Team plans keep their map under `.git/forge-plans`, so name it with `--planning-dir`. Work merged in from a branch other than the default one counts as the plan's own until `integrity-scan --base` moves the base past it. Commits a default branch already holds count as upstream work unless a section recorded them or they sit on the branch's own first-parent line above the earliest recorded commit; Finish warns when it sets such commits aside. A teammate's commits interleaved on the same branch count as the branch's own, so the sections owning their files claim their lines. An uncommitted rename looks like a new file, so its owners claim every line; commit renames before Finish. A block split so that no part holds half its lost lines is not followed. On a case-insensitive file system, give paths in the repository's case. Matching is best effort: identical blocks in two places resolve to the strongest match, and confidence says how much to trust it.
