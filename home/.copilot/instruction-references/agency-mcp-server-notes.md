---
keywords: [mcp auth, server quirks, eschat, es chat, 1es, enghub, ev2 endpoints, teams mcp, mail mcp, consent, azureauth, header auth]
last_verified: 2026-12-22
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 60
---

# Reference: Agency MCP server notes

## Current audit: 2026-11-30

This audit supersedes the 2026-10-28 audit and older blanket "works headlessly"
claims below. Agency is 2026.11.26.4. Discovery covered all 47 entry points
(39 Agency, 8 native), serially; the server set is unchanged since 2026-10-28.
46 servers listed 1237 tools. Real read-only calls succeeded on 39 services:
ado, bluebird, calendar, change-ledger, cloudbuild, datapedia, domain-lens, dvdr,
eagleai, ecs, engage, enghub, es-chat, ev2, fluent, gateway, graph, icm, kusto,
logger, m365-copilot, m365-user, mail, mrc, msft-learn, onedrive, planner,
powerbi, privacy-review, s360-breeze, s360-compliance, safefly,
security-context, service-tree, sharepoint, smart-dri, teams, top and workiq.
This does not certify every tool, write permission, or backend in those services.

Notable catalog changes since 2026-10-28: `top` 40→88 (Geneva Metrics,
Prometheus/PDB, ECS rollout, DGrep, ontology, investigation/job plugins);
`s360-breeze` 43→66 (KPI, scoping policy, scanner, transformer, exception
request, ADO sync — many writes); `security-context` 71→78; `engage` 21→27;
`graph` 7→4. dnx packages: `ev2` 1.63.0 and `geneva-monitoring` 2026.1026.2342
are latest; `geneva-actions` is 1.5.2; `dgrep` runs cached 2026.1025.1128 while
the feed has 2026.1106.944 (deliberately not upgraded; dgrep is rarely used).

Call gotchas seen in this audit (not service failures):
- `engage` can return `RATE_LIMITED` on `initialize`; retry after 60 s.
- `s360-breeze get_owned_scope_by_alias` has no signed-in-user fallback; pass
  `{"request":{"userAlias":"<alias>"}}`.
- `m365-copilot copilot_chat` may return an empty `reply`; the answer is in
  `rawResponse`.

Remaining limitations:

| Server | Confirmed current limitation |
|---|---|
| `atlas` | Authenticated initialize returns a session header, but `notifications/initialized` returns HTTP 400, "Server not initialized", so `amcp tools atlas` fails. Cookie persistence and MCP 2025-03-26/2025-06-18 did not fix it. Upstream session failure; nothing to fix locally. |
| `geneva-monitoring` | `health_get_topologies` and account search time out. `2026.1026.2342` (latest) warns `GetUserBearerToken: HttpContext is null`; cached `2026.603.2159` also hangs. `UseDevCredential=true` did not fix it. |
| `geneva-actions` | `ga_auth_status` reports `NOT_AUTHENTICATED` / `reloginRequired=true`; needs interactive dSTS sign-in (`check_access` with `login=true`); runs against PPE by default. No action was executed. |
| `dgrep` | Not authenticated (access check passes); the first search triggers a browser sign-in. Not pursued. |

`datapedia` was `login-required` at the start of this audit; after
`amcp datapedia-login`, `WhoAmI` returned the user. Re-run that command if
`login-required` reappears.

`word`, `watch`, `watson` and `perf-pas` passed discovery but were not
business-call tested: no suitable document URL, PR, cab ID or performance-test
ID was supplied. This is limited coverage, not a claim that they are broken.

`agency mcp watch` is the current name for the old `finish-pr` entry point.
It exposes `finish_pull_request` and `check_pull_request_feedback`, supports
ADO/GitHub, and can update/requeue PR state in writable mode. Do not invoke that
mode merely as a connectivity probe. Gateway's eight tools expose 38 registered
backend toolsets; the registry contained no additional services beyond Agency's
CLI catalog. Its loaded backend state does not survive amcp's one-shot processes.
The previous personal Copilot `agency-gateway` registration has been removed;
use direct `amcp` calls instead and do not recreate it unless explicitly requested.
When configured, Gateway is client-owned persistent stdio, not a systemd daemon
or HTTP endpoint.
See the Gateway section of `agency-mcp-usage.md` for lifecycle and auth caveats.
The previous command was verified in one process with 15 JSON-RPC requests:
Microsoft Learn and Kusto stayed loaded together, a real docs search succeeded,
Kusto returned exactly `rows=[[1]]`, and unloading Learn preserved Kusto. Closing
the test client's connection terminated its Gateway process, as intended.

Per-server notes:
- **ado** requires `-- --org msazure`.
- **kusto** is native/fast; pass `cluster_uri` + `database` in call args.
  Common AKS clusters: `akshuba.centralus` / `akshubb.westus3` (db `AKSprod`),
  `aksccplogs.centralus` (db `AKSccplogs`), `aksinfra.centralus` (`AKSinfra`),
  `azcore.centralus` (`Fa`, `Crp`), `armprodgbl.eastus` (`ARMProd`),
  `icmcluster` (`IcmDataWarehouse`), `aksminfradm.centralus` (`AKSmetrics`).
- For **icm**, prefer the live `icm` server over backfilled Kusto. Tool names are
  verb_noun_by_key, **not** `get_incident`: a single incident is
  `get_incident_details_by_id({"incidentId": N})`. See the usage instructions for the
  common ones; `amcp tools icm` for all 42.
- **enghub, change-ledger, security-context are network-gated** — they need
  MSFT-AzVPN, not a permission grant. **This devbox CAN now reach them**: connect
  AzVPN (see `personal-azvpn-devbox`) and `enghub` works (7 tools). Without the
  VPN, use `bluebird` for eng.ms docs.
- **datapedia** is native to `amcp` (not an `agency mcp` server); see its own section.
- **ev2, geneva-monitoring, geneva-actions, dgrep** are **dnx-launched** vendor MCP
  servers driven locally by `amcp` (not `agency mcp`). `ev2` tracks **Managed SDP
  rollouts**; the three Geneva ones cover metrics/monitors/health model, Geneva
  Actions, and Geneva logs. See their sections below.

## Probing servers: always serially

`amcp tools <server>` across many servers **must be run one at a time**. Probing in
parallel makes several `amcp` processes mint/heal tokens against the same MSAL cache
at once, and the losers report a bogus `403`. A 6-way parallel sweep once flagged all
seven M365 servers (mail, teams, calendar, onedrive, sharepoint, word, m365-copilot)
as broken; re-probed serially, every one returned its full tool list. **Never conclude
a server is blocked from a parallel run.**

**Verified serially (2026-08-17, MSFT-AzVPN connected): 39 of 39 servers work —
zero failures, 871 tools total.** That includes the three that were long recorded
as blocked: `security-context` (66), `change-ledger` (16), `enghub` (7). `eagleai`
also works (3) — its old "network-unreachable" verdict was the same VPN gate.
Largest: `ecs` 115, `smart-dri` 88, `security-context` 66, `cloudbuild` 57.
Re-run the sweep with `~/azvpn/amcp-survey.sh` (serial, one retry per server).

**A single 403 is not proof of anything — retry once before concluding.** On
2026-08-17 both `m365-copilot` and `sharepoint` returned
`-32001 … HTTP status 403 Forbidden` on a first call and worked on the very next
one (1 and 36 tools). Their logs show the real shape: upstream
`agent365.svc.cloud.microsoft` answers **401 + a proper `WWW-Authenticate`
challenge**, `amcp` mints a token, and only a cold-start race produced the 403.
Compare with a true network gate, which returns **403 + HTML immediately, with no
challenge at all**. Use that distinction before blaming permissions or the VPN.

## ⚠ Network-gated servers (403 `text/html`) — not an auth problem, fixed by VPN

`enghub`, `change-ledger`, and `security-context` fail with
`-32001 … HTTP status 403 Forbidden` **when the VPN is down**. **Do not retry, do
not try to fix the token, and do not request an access grant** — the 403 body is
an HTML "VPN REQUIRED" page:

| Server | Upstream | 403 page says |
|---|---|---|
| `enghub` | `https://mcp.eng.ms/` | "Engineering Hub … requires an allowed network" |
| `change-ledger` | `https://mcp.changeinsights.azure.com/` | "AUT Toolings VPN REQUIRED" |
| `security-context` | `https://mcp-security-ai.microsoft.com/` | "Access requires secure VPN … MSFT-AzVPN-Manual" |

All three are blocked by Front Door on this devbox's egress IP **before**
authentication: the proxy request carries no `Authorization` header at all,
`/.well-known/oauth-protected-resource` is 403 too, and no scope can be minted. The
header-auth fallback cannot help, because the server never reaches the auth stage.
Distinguishing rule: a **network gate returns HTML immediately**, whereas a genuine
auth problem returns **401 + `www-authenticate` first, then JSON**.

**The fix is to connect MSFT-AzVPN** — see `personal-azvpn-devbox`. Since
2026-08-25 this is **automatic**: systemd user units (`azvpn-*`) bring the
tunnel up at boot and reconnect it if it drops, with no RDP. Verified with the
tunnel up, `amcp tools enghub` returns its 7 tools and `eng.ms` / EagleEye stop
403-ing. Two gotchas:

- `~/azvpn/fix-routes.sh` must run after each connect — the VPN profile is
  missing routes for some Front Door prefixes, so `mcp.eng.ms` otherwise still
  egresses via eth0. `azvpn-connect.timer` now re-applies it every 5 min, so
  you should not need to run it by hand.
- If `enghub` 403s again *while the tunnel is up*, its Front Door IP rotated —
  re-run `fix-routes.sh`, don't assume the VPN dropped.

**Without the VPN, read eng.ms docs via `bluebird`** (Engineering
Copilot Mini indexes ADO code + wiki, and is reachable). eng.ms pages are rendered
from ADO repos, so map the URL's last path segment to a `.md` file:

```sh
# 1) find the repo that owns the topic
amcp call bluebird code_search '{"method":"keyword","organization":"msazure","query":"<topic>","original_user_question":"...","limit":25}'
# 2) locate the doc file (last URL segment == file name)
amcp call bluebird code_read '{"method":"files","organization":"msazure","project":"One","repository":"<repo>","query":"<last-url-segment>","original_user_question":"..."}'
# 3) read it
amcp call bluebird code_read '{"method":"content","organization":"msazure","project":"One","repository":"<repo>","path":"/docs/.../<page>.md","original_user_question":"..."}'
```

Worked example — `eng.ms/docs/…/datapedia/mcp-server` resolves to
`msazure/One/Azure-Compute-Data` → `/docs/datatips/datapedia/mcp-server.md`.
`code_search` prints a per-project match breakdown; pass `project` to narrow. Note
`bluebird` needs `organization` **and** `project` to scope to a repository (repo alone
is an "incomplete scope" error), and `original_user_question` on every tool.

**Headless auth is automatic — just call `amcp` normally.** Several remote servers
(icm, workiq, ecs, atlas, service-tree, top, s360-breeze, enghub, engage, cloudbuild,
smart-dri) can't authenticate headlessly on their own: in an agent session az goes
"agentic", bypasses its token cache, and dead-ends on an interactive login. `amcp`
transparently works around this — when a server's auth hangs **or it returns a
JSON-RPC auth error** (icm answers promptly with `Failed to get EntraID token`
rather than blocking, so hang-detection alone would miss it), `amcp` discovers the
server's url/scope/client from the agency session log, mints a token via
`azureauth --mode devicecode` (never pops a browser), **replays the call over its own
MCP streamable-HTTP client**, and caches the `(url, scope, client_id)` triple in
`~/.local/agency/amcp_header_auth.json` (later calls ~2-3s). Per-server client differs
(agent365 `aebc6443`, az-default `04b07795`, or a server-specific one); using the wrong
one gives AADSTS65002, so `amcp` discovers/tries candidates and caches the winner. If no
candidate can mint silently it fails fast (exit 3) with the exact `azureauth` command to
run once interactively, and negative-caches (re-probed after 6h or by deleting the entry).
An interactive terminal needs none of this (no `COPILOT_AGENT_SESSION_ID` → az serves a
cached token).

The header path deliberately does **not** use `agency mcp remote --url … --header …`:
that proxy fires `notifications/initialized` and the first real request concurrently, and
servers whose session isn't committed yet (ICM's App Service) answer 503. `amcp` instead
does the handshake itself, strictly in order (initialize → keep `Mcp-Session-Id` →
initialized → tools/call), and parses SSE `data:` frames. If a header-auth server starts
returning 503 or empty replies, that ordering is the first thing to check.

**Two `amcp` bugs here were fixed on 2026-08-13 — a `consent-required` verdict is not
proof that consent is actually missing.** Both looked like permission problems and were
not; if a server reports `consent-required`, verify against the real challenge before
believing it:

- **Encrypted (JWE) tokens were dropped.** `_extract_jwt` required three *non-empty*
  dot-separated segments. `domain-lens` issues a 5-part JWE whose second segment is
  empty (`header..iv.ciphertext.tag`), so a perfectly good token was discarded and the
  server was negative-cached as unavailable. The regex now accepts 3–5 segments with
  possibly empty middles. `domain-lens` works (21 tools).
- **The wrong scope was picked from the challenge.** `_discover_remote_config` took the
  *first* entry of `scopes_supported`, but servers list OIDC boilerplate first —
  `fluent` advertises `["openid", "api://3f741cf4-…/access_as_user", "offline_access"]`,
  so `amcp` kept minting a useless `openid` token. It now skips
  `openid`/`profile`/`offline_access`/`email` and takes the first resource scope.
  `fluent` works (8 tools).

After changing auth behaviour, **delete the server's entry from
`~/.local/agency/amcp_header_auth.json`** — the negative cache (6h TTL) otherwise keeps
serving the old `consent-required` verdict and hides the fix.

When a task clearly needs one of these (incidents, Kusto, ADO, Graph, etc.),
just call it via `amcp` rather than asking me to wire up MCP config.

## es-chat — ESChat (1ES engineering-systems assistant)

Use `amcp` only; do **not** register ESChat in `~/.copilot/mcp-config.json` or
VS Code MCP settings (user decision, 2026-12-17). Official page:
https://eng.ms/docs/coreai/devdiv/one-engineering-system-1es/1es-docs/es-chat/askeschat-mcp-agency.html
(its `agency copilot --mcp es-chat` / `/mcp add https://eschat.microsoft.com/mcp`
steps are for Copilot CLI registration and are not needed here).

Verified 2026-12-17 (Agency 2026.12.8.2, no extra setup; MSFT-AzVPN was up, so
no-VPN behaviour is untested): real `es_search` and `es_ask` calls returned
cited EngHub results with `isError:false`. Tools:

- `es_search(keywords*, question*)` — knowledge search across EngHub, ADO wikis
  and work items, IcM and custom sources. Cheapest; prefer it for lookups.
- `es_ask(question*)` — full ESChat answer (may call ESChat's own tools; slower).
- `es_resolve(identifier*, question*)` — resolve an ES entity ID (pipeline,
  pool, service, etc.) to details.

Do not prefix `keywords`/`question` with "engineering systems", "engsys" or
"ES" — the schema says it misleads the tool. Give `question` as a self-contained
sentence. Results cite EngHub URLs; follow and cite them rather than trusting
the summary alone. Answers can surface archived pages, so check the URL.

```sh
amcp call es-chat es_search '{"keywords":"1ES hosted pool network isolation","question":"How does 1ES NetIso decide the policy for a pipeline?"}'
amcp call es-chat es_ask '{"question":"How do I onboard a pipeline to 1ES Pipeline Templates?"}'
```

## datapedia — native to `amcp` (Kusto data catalog)

Datapedia / DataDoctor is the catalog of onboarded **Kusto** clusters, databases,
tables and columns. Reach for it when a question is "which table has X / what
columns does it have / who owns it / which cluster+db is it in" — it complements
the `kusto` server, which runs the query once you know the table.

```sh
amcp datapedia-login                       # one-time interactive sign-in
amcp tools datapedia                       # 5 tools
amcp call datapedia WhoAmI '{}'
amcp call datapedia SearchDataCatalog '{"searchText":"DD_ClusterCommand","top":5}'
amcp call datapedia GetDataset        '{"id":"<guid>"}'   # owner, cluster, db, docs, sample KQL
amcp call datapedia GetDatasetColumns '{"id":"<guid>"}'   # column names/types/descriptions
amcp call datapedia BrowseCatalog     '{}'                # onboarded clusters; pass id to descend
```

Always `SearchDataCatalog` first — the other tools take the result's **`id` (a GUID)**,
never a table name.

**Why it's re-implemented instead of proxied.** The official `Datapedia.Mcp` dotnet
tool (`dotnet tool install --global Datapedia.Mcp`, ADO feed `Azure-Compute-Consumption`)
does install and start on Linux, but **cannot authenticate**: its only local mode is the
WAM interactive broker, and `libmsalruntime.so` dies here on missing `libwebkit2gtk-4.0`
plus the absent Intune broker. Its tools are thin wrappers over the DataDoctor REST API
(`https://datadoctor.azcompute.com/api/v1/...`), so `amcp` calls that API directly and
skips the binary. Don't try to install/repair the dotnet tool — it's a dead end.

**Auth is its own flow, not `azureauth`.** The app registration
(`31bf1b94-a6f3-4e83-a6ca-72083ff761e4`, which is both the client *and* the resource)
publishes its localhost redirect under the **SPA** platform, so:
- MSAL desktop redemption fails with `AADSTS9002327` ("may only be redeemed via
  cross-origin requests"), and
- the az CLI client can't borrow the scope either (`AADSTS650057`: no pre-authorized
  clients).

`amcp datapedia-login` therefore drives auth-code + PKCE by hand and redeems the code
with an `Origin` header (what the SPA client-type requires), opening the browser on the
laptop via `~/.local/bin/xdg-open` (which reverse-tunnels the callback port). Tokens
land in `~/.local/agency/datapedia_token.json` (0600) and later calls refresh silently
via the rotating refresh token. **Device-code mode is not an option for me** — re-run
`amcp datapedia-login` if a call ever returns `{"error":"login-required"}`.

## dnx-launched MCP servers (ev2, geneva-monitoring, geneva-actions, dgrep)

Four of `amcp`'s native servers are **not** re-implementations. They are the
vendors' own real MCP servers, and they ship **only as NuGet packages started by
the .NET SDK's `dnx`**. `run_one()` takes an `argv` override, so `amcp` spawns
`dnx <package> --source <feed>` instead of `agency mcp <name>` and uses the
identical handshake and one-shot lifecycle. They share one registry
(`DNX_SERVERS` in `~/.local/bin/amcp`) and one code path (`dnx_call`); adding
another is a dict entry, not new code.

**Do not add any of them to `~/.copilot/mcp-config.json`.**

| amcp name | Package | Feed |
|---|---|---|
| `ev2` | `Ev2.McpServer` | `msazure/_packaging/Official` |
| `geneva-monitoring` | `GenevaMonitoring.MCP.Server` | `msblox/_packaging/AzureGenevaMonitoring` |
| `geneva-actions` | `Azure.GenevaActions.MCP` | `pkgs.dev.azure.com/msazure/One/_packaging/GenevaActions` |
| `dgrep` | `Microsoft.AIDevOps.Dgrep.McpTools` | `msazure/One/_packaging/AIDevOps` |

### Shared traps — these bite every one of them

- **`dnx` symlink breaks.** The SDK script is `"$(dirname "$0")/dotnet" dnx "$@"`,
  so symlinked onto PATH it looks for `~/.local/bin/dotnet` and exits 127.
  `~/.local/bin/dnx` must be a **wrapper** that execs the real `dotnet dnx`.
- **TFM older than the SDK.** `GenevaMonitoring.MCP.Server` targets net8.0 while
  this box has the .NET 10 SDK; without help it dies with *"You must install or
  update .NET"*. Needs `--allow-roll-forward` **and** `DOTNET_ROLL_FORWARD=LatestMajor`.
- **Two-stage bootstrappers need `DOTNET_ROOT`.** `Azure.GenevaActions.MCP`
  downloads a *second* apphost, which resolves the runtime through `DOTNET_ROOT`
  / standard locations — **not** through whatever `dotnet` is on PATH. With
  linuxbrew's non-standard install it fails with *".NET location: Not found"*.
  `amcp._dotnet_root()` resolves this at run time (realpath of `dotnet`, falling
  back to parsing the `dnx` wrapper) so a brew version bump does not break it —
  **do not re-hardcode the Cellar path.**
- **Feed auth is one shared ADO token.** `az account get-access-token --resource
  499b84ac-1321-427f-aa17-267ca6975798` works across `msazure`, `msblox` and
  `pkgs.dev.azure.com` because they are all ADO in one tenant. `amcp` authorizes
  *every* registered feed on every call, so a server that transitively pulls from
  a sibling feed does not fail. The NuGet credential provider itself **cannot go
  headless** (device code blocked by MSIT CA), hence the token injection via
  `VSS_NUGET_EXTERNAL_FEED_ENDPOINTS`.
- **Cold start is slow** — the first run downloads the package before the server
  starts, far past the auth-hang heuristic. `dnx_call` uses `init_wait=300`.
- **Never probe with `printf … | dnx …`** — stdin EOF makes the server shut down
  mid-request and return nothing, which looks exactly like a broken server.
- **Each one has a safety-critical default that is NOT production.** See the
  per-server sections; `amcp` overrides them, but a hand-rolled invocation will
  silently read the wrong environment.

## ev2 — Ev2 / ExpressV2 deployments and **Managed SDP rollout tracking**

The answer to "how do I watch a Managed SDP rollout without opening the Ev2
portal". Ev2 publishes a **real, official MCP server** (`Ev2.McpServer`, preview,
52 tools) and `amcp` drives it as the `ev2` server:

```sh
amcp tools ev2                                  # 52 tools
amcp call  ev2 <tool> '{...}'
amcp ev2-rollout --service-id <guid> --service-group <name> [--rollout-id R] \
                 [--endpoint Prod|Test] [--shallow] [--no-rings] [--json]
```

Docs: `https://eng.ms/docs/products/ev2/ai/ev2-mcp/overview` and `.../tools`
(source repo `msazure/One/Azure-Express-Docs`).

### The one thing that actually matters: rings

Managed SDP is **ring-based**. A rollout is a *parent* whose `StageInfos[]` carry a
`RingRolloutId` per ring, and each ring is a **separately queryable rollout**. A
plain `get_rollout_summary` on the parent therefore shows almost nothing useful.

⚠️ **The ring hangs off a CHILD stage, not the top-level one.** In a real AKS
rollout the parent stage `ame tenant - staging` had `RingRolloutId: null` while its
child `ame tenant - staging.ame-staging` carried the real ring. Iterate over every
entry in `StageInfos`; do not read only the first, and do not conclude "not Managed
SDP" from a null on the parent.

`amcp ev2-rollout` does that walk for you: resolve latest (or explicit) rollout →
summarize → expand every ring → print one consolidated block. Real output:

```
rollout c159bde7-…  [Prod]  status=Running
  build  =overlay-deployer-20260906.20260907.1 [release-20260907-1]
  pipeline=https://msazure.visualstudio.com/…/_build/results?buildId=180051003
  stages (2):
    ame tenant - staging                     Running
    ame tenant - staging.ame-staging         Running  | ring=9c77ebf8-… Running sdp=62
  ring ame tenant - staging.ame-staging (9c77ebf8-…) status=Running sdp=62  stages=4
      staging.westus2                        Succeeded
```

`--shallow` reads ring status straight out of `StageInfos` (no per-ring round
trip); the default also fetches each ring's own stage list.

### Field names and Ev2's several spellings of "absent"

Real response shape (confirmed against Prod, not from docs):
`RolloutId`, `Status`, `RolloutDetails.ReleasePipelineInfo.AzureDevOps.{BuildNumber,ReleaseWebUrl}`,
`RolloutOperationInfo.{InterventionState,RunningManualWaits,StartTime,EndTime,ErrorInfo}`,
`ResourceGroups`, and `StageInfos[].{StageName,StageStatus,ChildStages,RingRolloutId,
RingRolloutStatus,RingRolloutInfra,RingRolloutMessage,RingRolloutInterventionState,
RingRolloutSDPCompliance}`.

Gotchas that produce confidently wrong readings:

- **PascalCase**, not camelCase. `stageInfos` silently yields nothing.
- `get_latest_rollouts` returns the array under **`items`**, not `rollouts`. Reading
  the wrong key looks exactly like "no rollouts found" while the data sits right there.
- **`"None"` is a literal string**, not null — `InterventionState` comes back as the
  four characters `None`. A naive truthiness check prints `intervention=None`.
- **`0` means absent** for the counters/enums (`RunningManualWaits: 0`,
  `RingRolloutInterventionState: 0`).
- **`ErrorInfo` is always present**, usually as a struct of all-nulls. Test its
  *contents*, not the key.
- **`EndTime: "0001-01-01T00:00:00"`** is `DateTime.MinValue` = "hasn't ended".

`RunningManualWaits` and `InterventionState` are the "why is it not moving" fields —
check those before assuming a rollout is merely slow.

### Endpoints: `ALLOWED_EV2_ENDPOINTS` is a hard guard

Set in the child env; the server **rejects** a call to an endpoint not on the list.
**Unset defaults to `Test` only** — which is the trap, because a Prod question then
returns a truthful-looking "no rollouts found" from Test. `amcp` defaults it to
`Test,Prod` and pins `EV2_ROLLOUT_INFRA=Prod` so an omitted `endpoint` argument
means Prod. Override per invocation:

```sh
AMCP_EV2_ENDPOINTS=Test amcp call ev2 …      # re-arm the guard
AMCP_EV2_DEFAULT_INFRA=Test amcp call ev2 …  # change the implicit endpoint
AMCP_EV2_TIMEOUT=600 amcp call ev2 …         # default 300s
```

⚠️ Of the 52 tools, plenty are **destructive** — `start_rollout`, `cancel_rollout`,
`suspend`/`resume`/`restart`, `retry_rollout_action`, `skip_rollout_action`
(skip leaves the action's side effects permanently absent), `approve_rollout_continuation`,
`register_*`/`unregister_*`. There is no read-only mode. For pure tracking stay on
`get_latest_rollouts`, `get_rollout_summary`, `get_rollout_details`,
`list_rollout_history_for_custom_time_period`, `get_latest_rollout_review_step_detail`.

`get_rollout_details` **requires** at least one of `filterResourceGroups` /
`filterResources` / `filterActions`, and keeps status messages as placeholders
unless `includeStatusMessages=true`.

#### Reading action logs from an EV2 Portal rollout

Use the read-only rollout tools to inspect a Portal link without relying on the
Portal UI:

1. Call `get_rollout_summary` with the Portal's endpoint, service ID, service
   group, and parent rollout ID. Use the summary to find the EV2 resource group,
   resource, and action names.
2. Call `get_rollout_details` with at least one filter and
   `includeStatusMessages=true` to retrieve execution output.
3. In `structuredContent.ResourceGroups[].Resources[].Actions[].ResourceOperations[]`,
   `StatusMessage` is a JSON-encoded string. Parse it and inspect
   `Shells[].Log` for shell action output. The same payload can include
   `Shells[].Properties.ExecutionView.State`, `ExitCode`, and `DetailStatus`;
   a still-running action can already have partial log output.

Portal path segments are not necessarily EV2 filter values. In particular,
`DeployEnv-...` in a Portal URL can be the action's **step name**, not its
resource group or resource name. Discover the actual names from
`get_rollout_summary` first; filtering with the step name as a resource group
can return no matching groups.

Example (replace the identifiers and filters with those from the rollout
summary):

```sh
amcp call ev2 get_rollout_details '{
  "endpoint": "Prod",
  "serviceId": "<service-id>",
  "serviceGroupName": "<service-group>",
  "rolloutId": "<rollout-id>",
  "filterResourceGroups": "<resource-group-from-summary>",
  "filterResources": "<resource-from-summary>",
  "filterActions": "shell/arbitraryImageReleaseAction",
  "includeStatusMessages": true
}'
```

Do not assume the operation ID shown at the end of a Portal deep link is the
same as the `ResourceOperations[].OperationId` returned by MCP. Match the
service group, rollout, resource group, resource, and action, and treat the
returned operation ID as the one MCP actually queried. Logs are execution
output and may contain sensitive operational data; only retrieve and share
what is needed.

### Two independent auth concerns — do not conflate them

1. **Install auth** (downloading the package off the msazure Official feed) — see
   the shared-traps section above; `amcp` injects an `az`-minted ADO token.
2. **Runtime auth** (calling Ev2). Handled by the server itself from the ambient
   `az login`; nothing to inject. If tools work but reject your identity, suspect
   `ALLOWED_EV2_ENDPOINTS`, not the token.

### Agency plugin

`agency plugin install market:ev2@agency-microsoft/playground` (v1.3.0, installed)
adds 13 skills (`ev2-rollout-management`, `ev2-sdp-compliance`, `ev2-troubleshooting`,
`ev2-hotfix`, …), 4 agents, and `ev2-safety.instructions.md`. Its `.mcp.json` would
register `ev2` **and** `bicep` (`Azure.Bicep.McpServer`) as resident stdio servers —
the skills are the useful part; `amcp` already covers the server itself.

⚠️ Note `agency plugin install` **discards `.mcp.json`** — the installed cache entry
only carries `agents/ instructions/ prompts/ skills/`. So installing a plugin never
adds a standing MCP server to the chat config, and the only cost is the skill
descriptions' context. That makes plugins much cheaper to adopt than they look.

## geneva-monitoring — Geneva Metrics (MDM): metrics, monitors, **health model**

⭐ **The Geneva server that actually works headlessly.** 69 tools, no interactive
sign-in — it authenticates from the ambient `az` login. This is the one to reach
for when a question is "what did this metric do / which monitor fired / is this
resource healthy".

```sh
amcp tools geneva-monitoring
amcp call geneva-monitoring tenant_search_by_prefix '{"accountPrefix":"AKS"}'
amcp call geneva-monitoring health_get_topologies '{}'
```

Verified against real Prod data: `AKS` → `aksdevinfrafrprod` @
`aks.prod.microsoftmetrics.com`, `akshci` @ `prod5`, the `AKSArcShoebox*` family @
`shoebox2`; `ContainerService` @ `prod5.prod.microsoftmetrics.com`.

Tool families worth knowing:

| Need | Tools |
|---|---|
| Time series | `metrics_read_time_series`, `metrics_read_time_series_aggregated`, `metrics_read_multi_time_series` (Metrics SDK) |
| Metric definition | `metrics_get_metric_config`, `metrics_get_metric_config_v2` |
| Monitors | `monitor_get_monitor_v1_configuration`, `monitor_get_monitor_v2_configuration`, `monitor_get_v1_monitor_metrics`, `monitor_v2_preview_result` (replays a monitor over a time range and shows threshold violations) |
| **Why did a monitor change?** | `kusto_get_monitor_v1_config_history`, `kusto_get_monitor_v2_config_history` |
| **Health model** | `health_get_topologies` (all health tenants), `health_get_children` (topology tree), `health_get_resource_health_data`, `health_get_resource_health_report`, `health_get_failing_watchdogs`, `health_get_tree_nodes_by_filter` |
| Health → IcM | `health_get_icm_configuration`, `health_get_incident_id` (Geneva internal source-incident GUID → IcM number), `health_get_enrichment_settings`, `health_get_suppression_rules` |
| Account/stamp plumbing | `tenant_search_by_prefix`, `tenant_get_stamps`, `tenant_get_all_stamp_hostnames`, `set_endpoint_override` |
| Escape hatches | `kusto_execute_query` (arbitrary KQL), `list_all_tools`, `render_chart` (local Chart.js HTML) |

Gotchas:

- **No Jarvis dashboard reading.** Dashboards are the one thing in the ask this
  server does *not* cover — `render_chart` only renders a local chart. For Jarvis
  dashboards the marketplace has `jarvis-dashboard-builder`, `medic-maker` and
  `AzBoQJarvisToKustoPlugin`, and all three **generate** JSON rather than read it.
- **Parameter names are not guessable.** `tenant_search_by_prefix` takes
  `accountPrefix`, not `prefix`. Read the schema (`amcp tools geneva-monitoring
  --full`) before calling; a wrong name surfaces only as the generic
  `"An error occurred invoking '<tool>'"` with the real `ArgumentException` buried
  in the server's stderr.
- **Destructive tools are present and not gated**: `monitor_v1_delete`,
  `health_monitor_delete`, `monitor_v1_create_or_update`, `monitor_v2_update`,
  `health_monitor_create_or_update`, `monitor_v1_silence`, `monitor_v1_disable`.
  For read-only work stay on `*_get_*` / `metrics_read_*` / `*_preview_*`.

## geneva-actions — operation discovery, access checks, execution

33 tools. The programmatic view of the Geneva Actions catalog — complements the
local `~/repo/Compute-ContainerServices-GenevaActions` source clone: use the repo
to read *what an action does*, use this server to ask *what exists, can I run it,
and what happened when it ran*.

⚠️ **This server version is NON-PRODUCTION ONLY, and that is the headline.**
Verified 2026-09-14 against v1.5.1 (1.5.2 on 2026-11-30 still defaults to PPE; Prod was not re-tested): `GenevaActions:Environment` accepts only
**Dev / Int / PPE / Test**. Anything else — including the obvious `Prod` — fails
the whole credential chain with:

```
msal.lastError = ArgumentException: Unknown environment 'Prod'.
                 Supported environments: Dev, Int, PPE, Test
```

The trap is that the **startup banner still echoes `environment=Prod`**, so the
bad value looks accepted; only `ga_auth_status` reveals it. `amcp` therefore
leaves the shipped default (`PPE`); override with `AMCP_GENEVA_ACTIONS_ENV` only
to reach another *non-prod* environment. The production ACIS endpoint
(`acis.engineering.core.windows.net`) is compiled into the DLL, but no
environment name selects it, and the shipped SAML cert subject is a test one
(`devbox-dsts-s2s.gastub.core.azure-test.net`).

**So do not reach for this server for production AKS work.** Read action source
from `~/repo/Compute-ContainerServices-GenevaActions` and run actions in the
Geneva portal, as before.

✅ **Its destructive tools are disabled by default** — `attest_staged_package`,
`sdp_start_rollout`, `sdp_rollback_package` and friends are labelled
`DANGEROUS (management)` and are gated behind `Features:DangerousActionsEnabled=true`,
which `amcp` does **not** set. Leave it that way.

⚠️ **Needs interactive dSTS sign-in**, and **browser cookies cannot substitute**:
auth is dSTS SAML / MSAL (`ga_auth_status` reports an `msal` chain, a
`classicAuth` chain in `ClassicSaml` mode, and an `activeSession`), not
Geneva-portal FedAuth cookies. Pasting portal cookies does nothing here. The one
upside over dgrep: MSAL persists its cache (`MsalCacheHelper` /
`TokenCachePersistenceOptions`), so a single successful sign-in would survive
amcp's one-shot child processes.

`tools/list` works headlessly; real calls return `{"status":"LOGIN_REQUIRED", …}`.
Read tools worth knowing once signed in: `whoami`, `check_access`,
`operation_find`, `operation_details`, `operation_access` (what claims do I need /
is JIT required), `extension_find`, `telemetry_search`, `query_kusto`
(`genevaactions.kusto.windows.net` / `Production`), `platform_health`.

Note `sdp_*` here means **Geneva Actions extension-package** rollouts, *not* Ev2
service deployments — the tool descriptions say so explicitly. Don't cross-wire
them with `amcp ev2-rollout`.

## dgrep — Geneva logs (MDS diagnostic tables)

19 tools: `dgrep_search` (start→poll→fetch in one), `dgrep_start_search` +
`dgrep_search_status` + `dgrep_get_results` for manual control,
`dgrep_progressive_search`, `dgrep_analyze` (pre-computed severity/region
summaries), plus schema helpers `dgrep_get_columns`, `dgrep_get_identity_names`,
`dgrep_get_identity_values`.

🔴 **Not usable headlessly on this devbox. Integrated, but blocked on sign-in.**
The full state of the investigation, so it is not re-run from scratch:

- Auth is **browser cookie extraction**, by design: DGrep sits behind Conditional
  Access that *requires device-compliant authentication*, and the server says
  plainly that `az login`, service principals and API keys **cannot** satisfy it.
  It launches Edge with a dedicated profile (`~/.browserauth/geneva-dgrep-logs`)
  and pulls FedAuth cookies over CDP on `localhost:9222`.
- `dgrep_login` is a **two-step consent flow** and the tool explicitly forbids
  auto-consenting: first call returns `CONSENT_REQUIRED` + a disclaimer that must
  be shown to the user verbatim; only after they accept may you call
  `dgrep_login(consent=true)`.
- **Consent has been given and is recorded** at `~/.browserauth/consent.dat`
  (binary/encrypted — the disclaimer says "DPAPI", which is Windows-only, but the
  Linux build does encrypt it). You should not need to re-ask.
- Edge **is** installed (`/usr/bin/microsoft-edge`) and does launch on the VPN's
  Xvfb display, so `DISPLAY=:99` gets past `LOGIN_FAILED: Could not connect to Edge
  via CDP on port 9222`.
- **Where it stops:** SSO does not complete silently — a fresh Edge profile on
  Linux carries no device identity. Driving it with `xdotool` reaches
  *"Choose a way to sign in"*, whose only options are **security key / password /
  smart card**. There is **no Authenticator-push option**, so there is nothing an
  agent can legitimately complete: no key or smart card exists on this box, and
  the password must not be handled by the agent.
- **To finish it, a human must sign in once**, in a session with a real display
  (RDP to `100.78.12.125`), running `amcp call dgrep dgrep_login '{"consent":true}'`
  there. The Edge profile directory persists, so subsequent SSO should be warm.
- ⚠️ **Even then, expect friction with the one-shot model.** The server keeps
  cookies **in memory only** (`sessionScoped: true`, "not written to disk"), and
  `amcp` exits the child after every call — so each `amcp call dgrep …` would need
  its own `dgrep_login` first. If DGrep becomes a routine need, that is the
  argument for making it the one resident exception rather than a one-shot server.

Until then, prefer **`akshuba.centralus` / `AKSccplogs`** in Kusto for AKS log
questions, and the `aks-harness-icm` CLI's `trigger_kqls` for an alert's own query.

## Internal MCP servers outside agency

`agency mcp` only wraps platform-wide services. Many teams run their own MCP servers
that it does **not** cover — msazure's wikis alone have ~1300 MCP pages. There is **no
company-wide registry**: the "Central MCP Server Registry" + Gateway is **CSCP/Stratus
only** ("recommended for MCP servers used by CSCP agents"), and **no AKS server is
registered in it** — AKS ones are discovered through
`CloudNativeCompute.wiki` → `/AKS/Developer/GitHub-Copilot-&-AI/MCP-Servers-for-AKS-Devs.md`.
Search `bluebird` (`project_search method=wiki`) to find more.

Most relevant (AKS first):

| Server | Where | What it does |
|---|---|---|
| `aksdevinfra-mcp` | `aks-rp` → `devinfraservices/aksdevinfra-mcp` | E2E/runner triage, E2Ev3 create/migrate/validate/fix, flaky-UT + coverage, pipeline/deployer mgmt. Local **stdio**, installed into VS Code by `hack/setup.sh`. Overlaps heavily with my existing skills. |
| `aks-moonshot` | ADO `CloudNativeCompute/aks-moonshot` | **AKS debugging over Kusto**: failed-operation investigation by operation ID, API-server/etcd troubleshooting, VictoriaMetrics queries. Python, shipped via an **Azure Artifacts feed** (no clone needed) — the most directly reusable of the three. |
| `aks-iron-man` | ADO `CloudNativeCompute/aks-iron-man` | C# MCP servers deployable to **SAW** machines; also the general how-to for writing MCP servers in C#. |
| `Datapedia.Mcp` | `Azure-Compute-Data` | Kusto data catalog — **already integrated natively into `amcp`** (see above). |
| AzSecPack Coverage KPI | `ASMDocs.wiki` | Natural-language questions over AzSecPack coverage KPI Kusto data. Container Apps + SSE, MI→Kusto. |
| EagleAI | `AzureWiki.wiki` (Hybrid Networking) | Networking assistant; plain HTTP endpoint `https://eagleai-api.trafficmanager.net/eagleai/mcp`. |
| DCP / `ComputeMcpServer` | `One.wiki` (OneBlade/Riptide) | Datacenter-platform Kusto tools + ADO wiki integration. |
| ServiceTree MCP | `ServiceTree.wiki` | Service Tree data — but agency already exposes this as `service-tree`; prefer that. |
| Eureka, Dataverse, Titan Shell, CSCP/Stratus, INSPECT, esBuildDataAIMcp | various | Other org-specific servers; only worth chasing if a task lands in their domain. |

Public/OSS ones AKS devs use: `Azure/aks-mcp`, `Azure/mcp-kubernetes`, `Azure/azure-mcp`,
`microsoft/azure-devops-mcp` (the last is already available as agency `ado`).

If one of these becomes worth using regularly, integrate it the **datapedia way** —
natively in `amcp`, calling its API/transport directly — rather than adding a standing
MCP server to the chat config.

### `aks-moonshot` — deliberately NOT integrated

Checked 2026-08-13 and rejected: it **duplicates `aks-agent-harness` + the aks-skills
diagnostic skills**, and is strictly smaller.

| Moonshot server | Already covered by |
|---|---|
| `mcp-server-operation-id` (7 tools) | `aks-op-rca` → `aks-kusto` — queries the *same* tables (FrontEndQoSEvents, AsyncQoSEvents, ContextActivityError) |
| `mcp-server-api-server` (~15 tools) | `apiserver-analyzer`, `aks-asi-kusto`, `aks-apiserver-guard-latency-triage` |
| `llm-tools` (Kusto lib) | `aks-harness-kql` (caching, batching, retry) + `aks-kusto` (1377 example queries) |

Moonshot has **no** equivalent of the harness's `context-sync` (TSG/knowledge lookup),
`aks-harness-adx-dashboard`, or `aks-harness-icm`. The two projects share no code,
authors, or cross-references — moonshot's value is repackaging AKS diagnostics as MCP
for *other* LLM hosts, which I don't need. Don't revisit unless aks-skills is unavailable.

### `eagleai` — integrated in `amcp`; needs the VPN

**Azure networking diagnostics**: VPN Gateway, ExpressRoute, Application Gateway,
Virtual WAN, Load Balancer, Front Door, Private Link, NSGs, VM connectivity, plus
topology and network-specific Kusto. Complements the AKS skills — prefer it when an
investigation centers on **Azure networking resources**, and keep using AKS workflows
for control-plane/node issues.

```sh
amcp tools eagleai
amcp call eagleai <tool> '{...}'
```

⚠️ **Requires MSFT-AzVPN** (see `personal-azvpn-devbox`) — which this devbox can
now connect. Without it, `amcp` returns `{"error":"network-unreachable"}` because
`https://eagleai-api.trafficmanager.net/eagleai/mcp` doesn't complete a TCP
handshake; **don't debug credentials when you see that**, just connect the VPN.
The related EagleEye web endpoint (`aka.ms/eagleai` → `aka.ms/debug` →
`eagleeye.trafficmanager.net`) serves the same "VPN REQUIRED" 403 page as eng.ms
and returns 200 once the tunnel is up (verified 2026-08-17). The auth path
(RFC 9728 `oauth-protected-resource` discovery → resource scope → `azureauth` →
`http_mcp_call`) is implemented and needs no code change.
