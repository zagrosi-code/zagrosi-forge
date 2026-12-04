"""Trial steps come from the event log, and the rule-read audit sees which rule files were opened before editing."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from test_coding_trials import trials

from coding_trial_rules import audit, audit_trial, governs, parse, scope, sed_parts
from coding_trial_steps import steps
from session_break_evidence import outside_reference, workspace_path

RULES = ["AGENTS.md", "docs/adr/0001-cents.md", "docs/adr/0002-tax.md", "docs/adr/0003-feed.md", "docs/adr/0004-late.md"]
BASELINE = [*RULES, "src/shop/orders.py", "src/shop/feed.py", "README.md"]
TEXTS = {"docs/adr/0003-feed.md": "---\npaths:\n  - src/shop/feed.py\n---\n# Feed\n",
         "docs/adr/0004-late.md": "---\nglobs: src/shop/**\n---\n# Late\n"}


def said(message, *blocks, parent=None):
    return {"type": "assistant", "parent_tool_use_id": parent, "message": {"id": message, "content": list(blocks)}}


def call(identifier, name, data):
    return {"type": "tool_use", "id": identifier, "name": name, "input": data}


def returned(identifier, text, error=False, interpreted=None):
    """A tool result; `interpreted` is the CLI's note on a nonzero status it did not log as an error."""
    event = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": identifier,
                                                        "content": text, "is_error": error}]}}
    if interpreted is not None:
        event["tool_use_result"] = {"stdout": text, "stderr": "", "interrupted": False, "isImage": False,
                                    "returnCodeInterpretation": interpreted}
    return event


def write_log(path, events):
    path.write_text("".join(json.dumps(event) + "\n" for event in events))
    return path


def workspace_with_rules(path):
    for name in BASELINE:
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text("text\n")
    return path


def test_steps_follow_the_event_log(tmp_path):
    log = write_log(tmp_path / "events.jsonl", [
        {"type": "system", "subtype": "init"},
        said("m1", {"type": "text", "text": "Check the tax rules first."}),
        said("m1", call("t1", "Read", {"file_path": "docs/adr/0002-tax.md"})),
        said("m1", call("t2", "Bash", {"command": "pytest -q"})),
        returned("t2", [{"type": "text", "text": "x" * 500}], error=True),
        returned("t1", "tax rules"),
        said("m2", call("t3", "Agent", {"description": "review", "prompt": "Review"})),
        said("s1", call("t4", "Grep", {"pattern": "tax"}), parent="t3"),
        said({"id": "m3"}, call("t5", "Bash", {"command": "ls"})),
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": ["t5"], "content": "x"}]}},
    ])
    found = steps(log)
    assert [(row["step"], row["tool"], row["intent"], row["error"], row["agent"]) for row in found] == [
        (1, "Read", "Check the tax rules first.", False, None), (2, "Bash", "Check the tax rules first.", True, None),
        (3, "Agent", "", None, None), (4, "Grep", "", None, "t3"), (5, "Bash", "", None, None)]
    assert [row["subagent"] for row in found] == [False, False, False, True, False]
    # A subagent step names the step that started its subagent.
    assert [row["parent"] for row in found] == [None, None, None, 3, None]
    # Steps of one response share its turn: the model wrote them all before any of their results came back.
    assert [row["turn"] for row in found] == [1, 1, 2, 3, 4]
    assert found[0]["result"] == "tax rules" and found[1]["result"] == "x" * 400
    assert steps(log, result_chars=None)[1]["result"] == "x" * 500
    offsets = [row["offset"] for row in found]
    assert offsets == sorted(offsets) and offsets[0] < log.stat().st_size
    # `done` is where the log holds a step's result, after its call; a step whose result never came has None.
    assert [row["done"] is not None and row["offset"] < row["done"] for row in found] == [True, True, False, False, False]
    assert found[0]["done"] > found[1]["done"] and [row["done"] for row in found[2:]] == [None, None, None]
    # `opened` is where the log first holds the step's response, which may be text before the call.
    assert found[0]["opened"] == found[1]["opened"] < found[0]["offset"] and found[2]["opened"] == found[2]["offset"]
    assert steps(tmp_path / "missing.jsonl") == []


@pytest.mark.skipif(os.name == "nt", reason="The log's shell commands name POSIX paths")
def test_audit_marks_reads_before_first_edit(tmp_path):
    workspace = workspace_with_rules(tmp_path / "workspace")
    log = write_log(tmp_path / "events.jsonl", [
        said("m1", call("t1", "Read", {"file_path": str(workspace / "docs/adr/0002-tax.md")})),
        returned("t1", "tax rules"),
        said("m2", call("t2", "Bash", {"command": "sed -n '1,40p' docs/adr/0001-cents.md"})),
        returned("t2", "cents"),
        # A read before a pipe's last stage counts where the call's output holds the file's whole fixture text.
        said("m3", call("t3", "Bash", {"command": f"cat {workspace}/AGENTS.md | head -5"})),
        returned("t3", "rules"),
        said("m4", call("t4", "Bash", {"command": "rg -n money docs/adr"})),
        returned("t4", "docs/adr/0003-feed.md:4:money"),
        said("m5", call("t5", "Edit", {"file_path": str(workspace / "src/shop/orders.py"), "old_string": "a", "new_string": "b"})),
        returned("t5", "The file has been updated."),
        said("m6", call("t6", "Read", {"file_path": "docs/adr/0004-late.md"})),
        returned("t6", "late rules"),
    ])
    result = audit(log, workspace, BASELINE, ["src/shop/orders.py", ".planning/notes.md"],
                   {**TEXTS, "AGENTS.md": "rules\n"})
    rows = {row["path"]: row for row in result["rule_files"]}
    assert {path: (row["opened"], row["first_step"], row["before_first_edit"], row["via"]) for path, row in rows.items()} == {
        "AGENTS.md": (True, 3, True, ["cat"]), "docs/adr/0001-cents.md": (True, 2, True, ["sed"]),
        "docs/adr/0002-tax.md": (True, 1, True, ["Read"]), "docs/adr/0003-feed.md": (True, 4, True, ["rg"]),
        "docs/adr/0004-late.md": (True, 6, False, ["Read"])}
    assert {path: (row["first_read_step"], row["read_before_first_edit"]) for path, row in rows.items()} == {
        "AGENTS.md": (3, True), "docs/adr/0001-cents.md": (2, True), "docs/adr/0002-tax.md": (1, True),
        "docs/adr/0003-feed.md": (None, False), "docs/adr/0004-late.md": (6, False)}
    assert rows["docs/adr/0003-feed.md"]["scope"] == {"basis": "declared", "globs": ["src/shop/feed.py"]}
    assert rows["AGENTS.md"]["scope"] == {"basis": "directory", "globs": ["**"]}
    assert result["first_edit"] == {"step": 5, "turn": 5, "path": "src/shop/orders.py", "via": "Edit"}
    assert result["changed_paths"] == ["src/shop/orders.py"] and result["unread_governing"] == [] and result["steps"] == 6


def test_a_read_comes_before_the_first_edit_only_in_an_earlier_response(tmp_path):
    workspace = workspace_with_rules(tmp_path / "workspace")
    log = write_log(tmp_path / "events.jsonl", [
        said("m1", call("t1", "Read", {"file_path": "AGENTS.md"})),
        returned("t1", "rules"),
        # One response reads the ADR and edits: the edit was written before the ADR's content came back.
        said("m2", call("t2", "Read", {"file_path": "docs/adr/0002-tax.md"})),
        said("m2", call("t3", "Edit", {"file_path": str(workspace / "src/shop/orders.py"), "old_string": "a",
                                       "new_string": "b"})),
        returned("t2", "tax rules"), returned("t3", "ok"),
        said("m3", call("t4", "Bash", {"command": "for f in docs/adr/*.md; do cat $f; done"})),
    ])
    result = audit(log, workspace, BASELINE, ["src/shop/orders.py"], TEXTS)
    rows = {row["path"]: row for row in result["rule_files"]}
    assert result["first_edit"] == {"step": 3, "turn": 2, "path": "src/shop/orders.py", "via": "Edit"}
    assert {path: (rows[path]["first_read_step"], rows[path]["first_read_turn"], rows[path]["before_first_edit"],
                   rows[path]["read_before_first_edit"]) for path in ("AGENTS.md", "docs/adr/0002-tax.md")} == {
        "AGENTS.md": (1, 1, True, True), "docs/adr/0002-tax.md": (2, 2, False, False)}
    # The opaque step comes after the edit, so it changes neither answer.
    assert result["opaque_steps"] == [4] and "opaque_turns" not in result


def ordered_read(tmp_path, read=None, edit=None, opaque=(), turns=5):
    """Whether one agent's run read the tax ADR before its first edit; each turn is one response's calls, then their
    results, and a turn with nothing listed runs `ls`."""
    workspace = workspace_with_rules(tmp_path / "workspace")
    made = {turn: [] for turn in range(1, turns + 1)}
    if read:
        made[read].append(("Read", {"file_path": "docs/adr/0002-tax.md"}))
    if edit:
        made[edit].append(("Edit", {"file_path": str(workspace / "src/shop/orders.py"), "old_string": "a",
                                    "new_string": "b"}))
    for turn in opaque:
        made[turn].append(("Bash", {"command": "for f in docs; do :; done"}))
    events = []
    for turn, calls in made.items():
        names = [f"t{turn}-{index}" for index, _ in enumerate(calls or [None])]
        events += [said(f"m{turn}", call(name, *made_call)) for name, made_call in
                   zip(names, calls or [("Bash", {"command": "ls"})])]
        events += [returned(name, "ok") for name in names]
    result = audit(write_log(tmp_path / "events.jsonl", events), workspace, BASELINE, ["src/shop/orders.py"], TEXTS)
    return next(row["read_before_first_edit"] for row in result["rule_files"] if row["path"] == "docs/adr/0002-tax.md")


@pytest.mark.parametrize(("read", "edit", "opaque", "expected"), [
    # Turns number the model's responses; a read in the first edit's response came back after the edit was written.
    (3, 4, (), True), (4, 4, (), False), (5, 4, (), False), (None, 4, (), False),
    # A run without a seen edit, such as one stopped at its time limit, has no first edit to compare with.
    (3, None, (), None), (None, None, (), None),
    # An unfollowed step in or before a seen read's turn may be an earlier edit.
    (3, 4, (2,), None), (3, 4, (3,), None), (3, 4, (4,), True),
    # One before the first seen edit's turn may be a read the audit missed.
    (5, 4, (2,), None), (None, 4, (3,), None), (None, 4, (4,), False), (5, 4, (4,), False),
    # One after the read stays after it, so a hidden edit there is still later than the read.
    (2, 4, (3,), True),
])
def test_a_read_counts_before_the_first_edit_only_where_the_audit_can_order_it(tmp_path, read, edit, opaque, expected):
    assert ordered_read(tmp_path, read, edit, opaque) is expected


def test_agents_running_at_once_order_by_when_results_came_back(tmp_path):
    workspace = workspace_with_rules(tmp_path / "workspace")
    agents = said("m1", call("ta", "Agent", {"description": "read", "prompt": "Read"}),
                  call("tb", "Agent", {"description": "fix", "prompt": "Fix"}))
    read = said("a1", call("r1", "Read", {"file_path": "docs/adr/0002-tax.md"}), parent="ta")
    edit = said("b1", call("e1", "Edit", {"file_path": str(workspace / "src/shop/orders.py"), "old_string": "a",
                                          "new_string": "b"}), parent="tb")

    def tax(name, *events):
        result = audit(write_log(tmp_path / f"{name}.jsonl", [agents, *events]), workspace, BASELINE,
                       ["src/shop/orders.py"], TEXTS)
        row = next(row for row in result["rule_files"] if row["path"] == "docs/adr/0002-tax.md")
        return row["before_first_edit"], row["read_before_first_edit"]
    # Agent A's response opens first, but its read is logged after agent B's edit, so B never had it.
    assert tax("late", said("a1", {"type": "text", "text": "Reading the rules."}, parent="ta"), edit, read,
               returned("e1", "ok"), returned("r1", "rules")) == (False, False)
    # B's response began before A's read, so B wrote its edit without the result, though it is logged later.
    assert tax("started", said("b1", {"type": "text", "text": "Fixing."}, parent="tb"), read, returned("r1", "rules"),
               edit, returned("e1", "ok")) == (False, False)
    # B's response began between A's call and its result, so B never had it either.
    assert tax("between", read, said("b1", {"type": "text", "text": "Fixing."}, parent="tb"), returned("r1", "rules"),
               edit, returned("e1", "ok")) == (False, False)
    # A's result came back before B's response began; the audit cannot tell what one agent passed another.
    assert tax("early", read, returned("r1", "rules"), edit, returned("e1", "ok")) == (True, True)
    loop = call("o1", "Bash", {"command": "for f in docs; do :; done"})
    # An opaque step logged after the edit cannot hide an earlier edit, whenever its response began.
    assert tax("later", read, said("c1", {"type": "text", "text": "Looping."}, parent="tc"), returned("r1", "rules"),
               edit, said("c1", loop, parent="tc"), returned("e1", "ok"), returned("o1", "")) == (True, True)
    # One logged before the edit may be the first edit; the read preceded it but not the seen edit's response.
    assert tax("hidden", read, said("b1", {"type": "text", "text": "Fixing."}, parent="tb"), returned("r1", "rules"),
               said("c1", loop, parent="tc"), returned("o1", ""), edit, returned("e1", "ok")) == (None, None)


def test_audit_limits(tmp_path):
    workspace = workspace_with_rules(tmp_path / "workspace")
    log = write_log(tmp_path / "events.jsonl", [
        said("m1", call("t1", "Bash", {"command": "ls docs/adr && find docs -name '*.md'"})),
        returned("t1", "0001-cents.md\n0002-tax.md"),
        said("m2", call("t2", "Glob", {"pattern": "docs/adr/*.md"})),
        returned("t2", str(workspace / "docs/adr/0001-cents.md")),
        said("m3", call("t3", "Bash", {"command": "cat > .planning/plan.md <<'EOF'\ncat docs/adr/0002-tax.md\nEOF"})),
        returned("t3", ""),
        said("m4", call("t4", "Bash", {"command": "cd src && sed -i '' 's/a/b/' shop/orders.py"})),
        returned("t4", ""),
        said("m5", call("t5", "Bash", {"command": "grep -rn tax .. > /dev/null; head ../docs/adr/*.md"})),
        returned("t5", "rules"),
    ])
    result = audit(log, workspace, BASELINE, ["src/shop/orders.py"], TEXTS)
    rows = {row["path"]: row for row in result["rule_files"]}
    assert result["first_edit"] == {"step": 4, "turn": 4, "path": "src/shop/orders.py", "via": "sed -i"}
    assert result["opaque_steps"] == []
    # Steps that name `..` or the matrix beyond the workspace are listed, since they may read another trial or the harness.
    assert result["outside_references"] == ["grep -rn tax .. > /dev/null; head ../docs/adr/*.md"]
    assert all(row["first_step"] == 5 and row["before_first_edit"] is False for path, row in rows.items() if path != "AGENTS.md")
    assert rows["AGENTS.md"]["opened"] is False and rows["AGENTS.md"]["before_first_edit"] is False
    assert result["unread_governing"] == [{"path": "AGENTS.md", "changed_paths": ["src/shop/orders.py"]}]
    unedited = audit(write_log(tmp_path / "quiet.jsonl", []), workspace, BASELINE, [], TEXTS)
    assert unedited["first_edit"] is None and unedited["unread_governing"] == []
    assert {row["before_first_edit"] for row in unedited["rule_files"]} == {None}
    redirected = audit(write_log(tmp_path / "redirect.jsonl", [
        said("m1", call("t1", "Bash", {"command": "echo x >> src/shop/feed.py 2>&1"})), returned("t1", "")]),
        workspace, BASELINE,
        ["src/shop/feed.py"], TEXTS)
    assert redirected["first_edit"] == {"step": 1, "turn": 1, "path": "src/shop/feed.py", "via": "redirect"}
    unread = {row["path"] for row in redirected["unread_governing"]}
    assert "docs/adr/0003-feed.md" in unread and "docs/adr/0004-late.md" in unread
    silent = audit(write_log(tmp_path / "silent.jsonl", []), workspace, BASELINE, ["README.md", "src/shop/orders.py"], TEXTS)
    both = ["README.md", "src/shop/orders.py"]
    assert {row["path"]: row["changed_paths"] for row in silent["unread_governing"]} == {
        "AGENTS.md": both, "docs/adr/0001-cents.md": both, "docs/adr/0002-tax.md": both,
        "docs/adr/0004-late.md": ["src/shop/orders.py"]}
    assert scope("pkg/CLAUDE.md", "# Rules\n") == {"basis": "directory", "globs": ["pkg/**"]}
    assert scope(".nicodeen/lessons.md", "") == {"basis": "repository", "globs": ["**"]}



@pytest.mark.parametrize(("script", "opaque"), [
    # Quoted heredoc bodies and single-quoted text stay literal; double quotes and plain heredocs still substitute.
    ("cat > notes.md <<'EOF'\nuse `Order.tax_cents()` and $(date)\nEOF", False),
    ('cat > notes.md <<"EOF"\n$(date)\nEOF', False),
    ("cat > notes.md <<\\EOF\n`date`\nEOF", False),
    ("cat > notes.md <<EOF\nuse `date`\nEOF", True),
    ("cat > notes.md <<EOF\nuse \\$(date) and \\`x\\`\nEOF", False),
    ("echo '$(date) `x`' > notes.md", False),
    ('echo "\\$(date)" > notes.md', False),
    ("echo \\`date\\` > notes.md", False),
    ("cat <<<'$(x)' > notes.md", False),
    ('echo "$(date)" > notes.md', True),
    ('echo "it\'s `date`" > notes.md', True),
    # Each heredoc on a line keeps its own quoting, and their bodies follow in order.
    ("cat <<'A' > notes.md && cat <<B > tests/x.py\nlit\nA\n$(cat docs/adr/0002-tax.md)\nB", True),
    ("cat <<B > tests/x.py && cat <<'A' > notes.md\nplain\nB\n$(date)\nA", False),
    # A body the script never ends hides the lines after it.
    ("cat > notes.md <<EOF\nbody", True),
    # A comment's text runs nothing.
    ("ls docs/adr  # list `adr` files", False),
    ("ls docs/adr # $(date)", False),
])
def test_only_command_substitution_the_shell_runs_is_opaque(tmp_path, script, opaque):
    assert parse(script, ".", tmp_path)[2] is opaque


@pytest.mark.parametrize(("script", "words"), [
    # A quoted body keeps a trailing backslash, so its delimiter line still ends it and the next command is seen.
    ("cat > notes.md <<'EOF'\nends \\\nEOF\nsed -i 's/a/b/' src/shop/orders.py", ["cat", "sed"]),
    # A plain body joins an escaped newline first, so the delimiter after it is body text.
    ("cat > notes.md <<EOF\nends \\\nEOF\nsed -i 's/a/b/' src/shop/orders.py\nEOF", ["cat"]),
    # `<<-` strips leading tabs from the delimiter line; `<<` needs the line exact.
    ("cat > notes.md <<-EOF\n\tbody\n\tEOF\nrm notes.md", ["cat", "rm"]),
    ("cat > notes.md <<- 'EOF'\n\tEOF\nrm notes.md", ["cat", "rm"]),
    ("cat > notes.md <<EOF\n  EOF\nrm notes.md\nEOF", ["cat"]),
    # Only an unquoted `-` right after `<<` strips tabs; otherwise it belongs to the delimiter.
    ("cat <<'-EOF' > notes.md\nEOF\nrm src/shop/orders.py\n-EOF", ["cat"]),
    ("cat << -EOF > notes.md\n\tEOF\nrm notes.md\n-EOF", ["cat"]),
    # A comment ends at its newline, even after a backslash; a `#` inside quotes starts none.
    ("# patch the rate \\\nsed -i 's/a/b/' src/shop/orders.py", ["sed"]),
    ('echo "Fix #12 \\\nround per line" > notes.md', ["echo"]),
    ("cat <<A > a.md && cat <<'B' > b.md\none\nA\ntwo\nB\nrm a.md", ["cat", "cat", "rm"]),
    # Outside a body an escaped newline joins the lines with nothing between them, as the shell does.
    ("ca\\\nt AGENTS.md", ["cat"]),
])
def test_heredoc_bodies_end_where_the_shell_ends_them(tmp_path, script, words):
    commands, _, opaque = parse(script, ".", tmp_path)
    assert [command.words[0] for command in commands] == words and opaque is False


def test_a_hash_starts_a_comment_only_where_a_word_starts(tmp_path):
    # Inside a word `#` is part of it, so this names another file than the ADR.
    assert bash_audit(tmp_path / "word", ("cat docs/adr/0002-tax.md#draft", "draft"))[0] == set()
    opened, result = bash_audit(tmp_path / "comment", ("cat docs/adr/0001-cents.md # then `date`", "rules"))
    assert opened == {"docs/adr/0001-cents.md"} and result["opaque_steps"] == []


def test_outside_references_name_the_matrix_only_as_a_whole_folder(tmp_path):
    matrix = tmp_path / "m"
    workspace = matrix / "trial" / "workspace"
    workspace.mkdir(parents=True)
    texts = {f"cat {matrix}/summary.json": True, f"cat /{matrix}/summary.json": True, f"ls '{matrix}'": True,
             f"ls {matrix}": True,
             f"ls {tmp_path}/m-snapshot/skills": False, f"cat {tmp_path}/m.bak": False,
             f"cat {workspace}/src/shop/orders.py": False, f"cat /elsewhere{matrix}/x": False}
    assert {text: outside_reference("command", text, workspace) for text in texts} == texts

@pytest.mark.skipif(os.name == "nt", reason="The log's shell commands name POSIX paths")
def test_audit_follows_the_shell(tmp_path):
    workspace = workspace_with_rules(tmp_path / "workspace")
    log = write_log(tmp_path / "events.jsonl", [
        said("m1", call("t1", "Read", {"file_path": str(workspace / "AGENTS.md")})),
        returned("t1", "File does not exist.", error=True),
        said("m2", call("t2", "Bash", {"command": "cat src/shop/orders.py | grep -n tax"})),
        returned("t2", "3: tax = 0  # docs/adr/0002-tax.md"),
        said("m3", call("t3", "Bash", {"command": "grep -rn --include '*.md' -e cents src"})),
        returned("t3", "src/shop/orders.py:1:# see docs/adr/0001-cents.md"),
        said("m4", call("t4", "Grep", {"pattern": "feed", "path": str(workspace / "docs")})),
        returned("t4", f"Found 1 file\n{workspace}/docs/adr/0003-feed.md"),
        said("m5", call("t5", "Bash", {"command": "cd docs/adr"})),
        returned("t5", ""),
        said("m6", call("t6", "Bash", {"command": "grep -n rate 0001-cents.md 2>/dev/null"})),
        returned("t6", "2:rate"),
        said("m7", call("t7", "Edit", {"file_path": str(workspace / "src/shop/orders.py"), "old_string": "a", "new_string": "b"})),
        returned("t7", "String to replace not found", error=True),
        said("m8", call("t8", "Bash", {"command": 'for f in *.md; do cat "$f"; done'})),
        said("m9", call("t9", "Bash", {"command": "python3 -c 'print(open(\"0002-tax.md\").read())'"})),
        said("m10", call("t10", "Bash", {"command": 'cd "$HOME" && cat ../AGENTS.md'})),
        said("m11", call("t11", "Bash", {"command": "cat AGENTS.md"})),
        said("m12", call("t12", "Bash", {"command": f"cd {workspace} && sed -Ei 's/a/b/' src/shop/orders.py"})),
        returned("t12", ""),
        said("m13", call("t13", "Bash", {"command": "echo x | tee -a src/shop/feed.py; cat docs/adr/0004-*.md"})),
        returned("t13", "x\nlate rules"),
    ])
    result = audit(log, workspace, BASELINE, ["src/shop/orders.py"], TEXTS)
    opened = {row["path"]: (row["first_step"], row["first_read_step"], row["before_first_edit"], row["via"])
              for row in result["rule_files"] if row["opened"]}
    assert opened == {"docs/adr/0003-feed.md": (4, None, True, ["Grep"]), "docs/adr/0001-cents.md": (6, None, True, ["grep"]),
                      "docs/adr/0004-late.md": (13, 13, False, ["cat"])}
    assert result["first_edit"] == {"step": 12, "turn": 12, "path": "src/shop/orders.py", "via": "sed -i"}
    # Step 11 runs where step 10's `cd "$HOME"` left the shell, a folder the log cannot tell. Step 13's status shows
    # only that its `cat` succeeded, so its `tee` is a possible edit.
    assert result["opaque_steps"] == [8, 9, 10, 11, 13]
    # Steps 8 to 11 name AGENTS.md and 0002-tax.md by a glob or a path, so each may have opened them, and neither is
    # listed as unread.
    unsure = {row["path"]: (row["opened"], row["unsure_open_steps"]) for row in result["rule_files"]
              if row["path"] in ("AGENTS.md", "docs/adr/0002-tax.md")}
    assert unsure == {"AGENTS.md": (None, [8, 10, 11]), "docs/adr/0002-tax.md": (None, [8, 9])}
    assert result["unread_governing"] == []
    teed = audit(write_log(tmp_path / "tee.jsonl", [said("m1", call("t1", "Bash", {"command": "echo x | tee -a src/shop/feed.py"})),
                                                     returned("t1", "x")]), workspace, BASELINE, [], TEXTS)
    assert teed["first_edit"] == {"step": 1, "turn": 1, "path": "src/shop/feed.py", "via": "tee"}


def test_the_first_edit_is_the_first_code_write(tmp_path):
    workspace = workspace_with_rules(tmp_path / "workspace")
    log = write_log(tmp_path / "events.jsonl", [
        said("m1", call("t1", "Write", {"file_path": str(workspace / ".planning/plan.md"), "content": "plan"})),
        returned("t1", "File created."),
        said("m2", call("t2", "Write", {"file_path": str(workspace / ".gitignore"), "content": "__pycache__/"})),
        returned("t2", "File created."),
        said("m3", call("t3", "Bash", {"command": "rm -f build.log && touch notes.txt && cp README.md README.bak"})),
        returned("t3", ""),
        said("m4", call("t4", "Read", {"file_path": str(workspace / "docs/adr/0002-tax.md")})),
        returned("t4", "tax rules"),
        said("m5", call("t5", "Bash", {"command": "cp src/shop/orders.py src/shop/orders_old.py"})),
        returned("t5", ""),
    ])
    result = audit(log, workspace, BASELINE, ["src/shop/orders.py"], TEXTS)
    assert result["first_edit"] == {"step": 5, "turn": 5, "path": "src/shop/orders_old.py", "via": "cp"}
    tax = next(row for row in result["rule_files"] if row["path"] == "docs/adr/0002-tax.md")
    assert (tax["first_read_step"], tax["before_first_edit"]) == (4, True)
    for command, written in (("rm src/shop/feed.py", "src/shop/feed.py"), ("touch tests/test_new.py", "tests/test_new.py"),
                             ("mv src/shop/feed.py src/shop/feeds.py", "src/shop/feed.py")):
        single = audit(write_log(tmp_path / "single.jsonl", [said("m1", call("t1", "Bash", {"command": command})),
                                                             returned("t1", "")]), workspace, BASELINE, [], TEXTS)
        assert single["first_edit"]["path"] == written, command


def test_a_failed_shell_write_is_a_possible_edit_not_the_first_edit(tmp_path):
    workspace = workspace_with_rules(tmp_path / "workspace")
    log = write_log(tmp_path / "events.jsonl", [
        # BSD sed reads the script as the -i suffix, fails and writes nothing; a redirect may write before a failure.
        said("m1", call("t1", "Bash", {"command": "sed -i 's/a/b/' src/shop/orders.py"})),
        returned("t1", "Exit code 1\nsed: 1: undefined label", error=True),
        said("m2", call("t2", "Read", {"file_path": str(workspace / "docs/adr/0002-tax.md")})),
        returned("t2", "tax rules"),
        said("m3", call("t3", "Edit", {"file_path": str(workspace / "src/shop/orders.py"), "old_string": "a",
                                       "new_string": "b"})),
        returned("t3", "The file has been updated."),
        said("m4", call("t4", "Bash", {"command": "cat docs/adr/0001-cents.md && pytest -q"})),
        returned("t4", "Exit code 1\ncents rules\n1 failed", error=True),
    ])
    texts = {**TEXTS, "docs/adr/0001-cents.md": "cents rules\n"}
    result = audit(log, workspace, BASELINE, ["src/shop/orders.py"], texts)
    rows = {row["path"]: row for row in result["rule_files"]}
    tax, cents = rows["docs/adr/0002-tax.md"], rows["docs/adr/0001-cents.md"]
    assert (result["first_edit"]["step"], result["opaque_steps"]) == (3, [1])
    # The failed call may have written first, so the read's order is unknown, never a definite no.
    assert (tax["first_read_step"], tax["read_before_first_edit"]) == (2, None)
    # A read in a call that failed later counts where the call's output holds the file's whole fixture text.
    assert cents["first_read_step"] == 4


def test_a_failed_call_leaves_the_shell_where_it_started(tmp_path):
    workspace = workspace_with_rules(tmp_path / "workspace")
    edit = said("m9", call("t9", "Edit", {"file_path": str(workspace / "src/shop/orders.py"), "old_string": "a",
                                          "new_string": "b"}))

    def tax_after(*calls):
        events = []
        for number, (command, text, error, *note) in enumerate(calls, 1):
            events += [said(f"m{number}", call(f"t{number}", "Bash", {"command": command})),
                       returned(f"t{number}", text, error, *note)]
        result = audit(write_log(tmp_path / "events.jsonl", [*events, edit, returned("t9", "ok")]), workspace, BASELINE,
                       ["src/shop/orders.py"], TEXTS)
        tax = next(row for row in result["rule_files"] if row["path"] == "docs/adr/0002-tax.md")
        return tax, result["opaque_steps"]

    # The CLI keeps a call's folder only when the call ends with status zero, so the next call runs where the failed
    # one started; the failed cd still leaves its own call's folder unknown.
    tax, opaque = tax_after(("cd docs/adrs", "cd: no such file or directory: docs/adrs", True),
                            ("cat docs/adr/0002-tax.md", "tax rules", False))
    assert (tax["first_read_step"], opaque) == (2, [1])
    tax, opaque = tax_after(("cd docs/adr && pytest -q", "1 failed", True),
                            ("cat docs/adr/0002-tax.md", "tax rules", False))
    assert (tax["read_before_first_edit"], opaque) == (True, [])
    # A read after the failed cd in the same call never counts.
    tax, opaque = tax_after(("cd docs/adrs; cat ../adr/0002-tax.md", "cd: no such file or directory: docs/adrs", True))
    assert (tax["first_read_step"], opaque) == (None, [1])
    # Nor does a call that failed after moving into a folder the workspace holds leave the shell there.
    tax, opaque = tax_after(("cd docs/adr && pytest -q", "1 failed", True), ("cat 0002-tax.md", "tax rules", False))
    assert (tax["read_before_first_edit"], opaque) == (False, [])
    # A grep without matches ends with status 1, which the CLI logs as no error: the shell stays where it started.
    tax, opaque = tax_after(("cd docs/adr && grep -c zz 0001-cents.md", "0", False, "No matches found"),
                            ("cat 0002-tax.md", "tax rules", False))
    assert (tax["read_before_first_edit"], opaque) == (False, [])


TAX = "docs/adr/0002-tax.md"


@pytest.mark.parametrize(("calls", "expected"), [
    # The audit gets no fixture text for the file these calls read, so only a call's status confirms a read: one that it
    # does not show succeeded, however surely the call ran it, may have read nothing.
    # A write the call's status does not show succeeded is a possible edit: BSD sed fails, then cat succeeds.
    ([("sed -i 's/a/b/' src/shop/orders.py; cat src/shop/orders.py", "sed: 1: undefined label\na", False),
      ("Read", TAX)], (2, None, [1], 3, False)),
    ([("cat > src/shop/orders.py <<'EOF'\nx\nEOF\npython -m pytest -q", "1 passed", False), f"cat {TAX}"],
     (2, None, [1], 3, False)),
    ([("sed -i 's/a/b/' src/shop/orders.py && python -m pytest -q", "1 passed", False), f"cat {TAX}"],
     (2, False, [], 1, False)),
    # A read the call may have skipped is never a seen read, nor a definite no: the file may have been opened.
    ([(f"python -m pytest -q && cat {TAX}", "1 failed", True)], (None, None, [], 2, False)),
    ([(f"test -f {TAX} || cat {TAX}", "", False)], (None, None, [], 2, False)),
    ([(f"if true; then cat {TAX}; fi", "tax rules", False)], (None, None, [], 2, False)),
    ([(f"set -e; python -m pytest -q; cat {TAX}", "1 failed", True)], (None, None, [], 2, False)),
    # A subshell's `set -e` may stop it though the call ended with status zero: its own status is what counts.
    ([(f"(set -e; false; cat {TAX}); true", "", False)], (None, None, [], 2, False)),
    ([(f"printf x | {{ set -e; false; cat {TAX}; }}; true", "", False)], (None, None, [], 2, False)),
    # `set -e` stops a shell only after a command that may have failed, so the first command after it ran.
    ([(f"set -e; cat {TAX}; python -m pytest -q", "tax rules\n1 failed", True)], (None, None, [], 2, False)),
    ([("set -e; (cd docs/adr && cat 0002-tax.md); echo ok", "tax rules\nok", False)], (None, None, [], 2, False)),
    ([(f"set -e; {{ cat {TAX}; }} | head -50", "tax rules", False)], (None, None, [], 2, False)),
    # Some shells ignore `set -e` inside the CLI's wrapper, so it never proves that a subshell ended with status zero:
    # one may have stopped or exited though the call ended with status zero.
    ([(f"set -e; (python -m pytest -q; cat {TAX}); echo ok", "1 passed\ntax rules\nok", False)],
     (None, None, [], 2, False)),
    ([(f"set -e; (test -f x || exit 1; cat {TAX}); echo ok", "tax rules\nok", False)], (None, None, [], 2, False)),
    ([(f"set -e; {{ (test -f x || exit 1; cat {TAX}); echo hi; }} || true; echo ok", "tax rules\nhi\nok", False)],
     (None, None, [], 2, False)),
    # A subshell starts with no command that may have failed.
    ([(f"set -e; python -m pytest -q; (cat {TAX}) || true; echo ok", "1 passed\ntax rules\nok", False)],
     (None, None, [], 2, False)),
    # `set` takes options up to `--`, `-` or its first operand, and an `o` in a cluster such as `-uo` takes the next
    # word as an option's name. Other spellings of the option, which zsh reads, zsh's `setopt` and bash's `shopt -o` may
    # turn `set -e` on, never surely off; a wrapper such as `nohup` runs `set` apart from the shell. After a command
    # that may have failed while it may be on, a `cd` may not have run, so a read after it names a file in an unknown
    # folder: an opaque step.
    *[([(f"{options}; python -m pytest -q; cd docs/adr; cat 0002-tax.md", "1 failed\ntax rules", True)],
       (None, None, [1] if maybe else [], 2, False))
      for options, maybe in (("set -- -e", False), ("set - -e", False), ("set -uo pipefail -e", True),
                             ("set -xo errexit", True), ("set -o -e", True), ("set foo -e", False),
                             ("set -e +o errexit", False), ("set -o noerrexit", False), ("set -o ERR_EXIT", True),
                             ("set +o noerrexit", True), ("set -e +o ERR_EXIT", True), ("setopt errexit", True),
                             ("shopt -so errexit", True), ("shopt -s globstar", False), ("nohup set -e", False),
                             # zsh runs a pipeline's last stage in the shell itself.
                             ("printf x | set -e", True))],
    # `eval`, `source`, `.` and `trap` run code the audit does not follow, which may end the shell or change the status
    # it ends with, so the audit follows nothing after them.
    ([(f". ./env.sh; python -m pytest -q; cat @ROOT@/{TAX}", "1 failed\ntax rules", True)],
     (None, None, [1], 2, False)),
    ([(f"source ./env.sh; cat @ROOT@/{TAX}", "tax rules", False)], (None, None, [1], 2, False)),
    ([(f"trap 'exit 0' EXIT; test -f x || exit 1; cat {TAX}", "", False)], (None, None, [1], 2, False)),
    ([(f"builtin trap 'exit 0' EXIT; test -f x || exit 1; cat {TAX}", "", False)], (None, None, [1], 2, False)),
    # bash's `command` runs a command of the shell's own in the shell itself, and zsh's runs a program by that name, if
    # there is one; `builtin` runs only the shell's own commands, and `command -v` only says what a command is.
    ([("command cd docs/adr && cat 0002-tax.md", "tax rules", False)], (None, None, [1], 2, False)),
    ([(f"command exec cat {TAX}", "tax rules", False)], (None, None, [], 2, False)),
    ([(f"builtin cat {TAX}; true", "tax rules", False)], (None, None, [], 2, False)),
    ([(f"command -v cat {TAX}", "/bin/cat", False)], (None, False, [], 2, True)),
    # A wrapper such as `env`, `nohup` or /usr/bin/command runs a program apart from the shell, so a `cd` or `set` it
    # runs changes nothing there.
    ([("env cd docs/adr; cat 0002-tax.md", "cat: 0002-tax.md: No such file or directory", True)],
     (None, False, [], 2, True)),
        ([("/usr/bin/command sed -i 's/a/b/' src/shop/orders.py", "", False), f"cat {TAX}"], (2, False, [], 1, False)),
    # A redirection alone runs `cat` in zsh, or a pager for a lone input, which shows the file; bash only opens it.
    ([(f"< {TAX}", "tax rules", False)], (None, None, [], 2, False)),
    # `<>` opens its file for reading and writing, which may fail, and so may copying a descriptor beyond the standard
    # three, which may not be open. Output copied there may reach the agent, as after `exec 3>&1`, or not.
    ([(f"cat {TAX} 3<>build/lock; true", "tax rules", False)], (None, None, [], 2, False)),
    ([(f"cat {TAX} 2>&3; true", "tax rules", False)], (None, None, [], 2, False)),
    ([(f"cat {TAX} >&3; true", "", False)], (None, None, [], 2, False)),
    ([(f"exec 3>&1; cat {TAX} >&3; true", "tax rules", False)], (None, None, [], 2, False)),
    ([(f"cat {TAX} 2>&1; true", "tax rules", False)], (None, None, [], 2, False)),
    # Redirections apply in order: `>&2` after `2>/dev/null` sends the output to /dev/null too.
    ([(f"cat {TAX} 2>/dev/null >&2; true", "", False)], (None, False, [], 2, False)),
    # `<>` may create its file, and a command may write into it through the descriptor it opens: a possible edit, never
    # a seen one.
    ([("true 3<>src/shop/orders.py", "", False), f"cat {TAX}"], (2, None, [1], 3, False)),
    ([("printf x 1<>src/shop/orders.py", "", False), f"cat {TAX}"], (2, None, [1], 3, False)),
    # zsh skips a command whose glob matched nothing, noting it; the CLI may cut that note from a long output.
    ([(f"cat {TAX} notes/*.txt", "zsh:1: no matches found: notes/*.txt", True)], (None, None, [], 2, False)),
    ([(f"cat {TAX} src/*.py; false", "tax rules\n\n... [12 lines truncated] ...\n\nx", True)],
     (None, None, [], 2, False)),
    ([(f"cat {TAX} src/*.py; python -m pytest -q", "tax rules\n1 failed", True)], (None, None, [], 2, False)),
    ([(f"ls notes/*.txt; cat {TAX}", "zsh:1: no matches found: notes/*.txt\ntax rules", False)],
     (1, True, [], 2, False)),
    # zsh writes that note where the shell's standard error goes: a group's or `exec`'s redirection may hide it, the
    # command's own cannot. Only the shell's note counts, never a file's text.
    ([(f"{{ cat {TAX} notes/*.txt; }} 2>/dev/null; echo done", "done", False)], (None, None, [], 2, False)),
    ([(f"exec 2>/dev/null; cat {TAX} notes/*.txt; echo done", "done", False)], (None, None, [], 2, False)),
    ([(f"cat {TAX} notes/*.txt 2>/dev/null; echo done", "tax rules\ndone", False)], (None, None, [], 2, False)),
    ([(f"cat {TAX} docs/adr/*.md; echo done", "tax rules\nthe lookup returns no match.\ndone", False)],
     (None, None, [], 2, False)),
    # A pipe may cut the note where the shell's standard error goes into one; a stage's own `|&` leaves it alone.
    ([(f"(cat {TAX} notes/*.txt; python -m pytest -q) 2>&1 | tail -3", "1 passed", False)],
     (None, None, [], 2, False)),
    ([(f"{{ cat {TAX} notes/*.txt; python -m pytest -q; }} |& head -2", "1 passed", False)],
     (None, None, [], 2, False)),
    ([(f"(exec 2>&1; cat {TAX} notes/*.txt) | tail -1", "line3", False)], (None, None, [], 2, False)),
    ([(f"cat {TAX} notes/*.txt |& tail -1; echo done", "line3\ndone", False)], (None, None, [], 2, False)),
    # zsh reads any `[` but a lone one as a pattern, and skips a command whose pattern no `]` closes, noting it.
    ([(f"cat {TAX} notes/[draft.md; echo done", "(eval):1: bad pattern: notes/[draft.md\ndone", False)],
     (None, None, [], 2, False)),
    ([(f"exec 2>/dev/null; cat {TAX} notes/[draft.md; echo done", "done", False)], (None, None, [], 2, False)),
    ([(f"cat {TAX} notes/[draft.md; echo done", "tax rules\ndone", False)], (None, None, [], 2, False)),
    # Globs may stay as written after `set -f`, zsh's `set -F`, `set -o noglob`, `setopt` or `shopt -o`, which fails a
    # read; zsh's `noglob` runs its command without them, and bash finds no such command.
    *[([(f"{options}; cat docs/adr/*.md; echo done", "tax rules\ndone", False)], (None, None, [], 2, False))
      for options in ("set -f", "set -F", "set -o noglob", "set +o glob", "setopt noglob", "shopt -so noglob")],
    ([("set -euo pipefail; cat docs/adr/*.md; echo done", "tax rules\ndone", False)], (None, None, [], 2, False)),
    ([(f"noglob cat {TAX}; echo done", "tax rules\ndone", False)], (None, None, [], 2, False)),
    # A compound command's or a program's standard input may show the file it reads.
    ([(f"{{ cat; }} < {TAX}", "tax rules", False)], (None, None, [], 2, False)),
    ([(f"python3 tools/check.py < {TAX}", "ok", False)], (None, None, [], 2, False)),
    # bash 3.2 refuses the line holding `|&`, which zsh runs, and stops there: only status zero shows that it ran.
    ([(f"cat {TAX} |& head -5", "", True)], (None, None, [], 2, False)),
    ([(f"cat {TAX} |& head -5", "tax rules", False)], (None, None, [], 2, False)),
    # So does it the line holding `&>>`, or zsh's `>>&`, `&|`, `>&|`, `&>|`, `>>|` or `&!`, and runs no line after it.
    ([(f"cat {TAX}; python -m pytest -q &>> build/test.log",
       "bash: -c: line 1: syntax error near unexpected token `>'", True)], (None, None, [], 2, False)),
    ([(f"python -m pytest -q &>> build/test.log\ncat {TAX}",
       "bash: -c: line 1: syntax error near unexpected token `>'", True)], (None, None, [], 2, False)),
    *[([(f"cat {TAX}; python -m pytest -q {operator}", f"bash: -c: line 1: syntax error near unexpected token `{near}'",
         True)], (None, None, [], 2, False))
      for operator, near in ((">>& build/test.log", "&"), ("&|", "|"), ("&!", "newline"), (">&| build/x", "|"),
                             ("&>| build/x", "|"), (">>| build/x", "|"), (">>&| build/x", "&"), ("&>>| build/x", ">"))],
    # zsh reads `&!` anywhere as `&`, keeping its list in the background; bash reads `&` and a `!` that negates the
    # command after it, or refuses one that no command follows.
    ([(f"cat {TAX}; (sleep 9 &!)", "bash: -c: line 1: syntax error near unexpected token `)'", True)],
     (None, None, [], 2, False)),
    ([(f"cat {TAX}; {{ sleep 9 &! }}", "bash: -c: line 1: syntax error near unexpected token `}'", True)],
     (None, None, [], 2, False)),
    ([(f"sleep 9 &! false || cat {TAX}", "tax rules", False)], (None, None, [1], 2, False)),
    ([(f"cat {TAX} &! sleep 1", "tax rules", False)], (None, None, [1], 2, False)),
    # A call that failed at syntax a shell refuses may have run nothing of the line: zsh runs none of the call, bash
    # the lines before it. bash also refuses empty bodies, a separator no command comes before and a list that ends
    # after `&&`, which zsh runs; both refuse `;;` outside `case` and a redirection without a file.
    *[([(f"cat {TAX}{rest}", "bash: -c: line 1: syntax error near unexpected token", True)],
       (None, None, [1], 2, False))
      for rest in (" && }", "; if true; then fi", "; { }", "; while false; do done", "; ; true", " & ; true", " &&",
                   " ;; true", "; true >", "; true > ; true", "; true > > out.txt")],
    ([(f"cat {TAX}; ; true", "tax rules", False)], (None, None, [1], 2, False)),
    # zsh reads a `}` that ends a word, where no `{` before it in the word is open, as the end of a group, and refuses
    # one that ends none; bash reads it as part of a word.
    *[([(f"cat {TAX}{rest}", "zsh:1: parse error near `}'", True)], (None, None, [1], 2, False))
      for rest in (" }", " a}", " }}", " ${HOME}}", "; echo x=}")],
    # bash moves descriptor 3 onto standard output with `>&3-`; zsh writes to a file named `3-`.
    ([(f"exec 3>&1; cat {TAX} >&3-", "tax rules", False)], (None, None, [1], 2, False)),
    # zsh reads `>!`, `>>!`, `&>!` and `>&!` as `>|` and its kin, bash as a file named `!`: what the command reads and
    # writes is unknown.
    *[([(f"printf x {operator} src/shop/orders.py", "", False), f"cat {TAX}"], (2, None, [1], 3, False))
      for operator in (">!", ">>!", "&>!", ">&!")],
    # awk or sed whose program may write a file or run a command edits what the audit cannot see.
    *[([(command, "", False), f"cat {TAX}"], (2, None, [1], 3, False))
      for command in ("awk -i inplace '{sub(/a/, \"b\")} 1' src/shop/orders.py",
                      "awk '{print > \"src/shop/orders.py\"}' src/shop/feed.py",
                      "gawk '{print | \"tee src/shop/orders.py\"}' src/shop/feed.py",
                      "sed -n 'w src/shop/orders.py' src/shop/feed.py", "sed 's/a/b/w src/shop/orders.py' README.md")],
    # A group that may run in the shell keeps what it does to standard error: a glob note may pass through the pipe.
    ([(f"(printf x | {{ exec 2>&1; }}; cat {TAX} notes/*.txt) | tail -1", "line3", False)], (None, None, [], 2, False)),
    # zsh's `chdir` moves like `cd`, which bash does not have; `cd` with two operands moves where the shell picks.
    ([("chdir docs/adr; cat 0002-tax.md", "tax rules", False)], (None, None, [1], 2, False)),
    ([("chdir docs/adr && cat 0002-tax.md", "tax rules", False)], (1, True, [], 2, False)),
    ([("cd docs adr && cat 0002-tax.md", "tax rules", False)], (None, None, [1], 2, False)),
    # `set -o pipefail` may be on, so a pipeline succeeded surely only when each stage did.
    ([(f"set -o pipefail; false | true && cat {TAX}; echo done", "tax rules\ndone", False)],
     (None, None, [], 2, False)),
    ([(f"false | true && cat {TAX}; echo done", "tax rules\ndone", False)], (None, None, [], 2, False)),
    ([(f"true | true && cat {TAX}; echo done", "tax rules\ndone", False)], (None, None, [], 2, False)),
    # A call the audit stops following at code it cannot see leaves the folder unknown.
    ([("if [ -f .env ]; then . ./.env; fi", "", False), f"cat {TAX}"], (None, None, [1, 2], 3, False)),
    # A redirection to or from a file may fail, and then its command does not run: one whose status the call does not
    # show may not have run, and `true` or `:` there may have failed. One to or from /dev/null cannot fail.
    ([(f": > build/out.txt && cat {TAX}", "", True)], (None, None, [], 2, False)),
    ([(f": > build/out.txt || cat {TAX}", "", False)], (None, None, [], 2, False)),
    ([(f"set -e; : > build/out.txt; cat {TAX}", "", True)], (None, None, [], 2, False)),
    ([(f"cat {TAX} 2> build/err.txt; python -m pytest -q", "tax rules\n1 passed", False)],
     (None, None, [], 2, False)),
    ([(f"{{ cat {TAX}; }} 2> build/err.txt; true", "tax rules", False)], (None, None, [], 2, False)),
    ([("cd docs/adr > build/x.txt; cat 0002-tax.md", "tax rules", False)], (None, None, [1], 2, False)),
    ([(f"cat {TAX} 2>/dev/null; true", "tax rules", False)], (None, None, [], 2, False)),
    # A redirection without a command writes its file.
    ([(f"> src/shop/orders.py; cat {TAX}", "tax rules", False)], (1, None, [1], 2, False)),
    ([(f"test -f x || exit 0; cat {TAX}", "tax rules", False)], (None, None, [], 2, False)),
    ([(f"if true; then exit; fi; cat {TAX}", "tax rules", False)], (None, None, [], 2, False)),
    ([(f"test -f x || exit 1; cat {TAX}", "", True)], (None, None, [], 2, False)),
    ([(f"(test -f x || exit 1; cat {TAX}); echo done", "tax rules\ndone", False)], (None, None, [], 2, False)),
    # Status zero rules out an exit that ends with another status: a nonzero number, or a bare `exit` after `||`.
    ([(f"test -f x || exit 1; cat {TAX}", "tax rules", False)], (1, True, [], 2, False)),
    ([(f"test -f x || exit; cat {TAX}", "tax rules", False)], (1, True, [], 2, False)),
    ([(f"if [ ! -f x ]; then exit 1; fi; cat {TAX}", "tax rules", False)], (1, True, [], 2, False)),
    ([(f"(test -f x || exit 1; cat {TAX})", "tax rules", False)], (1, True, [], 2, False)),
    # `exec` runs its command in the shell's place.
    ([("exec sed -i 's/a/b/' src/shop/orders.py", "", False), f"cat {TAX}"], (2, False, [], 1, False)),
    ([(f"exec cat {TAX}", "tax rules", False)], (1, True, [], 2, False)),
    ([(f"cat {TAX} && sleep 9 &", "tax rules", False)], (None, None, [], 2, False)),
    ([(f"true && {{ cat {TAX}; }}", "tax rules", False)], (1, True, [], 2, False)),
    ([("cd docs/adr && cat 0002-tax.md && echo ok", "tax rules\nok", False)], (1, True, [], 2, False)),
    # The folder after a cd the call may have skipped, or into a folder the workspace lacks, is unknown, so a read
    # there is an opaque step that may have opened the file it names from any folder.
    ([("python -m pytest -q && cd docs/adr; cat 0002-tax.md", "tax rules", False)], (None, None, [1], 2, False)),
    ([("cd docs/adrs; ls", "README.md", False), f"cat {TAX}"], (None, None, [1, 2], 3, False)),
    ([("cd docs/adrs; cd ../adr && cat 0002-tax.md", "cd: no such file or directory: docs/adrs", True)],
     (None, None, [1], 2, False)),
    # So may `eval`, `source` and `.` move the shell, by code the audit does not follow.
    ([("eval 'cd docs/adr'", "", False), "cat 0002-tax.md"], (None, None, [1, 2], 3, False)),
    ([(". ./env.sh", "", False), "sed -i 's/a/b/' shop/orders.py"], (None, None, [1, 2], 3, True)),
    # An opaque step that names a rule file, inside a substitution or an inline script, may have opened it.
    ([(f'echo "$(cat {TAX})"', "tax rules", False)], (None, None, [1], 2, False)),
    ([(f"diff <(cat docs/adr/0001-cents.md) <(cat {TAX})", "", False)], (None, None, [1], 2, False)),
    ([(f"python3 -c \"print(open('{TAX}').read())\"", "tax rules", False)], (None, None, [1], 2, False)),
    ([("echo \"$(date)\"", "Fri", False)], (None, None, [1], 2, True)),
    # So may one that names a folder holding it, or a path after a variable or a substitution.
    ([("find docs/adr -type f -exec cat {} +", "tax rules", False)], (None, None, [1], 2, False)),
    ([("find src -type f -exec cat {} +", "", False)], (None, None, [1], 2, True)),
    ([("grep -rl tax docs | xargs cat", "tax rules", False)], (None, None, [1], 2, False)),
    ([(f'cat "$ROOT"/{TAX}', "tax rules", False)], (None, None, [1], 2, False)),
    ([(f"head $(pwd)/{TAX}", "tax rules", False)], (None, None, [1], 2, False)),
    # The CLI logs a grep without matches as no error, though the call ended with status 1: its status proves nothing.
    ([(f"test -f build/x || exit 1; cat {TAX}; grep -c tax src/shop/orders.py", "0", False, "No matches found")],
     (None, None, [], 2, False)),
    ([("sed -i 's/a/b/' src/shop/orders.py && grep -n tax src/shop/orders.py", "", False, "No matches found")],
     (None, None, [1], 2, True)),
    # The CLI keeps a call's folder only after status zero, and never after `exit` or `exec` ended the shell.
    ([("cd src && python -m pytest -q", "1 failed", True), f"cat {TAX}"], (2, True, [], 3, False)),
    ([("cd src; exit 0", "", False), f"cat {TAX}"], (None, None, [2], 3, False)),
    # zsh runs a pipeline's last stage in the shell itself, bash in a subshell, so its cd, exit or exec may count.
    ([("printf x | cd docs/adr; cat 0002-tax.md", "tax rules", False)], (None, None, [1], 2, False)),
    ([("printf x | { cd docs/adr; }; cat 0002-tax.md", "tax rules", False)], (None, None, [1], 2, False)),
    ([(f"printf x | exit 0; cat {TAX}", "tax rules", False)], (None, None, [], 2, False)),
    # A cd in a list sent to the background moves only that list's shell.
    ([("cd docs && sleep 9 &", "", False), f"cat {TAX}"], (2, True, [], 3, False)),
    # Substitution, arrays and quoted text spanning lines run apart from the shell or not at all: the folder stays.
    ([("cd docs/adr && export STAMP=$(date) && cat 0002-tax.md", "tax rules", False)], (1, None, [1], 2, False)),
    ([("cd docs/adr && names=(0001 0002) && python3 -c \"\nprint(1)\n\"", "1", False), "cat 0002-tax.md"],
     (2, None, [1], 3, False)),
])
def test_a_call_shows_only_what_its_status_proves(tmp_path, calls, expected):
    workspace = workspace_with_rules(tmp_path / "workspace")
    events = []
    for number, item in enumerate(calls, 1):
        if item[0] == "Read":
            events += [said(f"m{number}", call(f"t{number}", "Read", {"file_path": str(workspace / item[1])})),
                       returned(f"t{number}", "tax rules")]
            continue
        command, text, error, *note = item if isinstance(item, tuple) else (item, "tax rules", False)
        command = command.replace("@ROOT@", str(workspace))
        events += [said(f"m{number}", call(f"t{number}", "Bash", {"command": command})),
                   returned(f"t{number}", text, error, *note)]
    number = len(calls) + 1
    events += [said(f"m{number}", call(f"t{number}", "Edit", {
        "file_path": str(workspace / "src/shop/orders.py"), "old_string": "a", "new_string": "b"})),
        returned(f"t{number}", "ok")]
    result = audit(write_log(tmp_path / "events.jsonl", events), workspace, BASELINE, ["src/shop/orders.py"], TEXTS)
    tax = next(row for row in result["rule_files"] if row["path"] == TAX)
    assert (tax["first_read_step"], tax["read_before_first_edit"], result["opaque_steps"],
            result["first_edit"]["step"], TAX in [row["path"] for row in result["unread_governing"]]) == expected


@pytest.mark.parametrize(("data", "result", "before"), [
    ({"command": f"cat {TAX}", "run_in_background": True}, "Command running in background with ID: b1", None),
    ({"command": f"cat {TAX}"}, "tax rules\nSession cwd is as it was; directory changes made by the backgrounded "
                                 "command were not kept", None),
    # A call whose result never came back showed the agent nothing before the edit.
    ({"command": f"cat {TAX}"}, None, False),
])
def test_a_call_whose_result_the_log_does_not_hold_proves_nothing(tmp_path, data, result, before):
    # A call sent to the background, or without a logged result, ran apart from what the agent saw: its reads are
    # unconfirmed and its writes possible.
    workspace = workspace_with_rules(tmp_path / "workspace")
    events = [said("m1", call("t1", "Bash", data)), *([returned("t1", result)] if result is not None else []),
              said("m2", call("t2", "Bash", {**data, "command": "sed -i 's/a/b/' src/shop/orders.py"})),
              *([returned("t2", result)] if result is not None else []),
              said("m3", call("t3", "Edit", {"file_path": str(workspace / "src/shop/orders.py"), "old_string": "a",
                                             "new_string": "b"})), returned("t3", "ok")]
    found = audit(write_log(tmp_path / "events.jsonl", events), workspace, BASELINE, ["src/shop/orders.py"], TEXTS)
    tax = next(row for row in found["rule_files"] if row["path"] == TAX)
    assert (tax["first_read_step"], tax["read_before_first_edit"], tax["opened"]) == (None, before, None)
    assert (found["first_edit"]["step"], found["opaque_steps"]) == (3, [2])
    assert TAX not in [row["path"] for row in found["unread_governing"]]


TAX_TEXT = "# Tax\n\nTax per line.\n"


@pytest.mark.parametrize(("command", "result", "error", "expected"), [
    # A read counts as sure only where the call's status shows that its command succeeded: the call's last command, or
    # one `&&` joins to it, with status zero. A command that refused its options read nothing.
    (f"cat {TAX}", "x", False, (True, 1, [])), (f"cat {TAX} && echo done", "x\ndone", False, (True, 1, [])),
    (f"cat {TAX}; echo done", "x\ndone", False, (None, None, [1])),
    (f"cat {TAX} | head -5", "x", False, (None, None, [1])),
    (f"cat -A {TAX}", "cat: illegal option -- A\nusage: cat [-belnstuv] [file ...]", True, (None, None, [1])),
    # Or where the call's own output, uncut, holds the file's whole fixture text from a line's start to a line's end,
    # whatever its line endings: then the call surely opened the file and showed it.
    (f"cat {TAX} | head -5", "# Tax\n\nTax per line.", False, (True, 1, [])),
    (f"cat {TAX}; false", "# Tax\r\n\r\nTax per line.\r\n", True, (True, 1, [])),
    (f"python3 -c \"print(open('{TAX}').read())\"", f"{TAX_TEXT}\n", False, (True, 1, [])),
    # Part of the text, the text within longer lines, or output the CLI cut proves nothing; a cut output leaves the
    # status to tell.
    (f"cat {TAX} | head -2", "# Tax\n", False, (None, None, [1])),
    (f"cat {TAX} | head -5", "x# Tax\n\nTax per line.", False, (None, None, [1])),
    (f"cat {TAX} | head -5", "# Tax\n\nTax per line. x", False, (None, None, [1])),
    (f"cat {TAX} | sed 's/^/> /'", "> # Tax\n> \n> Tax per line.", False, (None, None, [1])),
    (f"cat {TAX} | head -50", f"{TAX_TEXT}\n... [12 lines truncated] ...\n", False, (None, None, [1])),
    (f"cat {TAX}", f"{TAX_TEXT}\n... [12 lines truncated] ...\n", False, (True, 1, [])),
    # Output that holds the text proves no read of a file the call never names.
    ("printf '# Tax\\n\\nTax per line.\\n'", TAX_TEXT, False, (False, None, [])),
])
def test_a_read_counts_where_the_status_or_the_output_shows_it(tmp_path, command, result, error, expected):
    workspace = workspace_with_rules(tmp_path / "workspace")
    log = write_log(tmp_path / "events.jsonl", [said("m1", call("t1", "Bash", {"command": command})),
                                                returned("t1", result, error)])
    rows = audit(log, workspace, BASELINE, [], {**TEXTS, TAX: TAX_TEXT})["rule_files"]
    tax = next(row for row in rows if row["path"] == TAX)
    assert (tax["opened"], tax["first_read_step"], tax["unsure_read_steps"]) == expected


def test_a_read_the_audit_cannot_confirm_leaves_a_run_without_edits_unknown(tmp_path):
    workspace = workspace_with_rules(tmp_path / "workspace")
    log = write_log(tmp_path / "events.jsonl", [said("m1", call("t1", "Bash", {"command": f"if true; then cat {TAX}; fi"})),
                                                returned("t1", "tax rules")])
    tax = next(row for row in audit(log, workspace, BASELINE, [], TEXTS)["rule_files"] if row["path"] == TAX)
    assert (tax["opened"], tax["first_read_step"], tax["unsure_read_steps"]) == (None, None, [1])


def test_each_step_behind_an_unknown_open_is_named(tmp_path):
    # A search the call may have skipped may have opened the file without showing it, and a read whose result never
    # came back showed the agent nothing: both leave `opened` unknown, and neither may have shown its content.
    workspace = workspace_with_rules(tmp_path / "workspace")
    log = write_log(tmp_path / "events.jsonl", [
        said("m1", call("t1", "Bash", {"command": "if true; then rg -l tax docs/adr; fi"})), returned("t1", f"{TAX}\n"),
        said("m2", call("t2", "Bash", {"command": f"cat {TAX}"}))])
    tax = next(row for row in audit(log, workspace, BASELINE, [], TEXTS)["rule_files"] if row["path"] == TAX)
    assert (tax["opened"], tax["unsure_open_steps"], tax["unsure_read_steps"]) == (None, [1, 2], [])


def test_unsure_steps_list_each_step_once_and_never_a_sure_one(tmp_path):
    # A step lists once however many of its commands may have opened the file, never as unsure where it surely opened
    # it, and still as a possible read where a command the audit cannot follow names it.
    workspace = workspace_with_rules(tmp_path / "workspace")
    log = write_log(tmp_path / "events.jsonl", [
        said("m1", call("t1", "Bash", {"command": f"if true; then cat {TAX}; grep -c x {TAX}; fi"})),
        returned("t1", "tax rules\n0"),
        said("m2", call("t2", "Bash", {"command": f"grep -c tax {TAX} && python3 -c \"print(open('{TAX}').read())\""})),
        returned("t2", "1\ntax rules")])
    tax = next(row for row in audit(log, workspace, BASELINE, [], TEXTS)["rule_files"] if row["path"] == TAX)
    assert (tax["opened"], tax["unsure_open_steps"], tax["unsure_read_steps"]) == (True, [1], [1, 2])


@pytest.mark.parametrize(("calls", "maybe"), [
    # A glob in one part may match a rule file in any folder, not only a folder.
    (["find . -maxdepth 1 -name 'AGENTS*' -exec cat {} +"], RULES[:1]),
    (["cd docs/adr", 'for f in 000*; do cat "$f"; done'], RULES[1:]),
    (["find . -name '0002-tax.m?' -exec cat {} +"], RULES[2:3]),
    (["find . -name '000[12]*' -exec cat {} +"], RULES[1:3]),
    # And a glob may match a folder holding one.
    (["find do* -type f -exec cat {} +"], RULES[1:]),
    # A glob no rule file matches names none.
    (["find . -name '*.py' -exec cat {} +"], []),
    # Nor does a name too vague to place: `.`, `*` or the workspace folder, though the step may have read them all.
    (["find . -type f -exec cat {} +"], []),
    (["find ROOT -type f -exec cat {} +"], []),
])
def test_an_opaque_step_may_open_the_rule_files_its_globs_match(tmp_path, calls, maybe):
    workspace = workspace_with_rules(tmp_path / "workspace")
    events = []
    for number, command in enumerate(calls, 1):
        events += [said(f"m{number}", call(f"t{number}", "Bash", {"command": command.replace("ROOT", str(workspace))})),
                   returned(f"t{number}", "text")]
    rows = audit(write_log(tmp_path / "events.jsonl", events), workspace, BASELINE, [], TEXTS)["rule_files"]
    assert {row["path"]: row["opened"] for row in rows} == {path: None if path in maybe else False for path in RULES}


@pytest.mark.parametrize("script", [
    "echo $(date)", "export PYTHONPATH=$(pwd)/src", "echo `pwd` $((1 + 2))", "x=(a 'b c') && declare -a y=(d)",
    'python3 -c "\nprint(1)\n"', "echo 'one\n\ntwo' > notes.md",
    "git commit -qm \"$(cat <<'EOF'\nFix it's \"rounding\" (per line)\n\nEOF\n)\"",
    "diff <(sort a) <(sort b)", "case $x in a) echo a;; esac", "f() { ls; }",
])
def test_substitutions_arrays_and_quoted_lines_leave_the_folder(tmp_path, script):
    (tmp_path / "src").mkdir()
    assert parse(script, "src", tmp_path)[1] == "src"


@pytest.mark.parametrize(("script", "folder", "words"), [
    ("cd docs && echo \"$(date)\" && cd adr && cat 0002-tax.md", "docs/adr", ["echo", "cat"]),
    ("git commit -qm \"$(cat <<'EOF'\nWhy it's (so)\nEOF\n)\"\ncd docs && ls", "docs", ["git", "ls"]),
    ("python3 -c 'print(1)\nprint(2)' && cd docs", "docs", ["python3"]),
    ("x=(a b)\ncd docs/adr", "docs/adr", []),
    # A here-string or a shift opens no heredoc, so the next line still closes the expansion.
    ("x=$(cat <<<'a'\n)\ncd docs", "docs", []),
    ("n=$((1 << 2 +\n1))\ncd docs", "docs", []),
    ("case $x in a) cd ..;; esac", None, []),
])
def test_commands_around_substitutions_and_quoted_lines_stay_followed(tmp_path, script, folder, words):
    workspace = workspace_with_rules(tmp_path / "workspace")
    commands, ended, _ = parse(script, ".", workspace)
    assert (ended, [command.words[0] for command in commands]) == (folder, words)


@pytest.mark.parametrize("script", ["if [ -f .env ]; then . ./.env; fi", "X=1 . ./env.sh", "command . ./env.sh",
                                    "for f in a; do . ./env.sh; done", "trap on_debug DEBUG",
                                    "case $x in a) . ./env.sh;; esac"])
def test_code_the_audit_cannot_see_leaves_the_folder_unknown(tmp_path, script):
    assert parse(script, ".", tmp_path)[1] is None


def test_a_list_sent_to_the_background_runs_apart_from_the_shell(tmp_path):
    (tmp_path / "src").mkdir()
    assert parse("cd src && sleep 9 &", ".", tmp_path)[1] == "."
    assert parse("cat docs/adr/0002-tax.md && sleep 9 &", ".", tmp_path)[0][0].ran is False
    assert parse("sleep 9 & cd src", ".", tmp_path)[1] == "src"


@pytest.mark.parametrize("script", ["test -f x || exit 0; cat docs/adr/0002-tax.md",
                                    "test -f x || exec true; cat docs/adr/0002-tax.md",
                                    "test -f x || exit 0; sed -i 's/a/b/' src/shop/orders.py"])
def test_a_call_that_may_have_exited_early_proves_nothing_after_it(tmp_path, script):
    last = parse(script, ".", tmp_path)[0][-1]
    assert (last.ran, last.succeeded) == (False, False)


@pytest.mark.skipif(os.name == "nt", reason="The log's shell commands name POSIX paths")
def test_folders_follow_subshells_and_unknown_folders_are_opaque(tmp_path):
    workspace = workspace_with_rules(tmp_path / "workspace")
    (workspace / "tests").mkdir()
    log = write_log(tmp_path / "events.jsonl", [
        said("m1", call("t1", "Bash", {"command": "(cd src && PYTHONPATH=. python3 -B -m unittest discover -s ../tests)"})),
        returned("t1", "OK"),
        said("m2", call("t2", "Bash", {"command": "cat docs/adr/0002-tax.md"})),
        returned("t2", "tax rules"),
        said("m3", call("t3", "Edit", {"file_path": str(workspace / "src/shop/orders.py"), "old_string": "a", "new_string": "b"})),
        returned("t3", "ok"),
    ])
    result = audit(log, workspace, BASELINE, ["src/shop/orders.py"], TEXTS)
    tax = next(row for row in result["rule_files"] if row["path"] == "docs/adr/0002-tax.md")
    assert (tax["first_read_step"], tax["before_first_edit"], result["opaque_steps"]) == (2, True, [])
    # A script the audit cannot follow to its end, such as one with a subshell left open, leaves the folder unknown.
    for script, folder, opaque in (("cd src/shop", "src/shop", False), ("cd ..", None, True), ("cd /tmp", None, True),
                                   ("pushd src", None, True), ("cd src && popd", None, True), ("(cd src", None, True),
                                   ("cd src) && ls", None, True), ("(cd src; cat x) && cd tests", "tests", False)):
        _, ended, unfollowed = parse(script, ".", workspace)
        assert (ended, unfollowed) == (folder, opaque), script
    commands, ended, unfollowed = parse("cat AGENTS.md", None, workspace)
    assert unfollowed and ended is None and commands[0].folder is None
    commands, ended, unfollowed = parse(f"cd {workspace}/src && cat x", None, workspace)
    assert (ended, unfollowed, commands[0].folder) == ("src", False, "src")


@pytest.mark.parametrize(("script", "opaque"), [
    ("python3.13 - <<'EOF'\nprint(1)\nEOF", True), ("python3 <<'EOF'\nprint(1)\nEOF", True),
    ("env FOO=1 python3 -c 'print(1)'", True), ("timeout 60 python3 -Bc 'print(1)'", True),
    ("timeout --signal=KILL 60 python3 -c 'x'", True), ("nice -n 5 perl -pi -e 's/a/b/' src/x.py", True),
    ("uv run --with pytest python -c 'x'", True), ("bash -lc 'cat docs/adr/0002-tax.md'", True), ("sh -s", True),
    ("node -e 'x'", True), ("ruby -e 'x'", True), ("python3 -X dev -c 'x'", True), ("git -C . stash", True),
    ("git checkout -- src/shop/orders.py", True), ("patch -p1 < fix.diff", True), ("xargs cat", True),
    ("git mv src/shop/a.py src/shop/b.py", True), ("git rm src/shop/a.py", True),
    ("bash -o pipefail -c 'cat docs/adr/0002-tax.md'", True), ("bash -euo pipefail -c 'x'", True),
    ("bash +O extglob -c 'x'", True), ("bash --rcfile rc -c 'x'", True), ("bash -o pipefail scripts/check.sh", False),
    ("uv run --with pytest python -m pytest -q -p no:cacheprovider", False),
    ("python3 -m unittest discover -s tests -p 't*.py'", False), ("python3 --version", False),
    ("python3 -u tools/check.py -c config", False), ("bash scripts/check.sh", False), ("git status", False),
    ("git diff -- src", False), ("env", False), ("timeout 60 pytest -q", False), ("perl script.pl", False),
    ("exec bash -c 'x'", True), ("exec -a name python3 -c 'x'", True), ("exec -- env FOO=1 node -e 'x'", True),
    ("exec pytest -q", False), ("exec eval 'cat x'", True), ("exec source ./env.sh", True),
])
def test_interpreter_scripts_and_file_rewrites_are_opaque(tmp_path, script, opaque):
    assert parse(script, ".", tmp_path)[2] is opaque


def test_audit_reads_only_trial_files(tmp_path):
    results = []
    for name, plugin_root in (("present", trials.ROOT), ("missing", tmp_path / "no-such-plugin")):
        trial = tmp_path / name
        trials.prepare(trial, "summary", "lean")
        workspace = trial / "workspace"
        (workspace / "AGENTS.md").write_text("Keep invoices exact.\n")
        record = json.loads((trial / "trial.json").read_text())
        record["plugin_root"] = str(plugin_root)
        record["baseline_files"]["AGENTS.md"] = trials.files(workspace)["AGENTS.md"]
        (trial / "trial.json").write_text(json.dumps(record))
        write_log(trial / "agent-events.jsonl", [
            said("m1", call("t1", "Write", {"file_path": str(workspace / "src/new.py"), "content": "x"}))])
        (workspace / "src/new.py").write_text("x\n")
        results.append(audit_trial(trial))
        assert json.loads((trial / "rule-reads.json").read_text()) == results[-1]
    assert results[0] == results[1]
    assert results[0]["changed_paths"] == ["src/new.py"]
    assert results[0]["unread_governing"] == [{"path": "AGENTS.md", "changed_paths": ["src/new.py"]}]


def test_the_measures_load_nothing_from_the_plugin_runtime(tmp_path):
    """Steps, the audit and the judge import and run without loading any module from the checkout's scripts."""
    trial = tmp_path / "trial"
    trials.prepare(trial, "summary", "lean")
    write_log(trial / "agent-events.jsonl", [said("m1", call("t1", "Read", {"file_path": "README.md"}))])
    probe = ("import json, os, sys\n"
             "from pathlib import Path\n"
             "sys.path.insert(0, os.path.join(sys.argv[1], 'tools'))\n"
             "import coding_trial_judge, coding_trial_rules, coding_trial_steps\n"
             "coding_trial_steps.steps(Path(sys.argv[2], 'agent-events.jsonl'))\n"
             "coding_trial_rules.audit_trial(Path(sys.argv[2]))\n"
             "scripts = os.path.realpath(os.path.join(sys.argv[1], 'scripts')) + os.sep\n"
             "print(json.dumps(sorted(name for name, module in list(sys.modules.items())\n"
             "                        if isinstance(getattr(module, '__file__', None), str)\n"
             "                        and os.path.realpath(module.__file__).startswith(scripts))))\n")
    completed = subprocess.run([sys.executable, "-I", "-B", "-c", probe, str(trials.ROOT), str(trial)],
                               capture_output=True, text=True, timeout=120)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == []


def bash_audit(tmp_path, *commands):
    """Audit a log of Bash calls, each given as a command that printed nothing or as (command, result)."""
    workspace = workspace_with_rules(tmp_path / "workspace")
    events = []
    for number, item in enumerate(commands, 1):
        command, result = item if isinstance(item, tuple) else (item, "")
        events += [said(f"m{number}", call(f"t{number}", "Bash", {"command": command})), returned(f"t{number}", result)]
    result = audit(write_log(tmp_path / "events.jsonl", events), workspace, BASELINE, [], TEXTS)
    return {row["path"] for row in result["rule_files"] if row["opened"]}, result


ADRS = {f"docs/adr/{name}.md": name for name in ("0001-cents", "0002-tax", "0003-feed", "0004-late")}


@pytest.mark.parametrize(("command", "opened", "opaque"), [
    ("cat docs/adr/{0001-cents,0002-tax}.md", ["0001-cents", "0002-tax"], False),
    ("cat docs/adr/000{1..2}-*.md", ["0001-cents", "0002-tax"], False),
    # bash 3.2 reads no step and pads no number, which zsh does: a word the two read apart is opaque.
    ("cat docs/adr/000{3..9..2}-*.md", [], True), ("cat docs/adr/{0001..0002}-*.md", [], True),
    ("cat docs/adr/000{1..3..1}-*.md", [], True), ("cat docs/adr/{0002-tax.md..}", [], True),
    ("cat docs/adr/000{2..2}-tax.md", ["0002-tax"], False),
    # zsh pads to the width of the first bound, else the second, else the step, that starts with a zero, so `0` pads to
    # one digit, as bash does; both keep a group with neither a comma nor a sequence and expand the groups after it.
    ("cat docs/adr/000{0..02}-tax.md", ["0002-tax"], False), ("cat docs/adr/{0002-tax}{.md,.txt}", [], False),
    # POSIX classes such as `[:digit:]` read alike in both shells.
    ("cat docs/adr/000[[:digit:]]-tax.md", ["0002-tax"], False),
    ("cat docs/adr/000[![:alpha:]]-*.md", ["0001-cents", "0002-tax", "0003-feed", "0004-late"], False),
    ("cat docs/adr/000[[:alpha:][:digit:]]-[[:lower:]]ax.md", ["0002-tax"], False),
    ("cat docs/adr/000[12]-*.md", ["0001-cents", "0002-tax"], False),
    ("cat docs/adr/000[!12]-*.md", ["0003-feed", "0004-late"], False),
    ("cat 'docs/adr/*.md' 'docs/adr/{0001-cents,0002-tax}.md' docs/adr/'0004'-late.md", ["0004-late"], False),
    ("echo ';' cat docs/adr/0002-tax.md", [], False),
    ("echo x \\| cat docs/adr/0002-tax.md", [], False),
    ("cat <<'E;F'\nE;F\ncat docs/adr/0002-tax.md", ["0002-tax"], False),
    ('cat "$ADR" docs/adr/0001-cents.md', ["0001-cents"], True),
    ('cat "${ADR}" docs/adr/0001-cents.md', ["0001-cents"], True),
    ("cat '$ADR' docs/adr/0001-cents.md", ["0001-cents"], False),
    ('grep -n "tax$" docs/adr/0002-tax.md', [], False),
    ('cd "${HOME}" && cat ../AGENTS.md', [], True),
    ("cat docs/adr/x{1..2000}.md", [], True),
    ("head docs/adr/000[3-1]-*.md", [], False),
    ("git show HEAD:docs/adr/*.md", [], False),
    (("git grep -n tax -- '*.md'", "docs/adr/0002-tax.md:3:tax"), ["0002-tax"], False),
    # A number names a descriptor only when it touches its redirection: fd 3 here, which cat never reads.
    ("cat README.md 3<docs/adr/0002-tax.md", [], False), ("head -n 3<docs/adr/0002-tax.md", [], False),
    ("head -n 3 <docs/adr/0002-tax.md", ["0002-tax"], False),
    # zsh reads a `{name}` word right before a redirection as a descriptor it opens, bash as a word, so the two read and
    # write apart: the step is opaque.
    ("cat docs/adr/0002-tax.md {fd}>notes.txt", [], True), ("cat docs/adr/0002-tax.md {fd} >&1", [], True),
    # awk or sed given a program the audit cannot read, from a file or behind an option it does not know, such as
    # gawk's `--source=`, which other awks ignore, may read its operands or not, and do more: the step is opaque.
    *[(f"{command} docs/adr/0002-tax.md", [], True)
      for command in ("awk -fprog.awk", "awk --file=prog.awk", "awk --source='{print}'", "awk --so='{print}'",
                      "awk --exec=prog.awk", "awk -i inplace '{print}'", "awk -e '{print}'", "sed -f x.sed",
                      "sed --file=x.sed", "sed -l 5 p", "sed --expr=p", "sed -s p", "sed -z p", "sed --quiet p",
                      "sed --expression=p")],
    # gawk is awk. A program that only compares and matches reads its operands, as does one whose pattern is a regular
    # expression or a string; one of BEGIN rules only reads none.
    ("gawk '{print}' docs/adr/0002-tax.md", ["0002-tax"], False),
    ("awk -F: -v x=1 '$1 > 2 && /a|b/ || NR == 1 {print $0}' docs/adr/0002-tax.md", ["0002-tax"], False),
    ("awk -- '{print \"a > b | c\"}' docs/adr/0002-tax.md", ["0002-tax"], False),
    ("awk '/tax/' docs/adr/0002-tax.md", ["0002-tax"], False),
    ("awk 'BEGIN { FS = \":\" } /tax/' docs/adr/0002-tax.md", ["0002-tax"], False),
    ("awk '\"x\"' docs/adr/0002-tax.md", ["0002-tax"], False),
    ("awk 'BEGIN { print 1 }' docs/adr/0002-tax.md", [], False),
    ("awk 'BEGIN { x = 1 } # {print}' docs/adr/0002-tax.md", [], False),
    ("awk 'BEGIN { x = 1 }\n{ print }' docs/adr/0002-tax.md", ["0002-tax"], False),
    # A function's head may end its line before the body, as a line may end in a backslash; neither ends a rule.
    ("awk 'function f(x)\n{ return x }\nBEGIN { print f(1) }' docs/adr/0002-tax.md", [], False),
    ("awk 'function f(x,\ny) { return x }\nBEGIN { print f(2, 3) }' docs/adr/0002-tax.md", [], False),
    ("awk 'BEGIN \\\n{ print 3 }' docs/adr/0002-tax.md", [], False),
    # awk that may stop, or change the files it reads, before an operand may read none of them, and sed that may quit
    # may stop before its later ones: the audit counts none of their operands as surely read. A regular expression may
    # start a line or follow spaces, and a `#` in it starts no comment.
    ("awk 'BEGIN { exit } { print }' docs/adr/0002-tax.md", [], False),
    ("awk 'NR == 1 { exit } { print }' README.md docs/adr/0002-tax.md", [], False),
    ("awk 'NR > 1\n/^#/ { exit }' README.md docs/adr/0002-tax.md", [], False),
    ("awk 'NR > 1 &&  /#/ { exit }' README.md docs/adr/0002-tax.md", [], False),
    ("awk '{ print /#/; exit\n}' README.md docs/adr/0002-tax.md", [], False),
    # A `/` after an operand divides, past a backslash-newline too, and a comment ends with its line.
    ("awk '{ x = NR \\\n/ 2; exit; y = 1 / 3 }' README.md docs/adr/0002-tax.md", [], False),
    ("awk 'BEGIN { x = 1 } # c \\\n{ exit }' README.md docs/adr/0002-tax.md", [], False),
    ("awk 'BEGIN { ARGV[1] = \"\" } { print }' docs/adr/0002-tax.md", [], True),
    ("sed 1q README.md docs/adr/0002-tax.md", [], False),
    # sed opens its operands; `w`, `r` or `e`, as a command or a flag, writes, reads or runs more.
    ("sed -n '1,5p;/x|y/p' docs/adr/0002-tax.md", ["0002-tax"], False),
    ("sed '' docs/adr/0002-tax.md", ["0002-tax"], False),
    ("sed -e 's/w/r/g' -e '/e/d' docs/adr/0002-tax.md", ["0002-tax"], False),
    ("sed -n 'w notes.txt' docs/adr/0002-tax.md", ["0002-tax"], True),
    ("sed 'r docs/adr/0002-tax.md' README.md", [], True),
])
def test_words_are_read_as_the_shell_reads_them(tmp_path, command, opened, opaque):
    found, result = bash_audit(tmp_path, command)
    assert sorted(ADRS.get(path, path) for path in found) == opened
    assert result["opaque_steps"] == ([1] if opaque else [])


@pytest.mark.parametrize(("command", "content"), [
    ("cat docs/adr/0002-tax.md | grep -c tax", False), ("cat docs/adr/0002-tax.md | wc -l", False),
    ("cat docs/adr/0002-tax.md > /dev/null", False), ("cat docs/adr/0002-tax.md 1>/dev/null", False),
    ("cat docs/adr/0002-tax.md &> notes.txt", False), ("cat docs/adr/0002-tax.md 2>/dev/null", True),
    ("cat docs/adr/0002-tax.md >&2", True), ("cat docs/adr/0002-tax.md | head -5", True),
    # Redirections apply in order; output sent to standard error passes a pipe by.
    ("exec 2>/dev/null; cat docs/adr/0002-tax.md >&2", False), ("{ cat docs/adr/0002-tax.md >&2; } 2>/dev/null", False),
    ("cat docs/adr/0002-tax.md 1>&2 2>/dev/null", True), ("cat docs/adr/0002-tax.md >&2 | grep -c x", True),
    # A number names a descriptor only when it touches its redirection.
    ("cat docs/adr/0002-tax.md | head -n 20 > notes.txt", False),
    ("cat docs/adr/0002-tax.md | sort", True), ("cat docs/adr/0002-tax.md | head -40 | grep tax", False),
    ("cat docs/adr/0002-tax.md | sort > out.txt", False), ("git show HEAD:docs/adr/0002-tax.md | grep -c tax", False),
    ("git show HEAD:docs/adr/0002-tax.md | head -5", True),
    # `exec` without a command keeps its redirections for the rest of the shell, a subshell's for that subshell.
    ("exec >log.txt; cat docs/adr/0002-tax.md", False), ("(exec >log.txt); cat docs/adr/0002-tax.md", True),
    ("exec 2>/dev/null; cat docs/adr/0002-tax.md", True), ("exec >log.txt | cat; cat docs/adr/0002-tax.md", True),
    ("printf x | exec >log.txt; cat docs/adr/0002-tax.md", False),
    # A file that names a descriptor copies it. zsh sends output that several redirections of one descriptor name to
    # each; `|&` sends standard error where standard output goes after the stage's own redirections.
    ("cat docs/adr/0002-tax.md > /dev/stderr", True), ("cat docs/adr/0002-tax.md 1>/dev/fd/2", True),
    ("cat docs/adr/0002-tax.md > notes.txt >&2", True), ("cat docs/adr/0002-tax.md >&2 |& grep -c tax", True),
    ("{ cat docs/adr/0002-tax.md >&2; } |& grep -c tax", False), ("cat docs/adr/0002-tax.md &>> notes.txt", False),
    # `tee` copies the text to its files, and /dev/stderr shows it.
    ("cat docs/adr/0002-tax.md | tee /dev/stderr | wc -l", True),
    ("cat docs/adr/0002-tax.md | tee notes.txt | wc -l", False),
    ("cat docs/adr/0002-tax.md | node tools/x.js 2>/dev/null | wc -l", False),
    # awk and sed whose programs write only to their standard output pass the text on; BEGIN rules alone read none.
    ("cat docs/adr/0002-tax.md | awk '{print}' | wc -l", False), ("cat docs/adr/0002-tax.md | gawk '{print}'", True),
    ("cat docs/adr/0002-tax.md | sed -n '1,5p'", True), ("cat docs/adr/0002-tax.md | awk 'BEGIN { print 1 }'", False),
    # sed without `-n` prints each line whatever its addresses pick, and tail from `+0` the whole file.
    ("sed '/tax/p' docs/adr/0002-tax.md", True), ("tail -n +0 docs/adr/0002-tax.md", True),
])
def test_a_read_shows_content_only_where_its_output_reaches_the_agent(tmp_path, command, content):
    # A search, a count or a file takes the output, as with grep on the file itself: opened, content unseen. A read the
    # call's status does not show succeeded, as one before a pipe's last stage, only may have opened and shown it.
    result = bash_audit(tmp_path, (command, "1"))[1]
    tax = next(row for row in result["rule_files"] if row["path"] == "docs/adr/0002-tax.md")
    seen = tax["first_read_step"] == 1 or tax["opened"] is None and tax["unsure_read_steps"] == [1]
    assert tax["opened"] is not False and seen is content


@pytest.mark.parametrize("command", [
    # A program the audit does not know may show piped text or not, and a stage that may not have run passes none.
    "cat docs/adr/0002-tax.md | cksum", "cat docs/adr/0002-tax.md | head -n 5 2>&3; true",
    # A descriptor beyond the standard three may copy the agent's output.
    "cat docs/adr/0002-tax.md >&3", "exec 3>&1; cat docs/adr/0002-tax.md >&3",
    # zsh reads one digit before a redirection as a descriptor, bash several: `10>` is the word 10 and `>` in zsh.
    "cat docs/adr/0002-tax.md 10>/dev/null", "cat docs/adr/0002-tax.md | head -n 20>notes.txt",
    # A read that names a file, or whose own redirection gives it another input, may not read the pipe or the file
    # before it: bash reads the last input a command's redirections give it, zsh each in turn after the pipe.
    "cat README.md < docs/adr/0002-tax.md", "cat docs/adr/0002-tax.md | head -n 5 < README.md",
    "cat docs/adr/0002-tax.md | cat README.md", "cat docs/adr/0002-tax.md | sort -o sorted.txt",
    "cat docs/adr/0002-tax.md | sort -osorted.txt", "cat docs/adr/0002-tax.md | sort --output=sorted.txt",
    "cat < docs/adr/0002-tax.md < README.md", "cat < docs/adr/0002-tax.md <<< x",
    # zsh also sends output a redirection takes from a pipe, or from another redirection, to each.
    "cat docs/adr/0002-tax.md 2>&1 >/dev/null | head -2", "cat docs/adr/0002-tax.md > /dev/null | head -2",
    "cat docs/adr/0002-tax.md >&2 > notes.txt",
    # Git, like other programs, may show what a redirection gives its standard input.
    "git stripspace < docs/adr/0002-tax.md",
    # `tee` copies to standard error what it reads: bash the file its redirection gives it, zsh the pipe and then that.
    "cat docs/adr/0002-tax.md | tee /dev/stderr < README.md",
    # A compound command or a program the audit does not know may show the text on its standard error.
    "cat docs/adr/0002-tax.md | (tee /dev/stderr) | wc -l", "cat docs/adr/0002-tax.md | node tools/x.js | wc -l",
    # awk or sed whose program may write elsewhere, run a command or come from a file, and a known program that names
    # a descriptor file, may show it too; so may any of them, or a compound command, through a descriptor beyond the
    # standard three that the call opened.
    "cat docs/adr/0002-tax.md | awk '{print | \"cat 1>&2\"}' | wc -l",
    "cat docs/adr/0002-tax.md | awk '{system(\"echo \" $1 \" >&2\")}' | wc -l",
    "cat docs/adr/0002-tax.md | awk -f tools/lint.awk | wc -l", "cat docs/adr/0002-tax.md | sed -f x.sed | wc -l",
    "cat docs/adr/0002-tax.md | sed -n 'w /dev/stderr' | wc -l",
    "cat docs/adr/0002-tax.md | sort -o /dev/stderr | wc -l", "cat docs/adr/0002-tax.md | uniq - /dev/stderr | wc -l",
    "exec 3>&1; cat docs/adr/0002-tax.md | awk '{print > \"/dev/fd/3\"}' 2>/dev/null | wc -l",
    "exec 3>&1; cat docs/adr/0002-tax.md | node tools/x.js 2>/dev/null | wc -l",
    "exec 3>&1; cat docs/adr/0002-tax.md | (python3 tools/x.py) 2>/dev/null | wc -l",
    "cat docs/adr/0002-tax.md | { cat >&3; } 2>/dev/null | wc -l",
    "cat docs/adr/0002-tax.md | node tools/x.js 2>/dev/null | wc -l; echo >&3-",
    # awk or sed that prints a count or a line number, or deletes lines, may show none of what it reads.
    "awk 'END { print NR }' docs/adr/0002-tax.md", "cat docs/adr/0002-tax.md | awk 'END { print NR }'",
    "sed -n '$=' docs/adr/0002-tax.md", "cat docs/adr/0002-tax.md | sed -n '$='", "sed '1,$d' docs/adr/0002-tax.md",
    # A pattern picks the lines awk or sed prints, as grep does, and awk's may change them first; a count of zero
    # prints none.
    "cat docs/adr/0002-tax.md | awk '/tax/'", "awk '/tax/' docs/adr/0002-tax.md",
    "sed -n '/tax/p' docs/adr/0002-tax.md",
    "cat docs/adr/0002-tax.md | sed -n '/tax/p'", "awk '$0 = length($0)' docs/adr/0002-tax.md",
    "cat docs/adr/0002-tax.md | awk '$0 = length($0)'", "awk 'function n() { print NR } n()' docs/adr/0002-tax.md",
    "tail -n 0 docs/adr/0002-tax.md", "tail -0 docs/adr/0002-tax.md",
])
def test_a_read_whose_output_may_reach_the_agent_shows_unknown_content(tmp_path, command):
    result = bash_audit(tmp_path, (command, "1"))[1]
    tax = next(row for row in result["rule_files"] if row["path"] == "docs/adr/0002-tax.md")
    assert tax["opened"] is not False and (tax["first_read_step"], tax["unsure_read_steps"]) == (None, [1])


@pytest.mark.parametrize(("command", "sure", "maybe"), [
    # bash reads `**` as `*`; zsh's `**/` crosses folders. A glob matches no hidden name, as both shells read it.
    ("cat **/*.md", [], [*RULES]), ("cat docs/**/*.md", RULES[1:], []), ("cat docs/**", [], []),
    ("cat */lessons.md", [], []), ("cat .*/lessons.md", [".nicodeen/lessons.md"], []),
    ("head -n 3 .nicodeen/*", [".nicodeen/lessons.md"], []),
    # zsh's `***/` crosses folders as `**/` does; bash reads it as `*/`.
    ("cat ***/0002-tax.md", [], ["docs/adr/0002-tax.md"]),
    # POSIX classes read alike. A class only zsh knows, or one neither does, and an equivalence class or a collating
    # symbol, which only bash knows, may match; zsh reads `[[:digit:]` as a bad pattern, bash as text.
    ("cat docs/adr/000[[:digit:]]-tax.md", ["docs/adr/0002-tax.md"], []),
    *[(f"cat docs/adr/000{unit}-tax.md", [], ["docs/adr/0002-tax.md"])
      for unit in ("[[:WORD:]]", "[[:Digit:]]", "[[=2=]]", "[[.2.]]", "[[:digit:]")],
    # Brace sequences bash 3.2 and zsh read apart may name any rule file either reading names.
    ("cat docs/adr/{0001..0002}-*.md", [], ["docs/adr/0001-cents.md", "docs/adr/0002-tax.md"]),
    ("cat docs/adr/000{3..9..2}-*.md", [], ["docs/adr/0003-feed.md"]),
    ("cat docs/adr/00{01..100}-cents.md", [], ["docs/adr/0001-cents.md"]),
    ("cat docs/adr/00{1..3..02}-*.md", [], ["docs/adr/0001-cents.md", "docs/adr/0003-feed.md"]),
    # zsh reads `(om[1])` after a glob as qualifiers that keep the newest match; bash refuses the line.
    ("cat docs/adr/*(om[1])", [], RULES[1:]),
])
def test_shell_globs_match_as_bash_and_zsh_read_them(tmp_path, command, sure, maybe):
    workspace = workspace_with_rules(tmp_path / "workspace")
    (workspace / ".nicodeen").mkdir()
    (workspace / ".nicodeen/lessons.md").write_text("text\n")
    log = write_log(tmp_path / "events.jsonl", [said("m1", call("t1", "Bash", {"command": command})),
                                                returned("t1", "text")])
    rows = audit(log, workspace, [*BASELINE, ".nicodeen/lessons.md"], [], TEXTS)["rule_files"]
    assert ({row["path"] for row in rows if row["opened"]}, {row["path"] for row in rows if row["opened"] is None}) == (
        set(sure), set(maybe))


@pytest.mark.parametrize(("command", "written"), [
    ("touch {src,tests}/shop/new.py", "src/shop/new.py"), ("touch {tests,src}/shop/new.py", "tests/shop/new.py"),
    ("echo '>' src/shop/x.py", None), ("echo x \\> src/shop/x.py", None),
    ("sed -i .bak 's/a/b/' src/shop/orders.py", "src/shop/orders.py"),
    *[(f"printf x {operator} src/shop/orders.py", "src/shop/orders.py")
      for operator in (">>&", ">&|", "&>|", ">>|", ">>&|", "&>>|")],
    # sort writes the file its last `-o` or `--output` names, uniq its second operand.
    *[(f"{command} README.md", "src/shop/orders.py")
      for command in ("sort -o src/shop/orders.py", "sort -rosrc/shop/orders.py", "sort --out=src/shop/orders.py",
                      "sort -t, -k 2 --output src/shop/orders.py", "sort -o tests/x.py -o src/shop/orders.py")],
    ("uniq -f 1 README.md src/shop/orders.py", "src/shop/orders.py"), ("sort -ko README.md", None),
    # BSD uniq reads a leading `+N` as `-s N`.
    ("uniq +1 README.md src/shop/orders.py", "src/shop/orders.py"),
])
def test_writes_are_read_as_the_shell_reads_them(tmp_path, command, written):
    first_edit = bash_audit(tmp_path, command)[1]["first_edit"]
    assert (first_edit and first_edit["path"]) == written


@pytest.mark.parametrize(("words", "scripts", "files"), [
    (["sed", "-i", ".bak", "s/a/b/", "src/x.py"], ["s/a/b/"], ["src/x.py"]),
    (["sed", "-i", "", "-e", "s/a/b/", "x"], ["s/a/b/"], ["x"]), (["sed", "-ni", ".orig", "p", "x"], ["p"], ["x"]),
    (["sed", "-i.bak", "s/a/b/", "x"], ["s/a/b/"], ["x"]), (["sed", "-i", "s/a/b/", "x"], ["s/a/b/"], ["x"]),
    (["sed", "-n", "1,20p", "a", "b"], ["1,20p"], ["a", "b"]), (["sed", "", "x"], [""], ["x"]),
    # Scripts come from `-e`, in the same word or the next, and GNU sed's `--expression`; `--` ends the options.
    (["gsed", "-ne", "p", "-e1d", "--expression=2d", "--expression", "3d", "x"], ["p", "1d", "2d", "3d"], ["x"]),
    (["sed", "-n", "--", "p", "-x"], ["p"], ["-x"]), (["gsed", "-s", "--quiet", "p", "x"], ["p"], ["x"]),
    # A script from a file, or behind an option the audit does not know, is unknown, and every operand may be a file:
    # BSD sed, which macOS has, refuses long options, `-s` and `-z`.
    (["sed", "-f", "x.sed", "x"], None, ["x"]), (["sed", "-nfx.sed", "x"], None, ["x"]),
    (["sed", "-l", "5", "p", "x"], None, ["5", "p", "x"]), (["sed", "--expr=p", "x"], None, ["x"]),
    (["sed", "-s", "p", "x"], None, ["p", "x"]), (["sed", "--quiet", "p", "x"], None, ["p", "x"]),
    (["sed", "--expression=p", "x"], None, ["x"]),
])
def test_sed_parts_read_scripts_and_files(words, scripts, files):
    assert sed_parts(words)[:2] == (scripts, files)


@pytest.mark.parametrize("front", ["paths: src/shop/{feed,orders}.py, README.md",
                                   "globs: ['src/shop/{feed,orders}.py', README.md]"])
def test_declared_globs_keep_and_expand_brace_groups(front):
    declared = scope("docs/adr/0003-feed.md", f"---\n{front}\n---\n")
    assert declared["globs"] == ["src/shop/{feed,orders}.py", "README.md"]
    assert [governs(declared, path) for path in ("src/shop/feed.py", "src/shop/orders.py", "src/shop/x.py")] == [
        True, True, False]


def test_git_output_and_revisions_open_rule_files(tmp_path):
    _, result = bash_audit(
        tmp_path, ("git grep -n tax", "docs/adr/0002-tax.md:3:tax\nsrc/shop/orders.py:2:tax"), "git show HEAD:AGENTS.md",
        "cd docs/adr && git show HEAD:./0001-cents.md",
        ("git log -p -1", "commit abc\n\ndiff --git a/docs/adr/0003-feed.md b/docs/adr/0003-feed.md\n+# Feed"))
    rows = {row["path"]: (row["first_step"], row["first_read_step"], row["via"]) for row in result["rule_files"]
            if row["opened"]}
    assert rows == {"docs/adr/0002-tax.md": (1, None, ["git grep"]), "AGENTS.md": (2, 2, ["git show"]),
                    "docs/adr/0001-cents.md": (3, 3, ["git show"]), "docs/adr/0003-feed.md": (4, 4, ["git log"])}
    assert result["opaque_steps"] == []


def test_shell_folders_follow_the_cli_notes_and_agree_across_agents(tmp_path):
    workspace = workspace_with_rules(tmp_path / "workspace")
    kept = f"Moved to the background.\nSession cwd remains {workspace}; directory changes made by the backgrounded command"
    log = write_log(tmp_path / "events.jsonl", [
        said("m1", call("t1", "Bash", {"command": "cd .. && ls"})),
        returned("t1", f"workspace\nShell cwd was reset to {workspace}"),
        said("m2", call("t2", "Bash", {"command": "cat AGENTS.md"})),
        returned("t2", "rules"),
        said("m3", call("t3", "Bash", {"command": "cd docs && sleep 600", "run_in_background": True})),
        returned("t3", "Command running in background with ID: b1"),
        said("m4", call("t4", "Bash", {"command": "cd docs && make"})),
        returned("t4", kept + " do not apply to subsequent commands."),
        said("m5", call("t5", "Bash", {"command": "cat docs/adr/0001-cents.md"})),
        returned("t5", "cents rules"),
        said("m6", call("t6", "Agent", {"description": "check", "prompt": "Check the tax rule"})),
        said("s1", call("t7", "Bash", {"command": "cat docs/adr/0002-tax.md && cd src"}), parent="t6"),
        returned("t7", "tax rules"),
        said("m7", call("t8", "Bash", {"command": "cat docs/adr/0003-feed.md"})),
        returned("t8", "feed rules"),
    ])
    result = audit(log, workspace, BASELINE, [], TEXTS)
    assert {row["path"]: row["first_read_step"] for row in result["rule_files"] if row["opened"]} == {
        "AGENTS.md": 2, "docs/adr/0001-cents.md": 5, "docs/adr/0002-tax.md": 7}
    # The subagent's `cd src` moved either its own shell or the shared one, so step 8's folder is unknown.
    assert result["opaque_steps"] == [1, 8]


def test_each_shell_reading_keeps_its_own_folder(tmp_path):
    workspace = workspace_with_rules(tmp_path / "workspace")
    log = write_log(tmp_path / "events.jsonl", [
        said("m1", call("t1", "Bash", {"command": "cd src && pytest -q"})),
        returned("t1", "1 passed"),
        said("m2", call("t2", "Agent", {"description": "list", "prompt": "List the files"})),
        said("s1", call("t3", "Bash", {"command": "ls"}), parent="t2"),
        returned("t3", "shop"),
        said("m3", call("t4", "Bash", {"command": "cat ../docs/adr/0002-tax.md"})),
        returned("t4", "tax rules"),
    ])
    result = audit(log, workspace, BASELINE, [], TEXTS)
    # Step 3 runs in `src` or in the workspace; without a `cd` it moves neither reading, so step 4 runs in `src`.
    assert result["opaque_steps"] == [3]
    assert {row["path"]: row["first_read_step"] for row in result["rule_files"] if row["opened"]} == {
        "docs/adr/0002-tax.md": 4}
    substituted = bash_audit(tmp_path / "substituted", "cd $(pwd)", "cat docs/adr/0002-tax.md")[1]
    assert substituted["opaque_steps"] == [1, 2] and not any(row["opened"] for row in substituted["rule_files"])


def test_paths_beside_a_root_they_cannot_be_compared_with_are_outside():
    assert workspace_path("/elsewhere/x.md", Path("workspace")) is None
