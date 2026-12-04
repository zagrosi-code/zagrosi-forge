"""The one-page review packet: composed from saved records, deterministic, private, and plain about exhibits."""

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sys

import pytest

from attestation_support import (PLAN, RULINGS, SECOND, STATEMENT, WAIVER, add_section, as_pre_gate, check, commit,
                                 finish, forge as load_forge, git, new_repository, record_section, run)
from forge_test_helpers import ROOT, broken_links
from test_compact_plan import SECTION

LABELS = "def normalize(value):\n    if not value:\n        return value\n    return value.strip()\n"
LCOV = "TN:t\nSF:src/labels.py\nDA:1,1\nDA:2,1\nDA:3,0\nDA:4,1\nend_of_record\n"
SKIPPED = "import pytest\n\n\n@pytest.mark.skip\ndef test_labels():\n    assert True\n"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(24))
TOKEN = "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789"
GUIDE = ROOT / "docs/review-packet.md"
HEADINGS = ["# Review packet", "## Needs human eyes", "## Machines verified", "## Requirements", "## Evidence links"]
RECORDS = f"{PLAN}/implementation/code_review"
NO_REVIEW = "- No review was checked against the code it cites (`review-findings check`)."


@pytest.fixture(scope="module")
def forge():
    return load_forge()


def finished(forge, tmp_path: Path, *, second: bool = False, extra=None, rulings: str = RULINGS,
             red: bool = True) -> Path:
    """A committed run with implement setup's integrity base; `second` adds a section recorded with no red run, and
    `red` false records the first with none either."""
    repo = new_repository(tmp_path / "repo")
    if second:
        add_section(repo)
    code, result = run(forge, "implement-setup", "--sections-dir", str(repo / PLAN / "sections"),
                       "--target-dir", str(repo), "--depth", "lean")
    assert code == 0, result
    (repo / "src").mkdir()
    (repo / "src/labels.py").write_text(LABELS, encoding="utf-8")
    if extra:
        extra(repo)
    record_section(forge, repo, red=red)
    if second:
        record_section(forge, repo, red=False, section=SECOND)
    finish(forge, repo, rulings)
    commit(repo, "implementation")
    return repo


def packet(forge, repo: Path, *args: str) -> tuple[int, dict]:
    return run(forge, "review-packet", "--planning-dir", str(repo / PLAN), "--target-dir", str(repo), *args)


def body(repo: Path) -> str:
    return (repo / RECORDS / "review-packet.md").read_text(encoding="utf-8")


def part(text: str, heading: str) -> list[str]:
    lines = text.split(f"## {heading}\n\n", 1)[1].split("\n## ", 1)[0].strip().splitlines()
    return [line for line in lines if line]


def record_exhibits(forge, repo: Path, evidence: Path, *names: str) -> None:
    for name in names:
        code, result = run(forge, "usertest-exhibit", "--planning-dir", str(repo / PLAN), "--target-dir", str(repo),
                           "--evidence-dir", str(evidence), "--file", name, "--req", "REQ-001")
        assert code == 0, result


def evidence_folder(tmp_path: Path, files: dict[str, bytes]) -> Path:
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    for name, data in files.items():
        (evidence / name).write_bytes(data)
    return evidence


def test_packet_composes_a_finished_plan_deterministically(forge, tmp_path):
    repo = finished(forge, tmp_path)
    code, result = packet(forge, repo)
    assert code == 0 and "exhibits_not_here" not in result and "bundle" not in result, result
    text = body(repo)
    assert [line for line in text.splitlines() if line.startswith("#")] == HEADINGS
    assert "Plan `planning/feature`: 1 requirement, 1 section (1 recorded)." in text
    verified = part(text, "Machines verified")
    assert verified[0].startswith("- Integration: ") and "exited 0 on sources `" in verified[0]
    assert verified[1:] == ["- Sections passing on a captured run: 1 of 1.",
                            "- Sections with a captured failing run before passing: 1 of 1.",
                            "- Integrity scan: clean."]
    eyes = part(text, "Needs human eyes")
    assert eyes[0].startswith("- Review map not built: ")
    assert "`review-map --base <commit before the change>`" in eyes[0]
    assert eyes[1:] == [NO_REVIEW, "- Whole-change rulings recorded at Finish by `test-model`: `No findings.`"]
    assert "| Requirement | Sections | Files | Passing run |" in text  # no line counts before a map is built
    row = next(line for line in text.splitlines() if line.startswith("| REQ-001 |"))
    assert "| section-01-normalize | `src/labels.py`, `tests/test_labels.py` |" in row
    assert "exited 0" in row and "1 captured, 1 declared" in row
    assert part(text, "Evidence links") == [
        "Paths are in the repository.", "- Review map: not built.",
        (f"- Attestation statement: `{STATEMENT}`, once attest-build runs after the commit that holds this packet; "
         f"check it offline with `attest-verify --statement {STATEMENT}`."),
        "- Delivery certificate: `certificate build` writes it beside the checkout.",
        "- Requirement history: `why REQ-ID` explains a requirement from these records."]
    first = (repo / RECORDS / "review-packet.md").read_bytes()
    assert packet(forge, repo)[0] == 0 and (repo / RECORDS / "review-packet.md").read_bytes() == first
    assert str(repo) not in text and str(Path.home()) not in text
    assert forge.verification.integration_report(repo / PLAN, repo)["success"] is True


def test_packet_names_no_checkout_home_or_secret_and_renders_no_record_markup(forge, tmp_path):
    repo = tmp_path / "repo"
    sibling = f"{repo}2{os.sep}notes.md"  # a longer name that starts with the checkout's
    model = "![x](https://example.test/p.png)"  # one word, so the rulings name it as their model
    # Secrets on lines of their own, which the filter redacts only while they stay apart.
    secrets = "DB_PASSWORD: correcthorsebatterystaple\npassword=correct horse battery staple"
    rulings = (f"Whole-change rulings: {model}: Kept {repo / 'src' / 'labels.py'} and {sibling}; logs in "
               f"{Path.home() / 'logs'}. {TOKEN}\n{secrets}\nthen [docs](https://example.test) <b>now</b>.")
    finished(forge, tmp_path, rulings=rulings)
    assert packet(forge, repo)[0] == 0
    line = part(body(repo), "Needs human eyes")[-1]
    assert line.startswith(f"- Whole-change rulings recorded at Finish by `{model}`: "
                           f"`Kept .{os.sep}src{os.sep}labels.py and "), line
    assert f"{os.sep}repo2{os.sep}notes.md;" in line and ".2" not in line, line
    assert f"logs in ~{os.sep}logs." in line and str(Path.home()) not in line, line
    assert "abcdefghijklmnopqrstuvwxyz0123456789" not in line and "[REDACTED]" in line, line
    assert "correcthorse" not in line and "correct horse" not in line, line
    assert line.endswith(" then [docs](https://example.test) <b>now</b>.`"), line  # a code span: nothing renders


def test_commands_are_made_private_before_they_are_quoted(forge, tmp_path, monkeypatch):
    """Quoting turns a `'` into `'"'"'`, which no path matches, so each argument is made private first; a home path
    keeps its bare `~`. Forward slashes, so Windows spells the paths the same way."""
    home, checkout = tmp_path / "o'brien", tmp_path / "bob's app"
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(home))
    argv = [(home / "bin/check").as_posix(), "--root", (checkout / "src").as_posix(), (home / "my dir/x").as_posix(),
            "it's"]
    assert forge.review_packet._command(argv, checkout) == "`~/bin/check --root ./src ~/'my dir/x' 'it'\"'\"'s'`"


def test_a_home_or_checkout_one_folder_below_the_root_is_made_private(forge, monkeypatch):
    """A home such as `/root`, or a checkout right under the filesystem root, is hidden; the root itself never is."""
    top = Path(os.path.abspath(os.sep))
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(top / "solohome"))
    text = " ".join((top / name).as_posix() for name in ("solohome/notes.txt", "solorepo/src", "etc/hosts"))
    assert forge.review_packet._private(text, top / "solorepo") == f"~/notes.txt ./src {(top / 'etc/hosts').as_posix()}"


def test_packet_is_stable_across_the_statement_that_covers_it(forge, tmp_path):
    repo = finished(forge, tmp_path)
    assert packet(forge, repo)[0] == 0
    commit(repo, "packet")
    code, result = run(forge, "attest-build", "--planning-dir", str(repo / PLAN), "--target-dir", str(repo))
    assert code == 0, result
    commit(repo, "statement")
    assert packet(forge, repo)[0] == 0
    assert git(repo, "status", "--porcelain") == ""  # building again after the statement changes nothing
    code, result = run(forge, "attest-verify", "--target-dir", str(repo), "--statement", str(repo / STATEMENT))
    assert code == 0, result
    (repo / "src/labels.py").write_text(LABELS + "# edited\n", encoding="utf-8")
    code, result = packet(forge, repo)
    assert code == 1 and result["error_code"] == "stale-integration", result


def test_packet_refuses_without_an_integration_run_or_readable_records(forge, tmp_path):
    bare = new_repository(tmp_path / "bare")
    code, result = packet(forge, bare)
    assert code == 1 and result["error_code"] == "no-integration", result
    (bare / PLAN / "status.json").write_text(json.dumps({"mode": "state-first"}), encoding="utf-8")
    code, result = packet(forge, bare)
    assert code == 1 and result["error_code"] == "state-first", result
    repo = finished(forge, tmp_path)
    code, result = run(forge, "review-packet", "--planning-dir", str(repo / "planning/feautre"),
                       "--target-dir", str(repo))
    assert code == 1 and result["error_code"] == "missing-plan", result
    assert not (repo / "planning/feautre").exists()  # a stray folder would read as a source edit and stale integration
    saved = repo / RECORDS / "exhibits.json"
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text(json.dumps({"version": 1, "kind": "nicodeen-runtime-exhibits",
                                 "exhibits": [{"name": "../x.png"}]}), encoding="utf-8")
    code, result = packet(forge, repo)
    assert code == 1 and result["error_code"] == "invalid-record" and "exhibit record" in result["error"], result
    assert not (repo / RECORDS / "review-packet.md").exists()


def test_a_record_that_no_longer_holds_is_not_counted(forge, tmp_path):
    repo = finished(forge, tmp_path)
    contract = repo / PLAN / "sections" / f"{SECTION}.md"
    # Changed after the section's record.
    contract.write_text(contract.read_text(encoding="utf-8") + "\nLabels keep inner spaces.\n", encoding="utf-8")
    check(forge, repo, 0)  # integration again, so only the record is out of date
    assert packet(forge, repo)[0] == 0
    text = body(repo)
    assert any(line.startswith("- section-01-normalize's record no longer holds: ")
               for line in part(text, "Needs human eyes")), text
    verified = part(text, "Machines verified")
    assert "- Sections passing on a captured run: 0 of 1." in verified
    assert "- Sections with a captured failing run before passing: 0 of 1." in verified


@pytest.mark.parametrize("pre_gate", [False, True])
def test_a_capture_that_is_no_verdict_is_no_failing_run(forge, tmp_path, pre_gate):
    """The section stands on its waiver, or on its pre-gate record, and the packet says which."""
    def passed_with_escaped_children(repo):
        check(forge, repo, 125, "--section", SECTION)  # as child_process reports a pass whose children escaped

    repo = finished(forge, tmp_path, extra=passed_with_escaped_children, red=False)
    if pre_gate:
        as_pre_gate(repo)
        commit(repo, "record from before the red-run gate")
    assert packet(forge, repo)[0] == 0
    text = body(repo)
    eyes = part(text, "Needs human eyes")
    kind, reason = WAIVER
    assert (f"- {SECTION} has no captured failing run before its passing run; it was recorded before red runs were "
            "required." if pre_gate else f"- {SECTION} waives its red run (`{kind}`) on the builder's word: `{reason}`") in eyes
    assert "- Sections with a captured failing run before passing: 0 of 1." in part(text, "Machines verified")
    row = next(line for line in text.splitlines() if line.startswith("| REQ-001 |"))
    assert row.endswith(f"| {'none' if pre_gate else f'waived (`{kind}`)'} | none | none |"), row


@pytest.mark.parametrize(("waiver", "kind", "reason"), [
    ({"kind": "config"}, "`config`", "unreadable"),
    ("config", "unreadable", "unreadable"),
    ({"kind": 5, "reason": 5}, "unreadable", "unreadable"),
    ({"kind": "<b>con|fig</b>", "reason": "Fixture settings only"}, "`<b>con|fig</b>`", "`Fixture settings only`"),
])
def test_a_waiver_its_record_garbles_is_shown_as_unreadable(forge, tmp_path, waiver, kind, reason):
    """The packet renders records that no longer hold, so a garbled waiver is reported, never a traceback."""
    repo = finished(forge, tmp_path, red=False)
    path = repo / PLAN / "implementation/zagrosi_implement_state.json"
    saved = json.loads(path.read_text())
    saved["completed_sections"][SECTION]["red_waiver"] = waiver
    path.write_text(json.dumps(saved, indent=2, sort_keys=True) + "\n")
    commit(repo, "garbled waiver")
    code, result = packet(forge, repo)
    assert code == 0 and result["success"], result
    text = body(repo)
    eyes = part(text, "Needs human eyes")
    assert any(line.startswith(f"- {SECTION}'s record no longer holds: ") for line in eyes), eyes
    assert f"- {SECTION} waives its red run ({kind}) on the builder's word: {reason}" in eyes, eyes
    row = next(line for line in text.splitlines() if line.startswith("| REQ-001 |"))
    assert "<b>" not in row.replace("`<b>con\\|fig</b>`", ""), row


def test_needs_human_eyes_puts_unproven_lines_first(forge, tmp_path):
    def skipped_test(repo):
        (repo / "tests").mkdir()
        (repo / "tests/test_labels.py").write_text(SKIPPED, encoding="utf-8")

    repo = finished(forge, tmp_path, second=True, extra=skipped_test)
    planning = repo / PLAN
    (tmp_path / "lcov.info").write_text(LCOV, encoding="utf-8")
    base = git(repo, "rev-list", "--max-parents=0", "HEAD")
    code, result = run(forge, "review-map", "--planning-dir", str(planning), "--target-dir", str(repo), "--base", base,
                       "--coverage", str(tmp_path / "lcov.info"))
    assert code == 0, result
    flags = run(forge, "integrity-scan", "--planning-dir", str(planning), "--target-dir", str(repo))[1]["flags"]
    flag = next(item for item in flags if item["kind"] == "test-skip")
    code, result = run(forge, "integrity-scan", "--planning-dir", str(planning), "--target-dir", str(repo),
                       "--justify", flag["id"], "The fixture skips it on purpose")
    assert code == 0, result
    report = repo / RECORDS / "whole-change-review.md"
    report.write_text("1. `high` `src/labels.py:3`: returns  upper case.\n   - Quote: `return value.upper()`\n"
                      "- Reviewed: all.\n", encoding="utf-8")
    run(forge, "review-findings", "check", "--report", str(report), "--planning-dir", str(planning),
        "--target-dir", str(repo))
    code, result = packet(forge, repo)
    assert code == 0, result
    text = body(repo)
    eyes = part(text, "Needs human eyes")
    assert eyes[0].startswith("- Unproven: `src/labels.py:3`") and eyes[1].startswith("- Weak: `src/labels.py:"), eyes
    assert ("- Finding F1 of `whole-change-review.md` (high, `src/labels.py:3`) unsupported: quote-not-found: "
            "`returns  upper case.`") in eyes  # the reviewer's spacing, as written
    assert ("- Integrity flag `test-skip` at `tests/test_labels.py:4`: justified: "
            "`The fixture skips it on purpose`") in eyes
    assert ("- section-02-consumer waives its red run (`config`) on the builder's word: `Fixture settings only`" in eyes
            and NO_REVIEW not in eyes)
    saved = json.loads((repo / RECORDS / "review-map.json").read_text(encoding="utf-8"))
    summary = saved["summary"]
    verified = part(text, "Machines verified")
    assert verified[1:] == [
        "- Sections passing on a captured run: 2 of 2.",
        "- Sections with a captured failing run before passing: 1 of 2.",
        (f"- Review map: {summary['proven']} of {summary['measured']} changed lines proven by "
         f"{saved['coverage']['source']} coverage."),
        "- Integrity scan: 1 flag, 0 unjustified.",
        "- Review findings as checked: 0 supported, 1 unsupported, 0 confirmed across 1 checked review."]
    counts = next(entry for entry in saved["files"] if entry["path"] == "src/labels.py")["ranges"]
    lines = {status: sum(item["lines"] for item in counts if item["status"] == status)
             for status in ("proven", "weak", "unproven")}
    assert "| Requirement | Sections | Files (proven/weak/unproven lines) | Passing run |" in text
    row = next(line for line in text.splitlines() if line.startswith("| REQ-001 |"))
    assert "`src/labels.py` ({proven}/{weak}/{unproven})".format(**lines) in row
    assert "section-02-consumer: waived (`config`)" in text
    assert f"- Review map: `{RECORDS}/review-map.md`." in part(text, "Evidence links")
    code, result = run(forge, "review-findings", "confirm", "--report", str(report), "--planning-dir", str(planning),
                       "--target-dir", str(repo), "--finding", "F1", "--", sys.executable, "-c",
                       "print(21 * 2); raise SystemExit(3)")
    assert code == 0 and result["status"] == "confirmed", result
    assert packet(forge, repo)[0] == 0
    text = body(repo)
    line = next(line for line in part(text, "Needs human eyes") if line.startswith("- Finding F1 "))
    assert line.startswith("- Finding F1 of `whole-change-review.md` (high, `src/labels.py:3`) confirmed by `"), line
    assert line.endswith(" -c 'print(21 * 2); raise SystemExit(3)'`, which exited 3 after printing `42`: "
                         "`returns  upper case.`"), line  # quoted as a shell takes it, with what the check printed
    assert "- Review findings as checked: 0 supported, 0 unsupported, 1 confirmed across 1 checked review." in text
    report.write_text(report.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert packet(forge, repo)[0] == 0
    text = body(repo)
    eyes = part(text, "Needs human eyes")
    assert "- The review `whole-change-review.md` changed since its check; check it again." in eyes
    assert NO_REVIEW in eyes
    assert not any(line.startswith("- Finding ") for line in eyes) and "Review findings as checked:" not in text


def test_exhibits_are_listed_apart_and_verify_nothing(forge, tmp_path):
    repo = finished(forge, tmp_path)
    evidence = evidence_folder(tmp_path, {"home.png": PNG, "run.log": b"Opened the page.\n", "gone.png": PNG})
    record_exhibits(forge, repo, evidence, "home.png", "run.log", "gone.png")
    (evidence / "run.log").write_text("Edited later.\n", encoding="utf-8")
    (evidence / "gone.png").unlink()
    code, result = packet(forge, repo)
    assert code == 0 and result["exhibits_not_here"] == ["E2 run.log (changed)", "E3 gone.png (missing)"], result
    assert "Exhibits not here: E2 run.log (changed), E3 gone.png (missing)" in forge.output.format_pretty(result)
    text = body(repo)
    rows = part(text, "Runtime exhibits (non-verifying)")
    assert rows[0] == forge.review_packet.NON_VERIFYING and "verify nothing" in rows[0]
    folder = forge.exhibits.home_relative(evidence.resolve())
    head, digest = git(repo, "rev-parse", "HEAD")[:12], hashlib.sha256(PNG).hexdigest()[:12]
    assert (f"| E1 `home.png` | screenshot | REQ-001 | `{head}` | `{digest}` | same sources | not scanned | "
            f"here: `{folder}/home.png` |") in rows
    assert any(row.startswith("| E2 `run.log` | transcript |") and row.endswith("| scanned | changed |")
               for row in rows)
    assert any(row.startswith("| E3 `gone.png` |") and row.endswith("| not scanned | missing |") for row in rows)
    eyes = part(text, "Needs human eyes")
    assert (f"- Exhibit E1 `home.png` (screenshot, REQ-001): view it at `{folder}/home.png`; "
            "it verifies nothing.") in eyes
    assert ("- Exhibit E2 `run.log` changed since it was recorded; record it again if the new file is what the tester "
            "saw. Bundles leave it out.") in eyes
    assert f"- Exhibit E3 `gone.png` is missing from `{folder}`; bundles leave it out." in eyes
    assert forge.verification.integration_report(repo / PLAN, repo)["success"] is True


def test_exhibit_sources_say_what_was_compared(forge, tmp_path):
    repo = finished(forge, tmp_path)
    evidence = evidence_folder(tmp_path, {"old.png": PNG, "edited.png": PNG})
    first = git(repo, "rev-list", "--max-parents=0", "HEAD")
    code, result = run(forge, "usertest-exhibit", "--planning-dir", str(repo / PLAN), "--target-dir", str(repo),
                       "--evidence-dir", str(evidence), "--file", "old.png", "--req", "REQ-001", "--commit", first)
    assert code == 0, result
    (repo / "src/labels.py").write_text(LABELS + "# tried\n", encoding="utf-8")
    record_exhibits(forge, repo, evidence, "edited.png")
    (repo / "src/labels.py").write_text(LABELS, encoding="utf-8")  # restored, so integration still holds
    saved = repo / RECORDS / "exhibits.json"
    data = json.loads(saved.read_text(encoding="utf-8"))
    data["exhibits"].append({**data["exhibits"][0], "id": "E3", "name": "far.png", "evidence_dir": "D:\\evidence"})
    saved.write_text(json.dumps(data), encoding="utf-8")
    code, result = packet(forge, repo)
    assert code == 0 and result["exhibits_not_here"] == ["E3 far.png (missing)"], result
    rows = part(body(repo), "Runtime exhibits (non-verifying)")
    assert any(row.startswith("| E1 `old.png` |") and "| commit only |" in row for row in rows), rows
    assert any(row.startswith("| E2 `edited.png` |") and " with uncommitted edits | " in row
               and "| other sources |" in row for row in rows), rows
    assert any(row.startswith("| E3 `far.png` |") and row.endswith("| missing |") for row in rows), rows
    item = {**data["exhibits"][1], "evidence_dir": forge.exhibits.home_relative(evidence.resolve())}
    shown = forge.review_packet._exhibit_rows({"exhibits": [(item, evidence / item["name"], "here")]}, None, None)
    assert "| not compared |" in shown[-1], shown  # integration passed on manual evidence: no digest to compare


def test_bundle_copies_checked_exhibits_outside_the_repository(forge, tmp_path):
    repo = finished(forge, tmp_path)
    evidence = evidence_folder(tmp_path, {"home.png": PNG, "run.log": b"Opened the page.\n", "my shot (1).png": PNG})
    record_exhibits(forge, repo, evidence, "home.png", "run.log", "my shot (1).png")
    share = tmp_path / "share"
    code, result = packet(forge, repo, "--bundle", str(share))
    copies = ["exhibits/E1-home.png", "exhibits/E2-run.log", "exhibits/E3-my-shot-1-.png"]
    assert code == 0 and result["bundle"]["exhibits"] == copies, result
    assert result["bundle"]["unscanned"] == ["E1 home.png", "E3 my shot (1).png"]
    assert "Unscanned: E1 home.png, E3 my shot (1).png\nNothing was uploaded" in forge.output.format_pretty(result)
    assert (share / copies[0]).read_bytes() == PNG == (share / copies[2]).read_bytes()
    assert (share / copies[1]).read_text(encoding="utf-8") == "Opened the page.\n"
    shared = (share / "review-packet.md").read_text(encoding="utf-8")
    assert re.findall(r"\]\(([^)]+)\)", shared) == copies and str(tmp_path) not in shared
    if os.name == "posix":  # the copies are as private as the records they come from
        modes = {path.relative_to(share).as_posix(): path.stat().st_mode & 0o777 for path in [share, *share.rglob("*")]}
        assert modes == {".": 0o700, "exhibits": 0o700, "review-packet.md": 0o600, **dict.fromkeys(copies, 0o600)}
    (tmp_path / "empty").mkdir()
    folders = [repo / "share", share, ""]
    try:
        (tmp_path / "link").symlink_to(tmp_path / "empty", target_is_directory=True)
        folders.append(tmp_path / "link")
    except OSError:  # Windows without the right to create links
        pass
    reasons = ["outside the repository", "holds exhibits, review-packet.md;", "Name the folder", "is a link"]
    for folder, reason in zip(folders, reasons, strict=False):  # inside the repository, not empty, blank, or a link
        code, result = packet(forge, repo, "--bundle", str(folder))
        assert code == 1 and result["error_code"] == "invalid-bundle" and reason in result["error"], (folder, result)
    assert not (repo / "share").exists() and not any((tmp_path / "empty").iterdir())
    (evidence / "run.log").write_text("Edited later.\n", encoding="utf-8")
    code, result = packet(forge, repo, "--bundle", str(tmp_path / "changed"))
    assert code == 0 and result["exhibits_not_here"] == ["E2 run.log (changed)"], result
    copied = sorted(path.name for path in (tmp_path / "changed/exhibits").iterdir())
    assert copied == ["E1-home.png", "E3-my-shot-1-.png"]
    assert "| scanned | changed |" in (tmp_path / "changed/review-packet.md").read_text(encoding="utf-8")


def test_bundle_refusals_and_failures_leave_nothing_behind(forge, tmp_path, monkeypatch):
    repo = finished(forge, tmp_path)
    evidence = evidence_folder(tmp_path, {"home.png": PNG, "run.log": b"Opened the page.\n"})
    record_exhibits(forge, repo, evidence, "home.png", "run.log")
    with monkeypatch.context() as patch:  # an exhibit recorded before the scan knew this kind of secret
        patch.setattr(forge.exhibits, "secret_lines", lambda _: [])
        (evidence / "token.log").write_text(f"GET /api\n{TOKEN}\n", encoding="utf-8")
        record_exhibits(forge, repo, evidence, "token.log")
    code, result = packet(forge, repo, "--bundle", str(tmp_path / "new/nested/secret"))
    assert code == 1 and result["error_code"] == "exhibit-secret" and TOKEN not in json.dumps(result), result
    assert not (tmp_path / "new").exists()  # nor the parent folders it made
    assert (repo / RECORDS / "review-packet.md").is_file()  # the packet comes first and stays current
    (evidence / "token.log").unlink()
    gather = forge.review_packet.gather

    def edited_while_bundled(*args):
        data = gather(*args)
        (evidence / "run.log").write_text("Edited while bundled.\n", encoding="utf-8")
        return data

    with monkeypatch.context() as patch:
        patch.setattr(forge.review_packet, "gather", edited_while_bundled)
        code, result = packet(forge, repo, "--bundle", str(tmp_path / "racing"))
    assert code == 1 and result["error_code"] == "exhibit-changed", result
    write, staged = forge.storage.write_bytes, []

    def full_disk(path, content):
        if path.is_relative_to(tmp_path) and path.relative_to(tmp_path).parts[0].startswith(".full."):
            staged.append(path)
            if len(staged) == 2:
                raise OSError(28, "No space left on device")
        write(path, content)

    (evidence / "home2.png").write_bytes(PNG)
    record_exhibits(forge, repo, evidence, "home2.png")
    with monkeypatch.context() as patch:
        patch.setattr(forge.storage, "write_bytes", full_disk)
        code, result = packet(forge, repo, "--bundle", str(tmp_path / "full"))
    assert code == 1 and result["error_code"] == "invalid-bundle" and "No space left" in result["error"], result
    assert len(staged) == 2
    for name in ("racing", "full"):
        assert not (tmp_path / name).exists(), name
    assert [path.name for path in tmp_path.iterdir() if path.name.startswith(".")] == []  # no staging folder left


@pytest.mark.parametrize("failures", [1, 2])
def test_a_folder_that_cannot_be_replaced_is_swapped_or_kept(forge, tmp_path, monkeypatch, failures):
    """Windows cannot replace a folder: the empty one goes first, and comes back if the move still fails."""
    repo = finished(forge, tmp_path)
    record_exhibits(forge, repo, evidence_folder(tmp_path, {"home.png": PNG}), "home.png")
    (tmp_path / "empty").mkdir()
    replace, moves = os.replace, []

    def windows_replace(source, destination):
        if Path(source).name.startswith(".empty."):
            moves.append(destination)
            if len(moves) <= failures:
                raise PermissionError(13, "Access is denied")
        replace(source, destination)

    monkeypatch.setattr(os, "replace", windows_replace)
    code, result = packet(forge, repo, "--bundle", str(tmp_path / "empty"))
    assert len(moves) == 2 and (code == 0) == (failures == 1), result
    assert sorted(path.name for path in (tmp_path / "empty").iterdir()) == (
        ["exhibits", "review-packet.md"] if failures == 1 else [])
    assert [path.name for path in tmp_path.iterdir() if path.name.startswith(".")] == []


def test_finish_checks_findings_then_builds_the_packet(forge):
    text = (ROOT / "skills/implement/references/finish-review.md").read_text(encoding="utf-8")
    flat = " ".join(text.split())
    assert "review-findings check" in flat and "review-findings confirm" in flat and "disputed as unsupported" in flat
    assert text.index("## Review map") < text.index("## Review packet") < text.index("## Attest")
    parser = forge.cli.build_parser()
    for command in re.findall(r'zagrosi_skills\.py" ((?:review-findings|review-packet) [^\n]+)', text):
        parser.parse_args(shlex.split(command.replace("{check argv}", "pytest -q")))


def test_guide_documents_each_command_refusal_and_limit(forge):
    text = GUIDE.read_text(encoding="utf-8")
    flat = " ".join(text.split())
    parser = forge.cli.build_parser()
    commands = [shlex.split(command) for command in
                re.findall(r'zagrosi_skills\.py" ((?:review-packet|review-findings|usertest-exhibit) [^\n]+)', text)]
    assert {" ".join(argv[:2 if argv[0] == "review-findings" else 1]) for argv in commands} == {
        "review-packet", "review-findings check", "review-findings confirm", "usertest-exhibit"}
    assert [parser.parse_args(argv).bundle for argv in commands if argv[0] == "review-packet"] == [
        None, "~/review-bundles/feature"]
    sources = "".join((ROOT / "scripts/forge" / name).read_text(encoding="utf-8")
                      for name in ("review_findings.py", "exhibits.py", "review_packet.py"))
    # Beside the refusals these modules raise: the codes they return or pass through from the records they read.
    codes = {*re.findall(r'EvidenceError\("([a-z0-9-]+)"', sources), "invalid-record", "not-confirmed",
             "unsupported-plan", "external-plan-file"}
    assert sorted(code for code in codes if f"`{code}`" not in text) == []
    for phrase in ("Exhibits verify nothing", "Keep them outside the repository", "Nothing is uploaded",
                   "disputed as unsupported", "`unscanned`", "no model call and no network", "`exhibits_not_here`",
                   "`output_tail`", "`unread_items`", "The latest run for a finding decides"):
        assert phrase in flat, phrase
    readme, card = ROOT / "README.md", ROOT / "skills/nicodeen/references/lean-route.md"
    assert "](docs/review-packet.md)" in readme.read_text(encoding="utf-8")
    assert "](../../../docs/review-packet.md)" in card.read_text(encoding="utf-8")
    for doc in (GUIDE, readme, card):
        assert broken_links(doc) == [], doc.name
