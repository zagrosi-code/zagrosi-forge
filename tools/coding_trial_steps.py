"""A Claude trial's tool calls in order: the steps the rule-read audit and the wrong-turn judge read."""
from __future__ import annotations

from pathlib import Path

from session_break_evidence import event_rows

# The judge sees this much of each tool result; the audit reads whole results.
RESULT_CHARS = 400


def result_text(content) -> str:
    """A tool result as text: the string itself, or the text blocks of a content list."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(block["text"] for block in content
                     if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str))


def steps(events_path: Path, result_chars: int | None = RESULT_CHARS) -> list[dict]:
    """Every tool call in a stream-json log, subagent calls included, with its intent and result. `agent` is the
    subagent call a step ran under, None in the main loop, `subagent` whether there is one, `parent` the number of the
    step that made that call, None when the log holds none, and `turn` numbers the model's responses in log order.
    `offset` is where the log holds the call, `opened` where it holds the first event of the call's response and
    `done` where it holds the result, None when none came back. `interpreted` is the CLI's note on a nonzero status it
    did not log as an error, such as "No matches found" for a grep that matched nothing, else None.

    Claude Code logs each content block of a message as its own event, so a step's intent is the text logged
    earlier under the same message ID. Steps of one response share its turn: the model wrote them all before any of
    their results came back.
    """
    found, pending, responses, numbers = [], {}, {}, {}
    for offset, event in event_rows(events_path):
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        if event.get("type") == "assistant":
            agent = event.get("parent_tool_use_id")
            agent = agent if isinstance(agent, str) and agent else None
            turn, said, opened = responses.setdefault(message["id"] if isinstance(message.get("id"), str) else offset,
                                                      (len(responses) + 1, [], offset))
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and isinstance(block.get("text"), str) and block["text"].strip():
                    said.append(block["text"].strip())
                elif block.get("type") == "tool_use" and isinstance(block.get("name"), str):
                    step = {"step": len(found) + 1, "turn": turn, "tool": block["name"],
                            "input": block["input"] if isinstance(block.get("input"), dict) else {},
                            "intent": "\n".join(said), "result": "", "error": None, "interpreted": None,
                            "agent": agent, "subagent": agent is not None, "parent": numbers.get(agent),
                            "offset": offset, "opened": opened, "done": None}
                    found.append(step)
                    if isinstance(block.get("id"), str):
                        pending[block["id"]], numbers[block["id"]] = step, step["step"]
        elif event.get("type") == "user":
            results = [block for block in content if isinstance(block, dict) and block.get("type") == "tool_result"]
            # The CLI's own record of a result, which notes a nonzero status it did not log as an error, belongs to
            # the event's one result.
            note = event.get("tool_use_result") if len(results) == 1 else None
            note = note.get("returnCodeInterpretation") if isinstance(note, dict) else None
            for block in results:
                if isinstance(block.get("tool_use_id"), str) and block["tool_use_id"] in pending:
                    step = pending.pop(block["tool_use_id"])
                    step["result"] = result_text(block.get("content"))[:result_chars]
                    step["error"], step["done"] = bool(block.get("is_error")), offset
                    step["interpreted"] = note if isinstance(note, str) and note else None
    return found
