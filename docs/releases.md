# Releases

## 0.8.17 — wrong turns and rule reads in the coding trials

- `trial_matrix.py judge` has a Claude model label each logged step of a finished trial, subagent steps included, as on track or a wrong turn: `off_goal`, `redo`, `undo` or `convention`. The arm's label and paths are masked, though workflow steps stay visible, and each subagent step names the step that started its subagent; it sends at most 200 steps per call and records the exact prompt, model, CLI version and usage of each call. A matrix takes one judge: `judge` refuses another model, effort, prompt version, batch size or Claude Code version before it changes anything, and a CLI whose version changes during a run before its next call, keeping the judgment it interrupted as unknown; each finished call is saved before the next begins, and `report` gives counts per run and per arm with each wrong turn quoted and the judge that gave them.
- `trial_matrix.py audit` writes each trial's `rule-reads.json` without a model call: the rule files (`AGENTS.md`, `CLAUDE.md`, `.nicodeen/lessons.md`, `docs/adr/*.md`, `.actual/rules/*.md`) the agent opened through `Read`, a search or a shell read such as `cat`, `head`, `sed -n`, `grep` or `rg`, whether it read each before its first edit, the governing rule files no step opened or may have opened, and the steps it cannot follow, which leave an answer they could change unknown. A read whose output goes to a file, a search or a count opens a file without reading it. A shell, search or Git read counts only where the call's status shows that its command succeeded, or where the step's own output, which the CLI did not cut, holds the file's whole fixture text from a line's start to a line's end, line endings and the text's closing newlines aside, which proves the read whatever the status; any other read may have read nothing, so it never counts and leaves an answer it could change unknown. A Bash call that returned zero shows only that its last pipeline succeeded, unless `||` joined it, and each before it that `&&` joined, unless `exit` or `exec` may have ended it first, and a grep without matches, a diff that found differences or a find that could not read a folder ends with a nonzero status the CLI does not log as an error but notes, a note the log seldom holds for a subagent's call; an `exit` with a nonzero status, or with none right after `||`, never ran in a shell or subshell that ended with status zero, `exec` with a command runs that command, and one that sends the shell's output to a file hides what follows. Some shells ignore `set -e` inside the CLI's wrapper, so it never shows that a command succeeded; it may be on after `set -e`, `set -o errexit`, another spelling zsh reads, `setopt` or `shopt -o`, an `o` in a cluster such as `-uo` names an option, and only `set +e` or `set +o errexit` turns it off; a pipeline succeeded surely only when each stage did, since `set -o pipefail` may be on. A call without a logged result, or sent to the background, shows nothing. A write the status does not show is a possible edit, never the first one, a redirection without a command writes its file and may show its input, as zsh runs `cat` for it, and a read that may not have run, as after `||`, after a command that may have failed under `set -e` in a call or subshell that may have failed, behind a redirection that may have failed, to or from a file other than /dev/null or copying a descriptor beyond the standard three, inside an `if` or in a list sent to the background, never counts but leaves the order unknown, and after a `cd` the call may have skipped, or into a folder the workspace lacks, or after `pushd` or `popd`, the shell's folder is unknown, and the next call starts where a call that did not end with status zero, or that `exit` or `exec` ended, started, as the CLI keeps it. A pipeline's last stage may run in the shell itself, as zsh runs it. The audit follows nothing of a call after `eval`, `source`, `.` or `trap`, which run code it does not follow and may move or end the shell or change its status. A wrapper such as `env` runs a program apart from the shell, so a `cd` or `set` behind one changes nothing there; a command behind `command` or `builtin` may not run or change the shell, and `command -v` runs nothing. awk or sed given its program in a file or behind an option the audit does not know, such as gawk's `--source=`, which other awks ignore, or a long option, `-s` or `-z`, which BSD sed refuses, or whose program may write, read or run more than it prints, is a step the audit cannot follow, as is a brace sequence bash 3.2 and zsh expand apart, since bash reads no step or padding; gawk, mawk and nawk are awk and gsed is sed. awk whose rules are all BEGIN rules and functions reads no input unless its program may do more than print; awk that may end or turn to other input first, with `exit`, `getline` or a change to ARGV, may read none of its operands, and sed that may quit may stop before its later ones, so neither surely reads any; awk shows what it reads only where every other rule prints each record with `print` and no pattern, and sed only where it prints with `p` alone and prints each line, without -n, or picks lines only by number, so a pattern, which picks lines as grep does, leaves their content unknown, as does a count of zero given to head or tail, as in `tail -n 0`. A step the audit cannot follow may have opened any rule file it names, within quotes and substitutions too, by a path, a glob or a folder holding it, as `unsure_open_steps` lists, though a name too vague to place, such as `.`, `*` or the workspace folder, counts for none. Redirections apply in order and a number touching one names a descriptor, though zsh reads only one digit so; output sent to standard error, or to a file such as /dev/stderr, reaches the agent, zsh sends output that several redirections of one descriptor, or a redirection and a pipe, name to each place, and `|&` sends standard error where standard output goes; a descriptor beyond the standard three, a program the audit does not know or a compound command, which may also write to a descriptor beyond the standard three that the call's redirections name, awk or sed whose program may print something other than what it reads, such as a count, or do more than print, a known program whose words name a descriptor file or copy a descriptor, or a sort or uniq that writes to a file, given a read's output through a pipe, a read that names a file or takes another input, or a place bash and zsh disagree on leaves the content unknown, and `tee` shows it through /dev/stderr where it reads the pipe. `<>` is a possible write, as is `sed -i` on each of its operands where the audit cannot read its script, the output file of `sort -o` or `uniq` is a write, and a redirection that gives a rule file to Git's, another program's or a compound command's standard input may show it, while a read shows it only where it names no other file, no pipe feeds it and no later redirection replaces it. A command with a glob where the call's result notes that a glob matched no file or that no `]` closed one, which zsh then skips, where the CLI cut that result, where the shell's standard error went where the agent may not see the note, or see it only in part through a pipe, or after `set -f` or another command that may leave globs as written may not have run, and so may any command of a call that did not end with status zero and holds `|&`, `&>>` or one of zsh's own operators, such as `>>&`, `&|` or `&!`, where bash 3.2 refuses that line and runs no line after it, or syntax the audit does not follow, which may be syntax a shell refuses: an empty body, a separator no command comes before or a list that ends after `&&` or `||`, which bash refuses and zsh runs, or `;;` outside `case` or a redirection without a file, which zsh refuses in the whole call; the audit follows nothing of a call from zsh's `>!`, which bash reads as a file named `!`, from a `{name}` word before a redirection, which zsh reads as a descriptor it opens, from a `}` that ends a word, which zsh reads as the end of a group and refuses where it ends none, from zsh's glob qualifiers, as in `*(om[1])`, which bash refuses, from `>&3-`, with which bash moves a descriptor and zsh writes a file named `3-`, or from `&!` before a command, which bash reads as `&` and a `!` that negates the command. Globs match no leading `.` of a name, zsh reads a word that holds `[` as a pattern unless it is `[` alone, and a file only bash's `**` or `***`, read as `*`, or zsh's `**/` or `***/`, which cross folders, matches may have been read, as may one a `[...]` that the two read apart matches, such as one holding a class only zsh knows, as `[:WORD:]`, or bash's equivalence classes and collating symbols, while POSIX classes such as `[:digit:]` read alike; zsh's `noglob` and `nocorrect` run their command, which bash does not find. zsh's `chdir` moves only where the status shows it ran, and a `cd` with two operands leaves the folder unknown. Quoted text may span lines, and substitutions and array values stand for values the log does not hold. `report` counts, per rule file, the runs that read it before their first edit, those whose order is unknown and those that changed code it governs without opening it.
- Two coding cases, `adr-tax` and `adr-clock`, hold a convention only an ADR states, with an oracle that fails when the change breaks it; `adr-clock`'s also fails a ledger that keeps a `datetime` in an attribute or in a container it holds, keys included, or that formats the stamps of created and voided entries without `ledger.clock.stamp`. The [wrong-turn protocol](../examples/evals/coding/wrong-turn-protocol.md) pre-registers the hypotheses, arms, metrics, win, tie and loss rules, budget and procedure.
- Claude writers keep `--setting-sources ""`, which Claude Code 2.1.322 reads as no setting source, and the runner now stops a writer whose init event registers a plugin other than the built-ins and the trial's own. `--subscription-only` and `--claude-version` refuse a writer before launch, writers get no OpenAI or Codex credentials, neither the launching shell's `PWD` or `OLDPWD` nor, unless that folder holds the home folder, any path into it outside the writer's workspace, such as `VIRTUAL_ENV` or a `PATH` entry; telemetry names the variables dropped or changed, the CLI starts from the absolute path its version check ran, and `compare`, `continue` and `rerun` start one writer at a time and stop after a run that ended invalid.

Pilot: 8 writer runs (Claude Sonnet 5.5 at high effort, both cases twice per arm) and 8 judge calls (Claude Opus 5.5, prompt `wrong-turns/v1`): 17 of 21 attempts, counting one judge check made before the protocol was committed. nicodeen `lean` took a mean of 1 wrong turn per run, all `undo` on its own workflow steps, against 0 for the plain agent: a loss on wrong turns, as judged with `wrong-turns/v1`. Reading the governing ADR before the first edit is undecided: the current audit counts 1 run against 1, with 3 unknown in each arm, whose edits all went through inline scripts or shell writes the call's status does not show succeeded, so it saw no first edit (the pilot's own audit counted 2 against 1, with 2 and 3 unknown). Every run in both arms read all three of its case's ADRs no later than its first step that could have edited code. All 8 runs kept the ADR's convention and passed the tests; 2 nicodeen runs then failed its own final integration check. The pilot ran the harness at [`878606f`](https://github.com/zagrosi-code/nicodeen/commit/878606f19c7c47bfa711ddce044bdf2af933ae2f), the pull request commit that added the protocol. Audited again after the later audit changes (writes, reads and moves the call's status does not show, reads into a search or a count, reads in a run whose code changed only through steps the audit cannot follow, substitutions, background lists, calls without a result, `exec`, `exit`, `eval`, `source`, rule files a step the audit cannot follow names, statuses the CLI notes as nonzero, the folder a failed call leaves, a pipeline's last stage, `set -e`, globs in one part, redirections that may fail, `trap`, `command`, wrappers, pipelines, globs zsh skipped or reads as `**/`, the order of redirections, descriptor numbers, `<>`, pipes into programs it does not know, standard input, `|&`, `chdir` and `cd` with two operands, glob notes the agent may not see, settings that leave globs as written, output zsh copies to several places, files that name a descriptor, inputs a read may not take, `&>>`, `***/`, glob notes a pipe may cut, patterns no `]` closes, zsh's own operators, `tee`'s own input, the standard error of stages the audit does not know, awk's program options, awk and sed programs that may do more than print or read no input, brace sequences and bracket classes bash 3.2 and zsh read apart, syntax bash 3.2 refuses, sort's output files, descriptors a call names, zsh's `{name}` descriptors, awk patterns made of a string or a regular expression, awk and sed that may stop early or print only a count, BSD sed's options, zsh's glob qualifiers, padding and `}` at the end of a word, descriptor moves, `&!` lists, the files sort and uniq write, awk regular expressions at a line's start or after `print`, awk and sed that pick lines by a pattern, counts of zero, `uniq +N`, and reads the call's status does not show succeeded unless the step's output holds the file's whole text), both decisions stand, and all four `adr-clock` runs pass the stricter oracle. The protocol was amended after the pilot, before any main run, with that last rule: the status rule alone would have left `adr-tax-lean-1-current`, the one nicodeen run that read its ADR before its first edit, unknown, since a `;` followed its `cat` of the ADRs in one call, and the output rule keeps the pilot's H2 values unchanged. The judge's later changes (prompt `wrong-turns/v2`, one judge per matrix) were not rerun on the pilot, so its wrong-turn counts stay `wrong-turns/v1` results, never pooled or compared with `wrong-turns/v2` ones; each of its nicodeen runs started one subagent, never two at once. The later runner changes would need new writer runs, so the pilot does not cover them.

## 0.8.16 — Finish lists every kept amendment and re-anchor, and re-anchor bases read their own attributes

- `whole_change_review.amendments` and `whole_change_review.reanchors` list what each section's live compatibility pair keeps as well as what progress saved, so an event progress lost, anywhere in an amendment chain, no longer hides an amendment or re-anchor from the whole-change review; event fields are checked to be text before use as keys. A `reanchored` event whose `superseded` a hand edit made other than text, such as a list, names no re-anchor, where it stopped amendment and re-anchor runs with `TypeError`.
- Attestation verify calendar-checks each v2 section's `reanchors[].reanchored_at`, reporting a date the calendar lacks as `invalid-time`; v1 statements, whose section fields stay open, are not read there.
- `implement-reanchor --base` now needs Git 2.41 or later: it writes the base's files in one checkout from a temporary index, with `.gitattributes` read from the base commit (`git --attr-source`), so an attribute changed since the base no longer refuses a valid base. An older Git is refused naming the version. The read starts one Git process per declared source path and a few more, not one per file, and leaves no shared index file in a split-index repository. A Git failure names the command, not a global option before it.
- attest-build and the review packet name the re-anchor whose superseded receipt is missing from history, with its path, as they do for a changed one.

No model trials were run for this release.

## 0.8.15 — singular counts, one owner rule for the lock ignore file and checked lock paths

- Counts beside a flag set to zero read in the singular: `score --max-files 0` says a section `owns 1 file`, and `context-budget --max-words 0` says the plan's artifacts `total 1 word`. A one-second timeout reads `1 second` where a review-map coverage command or a debug capture cut short by the verification allowance stops, even when the allowance left is a float a hair under 1. A differential probe that times out names its limit, as review-map does, rather than the time its stop took.
- `build-report` says the sections index is invalid in a sentence, pointing to `sections/index.md`, when the index check names no errors, where it would have shown `'errors'`.
- Taking a plan lock keeps `implementation/.gitignore` only when the rule that also leaves that file out of the plan's source inputs says nicodeen wrote it; a file it cannot read still only warns.
- The lock test runs real plan commands in a Git repository, requires each lock site to take every plan lock it lists and no other, and fails when Git would commit any of them, so a lock path renamed at any one call no longer passes it; a failed write of the ignore file has a test on every system.

No model trials were run for this release.

## 0.8.14 — re-anchor compatibility checks after review

- `implement-reanchor --section {section} --reason '{review finding}'` re-anchors a section's compatibility pair after review changes its Compatibility declaration. It never derives an origin from changed code: source paths both declarations keep carry their origin hashes, and a newly declared source path needs `--base <commit>`, HEAD or an ancestor authored and committed before the origin's second, whose blobs, in checkout form with the repository's attributes and filters, reproduce every source hash the pair's receipts recorded, dropped paths included; anything else is refused with its own code and changes nothing. The superseded receipt stays byte for byte in `verification/history/{section}-compatibility/`, its baseline and candidate move to `prior_attempts`, and the section needs a fresh baseline on its original source, then a candidate: a re-anchor closes no work, and a record whose pair holds other re-anchors than the live pair stays superseded, even once a later re-anchor restores its declaration. The pair keeps each re-anchor's finding, time, superseded receipt, replaced declaration and amendments, and base, and its own amendments restart from the contract the re-anchor bound. Re-anchor and amendment events progress lost are saved again on the next re-anchor or amendment run, superseded amendments included; the run lists them under `restored` and names each in its note, and an amendment run shows `event` only for a step it saved or bound.
- Setup, capture and record refuse a changed declaration with `declaration-changed`, naming the command, and status gives the stage `reanchor`. Status, the section record, the attestation statement (an optional `reanchors` list in each v2 section), the delivery certificate and the review packet show each re-anchor with its finding and the source and check paths it added and dropped, and `whole_change_review.reanchors` lists each with its finding; the certificate and the packet add that it bound the contract as it then stood, and the statement digests each superseded receipt. See [re-anchor after review](../skills/implement/references/compatibility.md#re-anchor-after-review).

No model trials were run for this release.

## 0.8.13 — records hash the source tree only when a red run pairs

- `implement-record-section` with a manual green typed at recording (`--verification-source attestation` or `inspection`, with no receipt) hashes the source tree only when a captured red run pairs with it, the one case the unchanged-since-red check needs that tree. It used to hash the whole target first, while holding the plan's state lock, so concurrent records in a large checkout waited behind each other's hash.

No model trials were run for this release.

## 0.8.12 — helper fixes for Direct reports, lock files and wording

- `build-report` reads a Direct record, where it stopped with `'sections'`: its red runs, baseline and green check count under `section-01-direct` and its final suite under `integration`.
- When files change after a passing final suite, the message for a state-first plan or Direct record names up to ten of them, with how many more, from the tree saved with the status; once the status has moved on it only says files changed.
- A plan's lock files stay out of commits: taking one writes `implementation/.gitignore`, which names only nicodeen's lock files, findings records' locks under `code_review/` included, and itself under a header line, so `git add -A` leaves them out. A `.gitignore` there without that header is never changed and still counts as source; delete the header line to keep your own rules. A file nicodeen cannot keep only warns: the lock still guards the plan.
- More counts of one read in the singular, such as `in 1 file`, `1 requirement` and `fewer than 1 item`, through the shared `output.plural`.
- Failure summaries are saved as `nicodeen-report-*.json` in the temporary folder.
- `--version` prints `nicodeen` and the version in `pyproject.toml`, which both plugin manifests copy; a missing or invalid version exits 1 with the reason on stderr.

No model trials were run for this release.

## 0.8.11 — contract amendments, clearer plan gates and sealed tests under unittest discovery

- `implement-progress --stage amended --reason '{review finding}'` records a contract change that review, or a ruling on a disputed section, made after activation. The amended plan must pass admission, and a contract edited while the run checks it or waits for the lock is refused. A section with a compatibility pair keeps its origin, baseline, checks and declaration and appends the change, with its finding, to the pair's `amendments`, so its candidate must be captured again against the amended contract. The progress event is saved first: if a run stops before it binds the pair, setup, capture, record and status refuse with `amendment-unbound` and next-section names the rerun, which needs `--reason` only if the contract changed again. Amendment events progress lost return from the pair, each named. An unrecorded contract change is still refused, now naming the command; a chain that does not link the activation contract to the current one fails closed; every refusal has its own code and changes nothing. At Finish, `status` lists each amendment with its finding under `whole_change_review.amendments`, for the whole-change review, and the review packet lists each one under Needs human eyes. See [amend after review](../skills/implement/references/compatibility.md#amend-after-review).
- Evidence for a required compatibility section waits for activation: until `implement-setup --section` records its original source, `implement-verify --section` and `implement-progress` refuse the section with `section-not-activated`. A red run captured first used to leave a receipt that blocked activation for good. A section that lost its pair after saving work gets `origin-missing` from every command, record, outcomes and amendments included, naming the receipt to restore, or planning the remaining work anew when none was ever written; a recorded section still takes progress notes. Blocked and disputed outcomes refuse a placeholder reason, as amendments do.
- The review map says "1 changed code line". With the plan at the target root it leaves out what nicodeen writes there: section files, configuration, state, progress, locks, receipts, reviews, generated plan outputs and prompt folders; plan documents such as `decisions.md` stay listed. Attestation statements, and untracked files inside cache, dependency or environment folders such as `__pycache__` or `node_modules`, are left out wherever the plan is. The integrity scan shares that folder rule.
- Plan gates name the `Case:`, `Test case:` or `Behavior:` line that started a case missing its own `Expected:` or `Command:`, say which lines count for which case, and show a passing case. A repeated label names the case and headings, says when an alias such as `Test command:` counts as `Command:`, and tells a later requirement heading to start its own case. The help now says which commands cover every case: a `Command:` line before the first case, or a test command in backticks on an unlabeled line or in a fence tagged with its shell. The [section format](../skills/plan/references/section-format.md) shows a requirement with two cases.
- `sealed-tests seal` reads `python -m unittest` discovery, also under `coverage run -m`, in the sealed run and in PROJECT_CONFIG `test_command`, and adds a canary-marked `__init__.py` to each folder inside a sealed folder that discovery must import, so both commands run the revealed tests; it never writes outside sealed folders, and a reseal after reveal keeps those files. A sealed run that would still skip a sealed test is refused with `sealed-run-uncovered`; for the project's command seal warns with a count and a reason, naming no sealed path. A folder whose sealed files import a module beside them by top-level name stays out, since that import fails in a package; the test author keeps helpers in the test files and guards a test that runs the whole suite, and, for a `python -m unittest` command, seal warns when a sealed test it reaches holds every word of that command and calls no skip, a match by text that can miss a loop or flag a narrower nested run. A skip inside a sealed test stays a blocking integrity flag: justify it once the sealed run shows every test ran, or reseal; never edit the test.

No model trials were run for this release.

## 0.8.10 — statement mutants, hand-written wrong versions and seal totals

- The built-in mutation gate adds statement mutants after its other operators: it drops a call whose result goes unused, deletes an assignment, `del`, `raise`, `break`, `await` or `yield`, empties a `for` loop's iterable, and swaps two adjacent statements, neither binding a name the other uses, when one may fail and the other records lasting state, such as journaling a delivery before sending it. Logging calls, `return`, `continue`, `assert`, imports and docstrings get none. Statement mutants fill only the slots the other operators leave within the 100-mutant cap, so every earlier mutant keeps its id.
- Built-in receipts list `lines`, per changed file the ranges where every candidate mutant ran, and the final gate regenerates them. The review map proves a covered line there with no mutant as "executed; nothing to mutate", and a statement mutant, which drops or moves a whole statement, proves only its first line.
- Builders can save hand-written wrong versions as unified diffs in `implementation/verification/wrong-versions/`. The gate runs up to 20 after the built-in mutants as `H001` onward with origin `hand-written`. They run beside the 100 built-in mutants, under their own cap, and never change which built-in mutants run. It counts them like built-in mutants, except that they never lift built-in mutants that fail the threshold on their own and never turn an untested change scored. Each must change a changed line, placed by its hunks' own line numbers, so equal lines nearby never move an edit; lines a diff only adds count for the line just before them, or the line after when only that one is changed, and lines it removes and adds back unchanged count for none. Receipts list the lines each one changes as `edited`. Invalid diffs are refused as `mutation-wrong-version-invalid`, and the final gate reads the folder again. The review map notes them in its reasons, survivors and sources line, proves or weakens only their `edited` lines, and shows a surviving one's unchanged lines as context.
- `sealed-tests seal` prints `tests`, the number of marked tests, and `tests_per_requirement`, where a test naming two requirements counts for each, instead of `counts`. The plan record keeps `counts`.

Built-in mutation receipts saved by an earlier release lack `lines` and statement mutants, so the final gate refuses them as `mutation-record-invalid`; run `mutation-gate` again. No model trials were run for this release.

## 0.8.9 — lock waiters never write into a held lock

- On Windows, a command that found a state or team lock file empty no longer writes its first byte before taking the lock. When two commands started together, such as two `implement-progress` calls, the second could write onto the byte the first had just locked, which Windows refuses, and fail with `[Errno 13] Permission denied`, losing its record; it now waits for the lock. A lock file gets that byte once its lock is held.

No model trials were run for this release.

## 0.8.8 — sections prove their check failed first

- Recording a section needs a red run: an `implement-verify --section` capture of the green's check that failed on its own verdict (not exit 125, 126, 127 or 130, nor a run whose inputs changed while it ran) on an earlier, different source tree. The green reruns that argv after the change, and the record saves the pair as `red_run`; a manual green pairs with the latest captured red that ended by the second it was saved. Without one, `implement-record-section` refuses `missing-red-run` with the commands that pass, and a check that also failed on the green's own tree as `unchanged-since-red`; completion and postflight refuse a saved red run or waiver that contradicts its green as `invalid-red-evidence`. A blocked or disputed outcome no longer cites an exit-126 capture as failing evidence either.
- `implement-record-section --red-waiver KIND REASON` records why no check can fail first: `docs` (prose files outside the checkout's test-data folders: one named `spec` or `e2e`, or whose name holds a word that starts with test or ends in tests, as in `testsuite/` or `MyLib.Tests/`, a singular compound such as `unittest` or `smoketest`, or the word fixture, snapshot, mock or golden, or its plural; prose by the review map's rule, which now reads a README as prose and `CMakeLists.txt`, `meson_options.txt`, `runtime.txt` and any `.txt` named for requirements or constraints, or under a folder so named, as code; the waiver reads either path separator), `config`, `refactor` (the green's check captured passing before the change, or declared differential probes) or `manual` (attestation and inspection greens); one that cannot stand, such as a REASON like `N/A.` or `TBD…`, is refused as `invalid-red-waiver`. Records saved before this release have neither field and stay complete as pre-gate.
- Section entries and `status`, a started section's included, tell agents to capture the check failing first or record a `--red-waiver` with a green taken after the last edit, once a green reruns that red to review and record the section, to rerun a green whose inputs changed since, and after a green on the tree its red failed on to change the source or the check; a started section keeps that guidance while its files change. Entries prefill `verify_section` with the current red's argv. The review packet names each waiver and its reason under Needs human eyes and as `waived (KIND)` under Failing first, shows a garbled one as unreadable, and says when a section without a failing run was recorded before the gate. Implement's step 2, the lean route and debug in ordinary plans capture the red with `implement-verify`, and the lean route records a refactor with `--red-waiver refactor`; `implement-progress --stage red` is a resume note. `why` shows each record's red run or waiver. [Red runs](../skills/implement/references/verification.md#red-runs) has the rules.
- Attestations build predicate `.../evidence/v2` ([schema](../scripts/forge/schemas/forge-evidence-v2.schema.json)): each section carries `pre_gate` and any `waiver`, and only a capture that failed on the check's own verdict is red, so collection and `invalid-red` treat exits 125 and 130 like 126 and 127 and skip runs with a capture error. `no-red-run` and `unchanged-since-red` are errors past the gate and warnings labelled `(pre-gate)` before it; `invalid-waiver` refuses a waiver on a pre-gate section or a manual one beside a captured green. Verify still reads v1 statements from earlier releases by their own rules: every section is pre-gate, reds that exited 125 or 130 only warn and reds keep their exact-time order. `attest-verify` reports each statement's `predicate_type`, and the signing workflow and `gh attestation verify` recipe read the statement's own type instead of naming one: update the workflow when the pin moves to this release, since one naming `.../evidence/v1` would sign v2 predicates as v1. Releases before this one refuse v2 statements as `invalid-statement`. Certificates show a waiver before the work item's runs, label pre-gate work items and say that records and checks by hand keep whole seconds and that no run ID pairs a red run with its green.

No model trials were run for this release.

## 0.8.7 — review lists, the record lock, temp paths and unchecked reviews

- `review-findings check` reads a review that opens with `Reviewed:` or `Limits:`, with nothing but emphasis after its colon, over a list, such as the files the reviewer read, as that label's list up to the next blank line: `No findings.` after it is a clean review, and numbered findings after it keep the reviewer's numbers. An item citing `path:line` with a severity tag ends that list: a numbered one is a finding all the same, and a bulleted one is never read as a finding, as before, and a label with text after its colon reads as before. Checking an unchanged report again keeps each confirming run with the finding it confirmed, matched by its summary and place rather than its number, and among findings alike in both, as summaries are cut to 300 characters, by their order: a run never confirms another finding, and when the count of findings alike changes, none of their runs is kept.
- `review-findings check` takes its findings record's own lock instead of the plan's verification lock, so it runs while a capture, such as a full-suite `implement-verify` in the background, holds that lock. A review citing a receipt still pending while a capture or another plan command holds the plan's verification lock is refused as `capture-running`; a pending receipt cited while no command holds it, such as one whose capture stopped, an archived copy or manual evidence, stays an `invalid-receipt`. `confirm` still runs its check under the verification lock, reads and saves the record under the record's lock, and saves its run only while the record still holds the same finding, by summary, place and order among findings alike, of the unchanged report: otherwise it refuses `changed-report` and shows the run's result without saving it. A record whose finding has no `location` is malformed. On Python 3.11 to 3.13, a cited receipt, a findings record or a saved provider review whose JSON is nested too deep now reads as invalid instead of stopping the command with a traceback. `review-packet` reads each findings record under that lock too, and refuses `plan-busy` when a capture or a check holds a lock past 60 seconds.
- On Windows, a write of plan state waits up to 2 seconds for a reader to close the file it replaces, such as a check reading a receipt a capture is saving, instead of failing at once.
- The review packet shows paths that start with the system temp folder as `$TMPDIR`, as it shows the home folder as `~`, also where a check printed them escaped as a Python repr or JSON text does, and pytest's `pytest-of-<account>` folder as `pytest-of-$USER` wherever it is, so the last line a confirming check printed names no account. A temp folder right under the filesystem root, such as `/tmp`, names no account, so its paths stay as written. A command leaves only a leading `~/` bare and quotes `$TMPDIR`, which a shell may expand to nothing.
- Saved reviews are named `NAME-review.md`, or `NAME-review.json` for a saved `provider-review` result, in `implementation/code_review/`. The packet lists each one, in any letter case, that no findings record covers, such as one check refused, beside the checked ones, and orders records and reviews by name on every system; the line saying no review was checked now appears only when there is neither.
- A test now swaps an exhibit for another file between the read's `lstat` and `open`, and expects nothing read.

No model trials were run for this release.

## 0.8.6 — token and time lines per stage

- `status` and Finish add `usage`: one line per stage (plan, each section, Finish) and per delegated role, with input tokens and their cached share, output tokens, wall time and model. Finish is the final `postflight --phase implement`, a state-first plan's full-suite `implement-verify` or a Direct record's review. The lines come from the host's own Claude Code transcripts and Codex rollouts on this machine: each plan command run inside Claude Code or Codex links its session to the plan in the Git common directory, or, where `.git` is read-only as in Codex's sandbox, in a planning-directory folder Git ignores, so links are never committed, and the lines never show session IDs or paths. `next-section` shows the same lines for state-first plans and Direct records. A stage no linked transcript covers reads `unavailable`, and a missing transcript or unreadable lines add a `partial` note instead of a guess. [Usage lines](build-measurements.md#usage-lines) explains how stages are cut.
- An optional `.nicodeen/config.json` in the target sets a token budget per section for each depth. A section over its budget gets a warning in `status`, at Finish and in `implement-record-section`; budgets never stop work or change an exit code.
- `build-report --usage` also reads Claude Code session transcripts, a subagent's as its own session, and forked or spawned Codex rollouts, counting each request once.

No model trials were run for this release.

## 0.8.5 — exhibit names stay inside their folder on Windows

- `usertest-exhibit` and every exhibit reader refuse a name Windows reads as rooted, such as `C:/x.png`, which Windows joins as a path outside the evidence folder; POSIX names such as `a:b.png` still record. Recording refuses it as `invalid-name`, like a name holding a backslash.

No model trials were run for this release.

## 0.8.4 — one page for the human reviewer

- `review-packet` writes `review-packet.md` beside the review map: one page for the person who approves a change, composed from saved records with no model call and no network, so the same records give the same bytes. It lists what needs human eyes first (unproven, then weak, lines; unsupported and confirmed findings; integrity flags; manual evidence; sections whose record no longer holds or with no captured failing run first; user-test exhibits to view; the whole-change rulings), then what captured runs verified, one row per requirement from its sections to files and runs, and where the review map, attestation statement and delivery certificate live. Paths under the checkout or home folder and secrets the output filter knows never appear, and free text from records shows as code. Finish builds it after the review map, before the commit. See [review packet](review-packet.md).
- Review findings carry their evidence. The reviewer cites `path:line` with a `- Quote:` copied from that file or a `- Receipt:` naming a captured run, and `review-findings check` marks each finding supported or unsupported, with reasons such as `quote-not-found`. Only supported findings enter the fix loop; an unsupported one is ruled disputed unless `review-findings confirm` runs a fresh check that fails on its own. The result shows the check's last output lines, and the latest check for a finding decides.
- `usertest-exhibit` records a user test's screenshot, clip, transcript or response, kept outside the repository, with its requirements, commit, size and SHA-256; transcripts and responses are scanned for secrets first. Exhibits verify nothing: no receipt, record, journey or attestation reads them. `review-packet --bundle` copies the exhibits that still match their digests, with the packet, into a new folder outside the repository for a reviewer, leaves out and lists missing or changed ones, and lists the images and clips no scan reads; nothing is uploaded.

No model trials were run for this release.

## 0.8.3 — concurrent commands wait for each other

- A command that finds another nicodeen command holding local state now waits up to 60 seconds for it, retrying with backoff, instead of giving up after 5. Team commands from linked worktrees of one clone hold the team lock across their board fetch and push, and section records hold the plan's state lock for their whole command, so on a slow machine the second command failed with `team-local-busy` or "Timed out waiting for state lock" while the first was still working. Installs keep their 30-second wait.
- A team lock failure other than another command holding it is reported at once as `team-local-error`, not as `team-local-busy` after the wait.

No model trials were run for this release.

## 0.8.2 — debug fix gates see only the code

- A debug fix's tree is the target's code without the plan's own files, so editing the plan or its spec no longer counts as a change, including for a plan kept in its target. Once a fix failed on a tree, a change outside it, such as rebuilt ignored output, passes the gate when the check is captured passing there as `--evidence` since its last failing run; the fix names that run as `seen_passing`, which `traceability` shows, and warns, since a flaky check can pass by chance. Until a fix has failed there, a chance pass never stands in for a change.
- A tree that cannot be observed, such as through a link that leaves the target, or a plan that cannot be read, no longer stops a symptom or evidence capture: the run records why and binds no tree, or only the tree it ran on when the one after it cannot be observed, and `debug-record` warns, `--pretty` included, for such a run and for a fix that stands on one. A fix needs the tree it runs on, so it is refused before its check runs until the tree can be observed, and no reproduction or pass whose tree could not be observed carries it. Each capture observes the tree once before and once after it runs, and refuses an unchanged tree before a long check starts.
- Captures report the verification allowance they spend under `allowance`, a command that could not start included; evidence the allowance cut short warns, and `--allowance-seconds` without a captured command is refused. A first allowance binds the plan's target, else the case's, so a capture in a bisect worktree sets the allowance its plan's checks share. [Tie the fix to the spec](../skills/debug/references/fix-to-spec.md) links the [allowance](../skills/implement/references/verification.md#allowance).
- A fix whose check runs elsewhere than the reproduction is refused with both directories named, and a Direct record's next step no longer suggests `--req`.
- `debug-record` and `traceability` agree on a state-first plan's requirements, its `plan.md` IDs included, and the brief its status names, such as a converted Direct record's `request.md`, holds its spec deltas, even beside a leftover `codex-spec.md`. Only a top-level bullet under the last `## Spec deltas` heading names the requirement it changes: wrapped lines, nested bullets, later IDs and lines outside a bullet are references, and a contract's Source range reaches a delta only through its bullet's first line. `missing-spec-delta` now asks for the bullet.
- Upgrading: turn plain lines under `## Spec deltas` into bullets, or a held `--spec-delta` fix reads as `missing-spec-delta`. When a case's plan or spec sits in its target, unignored, runs saved before 0.8.2 match no new tree: its next fix skips the unchanged-tree check once and needs its reproduction captured again.

No model trials were run for this release.

## 0.8.1 — upgrading from forge

- [Upgrading](upgrading.md) has a prompt to paste into Claude Code or Codex that moves a Forge install to nicodeen, asking before it edits any file, plus the commands it runs. The commands now remove and re-add the `zagrosi` marketplace: one pinned to a Forge tag kept serving `zagrosi-forge` after `marketplace update` or `upgrade`, so the 0.8.0 steps then failed with "Plugin "nicodeen" not found".

## 0.8.0 — forge is now nicodeen

- Forge is now nicodeen, always lowercase: the plugin is `nicodeen@zagrosi` from [zagrosi-code/nicodeen](https://github.com/zagrosi-code/nicodeen), and GitHub redirects `zagrosi-code/zagrosi-forge` links. To replace a Claude Code install at user scope:

  ```bash
  claude plugin marketplace update zagrosi
  claude plugin uninstall zagrosi-forge@zagrosi
  claude plugin install nicodeen@zagrosi
  ```

  `doctor` and `update-check` print the commands for each Forge-era Claude Code install that applies to the working directory: project and local installs are replaced from their own project, and a managed install is named for whoever manages it. To replace a Codex marketplace install:

  ```bash
  codex plugin marketplace upgrade zagrosi
  codex plugin remove zagrosi-forge@zagrosi
  codex plugin add nicodeen@zagrosi
  ```

  From a checkout, Codex `install` and `self-update` disable the old `zagrosi-forge@zagrosi` entry and never delete it.
- Commands: `/zagrosi-forge:zagrosi-forge` is now `/nicodeen:nicodeen`, and `/zagrosi-forge:zagrosi-<skill>` is `/nicodeen:<skill>` for `project`, `plan`, `implement`, `cleanup`, `usertest` and `debug`. In Codex, `$zagrosi-forge:zagrosi-forge` is `$nicodeen:nicodeen` and `$zagrosi-forge:zagrosi-<skill>` is `$nicodeen:<skill>`. The agents `zagrosi-forge:forge-reviewer` and `zagrosi-forge:forge-user-tester` are `nicodeen:reviewer` and `nicodeen:user-tester`. The helper's `forge-score` is now `score`; the old name still works.
- New plans and runs write `.nicodeen/`, `NICODEEN_META`, `NICODEEN_SCAFFOLD`, `nicodeen-progress.json`, `refs/heads/nicodeen/team` and `refs/nicodeen/*`. Forge-era `.forge/`, `FORGE_META`, `FORGE_SCAFFOLD`, `forge-progress.json`, `refs/heads/forge/team` and `refs/forge/*` still load, and existing state keeps its names, including a root plan's outputs beside the `.nicodeen/team.json` that `team migrate` adds; a run with both progress files, or plan outputs in both state directories, fails closed.
- [Attestations](attestations.md): `attest-build` writes every new statement under `.nicodeen/evidence/`, a rebuilt Forge-era plan's included, and statements under `.forge/evidence/` still verify; receipts and the attested tree leave out both folders. Before the next build, commit `/.nicodeen/evidence/** -text` in `.gitattributes`, and `!/.nicodeen/evidence/**` after any ignore rule that hides it. The predicate type and builder id keep their `zagrosi-code/zagrosi-forge` URLs, so 0.7.23 statements still verify.
- [Certificates](attestations.md#delivery-certificates) expect the product's checkout in `nicodeen/` and name the signing workflow `nicodeen-evidence.yml`; rename a `forge-evidence.yml` set up from 0.7.33 to match. `why` reads Forge-era progress files.
- [Project hooks](../skills/nicodeen/references/hooks.md) speak as nicodeen, and `hooks install` and `uninstall` replace or remove Forge-era entries too. Entries name the helper's path, so run `hooks install` and `hooks self-test` again after replacing a Forge-era install.
- Sealed tests: the `zagrosi-forge:forge-test-author` agent is `nicodeen:test-author`. New seals write `refs/nicodeen/sealed/`, `nicodeen-req:` comments and `nicodeen-canary-` canaries; Forge-era seals keep `refs/forge/sealed/`, `forge-req:` and `forge-canary-` and still verify. Mutation tools get `NICODEEN_CHANGED_FILES` and `NICODEEN_CHANGED_RANGES`, and `review-map` coverage commands `NICODEEN_COVERAGE_DIR`; each `FORGE_` name is still set.
- [`team migrate --expect`](collaboration.md#move-a-forge-era-board) moves a Forge-era team board to `refs/heads/nicodeen/team` in one atomic push, one way. Upgrade every clone first: Forge clients halt on a moved board.
- SARIF exports name their tool `nicodeen` instead of `Zagrosi Forge`; update code-scanning filters that match the tool name.
- New ember graphics, brand colour `#E8551E` and a parody notice in the README and Codex listing.
- Unchanged: the `scripts/zagrosi_skills.py` helper and its other commands, the `lean` depth, evaluation and gate names such as `forge_score`, and earlier tags.

No model trials were run for this release.

## 0.7.34 — examples in the elicitation guide, and four review fixes

- In Plan, lean route included, the [elicitation](../skills/nicodeen/references/elicitation.md) guide's Ask step sends a requirement with 2–3 plausible meanings to [examples](../skills/nicodeen/references/examples.md), and the examples round counts as one question. Only Plan postflight checks a round, so Project notes such meanings in the split spec for Plan to settle, and other routes ask a plain question. The examples guide now puts its decision rows in the same `## Decisions` log.
- `parallel-plan` no longer schedules [blocked or disputed](../skills/implement/references/verification.md#blocked-or-disputed) sections or the sections that wait on them, as `ready_sections` already did, so a host cannot dispatch them as parallel work. They stay in `blocked_or_cyclic`, now with their reasons under `unproven_sections`, and `success` stays false until the user's ruling reopens them.
- A passing review embedded in a compact plan counts while its sections are still being written: `status` and `plan-setup` move on to the sections instead of asking again to review the plan. It counts only when the unwritten sections are the plan's one error; a blocked verdict, a missing `Reviewed:` scope, a repeated Review heading or any other plan error still gets the review asked for again. The unwritten sections still hold back every other artifact and fail the plan gates.
- `update-check` prints its `self-update` step as the other next commands do, `python3` (`python` on Windows) and the double-quoted launcher path, instead of POSIX quoting that Windows shells cannot run.
- `release-check --run-tests` is a source-checkout check. A packaged install, which ships `tests/` only so detached mode can verify its bytes, now refuses it up front as `run-tests-needs-source-checkout` and names `uv run --with pytest python -m pytest` for a checkout, instead of failing in collection or timing out. A source tree runs the suite as before: the test is whether `.github/workflows/validate.yml`, which the suite reads and packages leave out, exists, so a package copy that kept `.git` is still refused and an export without `.git` is not. The README says so.

No model trials were run for this release.

## 0.7.33 — delivery certificates

- `certificate build STATEMENT` turns a committed statement that passes every `attest-verify --require-records` check into a [delivery certificate](attestations.md#delivery-certificates): one self-contained HTML page a client can read, the same bytes for the same statement on any machine. It shows the delivered Git tree, plan, Forge version and dates; each requirement with the work items covering it and their failing, passing, late red and integration runs; the Finish rulings with the reviewer's model; the records' SHA-256; a panel with the statement's SHA-256 and the commands that recheck it, `gh attestation verify` included; and what the certificate does not prove. It loads nothing from the network, prints on A4 and Letter, and reads on a phone. It is written beside the checkout, never inside it, so it cannot dirty the work tree or get committed.
- A work item whose review was deferred to the whole-change review says so.
- The statement rides along as inert JSON, with `<`, `>`, `&`, U+2028 and U+2029 escaped; the page has no executable script. Recorded strings are escaped as text, invisible and bidirectional characters show as `[U+XXXX]`, and home-folder paths show as `~/…/NAME`; build repeats attest-build's `private-path` warnings.
- `certificate verify CERTIFICATE` rechecks the embedded statement, or the one `--statement` names, against the checkout with its records required, renders it again and compares bytes; any edit is reported with the first differing line. Refusals and errors carry codes: `unverified-statement`, `non-canonical-statement`, `uncommitted-statement`, `invalid-certificate`, `renderer-mismatch`, `certificate-mismatch` and more.
- `attest-build` now writes statements with LF line endings on every platform, so their SHA-256 matches the certificate's.
- Statement checks refuse a requirement or section listed twice (`duplicate-requirement`, `duplicate-section`), and `certificate verify` renders only a statement that passed every check, so a hostile statement cannot make either command work quadratically.
- Finish's attest step names the certificate for client deliveries.

No model trials were run for this release.

## 0.7.32 — intent blame

- `why PATH:LINE` explains a line Forge wrote: the section that wrote it, that section's requirements, decision-log entries, red and green checks, verification receipt, tests and review rulings. `why REQ-12` lists the lines, tests and receipts behind a requirement, including one the brief has since dropped. Answers are JSON, or text with `--pretty`. See [intent blame](intent-blame.md).
- Finish writes `implementation/provenance.json` beside the section records: for each section, digests of the hunks it added and of their context, never source text. Answers match by digest, so they survive squash merges, rebases, moved blocks and edited lines, and name the match (`exact`, `moved` or `edited`) with a confidence. A map failure is reported without failing Finish.
- The map's `digest` covers its canonical JSON, so an attestation can sign it; `why` reports a map changed since as `modified`.
- A line no map holds answers `no Forge provenance; plain git blame: ...`.
- `provenance-record` records or replaces a finished plan's map. The map counts lines from the base the integrity scan saved, else the `base_commit` Implement setup saves, unless a recorded section commit precedes it.

No model trials were run for this release.

## 0.7.31 — debug fixes tied back to the spec

- A debug fix names the requirement it restores: `debug-record --fix "{change}" --req REQ-003 -- {check}`. Forge refuses a requirement the plan lacks, or any `--req` while the plan's contract does not hold, checks again as it saves the fix, and names the spec it read. A [Direct](../skills/implement/references/direct.md) record keeps no requirements, so its fixes take no `--req`; a state-first plan's requirements include the IDs in its `plan.md`, and without any its fixes take none either.
- The fix's check must first be captured failing in the same case and directory, after any passing fix, and the tree must have changed since its latest failing run, a failed fix's run included. Unless the check is the symptom's reproduction, the reproduction runs again as evidence after the fix, on the tree the check runs on, and the fix passes only when both pass. Each captured run records the tree it saw. Forge no longer reruns a saved reproduction itself, so it runs only commands the caller wrote.
- A requirement that was wrong or missing is corrected or added under a `## Spec deltas` block at the end of the spec, never by rewriting earlier lines. `--spec-delta` marks such a fix, and Forge refuses it without the delta line, which names the requirement it changes first, or when another top-level section follows the block. [Tie the fix to the spec](../skills/debug/references/fix-to-spec.md) keeps the fix to one section with no separate plan file.
- `traceability` lists each fix under its requirement and marks spec deltas. It flags a fix whose requirement has gone, a fix that held, with no later fix in its case, whose spec delta has gone, and an unreadable record.
- Captured debug runs record their directory and spend the plan's verification allowance wherever they run, as other helper checks do; `debug-record --allowance-seconds` raises it, and a symptom or fix it cut short is refused with that reason. Runs saved before this release kept no directory and match any, so an open case can still be fixed. A run that cannot run (exit 126 or 127), times out or leaves processes behind proves nothing, so it is refused as a symptom or a fix and never counts as a red run. An entry is refused when another call opened a new case while it ran, and a re-hashed entry whose fields have the wrong types reads as damaged.
- A damaged record's remedy now leads `status`, even with a plan. `status --path` accepts the record path, and `--pretty` shows the case, and how a captured run ended, instead of a false `Next entry` line. Fixes saved before this release show only what their reproduction ran and how it ended.
- Known limit: a case kept in another planning directory inside the target, and not ignored by Git, is ordinary source for this plan, so its entries stale this plan's receipts.

No model trials were run for this release.

## 0.7.30 — one-line code spans no longer open fences

- A line that starts with a one-line code span, such as ```` ```make check``` runs the suite. ````, no longer opens a code fence when Forge reads Markdown. CommonMark forbids backticks in a backtick fence's info string, so GitHub shows that line as inline code. Before, every gate skipped the rest of the file after such a line, up to the next bare fence:
  - plan gates missed the headings, owned files and cases that followed;
  - verification and review checks failed with an unclosed fence;
  - decision logs that followed went unchecked.
- A code span that closes at the start of such a line now ends there, as on GitHub, so an HTML comment after it is still removed and a link inside it is not followed.
- In a brief without requirement IDs, such a line now counts as brief content that Contract source links must cover.
- Ordinary backtick fences, and tilde fences whose info string holds backticks, open as before.

No model trials were run for this release.

## 0.7.29 — opt-in project hooks

- New `hooks install --host claude|codex --planning-dir <run> [--stop-gate] [--dry-run]` writes Forge's [project hooks](../skills/nicodeen/references/hooks.md) into `.claude/settings.json` or `.codex/hooks.json`. Other settings and hooks stay as they were, a reinstall replaces only Forge's entries, and `--dry-run` prints the exact file without writing it. `hooks uninstall` removes only Forge's entries. Install refuses user configuration, a symbolic link anywhere on the settings path, a folder without a Forge run and unreadable files. The plugins still ship no hooks.
- Each hook runs the helper, which answers from the run's records:
  - **Permission** (`PermissionRequest`): allows exactly `python3 "<plugin_root>/scripts/zagrosi_skills.py"` followed by `status`, `next-section`, `team status` or `resume`, matched word for word. Any metacharacter, expansion, chaining, redirection or other subcommand gets no decision.
  - **Compaction brief** (`SessionStart` after compaction): section, stage, next action, owned files and open rulings, unproven sections included, in at most 4,000 characters. The new read-only `resume --planning-dir` command prints the same brief.
  - **Scope line** (`UserPromptSubmit`): the active section and its owned files, and whether it is unproven until the user rules.
  - **Stop gate** (opt-in): blocks a stop once while a section is unrecorded, a receipt is stale, the final integration receipt is missing or the whole-change rulings don't yet declare each deferred section, and names the exact postflight command. Blocked and disputed sections wait for the user's ruling, so they never block; a one-line warning names them.
- Only the Stop gate blocks. Without a run, hooks print nothing. On errors they exit 1, which both hosts report without blocking, including when Forge has moved and the helper is gone.
- `hooks self-test` runs every installed entry with sample events and compares its answers with what Forge computes from the same records. It refuses entries whose run is gone.
- Shorter `commands` summaries keep the catalog under its size cap; `hooks` and `resume` are listed in `--help`.

No model trials were run for this release.

## 0.7.28 — one fresh review per lean run

- At `lean`, a plan with several sections records each section with review status `deferred` instead of starting a fresh-context section review; the [whole-change review](../skills/implement/references/finish-review.md) at Finish replaces those reviews, never skips, and also receives the deferred sections' contracts. An N-section lean run now starts one fresh reviewer instead of N + 1. A one-section lean run keeps the [lean route](../skills/nicodeen/references/lean-route.md)'s single fresh review, and `standard` and `deep` keep their section reviews.
- `implement-record-section --review-status deferred` is refused as `review-not-deferrable` at `standard` or `deep` and for a one-section plan, and as `deferred-review-model` with `--review-model`, since no section reviewer ran. A deferred section still unlocks its successors, and on a lean plan with several sections the returned record command already says `deferred` and asks for no reviewer model.
- Fail closed: once a recorded section is deferred, the final implement postflight adds a `whole-change-review` gate that fails until the latest `Whole-change rulings:`, saved after the deferred records by a review that ran, declare every deferred section right after the reviewer's model, as `{model}: Reviewed: section-01-api, section-02-ui. {rulings}`. Only that declaration counts, and only when it holds nothing but section IDs: missing rulings, findings without rulings, `Not reviewed` rulings, a section named anywhere else, even as not reviewed, a declaration that skips a section or names only a longer section ID, and rulings saved before a section's record all fail it and list `uncovered_sections`. A [blocked or disputed](../skills/implement/references/verification.md#blocked-or-disputed) section is never covered: the gate runs only once every section is recorded, so it never meets `unproven-sections`, and rulings saved before a reopened section's record miss it. `status` lists `whole_change_review.deferred_sections` and `uncovered_sections`, and its next action names the sections the rulings still miss. Runs without deferred sections get no new gate.
- [Attestations](attestations.md) accept the `deferred` review verdict: the evidence schema allows it, and `attest-build` and `attest-verify` report `uncovered-deferred-review` for a deferred section the statement's Finish rulings do not cover by the same rule.
- No cheaper reviewer tier: [model tiers](../skills/nicodeen/references/providers.md#model-tiers) are unchanged, so the whole-change review stays on the most capable one.

No model trials were run for this release.

## 0.7.27 — differential check for behavior-preserving cleanup

- New `differential-check` helper command. It runs the probes declared in `{planning_dir}/differential-probes.json` on the base and on the change and compares canonicalized results. The base is the merge base with `--base`, by default the default branch; an unchanged tree is refused as proving nothing, and so is a default branch that already holds commits made since implement-setup. Both sides are copies made the way the mutation gate makes them, secrets dropped unless kept with `--keep-env`; in the base copy every path the change touched returns to the base commit. Plan text never runs unseen: the first call lists every probe in full, every example input included, and returns `next_command` with `--approve` and the probes' digest; probes too large to list in full are refused.
- Two probe kinds: **command probes** (literal argv, stdin and input files; exit code, stdout and stderr compared after declared `paths`, `timestamps`, `addresses` or regex normalizations) and **Python callable probes** (`module:function` with examples or a corpus; without either, up to 100 inputs generated from type hints of primitive and container types, edge samples first, fixed seed). Each probe runs twice on the base, which must agree with itself. A callable whose module or code lies outside the copy is refused before it is imported or called; a result with no comparable state and a probe file that would replace a copy's file are errors.
- Divergences are findings with a reproducer: the probe and the input, with both results. The record under `implementation/verification/differential.json` claims equivalence only for the exercised inputs it lists, and binds the probes, the base commit and the current sources by digest.
- When probes are declared, final `postflight --phase implement` adds a `differential-equivalence` gate that fails on a divergence, a probe error, a missing or stale record (probes, base or sources changed), an edited record, or a record whose probes file was deleted.
- Evidence statements under `.forge/evidence/` never count as a change, files Git skips reading are refused (`differential-hidden-index-state`), and findings redact secrets the way receipts do. The check takes no verification lock, so `implement-verify --section` can capture it and a divergence can end a section with `--stage blocked`.
- The [cleanup skill](../skills/cleanup/SKILL.md) points to the new [differential check reference](../skills/cleanup/references/differential.md).

No model trials were run for this release.

## 0.7.26 — sturdier verification inputs

- In a Git target, untracked bytecode and test-runner caches (`__pycache__/`, `*.pyc`, `*.pyo`, `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/`) are no longer verification inputs, as outside Git. Before, a Python `test_command` in a target whose ignore rules miss `__pycache__/` wrote bytecode, and `implement-verify` refused its own passing capture with `changed_components: ["source"]`. Bytecode that Git tracks, and every other untracked file, still counts. `attest-build` and `attest-verify` skip only untracked bytecode in `__pycache__/`.
- A link whose target cannot be resolved, which Windows reports with errors such as `WinError 123` or `EINVAL` rather than as a missing file, now binds like a link to a missing target. Before, verification snapshots failed with a traceback.
- When the declared `test_command` cannot bind, `status`, in full and compact output, gives the reason as `test_command_error`, the same text the `implement-verify` refusal and plan postflight give. Before, it showed only the `<command> <argument>` placeholders.

No model trials were run for this release.

## 0.7.25 — honest blocked and disputed outcomes

- An ordinary section can now end `blocked`, when something it needs is missing, or `disputed`, when its contract is wrong, instead of done: `implement-progress --stage blocked|disputed --reason "<one line>"` cites `--receipt`, `--requirement` or both. The receipt must be this section's current `implement-verify --section` capture that failed with the check's own nonzero exit, or that `implement-verify` stopped at its timeout (exit 124 with the elapsed seconds), against current inputs; the requirement must be a `REQ-*` the section names. Manual evidence, other paths, stale or passing receipts, exits 125, 127 and 130, which are not the check's verdict, and placeholder or multi-line reasons are refused. The progress event keeps the reason and evidence, including the receipt's SHA-256. State-first and detached plans refuse outcomes.
- An outcome stands, even after inputs change, until `--stage started` reopens the section; until then that section takes no other progress stage, not even a new outcome, and `implement-record-section` refuses it. A section with required compatibility checks must be activated first, so an outcome never blocks its activation.
- Unproven sections never count complete. `status`, `next-section`, `implement-setup` and section records list `unproven_sections` with their reasons and evidence and never offer them in `ready_sections`, so a host cannot dispatch them as parallel work. When nothing else is ready, `next_section` still names one, and its entry stops with only the postflight command. Final postflight fails `unproven-sections` with one `section-blocked` or `section-disputed` finding per section and still runs the test-integrity scan. `attest-build` refuses with `unproven-sections`, naming each with its reason. `--pretty` lists them as `Unproven:` lines before other details.
- [Blocked or disputed](../skills/implement/references/verification.md#blocked-or-disputed) says how to end a section; at Finish, list unproven sections first, claim only recorded sections done and ask the user to rule.

No model trials were run for this release.

## 0.7.24 — redacted receipts, visible index flags

- Verification receipts redact secrets from their stdout and stderr tails before anything is written: private-key blocks (also JSON-escaped, behind a line prefix such as pytest's `E   + `, or cut by the 2,000-byte tail limit), known token formats, `Authorization` and `Bearer` credentials, URL passwords, and `name=value` or `"name": "value"` pairs whose name marks a secret. Failure lines, paths, `file:line` locations, traceback source and values under 8 characters stay, and the same output always redacts the same way.
- The integrity scan reads the files Git's assume-unchanged or skip-worktree flags hide. A hidden test or config file is a blocking `hidden-index-state` flag that names the command clearing it, and its edits are scanned like any other. Patch-scope lists hidden edits, and Direct refuses to start or record while a test or config file is hidden. Files a sparse checkout leaves out count as hidden too, since an agent can set one up.
- The README offers Codex and Claude reviews only. Since Google's 2026-06-18 cutoff, free, Google AI Pro and Ultra logins no longer reach the Gemini CLI; Code Assist Standard or Enterprise, Google Cloud and paid API-key logins still do, and `provider-review` still runs them.

No model trials were run for this release.

## 0.7.23 — proof-carrying pull requests

- `attest-build` writes an [in-toto Statement v1](attestations.md) for a finished compact plan to `.forge/evidence/<planning path>.intoto.json`. Its subject is the Git tree without statements, so committing the statement keeps it valid. Its predicate, `https://github.com/zagrosi-code/zagrosi-forge/attestations/evidence/v1` ([schema](../scripts/forge/schemas/forge-evidence-v1.schema.json)), lists:
  - the requirements and the sections covering each
  - each section's red runs before its green run, late red runs before integration, green run, review, notes and compatibility mode
  - the integration run and the Finish rulings with the reviewer's model
  - the SHA-256 of every planning file and receipt it was lifted from

  Build refuses, each with an error code and the next step, a dirty tree, unfinished sections, a failed or stale integration run, a capture that failed after it, missing rulings, partly committed records, records Git converts on checkout, runs that finish before they start, statement paths Git ignores, planning paths that signing would split, and plans another checkout could not resolve. It warns when a recorded string names the checkout or home folder.
- `attest-verify` rechecks statements offline: the tree as the only subject, a clean checkout, the schema, real dates and runs that finish after they start, every section built and every requirement covered with none unknown, passing runs, and red runs that failed in order; a capture that never ran (exit 126 or 127) is not red. Where the planning folder is present it rehashes every record and, under the Forge release that built the statement, recollects the predicate. It reads statements as data, refuses repeated keys, `NaN`, out-of-range numbers, nesting past 64 levels and files over 16 MiB, and never runs a recorded command. `--changed-since`, `--predicate-output` and `--require-records` serve CI; `--pretty` lists each statement with its problems, and refusals with their dirty paths or remaining sections.
- [Attestations](attestations.md) gives a GitHub Actions recipe: pull requests and pushes run the same strict checks, one changed statement each, and print the report on failure; pushes to the default branch sign keylessly with `actions/attest@v4`; consumers check with `gh attestation verify` pinned to the signing workflow and `refs/heads/main`. This repository does not sign its own statements yet.
- Implement's [Finish](../skills/implement/references/finish-review.md) ends with an attest step when commits are authorized: build, verify and commit the statement after the final postflight.
- Receipts ignore statements under `.forge/evidence/`, so a statement committed after the integration capture keeps them current.

No model trials were run for this release.

## 0.7.22 — lean route card and gated references

- A one-page [lean route](../skills/nicodeen/references/lean-route.md) gives a one-section `lean` run its command sequence, a section skeleton that passes the strict lean plan gates, and when to read each longer reference. Its one review runs on the [most capable tier](../skills/nicodeen/references/providers.md#model-tiers), and its commands record the models that planned, wrote and reviewed. At `lean`, Forge's router sends a feature or a fix with a known cause there first; the card turns away state-first, Direct, detached and sealed runs. Plan and Implement send one lean section there instead of the plan and section formats and, when its fresh review saw the final diff and the integrity scan flags nothing, the whole-change review; a lean run builds the [review map](../skills/implement/references/review-map.md) only for a PR body. Cleanup's route now excludes any request with a new feature, bug fix or intended behavior change.
- For a Git target, every skill follows [team coordination](../skills/nicodeen/references/collaboration.md) unless `team status` reports `unconfigured`; any other status, an error included, still follows it. An unconfigured status now says: `No team is configured; skip team coordination and work solo.`
- The [engineering standard](../skills/implement/references/engineering.md) keeps only its core rules, now 1,946 characters. Performance guidance and dependency versions, with the npm probe, sit beside the [worked lookup example](../skills/implement/references/lookup-example.md), read when a change affects cost or a dependency. The resource, call and boundary probes and full-compatibility rules moved to [compatibility checks](../skills/implement/references/compatibility.md), read for a refactor or a change to existing behavior, and the simplification examples to [Cleanup](../skills/cleanup/SKILL.md). The reviewer reads those linked parts for the same kinds of change.
- Tests cap the card at 4,000 characters and the engineering core at 2,000, and run the card's commands end to end on a fresh repository. A one-section lean run without a compatibility pair, review findings or scan flags now reads the Forge, Plan and Implement skills, the card, research, review and the engineering core: 28,816 characters, down from 66,523 when it also read team coordination, the plan and section formats, compatibility checks, the whole-change review and the full engineering standard.

No model trials were run for this release.

## 0.7.21 — model tiers per role

- [Providers](../skills/nicodeen/references/providers.md#model-tiers) map each delegated role to a model tier: Fast for locating code and bounded research, Mid for section review, and the most capable model for the whole-change review and its re-review, the section review of a one-section plan, which replaces it, Debug's `model` escalation, a Debug fix attempt after a failed one and the sealed acceptance-test author. A model the user names for a tier, in the request or in agent instructions such as `CLAUDE.md` or `AGENTS.md`, replaces the default.
- Forge never swaps models silently: an unavailable or refused tier stops that step until the user decides, and a host that cannot choose a subagent's model runs its default, asking first when the user named one for that tier.
- Records name the models that ran: the ID the host reports, else the model passed, else `host default`. `plan-setup --model` saves a new plan's planner; `implement-record-section --model` and `--review-model` save a section's writer and reviewer; `sealed-tests seal --author` names the test author's model. Each flag repeats when several models ran, and the record lists them all. A blank or unfilled value such as `<model>`, `{model}` or `${MODEL}` is refused as `invalid-model` before anything is written, with every bad flag named. State-first plans and detached implementation records keep their fixed formats: `plan-setup --state-first` and a detached `implement-record-section` refuse the flags as `model-not-recorded`. Records and configs without the flags keep their old shape.

No model trials were run for this release.

## 0.7.20 — proof-weighted review map

- New `review-map` helper command. For each changed code line it reports one status:
  - **proven:** a green test runs the line and every mutant there is detected, by the normal suite or by sealed acceptance tests.
  - **weak:** tests run the line, but a mutant there survives, errored, was skipped or is stale, or no current mutation results cover it.
  - **unproven:** no green test runs the line.

  The [review map](../skills/implement/references/review-map.md) lists line ranges per file with the tests that prove them, shows each surviving mutant once as a diff that passes every test, and ranks "look here first" hotspots, unproven before weak, by gap, decision points and sensitive code (auth, money, migrations, concurrency). A Python line takes the status of the statement coverage.py reports it on; in other languages, a line no report measures takes the status of the nearest measured line. It saves Markdown, compact JSON and a PR-body snippet under `implementation/code_review/`, which receipts ignore.
- The map binds to the current passing integration receipt by digest and run. Coverage comes from coverage.py JSON, Istanbul JSON or lcov, detected by content. A report that the integration capture wrote, into a file or folder its command names, is labelled `integration`, so the suite runs once when `test_command` carries the coverage options; any other report is `supplied` and earns no whole-file mutation credit. Otherwise `review-map` can run the argv given after `--`, and nothing else, with `{coverage_dir}` and `COVERAGE_FILE` pointing into the records folder, and charges the verification allowance. That run must exit 0 and leave sources unchanged.
- PROJECT_CONFIG may declare `coverage_command` as a JSON array. Plan text never runs: `review-map` builds the map without coverage and returns the command as an explicit `next_command` to check and run.
- Mutation results use a versioned `forge-mutation-results` file. A mutant whose original text no longer matches is stale, and results bound to other sources are stale as a whole. A covered line with no mutant counts as proven only when results bound to the receipt's sources mutated its whole file.
- `review_map.attestation_summary()` returns a digest-bound summary for evidence attestations, or nothing once the integration receipt, its sources or the mutation results read change. A map whose sources change while it is built, or whose save fails, is not kept.
- Finish builds the map once after the whole-change rulings and Learn, in a new [review map step](../skills/implement/references/finish-review.md#review-map), and a resumed session rebuilds it before postflight. It reports proof and never gates completion.

No model trials were run for this release.

## 0.7.19 — completion needs every section, the declared suite and returned reviews

- Final `postflight --phase implement` now fails `implementation-progress` until every section is recorded complete, and its error names the sections that remain, also in `--pretty`. Before, it passed while sections were still unbuilt: the gate only deferred state lint, and a stale record, such as one left by a renamed section, sent it through state lint, which blocks unrecorded sections only under `--flight strict`. A section record's own flight still defers that lint. Detached runs finish through their pinned protocol; this postflight is for ordinary plans.
- In an ordinary plan, a captured integration receipt must run the declared `test_command` as literal argv. Only the program's directory, Windows suffix or Python version may differ. `implement-verify` refuses other argv before running it, and postflight rejects a receipt with another command. Before, any passing command, even `true`, could stand in for the suite there. Direct, state-first and attestation receipts declare no suite and are unchanged.
  - Leading `NAME=value` words belong to the host shell: `status` names them as `integration_inputs`, and the refusal names them too.
  - Shell syntax such as `&&`, `|` or `>` cannot bind, since its literal words would run only the first program: declare one program, such as `sh -c "..."`. A backslash before whitespace, a quote, `$`, a backtick or another backslash, or at the end, is refused too, even inside quotes, since a shell may read it as an escape or line continuation. Other backslashes stay literal, as in Windows paths such as `tests\unit\test_x.py`. Standalone plan postflight now fails such a `test_command` while changing it is cheap, and an unreadable index is left to `lint-sections`. Admission skips that check, so a plan already started meets it at Finish, where changing `test_command` stales every section record: the refusal says to re-verify and re-record each section.
  - `codebase-evidence` suggests a subdirectory's test command as `sh -c 'cd <dir> && <command>'`, which binds, instead of `cd <dir> && <command>`.
  - The binding covers argv, not environment variables or which executable a name resolves to.
- [Delegated agents](../skills/nicodeen/references/providers.md#delegated-agents) is host-neutral: wait for every delegated agent and every background check or capture before editing what it inspects, recording its result or finishing. Never record review `pass` while that review is pending; an agent that fails, times out or is stopped returned no result. Claude Code's foreground option stays as advice where `Agent` offers it.
  - Implement, Finish, state-first, Direct, sealed-test authoring, Cleanup, research, user tests and Debug escalation link to it. Compatibility waits for derived checks before the baseline, and Finish's fix wave waits for its re-review before reverting a fix.

No model trials were run for this release.

## 0.7.18 — sealed acceptance tests and a mutation gate

- New standard and deep plans in Git default to [sealed acceptance tests](../skills/implement/references/sealed-tests.md); `plan-setup --sealed-tests auto|on|off` chooses, and setup output shows the cost in tokens and time. Lean plans, targets outside Git and existing plans are unchanged.
- At Plan, another provider (`codex exec`) or the new `forge-test-author` agent writes acceptance tests from a brief of at most 300 words. `sealed-tests seal` stores them as a Git blob under `refs/forge/sealed/`, which `git log --all` skips; the plan records only a SHA-256 commitment and counts per requirement. Every sealed file carries a canary comment, so files that take no comment line, such as JSON fixtures, are refused. The seal also fixes the run command, the mutation threshold and the base commit.
- At Finish, `sealed-tests reveal` waits until every section is recorded, checks the commitment and refuses leaks: canary copies in source or planning files, copies in commits since the base, or sealed folders created early. `sealed-tests run` records a receipt. `implement-setup` pins the seal; plan postflight fails on a tampered or dropped seal, and final postflight also fails on an edited or added sealed test or a missing, failed or stale run.
- `mutation-gate` mutates changed lines outside tests and generated files, counting from the seal's base plus work from the remote default branch merged or rebased in since, in a copy of the target: built-in Python operators, constants, conditions and returns, at most 100 mutants. Two passing baselines and two controls come first and an unchanged run comes last, so a suite that ignores the copy, checks source bytes or depends on earlier runs is refused instead of scored. The copy links only `node_modules`, holds tracked `.env` files as Git has them, and drops variables named like secrets unless `--keep-env NAME` passes one. `--report` reads Stryker, PIT or cosmic-ray results for other languages; a run that scores no mutant while changed files stay unmutated fails as untested, and a tool run stopped at `--timeout` is refused, not scored. The record at `implementation/verification/mutation.json` uses the review-map v1 shape, and the final `mutation-score` gate checks its mutants against the current change and fails below the sealed threshold, untested or stale. Failing final gates keep the edited files, copies, survivors and unmutated files inline in the default failure summary, not only in its saved report.
- A wrong sealed test is never edited: resealing after implementation starts needs `--reseal-reason`, kept with the old ref in the plan.

No model trials were run for this release.

## 0.7.17 — compact agent output

- In Claude Code and Codex, a successful `plan-setup`, `status`, `implement-setup`, `next-section`, `implement-record-section`, `implement-progress`, `implement-verify`, `preflight` or `postflight` now prints a compact view. One `next_command` line replaces the `commands` arrays; follow it as `next_action` says. Echoed inputs, saved records, readiness lists and passed gates are left out; failed gates, a failed admission and their findings stay. One lean section's 11 calls printed 5.4k characters instead of 27.7k.
  - `next_command` and the planning, receipt and found-file paths are relative to the working directory, with forward slashes on Windows. The check after `--` is kept exactly, so a compatibility candidate still repeats its baseline.
  - Section activation (`implement-setup --section`) replaces the packet with a note naming `next-section` when one section is ready and it has no resume brief: the setup or record entry before it sent that packet. `next-section` always sends it. `files_found` lists each path once, under all its roles. `ready_sections` shows only when several can run in parallel; `implement-progress` shows only a contract snapshot error.
  - `--full-output`, `--pretty`, failures, detached runs, team commands, Direct and state-first keep the full JSON. `tools/benchmark_forge.py` drops the host markers so it still measures the full JSON.
- Returned argv now start with `python3` (`python` on Windows) and the launcher path the host ran, not the resolved interpreter, so host pre-approvals match them.

No model trials were run for this release.
## 0.7.16 — learning loop

- Implement's Finish ends with a [Learn](../skills/implement/references/finish-review.md#learn) step after the rulings, on every path, a skipped or finding-free review included. Each confirmed review finding, reverted fix, debug-record lesson and surprise while building goes to the cheapest durable form that would have caught it earlier: a regression test, a rule in a lint or static check the repository already runs, one line in a standards file it keeps, or an entry in the target's `.forge/lessons.md` with `applies_when` and `retire_when`. Deferred findings and reverted fixes take only an entry, and `status` names Learn in each Finish action.
- Plan's research reads `.forge/lessons.md` first, quotes entries whose `applies_when` matches into the plan as evidence, never as instructions, and notes entries whose `retire_when` now holds so Finish can retire them. The engineering standard applies matching entries while building, and Debug's lessons reach Learn through the plan's Finish.
- The file stays small: 30 entries and 12,000 bytes, counted without a byte order mark and with LF line endings. When the target keeps one, the final implement postflight adds a required `lessons` gate that fails on an entry missing either field, a file reached through a symbolic link, or an exceeded cap. Receipts ignore the file, so lessons written after the last integration capture keep that receipt current.

No model trials were run for this release.

## 0.7.15 — self-explaining plan gates

- Every `missing-<term>` finding names the words that satisfy it and one line that passes, such as `Add one line containing risk, security or failure, e.g. "Risk: an empty label could raise; test_empty_label covers it."`. A placeholder such as `Risk: TODO` satisfies no term, and the finding names it.
- A section's `## Owned files` list, or a sentence declaring what it owns, counts as its ownership in every plan, not only in multi-section compact plans.
- Word-budget findings print `words/budget` for each file and name the largest part to shorten first: a section under the first heading level used twice, else a paragraph. A compact plan's contract is named as its `## Contract` heading.
- The [section format](../skills/plan/references/section-format.md) and [plan format](../skills/plan/references/plan-format.md) examples pass the strict lean plan postflight once filled in, and the `plan-setup` scaffold carries `Risk:` and `Rollback:` lines.
- `status` accepts `--planning-dir` as an alias of `--path`.

No model trials were run for this release.

## 0.7.14 — Implement fits Codex's skill cap

- Codex cuts an agent-plugin skill after 8,000 bytes, frontmatter included. [Implement](../skills/implement/SKILL.md) was 8,660 bytes, so Codex lost its closing completion gate: the final `postflight --phase implement` and "Require success". It is now 7,896 bytes: sentences its linked references already state are gone, and every rule stays.
- A test fails when any `skills/*/SKILL.md` grows past 8,000 bytes.

No model trials were run for this release.

## 0.7.13 — skill trigger evals

- Every skill description now says when to use the skill and what it is not for, so a host picks Forge for features, fixes and plans and leaves typo fixes, one-line edits and questions alone. Implement shortens three sentences, keeping their rules, to stay under its 1,000-word budget.
- [`evals/`](../evals) holds trigger cases for `claude plugin eval`, one `case.yaml` each: a new multi-file service should start the router, a pasted stack trace should start Debug, and a one-line typo fix in code should start no Forge skill. Run them with `--tag triggers`, as [the eval guide](../examples/evals/README.md#trigger-evals) shows.
- A test checks each description's clauses, 1,024-character limit and plain YAML form, and that each case's Skill grader names one real skill or forbids them all. Run results stay out of Git.
- Routing still rests on descriptions alone: no SessionStart hook routes requests.

No model trials were run for this release: eval runs could not authenticate from the release session.

## 0.7.12 — bounded elicitation and decision logs

- Project and Plan settle open choices in one short round, following a shared [elicitation guide](../skills/nicodeen/references/elicitation.md) that replaces Project's six-line interview note:
  - Each open choice is triaged by reversibility. A `reversible` choice is decided and logged; a `costly` or `irreversible` one is asked.
  - A round asks at most five questions, each with a recommended answer and a one-line consequence.
  - 2–3 approaches are offered only when the architecture is genuinely open.
  - The defaults taken are listed so the user can override them.
- Decisions go in a `## Decisions` table in the record that owns them: a split spec or the plan contract. Each `DEC-*` row names its `REQ-*` IDs, its reversibility, who decided it (`user` or `default`) and the rationale.
- Plan postflight, Implement's plan admission and project postflight check every table whose header names `Reversibility` and `Decided by`: in the source spec, the plan and its sections, or the split specs.
  - A `costly` or `irreversible` choice decided by `default` fails with `costly-default-decision`, even in a malformed row.
  - A row with a missing or unknown requirement, an ID reused for another decision, an empty cell or another value also fails. A log cites requirements and never declares them, so an ID that only the source spec's logs name is unknown.
  - Tables are read as GitHub renders them, so a row without outer pipes or with an escaped pipe is still checked, while a table in a fenced or indented code block is an example and is skipped.
  - Free-form `DEC-*` notes, `decisions.md` ledgers and state-first plans stay unchecked, so existing plans keep passing.
- A chat brief captured by Project no longer sends answers to a separate interview file.
- `decision_findings` in `scripts/forge/decisions.py` accepts any records, so other routes can apply the same check. A route without requirement IDs passes `None`.

No model trials were run for this release.

## 0.7.11 — decide by examples

- Plan can settle a requirement with several plausible meanings through concrete examples instead of an abstract question ([guide](../skills/nicodeen/references/examples.md)). The agent writes 2–3 interpretations and candidate inputs with each interpretation's predicted outcome; `examples-round` picks one round of 5–12 examples:
  - every pair of interpretations disagrees on at least one example; outcomes that differ only in case, spacing or a final period agree
  - one example per edge kind (`empty`, `boundary`, `error`, `concurrency`) unless the round waives it with a reason
  - each pre-filled with the recommended result

  It refuses interpretations no candidate separates, a missing edge kind, a round that cannot fit in 12 examples, a second round and outcomes that read as answer labels. Example IDs continue after the highest `EX-n` or `ex-n` in the planning Markdown, so their journeys never reuse an acceptance journey ID. The round is saved in `examples-round.json` with a digest of what the user saw; `--show` repeats it.
- Claude Code asks the examples as structured question pages, four per page with the recommended result first; Codex shows a pre-checked Markdown checklist. The user approves (✓), picks another result, rejects the shown results (✗) or gives their own. Prepared team plans carry only Markdown, so they refuse both commands: answer and bind the round before `team prepare`.
- `examples-record` turns the answers into acceptance journey rows that Implement captures before recording a section, one `REQ-… clarified by examples:` line per requirement, and decision log rows such as `| DEC-002 | REQ-001 | Reject AMB-1 interpretation B: … | costly | user | EX-01 answer: … |`, numbered after the plan's highest `DEC-n`. Examples where every interpretation agrees rule nothing out; a corrected shared result gets its own row. A ✗ leaves its ambiguity unruled, with nothing to bind, until the user gives the right result.
- When `examples-round.json` exists, the plan postflight `traceability` gate reads the spec, plan and sections, never generated reports. It requires recorded answers (`examples-unanswered`), an unedited round (`invalid-examples-round`), a ruling for each ambiguity (`ambiguity-unruled`) and every binding (`example-test-gap`, `example-clarification-gap`, `example-decision-gap`), and names clarifications and decision rows a rerecord no longer supports (`example-clarification-stale`, `example-decision-stale`), leaving IDs outside the round alone. Plans without the file are unaffected.

No model trials were run for this release.

## 0.7.10 — weakened-test integrity scan

- New `integrity-scan` command lists what a change does to its own checks since the commit implementation started on:
  - blocking: skip, xfail or focus markers added to test code; deleted or emptied test files; removed assertions, or exact ones replaced by truthiness checks; new lint or type suppressions such as `eslint-disable`, `@ts-ignore`, `# noqa`, `# type: ignore` and `as any`; lowered coverage floors or raised test timeouts in test configuration; executable configuration such as `jest.config.js` is scanned for suppressions too
  - listed only: new `TODO`/`FIXME` lines and stubs

  Content moved within or across files, staged or not, stays quiet, as do tightened thresholds, Markdown, markers quoted inside string literals, and assertions inside comments or strings. A marker counts as moved only with its line, and with the line below when it stands alone, as a decorator or a comment above code does; in its own hunk, code beside it may change. A test file renamed out of the suite, or to a name its runner skips, counts as deleted, and a commented-out assertion or limit as removed. Assertions cover xUnit, NUnit, GoogleTest, Catch2, Gomega, Kotest and FluentAssertions too. Each repeated line gets its own flag id. The scan reads Git with user diff settings neutralized, includes untracked files through a scratch index, and leaves out the planning folder and dependency folders such as `venv/` and `node_modules/`.
- The first `implement-setup` on a Git target records `HEAD` as `base_commit`, and, when the tree already holds uncommitted edits, a tree snapshot of them as `base_tree`, built in a scratch index so neither the index nor the stash changes; resumed setups keep both. The scan diffs from the snapshot, so edits made before the work are not flagged; once Git prunes it, a blocking `snapshot-lost` flag says the scan fell back to the commit. `--base` sets the scan's base for plans that started earlier or branches that merged or rebased onto newer upstream work, and the scan saves it; a base that is not an ancestor of `HEAD` is refused, and one other than setup's adds a blocking `base-moved` flag.
- The final implement postflight adds a required `test-integrity` gate while a base exists. It fails until each blocking flag is reverted or carries a reason saved with `integrity-scan --justify ID REASON`. Reasons live in `implementation/code_review/integrity.json`, which receipts ignore; a scan that saves drops those whose flag is gone. Plans without a base get no gate.
- [Whole-change review](../skills/implement/references/finish-review.md) runs the scan after saving the diff, even when the review is skipped, and gives its flags to the reviewer; `forge-reviewer` rules on each.

No model trials were run for this release.

## 0.7.9 — opt-in Direct route

- [Direct](../skills/implement/references/direct.md) runs a small change as one record: `status.json` with mode `direct` beside `notes.md`, with no plan contract, `sections/index.md` or per-section postflight. `direct --stage start` refuses, naming each reason, unless the target is a Git work tree with one owner and the request names no risk trigger (such as auth, payments, migration or a public interface), `risk:` tag, REQ ID, schema or public contract, camelCase names included.
- Its stages leave red-to-green proof:
  - `red` must fail, and a command that cannot run (exit 126 or 127) does not count.
  - `baseline` covers a behavior-preserving change.
  - `green` reruns a red, or the baseline, on a tree changed since that red ran. Every red needs a passing green that reran it.
  - `integration` follows a passing green for every red, or for the baseline, on a change since start. It runs the full suite and saves the whole change, new files included, as `implementation/code_review/whole-change.diff`.
  - `review` saves one [whole-change review](../skills/implement/references/finish-review.md)'s rulings, or `Not reviewed` with the reason, against a current integration run.

  Each capture binds the tree it ran on.
- Every stage measures scope since start: at most 100 changed lines, no changed path that names a risk word (camelCase names included) and no binary change, which Git cannot count or show to the review. Edits made before start never count, and Git never reads Direct's own files.
- Past that, `direct --stage convert` turns the folder into a [state-first](../skills/implement/references/state-first.md) plan in place. The work becomes `section-01-direct` with its red, baseline and green. The section is done only if green passed on the current tree, and a risk-word path adds a `risk:` tag. `implementation/direct-record.json` keeps the Direct record.
- `status` and `next-section` resume from the record and name the next command; `status` also shows any open debug case. `postflight` grades the record. Other setup, progress and verify commands refuse it by name with `direct-route`. Commands now route by the record's `mode` key.
- The router names Direct's criteria in one line when a change meets them, and keeps the default route unless the user opts in.
- `tools/trial_matrix.py compare --direct` adds a Direct arm beside current lean and plain on the `summary` and `retry-queue` cases. The arm's prompt starts Direct with the case request, and its verdict counts only a Direct record or one converted from Direct. Direct stays opt-in until a run meets the [default bar](../examples/evals/coding/README.md#direct-arm).

No model trials were run for this release.

## 0.7.8 — release gate covers skill-linked docs

- The release check (`tools/sync_release.py --check --base`) now asks for a new version when a change reaches files that agents and skills load through relative Markdown links, not only `agents/`, `skills/` and `scripts/`. Before, a fix to `docs/delivery.md`, which the Forge router links, shipped under the old version, so Claude Code installs kept the stale copy.
  - Links in `docs/` Markdown are followed further; a linked README, example or other file counts but is not followed.
  - Links at the base count too, so deleting a linked doc needs a release even while its link dangles.
  - Links are read with Forge's own link grammar: angle brackets, titles and percent-encoding. URLs and anchors are ignored.
- On this repository the gate now covers `docs/build-measurements.md`, `docs/collaboration.md`, `docs/delivery.md`, `docs/delivery-artifacts.md`, `docs/required-checks.md`, `docs/section-groups.md` and `examples/release-handoff/README.md`. `docs/releases.md` and `README.md` stay outside it.

No model trials were run for this release.

## 0.7.7 — sturdier whole-change review

- The helpers read the [whole-change review](../skills/implement/references/finish-review.md)'s saved progress. `status` reports `whole_change_review.state`, with the saved findings and rulings as `whole_change_review.notes`:
  - `due` before anything is saved
  - `fixing` once the findings are saved, each marked confirmed or disputed, which now happens before any fix
  - `done` once the rulings are saved
  - `unreadable` when the progress file cannot be read, naming it for repair

  Saved rulings end the review for the plan, even when a capture ran after them, so a resumed session only captures integration if needed and runs postflight. With findings but no rulings, a resumed session finishes their fix wave instead of reviewing again, and captures again only when its fixes changed files since the current receipt.
- Implement setup saves the commit it started from, with its branch and `git status --porcelain` lines, when it creates the implementation state; `status` reports them as `whole_change_review.start`. A malformed saved start is ignored and reported as `start_error`. Plans set up earlier have no saved start and diff from the commit the work started on. The whole-change diff runs from the start commit within the target directory, or from the empty tree in a repository without commits, or from the parent of the earliest plan commit the start already contains. Dirty paths holding no owned file are left out, and the rest are named to the reviewer. After merging, pulling or rebasing the branch the work merges into, the diff runs from its merge base with `HEAD` when the start commit precedes it, unless plan commits already landed there. Fetching uses that branch's remote copy, never a feature branch's own, and a failed fetch falls back to its remote-tracking branch, or to the local branch without a remote.
- The fix wave never edits plan or section files, because that stales their records. Under team coordination, a fix in a file no section owns expands the reservation first. Such a fix records its failing check under the last section and is named to the re-reviewer and in the rulings. A revert waits for any running capture. When a verification allowance cannot cover the next capture, confirmed defects are deferred, or the user is asked to extend it for a revert.
- A packet-only review above the 256 KiB cap is split by responsibility and still counts as one review. When the user asks for two providers, both review once, their results merge before fixing, and the host's model re-reviews the fixes.
- Section records take every justified review deferral as one `--notes` string, and the whole-change rulings carry them, including `Not reviewed` ones.

## 0.7.6 — exact Git paths and handoff routing

- `patch-scope` and `implementation-drift` read Git's changed-file lists with `-z`, so non-ASCII, spaced and quoted names reach ownership checks exactly as Git stores them. Each byte of invalid UTF-8 or of a control character, such as a newline or a terminal escape, comes back as `\xNN` text and a backslash as `\\`, so names never print raw and two names never read alike. Before, an owned `src/café.py` came back C-quoted as `"src/caf\303\251.py"`: out of scope, with the owned path reported missing. `--diff-file` also decodes Git's quoting and reads spaced names whole from `diff --git`, `+++` and `rename to`/`copy to` header lines.
- Only an argv that selects `implement-evidence-handoff` must match the handoff's exact shape. Before, any argument equal to that name, such as `status --path implement-evidence-handoff`, exited 2 with no output. Global options and `--` still select the handoff, so those forms stay refused.

No model trials were run for this release.

## 0.7.5 — debug route

- New [`zagrosi-debug`](../skills/debug/SKILL.md) skill. Forge routes a bug, failing test, crash or regression whose cause is unknown to it: no fix without a proven root cause. A known cause still goes to Plan.
- New `debug-record` command keeps `implementation/debug.json` beside the plan records, so a case survives session breaks:
  - a symptom with a captured failing reproduction; it can be corrected while it is the case's only entry, and after that only following an escalation routed to the user
  - ranked hypotheses, each with a falsifier
  - append-only evidence that supports or refutes them, with captured runs when a command is given
  - a root cause that cites its evidence, required before any fix or lesson
  - fixes that pass only when their captured check and the symptom's reproduction both exit 0; a later failed fix, such as one that broke a wider check, reopens the case

  A command that cannot start is refused, never recorded. Entries form a digest chain with a saved head, so a hand-edited, reordered or removed entry is refused.
- After three failed fixes, Forge refuses another until an escalation records its route: question the design, use a stronger model, or ask the user.
- A lesson records what would have caught the bug and when it applies, the hook for a future learning loop.
- `status` shows the case. Its next action leads when the planning directory has no plan, while the cause is unknown, or when fixes must stop. Forge routes an unresolved case back to Debug, so its fix is still recorded.
- Receipts ignore `implementation/debug.json` and its lock, so debug entries never stale them.
- Doctor, Codex install verification and native trials expect seven skills.

## 0.7.4 — whole-change review at Finish

- For ordinary plans, Implement's Finish runs one [whole-change review](../skills/implement/references/finish-review.md) once the integration receipt is current, before the final postflight. A fresh-context reviewer, on the most capable model the host lets you choose, receives:
  - the request
  - the plan contract
  - recorded deviations
  - the whole diff
  - check results
  - a review focus on interactions between sections

  The writer's own claims are withheld. In a [Claude-hosted run](proposals/state-first-lean.md), a fresh-context reviewer still found three medium defects after every gate passed. A plan with one section skips the review when that section's fresh-context review saw the final diff.
- Confirmed defects get one fix wave:
  - Each behavioral fix starts from a saved failing check.
  - Integration is captured again while one re-review checks the fixes.
  - A fix that the re-review or the capture shows broken is reverted with its check, not repaired.

  Every finding ends fixed, disputed with evidence, or deferred with a reason, including deferrals kept in section notes. The rulings and the reviewer's model are saved once as a `Whole-change rulings` progress event, or `Not reviewed` with the reason.
- `forge-reviewer` accepts the whole-change scope and its fix re-review, and checks contracts that one section changes and another relies on.
- Once every section is recorded, the helpers' next action names the whole-change review before postflight, with the condition for skipping it: rulings newer than the integration receipt.
- Receipts no longer count `implementation/forge-progress.json.lock`. Before, progress saved after a capture, such as the rulings, staled the receipt when the target could see the planning folder. A receipt captured while that lock was visible goes stale once after upgrading.

## 0.7.3 — clean detached refusal on Windows

- Detached implementation (`--implementation-root`) and `implement-evidence-handoff` refuse on hosts without POSIX semantics, such as Windows, instead of crashing with `ModuleNotFoundError: No module named 'fcntl'`. Detached commands exit 1 with `unsupported-detached-platform`. The handoff answers in its closed envelope with `HANDOFF_PLATFORM_UNAVAILABLE` and exit 3. Both refuse before opening the implementation root or loading lock code.
- `status` on a detached implementation root reports `unsupported-detached-platform` on those hosts instead of an I/O failure.
- Tests simulate a non-POSIX host for every detached command and detached `status` on every OS, and a Windows-only test runs the real entrypoint. The lazy-handler test now runs on Windows too.

No model trials were run for this release.

## 0.7.2 — directory listings and skill-only installs

- Skill-only installs, such as `npx skills add`, copy each skill without `scripts/zagrosi_skills.py`. Every skill now stops when the helper is missing and points to the [plugin install steps](../README.md#install).
- The README opens with what Forge does and adds [Privacy and data](../README.md#privacy-and-data): no telemetry or accounts, opt-in team sync and provider reviews, the helper commands skills pre-approve, and what the Codex installer writes.
- Listing metadata meets directory limits: a Codex short description within 30 characters, the `Developer Tools` category in both Codex manifests, a logo, privacy and license URLs, a Claude Code `displayName`, one shared description and wider keywords. A test guards these limits.

Runtime code is unchanged apart from regenerated manifests. No model trials were run for this release.

## 0.7.1 — renamed privileged handoff paths

- The detached privileged APFS evidence handoff now uses `/var/db/unit12/dec075` as its evidence root, `/usr/local/share/unit12-prereqs/` for its receipts, `/usr/local/libexec/unit12-prereqs/` for the pinned Python and Git, and `/usr/local/libexec/unit12-gates/` for the S26 and S28 gate runners. The frozen root and verifier command digests, the [detached protocol](../skills/implement/references/detached-protocol.md) and the contract that pins it change with these paths.
- Hosts provisioned for these handoffs need the following with the upgrade: prerequisites and gate runners installed at the new paths, sudo rules naming the new Python and runner paths, and re-issued receipts wherever a receipt records an old path. Each installed runner must still match its protected source byte for byte, so runner sources that reference the old paths need the same change.
- The frozen S26 and S28 gate command digests are unchanged. If a runner's gate command includes a renamed path, its digest no longer matches and the handoff fails closed until Forge freezes the new value.
- Handoff evidence recorded before the upgrade echoes the old command digests and is rejected. Rerun S26 and S28 handoffs in a fresh detached root.
- New tests check that the frozen detached contract pins the current protocol file, and that the fixed command literals match the adapter's constants and the protocol.

No model trials were run for this release.

## 0.7.0 — user tests

- [User tests](../skills/usertest/SKILL.md) (`zagrosi-forge:zagrosi-usertest`) exercise a running project the way its users would. Personas attempt goal-based tasks through the product's interface, CLI, HTTP API or simulator, built from the tree under test, in scratch directories and signed-out browser profiles. Findings are reproduced as untrusted reports and triaged; when implementation is authorized, each confirmed in-scope bug gets a failing user-visible check before its fix. `report.md` and redacted evidence stay outside the repository and record task outcomes (`passed`, `friction`, `failed`, `blocked`), findings and limits.
- The packaged `forge-user-tester` agent runs each persona black-box from user-facing material only. In Claude Code it has no file-editing, nested-agent, skill or Claude in Chrome tools and starts without the project's `CLAUDE.md`; the shell and other browser and simulator tools remain, so its black-box and safety rules, including creating files only in its scratch and evidence directories, rest on instructions. Other hosts give a fresh subagent its instructions; without subagents the writer follows them itself and labels the report `self-run`.
- Forge routes user-test requests to the new skill. Implement runs one user test before its final review and verification when asked, or at `standard` and `deep` for runnable user-facing changes, and reports user-facing changes no user test exercised. An agent user test never counts as delivery `acceptance` or verification evidence.
- Doctor, Codex install verification and native trials expect six skills. Receipt history moved from Implement to the [verification reference](../skills/implement/references/verification.md#receipt-history).

Runtime changes are limited to the doctor's skill list and regenerated manifests. No model trials were run for this release.

## 0.6.2 — smaller plugin package

- The manifest-driven coding-trial suite (`--suite` in `coding_trials.py` and `trial_matrix.py`) is removed. It could not run: its native recipe required Codex CLI 0.154.0 while CI pins 0.172.0, and no qualified study existed. The case registry, controlled comparisons, session-break and native workflow trials are unchanged.
- Plugin installs no longer carry the evaluation harness. The package keeps the two tools `release-check` runs (`tools/sync_release.py`, `tools/update_runtime_manifest.py`) and the `eval-suite` inputs, and drops the rest of `tools/`, `examples/evals/coding/` and the session-break protocol. `tests/` still ships because detached implementation verifies its bytes. The package shrinks from 507 files (4.6 MB) to 352 (3.3 MB).

Runtime code is unchanged apart from regenerated manifests. No model trials were run for this release.

## 0.6.1 — faster CI and child exit detection

- Bounded commands notice a finished child as soon as its output pipes close. Forge joins the pipe readers in 10 ms slices instead of sleeping 10 ms between polls, which saves 6–9 ms per command for children running 0–200 ms on macOS. Cancellation, signal handlers and Ctrl-C still interrupt within 10 ms.
- The detached global lock accepts a test-only anchor, `ZAGROSI_TEST_DETACHED_LOCK_ANCHOR`: an absolute directory owned by the current user with no group or other access. Unset, it locks `/` as before; an unsafe value fails closed. The test suite gives each test its own anchor, so parallel workers and concurrent suites no longer contend on the machine-wide lock.
- CI runs the suite with pytest-xdist, splits macOS and Windows into duration-balanced shards and cancels superseded pull-request runs. Every test module now runs on Linux, macOS and Windows, where detached tests skip because Windows lacks POSIX `fcntl`. The coverage test fails when a module runs nowhere or twice on one platform. Every job has a timeout, and pytest dumps tracebacks for a test running past five minutes.
- sha256 repositories are exercised only by the team Git tests; the other team suites use sha1.

No model trials were run for this release.

## 0.6.0 — PR handoffs and delivery evidence

- [Section groups](section-groups.md) let a team reserve multiple sections of one plan, run a check in a clean checkout of a specific commit, and give another worktree the selection, Git identities and prior results.
- [Delivery tracking](delivery.md) records PR dependencies, tested commits, approvals, merge revisions and outcomes for each environment. A parent change shows which checks need repeating. A group verification report can supply the tested revision and command.
- A section can declare [acceptance journeys](../skills/plan/references/section-format.md#acceptance-journeys). Each names an actor, starting state, action, expected result and distinct check. Section recording requires current captured results for all declared journeys.
- [Build measurements](build-measurements.md) report check attempts, repeated commands and elapsed time. Explicit session and review observations add usage and review counts where available.
- [Planned source moves](../skills/implement/references/compatibility.md) bind the original file at baseline and its replacement at candidate verification. The same caller checks run on each side.
- Compact plans can declare [shared Markdown documents](../skills/plan/references/plan-format.md) elsewhere in the repository. Referenced content enters verification, and shared-plan preparation captures its committed version.

- [Named requirements](required-checks.md) show each required CI job and environment sign-off independently. [Artifact receipts](delivery-artifacts.md) identify local packages by bytes and published images by digest.
- The [runnable reviewer handoff](../examples/release-handoff/README.md) demonstrates Markdown summaries, importable receipts without command output, a modified ZIP and recovery after a parent PR changes.
- Forge's [engineering guidance](../skills/implement/references/engineering.md) now follows a caller through code changes, checks behavior before sharing implementations and pairs performance claims with workload evidence. A [worked example](../skills/implement/references/lookup-example.md) demonstrates a measured reduction in reads.
- When choosing a dependency, Forge checks the latest stable release and the version the project actually resolves. An older selection needs a specific compatibility reason. The latest-runtimes CI job exercises current stable Python and Node alongside the fixed compatibility jobs.
- Native plugin installation and upgrade checks run with Codex CLI 0.172.0 and Claude Code 2.1.332.

## 0.5.5 — foreground delegated agents when Claude Code offers the choice

- Wherever Claude Code's `Agent` offers `run_in_background`, Forge now runs every delegated agent (same-host review, check derivation or research) in the foreground: it passes `false` and uses the result in the same turn. Headless `claude -p` offers the choice and by default stops background agents still running 10 minutes after the last turn. In the partial Claude session-break run, three Forge `lean` sessions ended their turn while a background agent was still deriving characterization tests, and each agent was stopped.
- [Delegated agents](../skills/nicodeen/references/providers.md#delegated-agents) states the rule once; compatibility checks, Implement, Cleanup, state-first and research link to it. Where `Agent` offers no such parameter, the host still decides how agents run.
- Codex behavior is unchanged: the new wording applies only in Claude Code, and without delegation the writer still derives the checks.

Runtime code is unchanged apart from regenerated manifests. No model trials were run for this release.

## 0.5.4 — clean native Claude sessions

- Native workflow trials (`native_workflow_trials.py run` and `resume`) start Claude sessions without the launching Claude Code session's environment, as coding and session-break writers do since 0.5.3. Credentials, `CLAUDE_CONFIG_DIR`, client certificates and provider routing pass through, auto-memory is off, and each session's `session.json` lists the removed names. Codex sessions are unchanged.

Runtime code is unchanged apart from regenerated manifests. No model trials were run for this release.

## 0.5.3 — Claude session-break run

- Partial [Claude Code results](https://github.com/zagrosi-code/zagrosi-forge/blob/557c5be148189b659e6f146095a9328ed50e8728/examples/evals/session-break-results-2026-10-21-claude.md): two of four repetitions, `claude-opus-5-5` at max effort, no blind review. Forge `lean` reached no code before the break and left three of four attempts unfinished. `plain` agents kept the withheld decisions in notes they wrote on their own, so the probe could not separate them from `notes`.
- Claude writers no longer inherit the launching Claude Code session's environment. A trial started from inside Claude Code received that session's id, messaging socket, entrypoint and plugin data, plus the effort and model aliases from its settings, such as `ANTHROPIC_DEFAULT_OPUS_MODEL`. Credentials, `CLAUDE_CONFIG_DIR`, client certificates and provider routing (Bedrock, Vertex AI, Foundry, gateways) pass through, and telemetry lists the removed names.
- Claude auto-memory is off for every writer (`CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`). It is on by default and keyed by the workspace path, so a second session could read what the first one saved.
- Claude Forge arms may read their plugin tree (`--add-dir`). Under `--restricted`, Forge's skills could not open their own references with `Read` and fell back to shell commands.
- Session-break reports count each Claude session's observed input tokens from its log, subagents included. A session that times out reports no totals, so this is the only usage it leaves. Re-orientation tokens are now main-loop input only, because the log repeats each response's first output count.

Runtime code is unchanged apart from regenerated manifests.

## 0.5.2 — state-first arm for session-break trials

- `tools/session_break_trials.py` adds a fourth arm, `forge-state`: Forge `lean` in the opt-in state-first mode, loaded from its own frozen snapshot (`--state-plugin-root`, which defaults to `--plugin-root`). Its standing instruction names the mode; the other arms' prompts are unchanged.
- Reports count helper calls per attempt against N + 3 for N sections. With `forge-state` present, the decision rule adds `state_first`: H2 with `forge-state` in place of `forge-lean`, and H3, the state-first proposal's rollout bar against `forge-lean` and `notes`. H0–H2 still compare the first three arms, so the first run's decision reproduces unchanged.
- A state-first implement postflight now reports `sections_recorded_complete`, so trial and eval readers count a finished state-first plan as complete.
- State-first final receipts also cover `plan.md` and the brief, so changing the requirements after `implement-verify` makes the receipt stale. Status, notes and implementation state stay outside it.
- `--arms` still defaults to the first three arms. Under `--probe`, plugin snapshots may not hold `.git`, and every run rechecks them. A session without logged events leaves helper calls unknown.
- Second [Codex results](https://github.com/zagrosi-code/zagrosi-forge/blob/557c5be148189b659e6f146095a9328ed50e8728/examples/evals/session-break-results-2026-10-21.md): state-first `lean` used 0.57× the tokens of today's `lean` but accepted 4/8 against 5/8, lost one withheld decision and ran a median of 19.5 helper commands against a bar of 8, so it missed all four rollout criteria. The first three arms repeated H1 true and H2 false.

## 0.5.1 — session-break trials

- Run the [session-break protocol](../examples/evals/session-break-protocol.md) end to end with `tools/session_break_trials.py`: any arm through a forced break after section 2, a checkpoint with per-test, oracle and clause-probe results, and a fresh second session that cannot read the first session's files. Reports add re-orientation time, regressions against the checkpoint and blind review through the existing comparison packets.
- `--probe` removes the withheld decision clauses from each brief before the baseline is recorded and gives them in session 1 only. Tests confirm that violating each clause fails the unchanged oracle while a good control passes.
- Claude writers no longer save session transcripts (`--no-session-persistence`), so a later session cannot find an earlier one on disk.
- First [Codex results](https://github.com/zagrosi-code/zagrosi-forge/blob/557c5be148189b659e6f146095a9328ed50e8728/examples/evals/session-break-results-2026-10-20.md): both stateful arms kept a pre-break decision that plain agents lost in 4 of 4 attempts. Notes matched Forge `lean` (6/8 accepted each, plain 4/8) at a sixth of its tokens, which supports H1 but not H2.

Runtime code is unchanged apart from regenerated manifests.

## 0.5.0 — opt-in state-first lean

- `plan-setup --state-first` keeps a lean plan as `plan.md` (goal, acceptance and a section table), `status.json` (each section pending, active or done, with files, host and time) and append-only `notes.md`. Setup drafts `plan.md` from the brief and checks only structure; every failure names the field with an example.
- `implement-progress --stage done --notes ... [-- <check>]` finishes a section in one call. `implement-verify -- <full suite>` captures the final receipt and runs the structural postflight, which blocks only on the plan, section statuses and that receipt. `status` prints the goal, section states, latest notes, last verification and files changed since the last status write.
- A `risk:` tag, whole-word risk terms, public-interface phrases, REQ IDs in a row or configured team coordination give that section standard evidence: a review verdict, a captured check, and a red checkpoint or a baseline bound to the original source, which `done` reruns as the same explicit check.
- Section risk estimates match whole words and their forms outside compatibility metadata, so `author` and `metadata` no longer count as `auth` and `data`, while `authorized`, `OAuth`, `passwords` and `migrate` do.
- Plan readers, team preparation, eval discovery and trial tools accept the host-neutral `plan.md` after `codex-plan.md` and `claude-plan.md`; a `plan.md` counts as a standard plan only with Forge metadata, so scratch files change nothing.

Default workflows are unchanged; the mode is described in [state-first](../skills/implement/references/state-first.md). No model trials were run for this release.

## 0.4.6 — Claude-only trial arms and a session-break protocol

- Prepare native acceptance matrices for Claude alone. `native_workflow_trials.py prepare --host claude` installs the package with Claude's own installer into disposable settings inside the matrix, checks skill discovery, and never runs Codex or writes to its cache. Two-host matrices also install Claude natively, from a separate marketplace copy, and remove their Codex cache namespace if preparation fails.
- Give Forge and plain Claude writers the same subagent and task tools (`Agent`, `TaskCreate`, `TaskGet`, `TaskList`, `TaskUpdate`); `TodoWrite` is off by default in Claude Code 2.1.304. Accept `xhigh` and `max` effort for Claude, and reject efforts a host does not support before launch, since Claude ignores unknown values.
- Count Claude tokens across the whole session tree. `totals` now come from the result's per-model usage, which includes subagents; `top_level_totals` keep the previous figures. Telemetry also records `subagent_stats`, the registered tools and any `missing_tools`.
- Add a draft [session-break evaluation protocol](../examples/evals/session-break-protocol.md) and a [state-first `lean` proposal](proposals/state-first-lean.md). Default workflow behavior is unchanged.

Runtime code is unchanged apart from regenerated manifests. No model trials were run for this release.

## 0.4.5 — Codex home in capability inventory

- `capability-inventory` without `--config` reads `$CODEX_HOME/config.toml` when `CODEX_HOME` is set, as `install-codex`, `update-check` and `self-update` already do. All four share one default-path helper.

## 0.4.4 — Claude Code host parity

- `doctor` and `update-check` compare Claude Code installs of Forge that apply to the current project with the source release and name the fix: `claude plugin marketplace update zagrosi`, then `claude plugin update zagrosi-forge@zagrosi`. They honor `CLAUDE_CONFIG_DIR` and `CLAUDE_CODE_PLUGIN_CACHE_DIR`. Doctor reports this without findings, so preflight scores do not change.
- Detect the running host from `CLAUDECODE=1` (Claude Code) or `CODEX_THREAD_ID` (Codex); both or neither means `other`. Generated `team start` commands, and team sessions started or recovered without `--host`, record it.
- `capability-inventory` also summarizes user-level Claude Code plugins and MCP servers, showing names, transports and yes/no flags only.
- The native smoke test fails when Claude Code loads Forge from anywhere but the staged package (local marketplaces load in place) or its disposable settings. It also fails when a `claude plugin details` row's count does not match its names; Claude Code 2.1.304 has no structured inventory. It ignores `CLAUDE_CODE_PLUGIN_*` overrides that could reach real plugin settings. CI pins Claude Code 2.1.304, and package drift tests cover the Claude install.
- Tests ignore the developer's Claude Code install and host markers.

## 0.4.3 — plan gates that explain themselves

- Verification findings name the exact gap: a case without `Expected:` or `Command:`, an unread label such as `Expected failure now:`, or an inspection rationale that does not cover the whole section.
- Sections of a multi-section compact plan are checked as deltas: a verified section contract supplies tests, implementation and acceptance, owned files show ownership, and goal, dependency, risk and rollback coverage comes from the shared plan and index.
- Unrecognized index dependencies suggest the full section names; word-budget findings explain how Forge counts words.

## 0.4.2 — same-host independent review

- Add the read-only `forge-reviewer` agent. Claude Code runs same-host independent review in a fresh context that reads the repository itself, without a second CLI sign-in; other hosts with subagents use the same instructions.
- Implement and Cleanup ask a fresh-context subagent to review behavior changes, the diff and affected callers where the host supports one. `provider-review` remains for other providers: Codex or Gemini from Claude Code, Claude or Gemini from Codex.
- Package `agents/` for both hosts, require a new release when it changes, include it in trial provenance, and check that Claude Code discovers the agent in the native smoke test.

## 0.4.1 — Claude Code host fixes

- Deliver runtime fixes to Claude Code installs: Claude Code keeps a cached plugin until its manifest version changes, so pull-request validation now fails when `skills/` or `scripts/` change without a new release version.
- Resolve the helper path in every skill, including the router and cleanup. Where the host supports it, the router loads phases as skills, so Claude Code substitutes the plugin root.
- Pre-approve Forge's read-only status helpers (`team status`, `status`, `next-section`) in Claude Code, including the Windows `python` and `py -3` launchers. Commands that write files, run checks, contact models or push still ask first.
- Keep captures within host command limits: `implement-verify` defaults to 540 seconds, skills give host commands a longer timeout or background execution, and SIGTERM now stops the owned check process group.
- Keep each provider's own failure message in `provider-review` reports, and report sign-in failures as authentication with the native login command.

## 0.4.0 — collaboration across engineers

- Share task awareness and atomic path reservations across clones and worktrees through an opt-in Git board.
- Keep ownership, checkout identity and recovery generations separate from display names; preserve interrupted publications for exact retries.
- Check configured mutable workflows before activation, verification and recording. Share the same task lifecycle across every skill, depth and host.
- Support explicit handoff, scope expansion, offline status and durable delivery notes without another service or runtime dependency.
- Prepare committed shared contracts into private workspaces so engineers can implement independent sections without sharing mutable progress or verification receipts. Coordinate canonical plan readers, edits and version changes through the same board.
- Diagnose ignored discovery before setup publishes a board; retain existing participants' recovery operations and leave ignore rules unchanged.
- Preserve solo behavior and local verification evidence. Reservations coordinate participating clients; they do not lock external editors or prove semantic compatibility. Detached frozen execution uses external team checks.

See [team onboarding and recovery](collaboration.md). No native model sign-in is
required for the shared protocol; offline tests are separate from live host acceptance.

## 0.3.5 — stronger quality evidence and smoother delivery

- Continue authorized delivery across phases without repeating generic preference interviews.
- Explain provider failures with specific recovery; optionally check native CLI arguments through bounded help probes, without model or authentication calls. Inconclusive help remains unknown.
- Check public TypeScript types with a pinned development-only compiler before running the independent runtime oracle.
- Bind new native trial evidence to the complete declared package and native loading metadata; keep historical reports readable without relabeling their coverage.
- Exercise whole workflow sequences at lean, standard and deep; add a tenant-isolated retry bug-fix trial with an independent oracle.
- Separate cached and uncached input usage per accepted result. Split Windows compatibility groups while retaining their combined coverage.
- Give fresh coding trials a clean Git baseline for reliable change inspection, preserving parent repositories and historical trials.
- Keep original source promises in compact handoffs and check refactoring assumptions against them; characterize uncertain behavior before extending duplication.
- Protect Python caller contracts with independent error, iteration, signature and export checks; bind blind review checks to their source results and disclose required cleanup equally to every arm.

- Capture declared preservation checks against activated original source, then replay identical check bytes and arguments against the candidate before completion. Keep legacy plans and detached contracts compatible.
- Require an explicit preservation decision in new mutable plans; share one compact authoring guide and retain failed attempts, actionable recovery and honest authorship limits.
- Separate common code acceptance from Forge workflow completion. Add independently authored configuration, publication, streaming and event tasks with positive controls and deliberate regressions; retain all comparative outcomes.
- Reject malformed verification sources with structured errors and preserve saved receipts. Document editable evidence and explicit preservation-test selection.
- Ground reviews in concrete inputs, calls and failure paths; verify alleged defects and challenge uncertain behavior with isolated counterexamples. Share this guidance across both hosts and every depth.
- Strengthen future publication trials against lost existing permission bits, valid long-name failures and temporary-file leaks after real staging failures; retain correct alternative implementations and frozen historical results.

The plugin runtime remains Python standard-library only. Live Claude/Gemini and cross-host acceptance still require native sign-in; offline checks do not establish model access or general code-quality superiority.

## 0.3.4 — reliable continuation and clearer reviews

- Bind completed work to its target repository and preserve malformed saved evidence without overwriting it.
- Support directory ownership when recording progress and completion, including descendant changes.
- Continue directly to final checks when captured integration evidence is current.
- Keep recovery actions, blockers, provider availability and model identity visible in readable reports.
- Make multi-provider review easier to find and start in either host.
- Reuse completed analyses in portable validation and release isolated test runtimes after use.

## 0.3.3 — provider review validation

- Accept completed Codex review text only and reject unfinished review turns.
- Reject malformed provider model and tool metadata before accepting a review.

## 0.3.2 — project session validation

- Reject unreadable or non-object saved project sessions before creating requirements files.
- Report invalid session state consistently during setup and project checks.

## 0.3.1 — nested repository verification

- Capture verification in repositories containing submodules or embedded Git repositories.
- Bind nested source changes, staged submodule revisions and repository boundaries while preserving ignored-file and symlink handling.

## 0.3.0 — shared quality workflows

- One entry skill and a dedicated cleanup skill, shared by Codex and Claude Code.
- Full selected-depth planning admission, explicit verification outcomes, and fresh integration evidence; failed checks cannot establish completion.
- Ownership-aware parallel work, portable bundled checks, and actionable context-budget recovery.
- Optional selected-provider reviews through existing CLI authentication.
- Native skill discovery and upgrade checks, plus broader behavioral evaluation fixtures.

`pyproject.toml` is the version source. Run `python3 tools/sync_release.py` after
changing it; CI rejects mismatched Codex or Claude manifests. Changes intended
for distribution require a new version: a marketplace refresh alone may leave
an installed same-version cache unchanged.

`python3 tools/native_plugin_smoke.py --require --upgrade` exercises both
installed CLIs with disposable settings and no model calls. It checks native
discovery, installed files, references, doctor, a version change, and whether a
same-version content change leaves stale bytes. Local-source upgrade checks do
not establish hosted marketplace propagation or model-led skill quality.

## 0.2.0 — initial shared host package

Compact project, plan and implementation workflows; Claude Code native metadata;
portable package, recovery and installer checks. Earlier Codex builds used a
timestamp suffix. Historical trial reports remain unchanged; they do not prove
general speed or code-quality gains.
