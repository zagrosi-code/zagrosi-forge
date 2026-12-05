"""CI runs every test module on each platform, bounds every job and cancels superseded PR runs."""
from collections import Counter
import re
import shlex

import pytest

from forge_test_helpers import ROOT

WORKFLOW = ROOT / ".github/workflows/validate.yml"
# Modules that cannot run on macOS or Windows; the Linux full-suite jobs still run them.
LINUX_ONLY: dict[str, str] = {}
NATIVE = "tests/test_native_process.py"
NATIVE_STEP = "Check native processes on macOS"
NATIVE_CONDITION = "runner.os == 'macOS' && matrix.shard == 'portable'"
FULL_SUITE_STEP = "Run full suite"
RUNNER_OS = {"ubuntu-latest": "Linux", "macos-latest": "macOS", "windows-latest": "Windows"}
REPORTING = ("--durations=20", "--durations-min=1")
# Scheduling options never narrow the selection; each accepts only its vetted value.
SCHEDULING = {"-n": "auto", "--dist": "loadgroup"}
CONDITION_TERM = re.compile(r"(runner\.os|matrix\.shard) == '([^']+)'")
CONDITION = re.compile(rf"{CONDITION_TERM.pattern}(?: (?:&&|\|\|) {CONDITION_TERM.pattern})*")
COMPATIBILITY_PREFIX = "python -m pytest -q"
VALIDATE_PREFIX = "uv run --with pytest --with pytest-xdist python -m pytest"


def job(text, name):
    """Slice one top-level job, ending before the next job or at the end of the workflow."""
    return re.split(r"^  (?=\S)", text.split(f"\n  {name}:\n", 1)[1], maxsplit=1, flags=re.M)[0]


def job_steps(text):
    return re.split(r"^      - ", text.split("    steps:\n", 1)[1], flags=re.M)[1:]


def pytest_steps(text, prefix):
    """Map each named pytest step to its condition and literal module selectors."""
    steps = {}
    for step in job_steps(text):
        if "-m pytest" not in step:
            continue
        lines = step.rstrip().splitlines()
        assert lines[0].startswith("name: "), "Name every pytest step"
        name = lines[0].removeprefix("name: ")
        condition = lines.pop(1).removeprefix("        if: ") if lines[1].startswith("        if: ") else None
        assert len(lines) == 2 and lines[1].startswith("        run: "), (
            f"{name}: preserve the condition and single-line command")
        assert name not in steps, f"{name}: duplicate pytest step"
        steps[name] = condition, pytest_selectors(name, lines[1].removeprefix("        run: "), prefix)
    return steps


def pytest_selectors(name, command, prefix):
    assert command == prefix or command.startswith(prefix + " "), f"{name}: expected command prefix {prefix!r}"
    try:
        arguments = iter(shlex.split(command[len(prefix):]))
    except ValueError as error:
        raise AssertionError(f"{name}: malformed command quoting: {error}") from error
    options, selectors = Counter(), []
    for argument in arguments:
        if argument in SCHEDULING:
            assert next(arguments, None) == SCHEDULING[argument], f"{name}: {argument} accepts only {SCHEDULING[argument]}"
            options[argument] += 1
        elif argument in REPORTING:
            options[argument] += 1
        else:
            selectors.append(argument)
    assert all(count == 1 for count in options.values()), f"{name}: pass each option once"
    assert ("-n" in options) == ("--dist" in options), f"{name}: parallel runs must keep xdist groups"
    assert sum(argument in options for argument in REPORTING) in (0, 2), (
        f"{name}: use the exact reporting pair once each")
    assert all(re.fullmatch(r"tests/(?:[A-Za-z0-9_]+/)?test_[A-Za-z0-9_]+\.py", selector) for selector in selectors), (
        f"{name}: unsupported pytest argument; select whole test modules literally")
    return selectors


def matrix_rows(text):
    matrix = job(text, "compatibility").split("include:\n", 1)[1].split("    runs-on:", 1)[0]
    return [dict(re.findall(r"^\s*(os|python|shard): [\"']?([^\s\"']+)", item, re.M))
            for item in re.split(r"^          - ", matrix, flags=re.M)[1:]]


def runs(condition, row):
    """Evaluate a step condition made of `==` terms joined by `&&` and `||`."""
    if condition is None:
        return True
    assert CONDITION.fullmatch(condition), f"Unsupported step condition: {condition!r}"
    values = {"runner.os": RUNNER_OS[row["os"]], "matrix.shard": row["shard"]}
    return any(all(values[key] == value for key, value in CONDITION_TERM.findall(alternative))
               for alternative in condition.split(" || "))


def test_every_test_module_runs_once_on_each_platform():
    text = WORKFLOW.read_text()
    assert pytest_steps(job(text, "validate"), VALIDATE_PREFIX) == {"Run tests": (None, [])}, (
        "validate must run the full suite")
    rows = matrix_rows(text)
    platforms = Counter((row["os"], row["python"]) for row in rows)
    assert platforms == {("ubuntu-latest", "3.11"): 1, ("macos-latest", "3.12"): 4, ("windows-latest", "3.12"): 5}
    steps = pytest_steps(job(text, "compatibility"), COMPATIBILITY_PREFIX)
    assert steps[NATIVE_STEP] == (NATIVE_CONDITION, [NATIVE]), "Native process coverage must select its test module exactly once"
    # Test packages such as tests/sealed_rules count too: pytest collects them from tests/.
    modules = {path.relative_to(ROOT).as_posix() for path in (ROOT / "tests").rglob("test_*.py")}
    assert LINUX_ONLY.keys() <= modules and all(reason.strip() for reason in LINUX_ONLY.values()), (
        "LINUX_ONLY names existing modules with a reason")
    selected = {"macOS": Counter(), "Windows": Counter()}
    for row in rows:
        running = {name: selectors for name, (condition, selectors) in steps.items() if runs(condition, row)}
        platform = RUNNER_OS[row["os"]]
        if row["shard"] == "all":
            assert platform == "Linux" and running == {FULL_SUITE_STEP: []}, "The Linux compatibility row runs the full suite"
            continue
        assert running and all(running.values()), f"{row}: shard steps select modules explicitly"
        for selectors in running.values():
            selected[platform].update(selectors)
    assert set(selected["macOS"]) == modules - LINUX_ONLY.keys(), "Run every module on macOS or explain it in LINUX_ONLY"
    assert set(selected["Windows"]) == modules - LINUX_ONLY.keys() - {NATIVE}, (
        "Run every module on Windows or explain it in LINUX_ONLY")
    assert all(count == 1 for counts in selected.values() for count in counts.values()), (
        "Run each module once per platform")


def test_jobs_are_bounded_and_superseded_pull_requests_cancel():
    text = WORKFLOW.read_text()
    jobs = re.findall(r"^  ([A-Za-z0-9_-]+):\n", text.split("\njobs:\n", 1)[1], re.M)
    assert jobs == ["validate", "compatibility", "native-plugins", "latest-runtimes"]
    for name in jobs:
        assert re.search(r"^    timeout-minutes: \d+$", job(text, name), re.M), f"{name} needs timeout-minutes"
    assert ("concurrency:\n"
            "  group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.run_id }}\n"
            "  cancel-in-progress: ${{ github.event_name == 'pull_request' }}\n") in text


def test_native_ci_pins_component_validating_claude():
    pins = re.findall(r"@anthropic-ai/claude-code@(\d+)\.(\d+)\.(\d+)\b", WORKFLOW.read_text())
    assert len(pins) == 1, "Pin exactly one Claude Code release for native smoke"
    assert tuple(map(int, pins[0])) >= (2, 1, 289), "Claude Code 2.1.289+ validates plugin components"


def test_type_contract_compiler_is_installed_for_full_and_compatibility_tests():
    text = WORKFLOW.read_text()
    for name in ("validate", "compatibility", "latest-runtimes"):
        body = job(text, name)
        install = re.search(r"^      - name: Install trial compiler\n        run: npm ci --prefix tools$", body, re.M)
        assert install, f"{name} must install the pinned compiler without a partition guard"
        assert install.start() < body.index("-m pytest")


def test_latest_runtimes_run_the_full_suite():
    latest = job(WORKFLOW.read_text(), "latest-runtimes")
    steps = job_steps(latest)
    python, = (step for step in steps if step.startswith("uses: actions/setup-python@"))
    node, = (step for step in steps if step.startswith("uses: actions/setup-node@"))
    for step, selectors in [(python, ['python-version: "3.x"', "allow-prereleases: false"]),
                            (node, ['node-version: "*"'])]:
        inputs = [line.strip() for line in step.splitlines()[1:]]
        assert "check-latest: true" in inputs
        assert all(selector in inputs for selector in selectors)
    assert "--durations" not in latest, "ci_guard_workflow strips duration reporting from its test steps only"
    assert pytest_steps(latest, COMPATIBILITY_PREFIX) == {"Run full suite on latest stable runtimes": (None, [])}


_REPORT_PAIR = " --durations=20 --durations-min=1"
_SHARED = "Check shared shard 1"
_PORTABLE = "Check portable shard 2"


def _ci_step(text, step):
    """Split the workflow around one named step so edits stay inside it."""
    marker = f"      - name: {step}\n"
    assert text.count(marker) == 1, f"Fixture needs exactly one {step!r} step"
    head, rest = text.split(marker, 1)
    body, separator, tail = rest.partition("\n      - ")
    return head + marker, body, separator + tail


def _ci_run_line(text, step):
    lines = [line for line in _ci_step(text, step)[1].splitlines() if line.startswith("        run: ")]
    assert len(lines) == 1, f"Fixture needs one run line for {step!r}"
    return lines[0]


def _ci_replace_run(text, step, replacement):
    head, body, tail = _ci_step(text, step)
    return head + body.replace(_ci_run_line(text, step), replacement, 1) + tail


def _ci_append(text, step, suffix):
    return _ci_replace_run(text, step, _ci_run_line(text, step) + suffix)


def _ci_test_steps(text):
    return [line.removeprefix("      - name: ") for line in text.splitlines()
            if line.startswith("      - name: ") and "-m pytest" in text.split(line + "\n", 1)[1].split("\n      - ", 1)[0]]


@pytest.fixture
def ci_guard_workflow(tmp_path, monkeypatch):
    original = WORKFLOW.read_text()
    # Keep the counter-inputs identical before and after reporting is installed.
    # Only the literal approved suffix is removed; unexpected flags are not erased.
    for step in _ci_test_steps(original):
        line = _ci_run_line(original, step)
        original = _ci_replace_run(original, step, line.removesuffix(_REPORT_PAIR))
    fixture = tmp_path / "validate.yml"

    def check(text):
        fixture.write_text(text)
        monkeypatch.setitem(globals(), "WORKFLOW", fixture)
        test_every_test_module_runs_once_on_each_platform()
        test_jobs_are_bounded_and_superseded_pull_requests_cancel()

    check(original)  # Every negative starts from a genuinely accepted workflow.
    return original, check


def test_ci_reporting_pair_keeps_current_commands_and_selectors(ci_guard_workflow):
    original, check = ci_guard_workflow
    reported = original
    for step in _ci_test_steps(original):
        reported = _ci_append(reported, step, _REPORT_PAIR)
    # This proves the fixture is a reporting-only edit, not a changed selection.
    assert reported.replace(_REPORT_PAIR, "") == original
    check(reported)


@pytest.mark.parametrize(("step", "suffix"), [
    (_SHARED, " -k test_cross_host_resume"),
    (_SHARED, " --deselect=tests/test_cross_host_resume.py"),
    (_SHARED, " -p no:xdist"),
    (_SHARED, " tests/test_installation.py::test_update_check_invalid_package_returns_json_without_mutation"),
    ("Run tests", " -k test_cross_host_resume"),
    (NATIVE_STEP, " -k test_native_process"),
])
def test_ci_guard_rejects_selection_options(ci_guard_workflow, step, suffix):
    original, check = ci_guard_workflow
    with pytest.raises(AssertionError, match=".+"):
        check(_ci_append(original, step, suffix))


@pytest.mark.parametrize("suffix", [
    " --durations=0 --durations-min=1",
    _REPORT_PAIR + " --durations=20",
    " --durations 20 --durations-min=1",
    " --durations=20",
    " -n 2",
    " -n auto",
    " --dist load",
])
def test_ci_guard_rejects_malformed_options(ci_guard_workflow, suffix):
    original, check = ci_guard_workflow
    line = _ci_run_line(original, _PORTABLE)
    bare = line.replace(" -n auto --dist loadgroup", "")
    assert bare != line, "Fixture expects the shard to run in parallel"
    with pytest.raises(AssertionError, match=".+"):
        check(_ci_replace_run(original, _PORTABLE, bare + suffix))


@pytest.mark.parametrize("suffix", [" unexpected-operand", " && echo skipped", " '"])
def test_ci_guard_rejects_nonselector_tokens(ci_guard_workflow, suffix):
    original, check = ci_guard_workflow
    with pytest.raises(AssertionError, match=".+"):
        check(_ci_append(original, _SHARED, suffix))


def test_ci_guard_rejects_a_module_selected_twice_on_one_platform(ci_guard_workflow):
    original, check = ci_guard_workflow
    duplicate = _ci_run_line(original, _PORTABLE).rsplit(" ", 1)[1]
    with pytest.raises(AssertionError, match="once per platform"):
        check(_ci_append(original, _SHARED, " " + duplicate))


def test_ci_guard_rejects_an_unlisted_module(ci_guard_workflow):
    original, check = ci_guard_workflow
    line = _ci_run_line(original, _SHARED)
    module = line.rsplit(" ", 1)[1]
    with pytest.raises(AssertionError, match="Run every module on macOS"):
        check(_ci_replace_run(original, _SHARED, line.removesuffix(" " + module)))


def test_linux_only_entries_must_be_real_explained_and_unlisted(ci_guard_workflow, monkeypatch):
    original, check = ci_guard_workflow
    monkeypatch.setitem(LINUX_ONLY, "tests/test_missing_module.py", "Removed module")
    with pytest.raises(AssertionError, match="LINUX_ONLY names existing modules"):
        check(original)
    monkeypatch.delitem(LINUX_ONLY, "tests/test_missing_module.py")
    monkeypatch.setitem(LINUX_ONLY, "tests/test_ci_coverage.py", " ")
    with pytest.raises(AssertionError, match="LINUX_ONLY names existing modules"):
        check(original)
    monkeypatch.setitem(LINUX_ONLY, "tests/test_ci_coverage.py", "Listed and excused at once")
    with pytest.raises(AssertionError, match="Run every module on macOS"):
        check(original)


def test_ci_guard_cannot_ignore_a_multiline_pytest_step(ci_guard_workflow):
    original, check = ci_guard_workflow
    changed = _ci_replace_run(original, NATIVE_STEP,
        "        run: |\n          python -m pytest -q tests/test_native_process.py")
    with pytest.raises(AssertionError, match=".+"):
        check(changed)


def test_ci_guard_requires_native_process_selection(ci_guard_workflow):
    original, check = ci_guard_workflow
    line = _ci_run_line(original, NATIVE_STEP)
    assert line.count(NATIVE) == 1
    changed = _ci_replace_run(original, NATIVE_STEP, line.replace(NATIVE, "tests/test_ci_coverage.py", 1))
    with pytest.raises(AssertionError, match="Native process coverage"):
        check(changed)


@pytest.mark.parametrize(("old", "new"), [
    ("        if: runner.os == 'macOS' && matrix.shard == 'portable'", "        if: runner.os == 'macOS'"),
    ("        if: matrix.shard == 'shared-1'", "        if: matrix.shard != 'shared-1'"),
    ("        if: matrix.shard == 'shared-1'", "        if: contains(matrix.shard, 'shared')"),
    ("        if: matrix.shard == 'all'", "        if: matrix.shard == 'all' || matrix.shard == 'shared-1'"),
])
def test_ci_guard_evaluates_step_conditions(ci_guard_workflow, old, new):
    original, check = ci_guard_workflow
    assert original.count(old) == 1
    with pytest.raises(AssertionError, match=".+"):
        check(original.replace(old, new, 1))


@pytest.mark.parametrize(("old", "new"), [
    ("    timeout-minutes: 10\n", ""),
    ("  cancel-in-progress: ${{ github.event_name == 'pull_request' }}\n", "  cancel-in-progress: true\n"),
])
def test_ci_guard_requires_bounds_and_pull_request_only_cancellation(ci_guard_workflow, old, new):
    original, check = ci_guard_workflow
    assert original.count(old) == 1
    with pytest.raises(AssertionError, match=".+"):
        check(original.replace(old, new, 1))
