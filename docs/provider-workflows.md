# Run nicodeen in a coding CLI

Each host loads the same seven skills and runs the packaged Python 3.11+ helper in your project. Gemini CLI and Grok Build use their own model IDs. OpenCode runs the workflow on any provider/model enabled in your OpenCode installation. Sign in with the host and choose an available model there first.

The examples use a POSIX shell. Set `plugin_root` to the absolute path of a complete nicodeen checkout or installation and `TARGET` to the project you want to work on. Set each model variable to the exact ID you selected in that host. In PowerShell use `py -3` and pass the same arguments to the launcher.

For Qwen Code and Kimi Code CLI, see [Qwen and Kimi setup](provider-qwen-kimi.md). For GitHub Copilot CLI and Mistral Vibe, see [Copilot and Vibe setup](provider-copilot-vibe.md).

## Choose a writer and reviewers

Choose the workflow host and a model available in that host. It runs planning, implementation and the other nicodeen skills. To change hosts between stages, point the next host at the same project and resume the saved plan. Keep one writer for the active section.

Choose packet reviewers independently. For example, Kimi Code can implement a section, then Antigravity and local Ollama can each review the same packet. Each reviewer needs its own configuration and model identifier. Run `provider-status --pretty` to see the built-in choices. [Reviewer setup and commands](../skills/nicodeen/references/providers.md)

## Google Antigravity

See [Antigravity setup](provider-antigravity.md) to run the skills through Google's `agy` CLI.

## Gemini CLI

Link the checkout’s skills once. Review the seven names at the confirmation prompt. Gemini uses unqualified skill names, so check their listed locations if you already have a skill called `plan` or `debug`. The links track changes in this checkout. [Gemini agent skills](https://geminicli.com/docs/cli/skills/)

```sh
gemini skills link "$plugin_root/skills" --scope user
gemini skills list
python3 "$plugin_root/scripts/run_workflow.py" gemini --model "$GEMINI_MODEL" --target-dir "$TARGET" \
  "Find and fix the failing tests."
```

Look for `nicodeen [Enabled]`. The launcher starts `gemini --include-directories "<plugin root>" --model … --prompt-interactive …`. Gemini adds the checkout to the session workspace so it can read sibling skills, project guides and the helper. Your target stays the working directory. Gemini may ask to activate a skill or approve its tools. The linked directory must remain available.

## Grok Build

Install the complete package using xAI’s Grok Build CLI. The plugin manager copies it to its installation directory. Use the launcher in that copy so the loaded skill, its references and the helper all come from the same version. [Grok plugins](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/09-plugins.md)

```sh
grok plugin install "$plugin_root"
# Review the preview and package source before trusting it.
grok plugin install "$plugin_root" --trust
grok plugin list --json
grok inspect --json
GROK_PLUGIN_DIR="$(grok plugin list --json | python3 -c 'import json, sys
print(next(p["path"] for p in json.load(sys.stdin) if p["name"] == "nicodeen" and p["status"] == "installed"))')"
python3 "$GROK_PLUGIN_DIR/scripts/run_workflow.py" grok --model "$GROK_MODEL" --target-dir "$TARGET" \
  "Find and fix the failing tests."
```

The `skills` section of `grok inspect --json` should contain `nicodeen` with `source.plugin_name` set to `nicodeen`. The launcher starts `grok --model … -- "<request>"` in the target directory. Grok Build 1.0.100 uses the selected model for the workflow. Its own background requests, such as generating a session title, can use a different model.

## OpenCode

Run `opencode --version` and add the appropriate `skills` entry to your existing OpenCode configuration. Keep the other entries, including your permission settings. Use the absolute path to the checkout’s `skills` directory. [OpenCode skills](https://opencode.ai/docs/skills/) · [OpenCode 1.x skills](https://opencode.ai/v1/docs/skills/)

| OpenCode | Setting in `opencode.json` | Check discovery from the target project |
| --- | --- | --- |
| 2.x | `"skills": ["/absolute/path/to/nicodeen/skills"]` | `opencode api skill.list --param "directory=$PWD"` |
| 1.x | `"skills": {"paths": ["/absolute/path/to/nicodeen/skills"]}` | `opencode debug skill` |

Look for the skill named `nicodeen` and its checkout path. OpenCode 2.x loads skills as its local server starts. If the first list is empty, repeat the command after startup. Pick a provider/model from `opencode models`.

```sh
python3 "$plugin_root/scripts/run_workflow.py" opencode --model "$OPENCODE_MODEL" --target-dir "$TARGET" \
  "Find and fix the failing tests."
```

The launcher reads the installed OpenCode version. It opens `opencode mini --model … --prompt …` on 2.x and `opencode --model … --prompt …` on 1.x. Both modes let you respond to approval prompts in the terminal. [OpenCode CLI commands](https://opencode.ai/docs/cli/commands/)

### Z.ai GLM

Connect your general Z.AI account in OpenCode, then run `opencode models zai`. Use an available ID including the `zai/` prefix for the workflow. The direct packet reviewer takes the provider name `zai` and the bare model ID. The general API and the Z.AI Coding Plan have separate endpoints and quotas. [Z.AI API](https://docs.z.ai/api-reference/introduction) · [OpenCode provider identities](https://github.com/anomalyco/opencode/blob/dev/packages/ai/README.md)

```sh
python3 "$plugin_root/scripts/run_workflow.py" opencode --model "zai/$GLM_MODEL" --target-dir "$TARGET" \
  "Plan and implement the requested change."
```

## Preview a workflow

Add `--dry-run` before the task to print the native arguments, skill and helper locations, and target directory as JSON. The preview sends no model request. For OpenCode it runs the local `--version` check. To verify the helper against your target separately, run:

```sh
python3 "$plugin_root/scripts/zagrosi_skills.py" team status --target-dir "$TARGET"
```

The launcher inherits the host’s authentication, permissions and sandbox, and supplies the path of its Python interpreter for helper commands. It expects the installed skill to resolve to the same package as the launcher. If discovery shows another copy, run its launcher or adjust the skill registration. Codex and Claude Code continue to use their native [plugin installation](../README.md#install).
