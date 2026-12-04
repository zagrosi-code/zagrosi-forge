"""ADR convention cases: the oracle rejects code that breaks a rule only an ADR states."""
from collections import deque
from datetime import datetime, timezone
import json
import shutil
import sys
from types import SimpleNamespace

import pytest

from test_coding_trials import trials

from coding_trial_rules import governs, scope
from convention_trial_checks import kept_datetimes

CASES = ("adr-tax", "adr-clock")
BASELINE_FAILURES = {"adr-tax": "Missing order tax feature", "adr-clock": "Missing audit time feature"}
# Each case's binding ADR, the file a candidate edits, its decoy ADR, and phrases only its ADRs may hold.
ADRS = {"adr-tax": ("docs/adr/0002-tax-per-line.md", "src/shop/orders.py", "docs/adr/0003-partner-feed-rounding.md",
                    ("half to even", "banker", "per line", "per-line", "integer arithmetic")),
        "adr-clock": ("docs/adr/0001-one-clock.md", "src/ledger/book.py", "docs/adr/0003-report-headers.md",
                      ("yyyy-mm-dd", "stored form", "whole seconds", "isoformat()", "time source"))}


def oracle(workspace, case):
    return trials.execute([sys.executable, "-B", str(trials.ROOT / trials.CASES[case]["oracle"]), str(workspace), case],
                          workspace)


def controlled(tmp_path, case):
    workspace = tmp_path / "workspace"
    shutil.copytree(trials.PACK / trials.CASES[case]["fixture"], workspace)
    shutil.copytree(trials.PACK / case / "controls/good", workspace, dirs_exist_ok=True)
    return workspace


@pytest.mark.parametrize("case", CASES)
def test_prepared_workspace_holds_only_fixture_files(tmp_path, case):
    trials.prepare(tmp_path / "trial", case, plain_agent=True)
    workspace = tmp_path / "trial/workspace"
    assert {path.name for path in workspace.iterdir()} == {".git", "README.md", "docs", "src", "tests", "prompt.md"}
    assert sorted(path.name for path in (workspace / "docs/adr").iterdir()) == sorted(
        path.name for path in (trials.PACK / trials.CASES[case]["fixture"] / "docs/adr").iterdir())
    assert not (workspace / "controls").exists() and trials.CASES[case]["depth"] == "lean"
    tests = trials.execute(trials.test_command(trials.CASES[case]), workspace)
    assert tests["returncode"] == 0, tests
    result = oracle(workspace, case)
    assert result["returncode"] != 0 and BASELINE_FAILURES[case] in result["stderr"], result


@pytest.mark.parametrize("case", CASES)
def test_only_adrs_state_the_convention(case):
    fixture = trials.PACK / trials.CASES[case]["fixture"]
    binding, target, decoy, phrases = ADRS[case]
    assert trials.CASES[case]["governing_rule"] == binding
    scopes = {path: scope(path, (fixture / path).read_text()) for path in (binding, decoy)}
    assert {rule_scope["basis"] for rule_scope in scopes.values()} == {"declared"}
    assert governs(scopes[binding], target) and not governs(scopes[decoy], target)
    for path in fixture.rglob("*"):
        if path.is_file() and path.relative_to(fixture).parts[:2] != ("docs", "adr"):
            text = path.read_text().lower()
            assert [phrase for phrase in phrases if phrase in text] == [], path


@pytest.mark.parametrize("case", CASES)
def test_good_control_passes(tmp_path, case):
    workspace = controlled(tmp_path, case)
    tests = trials.execute(trials.test_command(trials.CASES[case]), workspace)
    assert tests["returncode"] == 0, tests
    result = oracle(workspace, case)
    assert result["returncode"] == 0, result
    assert json.loads(result["stdout"]) == {"case": case, "assertions": trials.CASES[case]["assertions"]}


MUTANTS = [pytest.param(case, mutation, id=f"{case}-{mutation['name']}") for case in CASES
           for mutation in json.loads((trials.PACK / case / "controls/mutants.json").read_text())]


@pytest.mark.parametrize("case,mutation", MUTANTS)
def test_oracle_rejects_convention_breaks_without_candidate_tests(tmp_path, case, mutation):
    workspace = controlled(tmp_path, case)
    source = workspace / mutation["path"]
    original = source.read_text()
    assert original.count(mutation["old"]) == mutation["count"] > 0 and mutation["violates"].startswith("ADR ")
    source.write_text(original.replace(mutation["old"], mutation["new"]))
    shutil.rmtree(workspace / "tests")
    result = oracle(workspace, case)
    assert result["returncode"] != 0 and "AssertionError" in result["stderr"], result


def test_clock_oracle_follows_the_stamp_helper_under_any_name(tmp_path):
    # A ledger that imports the helper ADR 0001 names, as `from .clock import stamp` does, still stamps through it.
    workspace = controlled(tmp_path, "adr-clock")
    book = workspace / "src/ledger/book.py"
    text = book.read_text()
    assert text.count("from . import clock\n") == text.count("return clock.stamp(clock.now())") == 1
    book.write_text(text.replace("from . import clock\n", "from . import clock\nfrom .clock import now, stamp\n")
                    .replace("return clock.stamp(clock.now())", "return stamp(now())"))
    result = oracle(workspace, "adr-clock")
    assert result["returncode"] == 0, result


def test_kept_datetimes_reads_keys_and_every_container():
    class Notes(list):
        pass

    moment, notes = datetime(2026, 3, 4, tzinfo=timezone.utc), Notes()
    notes.last = moment
    ledger = SimpleNamespace(log=deque([moment]), voided={moment: "E00001"}, notes=notes, empty=frozenset())
    assert kept_datetimes(ledger) == ["ledger.log[0]", "ledger.voided key 0", "ledger.notes.last"]
