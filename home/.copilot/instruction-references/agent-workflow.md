---
title: How agents work with xuxife on this devbox (reporting, notifications, browser, knowledge audience)
keywords: [report format, reporting, status report, status table, table, html, html report, canvas, issue tracker, dashboard, mermaid, how to report, 汇报, 汇报格式, 表格, notify, notification, bark, agent-notify, telegram, phone push, human action, needs my approval, permit, approval, browser, integrated browser, login, sign in, microsoft.com login, corp login, browser guard, cli over mcp, mcp, helpdesk, carol, who is this for, knowledge audience, security incident, recall]
last_verified: 2026-12-23
sources: [hub session fdd8b037-2b67-4f99-b1c5-3d43a26e540c 2026-12-23, session 7a599e07-a70a-4cf6-b9b1-833a54bad2a8 2026-12-22 (WinterChimes issue-tracker canvas), ~/.copilot/extensions/xuxife-issue-tracker/extension.json]
freshness_days: 90
---

# How agents work with xuxife on this devbox

These are the working agreements that apply to every task, whatever the topic.
Topic runbooks (release, E2E, Kusto, IcM, pipelines) are listed in `tool-map.md`.

## Reporting: scale the format to the amount of information

Pick the lightest format that carries the information. A few facts or a short
status go straight into the reply as prose, a markdown table, or a small
Mermaid diagram. When there is more than fits comfortably in a reply (many rows,
several diagrams, a walkthrough), write a static HTML file in the session
`files/` folder and link it. When there is a lot and the user needs to act on
it (pick actions per item, track status over days), use a canvas.

The existing canvas for tracked issues is the user-level extension
`xuxife-issue-tracker` (`~/.copilot/extensions/xuxife-issue-tracker/`, boards
persisted in `~/.copilot/extension-data/xuxife-issue-tracker/<boardId>.json`;
the WinterChimes board is `winterchimes-917086037`). Reuse it with a new
`boardId` before building a new canvas. Because canvases render only in the
side panel, still state the key conclusion in the chat.

## Notifications: Bark only

Phone pushes go through `~/.local/bin/agent-notify` (Bark); Telegram is retired
and its MCP server was unregistered on 2026-12-23. Send one `-kind done` push
when a whole task finishes, and one `-kind input` push the moment you are
blocked on the user. Never push for progress or from subagents.

Treat these as human actions that need an immediate `-kind input` push rather
than waiting or working around them: a pipeline build or release stuck at an
approval, permit, or authorization checkpoint (never self-approve); a sign-in
only the user can do (browser `az login`, `amcp <server>-login`, VPN); and any
write that needs explicit approval (IcM, Teams posts, security-sensitive
permission changes). Pipeline specifics are in `1es-pipeline-governance.md`.

## Browser: no corporate sign-in

The VS Code integrated browser cannot sign in to the @microsoft.com account, so
Teams, ADO, IcM, Power BI, SharePoint, the Azure portal, eng.ms, and similar
pages only land on a login page. Use the CLI route instead (`amcp teams`,
`amcp ado` or `az`, `amcp icm`, `amcp powerbi`, `amcp kusto`, `amcp sharepoint`,
see `tool-map.md`). A `preToolUse` hook (`~/.copilot/hooks/browser-guard.py`)
enforces this by denying browser and `web_fetch` calls to those hosts;
`COPILOT_BROWSER_GUARD=off` disables it for one session if ever needed. Public
pages (learn.microsoft.com, GitHub, vendor docs) stay allowed.

## Tools: CLI preferred, not required

The user currently prefers CLIs (`amcp`, `gh`, `fx`, `~/.aks/bin/*`) over native
MCP tools because they keep the context small and are easy to discover with
`amcp search` and `amcp find`. It is a preference, not a rule: use an MCP tool
when it clearly fits better.

## Whose knowledge this is

The runbooks, router aliases, and hub state on this devbox serve xuxife
personally; they are written for his workflow, not as team documentation.
The AKS team's shared agents (for example the helpdesk service Carol built,
and aks-skills) are separate. When a piece of knowledge here becomes mature and
generally useful, propose merging it into helpdesk or another shared agent
rather than duplicating it silently. `~/repo/aks-skills` is raw material:
distill from it into a runbook here and cite it, but do not depend on it at
run time (its plugins are disabled on this devbox).

Knowledge tied to a single incident or security case (S360, CVE, red flags) is
not turned into a runbook. Find it with the `recall` skill (past sessions, hub
journal, memories) and the bound ADO work item; `icm-investigation.md` covers
the general flow.
