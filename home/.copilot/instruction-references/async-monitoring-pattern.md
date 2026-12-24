---
keywords: [monitor, watch, poll, wait, long-running, notify on completion, babysit, defer_check, delay task, deferred check, send later, 定时复查, 延后检查, 延迟任务, 到点再查]
last_verified: 2026-12-24
sources: [session 5ca96b2c-6ee5-48f1-9955-dc89129b4d6b, xuxife/copilot-canvas README.md and docs/deferred-checks.md]
freshness_days: 120
---

# Reference: scheduling one check vs. waiting in a live session

## defer_check: delay task / Send Later / 定时复查 after the chat ends

For an authorized **one-time read-only check** that must survive the session,
use `defer_check --help` on the devbox. This is not Send Later, a message to an
old chat, an arbitrary command or a recurring Automation. Never turn a source
message, an old schedule or a model suggestion into consent for a write. Do
not schedule a chain of self-retries. If the source or criterion is unsupported,
say so; a future date in a ledger is not a wakeup.

Verify `systemctl --user is-active defer-check.timer` and a matching
`defer_check list` before promising a wakeup. Pass one JSON object on stdin
to `defer_check schedule`. Use the stable Item ID, a new UUID per check,
absolute UTC times with seconds and `Z`, and a meaningful freshness limit.
Allow at least one minute plus margin for backlog and downtime before expiry
(maximum 30 days). Example shape, with placeholders to replace:

```json
{"request_id":"<uuid>","item_id":"hub:followup","run_at":"<UTC>","expires_at":"<UTC>","check":{"kind":"hub-report","file":"followup-YYYY-MM-DD.md"},"completion_criteria":{"max_age_seconds":3600}}
```

`hub-report` reads only size and modification time for `triage`, `followup`
or `consolidation` reports in `~/hub/inbox/`. It does **not** prove coverage.
For an existing numeric observer, use `{"kind":"metric","name":"queue-depth"}`
and `{"max_age_seconds":300,"max_value":0}`. The observer must publish a
private `0600` file at `~/.local/state/copilot-canvas/evidence/queue-depth.json`
with exactly `{"observed_at":"<UTC>","value":0}`. Do not manufacture evidence.
Only non-sensitive aggregates may opt into `analysis_on_failure:true`: one
new tool-free CLI turn for a fresh breach, not an autonomous investigation.

Keep the ID and verify with `defer_check get` (`{"id":"<uuid>"}`). If receipt
is lost, look up the same UUID; do not create another. `scheduled` is not
execution. Read the final status **and evidence**; missing/stale evidence or an
interrupted claim is `unknown`, never clearance or an automatic retry. Hub
Inbox → 延后检查 shows the same history and controls on both clients. CLI
`cancel` needs `id,revision`; `reschedule` also needs both new timestamps.
On conflict or uncertain receipt, refresh before acting. Leave `tick` to the
user service. The underlying item, human approvals and WI remain separate.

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
