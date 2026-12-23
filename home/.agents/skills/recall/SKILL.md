---
name: recall
description: Read-only retrieval of what xuxife and past agent sessions already know about a topic, repo, PR, incident ID, or keyword set, returned as a compact sourced "Relevant context" block (≤ ~15 lines, every line cited). It searches past Copilot sessions (session_store_sql, local FTS5 plus cloud metadata, which also covers Mac sessions), ~/hub/state (ledger, journal), the instruction-references runbooks, and the Copilot memories in context. Use it before writing a prompt for a child session or subagent, when starting work on something that has likely come up before, and whenever the user asks "我们之前怎么做的 / 上次结论是什么 / what did we learn about X / have we seen this before / recall X / 回忆一下". Prefer it over ad-hoc session_store_sql searches whenever the goal is prior context rather than a one-off statistic.
keywords: [recall, what did we decide, before, last time, prior decision, 之前, 上次, 回忆]
last_verified: 2026-12-22
freshness_days: 90
---

# Recall

The user's knowledge is spread over four layers that do not talk to each other:
Copilot Memory (one-line facts, only recent ones injected), runbooks in
`~/.dotfiles/home/.copilot/instruction-references/`, the hub state files in
`~/hub/state/`, and the past-session store. Each layer alone misses things.
This skill reads all four for one topic and hands back a short block that a
person or a child agent can trust because every line says where it came from.

It is strictly read-only: do not edit files, store or vote memories, or write to
any external system while recalling. If you notice something worth persisting,
mention it in the `Gaps` line instead; the weekly consolidation decides.

## Inputs

A topic in plain words, optionally a repo (e.g. `aks-rp`, `xuxife/vscode-agent-ios`),
IDs (PR, work item, build, incident) and a window. Turn it into 3–6 search
keywords: the distinctive nouns and identifiers, not generic words like
`notify`, `fix`, or `error`, which match everything. Default window is 30 days;
widen to 90 only when 30 days finds nothing useful.

## Steps

Run the independent steps in parallel where you can.

**1. Local session text (FTS5).** `session_store_sql` with `source: "local"`
(SQLite syntax; `INTERVAL`/`ILIKE` are unavailable there). Quote phrases and
combine with `AND`/`OR`; a bad FTS expression errors, so simplify and retry
rather than giving up.

```sql
SELECT s.id, substr(s.updated_at,1,10) AS day, s.repository,
       substr(s.summary,1,70) AS summary, si.source_type,
       snippet(search_index,0,'[',']','…',14) AS snip
FROM search_index si JOIN sessions s ON s.id = si.session_id
WHERE search_index MATCH '"managed sdp" AND (wait OR PT1M)'
  AND substr(s.updated_at,1,10) >= date('now','-30 days')
ORDER BY bm25(search_index) LIMIT 15
```

Many hits come from one session; keep the best one or two per session.
Snippets from `checkpoint_*` and assistant turns usually carry the conclusion;
prefer them over user turns. When a session looks central, read its latest
checkpoint (`checkpoints` table: `overview`, `work_done`, `next_steps`) to get
the final outcome rather than an intermediate guess.

**2. Cloud session metadata.** The cloud store also holds sessions from other
machines (the Mac) and coding-agent tasks. Query views only, time-bounded,
narrow columns, DuckDB syntax:

```sql
SELECT s.id, s.task_id, s.repository, s.cwd, s.agent_name,
       s.updated_at, substr(s.summary,1,80) AS summary
FROM sessions s
WHERE s.updated_at > now() - INTERVAL '30 days'
  AND (s.repository ILIKE '%vscode-agent-ios%' OR s.summary ILIKE '%bark%')
ORDER BY s.updated_at DESC LIMIT 10
```

For a promising cloud-only session, pull its checkpoints
(`checkpoints WHERE session_id = ...`) or, if none, the last few `turns`
(`assistant_response`, truncated with `substr`). For PRs or work items, try
`session_refs` exact matches (`ref_type`, `ref_value`) before text search.
The tool warns that the local fallback failed for DuckDB syntax; that is
expected because step 1 already covered local rows.

**3. Files.** Run the bundled script with the keywords:

```bash
~/.agents/skills/recall/scripts/recall-files.sh "managed sdp" wait_ PT1M
```

It searches `~/hub/state/` (tasks ledger, journal, automations) and the
instruction references, ranks files by how many keywords they match, and
prints `path:line:` hits. Open the top file at those lines if you need the
exact rule. A runbook that already covers the topic is the most authoritative
source; say so and point to it rather than paraphrasing it at length.

**4. Copilot memories.** You cannot query Copilot Memory; you can only read
the memories injected into your context. Scan them for the topic and cite a
match as `Copilot Memory "<subject>"`. If an injected memory conflicts with a
newer session or runbook, report the conflict instead of choosing silently.

## Output

Return exactly one block, at most about 15 lines, newest and most decisive
facts first. Each line is one conclusion or fact, then its source(s). Facts,
not narration: state the rule, outcome, or current status, with dates when
they matter.

```
Relevant context — <topic> (recall <YYYY-MM-DD>, window 30d)
- <fact or conclusion>. [<source>]
- ...
Open/unknown: <what is unresolved, conflicting, or not found; omit if nothing>
```

Source formats, so a reader can jump straight there:

- past session: `session <full-id> <YYYY-MM-DD>` (add `/ <repo>` if helpful);
  the full id works with `/resume` when the session still exists locally
- file: absolute or `~`-relative `path:line`
- memory: `Copilot Memory "<subject>"`
- PR / work item / build: the URL or `owner/repo#N`

Leave out anything you cannot source. Do not copy secrets, tokens, customer
data, or incident contents into the block; cite the ID or link instead. If all
four layers come up empty, say so in one line together with the keywords and
window searched, so the caller knows recall ran and found nothing.
