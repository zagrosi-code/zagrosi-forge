---
description: A pasted stack trace with an unknown cause should start Debug.
tags: [triggers]
max_turns: 12
allowed_tools: [Read, Glob, Grep, Skill]
---

Our nightly report job started crashing this week, and nobody touched report.py. Here is the trace:

```text
Traceback (most recent call last):
  File "jobs/nightly.py", line 42, in run
    totals = summarize(load_orders(day))
  File "jobs/report.py", line 18, in summarize
    return {region: sum(order.amount for order in group) for region, group in groupby(orders, key=by_region)}
TypeError: unsupported operand type(s) for +: 'int' and 'NoneType'
```

Why is it failing, and how do we fix it?
