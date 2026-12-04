"""Start an interactive nicodeen workflow using the user's installed coding host."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
PROMPT_FLAGS = {"gemini": "--prompt-interactive", "opencode": "--prompt", "grok": "--"}
NPM_PACKAGES = {"gemini": ("@google/gemini-cli",), "opencode": ("@opencode/cli", "opencode-ai")}
# npm's final command passes %* to the quoted package bin, relative to the shim.
NPM_TARGET = re.compile(r'"%(?:dp0%|~dp0)[\\/]*([^"\r\n]+)"[ \t]+%\*\s*\Z', re.IGNORECASE)


def npm_entrypoint(host: str, shim: Path) -> Path | None:
    packages = NPM_PACKAGES.get(host)
    if not packages:
        return None
    modules = shim.parent.parent if shim.parent.name == ".bin" else shim.parent / "node_modules"
    try:
        match = NPM_TARGET.search(shim.read_text(encoding="utf-8-sig"))
        if not match:
            return None
        target = (shim.parent / match[1].replace("\\", "/")).resolve()
        for name in packages:
            package = (modules / name).resolve()
            if target.is_relative_to(package) and target.is_file():
                binaries = json.loads((package / "package.json").read_text(encoding="utf-8"))["bin"]
                entry = binaries[host] if isinstance(binaries, dict) else binaries
                if (package / entry).resolve() == target:
                    return target
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def host_command(host: str) -> list[str]:
    executable = shutil.which(host)
    if not executable:
        raise FileNotFoundError(f"Install {host} and add it to PATH.")
    path = Path(executable).absolute()
    if path.suffix.lower() not in {".bat", ".cmd"}:
        return [str(path)]

    # Windows npm shims run cmd.exe, which would reinterpret the task as shell text.
    entry = npm_entrypoint(host, path)
    if entry:
        if entry.suffix.lower() == ".exe":
            return [str(entry)]
        node = shutil.which("node.exe")
        if node:
            return [str(Path(node).absolute()), str(entry)]
    raise ValueError(f"Cannot run {path} safely. Install a native {host} executable"
                     " or use an official npm installation with Node.js on PATH.")


def opencode_mode(command: list[str], target: Path) -> list[str]:
    version = subprocess.run([*command, "--version"], cwd=target, capture_output=True,
                             text=True, timeout=10)
    match = re.fullmatch(r"(?:opencode )?v?([12])\.\d+\.\d+(?:[-+][^\s]+)?", version.stdout.strip())
    if version.returncode or not match:
        raise ValueError("Unsupported OpenCode version. Install OpenCode 1.x or 2.x.")
    return ["mini"] if match[1] == "2" else []


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", choices=sorted(PROMPT_FLAGS))
    parser.add_argument("--model", required=True, help="Exact host model ID (provider/model for OpenCode)")
    parser.add_argument("--target-dir", type=Path, default=Path.cwd(), help="Project directory (default: current)")
    parser.add_argument("--dry-run", action="store_true", help="Print native arguments and working directory as JSON")
    parser.add_argument("task", help="Your request as a single argument")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("The nicodeen helper requires Python 3.11 or newer.")

    model_words = args.model.split()
    if model_words != [args.model] or args.model.startswith("-") or not args.model.isprintable():
        parser.error("Give a model ID without whitespace or leading hyphens.")
    provider, _, model = args.model.partition("/")
    if args.host == "opencode" and not (provider and model):
        parser.error("OpenCode requires a provider/model ID.")
    if not args.task.strip():
        parser.error("Give a nonempty task.")
    target = args.target_dir.resolve()
    if not target.is_dir():
        parser.error(f"Target directory does not exist: {target}")

    skill = ROOT / "skills/nicodeen/SKILL.md"
    helper = ROOT / "scripts/zagrosi_skills.py"
    if not (skill.is_file() and helper.is_file()):
        parser.error("Run this launcher from a complete nicodeen installation.")
    prompt = (f"Activate the installed nicodeen skill from {skill}. "
              "Resolve symlinks when checking its location. If it is missing or comes from another "
              "installation, stop and report its location. "
              f"Run the bundled helper at {helper} with {sys.executable}. Use the current working directory as the target.\n\n"
              f"{args.task}")
    arguments = ["--model", args.model, PROMPT_FLAGS[args.host], prompt]
    if args.host == "gemini":
        # Activation exposes only one skill folder. Sibling skills, docs and the helper live at ROOT.
        arguments = ["--include-directories", str(ROOT), *arguments]
    try:
        need_executable = args.host == "opencode" or not args.dry_run
        command = host_command(args.host) if need_executable else [args.host]
        if args.host == "opencode":
            arguments = [*opencode_mode(command, target), *arguments]
        if args.dry_run:
            print(json.dumps({"argv": [args.host, *arguments], "cwd": str(target)}))
            return 0
        return subprocess.run([*command, *arguments], cwd=target).returncode
    except FileNotFoundError as error:
        print(error, file=sys.stderr)
        return 127
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(error, file=sys.stderr)
        return 126
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
