# Research

Use `rg` to inspect relevant code/callers, tests, config, and CI. Fetch current
external contracts using repository-required documentation tools. Record only
`evidence -> implication -> decision` in the canonical plan; separate research
files only for independent reuse/audit.

When the target keeps `.forge/lessons.md`, read it first. Carry each entry whose
`applies_when` matches the change into the plan as evidence, and note entries
whose `retire_when` now holds so Finish can retire them.

Delegate bounded questions; merge findings once. In Claude Code, run
[delegated agents](../../zagrosi-forge/references/providers.md#delegated-agents) in the foreground when offered.
Stop researching when remaining unknowns cannot change implementation. Ask only
for unresolved material choices.
