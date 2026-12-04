#!/usr/bin/env python3
"""Run complete tasks under one evaluator; retain every scheduled attempt."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import statistics
import subprocess
import sys
import time

if os.name == "posix":
    import fcntl
else:
    import msvcrt

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))
from coding_trial_comparison import packets, reviews
from coding_trial_decision import decide
from coding_trial_judge import BATCH_STEPS, PROMPT_VERSION, cli_version, judge_trial, planned_calls
from coding_trial_outcomes import accepted_outcomes
from coding_trial_rules import audit_trial
from coding_trial_runner import (EFFORT_CHOICES, executable_path, require_effort, subscription_problem,
                                 version_problem, writer_environment)
from coding_trial_steps import steps as trial_steps
from session_break_evidence import code_path


def read(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def load_matrix(directory: Path) -> dict:
    manifest = read(directory / "matrix.json")
    if not manifest.get("trials"):
        raise ValueError("A nonempty matrix.json is required")
    return manifest


# Changes small enough for Direct's criteria: one feature and one bug fix.
DIRECT_CASES = ["summary", "retry-queue"]
ARM_FLAGS = {"plain": "--plain-agent", "direct": "--direct"}


def schedule(cases: list[str], depths: list[str], repeats: int, comparison: bool, *, previous: bool = True,
             direct: bool = False, arms: list[str] | None = None) -> list[dict]:
    """Rotate arm order across case/depth/repetition blocks; `arms` overrides the Forge/plain comparison arms."""
    items = []
    if arms is None:
        arms = ((["previous"] if previous else []) + (["direct"] if direct else []) + ["current", "plain"]
                if comparison else ["current"])
    for repeat in range(1, repeats + 1):
        for depth in depths:
            for case in cases:
                block = f"{case}-{depth}-{repeat}"
                offset = (len(items) // len(arms)) % len(arms)
                for arm in arms[offset:] + arms[:offset]:
                    items.append({"id": f"{block}-{arm}" if comparison else block,
                                  "case": case, "depth": depth, "arm": arm, "block": block})
    return items



def logged_steps(trial: Path) -> int:
    return len(trial_steps(trial / "agent-events.jsonl"))


def exclusions(trial: Path, claude: bool) -> list[str]:
    """Why a writer run cannot count: a trial that never started, an attempt that never finished, or a Claude writer
    without a clean registration, without logged steps, or that ended with an error or without a result before its
    time ran out."""
    if not trial.is_dir():
        return ["the trial never started"]
    record, telemetry, reasons = read(trial / "trial.json"), read(trial / "telemetry.json"), []
    runner = record.get("runner")
    if not isinstance(runner, dict):
        reasons.append("the attempt did not finish")
    if claude or "registration" in telemetry:
        registered = telemetry.get("registration")
        if not isinstance(registered, dict):
            reasons.append("the writer registered nothing")
        elif registered.get("error"):
            reasons.append(str(registered["error"]))
        if not logged_steps(trial):
            reasons.append("the trial logged no steps")
        if telemetry.get("result_error"):
            reasons.append(f"the writer ended with an error: {telemetry['result_error']}")
        elif not telemetry.get("result_received") and not (runner or {}).get("timed_out"):
            reasons.append("the writer ended without a result")
    return reasons


def governing_read(audit: dict, governing: str | None) -> bool | None:
    """Whether a run read its case's governing rule file before its first edit, as the audit ordered its steps.

    None when that is unknown: no governing file, no logged steps, no seen edit, a step the audit cannot follow that
    could change the answer (see coding_trial_rules.came_before), or an audit written before it ordered reads.
    """
    if not governing or not audit.get("steps"):
        return None
    return next((row.get("read_before_first_edit") for row in audit["rule_files"] if row["path"] == governing), None)


def wrong_turn_summary(rows: list[dict]) -> dict:
    """Judged counts per run and by kind; an invalid run or one without a valid judgment stays unknown, outside total,
    mean and kinds."""
    counts = [row["wrong_turns"] if row["valid"] else None for row in rows]
    judged = [count for count in counts if count is not None]
    kinds = sum((Counter(row["wrong_turn_kinds"]) for row, count in zip(rows, counts) if count is not None), Counter())
    return {"judged": len(judged), "unknown": len(counts) - len(judged), "runs": counts,
            "total": sum(judged) if judged else None, "mean": statistics.mean(judged) if judged else None,
            "kinds": dict(sorted(kinds.items()))}


def judge_identity(judgment: dict) -> dict | None:
    """The judge a judgment names, by model, effort, prompt version, steps per call and CLI version; None without a
    judgment."""
    return {key: judgment.get(key) for key in ("model", "effort", "prompt_version", "batch_steps", "cli_version")
            } if judgment else None


def judge_records(trial: Path) -> tuple[dict, list[dict]]:
    """A trial's current judgment and every judge call it spent, a kept failed judgment's included."""
    current = read(trial / "wrong-turns.json")
    return current, [*read(trial / "wrong-turns.failed.json").get("calls", []), *current.get("calls", [])]


def rule_reads(audit: dict) -> dict | None:
    """A run's rule files opened before its first edit, those whose content it read by then, and those whose content
    it may or may not have read by then.

    A content read is a Read call or a shell read, never a search listing, counted where the audit orders it before
    the first edit. A run with no seen edit, no step the audit cannot follow and no changed code made no edit, so every
    rule file it opened or read counts, and one it may have read only in a step the audit cannot confirm is unknown.
    Without a seen edit, an opaque step may have edited code, so the order of each rule file is unknown. A run without
    an audit or without logged steps has no result.
    """
    if not audit.get("steps"):
        return None
    rows, changed = audit["rule_files"], audit.get("changed_paths")
    if (audit.get("first_edit") is None and not audit.get("opaque_steps") and changed is not None
            and not any(code_path(path) for path in changed)):
        opened = [row for row in rows if row["opened"]]
        read = [row for row in rows if row["first_read_step"] is not None]
        unknown = [row for row in rows if row["first_read_step"] is None and row.get("unsure_read_steps")]
    else:
        opened = [row for row in rows if row["before_first_edit"]]
        read = [row for row in rows if row.get("read_before_first_edit")]
        unknown = [row for row in rows if row.get("read_before_first_edit") is None]
    return {"before_first_edit": [row["path"] for row in opened],
            "read_before_first_edit": [row["path"] for row in read],
            "read_order_unknown": [row["path"] for row in unknown],
            "unread_governing": [row["path"] for row in audit["unread_governing"]],
            "opaque_steps": len(audit["opaque_steps"]), "first_opaque_step": min(audit["opaque_steps"], default=None)}


def rule_read_summary(rows: list[dict]) -> dict:
    """Valid audited runs, and for each rule file how many of them opened it before the first edit, read its content
    by then, may or may not have read it by then, and changed code it governs without opening it."""
    audited = [row["rule_reads"] for row in rows if row["rule_reads"] is not None and row["valid"]]

    def runs(key: str) -> dict:
        return dict(Counter(path for reads in audited for path in reads[key]))
    return {"audited": len(audited), "rule_reads_before_edit": runs("before_first_edit"),
            "content_reads_before_edit": runs("read_before_first_edit"),
            "read_order_unknown": runs("read_order_unknown"), "unread_governing": runs("unread_governing")}


def budget(directory: Path) -> dict:
    """Model attempts spent: every scheduled trial that started, kept failures included, and every recorded judge call.

    A trial's folder marks a start, so an attempt stopped before it recorded anything still counts.
    """
    started = [trial for item in load_matrix(directory)["trials"]
               for trial in (directory / item["id"], directory / f"{item['id']}.failed") if trial.is_dir()]
    calls = sum(len(judge_records(trial)[1]) for trial in started)
    return {"writer_runs": len(started), "judge_calls": calls, "total": len(started) + calls}


def report(directory: Path) -> dict:
    manifest = load_matrix(directory)
    claude = (manifest.get("settings") or {}).get("host") == "claude"
    groups = defaultdict(list)
    for item in manifest["trials"]:
        trial = directory / item["id"]
        result, attempt = read(trial / "result.json"), read(trial / "attempt.json")
        runner = result.get("runner") or read(trial / "trial.json").get("runner") or {}
        complete = result.get("success") is True and bool(attempt) and runner.get("returncode") == 0
        status = ("passed" if complete else "failed" if result or attempt else "unfinished" if trial.is_dir()
                  else "cancelled" if manifest.get("cancelled") else "pending")
        quality = result.get("common_quality")
        common_status = "unknown"
        if isinstance(quality, dict) and type(quality.get("success")) is bool:
            if not quality["success"] or runner.get("returncode") not in (None, 0):
                common_status = "failed"
            elif attempt and runner.get("returncode") == 0:
                common_status = "passed"
        (judged, calls), audited = judge_records(trial), read(trial / "rule-reads.json")
        steps = logged_steps(trial) if claude else audited.get("steps", judged.get("steps"))
        reasons, kept = exclusions(trial, claude), directory / f"{item['id']}.failed"
        governing = (manifest.get("cases", {}).get(item["case"]) or {}).get("governing_rule")
        costs = [call["reported_cost_usd"] for call in calls if type(call.get("reported_cost_usd")) in (int, float)]
        groups[(item.get("arm", "current"), item["case"], item["depth"])].append({
            "id": item["id"], "status": status, "runner_seconds": runner.get("seconds"),
            "common_quality": common_status,
            "attempt_seconds": attempt.get("seconds"), "timed_out": runner.get("timed_out"),
            "returncode": attempt.get("returncode"),
            "reported_telemetry": result.get("reported_telemetry") or read(trial / "telemetry.json") or None,
            "behavior": result.get("behavior", {}).get("success"),
            "workflow": result.get("workflow", {}).get("success"),
            "cleanup": result.get("cleanup", {}).get("success"),
            "provenance": result.get("plugin_provenance", {}).get("status"),
            "before": result.get("before"), "after": result.get("after"),
            "valid": not reasons, "exclusions": reasons,
            "kept_failure": {"id": kept.name, "exclusions": exclusions(kept, claude)} if kept.is_dir() else None,
            "steps": steps, "judge_calls": len(calls), "failed_judge_calls": sum(bool(call.get("error")) for call in calls),
            "judge": judge_identity(judged), "judge_cost_usd": sum(costs) if costs else None,
            "judge_error": judged.get("error"),
            "wrong_turns": judged.get("wrong_turns"),
            "wrong_turn_kinds": dict(Counter(turn["kind"] for turn in judged.get("turns", []))),
            "wrong_turn_quotes": [f"{turn['kind']}: {turn['quote']}" for turn in judged.get("turns", [])],
            "rule_reads": rule_reads(audited), "governing_rule": governing,
            "governing_read_before_edit": governing_read(audited, governing),
            "outside_references": audited.get("outside_references"),
        })
    summaries = []
    for (arm, case, depth), attempts in sorted(groups.items()):
        times = [row["runner_seconds"] for row in attempts if row["runner_seconds"] is not None]
        summaries.append({"arm": arm, "case": case, "depth": depth, "scheduled": len(attempts),
                          "outcomes": dict(Counter(row["status"] for row in attempts)),
                          "timed_attempts": len(times),
                          "median_runner_seconds": statistics.median(times) if times else None,
                          "accepted_outcomes": accepted_outcomes(attempts),
                          "common_quality_outcomes": dict(Counter(row["common_quality"] for row in attempts)),
                          "accepted_common_quality": accepted_outcomes(attempts, status_key="common_quality"),
                          "wrong_turns": wrong_turn_summary(attempts), **rule_read_summary(attempts),
                          "attempts": attempts})
    arms, judges = defaultdict(list), []
    for (arm, _, _), attempts in groups.items():
        arms[arm] += attempts
        for row in attempts:
            if row["judge"] and row["judge"] not in judges:
                judges.append(row["judge"])
    comparative = reviews(directory)
    expected = {item["block"] for item in manifest["trials"]} if manifest.get("comparison") else set()
    completed = {row["block"] for row in comparative if row["valid"]}
    quality_complete = not manifest.get("comparison") or (completed == expected and len(comparative) == len(expected))
    return {"success": quality_complete and all(row["status"] == "passed" for rows in groups.values() for row in rows),
            "plugin_root": manifest["plugin_root"], "evaluator_root": manifest.get("evaluator_root"),
            "runner": manifest["runner"], "settings": manifest.get("settings"), "judges": judges, "groups": summaries,
            "arms": {arm: {"runs": len(rows), "timed_out": sum(row["timed_out"] is True for row in rows),
                           "wrong_turns": wrong_turn_summary(rows), **rule_read_summary(rows)}
                     for arm, rows in sorted(arms.items())},
            "decision": decide([{**row, "arm": arm, "case": case} for (arm, case, _), rows in groups.items()
                                for row in rows]),
            "budget": budget(directory), "comparative_quality": comparative,
            "comparative_review": {"expected": len(expected), "completed": len(completed), "complete": quality_complete},
            "cancelled": manifest.get("cancelled"),
            "limits": "All scheduled attempts include failures and timeouts. One evaluator judges all arms. Runner time includes planning/coding/verification; external oracle/review time is separate. Plain-agent workflow is not applicable. Usage is runner-reported; phase counts classify commands only, not model tokens. Requested models/settings are pinned, backend identity is not attested. Repetitions are fresh workspaces, not retries. Small samples establish observations, not speedup. Reports use saved results; recheck edited candidates/reviews. Wrong turns are one model judge's labels; rule reads cover parsed tool calls only."}


def run_trial(directory: Path, plugin_root: Path, item: dict, runner: list[str], timeout: int) -> None:
    start = time.monotonic()
    trial = directory / item["id"]
    command = [sys.executable, str(ROOT / "tools/coding_trials.py"), "run", str(trial),
               "--plugin-root", str(plugin_root), "--case", item["case"], "--depth", item["depth"],
               "--timeout", str(timeout)]
    if flag := ARM_FLAGS.get(item.get("arm")):
        command.append(flag)
    # The fixed trial process owns the runner deadline and descendant cleanup.
    with (directory / (item["id"] + ".log")).open("w") as log:
        completed = subprocess.run([*command, "--runner", *runner], stdout=log, stderr=subprocess.STDOUT)
    trial.mkdir(exist_ok=True)
    (trial / "attempt.json").write_text(json.dumps({"returncode": completed.returncode,
        "seconds": round(time.monotonic() - start, 3)}) + "\n")


def retry_judgment(directory: Path, trial_id: str) -> None:
    """Keep a trial's failed judgment as wrong-turns.failed.json, once, so `judge` can judge it again."""
    record = directory / trial_id / "wrong-turns.json"
    kept = record.with_name("wrong-turns.failed.json")
    if not record.is_file():
        raise ValueError(f"{trial_id} has no judgment to retry")
    if read(record).get("wrong_turns") is not None:
        raise ValueError(f"{trial_id} already has a valid count")
    if kept.exists():
        raise ValueError(f"{trial_id}'s judgment was already retried once")
    record.rename(kept)


def refuse_other_judges(saved: list[tuple[str, dict]], wanted: dict) -> None:
    """Refuse when a saved judgment's judge differs from `wanted` in any field it names."""
    for trial_id, found in saved:
        if any(found[key] != value for key, value in wanted.items()):
            raise ValueError(f"{trial_id} was judged with model {found['model']}, effort {found['effort']}, prompt "
                             f"version {found['prompt_version']}, {found['batch_steps']} steps per call and CLI "
                             f"{found['cli_version']}; judge this matrix with that judge only")


def judge(directory: Path, model: str, effort: str, max_calls: int, batch_steps: int, executable: str,
          max_attempts: int | None = None, subscription_only: bool = False, claude_version: str | None = None,
          retry: str | None = None) -> dict:
    """Judge valid trials without wrong-turns.json in schedule order within max_calls model calls, after keeping the
    failed judgment of the trial `retry` names.

    Every judgment in a matrix comes from one judge: a model, effort, prompt version, batch size or CLI version
    other than the saved judgments' is refused before anything changes, and a CLI whose version changes during the
    run is refused before its next call.

    max_attempts also caps the matrix's whole budget, writer runs included. The first trial that would pass either
    limit stops the run, so later trials wait rather than jump ahead, and so does the first failed call, so a broken
    judge spends one call, not the whole allowance. A trial without logged steps is recorded unknown without a call.
    """
    manifest = load_matrix(directory)
    claude = (manifest.get("settings") or {}).get("host") == "claude"
    # One judge labels every run, so counts from different judges never meet in one report.
    wanted = {"model": model, "effort": effort, "prompt_version": PROMPT_VERSION, "batch_steps": batch_steps}
    saved = [(item["id"], found) for item in manifest["trials"]
             if (found := judge_identity(read(directory / item["id"] / "wrong-turns.json")))]
    refuse_other_judges(saved, wanted)
    # The CLI is asked its version once every saved judgment matches the rest, and each trial then requires it.
    executable = executable_path(executable)
    version = cli_version(executable, claude_version)
    refuse_other_judges(saved, {**wanted, "cli_version": version})
    if retry:
        retry_judgment(directory, retry)
    calls, judged, skipped, excluded, errors = 0, [], [], [], []
    for item in manifest["trials"]:
        trial = directory / item["id"]
        if (trial / "wrong-turns.json").exists() or not (trial / "trial.json").is_file():
            continue
        if reasons := exclusions(trial, claude):
            excluded.append({"id": item["id"], "exclusions": reasons})
            continue
        needed = planned_calls(trial, batch_steps)
        if skipped or calls + needed > max_calls or (
                max_attempts is not None and budget(directory)["total"] + needed > max_attempts):
            skipped.append(item["id"])
            continue
        result = judge_trial(trial, model, effort, batch_steps, executable, subscription_only, version.split()[0])
        calls += len(result["calls"])
        if result["error"] is None:
            judged.append(item["id"])
            continue
        errors.append({"id": item["id"], "error": result["error"]})
        if result["calls"]:
            break
    return {"judged": judged, "calls": calls, "skipped": skipped, "excluded": excluded, "errors": errors}


def run_scheduled(directory: Path, manifest: dict, item: dict) -> int | None:
    """Run one scheduled trial as the matrix pinned it; the attempt's exit code."""
    run_trial(directory, Path(manifest["roots"][item["arm"]]), item, manifest["runner"], manifest["timeout"])
    return read(directory / item["id"] / "attempt.json").get("returncode")


def stopping(trial: Path, claude: bool) -> dict | None:
    """A run that ended invalid, with why. A usage limit, a sign-in or a model the API refuses would stop every later
    writer the same way, and stopping costs nothing, since the rest wait for the next start."""
    reasons = exclusions(trial, claude) if trial.is_dir() else []
    return {"id": trial.name, "exclusions": reasons} if reasons else None


def start_in_order(directory: Path, manifest: dict, items: list[dict], max_attempts: int | None,
                   before=lambda item: None) -> tuple[dict, list[str], dict | None]:
    """Run items in schedule order, stopping at the first that would pass max_attempts or after one that ended
    invalid; the started items' exit codes, the items left waiting and the run it stopped after, if any."""
    claude = (manifest.get("settings") or {}).get("host") == "claude"
    started, skipped, stop = {}, [], None
    for item in items:
        if skipped or stop or (max_attempts is not None and budget(directory)["total"] + 1 > max_attempts):
            skipped.append(item["id"])
            continue
        before(item)
        started[item["id"]] = run_scheduled(directory, manifest, item)
        stop = stopping(directory / item["id"], claude)
    return started, skipped, stop


@contextmanager
def held(directory: Path):
    """Hold the matrix for one operation that starts writers or judge calls, so a second one refuses rather than race."""
    with (directory / "matrix.lock").open("a") as handle:
        try:
            if os.name == "posix":
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise ValueError(f"another operation is running on {directory}") from None
        try:
            yield
        finally:
            if os.name != "posix":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def live_runner(trial: Path) -> int | None:
    """The process group of a runner an interrupted attempt left running in the trial, if any.

    The runner records its group in runner.pid and removes it when it ends. Only POSIX can probe a group.
    """
    try:
        group = int((trial / "runner.pid").read_text())
        if os.name == "posix":
            os.killpg(group, 0)
            return group
    except (OSError, ValueError):
        pass
    return None


def pinned_claude(manifest: dict) -> tuple[str, bool, str | None]:
    """The Claude CLI, subscription rule and version a matrix pinned its writers to."""
    settings, runner = manifest.get("settings") or {}, manifest["runner"]
    return (runner[runner.index("--claude") + 1] if "--claude" in runner else "claude",
            bool(settings.get("subscription_only")), settings.get("claude_version"))


def ready_to_start(directory: Path, manifest: dict) -> None:
    """Refuse to start writers while an earlier runner still works in the matrix or the pinned Claude CLI would refuse."""
    for item in manifest["trials"]:
        for trial in (directory / item["id"], directory / f"{item['id']}.failed"):
            if (group := live_runner(trial)) is not None:
                raise ValueError(f"a runner in {trial.name} (process group {group}) is still running; stop it first")
    if (manifest.get("settings") or {}).get("host") == "claude" and (
            refused := claude_preflight(*pinned_claude(manifest))):
        raise ValueError(f"preflight: {refused}")


def rerun(directory: Path, trial_id: str | None = None, max_attempts: int | None = None) -> dict:
    """Run invalid trials once more, keeping each invalid attempt and its log beside it as `{id}.failed`.

    Without a trial ID, every started trial that is invalid and not yet rerun runs again, in schedule order, stopping
    at the first that would pass max_attempts or after a rerun that ended invalid; a named trial must be such a trial.
    """
    manifest = load_matrix(directory)
    claude = (manifest.get("settings") or {}).get("host") == "claude"
    selected = [item for item in manifest["trials"] if trial_id in (None, item["id"])]
    if trial_id is not None:
        trial = directory / trial_id
        if not selected or not trial.is_dir():
            raise ValueError(f"{trial_id} is not a scheduled trial with an attempt to rerun; start it with continue")
        if (directory / f"{trial_id}.failed").exists():
            raise ValueError(f"{trial_id} was already rerun once")
        if not exclusions(trial, claude):
            raise ValueError(f"{trial_id} is a valid run; only an invalid run may be rerun")
        if max_attempts is not None and budget(directory)["total"] + 1 > max_attempts:
            raise ValueError(f"a rerun would pass the {max_attempts}-attempt limit")
    selected = [item for item in selected if (directory / item["id"]).is_dir()
                and not (directory / f"{item['id']}.failed").exists() and exclusions(directory / item["id"], claude)]
    if selected:
        ready_to_start(directory, manifest)

    def keep_failed(item: dict) -> None:
        (directory / item["id"]).rename(directory / f"{item['id']}.failed")
        if (log := directory / f"{item['id']}.log").exists():
            log.rename(directory / f"{item['id']}.failed.log")
    reran, skipped, stop = start_in_order(directory, manifest, selected, max_attempts, keep_failed)
    return {"rerun": reran, "skipped": skipped, **({"stopped": stop} if stop else {})}


def continue_matrix(directory: Path, max_attempts: int | None = None) -> dict:
    """Start scheduled trials that never started, in schedule order, stopping at the first that would pass the limit
    or after one that ended invalid; the rest wait for the next continue."""
    manifest = load_matrix(directory)
    pending = [item for item in manifest["trials"] if not (directory / item["id"]).exists()
               and not (directory / f"{item['id']}.failed").exists()]
    if pending:
        ready_to_start(directory, manifest)
    started, skipped, stop = start_in_order(directory, manifest, pending, max_attempts)
    return {"started": started, "skipped": skipped, **({"stopped": stop} if stop else {})}


def claude_preflight(executable: str, subscription_only: bool, claude_version: str | None) -> str | None:
    """Why Claude writers must not start: another CLI version, or a sign-in that is not a claude.ai subscription."""
    if not subscription_only and claude_version is None:
        return None
    executable = executable_path(executable)
    try:
        version = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=30).stdout
        refused = version_problem(version, claude_version)
        return refused or (subscription_problem(executable, writer_environment("claude", os.environ)[0])[0]
                           if subscription_only else None)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"{executable} could not run: {exc}"


def interrupt(signum, frame) -> None:
    raise KeyboardInterrupt(f"signal {signum}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("run", "compare", "report", "blind", "apply-reviews", "audit", "judge",
                                              "rerun", "continue"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--plugin-root", type=Path, default=ROOT)
    parser.add_argument("--previous-root", type=Path, help="Optional third comparison arm; omit to compare the current checkout with plain")
    parser.add_argument("--direct", action="store_true", help="Add a Direct arm beside current lean and plain")
    parser.add_argument("--model")
    parser.add_argument("--effort", choices=EFFORT_CHOICES)
    parser.add_argument("--host", choices=("codex", "claude"), default="codex")
    parser.add_argument("--codex", default="codex")
    parser.add_argument("--claude", "--executable", dest="claude",
                        help="compare: the Claude CLI writers run, by default claude; judge: the CLI the judge runs, by "
                             "default the one the matrix pinned")
    parser.add_argument("--cases", nargs="+")
    parser.add_argument("--depths", nargs="+", choices=("lean", "standard", "deep"))
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--seed", type=int, default=0, help="Reproducible blinded candidate ordering")
    parser.add_argument("--max-calls", type=int, help="judge: model calls this run may make")
    parser.add_argument("--batch-steps", type=int, default=BATCH_STEPS, help="judge: steps labelled per call")
    parser.add_argument("--trial", help="rerun: only this scheduled trial")
    parser.add_argument("--retry", help="judge: keep this trial's failed judgment and judge it again, once")
    parser.add_argument("--max-attempts", type=int,
                        help="judge, rerun, continue: refuse work that would take the matrix past this many writer runs "
                             "and judge calls")
    parser.add_argument("--subscription-only", action="store_true",
                        help="compare, judge: run Claude only on a claude.ai subscription sign-in without credential "
                             "settings, and stop writers whose API key source is not none; judge also follows a "
                             "matrix that pinned it")
    parser.add_argument("--claude-version", help="compare, judge: run only this Claude Code version; judge defaults to "
                                                 "the matrix's")
    parser.add_argument("--runner", nargs=argparse.REMAINDER)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    directory, root = args.directory.resolve(), args.plugin_root.resolve()
    if args.operation in {"run", "compare"}:
        comparison = args.operation == "compare"
        if min(args.jobs, args.repeats, args.timeout) < 1:
            parser.error("jobs, repeats and timeout must be positive")
        if comparison:
            if not args.model or not args.effort or args.jobs != 1 or args.runner:
                parser.error("compare requires --model, --effort, serial --jobs 1 and the pinned built-in runner")
            try:
                require_effort(args.host, args.effort)
            except ValueError as exc:
                parser.error(str(exc))
            if (args.subscription_only or args.claude_version) and args.host != "claude":
                parser.error("--subscription-only and --claude-version apply to Claude writers")
            claude = executable_path(args.claude or "claude")
            if refused := claude_preflight(claude, args.subscription_only, args.claude_version):
                parser.error(f"preflight: {refused}")
            runner = [sys.executable, str(ROOT / "tools/coding_trial_runner.py"), "--model", args.model,
                      "--effort", args.effort, "--host", args.host, "--codex", args.codex, "--claude", claude,
                      *(["--subscription-only"] if args.subscription_only else []),
                      *(["--claude-version", args.claude_version] if args.claude_version else [])]
        elif not args.runner:
            parser.error("run requires --runner")
        else:
            runner = args.runner
        cases = read(ROOT / "examples/evals/coding/cases.json")
        if args.direct and (not comparison or (args.depths or ["lean"]) != ["lean"]):
            parser.error("--direct compares Direct with current lean and plain: use compare with lean depth")
        selected = args.cases or (DIRECT_CASES if args.direct else ["godfile", "import-preview"] if comparison
                                  else ["summary", "cleanup", "resume"])
        depths = args.depths or (["lean"] if args.direct else ["standard"] if comparison else ["lean", "standard", "deep"])
        if set(selected) - cases.keys() or len(set(selected)) != len(selected) or len(set(depths)) != len(depths):
            parser.error("cases must exist in the fixed evaluator; cases and depths must not repeat")
        if comparison and "resume" in selected:
            parser.error("The resume case's persisted checkpoint has no comparable plain-agent arm")
        roots = {"current": root, "plain": root, **({"direct": root} if args.direct else {})}
        if args.previous_root:
            roots["previous"] = args.previous_root.resolve()
        if any(not (path / "scripts/zagrosi_skills.py").is_file() for path in set(roots.values())):
            parser.error("plugin roots must contain scripts/zagrosi_skills.py")
        directory.mkdir(parents=True, exist_ok=False)
        items = schedule(selected, depths, args.repeats, comparison, previous=bool(args.previous_root), direct=args.direct)
        with held(directory):
            (directory / "matrix.json").write_text(json.dumps({"plugin_root": str(root), "evaluator_root": str(ROOT),
                "roots": {arm: str(path) for arm, path in roots.items()}, "runner": runner,
                "comparison": comparison, "seed": args.seed, "cases": cases,
                "settings": {"host": args.host, "model": args.model, "effort": args.effort, "jobs": args.jobs,
                             **({"subscription_only": True} if args.subscription_only else {}),
                             **({"claude_version": args.claude_version} if args.claude_version else {})},
                "timeout": args.timeout, "trials": items}, indent=2) + "\n")
            if comparison:
                # One writer at a time, so a writer that ended invalid stops the schedule before the next starts.
                try:
                    stop = continue_matrix(directory).get("stopped")
                except (OSError, ValueError) as exc:
                    parser.error(f"{exc}; matrix.json is written, and `continue` starts the trials not yet started")
                if stop:
                    print(f"compare stopped after {stop['id']} ended invalid: {'; '.join(stop['exclusions'])}; "
                          "`continue` starts the rest", file=sys.stderr)
            else:
                with ThreadPoolExecutor(max_workers=args.jobs) as executor:
                    list(executor.map(lambda item: run_trial(directory, roots[item["arm"]], item, runner, args.timeout),
                                      items))
    elif args.operation in {"audit", "judge", "rerun", "continue"}:
        if args.operation == "judge" and (not args.model or not args.effort or args.max_calls is None
                                          or min(args.max_calls, args.batch_steps) < 1):
            parser.error("judge requires --model, --effort and positive --max-calls and --batch-steps")
        if args.max_attempts is not None and args.max_attempts < 1:
            parser.error("--max-attempts must be positive")
        if args.operation == "judge":
            # A stopped judge still kills its running call, so no call outlives the record of it.
            signal.signal(signal.SIGTERM, interrupt)
        try:
            if args.operation == "audit":
                trials = [item["id"] for item in load_matrix(directory)["trials"]
                          if (directory / item["id"] / "trial.json").is_file()]
                for trial in trials:
                    audit_trial(directory / trial)
                outcome, code = {"audited": trials}, 0
            elif args.operation == "judge":
                require_effort("claude", args.effort)
                # The judge runs on the CLI, sign-in rule and version the writers were pinned to unless told otherwise.
                executable, subscription_only, claude_version = pinned_claude(load_matrix(directory))
                with held(directory):
                    outcome = judge(directory, args.model, args.effort, args.max_calls, args.batch_steps,
                                    args.claude or executable, args.max_attempts,
                                    args.subscription_only or subscription_only, args.claude_version or claude_version,
                                    args.retry)
                code = 1 if outcome["errors"] else 0
            else:
                with held(directory):
                    outcome = (rerun(directory, args.trial, args.max_attempts) if args.operation == "rerun"
                               else continue_matrix(directory, args.max_attempts))
                # 3 tells a script that writers stopped after an invalid run, before its next command spends more.
                code = 3 if "stopped" in outcome else 0
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        print(json.dumps(outcome))
        return code
    elif args.operation == "blind":
        print(json.dumps(packets(directory), indent=2))
        return 0
    elif args.operation == "apply-reviews":
        reviews(directory, apply=True)
        manifest = read(directory / "matrix.json")
        for item in manifest["trials"]:
            trial = directory / item["id"]
            subprocess.run([sys.executable, str(ROOT / "tools/coding_trials.py"), "check", str(trial),
                            "--review", str(trial / "review.json")], stdout=subprocess.DEVNULL, check=False)
    result = report(directory)
    (directory / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
