# Personal instructions: progressive disclosure

Runbooks live under `/home/xingfeixu/.dotfiles/home/.copilot/instruction-references/`
and personal skills under `~/.agents/skills/`. Before investigating, proposing
actions, or making changes in a covered area, read the relevant runbook sections;
do not rely on memory for their contents.

**Routing.** A `userPromptSubmitted` hook runs the knowledge router on each prompt
and injects a `Knowledge router` reminder listing the matching runbooks, skills,
tools, hub journal lines, and past sessions, each with its next command. Treat
those hits as your starting point: open the runbook or skill it names before
acting. When there is no reminder, or the task shifts, run `amcp find <words>`
yourself (`--json` for machine use). Results labelled `aks:` come from
`~/repo/aks-skills`; use them only as a last-resort reference and check their
commands against current code and data.

Use the `recall` skill before non-trivial work, before taking over an existing PR,
work item, or incident, and when a request may build on earlier decisions. Search
with the specific topic, repo, and IDs; skip it for trivial lookups. When writing a
prompt for a child session or subagent, include recall's compact "Relevant
context" block and the router hits that apply.

**Loop-in-loop.** Know at the start whether this session is the *outer loop* or
an *inner loop*, and say so in the first reply when it is not obvious.

- Outer loop: talks with the user, owns direction and decisions, and keeps the
  ADO work item in sync. Write only what is in that item's own scope: keep its
  Description as the current state, link the PRs that implement it, and add a
  Discussion comment only for a decision the user made, a real blocker, or the
  item's outcome. No routine progress or intermediate status, and fewer still
  on a User Story or Feature. Related but separate work (another person's
  issue, a side PR) never goes on the item just because the chat is bound to
  it; track it in its own item or `~/hub/state/tasks.md`. If no work item
  exists for multi-day work, propose one.
- Inner loop: implements, tests, verifies, and reviews one bounded piece. Make it
  a subagent (`task`; background for long work, worktree for code changes)
  whenever possible. It returns its result to the outer loop, not to the user.
  Open a new chat only when the user will work in it, the work runs for days,
  or it needs its own workspace. Give that chat one self-contained prompt,
  starting with `Work item: <url>` when there is one, and add the chat to the
  item's Chats line (`~/hub/docs/harness.md`).

**Never send messages to another chat or session** (`send_message`,
`send_remote_message`, steering, queued messages) unless the user approves that
specific message. Coordinate across sessions through the ADO work item, which
is the shared record anyone can read. Reading another session with
`get_session_context` is fine.

**Shared state in `~/hub`.** Every chat on this devbox writes to the same
record; no chat has to go through the Hub chat. When work here will outlive
this chat (waiting days, monitoring, a hand-off), add one short row to
`~/hub/state/tasks.md` and close it when the work ends. When only the user can
take the next step and they may not see it in this chat, add an item to the Hub
Inbox (canvas `xuxife-hub-inbox`, board `hub-inbox`). When closed work taught something
reusable, add one dated line to `~/hub/state/journal.md`. Skip all three for
work that finishes in this chat. Formats and commit rules are in
`agent-workflow.md` § Shared Hub state.

For integration tasks, **start tool discovery with `amcp search <words>`**, even
when a runbook or skill names a familiar tool. `amcp inventory [server]` browses
all managed providers without probing. Run the printed `amcp describe <server>
<tool>` for **every** kind of result. Only MCP tools use `amcp call`; follow the
described CLI, recipe or native Copilot tool_search handoff otherwise. Discovery
is not approval. Inspect schemas this way rather than reading source or caches.
Domain runbooks still apply.

If routing is unavailable, these runbooks cover the high-risk areas:
`icm-investigation.md` + `incident-hypothesis-discipline.md` (IcM, CRI, on-call,
live-site), `managed-sdp-wait-durations.md` (manual mSDP runs, `wait_*`),
`ccoa-change-freeze.md` (freeze, rollout dates), `privacy-manager-mcp.md`,
`interactive-az-login.md` (any `az login`), `github-accounts.md`, `repo-index.md`
(repos, worktrees, clone layout), `async-monitoring-pattern.md` (any wait), and
`agent-workflow.md` (report format, Bark, human actions, no corp-login browser).

**Urgent notifications:** Bark (`~/.local/bin/agent-notify`) is the only phone
channel; Telegram is retired. If something I asked you to monitor gets blocked
or fails, or a pipeline build sits at an approval, permit, or authorization
checkpoint, that is a human action: send
`agent-notify say -kind input "<one sentence>"` right away instead of waiting,
and never try to approve it yourself. Keep secrets and credentials out of the
push, and do not retry automatically on error.

Safety-critical rules stay always active:

- Never write to an IcM without explicit approval for that exact write. Draft the
  complete text, show the target incident, ask for approval, and stop. Approval for
  one write or incident does not cover another.
- Never test or discover an IcM write API against a live incident; API-posted
  discussion entries are effectively irreversible.
- For incident investigation, read the incident and existing human/automation
  discussion before doing new telemetry work, and distinguish confirmed,
  suspected, and disproven hypotheses.
- Never guess an `amcp` tool name. Discover it first; inspect its schema with
  `amcp describe` or `amcp tools <server> --full` for nontrivial arguments.
  Probe multiple servers serially, not in parallel.
- Before a Privacy Manager or S360 write, read the current state and the relevant
  write caveats from the reference; never probe accepted values by writing.
- On this devbox, use normal interactive browser login for `az login`; never use
  `--use-device-code`.
- Never pass a Managed SDP `wait_*` below `PT1M`.
- Every repo used more than once has a main clone at `~/repo/<name>`, kept on
  the latest default branch. Investigations read the main clone directly; any
  edit, commit or branch switch happens only in a worktree at
  `~/repo/<name>.worktrees/<topic>`, never in the main clone. `repo-index.md`
  says what each repo is for; add a row when you clone a new one.
- Main clones under `~/repo/<name>` are auto-synced hourly; uncommitted work idle
  for 24h is moved to `~/repo-parked/<name>/<UTC-timestamp>/` (`files/`,
  `tracked.patch`, `INFO` with restore steps). If edits or untracked files you
  expect in a main clone are missing, look there before recreating anything; do
  long-lived work in a worktree instead.
- Never run `git fetch <remote> <bare-commit-sha>` **or** probe an arbitrary
  commit SHA with `git cat-file -e` / `git merge-base` / `git show` without
  `GIT_NO_LAZY_FETCH=1` in partial (`blob:none`) clones such as `aks-rp`
  (especially against Azure DevOps): missing OIDs trigger Git's promisor lazy
  fetch, which downloads a ~0.85 GiB commit+tree pack per SHA and rapidly fills
  the root disk. Fetch named refs, set `GIT_NO_LAZY_FETCH=1` for local-only
  checks, or query the ADO Git REST API instead (details in `repo-index.md`).
