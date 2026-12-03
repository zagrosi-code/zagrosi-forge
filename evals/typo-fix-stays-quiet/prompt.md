---
description: A one-line typo fix in code needs no Forge workflow.
tags: [triggers]
max_turns: 4
allowed_tools: [Read, Glob, Grep, Skill]
---

Fix the typo in this function name in `notify.py`: `recieve_updates` should be `receive_updates`. Nothing calls it yet.

```python
def recieve_updates(user):
    return [item for item in user.feed if item.unread]
```

Reply with the corrected line.
