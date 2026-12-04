"""Evaluation documents name only harness flags and helper subcommands that exist."""
import argparse
import re
import shlex

from forge_test_helpers import ROOT, load_zagrosi_module
from test_trial_matrix import matrix

from coding_trial_decision import H1_MARGIN, H2_MARGIN, MIN_JUDGED
from coding_trial_judge import (BATCH_STEPS, CALL_SECONDS, CODE_CHARS, FIELD_CHARS, INTENT_CHARS, LINE_CHARS,
                                PROMPT_VERSION, RUBRIC, clip)
from coding_trial_steps import RESULT_CHARS

PROTOCOL = ROOT / "examples/evals/session-break-protocol.md"
PROPOSAL = ROOT / "docs/proposals/state-first-lean.md"
WRONG_TURNS = ROOT / "examples/evals/coding/wrong-turn-protocol.md"
CODING = ROOT / "examples/evals/coding/README.md"
# The judge prompt the pilot's protocol registered; the README names the harness's current one.
REGISTERED_PROMPT = "wrong-turns/v1"


def shell_commands(path):
    blocks = re.findall(r"^```bash\n(.*?)^```", path.read_text(), re.M | re.S)
    lines = "\n".join(blocks).replace("\\\n", " ").splitlines()
    return [line for line in lines if line.strip() and not line.lstrip().startswith("#")]


def assert_commands_match_the_harness(path):
    commands = [command for command in shell_commands(path) if "tools/" in command]
    assert commands
    for command in commands:
        tool, arguments = re.search(r"tools/(\w+\.py)\s*(.*)", command).groups()
        source = (ROOT / "tools" / tool).read_text()
        operations = re.search(r'add_argument\("operation", choices=\(([^)]*)\)', source)
        if operations:
            assert arguments.split()[0] in re.findall(r'"([a-z-]+)"', operations[1]), command
        for flag in re.findall(r"(?<!\S)(--[a-z][a-z-]*)", command):
            assert f'"{flag}"' in source, f"{tool} does not define {flag}"
    for readme in ("examples/evals/README.md", "examples/evals/coding/README.md"):
        assert path.name in (ROOT / readme).read_text(), readme


def test_protocol_commands_match_the_harness():
    assert_commands_match_the_harness(PROTOCOL)
    assert "../../docs/proposals/state-first-lean.md" in PROTOCOL.read_text()


def test_wrong_turn_protocol_commands_match_the_harness():
    assert_commands_match_the_harness(WRONG_TURNS)
    text, parser, runs, guarded = WRONG_TURNS.read_text(), matrix.build_parser(), {}, set()
    prose = " ".join(text.split())
    for command in shell_commands(WRONG_TURNS):
        if "tools/trial_matrix.py" in command:
            argv = shlex.split(command)
            ends = argv[-2:] == ["||", "exit"]
            arguments = parser.parse_args(argv[argv.index("tools/trial_matrix.py") + 1:len(argv) - 2 * ends])
            runs[arguments.operation] = arguments
            if ends:
                guarded.add(arguments.operation)
    assert {"compare", "audit", "report", "continue", "rerun", "judge"} <= runs.keys()
    # The writers' script ends when continue or rerun stops after an invalid run (exit 3) or refuses (exit 2).
    assert guarded == {"continue", "rerun"} and "exit 3 when they stopped" in prose and "2 when they refused or failed" in prose
    scripts = re.findall(r"^```bash\n(.*?)^```", text, re.M | re.S)
    assert len(scripts) == 3
    for script in scripts:
        # Each script runs only under bash, and the paths the operator exports stay out of the writers' environment.
        assert script.startswith('[ -n "${BASH_VERSION:-}" ] || exit 1\n'), script
        assert "export -n SNAPSHOT MATRIX CLAUDE\n" in script, script
    # Writers start only in the first two scripts; the third audits, judges and reports.
    assert [operation for operation in ("compare", "continue", "rerun", "judge") if operation in scripts[2]] == ["judge"]
    compare, judge = runs["compare"], runs["judge"]
    assert (compare.host, compare.model, compare.effort, compare.cases, compare.depths, compare.repeats,
            compare.timeout) == ("claude", "claude-sonnet-5-5", "high", ["adr-tax", "adr-clock"], ["lean"], 2, 1800)
    assert (judge.model, judge.effort, judge.max_calls, judge.batch_steps) == ("claude-opus-5-5", "high", 8, BATCH_STEPS)
    assert compare.subscription_only and judge.subscription_only
    assert compare.claude_version == judge.claude_version == "2.1.322"
    # Writers and judge run the pinned binary itself, which an update elsewhere cannot repoint.
    assert compare.claude == judge.claude == "$CLAUDE" and 'CLAUDE="$HOME/.local/share/claude/versions/2.1.322"' in text
    assert f"Claude Code {compare.claude_version} with the auto-updater off" in prose
    # Two arms' writer runs, one judge call per run and the reserve make up the matrix's attempt limit; the smoke
    # test's judge call before the commit takes the rest of the pilot's.
    writer_runs, reserve = 2 * len(compare.cases) * compare.repeats, int(re.search(r"(\d+) held back", text)[1])
    limit, smoke = (int(re.search(pattern, prose)[1]) for pattern in (
        r"At most (\d+) model attempts", r"(\d+) judge call on a synthetic trial"))
    assert (limit, smoke) == (21, 1)
    # Writers never take the judge's planned calls: continue and rerun stop where the reserve ends.
    assert {runs[name].max_attempts for name in ("continue", "rerun")} == {writer_runs + reserve}
    assert runs["judge"].max_attempts == writer_runs + judge.max_calls + reserve == limit - smoke
    assert f"The plan is {writer_runs} writer runs, {judge.max_calls} judge calls and {reserve} held back" in prose
    assert (f"`continue` and `rerun` take `--max-attempts {writer_runs + reserve}` and `judge` takes "
            f"`--max-attempts {limit - smoke}`") in prose
    assert f"{compare.timeout:,}-second timeout" in prose and f"a run of more than {BATCH_STEPS} steps needs" in prose
    assert runs["rerun"].trial is None
    assert f"| at least {H1_MARGIN} lower," in prose and f"| at least {H1_MARGIN} higher," in prose
    assert f"| at least {H2_MARGIN} more |" in prose and f"| at least {H2_MARGIN} fewer |" in prose
    assert f"fewer than {MIN_JUDGED} judged runs" in prose
    archive = next(shlex.split(command) for command in shell_commands(WRONG_TURNS) if "git archive" in command)
    commit = archive[archive.index("archive") + 1]
    assert f"`main` at `{commit}`" in prose
    hidden = ["tools", "tests", "examples", "AGENTS.md", ".claude", ".nicodeen"]
    assert [word.removeprefix(":(exclude)") for word in archive if word.startswith(":(exclude)")] == hidden
    assert f"for name in {' '.join(hidden)}; do" in text
    order = matrix.schedule(compare.cases, compare.depths, compare.repeats, True, previous=False)
    assert ", ".join(f"`{item['id']}`" for item in order) in prose
    assert RUBRIC in text and f"prompt version `{REGISTERED_PROMPT}`" in text
    assert f"Prompt version `{PROMPT_VERSION}`" in CODING.read_text() and PROMPT_VERSION != REGISTERED_PROMPT
    assert f"at most {BATCH_STEPS} steps per call, {CALL_SECONDS} seconds per call" in prose
    assert (f"at most {INTENT_CHARS:,} characters of each step's stated intent, {FIELD_CHARS:,} of each input field "
            f"({CODE_CHARS:,} of written code) and {RESULT_CHARS:,} of each result") in prose
    assert f"one line of at most {LINE_CHARS:,} characters each" in prose
    assert "`" + clip("ab", 1).removeprefix("a").replace("1", "N") + "`" in prose
    for case in compare.cases:
        assert f"`{matrix.read(ROOT / 'examples/evals/coding/cases.json')[case]['governing_rule']}` in `{case}`" in prose
    for target in re.findall(r"\]\(([^)#]+)\)", text):
        assert (WRONG_TURNS.parent / target).exists(), target


def test_proposal_names_existing_helper_commands():
    parser = load_zagrosi_module().cli.build_parser()
    # Aliases count: the frozen proposal names `forge-score`, which still runs as `score`.
    subcommands = {name for action in parser._actions if isinstance(action, argparse._SubParsersAction)
                   for name in action.choices}
    text = PROPOSAL.read_text()
    current = {"plan-setup", "postflight", "implement-setup", "implement-verify", "implement-progress",
               "implement-record-section", "lint-plan", "traceability", "forge-score", "status"}
    assert current <= subcommands
    assert all(f"`{name}`" in text for name in current), sorted(name for name in current if f"`{name}`" not in text)
    assert "../../examples/evals/session-break-protocol.md" in text


def test_docs_say_what_a_bash_call_status_proves():
    releases = (ROOT / "docs/releases.md").read_text()
    entry = next(part for part in releases.split("\n## ") if "`trial_matrix.py audit`" in part)
    for text in (" ".join(entry.split()), " ".join(CODING.read_text().split())):
        # Status zero shows only the last pipeline, unless `||` joined it, and each before it that `&&` joined.
        assert "last pipeline" in text and "unless `||` joined it" in text and "that `&&` joined" in text, text[:200]
