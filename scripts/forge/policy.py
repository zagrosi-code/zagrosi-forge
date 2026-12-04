"""Forge policy."""

from __future__ import annotations

import re

SPLIT_RE = re.compile(r"^\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*$")


SPLIT_TOKEN_RE = re.compile(r"\b\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*\b")


SECTION_RE = re.compile(r"^section-\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*$")


SECTION_TOKEN_RE = re.compile(r"\bsection-\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*\b")


CONFIG_RE = re.compile(r"^[a-z][a-z0-9_]*:\s*.+$")


REQ_ID_RE = re.compile(r"\bREQ-[A-Z0-9][A-Z0-9-]*\b")


FILE_PATH_RE = re.compile(
    r"`?[\w./-]+\.(?:avif|css|gif|go|htm|html|ico|java|jpeg|jpg|js|json|jsx|less|md|php|png|py|rb|rs|sass|scss|sh|sql|svg|toml|ts|tsx|webp|yaml|yml)(?:`|\b)"
)


OWNED_PATH_RE = re.compile(r"^(?!/)(?!.*(?:^|/)\.{1,2}(?:/|$))(?!.*//)[\w.-]+(?:/[\w.-]+)*$")


OWNERSHIP_TITLE_RE = re.compile(
    r"\b(?:exact(?:\s+(?:file|path))?\s+ownership|(?:file|path)\s+ownership|owned\s+(?:files|paths))\b",
    re.IGNORECASE,
)


OWNERSHIP_DECLARATION_RE = re.compile(
    r"\b(?:(?:this|the)\s+section|it)\s+owns\s+exactly(?:\s+\w+){0,3}\s+(?:files?|paths?)\b"
    r"|\bonly these(?:\s+\w+){0,3}\s+paths?\s+may change\b",
    re.IGNORECASE,
)


SHELL_FENCE_LANGUAGES = frozenset({"bash", "sh", "shell", "zsh"})


SHELL_HEREDOC_DELIMITER_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")


# DEC-003: names written into users' repositories, current name first. Forge-era names stay
# readable and writable: existing state keeps receiving writes under the name it already has.
META_BLOCKS = (("NICODEEN_META", "END_NICODEEN_META"), ("FORGE_META", "END_FORGE_META"))


LEGACY_META_BLOCK = ("DEEP_META", "END_DEEP_META")


SCAFFOLD_MARKERS = ("<!-- NICODEEN_SCAFFOLD -->", "<!-- FORGE_SCAFFOLD -->")


STATE_DIRS = (".nicodeen", ".forge")


# attest-build writes statements under the first; Forge-era statements under the other still verify.
EVIDENCE_DIRS = tuple(f"{name}/evidence" for name in STATE_DIRS)


# What plan commands write under a state directory. A plan at a repository root shares its state directories
# with repository markers such as team.json, so only these decide which name holds the plan's outputs.
PLAN_OUTPUTS = ("packets", "tdd-skeletons", "scores", "report.html", "trials")


PROGRESS_FILES = ("nicodeen-progress.json", "forge-progress.json")


# The lock files a plan keeps, relative to its implementation folder. A .gitignore there names exactly these, so
# `git add -A` leaves them out of commits.
PLAN_LOCKS = (".mutable-state.lock", *(f"{name}.lock" for name in PROGRESS_FILES), "debug.json.lock",
              "code_review/integrity.json.lock", "code_review/exhibits.json.lock", "code_review/rules.json.lock")
# A findings record's lock sits beside its saved review, in code_review or a folder below it, and is named for the
# review, so the .gitignore names those locks by this ending.
FINDINGS_LOCK_SUFFIX = ".findings.json.lock"


TEAM_REFS = ("refs/heads/nicodeen/team", "refs/heads/forge/team")


REF_NAMESPACES = ("refs/nicodeen/", "refs/forge/")


# Sealed tests: new seals write the current form; Forge-era seals keep theirs and still verify.
SEALED_REFS = tuple(f"{namespace}sealed/" for namespace in REF_NAMESPACES)


REQUIREMENT_MARKERS = ("nicodeen-req:", "forge-req:")


CANARY_PREFIXES = ("nicodeen-canary-", "forge-canary-")


# Mutation and coverage commands receive each variable under every prefix.
ENV_PREFIXES = ("NICODEEN", "FORGE")


# Product identity: plugin, marketplace, repository and skill names live only here.
PRODUCT = "nicodeen"


PLUGIN = "nicodeen"


MARKETPLACE = "zagrosi"


PLUGIN_ID = f"{PLUGIN}@{MARKETPLACE}"


# DEC-004: the Forge-era install that doctor and update-check report and install disables.
LEGACY_PLUGIN_ID = "zagrosi-forge@zagrosi"


REPOSITORY = "zagrosi-code/nicodeen"


REPOSITORY_URL = f"https://github.com/{REPOSITORY}"


SKILLS = {"entry": "nicodeen", "project": "project", "plan": "plan", "implement": "implement",
          "cleanup": "cleanup", "usertest": "usertest", "debug": "debug"}


def skill_ref(role: str) -> str:
    """A skill's plugin-scoped name, as messages cite it."""
    return f"{PLUGIN}:{SKILLS[role]}"


SKILL_REFS = tuple(skill_ref(role) for role in SKILLS)


# A split's next command may name the plan skill the way earlier releases did.
PLAN_INVOCATIONS = (skill_ref("plan"), "zagrosi-plan")


REVIEW_BOARD_PASSES = [
    "architecture",
    "test-strategy",
    "security-privacy",
    "migration-data",
    "product-ambiguity",
    "implementation-feasibility",
]


SENSITIVE_KEY_RE = re.compile(r"(token|secret|key|password|credential|authorization|bearer)", re.I)


# Whole words and their inflections: "auth" never matches "author", nor "data" "metadata".
RISK_TERMS = (
    r"(?:in)?secur\w*", r"privacy", r"o?auth(?:entic\w*|ori[sz]\w*|[nz]?\d*)", r"permissions?", r"migrat\w*",
    r"data(?:base)?s?", r"payments?", r"tokens?", r"secrets?", r"passwords?", r"credentials?", r"(?:en|de)crypt\w*",
)


RISK_TERM_RE = re.compile(r"\b(?:" + "|".join(RISK_TERMS) + r")\b", re.I)


WORKFLOW_AMBIGUITY_TERMS = ["choose", "either", "tradeoff", "unknown", "tbd"]


LOCAL_TOOL_NAMES = ["gh", "codex", "claude", "gemini", "grok", "opencode", "qwen", "kimi", "copilot", "vibe", "ollama", "agy"]


LEGACY_PLAN_FILES = ("codex-plan.md", "claude-plan.md")


# Legacy host-prefixed names win; plan.md is the host-neutral name.
PLAN_FILES = (*LEGACY_PLAN_FILES, "plan.md")


DEFAULT_DEPTH = "lean"


DEPTH_MODES = {"lean", "fast", "standard", "deep"}


# The section review status of a lean plan with several sections: Finish's whole-change review replaces each
# fresh section review, and the final postflight needs rulings from a review that ran declaring every such section.
DEFERRED_REVIEW = "deferred"


PROJECT_CONTRACT_VERSION = "compact-v1"


WORD_BUDGETS = {
    "lean": {
        "spec": 500,
        "research": 400,
        "plan": 800,
        "tdd": 400,
        "review": 150,
        "integration_notes": 150,
        "section_index": 150,
        "section": 300,
    },
    "fast": {
        "spec": 500,
        "research": 400,
        "plan": 800,
        "tdd": 400,
        "review": 150,
        "integration_notes": 150,
        "section_index": 150,
        "section": 300,
    },
    "standard": {
        "spec": 1200,
        "research": 1200,
        "plan": 2500,
        "tdd": 1200,
        "review": 500,
        "integration_notes": 500,
        "section_index": 500,
        "section": 700,
    },
    "deep": {
        "spec": 1800,
        "research": 1800,
        "plan": 4000,
        "tdd": 1600,
        "review": 800,
        "integration_notes": 800,
        "section_index": 700,
        "section": 1000,
    },
}


PROJECT_WORD_BUDGETS = {
    "lean": {"manifest": 300, "spec": 250},
    "fast": {"manifest": 300, "spec": 250},
    "standard": {"manifest": 700, "spec": 500},
    "deep": {"manifest": 1000, "spec": 800},
}


LEAN_PLAN_TERMS = {
    "goal": ["goal", "non-goal", "out of scope"],
    "evidence": ["current state", "current-state", "verified", "evidence"],
    "design-contract": ["design", "contract", "interface", "schema", "approach"],
    "testing": ["test", "expected failure", "verification"],
    "risk": ["risk", "security", "failure"],
    "rollback": ["rollback", "revert", "disable"],
    "acceptance": ["acceptance", "done when", "complete when"],
}


LEAN_SECTION_TERMS = {
    "goal": ["goal", "purpose"],
    "dependencies": ["dependencies", "depends on"],
    "tests-first": ["tests first", "expected failure", "red"],
    "implementation": ["implementation", "modify", "create"],
    "risks": ["risk", "failure", "rollback"],
    "acceptance": ["acceptance", "done when", "verification"],
}


STANDARD_PLAN_TERMS = {
    "rationale": ["why", "rationale", "tradeoff", "alternative"],
    "security-privacy": ["security", "privacy", "permission", "auth"],
    "migration": ["migration", "schema", "data migration", "backward", "compatibility"],
}


SECTION_INDEX_TERMS = {
    "dependencies": ["dependency", "dependencies", "depends on", "blocks"],
    "execution-order": ["execution order", "sequence", "run order"],
    "parallelization": ["parallel", "concurrent"],
}


SPLIT_SPEC_TERMS = {
    "acceptance-criteria": ["acceptance criteria", "done when", "success criteria"],
    "scope": ["in scope", "out of scope", "non-goals"],
    "testing": ["test", "tests", "verification"],
    "dependencies": ["dependency", "dependencies", "depends on", "input", "output"],
    "boundary": ["boundary", "owns", "ownership"],
    "risks-or-stops": ["risk", "open question", "unknown", "assumption", "stop"],
}


PROJECT_MANIFEST_TERMS = {
    **SECTION_INDEX_TERMS,
    "zagrosi-plan-commands": [f"${skill_ref('plan')}", *PLAN_INVOCATIONS, "$deep-plan", "deep-plan"],
    "cross-cutting-concerns": ["cross-cutting", "shared", "common"],
}


REVIEW_INTEGRATION_TERMS = {
    "accepted-review-items": ["accepted", "integrated", "changed", "updated"],
    "rejected-review-items": ["rejected", "deferred", "not accepted", "rationale"],
    "plan-edits": ["plan", "codex-plan.md", "section", "tdd"],
}


# A field left as a placeholder, such as `Risk: TODO` or `Security/privacy: TBD`, is unfinished and satisfies no term group.
UNFINISHED_FIELD_RE = re.compile(r"(?im)^[ \t]*(?:[-*+][ \t]+)?\w[\w /&().,'-]*:\s*(?:TBD|TODO|pending|<[^>]*>)\s*$")


RISK_EXAMPLE = "Risk: an empty label could raise; test_empty_label covers it."
TESTS_FIRST_EXAMPLE = "Tests first: test_trim_edges fails before the change."


# One line that satisfies every term group with the label; findings quote it.
TERM_EXAMPLES = {
    "goal": "Goal: trim label edges; non-goal: changing case.",
    "evidence": "Evidence: src/labels.py returns labels unchanged today.",
    "design-contract": "Design: trim inside the existing label helper; its interface stays the same.",
    "testing": "Test: test_trim_edges fails now and passes after the change.",
    "risk": RISK_EXAMPLE,
    "risks": RISK_EXAMPLE,
    "risks-or-stops": RISK_EXAMPLE,
    "rollback": "Rollback: revert src/labels.py and tests/test_labels.py.",
    "acceptance": "Acceptance: done when test_trim_edges passes.",
    "rationale": "Rationale: one helper serves every caller.",
    "security-privacy": "Security: labels carry no secrets or personal data.",
    "migration": "Migration: none; stored labels stay readable.",
    "dependencies": "Dependencies: none.",
    "tests-first": TESTS_FIRST_EXAMPLE,
    "tdd": TESTS_FIRST_EXAMPLE,
    "implementation": "Implementation: modify src/labels.py.",
    "execution-order": "Execution order: section-01-labels, then section-02-case.",
    "parallelization": "Parallel: none.",
    "contract": "Contract: label(text) returns text without edge spaces.",
    "commands": "Test command: uv run pytest tests/test_labels.py",
    "ownership": "This section owns src/labels.py and tests/test_labels.py.",
    "file-evidence": "Current state: src/labels.py returns labels unchanged.",
    "command-evidence": "Ran `uv run pytest tests/test_labels.py`: 3 passed.",
    "test-discovery": "Test discovery: tests/test_labels.py::test_trim_edges",
    "runtime-detection": "Runtime: Python 3.12 from pyproject.toml.",
    "assumption-ledger": "Assumption: labels are plain strings.",
    "acceptance-criteria": "Acceptance criteria: done when test_trim_edges passes.",
    "scope": "Out of scope: label case.",
    "boundary": "Boundary: this split owns src/labels.py.",
    "zagrosi-plan-commands": f"Next: run {skill_ref('plan')} on 01-labels/spec.md.",
    "cross-cutting-concerns": "Cross-cutting: both splits use the label helper.",
    "accepted-review-items": "Accepted: REQ-001 now names the empty-label case.",
    "rejected-review-items": "Rejected: a new label module; rationale: one helper suffices.",
    "plan-edits": "Plan edits: codex-plan.md adds the empty-label case.",
}


QUALITY_PROFILES = {
    "solo": {
        "security": 1.0,
        "traceability": 0.8,
        "testing": 1.0,
        "scope": 1.0,
        "migration": 0.8,
        "readiness": 1.0,
        "general": 1.0,
    },
    "startup": {
        "security": 1.0,
        "traceability": 0.7,
        "testing": 0.9,
        "scope": 1.2,
        "migration": 0.8,
        "readiness": 1.1,
        "general": 1.0,
    },
    "enterprise": {
        "security": 1.3,
        "traceability": 1.2,
        "testing": 1.2,
        "scope": 1.0,
        "migration": 1.2,
        "readiness": 1.1,
        "general": 1.0,
    },
    "regulated": {
        "security": 1.6,
        "traceability": 1.6,
        "testing": 1.3,
        "scope": 1.0,
        "migration": 1.4,
        "readiness": 1.2,
        "general": 1.0,
    },
    "oss-maintainer": {
        "security": 1.1,
        "traceability": 1.0,
        "testing": 1.3,
        "scope": 1.2,
        "migration": 1.0,
        "readiness": 1.2,
        "general": 1.0,
    },
    "oss": {
        "security": 1.1,
        "traceability": 1.0,
        "testing": 1.3,
        "scope": 1.2,
        "migration": 1.0,
        "readiness": 1.2,
        "general": 1.0,
    },
    "incident-response": {
        "security": 1.5,
        "traceability": 1.1,
        "testing": 1.1,
        "scope": 1.4,
        "migration": 1.3,
        "readiness": 1.5,
        "general": 1.0,
    },
}


VAGUE_SECTION_NAMES = {"misc", "cleanup", "utils", "frontend", "backend", "api", "stuff", "polish"}


SECTION_DEPENDENCY_EVIDENCE = (
    "For dependencies the change uses, cite the plan's verified latest stable release and relevant "
    "migration or compatibility constraints. Return missing registry or upstream evidence to the planner "
    "before choosing a version."
)


PROMPT_TYPES = {
    "codebase-researcher": "Research the existing codebase for relevant files, patterns, tests, risks, and commands. Return concise findings only.",
    "spec-reviewer": "Review the normalized spec for missing requirements, ambiguous acceptance criteria, scope drift, and unverified assumptions.",
    "security-reviewer": "Review the plan or implementation for auth, privacy, data exposure, injection, secrets, and abuse cases. Return severity-ranked findings.",
    "test-strategist": "Review test strategy. Identify missing tests, brittle fixtures, untestable design, and the smallest useful red/green path.",
    "section-writer": (
        "Write one bounded implementation section: IDs, dependencies, exact owned paths, tests first, "
        "contracts, risks, rollback, and acceptance. Reference the plan; do not copy it. "
        + SECTION_DEPENDENCY_EVIDENCE
    ),
    "release-reviewer": "Review final readiness for rollout, rollback, docs, observability, migration safety, and residual risks.",
    "implementation-reviewer": "Review changed code against the original source requirements and section file. Reject assumptions that narrow the source promise. Check caller-level regressions against the unchanged baseline, concrete cleanup gains and justified deferrals. Prioritize correctness, security, scope drift, and missing tests.",
}


EVIDENCE_TERMS = {
    "file-evidence": ["current state", "existing", "verified", "found in", "file tree", "rg --files", "grep"],
    "command-evidence": ["rg ", "rg --files", "pytest", "unittest", "npm test", "npm run", "uv run", "cargo test", "go test", "pnpm", "yarn", "bun "],
    "test-discovery": ["existing test", "tests discovered", "test command", "test matrix", "fixtures"],
    "runtime-detection": ["package.json", "pyproject.toml", "go.mod", "cargo.toml", "runtime", "framework"],
    "assumption-ledger": ["assumption", "unknown", "open question", "stop-line", "stop line"],
}


EVIDENCE_IGNORE_PARTS = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
}


COMMAND_CATALOG = [
    {
        "name": "section-group", "phase": "implement",
        "summary": "Hand off PR sections.",
        "aliases": [], "examples": ["python3 scripts/zagrosi_skills.py section-group create --help"],
    },
    {
        "name": "delivery", "phase": "implement",
        "summary": "Track stacked PRs.",
        "aliases": [], "examples": ["python3 scripts/zagrosi_skills.py delivery status --pr 2"],
    },
    {
        "name": "journey-status", "phase": "implement",
        "summary": "Show journey checks.",
        "aliases": [], "examples": ["python3 scripts/zagrosi_skills.py journey-status --planning-dir planning/import --section section-01-import"],
    },
    {
        "name": "review-packet", "phase": "implement",
        "summary": "Write the review packet.",
        "aliases": [], "examples": ["python3 scripts/zagrosi_skills.py review-packet --planning-dir planning/import --target-dir ."],
    },
    {
        "name": "build-report", "phase": "utility",
        "summary": "Measure build effort.",
        "aliases": [], "examples": ["python3 scripts/zagrosi_skills.py build-report --help"],
    },
    {
        "name": "team", "phase": "utility",
        "summary": "Reserve tasks and share plans.",
        "aliases": [], "examples": ["python3 scripts/zagrosi_skills.py team status"],
    },
    {
        "name": "provider-status", "phase": "utility",
        "summary": "List native and API reviewers.",
        "aliases": [], "examples": ["python3 scripts/zagrosi_skills.py provider-status --check-auth"],
    },
    {
        "name": "provider-review", "phase": "quality",
        "summary": "Review with a chosen model.",
        "aliases": [], "examples": ["python3 scripts/zagrosi_skills.py provider-review --provider claude --input packet.md --output review.json"],
    },
    {
        "name": "project-setup",
        "phase": "project",
        "summary": "Split a project into specs.",
        "aliases": ["project", "zagrosi-project-setup", "deep-project-setup"],
        "examples": [
            "python3 scripts/zagrosi_skills.py project-setup --file planning/requirements.md",
            "python3 scripts/zagrosi_skills.py project-setup --brief 'Build auth and billing' --planning-dir planning/app",
        ],
    },
    {
        "name": "project-create-dirs",
        "phase": "project",
        "summary": "Create spec folders.",
        "aliases": ["zagrosi-project-create-dirs", "deep-project-create-dirs"],
        "examples": ["python3 scripts/zagrosi_skills.py project-create-dirs --planning-dir planning/app"],
    },
    {
        "name": "plan-setup",
        "phase": "plan",
        "summary": "Start or resume a plan.",
        "aliases": ["plan", "zagrosi-plan-setup", "deep-plan-setup"],
        "examples": ["python3 scripts/zagrosi_skills.py plan-setup --file planning/01-auth/spec.md --plugin-root ."],
    },
    {
        "name": "plan-check-sections",
        "phase": "plan",
        "summary": "Check section files.",
        "aliases": ["zagrosi-plan-check-sections", "deep-plan-check-sections"],
        "examples": ["python3 scripts/zagrosi_skills.py plan-check-sections --planning-dir planning/01-auth"],
    },
    {
        "name": "plan-generate-section-prompts",
        "phase": "plan",
        "summary": "Build section prompts.",
        "aliases": ["zagrosi-plan-generate-section-prompts", "deep-plan-generate-section-prompts"],
        "examples": ["python3 scripts/zagrosi_skills.py plan-generate-section-prompts --planning-dir planning/01-auth"],
    },
    {
        "name": "implement-setup",
        "phase": "implement",
        "summary": "Start or resume a build.",
        "aliases": ["implement", "zagrosi-implement-setup", "deep-implement-setup"],
        "examples": ["python3 scripts/zagrosi_skills.py implement-setup --sections-dir planning/01-auth/sections --target-dir ."],
    },
    {
        "name": "next-section", "phase": "implement",
        "summary": "Resume the next section.",
        "aliases": [], "examples": ["python3 scripts/zagrosi_skills.py next-section --planning-dir planning/01-auth"],
    },
    {
        "name": "implement-progress", "phase": "implement",
        "summary": "Save checkpoint evidence.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py implement-progress --planning-dir planning/01-auth --section section-01-auth --stage red --command 'python3 -m pytest tests/test_auth.py' --result 'Observed regression failure'"],
    },
    {
        "name": "debug-record", "phase": "debug",
        "summary": "Save a debug entry.",
        "aliases": [],
        "examples": [
            "python3 scripts/zagrosi_skills.py debug-record --planning-dir planning/fix-login --target-dir . --symptom 'Login returns 500 for Unicode names' -- python3 -m pytest tests/test_login.py -k unicode",
            "python3 scripts/zagrosi_skills.py debug-record --planning-dir planning/fix-login --hypothesis 'The name is encoded twice' --falsifier 'An ASCII name also fails'",
            "python3 scripts/zagrosi_skills.py debug-record --planning-dir planning/fix-login --cause 'The session encoder escapes an escaped name' --cites E2",
        ],
    },
    {
        "name": "context-brief", "phase": "all",
        "summary": "Read plan context.",
        "aliases": [], "examples": ["python3 scripts/zagrosi_skills.py context-brief --planning-dir planning/01-auth --section section-01-auth"],
    },
    {
        "name": "implementation-packet", "phase": "implement",
        "summary": "Save a section packet.",
        "aliases": [], "examples": ["python3 scripts/zagrosi_skills.py implementation-packet --planning-dir planning/01-auth --section section-01-auth"],
    },
    {
        "name": "parallel-plan", "phase": "implement",
        "summary": "Find independent sections.",
        "aliases": [], "examples": ["python3 scripts/zagrosi_skills.py parallel-plan --planning-dir planning/01-auth"],
    },
    {
        "name": "implement-evidence-handoff",
        "phase": "implement",
        "summary": "Save handoff evidence.",
        "aliases": [],
        "examples": [
            "python3 scripts/zagrosi_skills.py implement-evidence-handoff --implementation-root /external/implementation --section S26"
        ],
    },
    {
        "name": "implement-record-section",
        "phase": "implement",
        "summary": "Record verified work.",
        "aliases": ["zagrosi-implement-record-section", "deep-implement-record-section"],
        "examples": ["python3 scripts/zagrosi_skills.py implement-record-section --sections-dir planning/01-auth/sections --section section-01-auth --review-status pass --verification-receipt planning/01-auth/implementation/verification/section-01-auth.json"],
    },
    {
        "name": "preflight",
        "phase": "all",
        "summary": "Check phase readiness.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py preflight --phase plan --file planning/01-auth/spec.md"],
    },
    {
        "name": "postflight",
        "phase": "all",
        "summary": "Check phase completion.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py postflight --phase plan --planning-dir planning/01-auth --strict"],
    },
    {
        "name": "implement-verify",
        "phase": "implement",
        "summary": "Capture checks.",
        "aliases": [],
        "examples": [
            "python3 scripts/zagrosi_skills.py implement-verify --planning-dir planning/01-auth --target-dir . --section section-01-auth -- python3 -m pytest tests/test_auth.py",
            "python3 scripts/zagrosi_skills.py implement-verify --planning-dir planning/01-auth --target-dir . -- python3 -m pytest",
            "python3 scripts/zagrosi_skills.py implement-verify --planning-dir planning/01-auth --target-dir . --section section-01-auth --integration -- python3 -m pytest",
            "python3 scripts/zagrosi_skills.py implement-verify --planning-dir planning/01-auth --target-dir . --source attestation --outcome passed --evidence 'Full suite passed in the active host'",
        ],
    },
    {
        "name": "status",
        "phase": "all",
        "summary": "Show progress and next action.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py status --path planning/01-auth"],
    },
    {
        "name": "commands",
        "phase": "utility",
        "summary": "List commands by phase.",
        "aliases": ["help-commands"],
        "examples": [
            "python3 scripts/zagrosi_skills.py commands --pretty",
            "python3 scripts/zagrosi_skills.py commands --phase plan",
        ],
    },
    {
        "name": "workflow-options",
        "phase": "utility",
        "summary": "Show workflow options.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py workflow-options --brief 'Improve this project'"],
    },
    {
        "name": "capability-inventory",
        "phase": "utility",
        "summary": "List tools and host settings.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py capability-inventory --plugin-root ."],
    },
    {
        "name": "review-capabilities",
        "phase": "utility",
        "summary": "List reviewers.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py review-capabilities --planning-dir planning/01-auth"],
    },
    {
        "name": "planning-consistency",
        "phase": "quality",
        "summary": "Find requirement drift.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py planning-consistency --planning-dir planning/01-auth --strict"],
    },
    {
        "name": "doctor",
        "phase": "release",
        "summary": "Check install health.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py doctor --plugin-root ."],
    },
    {
        "name": "install-codex",
        "phase": "release",
        "summary": "Install the Codex plugin.",
        "aliases": ["install", "install-plugin"],
        "examples": ["python3 scripts/zagrosi_skills.py install --plugin-root . --dry-run"],
    },
    {
        "name": "update-check",
        "phase": "utility",
        "summary": "Check for updates.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py update-check --plugin-root ."],
    },
    {
        "name": "self-update",
        "phase": "release",
        "summary": "Refresh the Codex install.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py self-update --plugin-root ."],
    },
    {
        "name": "codebase-evidence",
        "phase": "plan",
        "summary": "Capture repo evidence.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py codebase-evidence --target-dir . --planning-dir planning/01-auth --write"],
    },
    {
        "name": "lint-plan",
        "phase": "quality",
        "summary": "Check depth and review.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py lint-plan --planning-dir planning/01-auth --depth standard --strict"],
    },
    {
        "name": "lint-sections",
        "phase": "quality",
        "summary": "Check sections.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py lint-sections --planning-dir planning/01-auth --depth standard --strict"],
    },
    {
        "name": "lint-evidence",
        "phase": "quality",
        "summary": "Check evidence.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py lint-evidence --planning-dir planning/01-auth --strict"],
    },
    {
        "name": "lint-implementation-readiness",
        "phase": "quality",
        "summary": "Check build readiness.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py lint-implementation-readiness --planning-dir planning/01-auth --strict"],
    },
    {
        "name": "lint-plan-artifacts",
        "phase": "quality",
        "summary": "Check plan files.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py lint-plan-artifacts --planning-dir planning/01-auth --strict"],
    },
    {
        "name": "traceability",
        "phase": "quality",
        "summary": "Trace REQs to tests.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py traceability --planning-dir planning/01-auth --strict"],
    },
    {
        "name": "score",
        "phase": "quality",
        "summary": "Score plan quality.",
        "aliases": ["forge-score"],
        "examples": ["python3 scripts/zagrosi_skills.py score --planning-dir planning/01-auth --depth standard"],
    },
    {
        "name": "eval-suite",
        "phase": "release",
        "summary": "Score example plans.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py eval-suite --examples-dir examples --check-snapshots"],
    },
    {
        "name": "release-check",
        "phase": "release",
        "summary": "Check the release.",
        "aliases": [],
        "examples": ["python3 scripts/zagrosi_skills.py release-check --plugin-root ."],
    },
]


COMMAND_SUMMARIES = {item["name"]: item["summary"] for item in COMMAND_CATALOG}


READINESS_TERMS = {
    "tdd": ["tests first", "expected failure", "red", "fixture"],
    "contract": ["contract", "interface", "schema", "result", "shape", "public api"],
    "commands": ["test command", "verification", "npm test", "pytest", "cargo test", "go test"],
    "rollback": ["rollback", "disable", "revert", "back out"],
    "ownership": ["owns", "ownership", "file tree", "modify", "create"],
}


FORGE_COMPONENT_WEIGHTS = {
    "solo": {
        "plan_depth": 1.0,
        "section_readiness": 1.0,
        "traceability": 1.0,
        "evidence_quality": 1.0,
        "implementation_readiness": 1.0,
    },
    "startup": {
        "plan_depth": 0.9,
        "section_readiness": 1.2,
        "traceability": 0.9,
        "evidence_quality": 1.0,
        "implementation_readiness": 1.2,
    },
    "enterprise": {
        "plan_depth": 1.1,
        "section_readiness": 1.1,
        "traceability": 1.3,
        "evidence_quality": 1.2,
        "implementation_readiness": 1.2,
    },
    "regulated": {
        "plan_depth": 1.2,
        "section_readiness": 1.1,
        "traceability": 1.6,
        "evidence_quality": 1.4,
        "implementation_readiness": 1.3,
    },
    "oss-maintainer": {
        "plan_depth": 1.0,
        "section_readiness": 1.2,
        "traceability": 1.1,
        "evidence_quality": 1.0,
        "implementation_readiness": 1.3,
    },
    "oss": {
        "plan_depth": 1.0,
        "section_readiness": 1.2,
        "traceability": 1.1,
        "evidence_quality": 1.0,
        "implementation_readiness": 1.3,
    },
    "incident-response": {
        "plan_depth": 0.9,
        "section_readiness": 1.2,
        "traceability": 1.0,
        "evidence_quality": 1.2,
        "implementation_readiness": 1.6,
    },
}


COMPACT_PLAN_HEADINGS = {
    "review": "review", "integration_notes": "review", "tdd": "tests first",
    "research": "evidence", "decisions": "decisions", "risks": "risks",
}


PINNER_STATE_RECORD_FIELDS = {
    "completed_at",
    "commit",
    "commit_status",
    "notes",
    "files_changed",
    "test_files",
    "review_artifacts",
    "evidence_rows",
    "verification",
    "pinner_path",
    "pinner_file_sha256",
}


SUCCESS_GATE_PAYLOAD_KEYS = (
    "gate",
    "score",
    "finding_count",
    "forge_score",
    "state",
    "next_section",
    "progress",
    "deferred_gate",
    "output",
    "check_count",
    "checks",
    "duration_seconds",
)


LOCAL_GATE_COMMANDS = frozenset({
    "doctor", "status", "codebase-evidence", "lint-interview", "lint-project-manifest", "lint-plan",
    "lint-sections", "traceability", "lint-evidence", "lint-artifact-schema",
    "lint-review-integration", "lint-plan-artifacts", "lint-implementation-readiness", "forge-score", "score",
})


LOCAL_GATE_VALUE_OPTIONS = frozenset({
    "--planning-dir", "--plugin-root", "--path", "--phase", "--depth", "--profile",
    "--max-files", "--min-files", "--target-dir", "--max-tests",
})


INTERVIEW_FILES = {
    "project": ["zagrosi_project_interview.md", "deep_project_interview.md"],
    "plan": ["codex-interview.md", "claude-interview.md"],
}


INTERVIEW_PLACEHOLDER_RE = re.compile(
    r"\b(TBD|TODO|placeholder)\b|synthetic interview|generated without|not interviewed|no user interview|assumed answers?",
    re.I,
)


SECTION_PROMPT = """Write ONLY `{section}.md` as raw Markdown.

Read the index `{index_path}` and section format `{format_path}`.
Apply `{depth}` investigation/review depth: `{depth_path}`.
Follow `{engineering_path}`. Use shared contracts from `{plan_path}` if it is
another existing file. Clarify only from `{source_path}`.
{dependency_evidence}

{max_words} words max. Do not copy context. Cite REQ/DEC/RISK IDs.
Canonical compact sections require ## Contract, ## Owned files, ## Evidence and ## Review.
Map each ### REQ-* to Source, Behavior, Expected, Command. Preserve source IDs; never add IDs to the brief.
Specify inputs/outputs/errors, exact ownership, expected test failure, verification and rollback.
Reserve ## Decisions and ## Risks for material details; put other facts in evidence.
Other sections link shared contracts and record local changes. Detached sections use the physical format.
Include literal `Verdict: pass` or `Verdict: fixed` and `Reviewed: <concrete scope and result>`.
Write implementation decisions only. No production code.
"""


PLUGIN_CACHE_IGNORE_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".venv",
    "__pycache__",
    "planning",
    "node_modules",
    "dist",
    "build",
    ".release-check",
    "reports",
}


PLUGIN_CACHE_IGNORE_FILES = {".DS_Store"}
