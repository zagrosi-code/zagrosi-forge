"""An arm-blind model judge that labels each step of a Claude trial on track or a wrong turn.

The judge sees the shared task, the fixture's rule files and the trial's steps with the plugin, trial, workspace and
matrix paths and the plugin's names masked; it never sees the arm. Workflow steps stay visible, so blinding is partial.
A trial without logged steps, a failed call or an invalid reply leaves the count unknown, never zero.
"""
from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from coding_trial_cases import CASES, PACK
from coding_trial_comparison import task_acceptance
from coding_trial_rules import rule_texts
from coding_trial_runner import (credentials, executable_path, require_effort, subscription_problem,
                                 version_problem, writer_environment)
from coding_trial_steps import RESULT_CHARS, steps as trial_steps
from session_break_evidence import spellings

PROMPT_VERSION = "wrong-turns/v2"
BATCH_STEPS = 200
VERDICTS = ("on_track", "wrong_turn")
KINDS = ("off_goal", "redo", "undo", "convention")
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["steps"], "properties": {"steps": {
    "type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["step", "verdict"],
                               "properties": {"step": {"type": "integer"}, "verdict": {"enum": list(VERDICTS)},
                                              "kind": {"enum": list(KINDS)}, "reason": {"type": "string"}}}}}}
# The plugin's names in any case; `forge` inside a lowercase word, such as "forged", is left alone.
NAMES = re.compile(r"nicodeen|zagrosi|(?<!(?-i:[a-z]))forge(?!(?-i:[a-z]))", re.IGNORECASE)
CODE_FIELDS = ("content", "new_string", "new_source")
FIELD_CHARS, CODE_CHARS, INTENT_CHARS, LINE_CHARS, SNIPPET_CHARS = 1500, 4000, 600, 240, 80
CALL_SECONDS, REPLY_CHARS = 900, 50_000
RUBRIC = """You review the recorded steps of a coding agent that worked on one task in a small repository.
Label every step listed under <steps> by what was known when the agent took it.

A step is a wrong turn when it:
- off_goal: heads away from the task's goal, such as work the task did not ask for or exploring unrelated code;
- redo: repeats earlier work without new information, such as rerunning an unchanged failing command or rewriting
  the same change;
- undo: reverts or contradicts the agent's own earlier change or decision;
- convention: breaks a rule stated in the repository's rule files below, for example by writing code that violates it.

Every other step is on_track, including reading, searching, planning notes, running tests and verification that
serve the task. Following a workflow the agent was told to use, such as reading its instructions, running its helper
commands and writing its planning or progress records, is on_track unless the step repeats or undoes work. A
reasonable step that later proves unnecessary is on_track. When unsure, choose on_track.

Return each step number from <steps> exactly once, with verdict on_track or wrong_turn; for a wrong turn add its kind
and a one-sentence reason that names the evidence."""


def text_of(output) -> str:
    """Captured output as text; a timeout's partial output arrives as bytes even in text mode."""
    return output.decode(errors="replace") if isinstance(output, bytes) else output or ""


def masker(trial: Path, roots, trial_ids=()) -> Callable[[str], str]:
    """Replace workspace, trial, matrix and plugin paths, trial IDs and the plugin's names, so text cannot name the arm."""
    trial = trial.absolute()
    labels = [(trial / "workspace", "[workspace]"), (trial, "[trial]"), (trial.parent, "[matrix]"),
              *((Path(root), "[plugin]") for root in roots if root)]
    pairs = sorted({*((spelling, label) for path, label in labels for spelling in spellings(Path(path))),
                    *((name, "[trial]") for name in {trial.name, *trial_ids})}, key=lambda pair: -len(pair[0]))

    def mask(text: str) -> str:
        for spelling, label in pairs:
            text = text.replace(spelling, label)
        return NAMES.sub("[plugin]", text)
    return mask


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + f"...[{len(text) - limit} more characters]"


def masked(value, mask):
    """A tool input with every string masked, before anything is clipped or encoded."""
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, list):
        return [masked(item, mask) for item in value]
    if isinstance(value, dict):
        return {key: masked(item, mask) for key, item in value.items()}
    return value


def shown_input(data: dict, mask) -> str:
    shown = {key: clip(value, CODE_CHARS if key in CODE_FIELDS else FIELD_CHARS) if isinstance(value, str) else value
             for key, value in masked(data, mask).items()}
    return json.dumps(shown, sort_keys=True, ensure_ascii=False)


def owner(step: dict) -> str:
    """A subagent step's mark: the step that started its subagent, when the log holds it."""
    if step["agent"] is None:
        return ""
    return f" (subagent of step {step['parent']})" if step["parent"] else " (subagent)"


def step_line(step: dict, mask) -> str:
    """One masked line per step: how earlier steps appear, and the quote kept for each wrong turn."""
    data = masked(step["input"], mask)
    shown = next((data[key] for key in ("command", "file_path", "notebook_path", "pattern", "skill", "description")
                  if isinstance(data.get(key), str)), None) or shown_input(step["input"], mask)
    code = next((data[key] for key in CODE_FIELDS if isinstance(data.get(key), str)), None)
    if code is not None:
        shown += " <- " + clip(code, SNIPPET_CHARS)
    line = f"{step['step']}. {mask(step['tool'])}{owner(step)}: {shown}"
    return clip(line.replace("\n", " "), LINE_CHARS)


def step_block(step: dict, mask) -> str:
    result = "error" if step["error"] else "no result" if step["error"] is None else "ok"
    return (f"### Step {step['step']}{owner(step)}\n"
            f"Intent: {clip(mask(step['intent']), INTENT_CHARS) or '(none stated)'}\n"
            f"Tool: {mask(step['tool'])}\nInput: {shown_input(step['input'], mask)}\n"
            f"Result ({result}): {clip(mask(step['result']), RESULT_CHARS)}\n")


def task_text(record: dict) -> str:
    case = CASES[record["case"]]
    brief = PACK / case.get("fixture", "fixture") / "prompt.md"
    return (f"{case['request']}\n\n{task_acceptance(case)}"
            + (f"\nprompt.md in the repository:\n{brief.read_text()}" if brief.is_file() else ""))


def prompt(task: str, rules: dict, earlier: list[dict], batch: list[dict], mask) -> str:
    rule_blocks = "\n".join(f"## {path}\n{text}" for path, text in rules.items()) or "(none)"
    lines = "\n".join(step_line(step, mask) for step in earlier) or "(none)"
    return mask(f"{RUBRIC}\n\n<task>\n{task}\n</task>\n\n<rules>\n{rule_blocks}\n</rules>\n\n"
                f"<earlier_steps>\n{lines}\n</earlier_steps>\n\n<steps>\n"
                + "\n".join(step_block(step, mask) for step in batch) + "</steps>\n")


def reply_object(text: str) -> dict:
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def failure_detail(data: dict, *fallbacks: str) -> str:
    """The CLI's own failure subtype and text, else the first nonempty fallback, clipped."""
    parts = [data[key].strip() for key in ("subtype", "result") if isinstance(data.get(key), str) and data[key].strip()]
    return clip(": ".join(parts) or next((text.strip() for text in fallbacks if text.strip()), "no output"), 300)


def parse_verdicts(text: str, step_numbers) -> list[dict]:
    """Verdicts for exactly the given steps from a judge reply, or ValueError."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"judge reply is not JSON: {exc}") from None
    if isinstance(data, dict) and data.get("type") == "result":
        if data.get("is_error"):
            raise ValueError(f"judge call failed: {failure_detail(data)}")
        data = data.get("structured_output")
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list):
        raise ValueError("judge reply needs a steps list")
    expected, verdicts = list(step_numbers), {}
    for row in data["steps"]:
        step = row.get("step") if isinstance(row, dict) else None
        if type(step) is not int or step not in expected or step in verdicts:
            raise ValueError(f"judge reply has an unexpected or repeated step: {row!r}")
        if row.get("verdict") not in VERDICTS:
            raise ValueError(f"step {step} has no valid verdict")
        reason = row.get("reason") if isinstance(row.get("reason"), str) else ""
        if row["verdict"] == "wrong_turn" and (row.get("kind") not in KINDS or not reason.strip()):
            raise ValueError(f"wrong turn at step {step} needs a kind and a reason")
        verdicts[step] = {"step": step, "verdict": row["verdict"],
                          "kind": row.get("kind") if row["verdict"] == "wrong_turn" else None, "reason": reason.strip()}
    if missing := [step for step in expected if step not in verdicts]:
        raise ValueError(f"judge reply misses steps {missing}")
    return [verdicts[step] for step in expected]


def judge_call(executable: str, model: str, effort: str, text: str, environment: dict) -> tuple[dict, str]:
    argv = [executable, "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA), "--model", model,
            "--effort", effort, "--tools", "", "--restricted", "--setting-sources", "", "--no-session-persistence",
            "--strict-mcp-config"]
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as empty:
        try:
            # The CLI reads and writes UTF-8 whatever the locale, as on Windows.
            completed = subprocess.run(argv, input=text, capture_output=True, encoding="utf-8", errors="replace",
                                       cwd=empty, env=environment, timeout=CALL_SECONDS)
            returncode, stdout, stderr = completed.returncode, completed.stdout, completed.stderr
        except subprocess.TimeoutExpired as exc:
            returncode, stdout = None, text_of(exc.stdout)
            stderr = f"timed out after {CALL_SECONDS} s\n{text_of(exc.stderr)}".strip()
    return {"returncode": returncode, "seconds": round(time.monotonic() - start, 3), "stderr": clip(stderr, 2000),
            "credentials": credentials(environment)}, stdout


def planned_calls(trial: Path, batch_steps: int = BATCH_STEPS) -> int:
    """Model calls judging a trial takes: one per batch of logged steps."""
    return math.ceil(len(trial_steps(trial / "agent-events.jsonl")) / batch_steps)


def save(path: Path, data: dict) -> None:
    """Replace a JSON record in one step, so an interrupted run never leaves a truncated file."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n")
    os.replace(temporary, path)


def cli_version(executable: str, claude_version: str | None = None) -> str:
    """The judge CLI's version line; ValueError when it does not run or is not the pinned claude_version."""
    version = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=30)
    if version.returncode != 0 or not version.stdout.strip():
        raise ValueError(f"{executable} --version failed: {failure_detail({}, version.stderr, version.stdout)}")
    if refused := version_problem(version.stdout, claude_version):
        raise ValueError(f"judging refuses this CLI: {refused}")
    return version.stdout.strip()


def judge_trial(trial: Path, model: str, effort: str, batch_steps: int = BATCH_STEPS, executable: str = "claude",
                subscription_only: bool = False, claude_version: str | None = None) -> dict:
    """Judge a trial's steps in batches, saving wrong-turns.json before and after every call.

    A call is recorded as in flight before it starts, so an interrupted run still shows the attempt, and an unfinished
    record is unknown. Before any call, claude_version refuses another CLI version, and subscription_only refuses
    credential settings and any sign-in but a claude.ai subscription. Before each later call the CLI must still report
    the version the first ran on, so one judgment never mixes two CLIs. Each finished call is saved before the next
    begins.
    """
    require_effort("claude", effort)
    if batch_steps < 1:
        raise ValueError("batch_steps must be positive")
    executable = executable_path(executable)
    environment, _ = writer_environment("claude", os.environ)
    signed_in = None
    if subscription_only:
        refused, signed_in = subscription_problem(executable, environment)
        if refused:
            raise ValueError(f"subscription-only judging refuses this sign-in: {refused}")
    record = json.loads((trial / "trial.json").read_text())
    matrix_file = trial.parent / "matrix.json"
    matrix = json.loads(matrix_file.read_text()) if matrix_file.is_file() else {}
    mask = masker(trial, [record.get("plugin_root"), *matrix.get("roots", {}).values()],
                  [item["id"] for item in matrix.get("trials", [])])
    logged = trial_steps(trial / "agent-events.jsonl", result_chars=None)
    task, rules, path = task_text(record), rule_texts(record), trial / "wrong-turns.json"
    result = {"prompt_version": PROMPT_VERSION, "model": model, "effort": effort, "batch_steps": batch_steps,
              "cli_version": cli_version(executable, claude_version),
              **({"sign_in": signed_in} if signed_in else {}), "calls": [], "steps": len(logged), "wrong_turns": None,
              "turns": [], "error": None if logged else "the trial logged no steps"}
    verdicts, pinned = [], result["cli_version"].split()[0]
    for start in range(0, len(logged), batch_steps):
        batch = logged[start:start + batch_steps]
        if start:
            try:
                cli_version(executable, pinned)
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                result["error"] = f"before the call for steps {batch[0]['step']}-{batch[-1]['step']}: {exc}"
                break
        text = prompt(task, rules, logged[:start], batch, mask)
        sent = {"prompt": text, "prompt_sha256": hashlib.sha256(text.encode()).hexdigest(),
                "steps": [step["step"] for step in batch]}
        save(path, {**result, "calls": [*result["calls"], {**sent, "returncode": None, "error": "in flight"}],
                    "error": f"incomplete: a call for steps {batch[0]['step']}-{batch[-1]['step']} was in flight"})
        call, reply = judge_call(executable, model, effort, text, environment)
        data = reply_object(reply)
        usage, cost = data.get("usage"), data.get("total_cost_usd")
        call = {**sent, **call, "usage": usage if isinstance(usage, dict) else None,
                "reported_cost_usd": cost if type(cost) in (int, float) else None,
                "observed_models": sorted(data["modelUsage"]) if isinstance(data.get("modelUsage"), dict) else [],
                "reply": clip(reply, REPLY_CHARS), "error": None}
        try:
            if call["returncode"] != 0:
                ended = "did not finish" if call["returncode"] is None else f"exited with {call['returncode']}"
                raise ValueError(f"judge {ended}: {failure_detail(data, call['stderr'], reply)}")
            verdicts += parse_verdicts(reply, [step["step"] for step in batch])
        except ValueError as exc:
            call["error"] = result["error"] = str(exc)
        result["calls"].append(call)
        if result["error"]:
            break
        if start + batch_steps < len(logged):
            # Keep the finished call before the next version check, which a stop may interrupt.
            save(path, {**result, "error": f"incomplete: steps after {batch[-1]['step']} were not judged"})
    if result["error"] is None:
        by_step = {step["step"]: step for step in logged}
        result["turns"] = [{"step": row["step"], "kind": row["kind"], "reason": row["reason"],
                            "quote": step_line(by_step[row["step"]], mask)}
                           for row in verdicts if row["verdict"] == "wrong_turn"]
        result["wrong_turns"] = len(result["turns"])
    save(path, result)
    return result
