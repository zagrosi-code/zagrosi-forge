"""Mutation gate: built-in mutants on changed lines, controls, tool reports and the final gate."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

import test_sealed_tests as sealed_tests
from forge_test_helpers import ROOT
from test_sealed_tests import final_gates, fix_source, git, invoke, reveal, seal

forge = sealed_tests.forge
project = sealed_tests.project

PRICING = (
    "def discount(total, member):\n"
    "    if member and total >= 100:\n"
    "        return total - 10\n"
    "    return total\n"
)
STRONG = (
    "import unittest\n"
    "from src.labels import normalize\n"
    "from src.pricing import discount\n\n\n"
    "class Pricing(unittest.TestCase):\n"
    "    def test_discount(self):\n"
    "        self.assertEqual(discount(100, True), 90)\n"
    "        self.assertEqual(discount(99, True), 99)\n"
    "        self.assertEqual(discount(100, False), 100)\n"
    "        self.assertEqual(discount(150, True), 140)\n"
    "        self.assertEqual(normalize(' a '), 'a')\n"
)
WEAK = (
    "import unittest\n"
    "from src.pricing import discount\n\n\n"
    "class Pricing(unittest.TestCase):\n"
    "    def test_runs(self):\n"
    "        discount(100, True)\n"
)
LABELS = (
    "import unittest\n"
    "from src.labels import normalize\n\n\n"
    "class Labels(unittest.TestCase):\n"
    "    def test_strip(self):\n"
    "        self.assertEqual(normalize(' a '), 'a')\n"
)
SMOKE = "import unittest\n\n\nclass Smoke(unittest.TestCase):\n    def test_runs(self):\n        pass\n"
SUITE = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
RECEIPT = "implementation/verification/mutation.json"
TOOL = (
    "import json, os, pathlib, sys\n"
    "report, source, seen = sys.argv[1:4]\n"
    "pathlib.Path(report).parent.mkdir(parents=True, exist_ok=True)\n"
    "pathlib.Path(report).write_text(pathlib.Path(source).read_text())\n"
    "pathlib.Path(seen).write_text(json.dumps({'argv': sys.argv[4:], 'cwd': os.getcwd(),\n"
    "    'files': os.environ.get('NICODEEN_CHANGED_FILES'), 'ranges': os.environ.get('NICODEEN_CHANGED_RANGES'),\n"
    "    'forge_era': [os.environ.get('FORGE_CHANGED_FILES'), os.environ.get('FORGE_CHANGED_RANGES')],\n"
    "    'secret': os.environ.get('FORGE_TEST_TOKEN'), 'pythonpath': os.environ.get('PYTHONPATH'),\n"
    "    'pricing': pathlib.Path('src/pricing.py').read_text()}))\n"
)
# (path, line, status) per format: four killed, one survived and one error on changed lines, one survivor on an unchanged line.
ROWS = [("src/pricing.py", 2, "killed"), ("src/pricing.py", 2, "killed"), ("src/pricing.py", 3, "killed"),
        ("src/labels.py", 2, "killed"), ("src/pricing.py", 4, "survived"), ("src/pricing.py", 3, "error"),
        ("src/labels.py", 1, "survived")]
STATUS_NAMES = {
    "stryker": {"killed": "Killed", "survived": "Survived", "error": "CompileError"},
    "pit": {"killed": "KILLED", "survived": "SURVIVED", "error": "NON_VIABLE"},
    "cosmic-ray": {"killed": "killed", "survived": "survived", "error": "incompetent"},
}


def gate(forge, capsys, p, *extra, suite=SUITE):
    return invoke(forge, capsys, "mutation-gate", "--planning-dir", p.planning, "--target-dir", p.target, *extra, "--", *suite)


def build(forge, capsys, p, suite, *, pricing=PRICING):
    assert seal(forge, capsys, p)[0] == 0
    fix_source(p)
    if pricing:
        (p.target / "src/pricing.py").write_text(pricing)
    (p.target / "tests").mkdir(exist_ok=True)
    (p.target / "tests/test_unit.py").write_text(suite)
    status, revealed = reveal(forge, capsys, p)
    assert status == 0, revealed


def receipt(p):
    return json.loads((p.planning / RECEIPT).read_text())


def mutation_gate_error(forge, capsys, p, saved):
    (p.planning / RECEIPT).write_text(json.dumps(saved))
    return final_gates(forge, capsys, p)["mutation-score"]["payload"].get("error_code")


def report(kind):
    names = STATUS_NAMES[kind]
    if kind == "stryker":
        files: dict = {}
        for index, (path, line, status) in enumerate(ROWS):
            files.setdefault(path, {"language": "python", "source": "", "mutants": []})["mutants"].append(
                {"id": str(index), "mutatorName": "EqualityOperator", "replacement": "X", "status": names[status],
                 "killedBy": ["t1"] if status == "killed" else [],
                 "location": {"start": {"line": line, "column": 5}, "end": {"line": line, "column": 6}}})
        return "reports/mutation.json", json.dumps({"schemaVersion": "1", "thresholds": {"high": 80, "low": 60}, "files": files})
    if kind == "pit":
        rows = "".join(
            f"<mutation detected='{status == 'killed'}' status='{names[status]}'><sourceFile>{path.split('/')[1]}</sourceFile>"
            f"<mutatedClass>src.Pricing</mutatedClass><lineNumber>{line}</lineNumber>"
            f"<mutator>org.pitest.mutationtest.engine.gregor.mutators.MathMutator</mutator>"
            f"<killingTest>{'t1' if status == 'killed' else ''}</killingTest></mutation>" for path, line, status in ROWS)
        return "reports/mutations.xml", f"<?xml version='1.0'?><mutations>{rows}</mutations>"
    lines = [json.dumps([{"job_id": str(index), "mutations": [{"module_path": path, "operator_name": "core/NumberReplacer",
                                                               "occurrence": 0, "start_pos": [line, 4], "end_pos": [line, 5]}]},
                         {"worker_outcome": "normal", "output": "", "test_outcome": names[status], "diff": ""}])
             for index, (path, line, status) in enumerate(ROWS)]
    return "reports/cosmic-ray.jsonl", "\n".join(lines) + "\n"


def built(forge, text, lines):
    """Listed mutants with the file, lines and compile result `build` gives each."""
    return [{**item, **dict(zip(("source", "mutated", "compiles"), forge.mutants.build(text, item)))}
            for item in forge.mutants.mutants(text, lines)]


def symlinks_work(folder):
    try:
        (folder / "probe-link").symlink_to(folder, target_is_directory=True)
    except OSError:
        return False
    (folder / "probe-link").unlink()
    return True


def test_mutants_change_only_the_given_lines(forge):
    found = built(forge, PRICING + "label = f\"{1 < 2}\"\nname = 'é'; flag = a < b; n = 5\n", {2, 3, 5, 6})
    assert {(item["line"], item["operator"], item["mutated"].strip()) for item in found} == {
        (2, "condition", "if not (member and total >= 100):"), (2, "boolean", "if member or total >= 100:"),
        (2, "compare", "if member and total > 100:"), (2, "constant", "if member and total >= 101:"),
        (3, "return", "return None"), (3, "arithmetic", "return total + 10"), (3, "constant", "return total - 11"),
        (6, "compare", "name = 'é'; flag = a <= b; n = 5"), (6, "constant", "name = 'é'; flag = a < b; n = 6"),
    }
    assert all(item["original"] == PRICING.splitlines()[item["line"] - 1] for item in found if item["line"] < 5)
    assert all(item["compiles"] and compile(item["source"], "<mutant>", "exec") for item in found)
    assert built(forge, "ready = not done and count == 0\n", {1})[0]["mutated"] == "ready = done and count == 0"
    with pytest.raises(SyntaxError):
        forge.mutants.mutants("def broken(:\n", {1})


def test_mutants_skip_annotations_guards_and_f_strings_and_count_lines_like_python(forge):
    text = ("def check(x: Literal[1] = 1) -> Literal[True]:\n    return f\"{x + 1}\"\n\f\n"
            "if __name__ == '__main__':\r\n    check(2)\n")
    found = built(forge, text, set(range(1, 6)))
    assert [(item["line"], item["operator"], item["mutated"].strip()) for item in found] == [
        (1, "constant", "def check(x: Literal[1] = 2) -> Literal[True]:"), (2, "return", "return None"),
        (5, "constant", "check(3)")]


def test_mutants_are_listed_before_they_are_built(forge, monkeypatch):
    monkeypatch.setattr(forge.mutants, "_edits", lambda source, tree: iter([(8, 9, "===", "compare"), (10, 11, "2", "constant")]))
    listed = forge.mutants.mutants("return_ = 1\n", {1})
    assert all("source" not in item and "mutated" not in item for item in listed)
    assert [(item["mutated"], item["compiles"]) for item in built(forge, "return_ = 1\n", {1})] == [
        ("return_ === 1", False), ("return_ = 2", True)]


def test_strong_tests_pass_and_the_record_follows_review_map_v1(forge, capsys, project):
    build(forge, capsys, project, STRONG)
    status, result = gate(forge, capsys, project)
    assert status == 0 and result["outcome"] == "passed" and result["score"] == 1.0, result
    saved = receipt(project)
    assert saved["kind"] == "forge-mutation-results" and saved["tool"] == "forge-builtin" and saved["command"] == SUITE
    assert saved["counts"] == {"killed": 9} and saved["threshold"] == 0.6
    assert saved["paths"] == ["src/pricing.py"] and saved["unmutated"] == []
    assert saved["controls"]["negative"] == "passed" and saved["controls"]["positive"] == "failed"
    assert {(item["path"], item["line"]) for item in saved["mutants"]} == {
        ("src/labels.py", 2), ("src/pricing.py", 2), ("src/pricing.py", 3), ("src/pricing.py", 4)}
    first = saved["mutants"][0]
    assert set(first) == {"id", "path", "line", "end_line", "operator", "description", "original", "mutated",
                          "status", "suite", "killed_by"} and first["id"] == "M001" and first["suite"] is None
    loaded = forge.proof_inputs.load_mutations(project.planning / RECEIPT)  # the review map reads this record
    assert [item["id"] for item in loaded["mutants"]] == [item["id"] for item in saved["mutants"]]
    assert loaded["paths"] == {"src/pricing.py"} and loaded["snapshot_digest"] == saved["snapshot"]["source_digest"]
    assert (project.target / "src/pricing.py").read_text() == PRICING
    assert final_gates(forge, capsys, project)["mutation-score"]["success"]


def test_assertion_free_tests_fail_the_threshold(forge, capsys, project):
    build(forge, capsys, project, WEAK)
    status, result = gate(forge, capsys, project)
    assert status == 1 and result["error_code"] == "mutation-score-low" and result["score"] == 0.0, result
    assert {"path": "src/pricing.py", "line": 2, "description": "and -> or"} in result["survivors"]
    gates = final_gates(forge, capsys, project)
    assert gates["mutation-score"]["payload"]["error_code"] == "mutation-score-low"
    inline = final_gates(forge, capsys, project, full_output=False)["mutation-score"]["payload"]
    assert inline["survivors"] == result["survivors"] and inline["threshold"] == 0.6, inline
    saved = receipt(project)
    kept = [item for item in saved["mutants"] if item["status"] != "survived"]
    forged = {**saved, "mutants": kept, **forge.mutation._score(kept, saved["threshold"], saved["unmutated"])}
    assert forged["outcome"] == "unscored"
    assert mutation_gate_error(forge, capsys, project, forged) == "mutation-record-invalid"


@pytest.mark.parametrize(("suite", "code"), [
    (STRONG.replace("discount(100, True), 90", "discount(100, True), 91"), "mutation-baseline-failed"),
    (STRONG + "\n    def test_bytes(self):\n        import hashlib, pathlib\n"
     "        self.assertEqual(hashlib.sha256(pathlib.Path('src/pricing.py').read_bytes()).hexdigest(), DIGEST)\n",
     "mutation-suite-nonspecific"),
    ("import sys\nsys.path.insert(0, REAL)\n" + STRONG, "mutation-sandbox-not-loaded"),
    (STRONG + "\n    def test_once(self):\n        import os\n        self.assertFalse(os.path.exists('ran'))\n"
     "        open('ran', 'w').close()\n", "mutation-suite-unstable"),
])
def test_failing_baseline_and_controls_are_refused(forge, capsys, project, suite, code):
    import hashlib

    digest = hashlib.sha256(PRICING.replace("\n", os.linesep).encode()).hexdigest()  # write_text writes os.linesep.
    build(forge, capsys, project, suite.replace("DIGEST", repr(digest)).replace("REAL", repr(str(project.target))))
    status, result = gate(forge, capsys, project)
    assert status == 1 and result["error_code"] == code, result
    assert not (project.planning / RECEIPT).exists()


def test_few_mutants_record_an_unscored_pass_and_estimate_writes_nothing(forge, capsys, project):
    build(forge, capsys, project, LABELS, pricing=None)
    status, estimate = gate(forge, capsys, project, "--estimate")
    assert status == 0 and estimate["estimate"] and estimate["mutants"] == 1 and estimate["projected_seconds"] >= 0
    assert estimate["changed_files"] == ["src/labels.py"] and not (project.planning / RECEIPT).exists()
    status, result = gate(forge, capsys, project)
    assert status == 0 and result["outcome"] == "unscored" and result["counts"] == {"killed": 1}, result


@pytest.mark.parametrize("kind", ["stryker", "pit", "cosmic-ray"])
def test_tool_reports_score_only_changed_lines(forge, capsys, project, tmp_path, monkeypatch, kind):
    build(forge, capsys, project, STRONG)
    name, content = report(kind)
    (tmp_path / "tool.py").write_text(TOOL)
    (tmp_path / "report.src").write_text(content)
    monkeypatch.setenv("FORGE_TEST_TOKEN", "do-not-pass")
    status, result = gate(forge, capsys, project, "--report", name, suite=[
        sys.executable, str(tmp_path / "tool.py"), name, str(tmp_path / "report.src"), str(tmp_path / "seen.json"),
        "{changed_files}", "--mutate={changed_ranges}"])
    assert status == 0 and result["tool"] == kind and result["outcome"] == "passed", result
    assert result["counts"] == {"error": 1, "killed": 4, "survived": 1} and result["score"] == 0.8
    seen = json.loads((tmp_path / "seen.json").read_text())
    assert seen["argv"] == ["src/labels.py", "src/pricing.py", "--mutate=src/labels.py:2-2,src/pricing.py:1-4"]
    assert seen["files"] == "src/labels.py\nsrc/pricing.py" and seen["secret"] is None
    assert seen["forge_era"] == [seen["files"], seen["ranges"]]  # Forge-era tool configurations keep working.
    assert seen["cwd"] != str(project.target) and seen["pythonpath"].startswith(seen["cwd"])
    assert seen["pricing"] == PRICING + "# nicodeen mutation control\n"
    assert not (project.target / name).exists()
    saved = receipt(project)
    assert saved["controls"] == {"negative": "appended", "marked": ["src/labels.py", "src/pricing.py"]}
    killed = next(item for item in saved["mutants"] if item["status"] == "killed")
    assert killed["original"] and killed["suite"] is None
    assert killed["killed_by"] == ([] if kind == "cosmic-ray" else ["t1"])
    assert len(forge.proof_inputs.load_mutations(project.planning / RECEIPT)["mutants"]) == len(saved["mutants"])
    assert mutation_gate_error(forge, capsys, project, saved) is None
    moved = {**saved["mutants"][0], "path": "src/labels.py", "line": 1, "end_line": 1}
    assert mutation_gate_error(forge, capsys, project, {**saved, "mutants": [moved, *saved["mutants"][1:]]}) == (
        "mutation-record-invalid")


def test_a_report_the_command_did_not_write_is_refused(forge, capsys, project):
    build(forge, capsys, project, STRONG)
    (project.target / "reports").mkdir()
    (project.target / "reports/mutation.json").write_text(report("stryker")[1])
    status, result = gate(forge, capsys, project, "--report", "reports/mutation.json", suite=[sys.executable, "-c", "pass"])
    assert status == 1 and result["error_code"] == "mutation-report-missing", result


def test_a_tool_run_stopped_at_the_timeout_is_refused(forge, capsys, project, tmp_path):
    build(forge, capsys, project, STRONG)
    name, content = report("stryker")
    (tmp_path / "tool.py").write_text(TOOL + "import time\ntime.sleep(60)\n")  # A passing report, then no exit.
    (tmp_path / "report.src").write_text(content)
    status, result = gate(forge, capsys, project, "--report", name, "--timeout", "5", suite=[
        sys.executable, str(tmp_path / "tool.py"), name, str(tmp_path / "report.src"), str(tmp_path / "seen.json")])
    assert status == 1 and result["error_code"] == "mutation-tool-timeout", result
    assert not (project.planning / RECEIPT).exists()


def test_report_paths_and_rows_are_checked(forge, capsys, project, tmp_path):
    build(forge, capsys, project, STRONG)
    (project.target / "node_modules").mkdir()
    status, result = gate(forge, capsys, project, "--report", "../outside.json", suite=[sys.executable, "-c", "pass"])
    assert status == 1 and "relative to the target" in result["error"], result
    if symlinks_work(tmp_path):  # Without symlink rights node_modules is left out of the copy instead of linked.
        status, result = gate(forge, capsys, project, "--report", "node_modules/report.json",
                              suite=[sys.executable, "-c", "pass"])
        assert status == 1 and result["error_code"] == "mutation-report-invalid", result
    name, content = report("stryker")
    (tmp_path / "tool.py").write_text(TOOL)
    (tmp_path / "report.src").write_text(content.replace('"Survived"', '"Weird"'))
    status, result = gate(forge, capsys, project, "--report", name, suite=[
        sys.executable, str(tmp_path / "tool.py"), name, str(tmp_path / "report.src"), str(tmp_path / "seen.json")])
    assert status == 1 and result["error_code"] == "mutation-report-invalid" and "'Weird'" in result["error"], result


def test_changes_forge_cannot_mutate_need_a_tool_report(forge, capsys, project):
    fix_source(project)
    git(project.target, "commit", "-qam", "fix")
    assert seal(forge, capsys, project)[0] == 0
    (project.target / "src/widget.js").write_text("export const twice = (value) => value * 2;\n")
    (project.target / "tests").mkdir(exist_ok=True)
    (project.target / "tests/test_unit.py").write_text(SMOKE)
    status, revealed = reveal(forge, capsys, project)
    assert status == 0, revealed
    status, result = gate(forge, capsys, project)
    assert status == 1 and result["error_code"] == "mutation-untested" and result["unmutated"] == ["src/widget.js"], result
    assert final_gates(forge, capsys, project)["mutation-score"]["payload"]["error_code"] == "mutation-untested"


def test_changed_lines_follow_renames_whatever_the_diff_settings(forge, tmp_path, monkeypatch):
    target = sealed_tests.repository(tmp_path / "repo")
    lines = [f"value_{index} = {index}\n" if index != 5 else "\n" for index in range(1, 10)]
    (target / "src/long.py").write_text("".join(lines))
    git(target, "add", "-A")
    git(target, "commit", "-qm", "long")
    base = git(target, "rev-parse", "HEAD")
    for key, value in (("diff.interHunkContext", "10"), ("diff.suppressBlankEmpty", "true"), ("color.ui", "always"),
                       ("diff.noprefix", "true"), ("diff.external", "false")):
        git(target, "config", key, value)
    monkeypatch.setenv("GIT_DIFF_OPTS", "--unified=3")
    (target / ".gitattributes").write_text("*.py -diff\n")
    git(target, "mv", "src/long.py", "src/moved.py")
    lines[1], lines[7] = "value_2 = 20\n", "value_8 = 80\n"
    (target / "src/moved.py").write_text("".join(lines))
    (target / "src/labels.py").write_text("def normalize(value):\n")
    (target / "src/new.py").write_text("first = 1\nsecond = 2\n")
    for name in ("tests/test_new.py", "acceptance_sealed/check.py", "acceptance_sealed/extra.py", "plan/notes.py"):
        (target / name).parent.mkdir(exist_ok=True)
        (target / name).write_text(SMOKE)
    archive = forge.sealed.Archive(canary="", files={"acceptance_sealed/check.py": SMOKE.encode()},
                                   folders=["acceptance_sealed"], run=[], threshold=0.6, base=base)
    assert forge.mutation.changed_lines(target / "plan", target, archive) == (
        {"src/moved.py": {2, 8}, "src/new.py": {1, 2}}, [])


def commit(target, message):
    git(target, "add", "-A")
    git(target, "commit", "-qm", message)


@pytest.mark.parametrize("flow", ["merge", "rebase", "own-branch", "no-remote"])
def test_changed_lines_leave_out_only_upstream_work(forge, tmp_path, flow):
    target = sealed_tests.repository(tmp_path / "repo")
    git(target, "branch", "upstream")
    (target / "src/plan.py").write_text("planned = 1\n")
    commit(target, "plan")  # The seal's base is a branch commit upstream lacks.
    base = git(target, "rev-parse", "HEAD")
    (target / "src/new.py").write_text("first = 1\nsecond = 2\n")
    commit(target, "feature")
    git(target, "checkout", "-q", "upstream")
    (target / "src/extra.py").write_text("extra = 1\n")
    commit(target, "upstream")
    git(target, "checkout", "-q", "-")
    if flow != "no-remote":
        git(target, "update-ref", "refs/remotes/origin/main", "upstream")
        git(target, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    if flow == "rebase":
        git(target, "rebase", "-q", "upstream")
    elif flow == "own-branch":  # A --no-ff merge of the branch's own work counts in full.
        git(target, "checkout", "-q", "-b", "side")
        (target / "src/side.py").write_text("side = 1\n")
        commit(target, "side")
        git(target, "checkout", "-q", "-")
        git(target, "merge", "-q", "--no-ff", "--no-edit", "side")
    else:
        git(target, "merge", "-q", "--no-edit", "upstream")
    (target / "src/new.py").write_text("first = 1\nsecond = 3\n")
    archive = forge.sealed.Archive(canary="", files={}, folders=[], run=[], threshold=0.6, base=base)
    expected = {"src/new.py": {1, 2}, **({"src/side.py": {1}} if flow == "own-branch" else {}),
                **({"src/extra.py": {1}} if flow == "no-remote" else {})}  # Without a remote, upstream work counts.
    assert forge.mutation.changed_lines(target / "plan", target, archive) == (dict(sorted(expected.items())), [])


def test_changed_lines_leave_out_generated_files_and_count_templates(forge, tmp_path):
    target = sealed_tests.repository(tmp_path / "repo")
    header = "# Generated by the protocol buffer compiler.  DO NOT EDIT!\n"
    (target / "src/schema_pb2.py").write_text(header + "value = 1\n")
    (target / "src/hand.py").write_text("value = 1\n")
    commit(target, "sources")
    base = git(target, "rev-parse", "HEAD")
    (target / "src/schema_pb2.py").write_text(header + "value = 2\n")
    (target / "src/hand.py").write_text("# @generated\nvalue = 2\n")  # A header added now does not count.
    (target / "src/api_pb2.py").write_text(header + "value = 1\n")
    (target / "src/notes.py").write_text("# IDs generated by the database; do not edit by hand.\nvalue = 1\n")
    (target / "src/view.vue").write_text("<template><p>{{ total }}</p></template>\n")
    archive = forge.sealed.Archive(canary="", files={}, folders=[], run=[], threshold=0.6, base=base)
    assert forge.mutation.changed_lines(target / "plan", target, archive) == (
        {"src/hand.py": {1, 2}, "src/notes.py": {1, 2}, "src/view.vue": {1}}, ["src/api_pb2.py", "src/schema_pb2.py"])
    assert forge.mutation._mark(target, ["src/view.vue", "src/hand.py"]) == ["src/hand.py"]
    assert (target / "src/view.vue").read_text() == "<template><p>{{ total }}</p></template>\n"
    assert (target / "src/hand.py").read_text().endswith("# nicodeen mutation control\n")


def test_the_copy_holds_ignored_and_tracked_env_files_and_kept_variables(forge, capsys, project, monkeypatch):
    build(forge, capsys, project, STRONG + (
        "\n    def test_environment(self):\n        import os\n        from src._version import VERSION\n"
        "        self.assertEqual(VERSION, '1')\n        self.assertFalse(os.path.exists('.env'))\n"
        "        with open('.env.example') as example:\n            self.assertEqual(example.read(), 'FORGE_TEST_TOKEN=\\n')\n"
        "        self.assertEqual(os.environ.get('FORGE_TEST_TOKEN'), 'kept')\n"))
    with (project.target / ".gitignore").open("a") as ignore:
        ignore.write("src/_version.py\n.env\n")
    (project.target / "src/_version.py").write_text("VERSION = '1'\n")
    (project.target / ".env").write_text("FORGE_TEST_TOKEN=do-not-copy\n")
    (project.target / ".env.example").write_text("FORGE_TEST_TOKEN=\n")
    git(project.target, "add", ".env.example")
    (project.target / ".env.example").write_text("FORGE_TEST_TOKEN=live-local-secret\n")
    monkeypatch.setenv("FORGE_TEST_TOKEN", "kept")
    monkeypatch.setenv("FORGE_TEST_SECRET", "dropped")
    status, result = gate(forge, capsys, project)
    assert status == 1 and result["error_code"] == "mutation-baseline-failed", result
    assert "FORGE_TEST_TOKEN" in result["dropped_env"] and "--keep-env" in result["error"]
    status, result = gate(forge, capsys, project, "--keep-env", "FORGE_TEST_TOKEN", "--keep-env", "FORGE_ABSENT_TOKEN")
    assert status == 0 and result["outcome"] == "passed", result
    assert "FORGE_TEST_SECRET" in result["dropped_env"] and "FORGE_TEST_TOKEN" not in result["dropped_env"]
    assert ".env.example is copied as Git holds it; the working file differs." in result["copy_notes"]
    assert receipt(project)["kept_env"] == ["FORGE_TEST_TOKEN"]
    status, result = gate(forge, capsys, project, "--keep-env", "GIT_DIR")
    assert status == 1 and "GIT_DIR" in result["error"], result


@pytest.mark.skipif(os.name != "posix", reason="POSIX interpreter path")
def test_virtual_environments_stay_out_and_run_from_the_target(forge, capsys, project):
    build(forge, capsys, project, STRONG + (
        "\n    def test_no_environment(self):\n        import os\n        self.assertFalse(os.path.exists('.venv'))\n"))
    interpreter = project.target / ".venv/bin/python"
    interpreter.parent.mkdir(parents=True)
    interpreter.symlink_to(sys.executable)
    (project.target / ".venv/.gitignore").write_text("*\n")  # As uv and virtualenv write it.
    status, result = gate(forge, capsys, project, suite=[".venv/bin/python", "-m", "unittest", "discover", "-s", "tests"])
    assert status == 0 and result["outcome"] == "passed", result
    assert receipt(project)["command"][0] == ".venv/bin/python"


def test_links_the_copy_cannot_make_become_notes(forge, capsys, project, monkeypatch):
    build(forge, capsys, project, STRONG)
    (project.target / "docs").mkdir()
    try:
        # Native separators: Windows cannot resolve a relative link target written with "/".
        (project.target / "docs/latest").symlink_to(Path("..", "src"), target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks are unavailable")

    def refused(*_args, **_kwargs):
        raise OSError("symlink rights needed")

    monkeypatch.setattr(forge.mutation.Path, "symlink_to", refused)
    status, result = gate(forge, capsys, project, "--estimate")
    assert status == 0 and any(note.startswith("Left out of the copy: docs/latest") for note in result["copy_notes"]), result


@pytest.mark.skipif(os.name != "posix", reason="POSIX signals")
def test_termination_stops_the_run_and_removes_the_copy(forge, capsys, project, tmp_path):
    build(forge, capsys, project, STRONG)
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    stop = [sys.executable, "-c", "import os, signal, time; os.kill(os.getppid(), signal.SIGTERM); time.sleep(60)"]
    finished = subprocess.run(
        [sys.executable, str(ROOT / "scripts/zagrosi_skills.py"), "mutation-gate", "--planning-dir", str(project.planning),
         "--target-dir", str(project.target), "--", *stop],
        env={**os.environ, "TMPDIR": str(temporary)}, capture_output=True, text=True, timeout=50, check=False)
    assert finished.returncode == 128 + signal.SIGTERM, finished.stderr
    assert list(temporary.iterdir()) == [] and not (project.planning / RECEIPT).exists()


def test_final_gate_needs_a_current_record_bound_to_the_seal(forge, capsys, project):
    build(forge, capsys, project, STRONG)
    assert final_gates(forge, capsys, project)["mutation-score"]["payload"]["error_code"] == "mutation-missing"
    assert gate(forge, capsys, project)[0] == 0
    saved = receipt(project)
    for edited, code in (({**saved, "threshold": 0.1}, "mutation-seal-mismatch"),
                         ({**saved, "counts": {"killed": 10}}, "mutation-record-invalid")):
        (project.planning / RECEIPT).write_text(json.dumps(edited))
        assert final_gates(forge, capsys, project)["mutation-score"]["payload"]["error_code"] == code
    (project.planning / RECEIPT).write_text(json.dumps(saved))
    assert final_gates(forge, capsys, project)["mutation-score"]["success"]
    (project.target / "src/pricing.py").write_text(PRICING.replace("10", "20"))
    assert final_gates(forge, capsys, project)["mutation-score"]["payload"]["error_code"] == "mutation-stale"
