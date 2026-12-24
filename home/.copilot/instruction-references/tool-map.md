---
keywords: [tool map, which tool, tool by scenario, tools for release, tools for icm, tools for kusto, broken tools, tool health, what works]
last_verified: 2026-12-23
freshness_days: 30
sources: [hub session fdd8b037 tool-health-2026-12-23 (58 integrations probed)]
---

# Tool map by scenario

Start with `amcp search <task>` and follow `amcp describe <server> <tool>`.
Browse `amcp inventory [server]` for MCP, CLI, recipe and native routes; the
table below is a scenario guide, not a live health check. `amcp <server>` in
the table means a search scope (`amcp search --server <server> <task>`),
not a literal command. Corp-login web pages (Teams,
Power BI, ADO UI) cannot be opened in the VS Code browser; use amcp or CLIs.

| Scenario | Use | Runbook |
| --- | --- | --- |
| Release, EV2, Managed SDP, rollback | `amcp ev2`, `amcp safefly`, `amcp change-ledger` (VPN), `amcp ado` (pipelines/builds), recipe `amcp ev2-rollout` | `ev2-release.md`, `managed-sdp-wait-durations.md`, `ccoa-change-freeze.md` |
| IcM, on-call, CRI, live-site | `amcp icm`, `amcp smart-dri`, `amcp kusto`, recipe `amcp icm-link`; `az` and `kubectl` for read-only checks | `icm-investigation.md` (queues, harness CLIs `~/.aks/bin/aks-harness-icm`, `context-sync` TSGs), `incident-hypothesis-discipline.md`, `azure-internals.md` |
| ASI / Azure Service Insights | `amcp inventory asi`: search saved definitions and fetch KQL via MCP; authoring, publishing and pinned CLI version checks via CLI help | `agency-mcp-usage.md#asi` |
| Kusto / KQL | `amcp kusto` (execution, live schema); `amcp describe kusto schema-guide` (offline), saved ASI queries, `amcp bluebird` code search, datapedia | `kusto-devinfra.md`, `kusto-queries.md` (verified templates) |
| ADO work items, PRs, pipelines | `amcp ado` (`-- --org msazure`), `amcp watch` / `finish-pr`, `amcp bluebird` (code/wiki search), `azureauth` for raw REST, recipe `amcp ado-bug` | `ado-pr-lifecycle.md`, `ado-task-defaults.md`, `agency-mcp-usage.md`, `1es-pipeline-governance.md` (MerlinBot disable, approval/permit = human action) |
| E2E, standalone, underlay | `amcp ado` (builds/logs), `amcp kusto` (akse2e), `kubectl --context msfteastus` | `e2e-investigation.md` (incl. flaky tests, e2e-flake-steward), `standalone-lifecycle.md`, `kubectl-contexts-*.md` |
| Teams, mail, calendar, docs | `amcp teams`, `amcp mail`, `amcp calendar`, `amcp m365-copilot`, `amcp sharepoint` / `onedrive` / `word`, `amcp graph`, `amcp m365-user` | `teams-channel-triage.md`, `teams-helpdesk.md` |
| Security, S360, CVE, privacy | `amcp s360-breeze`, `amcp s360-compliance`, `amcp dvdr`, `amcp security-context` (VPN), `amcp privacy-review`, `amcp service-tree`, recipe `amcp s360-untag`; per-incident knowledge via the `recall` skill and the bound work item | `icm-investigation.md` (Security section), `privacy-manager-mcp.md` |
| Engineering systems (1ES, NetIso, CloudBuild) | `amcp es-chat`, `amcp enghub` (VPN), `amcp cloudbuild` | `1es-pipeline-governance.md` (NetIso, MerlinBot), `agency-mcp-server-notes.md`, `1es-paved-path-tracking.md` |
| GitHub | `gh` (account by org) | `github-accounts.md` |
| Personal (Gmail, Drive, X, phone) | google-workspace MCP, `fx`, `agent-notify` (Bark; Telegram retired) | `google-workspace-mcp.md`, `x-twitter-fxapi.md`, `agent-workflow.md` |

## Not working (2026-12-23)

Check `agency-mcp-server-notes.md` before retrying these.

| Tool | State | What it needs |
| --- | --- | --- |
| `atlas` | upstream returns "Server not initialized" | nothing local; wait for upstream |
| `geneva-monitoring` | calls time out waiting on auth | no known fix; use `amcp kusto` on the Geneva-backed tables instead |
| `geneva-actions`, `dgrep` | not signed in | a dSTS / browser sign-in by the user |
| `datapedia` | `login-required` | the user runs `amcp datapedia-login` (opens a browser) |
| `kubectl` legacy `aks-pipelines-*`, `dev-australiaeast`, `testaustralia`, `test-*`, `prodeastus` contexts | API unreachable (`hub`, `devwestus2` already deleted 2026-12-23) | treat as stale; the `msft*` underlay contexts are the live ones |
| `fx` profile lookups | 404 upstream | posts and threads still work |

If `amcp` reports `consent-required` for a server that worked before, delete
that server's entry in `~/.local/agency/amcp_header_auth.json` (a 6-hour
negative cache) and retry once. Only an exit code 3 with an `azureauth`
command needs the user.

## Browser guard

A `preToolUse` hook (`home/.copilot/hooks/browser-guard.py`, hosts in `browser-guard.json`) denies web_fetch and integrated-browser tools on corp-login hosts (Teams, ADO, IcM, SharePoint/Office, Power BI, Kusto, Azure portal, eng.ms, login.microsoftonline.com), because that browser cannot sign in to the @microsoft.com account.
Use the CLI route from the table above instead; public docs (learn.microsoft.com, GitHub, localhost) stay allowed, and bash/curl/amcp are never inspected.
Decisions are logged to `~/.local/state/copilot-browser-guard/decisions.jsonl`; `COPILOT_BROWSER_GUARD=shadow` logs without denying and `=off` disables it.
