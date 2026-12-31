---
keywords: [monitor, watch, poll, wait, long-running, notify on completion, babysit, defer_check, delay task, deferred check, send later, 定时复查, 延后检查, 延迟任务, 到点再查]
last_verified: 2026-12-30
sources: [~/hub/docs/inbound.md Commitments, ~/hub/state/journal.md 2026-12-30]
freshness_days: 120
---

# Reference: scheduling one check vs. waiting in a live session

## Waits that must outlive the chat (delay task / Send Later / 定时复查)

`defer_check` was retired on 2026-12-30: it never ran a real check, its
`hub-report` kind read a directory that no longer exists, and its `metric` kind
had no observer. Do not look for it or rebuild it.

The pain it aimed at is still real. Attached async monitoring (next section)
works only while the session stays alive, and sessions are short-lived: they are
stopped, cancelled, archived, or lost with the host. A wait that must outlive
the chat needs a durable record, an executor that is not a session, and a
channel that reaches the user without one. The design is "Commitments" (PR,
build and date subjects inside the one inbound source system; Hub Inbox card
plus Bark; the follow-up is a new session started from the card) in
`~/hub/docs/inbound.md`. Until it ships, choose by how long the wait is:

- The session will stay and the wait is short: use the attached script below.
- Replies in a Teams thread or chat, a mail conversation, or a work item:
  `source-watch add <ref>` is durable today.
- Anything else that must outlive the chat: say plainly that nothing will wake
  anyone, put a ledger row with the date and the exact check, and ask whether a
  recurring Automation is wanted (it costs an LLM run per tick; Send Later was
  disabled on this host on 2026-12-30, so one-time automations are unavailable).
- Never queue a message to an old chat, and never treat a ledger date as a wakeup.

## Attached monitoring while this session stays live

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
