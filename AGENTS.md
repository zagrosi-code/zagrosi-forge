# Contributing to nicodeen

How to change this repository, for people and coding agents alike. Codex reads
this file directly; Claude Code also loads it through
[`.claude/CLAUDE.md`](.claude/CLAUDE.md).

## Layout

- `skills/`: the seven skills. Each has a `SKILL.md`, a Codex listing in
  `agents/openai.yaml` and, except `usertest`, a `references/` folder read on
  demand. `nicodeen` routes a request through `project`, `plan` and `implement`;
  `cleanup`, `usertest` and `debug` also run on their own.
- `agents/`: the Claude Code subagents `reviewer`, `test-author` and `user-tester`.
- `scripts/zagrosi_skills.py`: the helper every skill runs, with its modules in
  `scripts/forge/`. It uses only the Python 3.11 standard library; add no
  dependencies.
- `tests/`: the pytest suite.
- `tools/`: release and manifest tools, the native host smoke test and the trial
  harnesses. `tools/package.json` pins the TypeScript compiler some tests use.
- `docs/`: user guides; `docs/releases.md` is the changelog. Git ignores
  `docs/development/`, which holds local plans and reports.
- `examples/`: the [first task](examples/first-task/README.md), example briefs and
  the plans `eval-suite` scores in CI.
- `evals/`: `claude plugin eval` cases that check which skill a request starts.
- `.claude-plugin/`, `.codex-plugin/`, `.agents/plugins/`: host manifests and
  marketplaces.

## Checks

After editing runtime code or tests, run `python3 tools/update_runtime_manifest.py`.
After adding, removing or renaming packaged files, stage them, then run
`python3 tools/update_package_manifest.py`. Before opening a pull request:

```bash
python3 tools/update_runtime_manifest.py --check
python3 tools/update_package_manifest.py --check
npm ci --prefix tools
uv run --with pytest python -m pytest
python3 scripts/zagrosi_skills.py doctor --plugin-root . --strict --pretty
python3 scripts/zagrosi_skills.py release-check --plugin-root . --pretty
plugin-scanner verify .
claude plugin validate . --strict
```

CI runs the suite in parallel with
`uv run --with pytest --with pytest-xdist python -m pytest -n auto --dist loadgroup`.
To try a change in a host, start Claude Code with `claude --plugin-dir "$PWD"`, or
install the checkout into Codex with `python3 scripts/zagrosi_skills.py install --pretty`.
nicodeen's own `mutation-gate` mutates sources the helper hash-checks, so its test
command regenerates the runtime manifest first, such as
`sh -c 'python3 tools/update_runtime_manifest.py >/dev/null && exec uv run --with pytest python -m pytest -q tests/test_red_runs.py'`.
Leave out tests that read this checkout's Git, such as
`tests/test_release_identity.py`: the gate's copy has no `.git`.

## Releases

Claude Code refreshes an install only when the plugin version changes, so every
pull request runs `python tools/sync_release.py --check --base origin/<base>`.
It fails when a change touches `agents/`, `skills/` or `scripts/`, or a file their
Markdown links reach (linked `docs/` Markdown is followed further), and the
version stayed the same. Regenerated manifest blocks alone do not count, and
other files, such as tests, tools and unlinked docs, need no release.

For a runtime change:

1. Raise `project.version` in `pyproject.toml` to the next free patch. If `main`
   takes that version first, take the next one.
2. Run `python3 tools/sync_release.py` to copy it into `.claude-plugin/plugin.json`
   and `.codex-plugin/plugin.json`.
3. Add a `## X.Y.Z — title` entry at the top of `docs/releases.md`.

## Manifests

- **Runtime:** `tools/update_runtime_manifest.py` records SHA-256 hashes of
  `scripts/forge/**/*.py` in `scripts/zagrosi_skills.py` and of `tests/*.py` in
  `scripts/forge/sources.py`. The helper loads only modules whose hashes match,
  so rerun the tool after any edit to either; `--check` fails CI when one is stale.
  A `mutation-gate` test command must run the tool first, or each mutant fails
  the hash check and counts as killed.
- **Package:** `tools/update_package_manifest.py` writes
  `.codex-plugin/package-files.json`, the files the helper's `install` copies,
  from the Git index: tracked files under `.agents/`, `.claude-plugin/`,
  `.codex-plugin/`, `agents/`, `assets/`, `docs/`, `examples/`, `scripts/`,
  `skills/` and `tests/`, plus `README.md`, `NOTICE.md`, `LICENSE`,
  `pyproject.toml` and the two tools `release-check` runs. Other root files, such
  as this guide, stay out, and so do untracked files: stage new files first.

## Tests and CI shards

Linux runs the whole suite. macOS and Windows run the modules listed in the
`Check shared shard N` and `Check portable shard N` steps of
`.github/workflows/validate.yml`, and each step runs once on both. Add a new
`tests/test_*.py` module to exactly one of those steps, keeping the shards
balanced by duration. `tests/test_ci_coverage.py` fails when a module runs twice
or never on either system; one that cannot run there needs a `LINUX_ONLY` entry
with a reason. Of the two, only macOS runs `tests/test_native_process.py`, in its
own step.

## Writing rules

- Write nicodeen in lowercase, even at the start of a sentence; only `NICODEEN_*`
  markers are uppercase. Forge-era names appear only where the allowlist in
  `tests/test_release_identity.py` cites a reason. That test checks tracked docs,
  skills, manifests, issue templates and this guide.
- Keep the parody line as it is: the README ends with the parody warning and the
  non-affiliation line, word for word, and the Codex listing's `longDescription`
  repeats that line. It never appears in the art under `assets/`.
  `tests/test_zagrosi_skills.py` holds the exact text.
- Docs describe nicodeen on its own; they never compare it with other products.
- Each `SKILL.md` stays within 8,000 bytes, which is all Codex reads, and under
  1,000 words; its description says "Use when" and "Not for". Longer guidance
  belongs in `references/`. The README stays under 900 words.
- Commit messages start with a Conventional Commits type, such as `feat:`, `fix:`
  or `docs:`.
