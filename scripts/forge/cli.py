"""Forge cli."""

from __future__ import annotations

from typing import Any, NoReturn
from importlib import import_module

from . import exact_handoff_cli_shape, selects_handoff
from .delivery_cli import add_delivery_commands
from .team_cli import add_team_commands
import argparse
import sys

from . import output as _output
from . import models as _models
from . import policy as _policy
from . import session as _session

ALLOWANCE_HELP = "Optional total seconds for this plan's checks; persists across calls. Raise the total to continue."


def invoke_command(args: argparse.Namespace) -> int:
    from . import team_state, team_workflow

    module, handler = args.handler
    # Handoff answers in its closed canonical envelope, so its handler applies this rule itself.
    if getattr(args, "implementation_root", None) and module != "handoff":
        from . import detached_contract

        try:
            detached_contract.require_detached_host()
        except _models.DetachedImplementationError as exc:
            return _output.print_json(_models.detached_error_payload(exc, mode="detached-frozen"), 1)
    try:
        team_workflow.command_guard(args)
        code = getattr(import_module(f".{module}", __package__), handler)(args)
    except team_state.TeamError as exc:
        return _output.print_json({"success": False, "error_code": exc.code,
                                   "error": str(exc), "details": exc.details}, 1)
    from . import usage

    usage.link(args)
    return code


def command_catalog(args: argparse.Namespace) -> int:
    phase = getattr(args, "phase", None)
    commands = []
    for item in _policy.COMMAND_CATALOG:
        if phase and item["phase"] != phase and item["phase"] not in {"all", "quality", "utility"}:
            continue
        commands.append(
            dict(item)
            if getattr(args, "verbose", False)
            else {key: item[key] for key in ("name", "phase", "summary")}
        )
    return _output.print_json({"success": True, "phase_filter": phase, "commands": commands})


def add_quality_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--profile", choices=sorted(_policy.QUALITY_PROFILES), default="solo")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--export")
    parser.add_argument("--export-format", choices=["jsonl", "sarif"], default="jsonl")


def add_flight_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--flight",
        dest="flight_mode",
        choices=["auto", "strict", "advisory", "off"],
        default="auto",
        help="Run phase-aware flight gates automatically.",
    )


def command_help(name: str) -> str | None:
    return _policy.COMMAND_SUMMARIES.get(name)


class ZagrosiArgumentParser(argparse.ArgumentParser):
    def _print_message(self, message: str | None, file: Any = None) -> None:
        streams = _session._GATE_STREAMS.get()
        if streams is None:
            super()._print_message(message, file)
        elif message:
            streams[0 if file is sys.stdout else 1].write(message)

    def error(self, message: str) -> NoReturn:
        if self.prog.endswith(" implement-evidence-handoff"):
            raise SystemExit(2)
        super().error(message)


class VersionAction(argparse.Action):
    """`--version`: the release pyproject.toml holds, which both plugin manifests copy."""

    def __init__(self, option_strings: list[str], dest: str, **kwargs: Any) -> None:
        super().__init__(option_strings, dest, nargs=0, default=argparse.SUPPRESS, **kwargs)

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> NoReturn:
        from .doctor import release_version
        from .storage import current_plugin_root

        findings: list[_models.Finding] = []
        version = release_version(current_plugin_root(), findings)
        if version is None:
            parser.exit(1, f"{findings[0].path}: {findings[0].message}\n")
        parser._print_message(f"{_policy.PRODUCT} {version}\n", sys.stdout)  # as argparse's own version action
        parser.exit()


class SingleHandoffSectionAction(argparse.Action):
    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str,
        option_string: str | None = None,
    ) -> None:
        if getattr(namespace, self.dest, None) is not None:
            parser.error("privileged evidence handoff accepts exactly one section selector")
        setattr(namespace, self.dest, values)


def add_project_commands(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("project-setup", aliases=["project", "zagrosi-project-setup", "deep-project-setup"], help=command_help("project-setup"))
    p.add_argument("--file", help="Markdown requirements file. Optional when --brief is provided.")
    p.add_argument("--brief", help="Chat-supplied project brief to materialize into requirements.md.")
    p.add_argument("--planning-dir", help="Directory for generated project artifacts when using --brief.")
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES), default=_policy.DEFAULT_DEPTH)
    p.add_argument("--plugin-root")
    add_flight_args(p)
    p.set_defaults(func=invoke_command, handler=('workflows', 'deep_project_setup'))

    p = sub.add_parser("project-create-dirs", aliases=["zagrosi-project-create-dirs", "deep-project-create-dirs"], help=command_help("project-create-dirs"))
    p.add_argument("--planning-dir", required=True)
    add_flight_args(p)
    p.set_defaults(func=invoke_command, handler=('workflows', 'deep_project_create_dirs'))

    p = sub.add_parser("lint-project-manifest")
    p.add_argument("--planning-dir", required=True)
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('projects', 'lint_project_manifest'))


def add_plan_commands(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("plan-setup", aliases=["plan", "zagrosi-plan-setup", "deep-plan-setup"], help=command_help("plan-setup"))
    p.add_argument("--file", required=True)
    p.add_argument("--plugin-root")
    p.add_argument("--target-dir")
    p.add_argument("--write-evidence", action="store_true")
    p.add_argument("--for-detached", action="store_true", help="Prepare physical artifacts for detached implementation.")
    p.add_argument("--state-first", action="store_true", help="Opt into a lean plan kept as plan.md, status.json and notes.md.")
    p.add_argument("--review-mode", choices=["agent_review", "codex_review", "external_llm", "skip"], default="agent_review")
    p.add_argument("--model", action="append", help="The model writing the plan: the ID the host reports, else the model passed, else host default; repeat for each. Saved when the plan is new.")
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES), default=_policy.DEFAULT_DEPTH)
    p.add_argument("--sealed-tests", choices=["auto", "on", "off"],
                   help="Require acceptance tests sealed apart from the implementer; auto is on at standard and deep in Git.")
    add_flight_args(p)
    p.set_defaults(func=invoke_command, handler=('workflows', 'deep_plan_setup'))

    p = sub.add_parser("plan-check-sections", aliases=["zagrosi-plan-check-sections", "deep-plan-check-sections"], help=command_help("plan-check-sections"))
    p.add_argument("--planning-dir", required=True)
    p.set_defaults(func=invoke_command, handler=('prompts', 'deep_plan_check_sections'))

    p = sub.add_parser(
        "plan-generate-section-prompts",
        aliases=["zagrosi-plan-generate-section-prompts", "deep-plan-generate-section-prompts"],
        help=command_help("plan-generate-section-prompts"),
    )
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES), default=_policy.DEFAULT_DEPTH)
    p.add_argument("--batch-size", type=int, default=4)
    p.add_argument("--all", action="store_true")
    p.set_defaults(func=invoke_command, handler=('prompts', 'deep_plan_generate_section_prompts'))

    p = sub.add_parser("examples-round")
    p.add_argument("--planning-dir", required=True)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--candidates", help="JSON file with interpretations and candidate examples.")
    source.add_argument("--show", action="store_true", help="Show the saved round again.")
    p.set_defaults(func=invoke_command, handler=('example_rounds', 'examples_round'))

    p = sub.add_parser("examples-record")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--answers", required=True, help="JSON file mapping each example ID to its answer.")
    p.set_defaults(func=invoke_command, handler=('example_rounds', 'examples_record'))

    p = sub.add_parser("lint-plan", help=command_help("lint-plan"))
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES))
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('validation', 'lint_plan'))

    p = sub.add_parser("review-capabilities", help=command_help("review-capabilities"))
    p.add_argument("--planning-dir")
    p.add_argument("--config")
    p.set_defaults(func=invoke_command, handler=('capabilities', 'review_capabilities'))

    p = sub.add_parser("planning-consistency", help=command_help("planning-consistency"))
    p.add_argument("--planning-dir", required=True)
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('planning_tools', 'planning_consistency'))

    p = sub.add_parser("traceability", help=command_help("traceability"))
    p.add_argument("--planning-dir", required=True)
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('traceability', 'traceability'))

    p = sub.add_parser("journey-status", help="Show the current evidence for each acceptance journey.")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--target-dir")
    p.add_argument("--section", required=True)
    p.set_defaults(func=invoke_command, handler=("journeys", "status"))

    p = sub.add_parser("attest-build", help="Write an in-toto statement binding finished evidence to the Git tree.")
    p.add_argument("--planning-dir", required=True, help="Planning folder of the finished compact plan.")
    p.add_argument("--target-dir", help="Repository root; default: the plan's configured target or the current directory.")
    p.set_defaults(func=invoke_command, handler=("attestation", "build"))
    p = sub.add_parser("attest-verify", help="Check statements against the checkout and its records, offline.")
    selected = p.add_mutually_exclusive_group(required=True)
    selected.add_argument("--statement", help="Statement file to verify, relative to the current directory.")
    selected.add_argument("--changed-since", metavar="REV", help="Verify statements added or changed since the merge base.")
    p.add_argument("--target-dir", help="Repository root; default: the work tree holding the current directory.")
    p.add_argument("--require-records", action="store_true", help="Fail when records cannot be rechecked.")
    p.add_argument("--predicate-output", help="Write the verified predicate here for signing.")
    p.set_defaults(func=invoke_command, handler=("attestation", "verify"))
    p = sub.add_parser("certificate", help="Render a verified statement as a delivery certificate, or recheck one.")
    actions = p.add_subparsers(dest="certificate_action", required=True)
    p = actions.add_parser("build", help="Write one self-contained HTML certificate a client can read, offline.")
    p.add_argument("statement", help="Statement file, relative to the current directory.")
    p.add_argument("--output", help="Certificate file outside the checkout; default: beside the checkout, named "
                                    "after it and the statement, ending .certificate.html.")
    p.set_defaults(func=invoke_command, handler=("certificate", "build"))
    p = actions.add_parser("verify", help="Recheck a certificate's statement and records, then every byte of it.")
    p.add_argument("certificate", help="Certificate file, relative to the current directory.")
    p.add_argument("--statement", help="Check against this statement file instead of the embedded one.")
    p.set_defaults(func=invoke_command, handler=("certificate", "verify"))
    for p in actions.choices.values():
        p.add_argument("--target-dir", help="Repository root; default: the work tree holding the current directory.")
    p = sub.add_parser("section-estimates")
    p.add_argument("--planning-dir", required=True)
    p.set_defaults(func=invoke_command, handler=('scheduling', 'section_estimates'))

    p = sub.add_parser("trace-export")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--format", choices=["json", "csv", "md"], default="json")
    p.add_argument("--output")
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('prompts', 'trace_export'))

    p = sub.add_parser("agent-prompts")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--type", choices=["all", *sorted(_policy.PROMPT_TYPES)], default="all")
    p.set_defaults(func=invoke_command, handler=('prompts', 'agent_prompts'))

    p = sub.add_parser("context-budget")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--max-words", type=int, default=3000)
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('context', 'context_budget'))

    p = sub.add_parser("lint-plan-artifacts")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--for-detached", dest="allow_compact", action="store_false", help="Check physical plan/review compatibility before freezing detached inputs.")
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('validation', 'lint_plan_artifacts'))

    p = sub.add_parser("assumption-ledger")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--write", action="store_true")
    p.set_defaults(func=invoke_command, handler=('context', 'assumption_ledger'))

    p = sub.add_parser("context-brief", help=command_help("context-brief"))
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--section")
    p.add_argument("--lines-per-artifact", type=int, default=20)
    p.add_argument("--max-words", type=int, default=2000)
    p.add_argument("--output")
    p.set_defaults(func=invoke_command, handler=('context', 'context_brief'))

    p = sub.add_parser("tdd-skeletons")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--framework", choices=["pytest", "vitest", "go", "rust"], default="pytest")
    p.add_argument("--implementation-root", help="Existing external detached implementation root.")
    p.add_argument("--output-dir")
    p.set_defaults(func=invoke_command, handler=('context', 'tdd_skeletons'))

    p = sub.add_parser("plan-diff")
    p.add_argument("--before", required=True)
    p.add_argument("--after", required=True)
    p.set_defaults(func=invoke_command, handler=('context', 'plan_diff'))

    p = sub.add_parser("review-board-prompts")
    p.add_argument("--planning-dir", required=True)
    p.set_defaults(func=invoke_command, handler=('planning_tools', 'review_board_prompts'))


def add_implement_commands(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("implement-setup", aliases=["implement", "zagrosi-implement-setup", "deep-implement-setup"], help=command_help("implement-setup"))
    p.add_argument("--sections-dir", required=True)
    p.add_argument("--target-dir")
    p.add_argument("--section", help="Activate a ready mutable section; defaults to the next section.")
    p.add_argument("--plugin-root")
    p.add_argument("--implementation-root", help="External state/review/evidence/pinner root; activates detached frozen-planning mode.")
    p.add_argument("--admission-pinner", help="External canonical admission pinner required with --implementation-root.")
    p.add_argument("--expected-admission-pinner-sha256", help="Exact complete-file sha256 identity required for --admission-pinner.")
    p.add_argument("--expected-implement-tool-sha256", help="Exact complete-file sha256 of the running scripts/zagrosi_skills.py required in detached mode.")
    p.add_argument("--expected-implement-skill-sha256", help=f"Exact complete-file sha256 of skills/{_policy.SKILLS['implement']}/SKILL.md required in detached mode.")
    p.add_argument("--expected-implement-test-sha256", help="Exact complete-file sha256 of tests/test_zagrosi_skills.py required in detached mode.")
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES), default=_policy.DEFAULT_DEPTH)
    p.add_argument("--profile", choices=sorted(_policy.QUALITY_PROFILES), help="Use the saved mutable profile when omitted; new and detached workflows default to solo.")
    add_flight_args(p)
    p.set_defaults(func=invoke_command, handler=('workflows', 'deep_implement_setup'))

    p = sub.add_parser("implement-evidence-handoff", help=command_help("implement-evidence-handoff"))
    p.add_argument("--implementation-root", required=True)
    p.add_argument(
        "--section",
        required=True,
        choices=("S26", "S28"),  # Matches the entrypoint's frozen wire selectors.
        action=SingleHandoffSectionAction,
    )
    p.set_defaults(func=invoke_command, handler=('handoff', 'detached_implement_evidence_handoff'))

    p = sub.add_parser(
        "implement-record-section",
        aliases=["zagrosi-implement-record-section", "deep-implement-record-section"],
        help=command_help("implement-record-section"),
    )
    p.add_argument("--sections-dir", required=True)
    p.add_argument("--section", required=True)
    p.add_argument("--commit")
    p.add_argument("--notes")
    p.add_argument("--file", action="append", dest="files_changed", default=[])
    p.add_argument("--test-file", action="append", dest="test_files", default=[])
    p.add_argument("--review-artifact", action="append", dest="review_artifacts", default=[])
    p.add_argument("--review-status", choices=["pass", "fixed", _policy.DEFERRED_REVIEW, "blocked"],
                   help=f"{_policy.DEFERRED_REVIEW}: a lean plan with several sections leaves this section's fresh "
                        "review to the whole-change review.")
    p.add_argument("--model", action="append", help="The model that wrote the section: the ID the host reports, else the model passed, else host default; repeat for each.")
    p.add_argument("--review-model", action="append", help="The section reviewer's model: the ID the host reports, else the model passed, else host default; repeat for each.")
    p.add_argument("--evidence-row", action="append", dest="evidence_rows", default=[], help="Detached canonical evidence binding as lower_snake_name=path.")
    p.add_argument("--verification", action="append", default=[])
    p.add_argument("--verification-outcome", choices=["passed", "failed", "timed_out", "skipped", "pending"])
    p.add_argument("--verification-source", choices=["attestation", "inspection"])
    p.add_argument("--verification-receipt", help="Fresh section receipt produced by implement-verify.")
    p.add_argument("--red-waiver", nargs=2, metavar=("KIND", "REASON"),
                   help="Record why no captured red run precedes the green: KIND docs, config, refactor or manual.")
    p.add_argument("--commit-status")
    p.add_argument("--target-dir")
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES), default=_policy.DEFAULT_DEPTH)
    p.add_argument("--profile", choices=sorted(_policy.QUALITY_PROFILES), help="Use the saved mutable profile when omitted; new and detached workflows default to solo.")
    p.add_argument("--write-report", action="store_true")
    p.add_argument("--implementation-root", help="External detached implementation root created by implement-setup.")
    add_flight_args(p)
    p.set_defaults(func=invoke_command, handler=('workflows', 'deep_implement_record_section'))

    p = sub.add_parser("implement-verify", help="Capture checks for mutable workflows; detached-frozen retains its separate pinned evidence contract.")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--target-dir")
    p.add_argument("--section", help="Omit for the required final integration receipt.")
    p.add_argument("--journey", help="Capture one declared acceptance journey with its explicit check argv.")
    p.add_argument("--stage", choices=["baseline", "candidate"], help="Capture the declared caller checks before or after source changes.")
    p.add_argument("--integration", action="store_true", help="With --section, also record final integration from this same full-suite run.")
    p.add_argument("--timeout", type=float, default=540, help="Seconds before the check stops; the default stays under 10-minute host command limits.")
    p.add_argument("--allowance-seconds", type=float, help=ALLOWANCE_HELP)
    p.add_argument("--source", choices=["attestation", "inspection"])
    p.add_argument("--outcome", choices=["passed", "failed", "timed_out", "skipped", "pending"])
    p.add_argument("--evidence", action="append", default=[])
    p.add_argument("command_argv", nargs=argparse.REMAINDER, help="Explicit argument vector after --; never read from the plan.")
    p.set_defaults(func=invoke_command, handler=('verification', 'implement_verify'))

    p = sub.add_parser("review-map", help="Classify changed lines as proven, weak or unproven against the integration receipt.")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--target-dir")
    p.add_argument("--base", required=True, help="Commit to measure from, through its merge base with HEAD.")
    p.add_argument("--coverage", action="append", default=[], help="coverage.py JSON, Istanbul JSON or lcov report; repeat to merge.")
    p.add_argument("--mutations", help="Mutation results; default implementation/verification/mutation.json when present.")
    p.add_argument("--timeout", type=float, default=540, help="Seconds before a coverage command stops.")
    p.add_argument("--allowance-seconds", type=float, help="Optional total seconds for this plan's checks, as implement-verify takes it.")
    p.add_argument("command_argv", nargs=argparse.REMAINDER, help="Coverage command after --; {coverage_dir} names its report folder.")
    p.set_defaults(func=invoke_command, handler=('review_map', 'run'))

    PLAN_FOLDER_HELP = "Plan folder holding sections/index.md, such as planning/feature."
    p = sub.add_parser("review-findings", help="Check that each review finding cites a location and matching evidence.")
    actions = p.add_subparsers(dest="findings_action", required=True)
    for action, text in (("check", "Mark findings whose location, quotes or receipts do not match the files unsupported."),
                         ("confirm", "Run one fresh check for a finding; its own nonzero exit or a timeout confirms it.")):
        p = actions.add_parser(action, help=text)
        p.add_argument("--report", required=True, help="Saved review under the plan's implementation/code_review folder.")
        p.add_argument("--planning-dir", required=True, help=PLAN_FOLDER_HELP)
        if action == "check":
            p.add_argument("--target-dir", help="Repository the findings cite; default: the plan's target.")
        if action == "confirm":
            p.add_argument("--target-dir", required=True, help="Repository the check runs in, as for check.")
            p.add_argument("--finding", required=True, help="Finding ID from check, such as F2.")
            p.add_argument("--timeout", type=float, default=540, help="Seconds before the check stops.")
            p.add_argument("--allowance-seconds", type=float, help=ALLOWANCE_HELP)
            p.add_argument("command_argv", nargs=argparse.REMAINDER, help="Check argv after --; never read from a report.")
        p.set_defaults(func=invoke_command, handler=("review_findings", action))

    p = sub.add_parser("usertest-exhibit", help="Record a user-test screenshot, clip, transcript or response as a non-verifying exhibit.")
    p.add_argument("--planning-dir", required=True, help=PLAN_FOLDER_HELP)
    p.add_argument("--target-dir", help="Repository the test ran on; default: the plan's target.")
    p.add_argument("--evidence-dir", required=True, help="Evidence folder outside the repository; the file stays there.")
    p.add_argument("--file", required=True, help="Exhibit file, relative to --evidence-dir.")
    p.add_argument("--req", action="append", required=True, help="Requirement the exhibit shows, such as REQ-001; repeat for more.")
    p.add_argument("--commit", default="HEAD", help="Commit the test ran on; default HEAD.")
    p.set_defaults(func=invoke_command, handler=("exhibits", "record"))

    p = sub.add_parser("review-packet", help="Write the one-page human review packet from the plan's saved records.")
    p.add_argument("--planning-dir", required=True, help=PLAN_FOLDER_HELP)
    p.add_argument("--target-dir", help="Repository the plan built; default: the plan's target.")
    p.add_argument("--bundle", help="New or empty folder outside the repository for a shareable copy with its exhibits; nothing is uploaded.")
    p.set_defaults(func=invoke_command, handler=("review_packet", "build"))

    p = sub.add_parser("next-section", help=command_help("next-section"))
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--target-dir")
    p.add_argument("--profile", choices=sorted(_policy.QUALITY_PROFILES))
    p.add_argument("--max-words", type=int, default=2000, help="Complete section context budget; oversized packets include an adjusted retry.")
    p.add_argument("--implementation-root", help="External detached implementation root created by implement-setup.")
    p.set_defaults(func=invoke_command, handler=('scheduling', 'next_section'))

    p = sub.add_parser("parallel-plan", help=command_help("parallel-plan"))
    p.add_argument("--planning-dir", required=True)
    p.set_defaults(func=invoke_command, handler=('scheduling', 'parallel_plan'))

    p = sub.add_parser("patch-scope")
    p.add_argument("--section-file", required=True)
    p.add_argument("--repo", default=".")
    p.add_argument("--diff-file")
    p.add_argument("--staged", action="store_true")
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('diffs', 'patch_scope'))

    p = sub.add_parser("commit-message")
    p.add_argument("--section-file", required=True)
    p.add_argument("--style", choices=["conventional", "simple"], default="conventional")
    p.set_defaults(func=invoke_command, handler=('diffs', 'commit_message'))

    p = sub.add_parser("implementation-drift")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--repo", default=".")
    p.add_argument("--diff-file")
    p.add_argument("--staged", action="store_true")
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('diffs', 'implementation_drift'))

    p = sub.add_parser("implementation-packet", help=command_help("implementation-packet"))
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--section", required=True)
    p.add_argument("--implementation-root", help="Existing external detached implementation root.")
    p.add_argument("--output-dir")
    p.add_argument("--max-words", type=int, default=2000)
    p.set_defaults(func=invoke_command, handler=('context', 'implementation_packet'))

    p = sub.add_parser("implement-progress", help=command_help("implement-progress"))
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--implementation-root", help="External detached implementation root created by implement-setup.")
    p.add_argument("--section", required=True)
    p.add_argument("--stage", choices=["started", "red", "green", "refactor", "review", "verified", "recorded", "baseline", "done",
                                       "blocked", "disputed", "amended"],
                   required=True, help="baseline and done apply to state-first plans. blocked and disputed end an ordinary "
                                       "section unproven: they need --reason and --receipt, --requirement or both. amended "
                                       "records a contract change made after review or a ruling: it needs --reason, "
                                       "unless a rerun only binds the step an earlier run saved.")
    p.add_argument("--command")
    p.add_argument("--result")
    p.add_argument("--notes")
    p.add_argument("--reason", help="Blocked or disputed: one line, not a placeholder, saying why the section cannot "
                                    "be done as written. "
                                    "Amended: the review finding or ruling that changed the contract.")
    p.add_argument("--receipt", help="Blocked or disputed: this section's current implement-verify receipt, failed or "
                                     "timed out against current inputs.")
    p.add_argument("--requirement", help="Blocked or disputed: a REQ-* this section names that it cannot meet as written.")
    p.add_argument("--file", action="append", dest="files", default=[],
                   help="State-first done: files the section changed; defaults to files changed since the last status write.")
    p.add_argument("--review-status", choices=["pass", "fixed", "blocked"], help="State-first done: the review verdict.")
    p.add_argument("--timeout", type=float, default=540, help="Seconds before a state-first check stops.")
    p.add_argument("--allowance-seconds", type=float, help="Optional total seconds for this plan's checks; persists across calls.")
    p.add_argument("command_argv", nargs=argparse.REMAINDER, help="State-first baseline or done: the check after --.")
    p.set_defaults(func=invoke_command, handler=('scheduling', 'implement_progress'))

    p = sub.add_parser("implement-reanchor", help="Re-anchor a required section's compatibility pair after review "
                                                  "changed its Compatibility declaration.")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--target-dir")
    p.add_argument("--section", required=True)
    p.add_argument("--reason", required=True, help="The review finding or ruling that changed the declaration: one "
                                                   "printable line, not a placeholder.")
    p.add_argument("--base", help="Only when the declaration adds source paths: the commit holding their original "
                                  "source, HEAD or an ancestor authored and committed before activation that "
                                  "reproduces every source hash the pair recorded.")
    p.set_defaults(func=invoke_command, handler=('reanchor', 'implement_reanchor'))

    p = sub.add_parser("integrity-scan", help="List skipped, deleted or loosened tests and new suppressions since the implementation base.")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--target-dir")
    p.add_argument("--base", help="Commit the change starts from; saved for later scans and the final postflight.")
    p.add_argument("--justify", nargs=2, action="append", default=[], metavar=("ID", "REASON"),
                   help="Record why a flagged loosening is right.")
    p.set_defaults(func=invoke_command, handler=('integrity', 'integrity_scan'))

    p = sub.add_parser("direct", help="Run a small change as one record: red, green, integration and review.")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--stage", choices=["start", "red", "baseline", "green", "integration", "review", "convert"], required=True)
    p.add_argument("--request", help="start: the change, verbatim.")
    p.add_argument("--target-dir", help="start: the Git target; defaults to the current directory.")
    p.add_argument("--notes", help="review: 'Whole-change rulings: <model>: <rulings>' or 'Not reviewed: <reason>'; "
                   "captured stages: an optional note.")
    p.add_argument("--timeout", type=float, default=540, help="Seconds before a check stops.")
    p.add_argument("--allowance-seconds", type=float, help="Optional total seconds for this record's checks; persists across calls.")
    p.add_argument("command_argv", nargs=argparse.REMAINDER, help="red, baseline, green and integration: the check after --.")
    p.set_defaults(func=invoke_command, handler=('direct', 'run'))


def add_debug_commands(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("debug-record", help=command_help("debug-record"))
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--target-dir", help="Where captured commands run; defaults to the implement-setup target, else the working directory.")
    p.add_argument("--timeout", type=float, default=540, help="Seconds before a captured command stops.")
    p.add_argument("--allowance-seconds", type=float, help=ALLOWANCE_HELP)
    entry = p.add_mutually_exclusive_group(required=True)
    for kind, text in (("symptom", "Expected against observed behavior; its failing command follows --."),
                       ("hypothesis", "A possible cause; needs --falsifier."),
                       ("evidence", "What you changed or observed; optionally --about and --verdict, and a command after --."),
                       ("cause", "The root cause and how it produces the symptom; needs --cites."),
                       ("fix", "A fix attempt; its check follows --, or --failed."),
                       ("escalation", "The decision after failed fixes; needs --route."),
                       ("lesson", "What would have caught this earlier; needs --applies-when.")):
        entry.add_argument(f"--{kind}", metavar="TEXT", help=text)
    p.add_argument("--falsifier", help="Hypothesis: an observation that would rule it out.")
    p.add_argument("--rank", type=int, help="Hypothesis: 1 is the most likely; defaults after the case's last.")
    p.add_argument("--about", help="Evidence: the hypothesis it tests, such as H1.")
    p.add_argument("--verdict", choices=["supports", "refutes"], help="Evidence: what it shows about --about.")
    p.add_argument("--cites", action="append", default=[], help="Cause: evidence that shows it, such as E2; repeatable.")
    p.add_argument("--failed", action="store_true", help="Fix: a failure seen without a capture, such as a broken check.")
    p.add_argument("--req", help="Fix: the requirement it restores, such as REQ-003; required with a check when the plan lists requirements.")
    p.add_argument("--spec-delta", action="store_true", help="Fix: the requirement itself changed under ## Spec deltas in the spec.")
    p.add_argument("--route", choices=["design", "model", "user"], help="Escalation: what happens next.")
    p.add_argument("--applies-when", help="Lesson: the code or situation it applies to.")
    p.add_argument("command_argv", nargs=argparse.REMAINDER, help=f"The command {_policy.PRODUCT} runs for --symptom, --evidence or --fix.")
    p.set_defaults(func=invoke_command, handler=('debugging', 'debug_record'))


def add_sealed_commands(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser("sealed-tests", help="Seal acceptance tests at Plan; reveal, run and gate them at Finish.")
    actions = parser.add_subparsers(dest="sealed_action", required=True)
    for action, help_text in (("seal", "Archive staged tests and their run command; record only a commitment and counts."),
                              ("reveal", "At Finish, check the commitment and leaks, then write the sealed tests."),
                              ("run", "Run the sealed command over the revealed tests.")):
        p = actions.add_parser(action, help=help_text)
        p.add_argument("--planning-dir", required=True)
        p.add_argument("--target-dir")
        p.set_defaults(func=invoke_command, handler=("sealed", action))
        if action == "seal":
            p.add_argument("--from", dest="staging", required=True, help="Folder outside the repository holding the staged tests.")
            p.add_argument("--author", required=True, help="Provider and model or agent that wrote the tests.")
            p.add_argument("--reseal-reason", help="Required after implementation starts; recorded in the plan.")
            p.add_argument("--mutation-threshold", type=float, help="Mutation score the Finish gate requires (default 0.6).")
            p.add_argument("command_argv", nargs=argparse.REMAINDER, help="Sealed-test command after --; it must name every sealed file.")
        if action == "run":
            p.add_argument("--timeout", type=float, default=540)
    p = sub.add_parser("mutation-gate", help="Mutate changed lines in a copy of the target; gate the score at the sealed threshold.")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--target-dir")
    p.add_argument("--report", help="Report the command writes, relative to the target: Stryker JSON, PIT mutations.xml or cosmic-ray dump.")
    p.add_argument("--timeout", type=float, default=540, help="Seconds for the baseline or the tool run.")
    p.add_argument("--estimate", action="store_true", help="Count mutants and project the time without writing a record.")
    p.add_argument("--keep-env", action="append", default=[], metavar="NAME",
                   help="Pass this variable to the copy although its name looks secret; repeat for more (recorded by name).")
    p.add_argument("command_argv", nargs=argparse.REMAINDER, help="Test command, or the mutation tool's with --report, after --.")
    p.set_defaults(func=invoke_command, handler=("mutation", "run"))
    p = sub.add_parser("differential-check", help="Run the declared probes on the base and the change in copies; record divergences.")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--target-dir")
    p.add_argument("--base", help="Ref to compare with, through its merge base with HEAD; default the remote default branch.")
    p.add_argument("--timeout", type=float, default=120, help="Seconds per probe run unless the probe sets its own.")
    p.add_argument("--keep-env", action="append", default=[], metavar="NAME",
                   help="Pass this variable to the copies although its name looks secret; repeat for more (recorded by name).")
    p.add_argument("--approve", metavar="SHA256", help="Digest of the probes checked in the listing; nothing runs without it.")
    p.set_defaults(func=invoke_command, handler=("differential", "run"))


def add_utility_commands(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("provider-status", help="Show optional reviewer availability without making model requests.")
    p.add_argument("--check-cli", action="store_true", help="Check native CLI version and review flags using bounded offline help probes.")
    p.add_argument("--check-auth", action="store_true", help="Ask native Codex/Claude CLIs for login status; never read credential stores.")
    p.set_defaults(func=invoke_command, handler=('providers', 'provider_status'))

    p = sub.add_parser("provider-review", help="Review one bounded packet using an explicitly selected provider.")
    p.add_argument("--provider", required=True,
                   help="Reviewer from provider-status, or a name paired with --adapter.")
    p.add_argument("--model", help="Exact model ID. Required for API reviewers. Native CLIs may use their default.")
    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--timeout", type=float, default=120)
    p.add_argument("--adapter", help="Explicit JSON argv adapter for an additional provider.")
    p.set_defaults(func=invoke_command, handler=('providers', 'provider_review'))

    p = sub.add_parser("preflight", help=command_help("preflight"))
    p.add_argument("--phase", choices=["project", "plan", "implement", "release"], required=True)
    p.add_argument("--file")
    p.add_argument("--brief")
    p.add_argument("--planning-dir")
    p.add_argument("--sections-dir")
    p.add_argument("--target-dir")
    p.add_argument("--plugin-root")
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES), default=_policy.DEFAULT_DEPTH)
    p.add_argument("--write-evidence", action="store_true")
    p.add_argument("--run-tests", action="store_true")
    add_quality_args(p)
    add_flight_args(p)
    p.set_defaults(func=invoke_command, handler=('flights', 'preflight'))

    p = sub.add_parser("postflight", help=command_help("postflight"))
    p.add_argument("--phase", choices=["project", "plan", "implement", "release"], required=True)
    p.add_argument("--file")
    p.add_argument("--planning-dir")
    p.add_argument("--sections-dir")
    p.add_argument("--target-dir")
    p.add_argument("--plugin-root")
    p.add_argument("--section-file")
    p.add_argument("--diff-file")
    p.add_argument("--staged", action="store_true")
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES), default=_policy.DEFAULT_DEPTH)
    p.add_argument("--write-report", action="store_true")
    p.add_argument("--run-tests", action="store_true")
    add_quality_args(p)
    add_flight_args(p)
    p.set_defaults(func=invoke_command, handler=('flights', 'postflight'))

    p = sub.add_parser("lint-sections", help=command_help("lint-sections"))
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES))
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('validation', 'lint_sections'))

    p = sub.add_parser("lint-implementation-state")
    p.add_argument("--sections-dir", required=True)
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('state', 'lint_implementation_state'))

    p = sub.add_parser("status", help=command_help("status"))
    p.add_argument("--path", "--planning-dir", dest="path", required=True)
    p.set_defaults(func=invoke_command, handler=('status', 'status'))

    p = sub.add_parser("commands", aliases=["help-commands"], help=command_help("commands"))
    p.add_argument("--phase", choices=sorted({item["phase"] for item in _policy.COMMAND_CATALOG}))
    p.add_argument("--verbose", action="store_true", help="Include aliases and examples.")
    p.set_defaults(func=invoke_command, handler=("cli", "command_catalog"))

    p = sub.add_parser("workflow-options", help=command_help("workflow-options"))
    p.add_argument("--brief")
    p.add_argument("--spec-file")
    p.add_argument("--planning-dir")
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES))
    p.add_argument("--profile", choices=sorted(_policy.QUALITY_PROFILES), default="solo")
    p.set_defaults(func=invoke_command, handler=('capabilities', 'workflow_options'))

    p = sub.add_parser("capability-inventory", help=command_help("capability-inventory"))
    p.add_argument("--plugin-root")
    p.add_argument("--config")
    p.add_argument("--planning-dir")
    p.set_defaults(func=invoke_command, handler=('capabilities', 'capability_inventory'))

    p = sub.add_parser("doctor", help=command_help("doctor"))
    p.add_argument("--plugin-root")
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('doctor', 'doctor'))

    p = sub.add_parser("lint-interview")
    p.add_argument("--phase", choices=["project", "plan"], required=True)
    p.add_argument("--planning-dir", required=True)
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('projects', 'lint_interview'))

    p = sub.add_parser("update-check", help=command_help("update-check"))
    p.add_argument("--plugin-root", default=".")
    p.add_argument("--config")
    p.set_defaults(func=invoke_command, handler=('installation', 'update_check'))

    p = sub.add_parser("install-codex", aliases=["install", "install-plugin"], help=command_help("install-codex"))
    p.add_argument("--plugin-root", default=".")
    p.add_argument("--config")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-backup", action="store_true")
    p.add_argument(
        "--verify-codex",
        action="store_true",
        help="Fail if the codex CLI is unavailable or the installed skills are not visible.",
    )
    p.add_argument("--no-verify-codex", action="store_true", help="Skip codex debug prompt-input verification.")
    p.set_defaults(func=invoke_command, handler=('installation', 'install_codex'))

    p = sub.add_parser("self-update", help=command_help("self-update"))
    p.add_argument("--plugin-root", default=".")
    p.add_argument("--config")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-backup", action="store_true")
    p.add_argument(
        "--verify-codex",
        action="store_true",
        help="Fail if the codex CLI is unavailable or the installed skills are not visible.",
    )
    p.add_argument("--no-verify-codex", action="store_true", help="Skip codex debug prompt-input verification.")
    p.set_defaults(func=invoke_command, handler=('installation', 'install_codex'))

    p = sub.add_parser("extract-requirements")
    p.add_argument("--file", required=True)
    p.add_argument("--write", action="store_true")
    p.set_defaults(func=invoke_command, handler=('prompts', 'extract_requirements'))

    p = sub.add_parser("score", aliases=["forge-score"], help=command_help("score"))
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES), default=_policy.DEFAULT_DEPTH)
    p.add_argument("--min-files", type=int, default=3)
    p.add_argument("--max-files", type=int, default=8)
    p.add_argument("--write-history", action="store_true")
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('scoring', 'forge_score'))

    p = sub.add_parser("lint-evidence", help=command_help("lint-evidence"))
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--min-files", type=int, default=3)
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('validation', 'lint_evidence'))

    p = sub.add_parser("lint-implementation-readiness", help=command_help("lint-implementation-readiness"))
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--max-files", type=int, default=8)
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('scoring', 'lint_implementation_readiness'))

    p = sub.add_parser("lint-review-integration")
    p.add_argument("--planning-dir", required=True)
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('validation', 'lint_review_integration'))

    p = sub.add_parser("lint-artifact-schema")
    p.add_argument("--planning-dir", required=True)
    add_quality_args(p)
    p.set_defaults(func=invoke_command, handler=('validation', 'lint_artifact_schema'))

    p = sub.add_parser("suggest-section-splits")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--max-files", type=int, default=8)
    p.add_argument("--max-words", type=int, default=700)
    p.set_defaults(func=invoke_command, handler=('planning_tools', 'suggest_section_splits'))

    p = sub.add_parser("codebase-evidence", help=command_help("codebase-evidence"))
    p.add_argument("--target-dir", default=".")
    p.add_argument("--planning-dir")
    p.add_argument("--max-tests", type=int, default=80)
    p.add_argument("--write", action="store_true")
    p.set_defaults(func=invoke_command, handler=('evidence', 'codebase_evidence'))

    p = sub.add_parser("build-report", help="Summarize recorded checks, review rounds and model usage.")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--section", action="append", default=[], help="Limit reporting to this section (repeatable).")
    p.add_argument("--group", action="append", default=[], metavar="HANDOFF", help="Select a section-group handoff or verification.")
    p.add_argument("--usage", nargs=2, action="append", default=[], metavar=("SCOPE", "FILE"))
    p.add_argument("--review", nargs=2, action="append", default=[], metavar=("SCOPE", "FILE"))
    p.set_defaults(func=invoke_command, handler=('build_measurements', 'run'))

    p = sub.add_parser("why", help=f"Explain a line or a requirement from {_policy.PRODUCT} records.")
    p.add_argument("target", help="PATH:LINE, or a requirement ID such as REQ-12.")
    p.add_argument("--planning-dir", action="append", dest="planning_dirs",
                   help="Planning directory to read (repeatable); defaults to those found in the repository.")
    p.add_argument("--target-dir", help="Repository to explain; defaults to the current directory.")
    p.set_defaults(func=invoke_command, handler=("why", "why_command"))

    p = sub.add_parser("provenance-record", help="Record or replace a finished plan's provenance map.")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--target-dir", help="Implementation target; defaults to the plan's saved target.")
    p.add_argument("--base", help="Commit the map counts from, or root for the whole history.")
    p.set_defaults(func=invoke_command, handler=("provenance", "record_command"))

    p = sub.add_parser("report")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES), default=_policy.DEFAULT_DEPTH)
    p.add_argument("--profile", choices=sorted(_policy.QUALITY_PROFILES), default="solo")
    p.add_argument("--output")
    p.set_defaults(func=invoke_command, handler=('evaluations', 'html_report'))

    p = sub.add_parser("e2e-trial-record")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--target-repo")
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES), default=_policy.DEFAULT_DEPTH)
    p.add_argument("--profile", choices=sorted(_policy.QUALITY_PROFILES), default="solo")
    p.add_argument("--time-to-plan-minutes", type=float)
    p.add_argument("--implementation-success", choices=["unknown", "yes", "no", "partial"], default="unknown")
    p.add_argument("--rework-notes")
    p.add_argument("--notes")
    p.add_argument("--output-dir")
    p.set_defaults(func=invoke_command, handler=('evaluations', 'e2e_trial_record'))

    p = sub.add_parser("eval-suite", help=command_help("eval-suite"))
    p.add_argument("--examples-dir", default="examples")
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES), default=_policy.DEFAULT_DEPTH)
    p.add_argument("--profile", choices=sorted(_policy.QUALITY_PROFILES), default="solo")
    p.add_argument("--output")
    p.add_argument("--check-snapshots", action="store_true")
    p.add_argument("--update-snapshots", action="store_true")
    p.set_defaults(func=invoke_command, handler=('evaluations', 'eval_suite'))

    p = sub.add_parser("release-check", help=command_help("release-check"))
    p.add_argument("--plugin-root", default=".")
    p.add_argument("--run-tests", action="store_true")
    p.add_argument("--verbose", action="store_true", help="Include per-check commands and output tails on success.")
    p.set_defaults(func=invoke_command, handler=('installation', 'release_check'))

    p = sub.add_parser("write-governance-stubs")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES), default=_policy.DEFAULT_DEPTH)
    p.set_defaults(func=invoke_command, handler=('planning_tools', 'write_governance_stubs'))

    p = sub.add_parser("migrate")
    p.add_argument("--planning-dir", required=True)
    p.add_argument("--depth", choices=sorted(_policy.DEPTH_MODES), default=_policy.DEFAULT_DEPTH)
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=invoke_command, handler=('planning_tools', 'migrate'))


def build_parser() -> argparse.ArgumentParser:
    parser = ZagrosiArgumentParser(description=f"Helpers for {_policy.PRODUCT} skills")
    parser.add_argument("--pretty", action="store_true", help="Print a human-readable report instead of JSON.")
    parser.add_argument("--version", action=VersionAction, help=f"Print the {_policy.PRODUCT} version and exit.")
    sub = parser.add_subparsers(dest="command", required=True)
    worker = sub.add_parser("gate-batch")
    worker.set_defaults(func=invoke_command, handler=('gates', 'gate_batch_worker'))
    add_project_commands(sub)
    add_plan_commands(sub)
    add_implement_commands(sub)
    add_sealed_commands(sub)
    add_debug_commands(sub)
    add_utility_commands(sub)
    from .hooks import add_commands as add_hook_commands
    from .rules import add_commands as add_rule_commands
    from .section_groups import add_commands as add_section_groups
    add_delivery_commands(sub, invoke_command)
    add_team_commands(sub, invoke_command)
    add_section_groups(sub, invoke_command)
    add_hook_commands(sub, invoke_command)
    add_rule_commands(sub, invoke_command)
    return parser




def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if selects_handoff(raw_args) and not exact_handoff_cli_shape(raw_args):
        return 2
    boundary = raw_args.index("--") if "--" in raw_args else len(raw_args)
    pretty = "--pretty" in raw_args[:boundary]
    full_output = "--full-output" in raw_args[:boundary]
    raw_args = [item for item in raw_args[:boundary] if item not in {"--pretty", "--full-output"}] + raw_args[boundary:]
    parser = build_parser()
    args = parser.parse_args(raw_args)
    local_gates = (
        args.command in _policy.LOCAL_GATE_COMMANDS
        or args.handler[1] in {"deep_project_setup", "deep_plan_setup"}
        or (args.command in {"preflight", "postflight"} and args.phase in {"project", "plan"})
        or (args.command == "preflight" and args.phase == "implement")
    )
    read_cache = local_gates
    pretty = pretty or getattr(args, "pretty", False)
    agent_view = None
    subcommand = raw_args[0]  # implement-progress --command reuses args.command.
    if (not (pretty or full_output) and subcommand in _output.AGENT_VIEW_COMMANDS
            and not getattr(args, "implementation_root", None)):
        from .hosts import detect_host

        if detect_host() != "other":
            # Activation follows the setup or record entry that sent this section's packet; next-section always sends it.
            agent_view = {"repeat_packet": subcommand == "implement-setup" and bool(getattr(args, "section", None))}
    token = _session._CLI_CONTEXT.set({
        "parser": parser, "pretty": pretty,
        "full_output": full_output, "agent_view": agent_view,
        "local_gates": local_gates, "texts": {} if read_cache else None,
        "owned_paths": {} if read_cache else None,
    })
    try:
        return args.func(args)
    except _models.PlanningDepthError as exc:
        return _output.print_json({"success": False, "error": str(exc), "error_code": "invalid-planning-depth"}, 1)
    except _models.AmbiguousStateError as exc:
        return _output.print_json({"success": False, **_output.error_fields(exc)}, 1)
    finally:
        _session._CLI_CONTEXT.reset(token)
