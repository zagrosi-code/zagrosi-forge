"""Isolated baseline initialization for coding trials."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess


def initialize_repository(workspace: Path, baseline: dict[str, str]) -> None:
    """Commit trusted fixture bytes without inheriting another repository or hooks."""
    metadata = workspace / ".git"
    if metadata.exists() or metadata.is_symlink():
        raise ValueError("Trial fixture must not contain Git metadata")
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
               GIT_ATTR_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", GIT_AUTHOR_DATE="2000-01-01T00:00:00+00:00",
               GIT_COMMITTER_DATE="2000-01-01T00:00:00+00:00")

    def git(*args):
        subprocess.run(["git", *args], cwd=workspace, env=env, check=True,
                       capture_output=True, text=True, timeout=30)

    try:
        git("init", "--quiet", "--template=", "--initial-branch=trial")
        hooks = metadata / "disabled-hooks"
        hooks.mkdir()
        (metadata / "info").mkdir(exist_ok=True)
        empty = metadata / "info/empty"  # Not the null device, which Windows Git refuses as an exclude file.
        empty.write_bytes(b"")
        for name, value in (("user.name", "Forge Trial"), ("user.email", "forge-trial@example.invalid"),
                            ("core.hooksPath", hooks.as_posix()), ("commit.gpgSign", "false"),
                            ("maintenance.auto", "false"), ("gc.auto", "0"),
                            ("core.autocrlf", "false"), ("core.excludesFile", empty.as_posix()),
                            ("core.attributesFile", empty.as_posix())):
            git("config", "--local", name, value)
        (metadata / "info/exclude").write_text("/.planning/\n__pycache__/\n.pytest_cache/\n*.pyc\n*.pyo\n")
        paths = [name for name in sorted(baseline) if not name.startswith(".planning/")]
        if paths:
            git("add", "--force", "--", *paths)
        commit_args = [] if paths else ["--allow-empty"]
        git("commit", "--quiet", "--no-gpg-sign", *commit_args, "-m", "Trial baseline")
    except FileNotFoundError as exc:
        raise ValueError("Git is required to prepare an isolated trial workspace") from exc
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"Git baseline preparation failed: {exc}") from exc
