"""The debug record: a captured reproduction, falsifiable hypotheses, append-only evidence and fix gates."""
from __future__ import annotations

import json
from pathlib import Path
import shlex
import sys

import pytest

from forge_test_helpers import ROOT, declare_test_command
from runtime_support import load_runtime
from test_compact_plan import SECTION, make_plan
from test_state_first import PLAN, write_workspace

# The reproduction fails until a fix creates `fixed` in the target.
FAIL = [sys.executable, "-c", "import pathlib, sys; print('total 0'); sys.exit(0 if pathlib.Path('fixed').exists() else 3)"]
PASS = [sys.executable, "-c", "pass"]
MISSING = ["forge-no-such-command"]


class Debug:
    """Runs `debug-record` in process against one planning directory inside a scratch target."""

    def __init__(self, target: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.forge = load_runtime(ROOT / "scripts/zagrosi_skills.py")
        self.target = target
        self.planning = target / ".planning"
        self.record = self.planning / "implementation" / "debug.json"
        self.capsys = capsys

    def run(self, *command: str) -> tuple[int, dict]:
        code = self.forge.entrypoint.main(list(command))
        return code, json.loads(self.capsys.readouterr().out)

    def __call__(self, *args: str, argv: list[str] | None = None) -> tuple[int, dict]:
        command = ["debug-record", "--planning-dir", str(self.planning), "--target-dir", str(self.target), *args]
        return self.run(*command, *(["--", *argv] if argv else []))

    def status(self) -> dict:
        code, result = self.run("status", "--path", str(self.planning))
        assert code == 0 and result["success"], result
        return result


@pytest.fixture
def debug(tmp_path, capsys) -> Debug:
    return Debug(tmp_path, capsys)


def ok(debug: Debug, *args: str, argv: list[str] | None = None) -> dict:
    code, result = debug(*args, argv=argv)
    assert code == 0 and result["success"], result
    return result


def refused(debug: Debug, *args: str, argv: list[str] | None = None) -> str:
    before = debug.record.read_bytes() if debug.record.exists() else None
    code, result = debug(*args, argv=argv)
    assert code == 1 and not result["success"], result
    assert (debug.record.read_bytes() if debug.record.exists() else None) == before, "a refusal writes nothing"
    return result["error"]


def investigated(debug) -> None:
    ok(debug, "--symptom", "Checkout total is 0 with a coupon", argv=FAIL)
    ok(debug, "--hypothesis", "The coupon applies twice", "--falsifier", "One coupon line still totals 0")
    ok(debug, "--evidence", "Discount logged once per line", "--about", "H1", "--verdict", "supports")


def test_symptom_needs_a_captured_failing_reproduction(debug):
    assert "fails" in refused(debug, "--symptom", "Checkout total is 0 with a coupon", argv=PASS)
    assert "Could not start" in refused(debug, "--symptom", "Checkout total is 0 with a coupon", argv=MISSING)
    assert not debug.record.exists()
    assert "command" in refused(debug, "--symptom", "Checkout total is 0 with a coupon")
    result = ok(debug, "--symptom", "Checkout total is 0 with a coupon", argv=FAIL)
    entry = result["entry"]
    assert entry["id"] == "S1" and entry["run"]["exit_code"] == 3 and entry["run"]["outcome"] == "failed"
    assert "total 0" in entry["run"]["stdout_tail"]
    assert result["debug"]["state"] == "investigating" and "hypothes" in result["debug"]["next_action"]
    assert result["record_path"] == str(debug.record)


def test_hypotheses_need_falsifiers_and_follow_evidence(debug):
    ok(debug, "--symptom", "Checkout total is 0 with a coupon", argv=FAIL)
    assert "--falsifier" in refused(debug, "--hypothesis", "The coupon applies twice")
    ok(debug, "--hypothesis", "The coupon applies twice", "--falsifier", "One coupon line still totals 0")
    ok(debug, "--hypothesis", "Rounding drops cents", "--falsifier", "Totals without fractions also fail")
    ok(debug, "--hypothesis", "Stale price cache", "--falsifier", "A cold cache still totals 0", "--rank", "1")
    view = ok(debug, "--evidence", "Logged prices at the cart boundary", argv=PASS)["debug"]
    assert view["evidence"][0]["run"] == {"command": PASS, "exit_code": 0, "outcome": "passed"}
    assert [(item["id"], item["rank"]) for item in view["hypotheses"]] == [("H1", 1), ("H3", 1), ("H2", 2)]
    assert "H1" in view["next_action"]
    assert "--about" in refused(debug, "--evidence", "Saw it", "--verdict", "refutes")
    assert "--verdict" in refused(debug, "--evidence", "Saw it", "--about", "H1")
    assert "H9" in refused(debug, "--evidence", "Saw it", "--about", "H9", "--verdict", "refutes")
    assert "--hypothesis" in refused(debug, "--evidence", "Saw it", "--falsifier", "Anything")
    ok(debug, "--evidence", "One coupon line totals 0 too", "--about", "H1", "--verdict", "refutes")
    ok(debug, "--evidence", "Warm cache returns the old price", "--about", "H3", "--verdict", "supports")
    ok(debug, "--evidence", "Rebuilt cache, still old price", "--about", "H3", "--verdict", "refutes")
    view = ok(debug, "--evidence", "Fractions round correctly elsewhere", "--about", "H2", "--verdict", "supports")["debug"]
    assert {item["id"]: item["status"] for item in view["hypotheses"]} == {"H1": "refuted", "H2": "supported", "H3": "refuted"}
    assert "--cause" in view["next_action"]


def test_record_is_append_only_and_its_symptom_immutable(debug):
    assert "corrected --symptom" in ok(debug, "--symptom", "Checkout fails", argv=FAIL)["debug"]["next_action"]
    investigated(debug)
    assert "--route user" in refused(debug, "--symptom", "A different symptom", argv=FAIL)
    saved = json.loads(debug.record.read_text())
    entries = saved["entries"]
    assert [entry["id"] for entry in entries] == ["S1", "S2", "H1", "E1"] and saved["head"] == entries[-1]["digest"]
    for tampered, error in (([dict(entries[0], text="Checkout total is wrong"), *entries[1:]], "entry S1 changed"),
                            ([*entries[:2], entries[3]], "before E1"), (entries[:-1], "latest")):
        debug.record.write_text(json.dumps({**saved, "entries": tampered}))
        assert error in refused(debug, "--hypothesis", "Tax added twice", "--falsifier", "Tax-free carts fail too")


def test_only_the_user_redefines_an_investigated_symptom(debug):
    investigated(debug)
    ok(debug, "--escalation", "A stronger model reviewed the record", "--route", "model")
    assert "--route user" in refused(debug, "--symptom", "Coupons fail only for guests", argv=FAIL)
    view = ok(debug, "--escalation", "The user narrowed the bug to guest carts", "--route", "user")["debug"]
    assert view["state"] == "awaiting_user" and "--symptom" in view["next_action"]
    view = ok(debug, "--symptom", "Coupons fail only for guests", argv=FAIL)["debug"]
    assert view["cases"] == 2 and view["symptom"]["id"] == "S2" and view["hypotheses"] == []


def test_fixes_need_a_cause_and_stop_after_three_failures(debug):
    investigated(debug)
    assert "--cause" in refused(debug, "--fix", "Apply the coupon once", argv=PASS)
    assert "E9" in refused(debug, "--cause", "The coupon applies per line", "--cites", "E9")
    assert "H1" in refused(debug, "--cause", "The coupon applies per line", "--cites", "H1")
    assert "--cites" in refused(debug, "--cause", "The coupon applies per line")
    assert "--applies-when" in refused(debug, "--lesson", "Test coupons per line")
    ok(debug, "--cause", "The coupon applies once per cart line", "--cites", "E1")
    assert "Could not start" in refused(debug, "--fix", "Apply the coupon once", argv=MISSING)
    assert "either" in refused(debug, "--fix", "Apply the coupon once")
    assert "either" in refused(debug, "--fix", "Apply the coupon once", "--failed", argv=FAIL)
    view = ok(debug, "--fix", "Apply the coupon once per cart", argv=FAIL)["debug"]
    assert view["state"] == "fixing" and view["failed_fixes"] == 1 and "1 of 3" in view["next_action"]
    ok(debug, "--fix", "Move the coupon to the total; broke tax tests", "--failed")
    view = ok(debug, "--fix", "Apply the coupon after tax", argv=FAIL)["debug"]
    assert view["state"] == "escalate" and "--escalation" in view["next_action"]
    # Refused before its check runs, so a blocked fix never spends a capture.
    marker = [sys.executable, "-c", "open('ran', 'w').close()"]
    assert "escalat" in refused(debug, "--fix", "Clamp the total at zero", argv=marker)
    assert not (debug.target / "ran").exists()
    assert "--route" in refused(debug, "--escalation", "Ask a stronger model")
    view = ok(debug, "--escalation", "A fresh model reviewed the record", "--route", "model")["debug"]
    assert view["state"] == "fixing" and view["failed_fixes"] == 0
    # A passing check is not enough while the case's own reproduction still fails.
    fix = ok(debug, "--fix", "Clamp the total at zero", argv=PASS)["debug"]["fixes"][-1]
    assert fix["outcome"] == "failed" and fix["run"]["outcome"] == "passed" and fix["reproduction"]["exit_code"] == 3
    (debug.target / "fixed").touch()
    view = ok(debug, "--fix", "Deduplicate coupon lines at the source", argv=PASS)["debug"]
    assert view["state"] == "resolved" and view["fixes"][-1]["reproduction"]["outcome"] == "passed"
    assert "resolved" in refused(debug, "--hypothesis", "Tax added twice", "--falsifier", "Tax-free carts fail too")
    assert "resolved" in refused(debug, "--evidence", "Late observation")
    assert "--lesson" in view["next_action"]
    view = ok(debug, "--lesson", "Test discounts with repeated lines", "--applies-when", "Changing cart discounts")["debug"]
    assert view["lessons"] == [{"id": "L1", "text": "Test discounts with repeated lines",
                                "applies_when": "Changing cart discounts"}]
    # A fix that later breaks a wider check reopens the case and counts toward escalation.
    view = ok(debug, "--fix", "Deduplication broke the tax suite", "--failed")["debug"]
    assert view["state"] == "fixing" and view["failed_fixes"] == 2
    assert ok(debug, "--fix", "Deduplicate before tax", argv=PASS)["debug"]["state"] == "resolved"
    view = ok(debug, "--symptom", "Refund total is negative", argv=[sys.executable, "-c", "raise SystemExit(4)"])["debug"]
    assert view["cases"] == 2 and view["symptom"]["id"] == "S2" and view["hypotheses"] == [] and view["cause"] is None


def test_lessons_need_a_cause_and_flags_their_kind(debug):
    assert "symptom first" in refused(debug, "--hypothesis", "Tax twice", "--falsifier", "Tax-free fails")
    assert not debug.record.exists()
    ok(debug, "--symptom", "Checkout total is 0 with a coupon", argv=FAIL)
    assert "--cause" in refused(debug, "--lesson", "Test coupons", "--applies-when", "Changing carts")
    assert "--escalation" in refused(debug, "--hypothesis", "Tax twice", "--falsifier", "Tax-free fails", "--route", "user")
    assert "--hypothesis" in refused(debug, "--evidence", "Saw it", "--rank", "0")
    assert "blank" in refused(debug, "--hypothesis", "  ", "--falsifier", "Tax-free fails")


def test_rules_are_checked_again_under_the_lock(debug, monkeypatch):
    investigated(debug)
    ok(debug, "--cause", "The coupon applies once per cart line", "--cites", "E1")
    ok(debug, "--fix", "First attempt", "--failed")
    ok(debug, "--fix", "Second attempt", "--failed")
    capture = debug.forge.debugging._capture

    def racing(command, target, timeout):
        # Another session records the third failure while this check runs.
        monkeypatch.setattr(debug.forge.debugging, "_capture", capture)
        ok(debug, "--fix", "Third attempt from another session", "--failed")
        return capture(command, target, timeout)

    monkeypatch.setattr(debug.forge.debugging, "_capture", racing)
    code, result = debug("--fix", "Fourth attempt", argv=PASS)
    assert code == 1 and "escalat" in result["error"]
    assert sum(entry["kind"] == "fix" for entry in json.loads(debug.record.read_text())["entries"]) == 3


def test_debug_record_is_cataloged_with_parsable_examples(debug):
    row = next(row for row in debug.forge.policy.COMMAND_CATALOG if row["name"] == "debug-record")
    parser = debug.forge.cli.build_parser()
    assert row["summary"] and row["examples"]
    for example in row["examples"]:
        assert parser.parse_args(shlex.split(example)[2:]).handler == ("debugging", "debug_record"), example


def test_status_resumes_the_case_and_survives_a_damaged_record(debug):
    assert "debug" not in debug.status()
    investigated(debug)
    view = debug.status()
    assert view["debug"]["state"] == "investigating" and view["debug"]["symptom"]["id"] == "S1"
    assert view["next_action"] == view["debug"]["next_action"]
    ok(debug, "--cause", "The coupon applies once per cart line", "--cites", "E1")
    view = debug.status()  # Without a plan, the case leads in every state.
    assert view["debug"]["state"] == "fixing" and view["next_action"] == view["debug"]["next_action"]
    saved = json.loads(debug.record.read_text())
    debug.record.write_text(json.dumps({**saved, "entries": [dict(saved["entries"][0], text="Edited"), *saved["entries"][1:]]}))
    view = debug.status()
    assert view["debug"]["state"] == "damaged" and "S1" in view["debug"]["error"]
    assert view["next_action"] == view["debug"]["next_action"] and str(debug.record) in view["next_action"]


def test_a_rehashed_malformed_entry_is_refused_without_a_crash(debug):
    investigated(debug)
    saved = json.loads(debug.record.read_text())
    last = {key: value for key, value in saved["entries"][-1].items() if key not in {"verdict", "digest"}}
    last["digest"] = debug.forge.mutable_inputs.digest(last)
    debug.record.write_text(json.dumps({**saved, "entries": [*saved["entries"][:-1], last], "head": last["digest"]}))
    assert "E1 changed" in refused(debug, "--hypothesis", "Tax added twice", "--falsifier", "Tax-free carts fail too")
    assert debug.status()["debug"]["state"] == "damaged"


def test_a_plan_leads_unless_the_case_needs_attention(debug):
    make_plan(debug.planning)
    plan_action = debug.status()["next_action"]
    investigated(debug)
    view = debug.status()
    assert view["next_action"] == view["debug"]["next_action"] != plan_action
    ok(debug, "--cause", "The coupon applies once per cart line", "--cites", "E1")
    assert debug.status()["next_action"] == plan_action
    for attempt in ("First", "Second", "Third"):
        ok(debug, "--fix", f"{attempt} attempt", "--failed")
    view = debug.status()
    assert view["debug"]["state"] == "escalate" and view["next_action"] == view["debug"]["next_action"]
    ok(debug, "--escalation", "Asked the user, who dropped the bug", "--route", "user")
    view = debug.status()
    assert view["debug"]["state"] == "awaiting_user" and view["next_action"] == plan_action
    debug.record.write_text("{")
    view = debug.status()
    assert view["debug"]["state"] == "damaged" and view["next_action"] == plan_action


def test_state_first_status_shows_the_case(debug):
    write_workspace(debug.target)
    (debug.planning / "plan.md").write_text(PLAN)
    code, result = debug.run("plan-setup", "--file", str(debug.planning / "spec.md"), "--target-dir",
                             str(debug.target), "--state-first")
    assert code == 0, result
    investigated(debug)
    view = debug.status()
    assert view["debug"]["state"] == "investigating" and view["next_action"] == view["debug"]["next_action"]


def test_debug_entries_keep_receipts_current(debug):
    make_plan(debug.planning)
    declare_test_command(debug.planning, *PASS)
    receipts = []
    for scope in (["--section", SECTION], []):
        code, result = debug.run("implement-verify", "--planning-dir", str(debug.planning), "--target-dir",
                                 str(debug.target), *scope, "--", *PASS)
        assert code == 0 and result["success"], result
        receipts.append(json.loads(Path(result["receipt_path"]).read_text()))
    investigated(debug)
    assert debug.forge.verification.receipt_error(receipts[0], debug.planning, debug.target, SECTION) is None
    assert debug.forge.verification.integration_report(debug.planning, debug.target)["success"]
