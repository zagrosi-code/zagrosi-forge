# Run nicodeen in Copilot CLI or Mistral Vibe

Set `plugin_root` to the absolute path of your complete nicodeen checkout or installation and `TARGET` to the project you want to work on. Both hosts start an interactive session in that project and use their normal tool approval settings. The launcher adds the package directory so the host can read sibling skills and run the Python helper. When using a source checkout, its own `AGENTS.md` describes development of nicodeen. Follow the target project's instructions for changes in the target.

## GitHub Copilot CLI

Sign in with your Copilot account or configure one of the CLI’s supported custom providers. Choose a concrete model available to that account or provider. The launcher loads nicodeen directly with `--plugin-dir`. Use `/skills` in the session to inspect the discovered skills. [Copilot CLI](https://github.com/github/copilot-cli) · [Copilot agent skills](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-skills)

```sh
python3 "$plugin_root/scripts/run_workflow.py" copilot --model "$COPILOT_MODEL" --target-dir "$TARGET" \
  "Plan and implement the requested change."
```

Copilot can ask you to trust the target directory and approve the interpreter or helper command. For an environment-configured custom provider, the launcher gives `--model` precedence over an inherited `COPILOT_PROVIDER_WIRE_MODEL` for this session. For a saved provider, check how its configured model name maps to the inference endpoint.

## Mistral Vibe

In your Vibe user configuration, add the installed package's absolute `skills` path to `skill_paths`, preserving existing entries. The example below is a TOML setting for `~/.vibe/config.toml`. Vibe also supports a custom `VIBE_HOME`. [Vibe skills](https://docs.mistral.ai/vibe/code/cli/skills) · [Vibe configuration](https://docs.mistral.ai/vibe/code/cli/configuration-reference)

```toml
skill_paths = ["/absolute/path/to/nicodeen/skills"]
```

Set `VIBE_MODEL` to the configured Vibe model alias you intend to use. The alias selects its configured provider and model for the new session. Start Vibe with an API key or account already configured for that provider.

```sh
python3 "$plugin_root/scripts/run_workflow.py" vibe --model "$VIBE_MODEL" --target-dir "$TARGET" \
  "Plan and implement the requested change."
```

Use the slash-command picker to find `/nicodeen`. Vibe's own approval policy controls tool execution. To send a separate review packet directly to Mistral, use the existing [Mistral API reviewer](../skills/nicodeen/references/providers.md#api-reviewers).
