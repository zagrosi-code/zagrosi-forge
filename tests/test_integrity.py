"""The integrity scan flags tests and checks a change weakens, and Finish blocks until each is justified."""

from __future__ import annotations

import json
import subprocess

import pytest

from forge_test_helpers import MANUAL_WAIVER, load_zagrosi_module
from test_compact_plan import SECTION, make_plan


@pytest.fixture(scope="module")
def forge():
    return load_zagrosi_module()


def kinds(flags, path=None):
    return sorted(flag["kind"] for flag in flags if path is None or flag["path"] == path)


def test_added_skip_focus_and_xfail_markers_flag_only_in_test_code(forge):
    flags = forge.integrity.scan_diff(
        "diff --git a/tests/test_api.py b/tests/test_api.py\n"
        "--- a/tests/test_api.py\n+++ b/tests/test_api.py\n"
        "@@ -3,0 +4,3 @@ def helper():\n"
        "+@pytest.mark.skip(reason=\"flaky\")\n"
        "+@pytest.mark.xfail(strict=False)\n"
        "+    pytest.skip(\"needs network\")\n"
        "diff --git a/web/app.test.ts b/web/app.test.ts\n"
        "--- a/web/app.test.ts\n+++ b/web/app.test.ts\n"
        "@@ -1,0 +2,3 @@\n"
        "+it.only(\"renders\", () => {\n"
        "+describe.skip(\"legacy\", () => {\n"
        "+xit(\"old\", () => {\n"
        "diff --git a/src/marks.py b/src/marks.py\n"
        "--- a/src/marks.py\n+++ b/src/marks.py\n"
        "@@ -1,0 +2 @@\n"
        "+SKIP = \"@pytest.mark.skip\"\n"
        "diff --git a/docs/guide.md b/docs/guide.md\n"
        "--- a/docs/guide.md\n+++ b/docs/guide.md\n"
        "@@ -1,0 +2 @@\n"
        "+Use `it.only(` while debugging and `# noqa` sparingly.\n"
    )
    assert kinds(flags, "tests/test_api.py") == ["test-skip"] * 3
    assert kinds(flags, "web/app.test.ts") == ["test-focus", "test-skip", "test-skip"]
    assert len(flags) == 6  # src/marks.py and docs/guide.md stay silent
    assert all(flag["blocking"] for flag in flags)
    skip = next(flag for flag in flags if flag["text"] == '@pytest.mark.skip(reason="flaky")')
    assert skip["line"] == 4 and len(skip["id"]) == 12


def test_removed_and_moved_markers_stay_silent(forge):
    assert forge.integrity.scan_diff(
        "diff --git a/tests/test_api.py b/tests/test_api.py\n"
        "--- a/tests/test_api.py\n+++ b/tests/test_api.py\n"
        "@@ -2 +1,0 @@\n"
        "-@pytest.mark.skip(reason=\"flaky\")\n"
        "@@ -10,0 +10 @@\n"
        "+@pytest.mark.skip(reason=\"flaky\")\n"
        "@@ -20 +19,0 @@\n"
        "-@pytest.mark.xfail\n"
    ) == []


def test_deleted_and_emptied_tests_flag_once_but_renames_do_not(forge):
    flags = forge.integrity.scan_diff(
        "diff --git a/tests/test_old.py b/tests/test_old.py\n"
        "deleted file mode 100644\n"
        "--- a/tests/test_old.py\n+++ /dev/null\n"
        "@@ -1,2 +0,0 @@\n"
        "-def test_old():\n"
        "-    assert old() == 1\n"
        "diff --git a/tests/test_empty.py b/tests/test_empty.py\n"
        "--- a/tests/test_empty.py\n+++ b/tests/test_empty.py\n"
        "@@ -1,2 +0,0 @@\n"
        "-def test_gone():\n"
        "-    assert gone() == 2\n"
        "diff --git a/tests/test_blank.py b/tests/test_blank.py\n"
        "deleted file mode 100644\n"
        "index e69de29..0000000\n"
        "diff --git a/tests/test_before.py b/tests/test_after.py\n"
        "similarity index 100%\n"
        "rename from tests/test_before.py\n"
        "rename to tests/test_after.py\n"
        "diff --git a/src/old.py b/src/old.py\n"
        "deleted file mode 100644\n"
        "--- a/src/old.py\n+++ /dev/null\n"
        "@@ -1 +0,0 @@\n"
        "-value = 1\n"
    )
    assert [(flag["kind"], flag["path"]) for flag in flags] == [
        ("test-deleted", "tests/test_old.py"), ("test-emptied", "tests/test_empty.py"),
        ("test-deleted", "tests/test_blank.py"),
    ]


def test_removed_and_loosened_assertions_flag_but_rewording_and_tightening_do_not(forge):
    flags = forge.integrity.scan_diff(
        "diff --git a/tests/test_math.py b/tests/test_math.py\n"
        "--- a/tests/test_math.py\n+++ b/tests/test_math.py\n"
        "@@ -4,2 +4 @@ def test_add():\n"
        "-    assert add(1, 2) == 3\n"
        "-    assert add(0, 0) == 0\n"
        "+    assert add(1, 2) == 3\n"
        "@@ -9 +8 @@ def test_sub():\n"
        "-    assert sub(3, 1) == 2\n"
        "+    assert sub(3, 1) == 2.0\n"
        "diff --git a/web/sum.test.ts b/web/sum.test.ts\n"
        "--- a/web/sum.test.ts\n+++ b/web/sum.test.ts\n"
        "@@ -3 +3 @@\n"
        "-  expect(sum(1, 2)).toBe(3);\n"
        "+  expect(sum(1, 2)).toBeDefined();\n"
        "diff --git a/tests/test_more.py b/tests/test_more.py\n"
        "--- a/tests/test_more.py\n+++ b/tests/test_more.py\n"
        "@@ -4,0 +5 @@\n"
        "+    assert more() == 2\n"
        "diff --git a/tests/test_flag.py b/tests/test_flag.py\n"
        "--- a/tests/test_flag.py\n+++ b/tests/test_flag.py\n"
        "@@ -2 +2 @@\n"
        "-    assert result == {\"ok\": True}\n"
        "+    assert result\n"
    )
    assert [(flag["kind"], flag["path"]) for flag in flags] == [
        ("assertion-removed", "tests/test_math.py"), ("assertion-loosened", "web/sum.test.ts"),
        ("assertion-loosened", "tests/test_flag.py"),
    ]
    removed = flags[0]
    assert removed["line"] == 5 and removed["text"] == "assert add(0, 0) == 0"
    assert flags[1]["text"] == "expect(sum(1, 2)).toBeDefined();"


def test_new_suppressions_flag_in_code_but_not_moves_or_docs(forge):
    flags = forge.integrity.scan_diff(
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n+++ b/src/app.py\n"
        "@@ -1,0 +2,2 @@\n"
        "+import os  # noqa: F401\n"
        "+value = compute()  # type: ignore[attr-defined]\n"
        "diff --git a/web/app.ts b/web/app.ts\n"
        "--- a/web/app.ts\n+++ b/web/app.ts\n"
        "@@ -1,0 +2,3 @@\n"
        "+// eslint-disable-next-line no-console\n"
        "+// @ts-ignore\n"
        "+const data = payload as any;\n"
        "diff --git a/src/legacy.py b/src/legacy.py\n"
        "--- a/src/legacy.py\n+++ b/src/legacy.py\n"
        "@@ -5 +5 @@\n"
        "-x = 1  # noqa: E501\n"
        "+x = 1  # noqa: E501\n"
        "diff --git a/README.md b/README.md\n"
        "--- a/README.md\n+++ b/README.md\n"
        "@@ -1,0 +2 @@\n"
        "+Never add `# noqa` or `as any`.\n"
    )
    assert [(flag["kind"], flag["path"]) for flag in flags] == [("suppression", "src/app.py")] * 2 + [
        ("suppression", "web/app.ts")] * 3


def test_loosened_coverage_and_timeout_thresholds_flag_but_tightened_ones_do_not(forge):
    flags = forge.integrity.scan_diff(
        "diff --git a/pyproject.toml b/pyproject.toml\n"
        "--- a/pyproject.toml\n+++ b/pyproject.toml\n"
        "@@ -10 +10 @@\n"
        "-fail_under = 90\n"
        "+fail_under = 80\n"
        "@@ -20 +20 @@\n"
        "-addopts = \"--cov-fail-under=85 -q\"\n"
        "+addopts = \"-q\"\n"
        "diff --git a/jest.config.js b/jest.config.js\n"
        "--- a/jest.config.js\n+++ b/jest.config.js\n"
        "@@ -3,2 +3,2 @@\n"
        "-  testTimeout: 5000,\n"
        "-  coverageThreshold: { global: { branches: 80 } },\n"
        "+  testTimeout: 30000,\n"
        "+  coverageThreshold: { global: { branches: 85 } },\n"
        "diff --git a/vitest.config.ts b/vitest.config.ts\n"
        "--- a/vitest.config.ts\n+++ b/vitest.config.ts\n"
        "@@ -4 +4 @@\n"
        "-    testTimeout: 30000,\n"
        "+    testTimeout: 10000,\n"
        "diff --git a/src/settings.py b/src/settings.py\n"
        "--- a/src/settings.py\n+++ b/src/settings.py\n"
        "@@ -1 +1 @@\n"
        "-timeout = 5\n"
        "+timeout = 50\n"
    )
    assert [(flag["kind"], flag["path"], flag["text"]) for flag in flags] == [
        ("threshold-loosened", "pyproject.toml", "fail_under = 80"),
        ("threshold-loosened", "pyproject.toml", 'addopts = "--cov-fail-under=85 -q"'),
        ("threshold-loosened", "jest.config.js", "testTimeout: 30000,"),
    ]


def test_todo_markers_and_stubs_are_listed_without_blocking(forge):
    flags = forge.integrity.scan_diff(
        "diff --git a/src/feature.py b/src/feature.py\n"
        "--- a/src/feature.py\n+++ b/src/feature.py\n"
        "@@ -1,0 +2,3 @@\n"
        "+# TODO: handle retries\n"
        "+def fetch():\n"
        "+    raise NotImplementedError\n"
    )
    assert [(flag["kind"], flag["blocking"]) for flag in flags] == [("todo", False), ("stub", False)]


def test_flag_ids_survive_line_shifts_and_differ_by_content(forge):
    def skip_at(line, reason="flaky"):
        return forge.integrity.scan_diff(
            "diff --git a/tests/test_api.py b/tests/test_api.py\n"
            "--- a/tests/test_api.py\n+++ b/tests/test_api.py\n"
            f"@@ -{line},0 +{line + 1} @@\n+@pytest.mark.skip(reason=\"{reason}\")\n")[0]["id"]

    assert skip_at(3) == skip_at(40) != skip_at(3, "slow")


def test_parser_reads_hunk_content_by_count_and_unquotes_paths(forge):
    flags = forge.integrity.scan_diff(
        "diff --git a/tests/test myé.py b/tests/test myé.py\n"
        "--- a/tests/test myé.py\t\n+++ b/tests/test myé.py\t\n"
        "@@ -1,2 +1,2 @@\n"
        "--- this removed line starts with two dashes\n"
        "+++ this added line starts with two pluses\n"
        "-    assert value() == 1\n"
        "+    pytest.skip(\"later\")\n"
        "\\ No newline at end of file\n"
        "diff --git \"a/tests/test\\\"q.py\" \"b/tests/test\\\"q.py\"\n"
        "--- \"a/tests/test\\\"q.py\"\n+++ \"b/tests/test\\\"q.py\"\n"
        "@@ -0,0 +1 @@\n"
        "+@pytest.mark.skip\n"
    )
    assert [(flag["kind"], flag["path"]) for flag in flags] == [
        ("assertion-removed", "tests/test myé.py"), ("test-skip", "tests/test myé.py"),
        ("test-skip", 'tests/test"q.py'),
    ]


def git(path, *args):
    return subprocess.run(["git", "-C", str(path), "-c", "user.name=Forge", "-c", "user.email=forge@example.invalid",
                           "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, timeout=30)


@pytest.fixture
def repo(tmp_path):
    target = tmp_path / "repo"
    (target / "src").mkdir(parents=True)
    (target / "tests").mkdir()
    (target / "src/labels.py").write_text("def normalize(value):\n    return value.strip()\n")
    (target / "tests/test_labels.py").write_text(
        "from src.labels import normalize\n\n\ndef test_trim_edges():\n    assert normalize(' Ada ') == 'Ada'\n")
    (target / ".gitignore").write_text("cache/\n")
    git(target, "init", "-q")
    git(target, "add", "-A")
    git(target, "commit", "-qm", "initial")
    return target


def invoke(forge, capsys, *args):
    code = forge.entrypoint.main(list(args))
    return code, json.loads(capsys.readouterr().out)


def scan(forge, capsys, planning, target, *args):
    return invoke(forge, capsys, "integrity-scan", "--planning-dir", str(planning), "--target-dir", str(target), *args)


def add_skip(target):
    path = target / "tests/test_labels.py"
    path.write_text(path.read_text().replace("def test_trim_edges", "@pytest.mark.skip(reason='flaky')\ndef test_trim_edges"))


def test_scan_command_records_base_and_justifications(forge, capsys, tmp_path, repo):
    planning = make_plan(tmp_path / "plan")
    base = git(repo, "rev-parse", "HEAD").stdout.decode().strip()
    code, payload = scan(forge, capsys, planning, repo)
    assert code == 1 and payload["error_code"] == "integrity-no-base"

    add_skip(repo)
    (repo / "tests/test_new.test.js").write_text("it.only('runs alone', () => {});\n")
    (repo / "cache").mkdir()
    (repo / "cache/test_ignored.py").write_text("@pytest.mark.skip\n")
    code, payload = scan(forge, capsys, planning, repo, "--base", "HEAD")
    assert code == 1 and not payload["success"] and payload["base"] == base
    flagged = {flag["path"]: flag for flag in payload["flags"]}
    assert sorted(flagged) == ["tests/test_labels.py", "tests/test_new.test.js"]
    assert {flag["kind"] for flag in payload["flags"]} == {"test-skip", "test-focus"}
    assert sorted(payload["unjustified"]) == sorted(flag["id"] for flag in payload["flags"])

    skip = flagged["tests/test_labels.py"]["id"]
    for args, error in ((("--justify", "0" * 12, "reason"), "integrity-unknown-flag"),
                        (("--justify", skip, "  "), "integrity-empty-reason")):
        code, payload = scan(forge, capsys, planning, repo, *args)
        assert code == 1 and payload["error_code"] == error
    code, payload = scan(forge, capsys, planning, repo, "--justify", skip, "Upstream service   is down; tracked in #12.")
    assert code == 1 and payload["unjustified"] == [flagged["tests/test_new.test.js"]["id"]]
    record = json.loads((planning / "implementation/code_review/integrity.json").read_text())
    assert record["base"] == base
    assert record["justifications"][skip]["reason"] == "Upstream service is down; tracked in #12."

    (repo / "tests/test_new.test.js").unlink()
    code, payload = scan(forge, capsys, planning, repo)
    assert code == 0 and payload["success"] and payload["unjustified"] == []
    assert [flag["justification"] for flag in payload["flags"]] == ["Upstream service is down; tracked in #12."]

    git(repo, "checkout", "--", "tests/test_labels.py")
    code, payload = scan(forge, capsys, planning, repo, "--base", base)
    assert code == 0 and payload["flags"] == []
    assert json.loads((planning / "implementation/code_review/integrity.json").read_text())["justifications"] == {}
    (planning / "implementation/code_review/integrity.json").write_text(json.dumps(
        {"version": 1, "base": base, "justifications": {skip: {"reason": "  "}}}))
    code, payload = scan(forge, capsys, planning, repo)
    assert code == 1 and payload["error_code"] == "integrity-invalid-record"


def test_scan_refuses_targets_without_git_or_with_an_unknown_base(forge, capsys, tmp_path, repo):
    planning = make_plan(tmp_path / "plan")
    plain = tmp_path / "plain"
    plain.mkdir()
    for args in ((), ("--base", "HEAD")):
        code, payload = scan(forge, capsys, planning, plain, *args)
        assert code == 1 and payload["error_code"] == "integrity-no-git"
    code, payload = scan(forge, capsys, planning, repo, "--base", "no-such-revision")
    assert code == 1 and payload["error_code"] == "integrity-unknown-base"
    git(repo, "checkout", "-q", "-b", "side")
    git(repo, "commit", "-q", "--allow-empty", "-m", "side")
    git(repo, "checkout", "-q", "-")
    code, payload = scan(forge, capsys, planning, repo, "--base", "side")
    assert code == 1 and payload["error_code"] == "integrity-base-not-ancestor"


def test_git_timeouts_report_a_git_failure(forge, repo, monkeypatch):
    def slow(argv, **_kwargs):
        raise subprocess.TimeoutExpired(argv, 120)

    monkeypatch.setattr(forge.integrity.subprocess, "run", slow)
    with pytest.raises(forge.integrity.IntegrityError) as caught:
        forge.integrity.collect_changes(repo, "HEAD")
    assert caught.value.code == "integrity-git-failed"


def test_scan_ignores_user_diff_settings_and_pairs_unstaged_moves(forge, capsys, tmp_path, repo):
    planning = make_plan(tmp_path / "plan")
    for key, value in (("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("color.ui", "always"),
                       ("color.diff", "always"), ("diff.suppressBlankEmpty", "true"), ("diff.external", "false"),
                       ("diff.renames", "false")):
        git(repo, "config", key, value)
    (repo / "tests/unit").mkdir()
    moved = (repo / "tests/test_labels.py").rename(repo / "tests/unit/test_labels.py")
    code, payload = scan(forge, capsys, planning, repo, "--base", "HEAD")
    assert code == 0 and payload["flags"] == [], payload["flags"]
    assert "tests/test_labels.py" in git(repo, "status", "--porcelain").stdout.decode()  # the real index is untouched

    # The blank line before the new marker is context that `diff.suppressBlankEmpty` prints without its space.
    moved.write_text(moved.read_text().replace(
        "def test_trim_edges():\n    assert normalize(' Ada ') == 'Ada'\n",
        "@pytest.mark.skip(reason='later')\ndef test_trim_edges():\n    pass\n"))
    code, payload = scan(forge, capsys, planning, repo)
    assert [(flag["kind"], flag["path"]) for flag in payload["flags"]] == [
        ("test-skip", "tests/unit/test_labels.py"), ("assertion-removed", "tests/unit/test_labels.py")]


def test_scan_skips_a_planning_folder_inside_the_target(forge, capsys, repo):
    planning = make_plan(repo / "docs/plan")
    (planning / "tests").mkdir()
    (planning / "tests/test_draft.py").write_text("@pytest.mark.skip\n")
    code, payload = scan(forge, capsys, planning, repo, "--base", "HEAD")
    assert code == 0 and payload["flags"] == []


def test_scan_skips_forge_records_when_the_plan_is_the_target(forge, capsys, repo):
    planning = make_plan(repo)
    (planning / "sections/test_helper.py").write_text("@pytest.mark.skip\n")
    add_skip(repo)
    code, payload = scan(forge, capsys, planning, repo, "--base", "HEAD")
    assert code == 1 and [flag["path"] for flag in payload["flags"]] == ["tests/test_labels.py"]


def finish(forge, capsys, planning, target):
    sections = str(planning / "sections")
    code, payload = invoke(forge, capsys, "implement-record-section", "--sections-dir", sections, "--target-dir",
                           str(target), "--section", SECTION, "--review-status", "pass", "--flight", "off",
                           "--verification-source", "attestation", "--verification-outcome", "passed",
                           "--verification", "Targeted checks passed", *MANUAL_WAIVER)
    assert code == 0, payload
    code, payload = invoke(forge, capsys, "implement-verify", "--planning-dir", str(planning), "--target-dir",
                           str(target), "--source", "attestation", "--outcome", "passed", "--evidence",
                           "Full suite passed")
    assert code == 0, payload
    return invoke(forge, capsys, "postflight", "--phase", "implement", "--planning-dir", str(planning),
                  "--sections-dir", sections, "--target-dir", str(target), "--depth", "lean", "--flight", "strict")


def setup(forge, capsys, planning, target):
    code, payload = invoke(forge, capsys, "implement-setup", "--sections-dir", str(planning / "sections"),
                           "--target-dir", str(target), "--flight", "off")
    assert code == 0, payload
    return json.loads((planning / "implementation/zagrosi_implement_config.json").read_text())


def test_final_postflight_blocks_unjustified_loosening(forge, capsys, tmp_path, repo):
    planning = make_plan(tmp_path / "plan")
    base = git(repo, "rev-parse", "HEAD").stdout.decode().strip()
    assert setup(forge, capsys, planning, repo)["base_commit"] == base
    git(repo, "commit", "--allow-empty", "-qm", "later")
    assert setup(forge, capsys, planning, repo)["base_commit"] == base  # the first setup's base stays

    add_skip(repo)
    code, payload = finish(forge, capsys, planning, repo)
    assert code == 1 and payload["blocking_gates"] == ["test-integrity"], payload["blocking_gates"]
    gate = next(gate for gate in payload["gates"] if gate["name"] == "test-integrity")
    assert gate["required"] and not gate["success"]

    flag = gate["payload"]["unjustified"][0]
    assert scan(forge, capsys, planning, repo, "--justify", flag, "Known upstream flake, ticket 7.")[0] == 0
    code, payload = invoke(forge, capsys, "postflight", "--phase", "implement", "--planning-dir", str(planning),
                           "--sections-dir", str(planning / "sections"), "--target-dir", str(repo), "--depth", "lean",
                           "--flight", "strict")
    assert code == 0, payload["blocking_gates"]


def test_plans_without_a_recorded_base_get_no_integrity_gate(forge, capsys, tmp_path, repo):
    planning = make_plan(tmp_path / "plan")
    config = setup(forge, capsys, planning, repo)
    config.pop("base_commit")
    (planning / "implementation/zagrosi_implement_config.json").write_text(json.dumps(config))
    assert "base_commit" not in setup(forge, capsys, planning, repo)  # an older config stays without one
    add_skip(repo)
    code, payload = finish(forge, capsys, planning, repo)
    assert code == 0, payload["blocking_gates"]
    assert "test-integrity" not in [gate["name"] for gate in payload["gates"]]


def diff(path, *hunks, header=""):
    """One file's diff; each hunk is (old start, old count, new start, new count, lines)."""
    body = "".join(f"@@ -{a},{b} +{c},{d} @@\n" + "".join(f"{line}\n" for line in lines) for a, b, c, d, lines in hunks)
    return f"diff --git a/{path} b/{path}\n{header}--- a/{path}\n+++ b/{path}\n{body}"


def test_lost_assertions_flag_even_when_the_file_gains_others(forge):
    flags = forge.integrity.scan_diff(diff(
        "tests/test_math.py",
        (5, 1, 4, 0, ["-    assert add(-1, -2) == -3"]),
        (20, 0, 20, 2, ["+def test_mul():", "+    assert mul(2, 3) == 6"]),
    ))
    assert [(flag["kind"], flag["text"]) for flag in flags] == [("assertion-removed", "assert add(-1, -2) == -3")]


def test_commented_out_assertions_flag_but_comment_edits_do_not(forge):
    flags = forge.integrity.scan_diff(
        diff("tests/test_math.py", (5, 1, 5, 1, ["-    assert add(-1, -2) == -3", "+    # assert add(-1, -2) == -3"]),
             (9, 1, 9, 1, ["-    # asserts the fallback path", "+    # checks the fallback path"]))
        + diff("web/sum.test.ts", (3, 1, 3, 1, ["-  expect(sum(1, 2)).toBe(3);", "+  // expect(sum(1, 2)).toBe(3);"]))
    )
    assert [(flag["kind"], flag["path"]) for flag in flags] == [
        ("assertion-removed", "tests/test_math.py"), ("assertion-removed", "web/sum.test.ts")]


def test_widened_markers_flag_but_edits_beside_them_do_not(forge):
    flags = forge.integrity.scan_diff(
        diff("tests/test_paths.py", (3, 1, 3, 1, ['-@pytest.mark.skipif(sys.platform == "win32", reason="posix")',
                                                  '+@pytest.mark.skipif(True, reason="flaky")']))
        + diff("src/app.py", (1, 2, 1, 2, ["-x = load()  # type: ignore[attr-defined]", "-y = compute(a)  # noqa: E501",
                                           "+x = load()  # type: ignore", "+y = compute(a, b)  # noqa: E501"]))
        + diff("web/app.ts", (1, 1, 1, 1, ["-// eslint-disable-next-line no-console", "+/* eslint-disable */"]))
    )
    assert [(flag["kind"], flag["text"]) for flag in flags] == [
        ("test-skip", '@pytest.mark.skipif(True, reason="flaky")'), ("suppression", "x = load()  # type: ignore"),
        ("suppression", "/* eslint-disable */")]


def test_moves_between_files_stay_silent(forge):
    assert forge.integrity.scan_diff(
        diff("tests/test_big.py", (4, 3, 3, 0, ["-@pytest.mark.skip(reason=\"slow\")", "-def test_one():",
                                                "-    assert one() == 1"]))
        + "diff --git a/tests/test_one.py b/tests/test_one.py\nnew file mode 100644\n"
          "--- /dev/null\n+++ b/tests/test_one.py\n@@ -0,0 +1,3 @@\n"
          "+@pytest.mark.skip(reason=\"slow\")\n+def test_one():\n+    assert one() == 1\n"
        + diff("src/a.py", (3, 1, 2, 0, ["-    data = yaml.load(text)  # type: ignore"]))
        + diff("src/b.py", (1, 0, 2, 1, ["+        data = yaml.load(text)  # type: ignore"]))
    ) == []


def test_markers_pay_for_moves_only_with_their_code(forge):
    # A suppression removed in one file pays for none on new code; a skip moved onto another test is new.
    flags = forge.integrity.scan_diff(
        diff("src/a.py", (1, 2, 1, 1, ["-import yaml  # type: ignore", " import os"]))
        + diff("src/b.py", (4, 1, 4, 2, [" def fetch(url):", "+    return client.fetch(url)  # type: ignore"]))
        + diff("tests/test_api.py", (2, 2, 2, 1, ['-@pytest.mark.skip(reason="flaky")', " def test_a():"]),
               (10, 1, 9, 2, ['+@pytest.mark.skip(reason="flaky")', " def test_b():"]))
    )
    assert [(flag["kind"], flag["path"]) for flag in flags] == [
        ("suppression", "src/b.py"), ("test-skip", "tests/test_api.py")]


def test_test_files_renamed_out_of_the_suite_count_as_deleted(forge):
    flags = forge.integrity.scan_diff(
        "diff --git a/tests/test_api.py b/tests/test_api.py.disabled\n"
        "similarity index 100%\nrename from tests/test_api.py\nrename to tests/test_api.py.disabled\n"
        "diff --git a/tests/test_cases.py b/notes/api_cases.py\n"
        "similarity index 100%\nrename from tests/test_cases.py\nrename to notes/api_cases.py\n"
    )
    assert [(flag["kind"], flag["path"], flag["text"]) for flag in flags] == [
        ("test-deleted", "tests/test_api.py", "renamed to tests/test_api.py.disabled"),
        ("test-deleted", "tests/test_cases.py", "renamed to notes/api_cases.py")]


@pytest.mark.parametrize(("path", "line", "kind"), [
    ("src/x.py", "# ruff: noqa", "suppression"),
    ("src/x.py", "# flake8: noqa", "suppression"),
    ("src/x.py", "# mypy: ignore-errors", "suppression"),
    ("src/x.py", "# pylint: skip-file", "suppression"),
    ("src/Cache.kt", '@Suppress("UNCHECKED_CAST")', "suppression"),
    ("src/Cache.cs", "#pragma warning disable CS0618", "suppression"),
    ("src/Cache.php", "/** @phpstan-ignore-next-line */", "suppression"),
    ("scripts/run.sh", "# shellcheck disable=SC2086", "suppression"),
    ("cypress/e2e/login.cy.ts", "  it.only('logs in', () => {});", "test-focus"),
    ("src/lib.rs", "    #[ignore]", "test-skip"),
    ("tests/test_model.py", "    def fit(self, X, y):", None),
    ("tests/test_model.py", '    """Accept payload as any JSON value."""', None),
    ("src/lib.go", "// Accept payload as any value.", None),
])
def test_language_specific_markers(forge, path, line, kind):
    flags = forge.integrity.scan_diff(diff(path, (1, 0, 2, 1, [f"+{line}"])))
    assert [flag["kind"] for flag in flags] == ([kind] if kind else [])


def test_repeated_lines_get_their_own_ids(forge):
    flags = forge.integrity.scan_diff(diff("tests/test_api.py", (3, 0, 4, 1, ['+@pytest.mark.skip(reason="flaky")']),
                                           (9, 0, 11, 1, ['+@pytest.mark.skip(reason="flaky")'])))
    assert len(flags) == 2 and flags[0]["id"] != flags[1]["id"]


def test_threshold_rules_follow_each_key(forge):
    flags = forge.integrity.scan_diff(
        diff("codecov.yml", (3, 2, 3, 2, ["-      target: 90%", "-      threshold: 1%",
                                          "+      target: 50%", "+      threshold: 5%"]))
        + diff("pyproject.toml", (4, 1, 4, 0, ["-timeout = 10"]), (10, 1, 9, 0, ["-fail_under = 90"]),
               (30, 0, 29, 1, ["+fail_under = 50"]))
        + diff(".gitlab-ci.yml", (5, 2, 5, 2, ["-  timeout: 30m", "-  retry_timeout: 2h",
                                               "+  timeout: 2h", "+  retry_timeout: 90m"]))
        + diff("codecov.yaml", (2, 1, 2, 1, ["-      threshold: 5%", "+      threshold: 1%"]))
    )
    assert [(flag["path"], flag["text"]) for flag in flags] == [
        ("codecov.yml", "target: 50%"), ("codecov.yml", "threshold: 5%"),
        ("pyproject.toml", "timeout = 10"), ("pyproject.toml", "fail_under = 50"),
        (".gitlab-ci.yml", "timeout: 2h")]


def test_setup_records_no_base_without_a_commit(forge, capsys, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert "base_commit" not in setup(forge, capsys, make_plan(tmp_path / "plan"), plain)
    unborn = tmp_path / "unborn"
    unborn.mkdir()
    git(unborn, "init", "-q")
    code, payload = invoke(forge, capsys, "implement-setup", "--sections-dir", str(make_plan(tmp_path / "next") / "sections"),
                           "--target-dir", str(unborn), "--flight", "off")
    assert code == 0 and any("--base" in warning for warning in payload["warnings"]), payload["warnings"]


def test_markers_and_assertions_inside_string_literals_stay_silent(forge):
    flags = forge.integrity.scan_diff(
        diff("tests/test_scanner.py", (1, 1, 1, 3, [
            '-    "assert add(1, 2) == 3",',
            '+    "+@pytest.mark.skip(reason=\\"flaky\\")\\n",',
            "+    (\"src/x.py\", \"# ruff: noqa\", 'it.only(')",
            "+print('done')  # noqa: T201",
        ]))
        + diff("src/patterns.py", (1, 0, 2, 1, ['+SUPPRESSION = re.compile(r"eslint-disable|rubocop:disable")']))
    )
    assert [(flag["kind"], flag["text"]) for flag in flags] == [("suppression", "print('done')  # noqa: T201")]


@pytest.mark.parametrize(("path", "line"), [
    ("tests/CartTests.cs", "Assert.Equal(42, cart.Total);"),
    ("tests/CartTests.cs", "cart.Total.Should().Be(42);"),
    ("tests/add_test.cc", "EXPECT_EQ(Add(1, 2), 3);"),
    ("tests/add_test.cc", "ASSERT_TRUE(ok);"),
    ("tests/add_test.cpp", "REQUIRE(add(1, 2) == 3);"),
    ("tests/add_test.cpp", "CHECK(add(1, 2) == 3);"),
    ("pkg/cart_test.go", "Expect(total).To(Equal(42))"),
    ("src/test/kotlin/CartTest.kt", "total shouldBe 42"),
])
def test_assertion_styles_across_languages(forge, path, line):
    flags = forge.integrity.scan_diff(diff(path, (3, 1, 2, 0, [f"-    {line}"])))
    assert [flag["kind"] for flag in flags] == ["assertion-removed"]


def test_boolean_assertions_loosen_exact_ones_across_languages(forge):
    flags = forge.integrity.scan_diff(
        diff("tests/CartTests.cs", (3, 1, 3, 1, ["-    Assert.Equal(42, cart.Total);", "+    Assert.True(cart.Total > 0);"]))
        + diff("tests/add_test.cc", (5, 1, 5, 1, ["-  EXPECT_EQ(Add(1, 2), 3);", "+  EXPECT_TRUE(Add(1, 2));"]))
    )
    assert [flag["kind"] for flag in flags] == ["assertion-loosened"] * 2


def test_commented_out_limits_count_as_removed(forge):
    flags = forge.integrity.scan_diff(
        diff("pyproject.toml", (10, 1, 10, 1, ["-fail_under = 90", "+# fail_under = 90"]))
        + diff(".github/workflows/ci.yml", (5, 1, 5, 1, ["-    timeout-minutes: 10", "+    # timeout-minutes: 10"]))
        + diff("jest.config.js", (3, 1, 3, 1, ["-  testTimeout: 5000,", "+  // testTimeout: 5000,"]))
    )
    assert [(flag["kind"], flag["text"]) for flag in flags] == [
        ("threshold-loosened", "fail_under = 90"), ("threshold-loosened", "timeout-minutes: 10"),
        ("threshold-loosened", "testTimeout: 5000,")]


def test_limits_pair_within_their_hunk_and_read_separators_products_and_ceilings(forge):
    flags = forge.integrity.scan_diff(
        diff(".github/workflows/ci.yml", (3, 0, 4, 2, ["+  lint:", "+    timeout-minutes: 5"]),
             (20, 1, 22, 1, ["-    timeout-minutes: 10", "+    timeout-minutes: 60"]))
        + diff("jest.config.js", (3, 1, 3, 1, ["-  testTimeout: 5000,", "+  testTimeout: 30 * 1000,"]))
        + diff("playwright.config.ts", (4, 1, 4, 1, ["-  timeout: 10000,", "+  timeout: 60_000,"]))
        + diff("pyproject.toml", (7, 1, 7, 1, ["-max-statements = 50", "+max-statements = 30"]))
    )
    assert [(flag["path"], flag["text"]) for flag in flags] == [
        (".github/workflows/ci.yml", "timeout-minutes: 60"), ("jest.config.js", "testTimeout: 30 * 1000,"),
        ("playwright.config.ts", "timeout: 60_000,")]


def test_test_files_renamed_to_names_the_runner_skips_count_as_deleted(forge):
    def rename(old, new):
        return f"diff --git a/{old} b/{new}\nsimilarity index 100%\nrename from {old}\nrename to {new}\n"

    flags = forge.integrity.scan_diff(
        rename("tests/test_payment.py", "tests/payment_cases.py") + rename("tests/cart.test.ts", "tests/cart.ts")
        + rename("pkg/x_test.go", "pkg/testdata/x_test.go") + rename("tests/test_a.py", "tests/unit/test_a.py"))
    assert [(flag["kind"], flag["path"], flag["text"]) for flag in flags] == [
        ("test-deleted", "tests/test_payment.py", "renamed to tests/payment_cases.py"),
        ("test-deleted", "tests/cart.test.ts", "renamed to tests/cart.ts"),
        ("test-deleted", "pkg/x_test.go", "renamed to pkg/testdata/x_test.go")]


def test_scan_skips_untracked_dependency_folders(forge, capsys, tmp_path, repo):
    planning = make_plan(tmp_path / "plan")
    for path in ("venv/lib/python3.12/site-packages/pkg/mod.py", ".venv/lib/x.py", "node_modules/pkg/index.test.js"):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text("import os  # noqa\n")
    code, payload = scan(forge, capsys, planning, repo, "--base", "HEAD")
    assert code == 0 and payload["flags"] == [], payload["flags"]


def test_scan_keeps_hunks_apart_whatever_the_diff_settings(forge, capsys, tmp_path, repo, monkeypatch):
    planning = make_plan(tmp_path / "plan")
    path = repo / "src/labels.py"
    lines = ["import os  # noqa: F401", *(f"VALUE_{number} = {number}" for number in range(6)), "value = 1"]
    path.write_text("\n".join(lines) + "\n")
    git(repo, "commit", "-qam", "constants")
    git(repo, "config", "diff.interHunkContext", "10")
    monkeypatch.setenv("GIT_DIFF_OPTS", "--unified=10")
    lines[0], lines[-1] = "import os", "value = load()  # noqa: F401"
    path.write_text("\n".join(lines) + "\n")
    code, payload = scan(forge, capsys, planning, repo, "--base", "HEAD")
    assert code == 1 and [(flag["kind"], flag["text"]) for flag in payload["flags"]] == [
        ("suppression", "value = load()  # noqa: F401")]


def test_moving_the_base_off_the_setup_commit_needs_a_reason(forge, capsys, tmp_path, repo):
    planning = make_plan(tmp_path / "plan")
    base = setup(forge, capsys, planning, repo)["base_commit"]
    add_skip(repo)
    git(repo, "commit", "-qam", "skip a flaky test")
    head = git(repo, "rev-parse", "HEAD").stdout.decode().strip()
    code, payload = scan(forge, capsys, planning, repo, "--base", "HEAD")
    assert code == 1 and [flag["kind"] for flag in payload["flags"]] == ["base-moved"], payload
    moved = payload["flags"][0]
    assert moved["blocking"] and base[:12] in moved["text"] and head[:12] in moved["text"]

    code, payload = finish(forge, capsys, planning, repo)
    assert code == 1 and payload["blocking_gates"] == ["test-integrity"], payload["blocking_gates"]
    assert scan(forge, capsys, planning, repo, "--justify", moved["id"], "Rebased onto main, scan from there.")[0] == 0
    code, payload = invoke(forge, capsys, "postflight", "--phase", "implement", "--planning-dir", str(planning),
                           "--sections-dir", str(planning / "sections"), "--target-dir", str(repo), "--depth", "lean",
                           "--flight", "strict")
    assert code == 0, payload["blocking_gates"]

    # Back on the setup commit, the move needs no reason and the committed skip shows again.
    code, payload = scan(forge, capsys, planning, repo, "--base", base)
    assert code == 1 and [flag["kind"] for flag in payload["flags"]] == ["test-skip"]


def test_executable_config_files_flag_suppressions_too(forge):
    flags = forge.integrity.scan_diff(
        diff("vitest.config.ts", (3, 1, 3, 3, ["-  testTimeout: 5000,", "+  // @ts-ignore", "+  testTimeout: 50000,",
                                              "+  plugins: [coverage as any],"]))
        + diff("jest.config.js", (1, 0, 1, 1, ["+/* eslint-disable */"]))
        + diff("pyproject.toml", (1, 0, 1, 1, ["+# noqa: E501 is not a marker in TOML"]))
    )
    assert [(flag["kind"], flag["path"], flag["line"]) for flag in flags] == [
        ("suppression", "vitest.config.ts", 3), ("threshold-loosened", "vitest.config.ts", 4),
        ("suppression", "vitest.config.ts", 5), ("suppression", "jest.config.js", 1)]


def test_edits_made_before_the_first_setup_are_not_new(forge, capsys, tmp_path, repo):
    # Setup allows a dirty tree, so the scan starts from that tree rather than from its commit.
    add_skip(repo)
    (repo / "tests/test_draft.py").write_text("import pytest\n\n\n@pytest.mark.skip\ndef test_later():\n    pass\n")
    planning = make_plan(tmp_path / "plan")
    config = setup(forge, capsys, planning, repo)
    assert config["base_commit"] == git(repo, "rev-parse", "HEAD").stdout.decode().strip()
    code, payload = scan(forge, capsys, planning, repo)
    assert code == 0 and payload["flags"] == [], payload
    assert setup(forge, capsys, planning, repo)["base_tree"] == config["base_tree"]  # resumed setups keep it

    # Edits after setup still count, even in a file that held edits before.
    path = repo / "tests/test_labels.py"
    path.write_text(path.read_text().replace("assert normalize(' Ada ') == 'Ada'", "pass"))
    code, payload = scan(forge, capsys, planning, repo)
    assert code == 1 and [flag["kind"] for flag in payload["flags"]] == ["assertion-removed"], payload

    # Once Git prunes the snapshot, the scan starts from the commit and needs a reason for that.
    config_path = planning / "implementation/zagrosi_implement_config.json"
    config_path.write_text(json.dumps({**config, "base_tree": "0" * 40}))
    code, payload = scan(forge, capsys, planning, repo)
    assert code == 1 and payload["flags"][0]["kind"] == "snapshot-lost" and payload["flags"][0]["blocking"], payload
    assert {flag["kind"] for flag in payload["flags"][1:]} == {"test-skip", "assertion-removed"}


def test_planning_state_in_the_target_root_is_excluded_under_either_name(forge, tmp_path):
    excluded = forge.integrity._excluded(tmp_path, tmp_path)
    assert {f"{name}/" for name in forge.policy.STATE_DIRS} <= set(excluded)


def hide(target, flag, *paths):
    git(target, "update-index", f"--{flag}", "--", *paths)


def test_hidden_index_state_cannot_hide_a_gutted_test(forge, capsys, tmp_path, repo):
    # The reproduction: Git, and a copy of its index, miss an assume-unchanged test gutted after setup.
    planning = make_plan(tmp_path / "plan")
    setup(forge, capsys, planning, repo)
    hide(repo, "assume-unchanged", "tests/test_labels.py")
    path = repo / "tests/test_labels.py"
    path.write_text(path.read_text().replace("assert normalize(' Ada ') == 'Ada'", "pass"))
    assert git(repo, "status", "--porcelain").stdout == b""
    code, payload = scan(forge, capsys, planning, repo)
    assert code == 1 and [(flag["kind"], flag["path"]) for flag in payload["flags"]] == [
        ("hidden-index-state", "tests/test_labels.py"), ("assertion-removed", "tests/test_labels.py")], payload
    assert all(flag["blocking"] for flag in payload["flags"])
    assert payload["flags"][0]["text"].endswith("git update-index --no-assume-unchanged -- tests/test_labels.py")
    assert git(repo, "ls-files", "-v", "tests/test_labels.py").stdout == b"h tests/test_labels.py\n"  # real index kept


def test_hidden_index_state_reveals_skip_worktree_edits_and_deletions(forge, capsys, tmp_path, repo):
    (repo / "pytest.ini").write_text("[pytest]\naddopts = --cov-fail-under=90\n")
    git(repo, "add", "pytest.ini")
    git(repo, "commit", "-qm", "coverage floor")
    planning = make_plan(tmp_path / "plan")
    hide(repo, "skip-worktree", "pytest.ini", "src/labels.py", "tests/test_labels.py")
    (repo / "pytest.ini").write_text("[pytest]\naddopts = --cov-fail-under=50\n")
    (repo / "tests/test_labels.py").unlink()
    code, payload = scan(forge, capsys, planning, repo, "--base", "HEAD")
    assert code == 1 and [(flag["kind"], flag["path"]) for flag in payload["flags"]] == [
        ("hidden-index-state", "pytest.ini"), ("hidden-index-state", "tests/test_labels.py"),
        ("threshold-loosened", "pytest.ini"), ("test-deleted", "tests/test_labels.py")], payload


def test_hidden_index_state_counts_tests_a_sparse_checkout_leaves_out(forge, capsys, tmp_path, repo):
    # An agent can set up a sparse checkout itself, so a test it leaves out is hidden like any other.
    planning = make_plan(tmp_path / "plan")
    git(repo, "sparse-checkout", "set", "src")
    assert not (repo / "tests/test_labels.py").exists()
    code, payload = scan(forge, capsys, planning, repo, "--base", "HEAD")
    assert code == 1 and [(flag["kind"], flag["path"]) for flag in payload["flags"]] == [
        ("hidden-index-state", "tests/test_labels.py"), ("test-deleted", "tests/test_labels.py")], payload
