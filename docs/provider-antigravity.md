# Run nicodeen with Google Antigravity CLI

Install Google’s Antigravity CLI (`agy`) and configure its model provider. Run `agy models` in the project and choose the slug in the first column. Keep a complete nicodeen checkout or installation available to the CLI, including its Python 3.11+ helper. [Antigravity CLI commands](https://antigravity.google/docs/cli/reference)

## Register the skills in a project

Set `plugin_root` to the absolute path of the nicodeen installation and `TARGET` to your project. Run this once to link all seven skills into Antigravity’s project discovery directory. Check existing entries with the same names before linking. The links refer to paths on this machine. [Antigravity skill discovery](https://antigravity.google/docs/skills?tab=cli)

```sh
mkdir -p "$TARGET/.agents/skills"
ln -s "$plugin_root"/skills/* "$TARGET/.agents/skills/"
```

In Windows PowerShell, use directory junctions:

```powershell
$skills = New-Item -ItemType Directory -Force (Join-Path $TARGET '.agents/skills')
Get-ChildItem (Join-Path $plugin_root 'skills') -Directory | ForEach-Object {
    New-Item -ItemType Junction -Path (Join-Path $skills.FullName $_.Name) -Target $_.FullName
}
```

## Start a workflow

Set `AGY_MODEL` to your chosen slug. The launcher verifies the project router points to this installation and checks the slug against `agy models` before sending your task. This avoids Antigravity’s interactive fallback for an unknown model. Choose `antigravity` as the host:

```sh
python3 "$plugin_root/scripts/run_workflow.py" antigravity --model "$AGY_MODEL" --target-dir "$TARGET" \
  "Plan and implement the change, then run the tests."
```

The launcher starts `agy --add-dir "<target>" --model "<slug>" --prompt-interactive "<request>"` in your project. Antigravity uses that directory for workspace operations and shell commands. The startup prompt points to the project’s linked router and its canonical package location. Antigravity can read that link while its interactive skill list refreshes. The launcher also supplies the absolute helper path. Its usual workspace trust and approval settings apply. Use `--dry-run` before the request to preview the command offline. The selected slug controls the main workflow. In CLI 1.5.24, Antigravity also sent the initial workflow prompt to a separate model to generate the session title.

## Review a packet

From any project, set `AGY_REVIEW_MODEL` to the reviewer slug you want. Put the question, relevant diff and test results in `packet.md`. The reviewer runs in a temporary workspace, so the project needs no skill registration for this command.

```sh
python3 "$plugin_root/scripts/zagrosi_skills.py" provider-review \
  --provider antigravity --model "$AGY_REVIEW_MODEL" \
  --input packet.md --output antigravity-review.json --pretty
```

The saved JSON includes the review, the input digest and the requested model. Antigravity identifies the configured model in its startup event. Its final review result does not independently identify the inference model, so nicodeen records the observed identity as unreported. [Packet review options](../skills/nicodeen/references/providers.md#packet-and-execution) · [Antigravity headless mode](https://antigravity.google/docs/cli/headless/)
