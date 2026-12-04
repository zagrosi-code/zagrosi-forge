"""Review findings cite a location and evidence; unsupported ones stay out of the fix loop unless a check confirms
them."""

import json
from pathlib import Path
import re
import shlex
import shutil
import sys

import pytest

from attestation_support import PLAN, check, commit, forge as load_forge, new_repository, run
from forge_test_helpers import ROOT
from test_compact_plan import SECTION

APP = [
    "def refund(amount, limit):",
    "    if amount < limit:",
    "        return amount",
    "    total = compute(amount, limit)",
    "    return limit",
    "",
    "def compute(amount, limit):",
    "    return min(amount, limit)",
]
LIMITS = "- Reviewed: src/app.py and its callers.\n- Limits: none.\n"


@pytest.fixture(scope="module")
def forge():
    return load_forge()


@pytest.fixture
def repo(tmp_path):
    repo = new_repository(tmp_path / "repo")
    (repo / "src").mkdir()
    (repo / "src/app.py").write_text("\n".join(APP) + "\n", encoding="utf-8")
    commit(repo, "app")
    return repo


def review(repo: Path, text: str, name: str = "whole-change-review.md") -> Path:
    folder = repo / PLAN / "implementation/code_review"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")
    return folder / name


def findings(forge, repo: Path, report: Path) -> tuple[int, dict]:
    return run(forge, "review-findings", "check", "--report", str(report), "--planning-dir", str(repo / PLAN),
               "--target-dir", str(repo))


def confirm(forge, repo: Path, report: Path, finding: str, *argv: str, timeout: str = "60") -> tuple[int, dict]:
    return run(forge, "review-findings", "confirm", "--report", str(report), "--planning-dir", str(repo / PLAN),
               "--target-dir", str(repo), "--finding", finding, "--timeout", timeout, "--", *argv)


def record(report: Path) -> dict:
    return json.loads(report.with_name(f"{report.stem}.findings.json").read_text(encoding="utf-8"))


def exits(code: int) -> tuple[str, ...]:
    return sys.executable, "-c", f"raise SystemExit({code})"


def unsupported(result: dict) -> list[tuple[str, list[str]]]:
    return [(item["id"], item["reasons"]) for item in result["unsupported"]]


def test_check_supports_quotes_on_or_near_the_cited_lines(forge, repo):
    report = review(repo, (
        "## Findings\n\n"
        "1. `high` `src/app.py:2`: refunds at the limit return the limit, not the amount.\n"
        "   - Quote: `if amount < limit:`\n"
        "   - Evidence: the comparison excludes equality.\n"
        "2. **Medium** `src/app.py:2-3`: the computed total is dropped.\n"
        "   - Quote: `` total = compute(amount, limit) ``\n"
        "3. `low` `src/app.py:7-8`: compute ignores negative amounts.\n"
        "   - Quote:\n"
        "     ```python\n"
        "     def compute(amount, limit):\n"
        "         return min(amount, limit)\n"
        "     ```\n"
        "   - Evidence:\n"
        "     ```text\n"
        "1. `high` `src/app.py:1`: a numbered line inside a fence is no finding.\n"
        "     ```\n\n" + LIMITS))
    code, result = findings(forge, repo, report)
    assert code == 0, result
    assert result["fix_loop"] == ["F1", "F2", "F3"] and result["supported"] == ["F1", "F2", "F3"]
    saved = record(report)
    assert saved["kind"] == "nicodeen-review-findings"
    assert saved["report"] == "implementation/code_review/whole-change-review.md"
    first, second, third = saved["findings"]
    assert first["severity"] == "high" and first["location"] == {"path": "src/app.py", "start": 2, "end": 2}
    assert first["quotes"] == [{"text": "if amount < limit:", "found_at": 2}] and first["reasons"] == []
    assert second["severity"] == "medium" and second["quotes"][0]["found_at"] == 4  # drifted line numbers
    assert third["quotes"] == [{"text": "def compute(amount, limit):\n    return min(amount, limit)", "found_at": 7}]
    assert [item["status"] for item in saved["findings"]] == ["supported"] * 3
    assert first["summary"] == "refunds at the limit return the limit, not the amount."


def test_check_reads_locations_in_any_path_and_skips_placeholder_bullets(forge, repo):
    for name in ("app/(auth)/page.tsx", "routes/[slug]/+page.svelte"):
        (repo / name).parent.mkdir(parents=True)
        (repo / name).write_text("export const limit = amount;\n", encoding="utf-8")
    report = review(repo, (
        "1. `high` `app/(auth)/page.tsx:1`: brackets and parentheses stay in the path.\n"
        "   - Quote: `export const limit = amount;`\n   - Receipt: none\n   - Receipt: none (the quote suffices)\n"
        "2. `low` `routes/[slug]/+page.svelte:1`: so do square brackets.\n"
        "   - Quote: `export const limit = amount;`\n   - Receipt: n/a\n   - Receipt: N/A: no saved run\n"
        "3. `high` The comparison drops equality at src/app.py:2.\n   - Quote: `if amount < limit:`\n"
        "4. `high` `src/app.py:2`: two quotes, one real.\n   - Quote: `if amount < limit:`\n"
        "   - Quote: `if amount <= limit:`\n"
        "5. `high` `src/app.py:2`: a real quote and a run that is not a receipt.\n   - Quote: `if amount < limit:`\n"
        "   - Receipt: `src/app.py`\n"
        "6. `high` `src/app.py:9`: one past the last line.\n   - Quote: `if amount < limit:`\n"
        "7. `high` `src/app.py:5`: seven characters.\n   - Quote: `return l`\n"
        "8. `high` `src/app.py:5`: eight characters.\n   - Quote: `return li`\n"
        "9. `high` `src/app.py:2`: reasons keep their fixed order.\n   - Quote: `if amount <= limit:`\n"
        "   - Quote: `return`\n"
        "10. `high` `src/app.py:2`: prose that starts with a placeholder word is a quote.\n"
        "   - Quote: none of the callers check if amount < limit:\n" + LIMITS))
    code, result = findings(forge, repo, report)
    assert code == 0, result
    assert result["fix_loop"] == ["F1", "F2", "F3", "F8"], result
    assert unsupported(result) == [("F4", ["quote-not-found"]), ("F5", ["invalid-receipt"]),
                                   ("F6", ["line-out-of-range"]), ("F7", ["quote-too-short"]),
                                   ("F9", ["quote-too-short", "quote-not-found"]), ("F10", ["quote-not-found"])]
    saved = record(report)["findings"]
    assert saved[0]["location"]["path"] == "app/(auth)/page.tsx" and saved[0]["receipts"] == []
    assert saved[2]["location"] == {"path": "src/app.py", "start": 2, "end": 2}


@pytest.mark.parametrize("reason, finding", [
    ("quote-not-found", "1. `high` `src/app.py:2`: hallucinated.\n   - Quote: `if amount <= limit:`\n"),
    ("quote-too-short", "1. `high` `src/app.py:3`: too vague.\n   - Quote: `return`\n"),
    ("no-evidence", "1. `high` `src/app.py:2`: trust me.\n   - Evidence: the comparison.\n"),
    ("no-location", "1. `high` refunds are wrong.\n   - Quote: `if amount < limit:`\n"),
    ("outside-target", "1. `high` `../outside.py:1`: outside.\n   - Quote: `if amount < limit:`\n"),
    ("outside-target", "1. `high` `src/link.py:2`: linked.\n   - Quote: `if amount < limit:`\n"),
    ("missing-file", "1. `high` `src/gone.py:1`: gone.\n   - Quote: `if amount < limit:`\n"),
    ("not-text", "1. `high` `src/blob.bin:1`: binary.\n   - Quote: `if amount < limit:`\n"),
    ("line-out-of-range", "1. `high` `src/app.py:999`: past the end.\n   - Quote: `if amount < limit:`\n"),
    ("line-out-of-range", "1. `high` `src/app.py:4-2`: backwards.\n   - Quote: `if amount < limit:`\n"),
    ("invalid-receipt", "1. `high` `src/app.py:2`: cites code as a run.\n   - Receipt: `src/app.py`\n"),
    ("plan-file", (f"1. `high` `{PLAN}/implementation/code_review/whole-change-review.md:1`: cites itself.\n"
                   "   - Quote: `cites itself.`\n")),
])
def test_check_marks_findings_without_matching_evidence_unsupported(forge, repo, reason, finding):
    (repo.parent / "outside.py").write_text("\n".join(APP) + "\n", encoding="utf-8")
    if "src/link.py" in finding:
        try:
            (repo / "src/link.py").symlink_to(repo.parent / "outside.py")
        except OSError as exc:  # Windows without the right to create links
            pytest.skip(f"Host cannot create this link: {exc}")
    (repo / "src/blob.bin").write_bytes(b"\x00\x01if amount < limit:\n")
    report = review(repo, finding + LIMITS)
    code, result = findings(forge, repo, report)
    assert code == 0, result
    assert result["fix_loop"] == [] and unsupported(result) == [("F1", [reason])]
    assert result["next_action"].startswith("Rule each unsupported finding disputed as unsupported")
    shown = forge.output.format_pretty(result)  # --pretty names each unsupported finding and the next action
    assert f"Unsupported F1: {reason}: " in shown and "Next action: Rule each unsupported" in shown
    assert record(report)["findings"][0]["status"] == "unsupported"


def test_check_accepts_captured_receipts_only(forge, repo):
    check(forge, repo, 1, "--section", SECTION)
    folder = f"{PLAN}/implementation/verification"
    receipt = f"{folder}/{SECTION}.json"
    run_record = {"version": 1, "source": "captured", "outcome": "failed", "command": ["x"], "exit_code": 1}
    (repo / "fake.json").write_text(json.dumps(run_record), encoding="utf-8")
    (repo / folder / "manual.json").write_text(json.dumps({**run_record, "source": "attestation"}), encoding="utf-8")
    (repo / folder / "allowance.json").write_text(json.dumps({"version": 1, "limit_seconds": 60}), encoding="utf-8")
    report = review(repo, (
        f"1. `high` `src/app.py:2`: the suite fails here.\n   - Receipt: `{receipt}`\n"
        "2. `high` `src/app.py:2`: a receipt outside the plan's verification folder.\n   - Receipt: `fake.json`\n"
        f"3. `high` `src/app.py:2`: manual evidence in the folder.\n   - Receipt: `{folder}/manual.json`\n"
        f"4. `high` `src/app.py:2`: a record that is no run.\n   - Receipt: `{folder}/allowance.json`\n"
        + LIMITS))
    result = findings(forge, repo, report)[1]
    assert result["fix_loop"] == ["F1"]
    assert unsupported(result) == [("F2", ["invalid-receipt"]), ("F3", ["invalid-receipt"]),
                                   ("F4", ["invalid-receipt"])]
    assert record(report)["findings"][0]["receipts"] == [receipt]


def test_check_reads_a_saved_provider_review(forge, repo):
    text = "1. `high` `src/app.py:2`: equality.\n   - Quote: `if amount < limit:`\n" + LIMITS
    report = review(repo, json.dumps({"success": True, "model": "m", "review": text}), "codex-review.json")
    code, result = findings(forge, repo, report)
    assert code == 0 and result["fix_loop"] == ["F1"], result
    assert record(report)["report"] == "implementation/code_review/codex-review.json"


@pytest.mark.parametrize("text, name, error", [
    ("Looks good to me overall.\n", "whole-change-review.md", "unparsed-report"),
    ("### High\n- `src/app.py:2`: equality.\n### Low\nNo findings.\n", "whole-change-review.md", "unparsed-report"),
    ("1. `high` `src/app.py:2`: x.\n   - Quote:\n     ```\n     if amount < limit:\n", "whole-change-review.md",
     "unparsed-report"),
    ("1. `high` `src/app.py:2`: x.\n", "../notes.md", "report-outside-records"),
    (None, "missing.md", "missing-report"),
    ("{}", "whole-change-review.findings.json", "invalid-report"),
    (json.dumps({"success": False, "review": "1. `high` `src/app.py:2`: x.\n   - Quote: `if amount < limit:`\n"}),
     "codex-review.json", "invalid-report"),
    ("link", "linked.md", "report-outside-records"),  # resolved, it leaves the folder
])
def test_check_refuses_reports_it_cannot_read_as_findings(forge, repo, text, name, error):
    folder = repo / PLAN / "implementation/code_review"
    folder.mkdir(parents=True, exist_ok=True)
    report = folder / name
    if text == "link":
        (repo.parent / "review.md").write_text("1. `high` `src/app.py:2`: x.\n   - Quote: `if amount < limit:`\n",
                                               encoding="utf-8")
        try:
            report.symlink_to(repo.parent / "review.md")
        except OSError as exc:
            pytest.skip(f"Host cannot create this link: {exc}")
    elif text is not None:
        report.write_text(text, encoding="utf-8")
    code, result = findings(forge, repo, report)
    assert code == 1 and result["error_code"] == error, result
    assert not [path for path in folder.glob("*.findings.json") if path != report]


def test_check_reads_a_report_saved_with_a_byte_order_mark(forge, repo):
    text = ("1. `high` `src/app.py:2`: equality.\n   - Quote: `if amount < limit:`\n"
            "2. `low` `src/app.py:5`: the limit.\n   - Quote: `return limit`\n" + LIMITS)
    report = review(repo, "")
    report.write_bytes(b"\xef\xbb\xbf" + text.encode())
    assert findings(forge, repo, report)[1]["fix_loop"] == ["F1", "F2"]


def test_no_findings_and_items_after_the_summary_are_not_findings(forge, repo):
    report = review(repo, "No findings.\n\n- Reviewed:\n1. `high` `src/app.py:2`: read whole.\n- Limits: none.\n")
    code, result = findings(forge, repo, report)
    assert code == 0 and result["findings"] == 0 and result["fix_loop"] == [], result
    assert result["unread_items"].startswith("Not read as findings: 1 item numbered after Reviewed or Limits"), result
    assert result["unread_items"] in forge.output.format_pretty(result)
    assert record(report)["findings"] == []


@pytest.mark.parametrize("text", [
    ("- Reviewed: src/app.py.\n  - Callers: none.\n- Limits: none.\n\n1. `high` `src/app.py:2`: equality.\n"
     "   - Quote: `if amount < limit:`\n"),
    "**Limits:** packet only.\n\n1. `high` `src/app.py:2`: equality.\n   - Quote: `if amount < limit:`\n" + LIMITS,
])
def test_a_summary_before_the_findings_is_skipped(forge, repo, text):
    code, result = findings(forge, repo, review(repo, text))
    assert code == 0 and result["fix_loop"] == ["F1"] and "unread_items" not in result, result
    report = review(repo, "- Limits: packet only.\n  - No coverage.\n\nNo findings.\n")
    code, result = findings(forge, repo, report)
    assert code == 0 and result["findings"] == 0, result


def test_bullet_findings_and_headings_end_the_finding_above(forge, repo):
    (repo / "src/other.py").write_text("value = compute(5)\n", encoding="utf-8")
    report = review(repo, (
        "1. `high` `src/app.py:2`: equality.\n   - Quote: `if amount < limit:`\n"
        "- `low` `src/other.py:1`: a finding in another format.\n   - Quote: `value = compute(5)`\n"
        "- **Medium**: src/other.py:1 tagged as a field.\n   - Quote: `value = compute(5)`\n"
        "2. `high` `src/app.py:5`: the limit.\n   - Quote: `return limit`\n"
        "- Evidence: `src/app.py:4` computes it.\n   - Quote: `return limit`\n"
        "## Notes\n   - Quote: `value = compute(5)`\n" + LIMITS))
    code, result = findings(forge, repo, report)
    assert code == 0 and result["fix_loop"] == ["F1", "F2"], result
    assert result["unread_items"].startswith("Not read as findings: 2 items "), result
    assert [item["quotes"] for item in record(report)["findings"]] == [
        [{"text": "if amount < limit:", "found_at": 2}],
        [{"text": "return limit", "found_at": 5}, {"text": "return limit", "found_at": 5}]]


def test_quotes_copied_from_a_diff_match_without_added_markers(forge, repo):
    report = review(repo, (
        "1. `high` `src/app.py:2`: equality.\n   - Quote:\n     ```diff\n     +    if amount < limit:\n"
        "     +        return amount\n     ```\n"
        "2. `high` `src/app.py:2`: a removed line is no quote.\n   - Quote: `-    if amount <= limit:`\n"
        "3. `src/app.py:4`: memory use stays high after the loop.\n   - Quote: `+    total = compute(amount, limit)`\n"
        + LIMITS))
    code, result = findings(forge, repo, report)
    assert code == 0 and result["fix_loop"] == ["F1", "F3"] and unsupported(result) == [("F2", ["quote-not-found"])]
    first, _, third = record(report)["findings"]
    assert first["quotes"][0]["found_at"] == 2 and third["quotes"][0]["found_at"] == 4
    assert third["severity"] is None  # a word in the prose is no severity tag


def test_a_plan_at_the_repository_root_checks_the_code_beside_it(forge, repo):
    shutil.copytree(repo / PLAN, repo, dirs_exist_ok=True)  # the plan's own files at the repository root
    shutil.rmtree(repo / "planning")
    commit(repo, "plan at the root")
    folder = repo / "implementation/code_review"
    folder.mkdir(parents=True, exist_ok=True)
    report = folder / "whole-change-review.md"
    report.write_text("1. `high` `src/app.py:2`: equality.\n   - Quote: `if amount < limit:`\n"
                      "2. `high` `sections/index.md:1`: the plan proves nothing.\n   - Quote: `cites the plan.`\n"
                      + LIMITS, encoding="utf-8")
    args = ("--report", str(report), "--planning-dir", str(repo), "--target-dir", str(repo))
    code, result = run(forge, "review-findings", "check", *args)
    assert code == 0 and result["fix_loop"] == ["F1"] and unsupported(result) == [("F2", ["plan-file"])], result
    code, result = run(forge, "review-findings", "confirm", *args, "--finding", "F1", "--", sys.executable, "-c",
                       "open('src/app.py', 'a').write('# edited\\n'); raise SystemExit(1)")
    assert code == 1 and result["error_code"] == "not-confirmed" and "src/app.py" in result["error"], result


def test_confirm_needs_the_check_to_fail_on_its_own(forge, repo):
    report = review(repo, "1. `high` `src/app.py:2`: equality.\n   - Quote: `if amount <= limit:`\n" + LIMITS)
    assert findings(forge, repo, report)[1]["fix_loop"] == []
    for code in (0, 125, 126, 127, 130):  # a pass, escaped children, a command a shell could not run or that never
        # started, a cancelled run
        status, result = confirm(forge, repo, report, "F1", *exits(code))
        assert status == 1 and result["error_code"] == "not-confirmed" and result["status"] == "unsupported", result
        assert result["fix_loop"] == []
    status, result = confirm(forge, repo, report, "F1", *exits(1))
    assert status == 0 and result["status"] == "confirmed" and result["fix_loop"] == ["F1"], result
    finding = record(report)["findings"][0]
    assert [(run["exit_code"], run["confirmed"]) for run in finding["confirmations"]] == [
        (0, False), (125, False), (126, False), (127, False), (130, False), (1, True)]
    assert finding["reasons"] == ["quote-not-found"]  # the check's reasons stay beside the confirmation
    result = findings(forge, repo, report)[1]  # an unchanged report keeps its confirmations
    assert result["fix_loop"] == ["F1"] and result["confirmed"] == ["F1"], result
    report.write_text(report.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert findings(forge, repo, report)[1]["fix_loop"] == []  # a changed report starts over


def test_summaries_keep_the_reviewers_words_without_the_severity_tag(forge, repo):
    report = review(repo, (
        "1. `src/app.py:2` **High**: the  limit  wins.\n   - Quote: `if amount < limit:`\n"
        "2. `src/app.py:5` — `low` – high-water mark kept.\n   - Quote: `return limit`\n" + LIMITS))
    result = findings(forge, repo, report)[1]
    assert result["supported"] == ["F1", "F2"] and "Supported: F1, F2" in forge.output.format_pretty(result), result
    assert [(item["severity"], item["summary"]) for item in record(report)["findings"]] == [
        ("high", "the  limit  wins."), ("low", "high-water mark kept.")]


def test_the_latest_check_decides_and_shows_its_output(forge, repo):
    report = review(repo, (
        "1. `high` `src/app.py:2`: equality.\n   - Quote: `if amount <= limit:`\n"
        "2. `high` `src/app.py:5`: the limit.\n   - Quote: `return limit`\n" + LIMITS))
    findings(forge, repo, report)
    status, result = confirm(forge, repo, report, "F1", "nicodeen-no-such-command")
    assert status == 1 and result["status"] == "unsupported" and "never started" in result["error"], result
    status, result = confirm(forge, repo, report, "F1", sys.executable, "-c",
                             "print('expected 5, got 4'); raise SystemExit(1)")
    assert status == 0 and result["status"] == "confirmed" and result["fix_loop"] == ["F1", "F2"], result
    assert result["output_tail"] == ["expected 5, got 4"], result
    assert result["next_action"].startswith("Check that the output shows the failure F1 names."), result
    assert "Check output:\n  expected 5, got 4" in forge.output.format_pretty(result)
    # A later pass withdraws a confirmation.
    for finding, status_after, advice in (("F1", "unsupported", "out of the fix loop"),
                                          ("F2", "supported", "verify it before fixing it")):
        assert confirm(forge, repo, report, finding, *exits(1))[1]["status"] == "confirmed"
        status, result = confirm(forge, repo, report, finding, *exits(0))
        assert status == 1 and result["status"] == status_after and advice in result["next_action"], result
    result = findings(forge, repo, report)[1]  # an unchanged report keeps the runs, and the latest still decides
    assert result["fix_loop"] == ["F2"] and result["confirmed"] == [], result


def test_confirm_counts_a_timeout_and_rejects_a_check_that_edits_sources(forge, repo):
    report = review(repo, (
        "1. `high` `src/app.py:2`: hangs.\n   - Quote: `if amount <= limit:`\n"
        "2. `high` `src/app.py:2`: edits.\n   - Quote: `if amount <= limit:`\n" + LIMITS))
    findings(forge, repo, report)
    status, result = confirm(forge, repo, report, "F1", sys.executable, "-c", "import time; time.sleep(60)",
                             timeout="0.5")
    assert status == 0 and result["outcome"] == "timed_out" and result["status"] == "confirmed", result
    status, result = confirm(forge, repo, report, "F2", sys.executable, "-c",
                             "open('src/app.py', 'a').write('# edited\\n'); raise SystemExit(1)")
    assert status == 1 and result["error_code"] == "not-confirmed" and "src/app.py" in result["error"], result
    assert result["fix_loop"] == ["F1"]


def test_confirm_spends_the_verification_allowance_and_its_cut_confirms_nothing(forge, repo):
    report = review(repo, "1. `high` `src/app.py:2`: slow.\n   - Quote: `if amount <= limit:`\n" + LIMITS)
    findings(forge, repo, report)
    status, result = run(forge, "review-findings", "confirm", "--report", str(report), "--planning-dir",
                         str(repo / PLAN), "--target-dir", str(repo), "--finding", "F1", "--allowance-seconds", "1",
                         "--",
                         sys.executable, "-c", "import time; time.sleep(30)")
    assert status == 1 and result["outcome"] == "timed_out" and result["error_code"] == "not-confirmed", result
    assert "allowance" in result["error"] and result["allowance"]["limit_seconds"] == 1, result
    runs = record(report)["findings"][0]["confirmations"]
    status, result = confirm(forge, repo, report, "F1", *exits(1))
    assert status == 1 and "exhausted" in result["error"], result  # the check never ran
    assert record(report)["findings"][0]["confirmations"] == runs


MALFORMED = {  # a saved run whose output tail is not text, a report outside the review folder, markup as data
    "malformed": {"confirmations": [{"command": ["x"], "exit_code": 1, "confirmed": True, "stdout_tail": 5}]},
    "outside": {"report": "../../notes.md"}, "absolute": {"report": "/etc/passwd"},
    "id": {"id": "![x](https://example.test/p.png)"}, "severity": {"severity": "<b>high</b>"},
    "reason": {"reasons": ["[docs](https://example.test)"]},
}


@pytest.mark.parametrize("prepare, finding, argv, error", [
    ("none", "F1", exits(1), "unchecked-report"),
    ("checked", "F9", exits(1), "unknown-finding"),
    ("changed", "F1", exits(1), "changed-report"),
    ("checked", "F1", (), "missing-command"),
    ("checked", "F1", None, "missing-command"),
    ("timeout", "F1", exits(1), "invalid-timeout"),
    *((name, "F1", exits(1), "invalid-record") for name in MALFORMED),
])
def test_confirm_refuses_without_a_current_record_or_a_command(forge, repo, prepare, finding, argv, error):
    report = review(repo, "1. `high` `src/app.py:2`: x.\n   - Quote: `if amount <= limit:`\n" + LIMITS)
    if prepare != "none":
        findings(forge, repo, report)
    if prepare == "changed":
        report.write_text(report.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    if prepare in MALFORMED:
        saved = record(report)
        change = MALFORMED[prepare]
        if "report" in change:
            saved.update(change)
        else:
            saved["findings"][0].update(change)
        report.with_name(f"{report.stem}.findings.json").write_text(json.dumps(saved), encoding="utf-8")
    if argv is None:  # the check given without --, as implement-verify refuses it too
        status, result = run(forge, "review-findings", "confirm", "--report", str(report), "--planning-dir",
                             str(repo / PLAN), "--target-dir", str(repo), "--finding", finding, *exits(1))
    else:
        status, result = confirm(forge, repo, report, finding, *argv, timeout="0" if prepare == "timeout" else "60")
    assert status == 1 and result["error_code"] == error, result


def test_reviewer_and_provider_guide_send_findings_through_the_check(forge):
    reviewer = " ".join((ROOT / "agents/reviewer.md").read_text(encoding="utf-8").split())
    assert "- Quote:" in reviewer and "- Receipt:" in reviewer and "unsupported" in reviewer
    for instruction in (reviewer, forge.providers.REVIEW_INSTRUCTION):  # both reviewers quote the file, not a diff
        assert "without diff markers" in instruction and "nearest line that remains" in instruction, instruction
    guide = (ROOT / "skills/nicodeen/references/providers.md").read_text(encoding="utf-8")
    text = " ".join(guide.split())
    assert "fix_loop" in text and "disputed as unsupported" in text and "never fix it unless" in text
    commands = re.findall(r'zagrosi_skills\.py" (review-findings [^\n]+)', guide)
    assert {shlex.split(command)[1] for command in commands} == {"check", "confirm"}
    parser = forge.cli.build_parser()
    for command in commands:
        parser.parse_args(shlex.split(command.replace("{check argv}", "pytest -q")))


def test_guides_dispute_only_reviews_that_cannot_be_read(forge):
    """Every guide disputes a whole review only when check cannot read findings in it; other refusals mean saving it
    where and as the error says."""
    for name in ("skills/implement/references/finish-review.md", "skills/nicodeen/references/providers.md",
                 "docs/review-packet.md"):
        text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
        assert "`unparsed-report`" in text and "provider review that did not succeed" in text, name
        assert "save the review where and as the error says and check it again" in text, name
