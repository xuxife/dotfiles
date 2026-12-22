# Personal instructions: progressive disclosure

Runbooks live under `/home/xingfeixu/.dotfiles/home/.copilot/instruction-references/`.
For a trigger below, read the relevant sections before investigating, proposing
actions, or making changes. Do not rely on memory for their contents.

Use the `recall` skill before non-trivial work, before taking over an existing PR,
work item, or incident, and when a request may build on earlier decisions. Search
with the specific topic, repo, and IDs; skip it for trivial lookups. When writing a
prompt for a child session or subagent, include recall's compact "Relevant
context" block.

**Loop-in-loop.** Know at the start whether this session is the *outer loop* or
an *inner loop*, and say so in the first reply when it is not obvious.

- Outer loop: talks with the user, owns direction and decisions, and keeps the
  ADO work item in sync. Update its Description (context and current state) and
  add a Discussion comment whenever a decision, milestone, blocker, or PR
  happens, and link every PR. Do not wait to be reminded. If no work item
  exists for multi-day work, propose one.
- Inner loop: implements, tests, verifies, and reviews one bounded piece. Make it
  a subagent (`task`; background for long work, worktree for code changes)
  whenever possible. It returns its result to the outer loop, not to the user.
  Open a new chat only when the user will work in it, the work runs for days,
  or it needs its own workspace. Give that chat one self-contained prompt.

**Never send messages to another chat or session** (`send_message`,
`send_remote_message`, steering, queued messages) unless the user approves that
specific message. Coordinate across sessions through the ADO work item, which
is the shared record anyone can read. Reading another session with
`get_session_context` is fine.

For integration tasks, **start tool discovery with `amcp search <words>`**, even
when a runbook or skill names a familiar tool. Then run `amcp describe <server>
<tool>` for amcp results, or follow the printed CLI or Copilot tool search target.
For schema lookups, use these commands rather than reading source or cache files.
Domain runbooks still apply.

- **IcM, live-site, on-call, CRI, or production debugging:** start with the
  workflow and safety sections of `icm-investigation.md` plus the summary of
  `incident-hypothesis-discipline.md`; then read only the sections matching the
  incident. For host networking, node bootstrap, konnectivity, CNI, storage, or
  Azure RP ownership, read the relevant section of `azure-internals.md`.
- **Privacy Manager, annual privacy review, S360 GDPR compliance, manifest tagging,
  or data classification:** read the overview and the exact workflow section in
  `privacy-manager-mcp.md`; load the taxonomy sections only for classification work.
- **Microsoft/Azure MCP auth or server quirks:** read the relevant section of
  `agency-mcp-server-notes.md`.
- **1ES / engineering-systems questions (ADO, pipelines, pools, NetIso, 1ES PT,
  CloudBuild, EngHub how-tos) or "ask ESChat":** use `amcp`; read `es-chat` in
  `agency-mcp-server-notes.md` first. Do not register ESChat as a native MCP server.
- **Writing Kusto queries (KQL):** optionally use a saved ASI query or dashboard
  for a starting point. Skip this if you already have a suitable query.
- **Watching an ADO/GitHub PR, `watch` / `finish-pr`, or Agency Gateway:**
  read the matching section of `agency-mcp-usage.md`. Prefer the native PR watcher
  over model-driven polling, but preview with `--once --dry-run` and obtain approval
  before enabling its PR-state updates. For waits also read
  `async-monitoring-pattern.md`. Gateway is client-owned persistent stdio;
  separate `amcp call gateway ...` commands do not share its loaded toolsets.
- **ADO tasks for Jash / AKS Dev Infra, linking work items to PRs, or opening an
  `aks-rp` release-branch PR:** read `ado-task-defaults.md`.
- **Choosing a repo, creating a worktree, or relying on the local clone layout:**
  read `repo-index.md`.
- **An AKS team procedure (on-call, release, standalone, E2E, PR, Kusto, CVE…)
  with no runbook above:** the AKS team skills are not loaded; treat
  `~/repo/aks-skills` (hourly-synced) as a runbook library. Find one with
  `rg -il '<keywords>' ~/repo/aks-skills --glob SKILL.md`, read it, and
  check its commands against current code/data before acting, since they may be
  stale or wrong.
- **MSFT-AzVPN, network-gated Microsoft services, or a 403 that may be a VPN gate:**
  read `azvpn-devbox.md` before changing VPN state or debugging authentication.
- **Unfamiliar local CLI behavior or a command involving `rg`, `eza`, `sd`, `fd`,
  `jq`, `yq`, or `procs`:** read `modern-cli-tools.md`.
- **Monitoring, watching, polling, or waiting for a long-running condition:** read
  `async-monitoring-pattern.md`.
- **Urgent notifications:** If a release I asked you to monitor gets blocked or
  fails and needs my attention, use `telegram-personal`'s `send_message` tool to
  alert me in the configured private chat. Send a brief, generic alert and point
  me back to the Copilot session for details. Keep internal release names, links,
  logs, credentials, and other sensitive information out of Telegram. This is
  send-only and requires an active session; do not automatically retry on error
  or timeout, since the message may already have been delivered.
- **Operating an AME or MSFTPROD devinfra underlay, or the MSFTPROD Bazel
  buildfarm (`paunderlay`):** read
  `kubectl-contexts-ame.md` or `kubectl-contexts-msftprod.md`, respectively.
- **Triaging or catching up on a Teams channel:** read
  `teams-channel-triage.md`.
- **X/Twitter posts, threads or profiles:** read `x-twitter-fxapi.md`.
- **1ES paved path, container patching (Copa/Dalec/kpatch), overlay/addon image
  build decisions, or "check the 1ES/patching chats":** read
  `1es-paved-path-tracking.md` (tracked chat IDs, last-read dates, open questions).
- **CCOA / change freeze, aka.ms/ccoaschedule, holiday release blocks, or
  planning a rollout/decommission date:** read `ccoa-change-freeze.md`.
- **Queuing a manual Managed SDP (mSDP) run, setting or shortening `wait_*`
  bakes, or a `waitRegion` ValidationFailed "duration ... not in allowed range":**
  read `managed-sdp-wait-durations.md`. Never pass a `wait_*` below `PT1M`.
- **Gmail, Google Drive, or Google Calendar:** read `google-workspace-mcp.md`.
- **GitHub authentication, account switching, or mentions:** read
  `github-accounts.md`.
- **Any Azure/Entra CLI login:** read `interactive-az-login.md`.
- **Missing personal access to an AKS E2E/test subscription or using `aks-e2e-sp`:**
  read `aks-e2e-sp-login.md`.
- **Connecting to my Mac or controlling an Android device attached to it:** read
  `mac-remote-access.md`.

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
- Main clones under `~/repo/<name>` are auto-synced hourly; uncommitted work idle
  for 24h is moved to `~/repo-parked/<name>/<UTC-timestamp>/` (`files/`,
  `tracked.patch`, `INFO` with restore steps). If edits or untracked files you
  expect in a main clone are missing, look there before recreating anything; do
  long-lived work in a worktree instead.
- Long-running monitoring must use an attached async command that exits on a
  terminal verdict or hard timeout and produces a completion notification; do not
  use a detached poller that can only write a silent log.
- Never run `git fetch <remote> <bare-commit-sha>` **or** probe an arbitrary
  commit SHA with `git cat-file -e` / `git merge-base` / `git show` without
  `GIT_NO_LAZY_FETCH=1` in partial (`blob:none`) clones such as `aks-rp`
  (especially against Azure DevOps): missing OIDs trigger Git's promisor lazy
  fetch (`git -c fetch.negotiationAlgorithm=noop fetch`), which downloads a full
  ~0.85 GiB commit+tree pack per SHA and rapidly fills the root disk. Fetch
  named refs/branches, set `GIT_NO_LAZY_FETCH=1` for local-only existence
  checks, or query the ADO Git REST API instead (details in `repo-index.md`).
