"""Plan admission needs every example ruling bound: a journey, a clarification and a decision row."""
import json
import sys

import pytest

from forge_test_helpers import ROOT
from runtime_support import load_runtime
from test_compact_plan import SECTION, make_plan
from test_example_rounds import DECISION_HEADER, FULL, pool
from test_verification_receipts import invoke, record_args, verify_args

TEST = {"check": "test_{slug}", "argv": [sys.executable, "-c", "import sys; print(sys.argv[1])", "{check}"]}
REJECTED = {**FULL, **{key: {"verdict": "reject"} for key in ("EX-01", "EX-02", "EX-03")}}


@pytest.fixture
def workspace(tmp_path):
    target = tmp_path / "repo"
    target.mkdir()
    return load_runtime(ROOT / "scripts/zagrosi_skills.py"), make_plan(tmp_path / "plan"), target


def examples(workspace, capsys, command, flag, data):
    path = workspace[1].parent / f"{command}.json"
    path.write_text(json.dumps(data))
    return invoke(workspace, capsys, command, "--planning-dir", str(workspace[1]), flag, str(path))


def findings(workspace, capsys):
    code, payload = invoke(workspace, capsys, "traceability", "--planning-dir", str(workspace[1]), "--strict")
    return code, {item["code"]: item["message"] for item in payload["findings"]}


def postflight(workspace, capsys):
    return invoke(workspace, capsys, "postflight", "--phase", "plan", "--planning-dir", str(workspace[1]), "--strict")


def answered(workspace, capsys, answers=FULL):
    assert examples(workspace, capsys, "examples-round", "--candidates", pool(test=TEST))[0] == 0
    code, recorded = examples(workspace, capsys, "examples-record", "--answers", answers)
    assert code == 0, recorded
    return recorded


def paste(workspace, clarification, decisions, journeys):
    section = workspace[1] / "sections" / f"{SECTION}.md"
    rows = "".join(f"{row}\n" for row in decisions)
    section.write_text(f"{section.read_text()}\n## Examples\n{clarification}\n\n{DECISION_HEADER}{rows}\n"
                       f"## Acceptance journeys\n\n```json\n{json.dumps(journeys, indent=1)}\n```\n")


def bind(recorded, **changes):
    parts = {"clarification": recorded["clarifications"]["REQ-001"], "decisions": recorded["decisions"],
             "journeys": recorded["journeys"]}
    return {**parts, **changes}


def test_postflight_flags_unruled_ambiguity(workspace, capsys):
    assert examples(workspace, capsys, "examples-round", "--candidates", pool(test=TEST))[0] == 0
    code, found = findings(workspace, capsys)
    assert code == 1 and "examples-unanswered" in found, found
    code, recorded = examples(workspace, capsys, "examples-record", "--answers", REJECTED)
    assert code == 0 and recorded["rulings"]["AMB-1"]["ruled"] is False, recorded
    assert "AMB-1 is unruled: EX-01, EX-02, EX-03" in recorded["clarifications"]["REQ-001"]
    code, found = findings(workspace, capsys)
    assert code == 1 and "REQ-001 AMB-1: EX-01, EX-02, EX-03" in found["ambiguity-unruled"], found
    assert not {"example-test-gap", "example-decision-gap", "example-clarification-gap"} & set(found)
    code, payload = postflight(workspace, capsys)
    assert code == 1 and "traceability" in payload["blocking_gates"], payload

    # The user's own result for the distinguishing input rules it, even when no interpretation fits.
    edited = {**REJECTED, "EX-01": {"verdict": "edit", "expected": "two contacts, merged"},
              "EX-02": {"verdict": "approve"}, "EX-03": {"verdict": "approve"}}
    code, recorded = examples(workspace, capsys, "examples-record", "--answers", edited)
    assert code == 0 and recorded["rulings"]["AMB-1"] == {
        "requirement": "REQ-001", "ruled": True, "survivors": [], "rejected": {"A": "EX-01", "B": "EX-01", "C": "EX-01"}}
    assert "follows the user's own results" in recorded["clarifications"]["REQ-001"]
    assert "ambiguity-unruled" not in findings(workspace, capsys)[1]


def test_bound_examples_run_as_acceptance_journeys(workspace, capsys):
    recorded = answered(workspace, capsys)
    paste(workspace, **bind(recorded))
    code, payload = postflight(workspace, capsys)
    assert code == 0, payload
    receipts = []
    for row in recorded["journeys"]:
        args = verify_args(workspace, "--section", SECTION, "--journey", row["id"], "--", *row["argv"])
        code, captured = invoke(workspace, capsys, *args)
        assert code == 0, captured
        receipts.append(captured["receipt_path"])
    code, done = invoke(workspace, capsys, *record_args(workspace, "--verification-receipt", receipts[0]))
    assert code == 0, done
    assert set(done["record"]["journeys"]) == {"ex-01", "ex-02", "ex-03", "ex-05"}


def changed_expected(recorded):
    rows = [dict(row) for row in recorded["journeys"]]
    rows[0]["expected"] = "three contacts"
    return rows


@pytest.mark.parametrize("finding, change", [
    ("example-decision-gap", lambda recorded: bind(recorded, decisions=recorded["decisions"][1:])),
    ("example-test-gap", lambda recorded: bind(recorded, journeys=changed_expected(recorded))),
    ("example-clarification-gap", lambda recorded: bind(recorded, clarification="Examples were reviewed.")),
    ("invalid-examples-round", bind),
])
def test_missing_bindings_block_admission(workspace, capsys, finding, change):
    recorded = answered(workspace, capsys)
    paste(workspace, **change(recorded))
    if finding == "invalid-examples-round":
        path = workspace[1] / "examples.json"
        path.write_text(path.read_text().replace("no contacts", "an empty list"))
    code, found = findings(workspace, capsys)
    assert code == 1 and finding in found, found
