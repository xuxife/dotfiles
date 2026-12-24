---
keywords: [agency mcp server list, which mcp server, server catalog]
last_verified: 2026-12-22
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 120
---

# Reference: Agency MCP server catalog

For the current list use `amcp inventory` (Agency commands plus directly managed
servers, CLI, recipes and native targets). `amcp inventory <server>` lists known
operations; `amcp tools <server>` probes an MCP listing. The historical snapshot
below predates the addition of ASI; see [ASI](agency-mcp-usage.md#asi).
**2026-11-30 audit, Agency 2026.11.26.4: 39 Agency servers + 8 native amcp servers
(same 47 entry points as 2026-10-28; nothing added or removed). 46 list tools,
1237 tools total.** The table counts below are current discovery counts, not a
promise that every backend or tool is usable. Atlas still rejects the initialized
notification, so it lists no tools; Geneva Monitoring calls still hang on its
user-auth path; Geneva Actions and DGrep need an interactive sign-in. Datapedia
works after `amcp datapedia-login`. See the current audit in the server notes.

The historical **2026-08-17** survey measured 39/39 working entries, 871 tools;
that earlier result must not override current failures. Three services
(`enghub`, `change-ledger`, `security-context`) sit behind a **network gate (VPN
required)**, not a permissions problem — connect AzVPN (`personal-azvpn-devbox`)
and they work; their rows say so. Probe servers **serially**; parallel probes
produce false 403s. Re-measure with `~/azvpn/amcp-survey.sh`.

Eight servers are **not** in this table because they are handled inside `amcp`
rather than proxied through `agency mcp`:

| Native server | Tools | What it is |
|---|---|---|
| `datapedia` | 5 | Kusto data catalog (DataDoctor) |
| `eagleai` | 2 | Azure networking diagnostics — **needs MSFT-AzVPN** |
| `privacy-review` | 55 | **Privacy Manager** — the annual privacy review questionnaire |
| `s360-compliance` | 8 | The **vnext.s360 Compliance blade** backend — read/edit GDPR manifest tagging + scope. Distinct from `s360-breeze`, which is KPIs and action items. |
| `ev2` | 52 | **Ev2 / ExpressV2 deployments + Managed SDP rollout tracking.** |
| `geneva-monitoring` | 55 | **Geneva Metrics (MDM)** — discovery works, but actual calls currently hang on authentication. |
| `geneva-actions` | 33 | **Geneva Actions** — operation discovery, access checks, execution. ⚠️ v1.5.1 was verified **non-production only**; 1.5.2 still defaults to PPE, so treat it as non-prod (Dev/Int/PPE/Test). Needs interactive dSTS sign-in. |
| `dgrep` | 19 | **Geneva logs (DGrep)** over MDS diagnostic tables. Needs an interactive browser sign-in. |

The last four are a different *kind* of native server from the first four. `datapedia` /
`eagleai` / `privacy-review` / `s360-compliance` are REST APIs that `amcp`
re-implements. `ev2`, `geneva-monitoring`, `geneva-actions` and `dgrep` are the
**vendors' own real MCP servers**, which ship **only as NuGet packages launched by
`dnx`**. `amcp` drives each child process one-shot, so they stay out of chat
context like everything else. They share one registry (`DNX_SERVERS`) and one code
path (`dnx_call`). Details in the server-notes file.

See the server-notes and privacy-manager instructions for details.

| Server | Tools | What it's for |
|---|---|---|
| `ecs` | 123 | Experimentation & Configuration Service |
| `smart-dri` | 92 | SmartDRIAgent (DRI productivity) |
| `security-context` | 78 | Azure Security Context — **needs MSFT-AzVPN**, not a permissions issue |
| `cloudbuild` | 58 | CloudBuild |
| `icm` | 42 | ICM incidents (live) |
| `service-tree` | 37 | ServiceTree |
| `sharepoint` | 36 | M365 SharePoint |
| `teams` | 36 | M365 Teams |
| `safefly` | 37 | Azure deployment safety platform |
| `top` | 88 | Teams Ops Plane incident investigation; now also Geneva Metrics, Prometheus/PDB, ECS rollout, DGrep, ontology and investigation/job plugins |
| `ado` | 43 | Azure DevOps (repos, PRs, work items, wiki) — needs `-- --org msazure` |
| `s360-breeze` | 66 | S360 Breeze — KPIs/action items, plus scoping policy, scanner, transformer, exception-request and ADO-sync management tools (many are writes). `get_owned_scope_by_alias` requires an explicit `request.userAlias`. |
| `mail` | 22 | M365 Mail |
| `dvdr` | 21 | Dynamic Vulnerability Detection & Remediation |
| `domain-lens` | 21 | Microsoft domains / OCDI status, FQDN inventory, DNS/OneCert/SNAPI ownership |
| `engage` | 27 | Viva Engage, including communications plans and campaigns. Initialize can be rate-limited (retry after 60 s). |
| `onedrive` | 19 | M365 OneDrive |
| `calendar` | 16 | M365 Calendar |
| `change-ledger` | 18 | Azure change tracking ledger — **needs MSFT-AzVPN**, not a permissions issue |
| `kusto` | 13 | Kusto/ADX queries (AKS, ARM, compute telemetry) |
| `planner` | 13 | M365 Planner |
| `atlas` | — | Atlas Engineering Agent — blocked: `notifications/initialized` returns HTTP 400, so no tools list |
| `workiq` | 13 | WorkIQ |
| `perf-pas` | 10 | Performance Analyzer Service (cross-MS perf) |
| `watson` | 9 | Watson |
| `enghub` | 7 | EngineeringHub (eng.ms) docs/services — **needs MSFT-AzVPN**; without it use `bluebird` for eng.ms docs |
| `fluent` | 12 | Fluent UI / design system knowledge bases, component+icon+token validation |
| `powerbi` | 6 | Power BI |
| `bluebird` | 6 | Engineering Copilot Mini — ADO code/wiki/work-item search; **also the way to read eng.ms docs** (their source markdown lives in ADO) |
| `logger` | 5 | Emit App Insights events / per-session log folder |
| `m365-user` | 5 | User/manager/team/reportees via Graph |
| `mrc` | 4 | Microsoft Release Communications (M365/Azure roadmap) |
| `word` | 4 | M365 Word |
| `es-chat` | 3 | ES Chat (1ES engineering-systems assistant): `es_ask`, `es_search`, `es_resolve`. Searches EngHub, ADO wikis/work items, IcM. See server notes. |
| `graph` | 4 | Microsoft Graph (Enterprise): `microsoft_graph_get`, `microsoft_graph_list_properties`, `microsoft_graph_suggest_queries`, `request_access` |
| `msft-learn` | 3 | Microsoft Learn docs |
| `m365-copilot` | 1 | Search M365 content (docs, mail, sites, files, chats). `reply` can be empty; read the answer from `rawResponse`. |
| `watch` | 2 | Current replacement for `finish-pr`; watch ADO/GitHub PRs and check captured review feedback |
| `gateway` | 8 | Search/load/call toolsets just in time; its 38 backend toolsets match the Agency services above |

`watch` and `gateway` are now tool-counted. Gateway category and registry reads
were verified, but loading toolsets across separate `amcp call gateway ...`
invocations does not persist them: amcp intentionally launches a fresh process
per call. Use a resident gateway client for a load/schema/call workflow; direct
`amcp call <server> ...` remains the simpler one-shot path.

The personal Copilot/SDK `agency-gateway` registration has been removed from
`~/.copilot/mcp-config.json`; use direct `amcp` calls instead. Do not recreate it
unless explicitly requested. See `agency-mcp-usage.md` for reload requirements
and the optional persistent-client workflow.
