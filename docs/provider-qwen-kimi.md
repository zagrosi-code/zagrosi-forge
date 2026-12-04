# Run nicodeen in Qwen Code or Kimi Code CLI

Use a complete nicodeen checkout or installation with Python 3.11+. The examples use a POSIX shell with `plugin_root` set to its absolute path and `TARGET` set to your project. In PowerShell, use `py -3` and pass the same arguments. Sign in to your chosen host and select a model available to your account.

## Qwen Code

Add the absolute path to the package’s `skills` directory to `skills.directories` in `~/.qwen/settings.json`. Keep your existing entries. Restart Qwen and check `/skills` for `nicodeen` and its source. Project skills take precedence over user skills, so resolve a same-name project skill before starting. [Qwen agent skills](https://qwenlm.github.io/qwen-code-docs/en/users/features/skills/)

```json
{
  "skills": {
    "directories": ["/absolute/path/to/nicodeen/skills"]
  }
}
```

Set `QWEN_MODEL` to the configured model ID and launch from any directory:

```sh
python3 "$plugin_root/scripts/run_workflow.py" qwen --model "$QWEN_MODEL" --target-dir "$TARGET" \
  "Find and fix the failing tests."
```

The launcher gives Qwen the package as an additional workspace directory. The launcher pins Qwen’s capacity fallback to the chosen model for this session. Qwen submits the task in its interactive terminal and can ask for approval when it activates the skill or runs a command. [Qwen model configuration](https://qwenlm.github.io/qwen-code-docs/en/users/configuration/model-providers/)

## Kimi Code CLI

Add the package’s `skills` directory to the top-level `extra_skill_dirs` list in `~/.kimi-code/config.toml`, or the equivalent file under your `KIMI_CODE_HOME`. Preserve existing directories. Start Kimi and check that `/skill:nicodeen` is available. Set `KIMI_MODEL` to the configured model alias, which selects its provider and underlying model ID. [Kimi skills](https://www.kimi.com/code/docs/en/kimi-code-cli/customization/skills) · [Kimi CLI options](https://github.com/MoonshotAI/kimi-code/blob/main/docs/en/reference/kimi-command.md)

```toml
extra_skill_dirs = ["/absolute/path/to/nicodeen/skills"]
```

```sh
python3 "$plugin_root/scripts/run_workflow.py" kimi --model "$KIMI_MODEL" --target-dir "$TARGET" \
  "Find and fix the failing tests."
```

Review Kimi’s workspace trust prompt if it appears. **Enter this first turn in Kimi**:

```text
/skill:nicodeen Follow request.md in the additional nicodeen-request directory.
```

Kimi reads the full task from that directory and can ask for tool approval. Its native `--prompt` option runs unattended and automatically allows ordinary file operations and shell commands. The launcher opens the interactive terminal so you can make those decisions yourself. It adds the nicodeen package and a private temporary directory containing the request. The temporary directory is removed when the session exits normally or the launcher handles a keyboard interrupt. Add `--dry-run` before the task to preview the native arguments, full request and first turn.
