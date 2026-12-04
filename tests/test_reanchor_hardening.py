"""Re-anchor gaps 0.8.14 left: the Finish review reads each pair, statements check re-anchor times, a base reads with
its own attributes in a fixed number of Git processes, and a missing superseded receipt is named."""
from __future__ import annotations

import json
import re
import subprocess

import pytest

from attestation_support import PLAN, STATEMENT, commit, finish, finished_repository, git, run
from test_compact_plan import SECTION, forge
from test_compatibility_reanchor import (FINDING, add_check, commit_at, declare, declared, history_repository,
                                         reanchor, repository, strip_events)
from test_compatibility_workflows import setup, verify, workspace, write_checks
from test_contract_amendments import REASON, amend, edit_contract, saved_pair, started
import test_reanchor_disclosure as disclosure

LATER = "Review: a second pass narrowed what normalize may change."


def test_finish_review_lists_changes_only_the_pair_keeps(forge, tmp_path, capsys):
    planning, target = started(forge, capsys, tmp_path)
    edit_contract(planning)
    assert amend(forge, capsys, planning, "--reason", REASON)[0] == 0
    add_check(planning, target)
    assert reanchor(forge, capsys, planning)[0] == 0
    [entry] = saved_pair(forge, planning)["reanchors"]
    [step] = entry["amendments"]
    review = forge.actions.whole_change_review(planning)
    assert [item["finding"] for item in review["amendments"]] == [REASON]  # Each saved change once.
    assert [item["finding"] for item in review["reanchors"]] == [FINDING]
    # Progress restored from an older copy lost both events; the pair still keeps each change, its finding and time.
    strip_events(planning, "amended")
    strip_events(planning, "reanchored")
    review = forge.actions.whole_change_review(planning)
    assert review.get("amendments") == [{"section": SECTION, "finding": REASON, "timestamp": step["amended_at"]}]
    assert review.get("reanchors") == [{"section": SECTION, "finding": FINDING, "timestamp": entry["reanchored_at"]}]
    # A pair status refuses lists nothing here; status names it.
    forge.compatibility.receipt_path(planning, SECTION).write_text("{")
    review = forge.actions.whole_change_review(planning)
    assert "amendments" not in review and "reanchors" not in review, review


def test_finish_review_lists_each_lost_amendment_once(forge, tmp_path, capsys):
    planning, _ = started(forge, capsys, tmp_path)
    edit_contract(planning)
    assert amend(forge, capsys, planning, "--reason", REASON)[0] == 0
    edit_contract(planning, "After review, modify `normalize", "After a second review, modify `normalize")
    assert amend(forge, capsys, planning, "--reason", LATER)[0] == 0
    first, second = saved_pair(forge, planning)["amendments"]
    kept = [{"section": SECTION, "finding": REASON, "timestamp": first["amended_at"]},
            {"section": SECTION, "finding": LATER, "timestamp": second["amended_at"]}]
    path = planning / "implementation/nicodeen-progress.json"
    saved = json.loads(path.read_text())
    # Progress kept the later amendment's event but lost the earlier one's: each is listed once.
    events = [event for event in saved["events"] if (event["stage"], event.get("reason")) != ("amended", REASON)]
    path.write_text(json.dumps({**saved, "events": events}))
    review = forge.actions.whole_change_review(planning)
    assert sorted(item["finding"] for item in review["amendments"]) == sorted([REASON, LATER]), review
    assert kept[0] in review["amendments"]
    # Progress lost the events of the pair's own amendments, and a hand edit added one that names no step.
    hand = {"timestamp": second["amended_at"], "section": SECTION, "stage": "amended", "command": None,
            "result": None, "notes": None, "reason": "A hand edit", "compatibility": {}}
    events = [event for event in saved["events"] if event["stage"] != "amended"]
    path.write_text(json.dumps({**saved, "events": [*events, hand]}))
    review = forge.actions.whole_change_review(planning)
    assert review["amendments"] == [{**kept[1], "finding": "A hand edit"}, *kept], review


def test_hand_edited_event_fields_are_never_keys(forge, tmp_path, capsys):
    planning, target = started(forge, capsys, tmp_path)
    add_check(planning, target)
    assert reanchor(forge, capsys, planning)[0] == 0
    [entry] = saved_pair(forge, planning)["reanchors"]
    path = planning / "implementation/nicodeen-progress.json"
    saved = json.loads(path.read_text())
    [event] = [event for event in saved["events"] if event["stage"] == "reanchored"]
    event["compatibility"]["superseded"] = [entry["superseded"]]
    saved["events"].append({**event, "section": [SECTION], "compatibility": {"superseded": {}}})
    path.write_text(json.dumps(saved))
    review = forge.actions.whole_change_review(planning)
    assert {"section": SECTION, "finding": FINDING, "timestamp": entry["reanchored_at"]} in review["reanchors"]
    # Neither edited event names the pair's re-anchor, so an amendment run saves its event again.
    code, payload = amend(forge, capsys, planning)
    assert code == 0 and "saved it again" in payload["note"], payload


def test_v2_reanchor_times_are_calendar_checked(forge, tmp_path):
    repo = finished_repository(forge, tmp_path / "repo")
    code, built = run(forge, "attest-build", "--planning-dir", str(repo / PLAN), "--target-dir", str(repo))
    assert code == 0, built
    statement = json.loads((repo / STATEMENT).read_text())
    item = {"reason": FINDING, "reanchored_at": "2026-02-28T00:00:00+00:00", "base": None, "source_added": [],
            "source_dropped": [], "checks_added": [], "checks_dropped": [], "other_changes": []}
    statement["predicate"]["sections"][SECTION]["reanchors"] = [item]
    assert forge.attestation.statement_errors(statement) == []
    item["reanchored_at"] = "2026-02-30T00:00:00+00:00"  # The pattern admits it; the calendar does not.
    [error] = forge.attestation.statement_errors(statement)
    assert error.startswith(f"invalid-time: /sections/{SECTION}/reanchors/0/reanchored_at: "), error
    # v1 leaves section fields open, so whatever a v1 statement keeps there stays unread.
    statement["predicateType"] = forge.attestation.PREDICATE_V1
    for crafted in ([{}], "soon", [{"reanchored_at": 7}]):
        statement["predicate"]["sections"][SECTION]["reanchors"] = crafted
        assert forge.attestation.statement_errors(statement) == [], crafted


def test_a_missing_superseded_receipt_is_named(forge, tmp_path):
    repo = disclosure.repository(tmp_path)
    commit(repo, "compatibility")
    disclosure.activate(forge, repo)
    disclosure.declare(repo, ["tests/callers.py", "tests/more_callers.py"])
    disclosure.reanchor(forge, repo, disclosure.FINDING)
    disclosure.recapture(forge, repo)
    disclosure.record(forge, repo)
    finish(forge, repo)
    commit(repo, "implementation")
    folder = repo / PLAN / "implementation/verification"
    [entry] = json.loads((folder / f"{SECTION}-compatibility.json").read_text())["reanchors"]
    (folder / f"history/{SECTION}-compatibility/{entry['superseded']}.json").unlink()
    commit(repo, "history lost a superseded receipt")
    named = "the receipt that re-anchor 1 superseded is missing from "
    with pytest.raises(forge.attestation_records.EvidenceError, match=re.escape(named) + ".*" + entry["superseded"]):
        forge.attestation_records.collect(repo / PLAN, repo)
    for command in ("attest-build", "review-packet"):
        code, result = run(forge, command, "--planning-dir", str(repo / PLAN), "--target-dir", str(repo))
        assert code == 1 and named in result["error"], (command, result)


def test_base_reads_attributes_from_the_base(forge, tmp_path, capsys):
    planning, target = workspace(tmp_path)
    write_checks(target)
    # Bytes, not text: Windows would write CRLF endings, which an eol=crlf checkout leaves as they are.
    (target / "src/labels.py").write_bytes(b"def normalize(value):\n    return value\n")
    (target / "src/extra.py").write_bytes(b"def extra(value):\n    return value\n")
    repository(target)
    base = commit_at(target, "2000-01-01T00:00:00+00:00", "base")
    assert setup(forge, capsys, planning, target)[0] == 0
    assert verify(forge, capsys, planning, target, "baseline")[0] == 0
    protected = forge.mutable_inputs.regular_tree_observations(target, ["src/extra.py"])[0]
    # After activation the work tree asks for CRLF endings, which neither the base nor activation's files have.
    (target / ".gitattributes").write_text("*.py text eol=crlf\n")
    declare(planning, {**declared(planning), "source_paths": ["src/labels.py", "src/extra.py"]})
    code, payload = reanchor(forge, capsys, planning, "--base", base)
    assert code == 0, payload
    assert saved_pair(forge, planning)["origin"]["source"]["src/extra.py"] == protected["src/extra.py"]


def test_base_reading_leaves_the_repository_alone(forge, tmp_path, capsys):
    planning, target = workspace(tmp_path)
    write_checks(target)
    base = history_repository(target)["base"]
    git(target, "config", "core.splitIndex", "true")
    git(target, "update-index", "--split-index")
    assert setup(forge, capsys, planning, target)[0] == 0
    assert verify(forge, capsys, planning, target, "baseline")[0] == 0
    shared = sorted(path.name for path in (target / ".git").glob("sharedindex.*"))
    declare(planning, {**declared(planning), "source_paths": ["src/labels.py", "src/extra.py"]})
    code, payload = reanchor(forge, capsys, planning, "--base", base)
    assert code == 0, payload
    # The temporary index never splits, so no shared index file is left in the repository.
    assert shared and sorted(path.name for path in (target / ".git").glob("sharedindex.*")) == shared


def test_an_old_git_is_named(forge, tmp_path, capsys, monkeypatch):
    planning, target = workspace(tmp_path)
    write_checks(target)
    base = history_repository(target)["base"]
    assert setup(forge, capsys, planning, target)[0] == 0
    assert verify(forge, capsys, planning, target, "baseline")[0] == 0
    original, asked = declared(planning), []
    real = subprocess.run

    def old_git(args, *rest, **kwargs):
        if isinstance(args, list) and (option := next((arg for arg in args if arg.startswith("--attr-source=")), None)):
            asked.append(args)
            # Git before 2.41 names an option it does not know, prints its usage and exits 129.
            return subprocess.CompletedProcess(args, 129, b"", f"unknown option: {option}\nusage: git\n".encode())
        return real(args, *rest, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(subprocess, "run", old_git)
        declare(planning, {**original, "source_paths": ["src/labels.py", "src/extra.py"]})
        code, payload = reanchor(forge, capsys, planning, "--base", base)
        assert (code, payload.get("error_code")) == (1, "reanchor-refused"), payload
        assert payload["error"] == ("--base needs Git 2.41 or later, whose --attr-source reads attributes from the base "
                                    "commit; this Git does not know the option."), payload
        # Only --base reads attributes from a commit, so a re-anchor that keeps its source paths never needs it.
        declare(planning, original)
        add_check(planning, target)
        code, payload = reanchor(forge, capsys, planning)
    assert code == 0, payload
    assert len(asked) == 1, asked


def test_git_names_the_command_and_takes_the_callers_variables(forge, tmp_path):
    repository(tmp_path)
    with pytest.raises(forge.attestation_records.EvidenceError, match="^git rev-parse failed: "):
        forge.attestation._git(tmp_path, "-c", "core.splitIndex=false", "rev-parse", "--verify", "HEAD")
    # The caller's variables reach Git, even one _run_git sets itself.
    variables = {"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "nicodeen.probe",
                 "GIT_CONFIG_VALUE_0": "seen"}
    assert forge.attestation._git(tmp_path, "config", "--get", "nicodeen.probe", environment=variables) == b"seen\n"


def test_base_reading_starts_a_fixed_number_of_git_processes(forge, tmp_path, capsys, monkeypatch):
    planning, target = workspace(tmp_path)
    write_checks(target)
    parts = target / "src/parts"
    parts.mkdir()
    for number in range(40):
        (parts / f"part_{number}.py").write_text(f"PART = {number}\n")
    repository(target)
    base = commit_at(target, "2000-01-01T00:00:00+00:00", "base")
    assert setup(forge, capsys, planning, target)[0] == 0
    assert verify(forge, capsys, planning, target, "baseline")[0] == 0
    origin = saved_pair(forge, planning)["origin"]
    folder = forge.mutable_inputs.regular_tree_observations(target, ["src"])[0]
    declare(planning, {**declared(planning), "source_paths": ["src"]})
    started_git, real = [], subprocess.run

    def counted(args, *rest, **kwargs):
        if isinstance(args, list) and args[:1] == ["git"]:
            started_git.append(args)
        return real(args, *rest, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(subprocess, "run", counted)
        code, payload = reanchor(forge, capsys, planning, "--base", base)
    assert code == 0, payload
    assert saved_pair(forge, planning)["origin"] == {"source": folder, "captured_at": origin["captured_at"]}
    assert not [args for args in started_git if "cat-file" in args and "--filters" in args], started_git
    assert len(started_git) < 40, started_git  # Not one process per file under src.
