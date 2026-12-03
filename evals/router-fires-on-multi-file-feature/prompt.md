---
description: A new service spanning several files should start the Forge router.
tags: [triggers]
max_turns: 12
allowed_tools: [Read, Glob, Grep, Skill]
---

In this empty folder, build a small Flask API: user sign-up and login with hashed passwords, per-user rate limits that answer 429 with a Retry-After header, and tests for each part.
