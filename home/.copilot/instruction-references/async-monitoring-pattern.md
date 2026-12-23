---
keywords: [monitor, watch, poll, wait, long-running, notify on completion, babysit]
last_verified: 2026-10-28
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 120
---

# Reference: prefer self-notifying async waits over detached polling

For an **ADO/GitHub PR**, prefer `agency watch finish-pr` over a hand-written
model-driven polling loop. Read the PR-watching section of `agency-mcp-usage.md`
first: start with `--once --dry-run`, and get approval before writable watcher
behavior such as policy requeues or branch updates. The native watcher still
needs the attached async execution, hard timeout and terminal reporting below.
It is not a generic watcher for standalone builds, releases, or unrelated URLs.

When I ask you to "monitor", "watch", "poll", "keep an eye on", or "wait for"
something long-running (a CI build, a rollout, a job, a URL becoming healthy,
a file appearing, a condition on a cluster), **do not** fire off a detached
`nohup ... &` process that only writes to a log file. A detached process cannot
wake you up — it forces me to come back and ask "any update?" so you can go read
the log. That defeats the point.

## The pattern to use instead

Write a script that **polls until it reaches a terminal verdict, then exits**,
and run it as an **async (attached) command** (the kind that sends you a
completion notification when it finishes). When it exits, the runtime delivers a
`<system_notification>` as a new turn — that wakes you automatically, with no
message from me. You then read the verdict and report.

Concretely:

1. **Encode terminal conditions in the script.** It should `exit` as soon as it
   can decide — success, failure, or timeout — not run forever. Use distinct
   exit codes (e.g. `0` = ok, `2` = problem, `3` = timeout) and write a short
   human-readable verdict + any evidence to a file (e.g.
   `/tmp/<thing>-verdict.txt`, plus a sample/log snippet) before exiting.
2. **Always include a hard timeout** (a bounded poll count) so it can never hang
   forever and always produces a notification.
3. **Run it async, not detached.** Detached (`detach: true`) survives session
   shutdown but does **not** reliably notify you. Async attached does notify on
   completion — that is the whole point here. Use a short `initial_wait` so you
   hand control back to me immediately while it keeps polling in the background.
4. **On the completion notification, read the verdict file and report.** Don't
   re-run the work; just surface the result.
5. Keep a tail-able progress log too (nice for a manual peek), but the verdict
   file + exit code is the source of truth.

## Why

- Detached + log file  → silent; requires me to prompt you → slow, manual.
- Async + exit-on-verdict → self-notifying; you come back on your own.

So: **make the wait end itself and announce itself.** If a task is genuinely
open-ended with no terminal condition, say so and propose a checkpoint interval
rather than spinning forever.
