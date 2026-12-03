"""Proof-weighted review map: line status, ranges, hotspots and rendered forms."""

import hashlib
import json
import os
import sys

import pytest

from forge_test_helpers import ROOT
from runtime_support import load_runtime
from test_compact_plan import make_plan
from test_proof_inputs import git, write


@pytest.fixture(scope="module")
def forge():
    return load_runtime(ROOT / "scripts/zagrosi_skills.py")


BILLING = [
    "def refund(amount, limit):",
    '    """Refund up to the limit.',
    "",
    '    Docstring continues."""',
    "    if amount < limit:",
    "        return amount",
    "    # clamp to the limit",
    "    total = compute(",
    "        amount,",
    "        limit,",
    "    )",
    "    return limit",
    "",
    "def helper():",
    "    return 1",
]
TEXTS = {
    "src/billing.py": BILLING,
    "src/plain.py": ["x = 1", "y = 2"],
    "src/nocov.py": ["a = 1"],
    "tests/test_billing.py": ["def test_limit():", "    assert True"],
    "README.md": ["New docs."],
    "uv.lock": ["version = 1"],
    "src/comment_only.py": ["# note", ""],
}
COVERAGE = {
    "src/billing.py": {"executed": {1, 5, 6, 8, 14}, "missing": {12, 15},
                       "contexts": {8: {"tests/test_billing.py::test_total"}}},
    "src/plain.py": {"executed": {1}, "missing": {2}, "contexts": {}},
}


def change(path, added, kind="added", removed=0, binary=False):
    return {"path": path, "kind": kind, "old_path": None, "added": list(added), "removed": removed, "binary": binary}


CHANGES = [
    change("src/billing.py", range(1, 16)),
    change("src/plain.py", [1, 2]),
    change("src/nocov.py", [1]),
    change("tests/test_billing.py", [1, 2]),
    change("README.md", [1]),
    change("uv.lock", [1]),
    change("logo.png", [], kind="modified", binary=True),
    change("src/old.py", [], kind="deleted", removed=5),
    change("src/comment_only.py", [1, 2], kind="modified", removed=1),
]


def mutant(mutant_id, line, original, mutated, outcome, suite=None, killed_by=(), path="src/billing.py"):
    return {"id": mutant_id, "path": path, "line": line, "end_line": line, "operator": "fixture",
            "original": original, "mutated": mutated, "status": outcome, "outcome": outcome,
            "suite": suite, "killed_by": list(killed_by)}


DIGEST = "c" * 64
MUTATIONS = {
    "tool": "fixture", "paths": {"src/billing.py"}, "snapshot_digest": DIGEST,
    "mutants": [
        mutant("M1", 5, "    if amount < limit:", "    if amount <= limit:", "detected", "normal",
               ["tests/test_billing.py::test_limit"]),
        mutant("M2", 6, "        return amount", "        return None", "undetected"),
        mutant("M3", 15, "    return 1", "    return 0", "detected", "sealed", ["acceptance/test_helper.py::test_one"]),
        mutant("M5", 12, "    return limit", "    return 0", "ignored"),
    ],
}


def build(forge, changes=CHANGES, texts=TEXTS, coverage=COVERAGE, mutations=MUTATIONS, source="integration",
          current_digest=DIGEST):
    return forge.review_map.build("a" * 40, changes, texts.get, coverage, mutations, coverage_source=source,
                                  current_digest=current_digest)


def ranges(result, path):
    entry = next(item for item in result["files"] if item["path"] == path)
    return [(item["start"], item["end"], item["status"], item["lines"]) for item in entry["ranges"]]


def test_classifies_proven_weak_unproven(forge):
    result = build(forge)
    assert ranges(result, "src/billing.py") == [
        (1, 5, "proven", 2),      # docstring lines 2-4 are not code; M1 is detected at 5
        (6, 6, "weak", 1),        # M2 survives
        (8, 11, "proven", 4),     # continuation lines inherit line 8; the file was mutated, nothing to mutate here
        (12, 12, "unproven", 1),  # missed; M5 errored, so it does not count
        (14, 15, "proven", 2),    # line 15 was missed by coverage, but the sealed suite killed M3 there
    ]
    assert ranges(result, "src/plain.py") == [(1, 1, "weak", 1), (2, 2, "unproven", 1)]
    assert ranges(result, "src/nocov.py") == [(1, 1, "unproven", 1)]
    billing = next(item for item in result["files"] if item["path"] == "src/billing.py")
    weak, unproven = billing["ranges"][1], billing["ranges"][3]
    assert [survivor["id"] for survivor in weak["survivors"]] == ["M2"]
    assert "surviv" in weak["reason"] and "no green test" in unproven["reason"]
    assert billing["ranges"][0]["tests"] == ["tests/test_billing.py::test_limit"]
    assert billing["ranges"][2]["tests"] == ["tests/test_billing.py::test_total"]
    assert billing["ranges"][4]["tests"] == ["acceptance/test_helper.py::test_one"]
    plain = next(item for item in result["files"] if item["path"] == "src/plain.py")
    assert "never mutation-tested" in plain["ranges"][0]["reason"]
    nocov = next(item for item in result["files"] if item["path"] == "src/nocov.py")
    assert "missing from coverage" in nocov["ranges"][0]["reason"]
    assert result["summary"] == {"score": 61, "proven": 8, "weak": 2, "unproven": 3, "measured": 13,
                                 "survivors": 1}
    assert result["mutation"] == {"source": None, "loaded": True, "tool": "fixture", "detected": 2, "survived": 1,
                                  "stale": 0, "ignored": 1}


def test_unscored_files_keep_their_reason(forge):
    # A symlink or an undecodable file reads as None; Git never called it binary.
    changes = [*CHANGES, change("src/link.py", [1], kind="typechange", removed=3), change("src/latin1.py", [1, 2])]
    unscored = {item["path"]: item["kind"] for item in build(forge, changes=changes)["unscored"]}
    assert unscored == {"tests/test_billing.py": "tests", "README.md": "prose", "uv.lock": "generated",
                        "logo.png": "binary", "src/old.py": "deleted", "src/comment_only.py": "comments",
                        "src/link.py": "non-text", "src/latin1.py": "non-text"}


def test_stale_snapshot_drops_every_mutant(forge):
    stale = {**MUTATIONS, "snapshot_digest": "b" * 64}
    result = build(forge, mutations=stale)
    assert result["mutation"]["stale"] == 4 and result["mutation"]["detected"] == 0
    statuses = {item[2] for item in ranges(result, "src/billing.py")}
    assert statuses == {"weak", "unproven"}  # covered lines cannot be proven without current mutation evidence
    assert build(forge)["summary"]["proven"] == 8


def test_stale_or_ignored_evidence_never_proves_a_line(forge):
    """Only current mutation evidence proves a line; dropped mutants and unbound results leave covered lines weak."""
    texts = {"src/app.py": ["def f(x):", "    return x + 2", "    total = x"]}
    coverage = {"src/app.py": {"executed": {1, 2, 3}, "missing": set(), "contexts": {}}}

    def mapped(item, digest=DIGEST):
        results = {"tool": None, "paths": {"src/app.py"}, "snapshot_digest": digest, "mutants": [item]}
        return build(forge, changes=[change("src/app.py", [2, 3])], texts=texts, coverage=coverage, mutations=results)

    edited = mutant("M1", 2, "    return x + 1", "    return x - 1", "undetected", path="src/app.py")
    assert ranges(mapped(edited), "src/app.py") == [(2, 3, "weak", 2)]  # stale text: the file changed after the run
    errored = mapped(mutant("M1", 2, "    return x + 2", "    return x - 2", "ignored", path="src/app.py"))
    assert ranges(errored, "src/app.py") == [(2, 2, "weak", 1), (3, 3, "proven", 1)]
    assert "stale or errored" in errored["files"][0]["ranges"][0]["reason"]
    killed = mutant("M1", 2, "    return x + 2", "    return x - 2", "detected", path="src/app.py")
    assert ranges(mapped(killed), "src/app.py") == [(2, 3, "proven", 2)]
    # Without a snapshot, nothing shows line 3 existed when the tool ran: no "nothing to mutate" credit.
    assert ranges(mapped(killed, digest=None), "src/app.py") == [(2, 2, "proven", 1), (3, 3, "weak", 1)]


def test_multi_line_mutant_shows_execution_only_at_its_first_line(forge):
    texts = {"src/app.py": ["def f(x):", "    if x:", "        return 1", "    raise Boom()"]}
    coverage = {"src/app.py": {"executed": {1, 2, 3}, "missing": {4}, "contexts": {}}}
    block = {**mutant("M1", 2, "\n".join(texts["src/app.py"][1:4]), "    pass", "detected", path="src/app.py"),
             "end_line": 4}
    result = build(forge, changes=[change("src/app.py", [2, 3, 4])], texts=texts, coverage=coverage,
                   mutations={"tool": None, "paths": None, "snapshot_digest": None, "mutants": [block]})
    assert ranges(result, "src/app.py") == [(2, 3, "proven", 2), (4, 4, "unproven", 1)]


def test_comment_detection_follows_block_comments(forge):
    texts = {
        "src/wallet.rs": ["/**", " * Debit the wallet.", " */", "fn debit(balance: &mut i64, amount: i64) {",
                          "    *balance -= amount;", "}"],
        "db/report.sql": ["SELECT", "  *", "FROM orders; -- every row"],
    }
    coverage = {"src/wallet.rs": {"executed": {4, 5}, "missing": set(), "contexts": {}}}
    result = build(forge, changes=[change(path, range(1, len(lines) + 1)) for path, lines in texts.items()],
                   texts=texts, coverage=coverage, mutations=None)
    assert ranges(result, "src/wallet.rs") == [(4, 6, "weak", 3)]
    assert ranges(result, "db/report.sql") == [(1, 3, "unproven", 3)]


def test_files_without_changed_code_keep_an_accurate_kind(forge):
    texts = {"src/auth.py": ["x = 1"], "src/renamed.py": ["x = 1"], "src/pkg/__init__.py": [], "bin/run.py": ["x = 1"],
             ".github/workflows/ci.yml": ["    if: github.ref == 'main' || inputs.force"],
             "pyproject.toml": ['version = "1"'], "templates/page.html": ["<p>{{ total }}</p>"]}
    changes = [change("src/auth.py", [], kind="modified", removed=3), change("src/renamed.py", [], kind="renamed"),
               change("src/pkg/__init__.py", []), change("bin/run.py", [], kind="modified"),
               change(".github/workflows/ci.yml", [1]), change("pyproject.toml", [1]),
               change("templates/page.html", [1])]
    coverage = {"templates/page.html": {"executed": {1}, "missing": set(), "contexts": {}}}
    result = build(forge, changes=changes, texts=texts, coverage=coverage, mutations=None)
    assert {item["path"]: item["kind"] for item in result["unscored"]} == {
        "src/auth.py": "removals", "src/renamed.py": "renamed", "src/pkg/__init__.py": "empty",
        "bin/run.py": "mode", ".github/workflows/ci.yml": "unmeasured", "pyproject.toml": "unmeasured"}
    assert ranges(result, "templates/page.html") == [(1, 1, "weak", 1)]  # a report instruments it
    assert [spot["path"] for spot in result["hotspots"]] == ["templates/page.html"]


def test_coverage_that_matches_no_changed_file_is_flagged(forge):
    result = build(forge, coverage={"elsewhere/app.py": {"executed": {1}, "missing": set(), "contexts": {}}})
    assert result["coverage"]["matched_files"] == 0
    assert "No changed code file appears in the coverage reports" in forge.review_map.render_markdown(result)
    assert build(forge)["coverage"]["matched_files"] == 2
    assert "appears in the coverage reports" not in forge.review_map.render_markdown(build(forge))


def test_crlf_line_endings_do_not_make_mutants_stale(forge):
    texts = {"src/app.py": ["value = compute(a)\r"]}
    result = build(forge, changes=[change("src/app.py", [1])], texts=texts,
                   coverage={"src/app.py": {"executed": {1}, "missing": set(), "contexts": {}}},
                   mutations={"tool": None, "paths": None, "snapshot_digest": None,
                              "mutants": [mutant("M1", 1, "value = compute(a)", "value = None", "detected",
                                                 path="src/app.py")]})
    assert ranges(result, "src/app.py") == [(1, 1, "proven", 1)]


def test_empty_and_no_coverage(forge):
    empty = build(forge, changes=[])
    assert empty["summary"] == {"score": None, "proven": 0, "weak": 0, "unproven": 0, "measured": 0, "survivors": 0}
    assert empty["files"] == [] and empty["hotspots"] == []
    assert "No changed code lines" in forge.review_map.render_markdown(empty)
    prose_only = build(forge, changes=[change("README.md", [1])])
    assert prose_only["summary"]["measured"] == 0
    blind = build(forge, coverage=None, mutations=None, source="none")
    assert blind["summary"]["proven"] == blind["summary"]["weak"] == 0
    assert blind["summary"]["unproven"] == blind["summary"]["measured"] == 13
    assert all("no coverage source" in item["reason"] for entry in blind["files"] for item in entry["ranges"])
    assert "No coverage source" in forge.review_map.render_markdown(blind)


def ranked(forge, changes, texts):
    coverage = {path: {"executed": set(), "missing": set(range(1, len(lines) + 1)), "contexts": {}}
                for path, lines in texts.items()}
    return build(forge, changes=changes, texts=texts, coverage=coverage, mutations=None)["hotspots"]


def test_hotspot_ranking(forge):
    texts = {
        "src/payments/refund.py": ["if refund_amount > 0 and ok:", "    pay(refund_amount)"],
        "src/plain.py": [f"v{i} = {i}" for i in range(5)],
        "migrations/0002_approval.sql": ["ALTER TABLE users ADD COLUMN approved INTEGER;"],
        "src/worker.py": ["holder = threading.Lock()"],
        "src/session/AuthToken.py": ["value = 1"],
        "src/author.py": ["authority = author"],
    }
    hotspots = ranked(forge, [change(path, range(1, len(lines) + 1)) for path, lines in texts.items()], texts)
    summary = [(item["path"], item["score"], item["tags"]) for item in hotspots]
    assert summary == [
        ("src/payments/refund.py", 18.0, ["money"]),   # 2 lines x (1 + if/and) x (1 + 2 x money)
        ("src/plain.py", 5.0, []),
        ("migrations/0002_approval.sql", 3.0, ["migrations"]),
        ("src/session/AuthToken.py", 3.0, ["auth"]),
        ("src/worker.py", 3.0, ["concurrency"]),
        ("src/author.py", 1.0, []),
    ]
    assert hotspots[0]["complexity"] == 3 and hotspots[0]["status"] == "unproven"


def test_weak_ranks_below_equal_unproven(forge):
    texts = {"a.py": ["x = 1", "y = 2"], "b.py": ["z = 3"]}
    coverage = {"a.py": {"executed": {1, 2}, "missing": set(), "contexts": {}},
                "b.py": {"executed": set(), "missing": {1}, "contexts": {}}}
    hotspots = build(forge, changes=[change("a.py", [1, 2]), change("b.py", [1])], texts=texts,
                     coverage=coverage, mutations=None)["hotspots"]
    assert [(item["path"], item["status"], item["score"]) for item in hotspots] == [
        ("b.py", "unproven", 1.0), ("a.py", "weak", 1.0)]


@pytest.mark.parametrize(("path", "line", "tags"), [
    ("src/oauth_client.py", "x = 1", ["auth"]),
    ("src/views.py", "check_password(user, raw)", ["auth"]),
    ("src/billing/invoice.py", "x = 1", ["money"]),
    ("db/migrate/20261203_add.rb", "x = 1", ["migrations"]),
    ("src/jobs.py", "with self._mutex:", ["concurrency"]),
    ("src/pay_lock.py", "x = 1", ["concurrency", "money"]),
    ("src/authors.py", "authoritative = authorship", []),
    ("src/metadata.py", "tokenizer = 1", []),
    ("src/views.py", "def signIn(user):", ["auth"]),
    ("src/views.py", "log_in(user)", ["auth"]),
    ("src/fmt.py", "cryptic = 1", []),
])
def test_sensitive_tags_use_whole_tokens(forge, path, line, tags):
    assert forge.review_map.sensitive_tags(path, [line]) == tags


def test_decisions_count_in_any_case(forge):
    spot = ranked(forge, [change("db/query.sql", [1])], {"db/query.sql": ["SELECT CASE WHEN a AND b THEN 1 END"]})[0]
    assert spot["complexity"] == 4  # CASE, WHEN and AND


def test_markdown_json_and_snippet(forge):
    result = build(forge)
    assert json.loads(json.dumps(result)) == result
    text = forge.review_map.render_markdown(result)
    assert "**Proof score: 61%**" in text and "8 proven · 2 weak · 3 unproven of 13 changed code lines" in text
    assert "## Look here first" in text and "### `src/billing.py`" in text
    assert "| 1-5 | proven |" in text and "| 6 | weak |" in text and "| 12 | unproven |" in text
    assert "`tests/test_billing.py::test_limit`" in text
    assert "```diff\n--- src/billing.py:6\n+++ mutant M2\n-        return amount\n+        return None\n```" in text
    assert "## Not scored" in text
    for path in ("tests/test_billing.py", "README.md", "uv.lock", "logo.png", "src/old.py"):
        assert f"`{path}`" in text.split("## Not scored", 1)[1]
    snippet = forge.review_map.pr_snippet(result)
    assert len(snippet.splitlines()) <= 10
    assert "61% proven" in snippet and "1 surviving mutant" in snippet and "`src/billing.py:12`" in snippet


def test_markdown_fences_survive_backticks_in_mutants(forge):
    texts = {"src/app.py": ["s = '```'"]}
    mutations = {"tool": None, "paths": None, "snapshot_digest": None,
                 "mutants": [mutant("M1", 1, "s = '```'", "s = ''", "undetected", path="src/app.py")]}
    result = build(forge, changes=[change("src/app.py", [1])], texts=texts,
                   coverage={"src/app.py": {"executed": {1}, "missing": set(), "contexts": {}}}, mutations=mutations)
    text = forge.review_map.render_markdown(result)
    assert "````diff\n--- src/app.py:1\n+++ mutant M1\n-s = '```'\n+s = ''\n````" in text


LCOV = "TN:test_refund\nSF:src/billing.py\nDA:1,1\nDA:2,1\nDA:3,0\nDA:4,1\nend_of_record\n"
# A coverage command that checks its environment and that stale reports are gone, then writes lcov.
COVER = ("import os, pathlib, sys; folder = pathlib.Path(sys.argv[1]); "
         "assert os.environ['FORGE_COVERAGE_DIR'] == str(folder); "
         "assert os.environ['COVERAGE_FILE'] == str(folder / '.coverage'); "
         "assert not any(folder.iterdir()); (folder / 'lcov.info').write_text(sys.argv[2])")


@pytest.fixture
def project(tmp_path):
    planning = make_plan(tmp_path / "plan")
    target = tmp_path / "repo"
    target.mkdir()
    git(target, "init", "-q")
    write(target, "src/billing.py", "def refund(amount):\n    return amount\n")
    git(target, "add", "-A")
    git(target, "commit", "-qm", "base")
    write(target, "src/billing.py", "def refund(amount):\n    if amount < 0:\n        raise ValueError(amount)\n"
                                    "    return amount\n")
    return planning, target, git(target, "rev-parse", "HEAD").strip()


def cli(forge, capsys, *args):
    code = forge.entrypoint.main([str(arg) for arg in args])
    return code, json.loads(capsys.readouterr().out)


def integrate(forge, capsys, project, script="pass", *options):
    planning, target, _ = project
    code, result = cli(forge, capsys, "implement-verify", "--planning-dir", planning, "--target-dir", target,
                       *options, "--", sys.executable, "-c", script)
    assert code == 0, result


def review(forge, capsys, project, *args):
    planning, target, base = project
    return cli(forge, capsys, "review-map", "--planning-dir", planning, "--target-dir", target, "--base", base, *args)


def test_command_saves_records_and_keeps_receipts_current(forge, capsys, project, tmp_path):
    planning, target, _ = project
    report = tmp_path / "reports/lcov.info"
    integrate(forge, capsys, project, f"import pathlib; report = pathlib.Path({str(report)!r}); "
                                      f"report.parent.mkdir(); report.write_text({LCOV!r})")
    killed = {"id": "M1", "path": "src/billing.py", "line": 2, "operator": "compare", "original": "    if amount < 0:",
              "mutated": "    if amount <= 0:", "status": "killed", "suite": "sealed",
              "killed_by": ["acceptance/test_refund.py::test_negative"]}
    (planning / "implementation/verification/mutation.json").write_text(json.dumps(
        {"version": 1, "kind": "forge-mutation-results", "tool": "fixture", "mutants": [killed]}))
    code, result = review(forge, capsys, project, "--coverage", report)
    assert code == 0, result
    assert result["coverage"] == "integration"
    assert result["summary"] == {"score": 50, "proven": 1, "weak": 0, "unproven": 1, "measured": 2, "survivors": 0}
    folder = planning / "implementation/code_review"
    saved = json.loads((folder / "review-map.json").read_text())
    assert saved["summary"] == result["summary"] and saved["base"] == project[2]
    assert saved["coverage"]["matched_files"] == 1 and [item["format"] for item in saved["coverage"]["reports"]] == ["lcov"]
    assert saved["mutation"]["source"].endswith("mutation.json") and saved["mutation"]["detected"] == 1
    assert "**Proof score: 50%**" in (folder / "review-map.md").read_text()
    assert len((folder / "review-map-pr.md").read_text().splitlines()) <= 10
    assert forge.verification.integration_report(planning, target)["success"]
    os.utime(report, (0, 0))  # a report from before the capture proves nothing about that run
    assert review(forge, capsys, project, "--coverage", report)[1]["coverage"] == "supplied"


def test_coverage_command_capture(forge, capsys, project):
    planning, target, _ = project
    index = planning / "sections/index.md"
    command = json.dumps([sys.executable, "-c", COVER, "{coverage_dir}", LCOV])
    index.write_text(index.read_text().replace("END_PROJECT_CONFIG", f"coverage_command: {command}\nEND_PROJECT_CONFIG"))
    integrate(forge, capsys, project, "pass", "--allowance-seconds", "600")
    allowance = planning / "implementation/verification/allowance.json"
    spent = json.loads(allowance.read_text())["measured_seconds"]
    stale = planning / "implementation/code_review/coverage/old.info"
    stale.parent.mkdir(parents=True)
    stale.write_text(LCOV.replace("DA:3,0", "DA:3,1"))
    code, result = review(forge, capsys, project)
    assert code == 0, result
    assert result["coverage"] == "captured" and result["summary"]["unproven"] == 1  # the stale report claimed line 3
    coverage = json.loads((planning / "implementation/code_review/review-map.json").read_text())["coverage"]
    assert coverage["exit_code"] == 0 and coverage["seconds"] >= 0
    assert coverage["command"][3].endswith("implementation/code_review/coverage")
    assert [item["format"] for item in coverage["reports"]] == ["lcov"]
    assert json.loads(allowance.read_text())["measured_seconds"] > spent  # the coverage run is charged
    code, result = review(forge, capsys, project, "--", sys.executable, "-c", "raise SystemExit(1)")
    assert code == 1 and "exit code 1" in result["error"]
    code, result = review(forge, capsys, project, "--", sys.executable, "-c", "open('stray.py', 'w').write('x = 1')")
    assert code == 1 and "changed source inputs" in result["error"]


def test_command_refusals(forge, capsys, project, tmp_path):
    planning, target, _ = project

    def refused(*args, message, base=None):
        code, result = (cli(forge, capsys, "review-map", "--planning-dir", planning, "--target-dir", target,
                            "--base", base, *args) if base else review(forge, capsys, project, *args))
        assert code == 1 and result["success"] is False and message in result["error"], result

    refused(message="needs a current passing integration receipt")
    integrate(forge, capsys, project)
    refused(base="no-such-ref", message="Unknown base commit")
    refused("--coverage", tmp_path / "lcov.info", "--", "true", message="not both")
    refused("pytest", message="Separate the coverage command with --")
    write(target, "src/billing.py", "changed = True\n")
    refused(message="needs a current passing integration receipt")
    index = planning / "sections/index.md"
    index.write_text(index.read_text().replace("END_PROJECT_CONFIG", "coverage_command: pytest --cov\nEND_PROJECT_CONFIG"))
    refused(message="coverage_command must be a JSON array")
    (planning / "status.json").write_text('{"mode": "state-first"}')
    refused(message="state-first")


def test_attestation_summary_binds_current_map(forge, capsys, project):
    planning, target, base = project
    assert forge.review_map.attestation_summary(planning, target) is None
    integrate(forge, capsys, project)
    assert review(forge, capsys, project)[0] == 0
    path = planning / "implementation/code_review/review-map.json"
    assert forge.review_map.attestation_summary(planning, target) == {
        "version": 1, "kind": "forge-review-map-summary", "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "base": base, "source_digest": json.loads(path.read_text())["source_digest"], "score": 0,
        "lines": {"proven": 0, "weak": 0, "unproven": 2, "measured": 2}, "mutants": {"detected": 0, "survived": 0},
        "coverage": "none",
        "hotspots": [{"path": "src/billing.py", "start": 2, "end": 3, "status": "unproven", "tags": ["money"]}]}
    write(target, "src/billing.py", "def refund(amount):\n    return abs(amount)\n")
    assert forge.review_map.attestation_summary(planning, target) is None
    path.write_text("{}")
    with pytest.raises(ValueError, match="Malformed review map"):
        forge.review_map.attestation_summary(planning, target)
