---
keywords: [amcp inventory, amcp describe, ASI, Azure Service Insights, ASI CLI, ASI upgrade, ASI publish, agency watch, finish-pr, pr watcher, gateway, amcp call, elicitation, payload preview]
last_verified: 2026-12-22
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 60
---

# Reference: Agency MCP usage

Use `amcp` as the discovery entry point. See the [overview](agency-mcp-overview.md)
for how the one-shot caller fits with native Copilot MCP servers.

```sh
amcp --help
amcp inventory                         # local inventory, no server probes
amcp inventory asi --json              # all known operations in one scope
amcp search ADO pull requests
amcp search rollout status --server ev2
amcp search rollout status --server ev2 --refresh
amcp describe ado repo_pull_request
amcp call ado repo_pull_request '{"action":"list","createdByMe":true}' -- --org msazure
amcp call ado repo_pull_request --action list --created-by-me true
amcp tools <server>                      # compact one-liners: tool(req*, opt): desc
amcp tools <server> --full               # full JSON including nested schemas
amcp tools <server> -- <extra-args>      # pass args through to `agency mcp`
amcp datapedia-login                     # one-time browser sign-in for the native datapedia server
amcp ev2-rollout --service-id G --service-group S   # track a Managed SDP rollout incl. rings
```

Use `amcp search <task>` then the printed `amcp describe <server> <tool>`
for **every** route. `inventory` uses Agency help, directly managed servers,
cached MCP listings and the same `amcp-catalog.json` used by search and the
offline prompt router. It distinguishes unprobed, stale, cached and recently
unavailable listings. A catalog-only name is a hint, not a verified schema.
Installed CLI launchers and deferred native targets do not imply working auth.
`inventory` covers managed integrations, not every binary on PATH, editor
action or disabled plugin. Inspect a CLI's own help for its full command tree.

Broad search uses cached listings, the adjacent CLI catalog, and a few likely
uncached servers inferred from the query. `--server` scopes both MCP and
complementary routes. Specific local tasks need no MCP probe. Use `--server
<server> --refresh` for a fresh listing, or unscoped `--refresh` to scan all servers (slow, serial, and still
honors the auth negative cache). Listings expire after one day and live in
`${XDG_CACHE_HOME:-~/.cache}/amcp/tools-v1`. A missing match is not proof that
an unprobed server lacks the tool. Discovery never runs `tools/call`; a fresh
scoped listing or description uses the cache without starting the server.
Only MCP targets use `amcp call`. CLI and recipe descriptions show usage or
help. `Copilot tool_search:` means load that native schema in the current chat,
not a shell command. Examples are never executed by discovery.

`describe` shows the parameters and a shell-quoted example for editing. Typed
flags use kebab-case parameter names and JSON values for booleans, numbers,
arrays and objects; strings are passed as text. For complex schemas prefer the
original JSON call. ADO discovery and typed calls default to `--org msazure`;
existing JSON calls keep their existing pass-through behavior.

The read/write label is advisory, not a permission check. Multipurpose or
unknown tools can be marked write even when a particular action only reads.
`amcp call` prints a warning on stderr for write operations, but does not stop
them. Obtain required user approval before calling and follow the domain runbook;
the warning is not approval.

On the Linux devbox, the Agent Host has its own GitHub MCP switch, separate from
`copilot mcp disable github-mcp-server`. Its unmanaged
`~/.vscode-server/data/User/globalStorage/agent-host-config.json` was backed up
before setting only `githubMcpServerEnabled` to `false`. A new chat still saw the
route until GitHub MCP was disabled in Customization. A subsequent fresh chat
confirmed that GitHub tools and routing were absent while Google Workspace,
Google Maps, and Telegram remained registered. The running host can rewrite
the JSON with its in-memory settings, so verify the actual tool list in a fresh
chat, not just the file. Use `gh` for GitHub.

Four servers are **dnx-launched vendor MCP servers** rather than agency proxies —
`ev2`, `geneva-monitoring`, `geneva-actions`, `dgrep`. They are called exactly like
any other server; see the server-notes file for their traps:

```sh
amcp tools geneva-monitoring                          # 69 tools, works headlessly
amcp call geneva-monitoring tenant_search_by_prefix '{"accountPrefix":"AKS"}'
amcp call geneva-monitoring health_get_topologies '{}'
amcp call geneva-actions operation_find '{"query":"..."}'   # needs dSTS sign-in
amcp call dgrep dgrep_auth_status '{}'                      # needs browser sign-in
```

## ASI

Start with `amcp search asi <task>` (e.g. `saved query`, `发布`, `升级`).
`asi` starts the official ASI stdio server using the AKS Agent Harness launcher
`~/.aks/bin/asi`. It exposes ASI content search, saved page/query definitions, and
authoring schemas; it does not forward Kusto execution, ASI writes, or arguments
after `--`. Prefer this path over duplicate `asi knowledge search`/`query get`
commands. Search returns summaries; use the exact result name and service for
the definition. Review `query.queryText`, parameters, `query.dataSource`,
time range and row limits before running any KQL through Kusto.

```sh
export AKS_AGENT_HARNESS_TELEMETRY=0
amcp describe asi explore_content
amcp call asi explore_content '{"text":"pod restart","serviceId":"AKS","type":["Query"]}'
amcp describe asi get_content
amcp call asi get_content '{"type":"Query","serviceId":"AKS","name":"<exact result name>"}'
amcp describe kusto kusto_query
amcp describe asi query-publish       # CLI help only, not a write
amcp describe asi cli-version
```

`amcp inventory asi` also covers CLI authoring, validation, dry-run compile,
page sync, saved-version publish and cluster migration. Inspect the installed
help before use. `query publish` reactivates a saved version, not a file;
`query execute` is live REST, **not KQL**. Confirm content, service and
environment (default Production) and get exact approval before any write.
The harness launcher pins a version; `version list --top 3` checks available
versions. Standalone `upgrade` (even `--dry-run`) fails its install check here.
Update via the harness distribution only with approval, not by replacing the
launcher, enabling plugins or adding a scheduled updater.

## MCP schemas and health

`amcp tools <server>` prints a compact, token-cheap summary — one line per tool
as `tool_name(req1*, req2*, opt1, opt2): first line of description` (params
marked `*` are required). This is ~5x smaller than the raw JSON, so it's the
fast way to see what a server offers. When you actually need a tool's parameter
types/enums to build `call` args, re-run with `--full` to get the JSON schemas.

**Health checks must exercise a real read, not only `tools/list`.** Native REST
facades can list static tools while logged out, and Geneva servers can discover
tools before authenticating to their backend. JSON-RPC, HTTP and MCP `isError`
failures now exit **1** (consent-required remains **3**) while preserving the
error payload. Do not treat exit zero from older amcp versions as proof of health.

Each one-shot MCP call now discovers tools inside the same initialized session
before calling the requested tool, for both stdio and direct HTTP transports.
This is required by the current Graph proxy and also fixes Calendar's
session-not-found calls. HTTP initialization-notification errors are surfaced
immediately rather than ignored. Authentication recovery can read the resource's
OAuth metadata when Agency's challenge/log omits its scope. Cached Agent365
servers request their explicit `McpServers.*.All` permission with the Agent365
client, instead of reusing an under-scoped Azure CLI token.

Regression checks for the standalone caller:

```sh
python3 -m unittest discover -s ~/.dotfiles/home/.local/lib/amcp/tests -v
```

Examples:

```sh
amcp tools kusto                         # compact overview of kusto's 13 tools
amcp tools ado -- --org msazure          # compact; pass-through args go after --
amcp tools ado --full -- --org msazure   # full schemas + pass-through
amcp call icm get_incident_details_by_id '{"incidentId":123456789}'
```

## PR watching: prefer Agency watch

For "watch this PR", "wait for checks", "finish-pr", or "notify me when the PR
needs attention", prefer the native watcher over repeated model-driven ADO/GitHub
queries. Supply the full PR URL, especially outside its repository. Start with a
single read-only preview:

```sh
agency watch finish-pr '<full PR URL>' --once --dry-run --json
```

`--dry-run` reports without changing PR state or GitHub account bindings.
Do not silently remove it: an ordinary request to monitor does not authorize
requeueing policies, updating branches, resolving comments, or merging anything.
Writable `finish-pr` can requeue expired ADO policies and attempt target-branch
merges for reported conflicts; it never force-pushes. Explain the proposed
changes and get approval before enabling writable mode. If dry-run returns
immediately, do not claim a persistent read-only watch is running.

After approval, use the normal native CLI (default polling interval 120 seconds):

```sh
timeout --signal=TERM --kill-after=10s 35m \
  agency watch finish-pr '<full PR URL>' --interval 120 --json
```

Run waits as attached async tasks with a hard timeout and completion notification,
as described in `async-monitoring-pattern.md`; do not launch a detached silent
poller. Report the terminal outcome (merged, abandoned, actionable handoff,
failure, or timeout), not just "watcher started". Do not invoke write mode merely
to test connectivity.

The MCP equivalents are `finish_pull_request` and `check_pull_request_feedback`
on the `watch` server. Discover their current schemas first. MCP wait parameters
are `max_wait_seconds` (default 1800) and `interval_seconds` (default 120).
When using amcp, raise `AMCP_TIMEOUT` above the requested wait and put a larger
outer hard timeout around the command; its default 60-second timeout is too short.
The native CLI avoids that extra amcp timeout layer.

Treat returned snapshot tokens as opaque. Delivery does not acknowledge the
work. Before pushing or resolving a captured review thread, use the read-only
`--check-snapshot <token>` (or `check_pull_request_feedback`) and inspect changed
threads. Only acknowledge actually handled/deferred work using the exact returned
thread/comment IDs and policy keys. Do not equate acknowledgment with successful
CI or resolution. PR-write approval does not grant permission to write an IcM.

## Gateway: client-owned persistent MCP

The `agency-gateway` registration was removed from the personal Copilot config
`~/.copilot/mcp-config.json`. Use direct `amcp` calls instead; do not recreate the
registration unless explicitly requested. Start a new Copilot/SDK session or
reload MCP servers to pick up the removal; a running session need not hot-reload
it. The lifecycle and workflow below apply only if Gateway is explicitly
configured again. Its process is client-owned for the connection lifetime, not a
systemd service, HTTP listener, or cross-client shared daemon. Agency CLI also
reads this global file unless `--profile-only` excludes ambient MCP sources.

The previous command was `/usr/bin/env -u COPILOT_AGENT_SESSION_ID
~/.config/agency/CurrentVersion/agency mcp gateway` (the JSON uses the absolute
home path, not an unexpanded tilde). Removing the marker preserves the existing
normal cached-token behavior for Agency's child `az` calls, consistent with amcp.
Do not put access tokens in the configuration.

Use the connected `agency-gateway` tools when available:

1. `search_tools` to find the registry's exact toolset ID; `list_categories` and
   `list_toolsets` can help discover domains.
2. `load_toolset`, passing only backend configuration in `toolset_args` (for ADO,
   `{"organization":"msazure"}`). Capture its returned canonical toolset ID.
3. `get_tool_schema` with that ID and an actual returned tool name. Read both
   description and `inputSchema`; do not infer arguments from names.
4. `call_tool` with `toolset_id`, `tool_name`, and an `arguments` object built
   from that schema. All three are required, even when arguments are empty.
5. Reuse loaded toolsets within the connection. Inspect `list_active_toolsets`
   and `unload_toolset` when finished with a backend to reduce standing context.

Do not preload all toolsets or guess canonical IDs when multiple organizations
create auto-mux instances. A client disconnect/restart loses loaded backend
state; search and load again. Gateway does not bypass backend auth, VPN, access
checks or write approval. If an Agency backend cannot authenticate headlessly,
report the exact error and use direct amcp where its auth fallback is appropriate.

`amcp tools gateway` and one-shot registry searches remain useful for inspection,
but **do not** split load/schema/call into separate `amcp call gateway ...`
processes and expect them to share state. Do not add a second duplicate Gateway
to the native VS Code MCP settings unless a separate native Chat client needs it;
this registration is for Copilot/SDK clients using the personal Copilot config.

**Never guess a tool name — run `amcp tools <server>` first.** Plausible-looking
names often don't exist (icm has no `get_incident`; it's
`get_incident_details_by_id`), and a wrong name costs a full round-trip with a
`-32602 Unknown tool` error. Handy icm ones:

| Need | Tool / args |
|---|---|
| Incident fields (title, sev, state, team, owner) | `get_incident_details_by_id {"incidentId": N}` |
| Full metadata + context | `get_incident_context {"incidentId": N}` |
| AI summary | `get_ai_summary {"incidentId": N}` |
| Discussion + insights | `get_incident_discussion_entries_and_insights {"request": {...}}` |
| Find/filter incidents | `search_incidents {"incidentAdvancedSearchRequest": {...}}` |
| Who am I (contact id/alias) | `get_my_icm_context {}` |

Incident bodies come back as HTML inside `content[0].text` (itself a JSON string),
often with a giant base64 `<img>` sparkline — decode, strip tags, and drop `<img>`
before printing rather than dumping the raw payload into context.

## Recipes (prefer these over raw `call` — they encode the correct fields/format)

`amcp ado-bug` creates an ADO work item **as a child** of a parent, in ONE
command, with my ADO defaults baked in (project `CloudNativeCompute`, org
`msazure`, tags empty). **Area/iteration are resolved, never hardcoded**: explicit
`--area`/`--iter` → the parent work item's values → ADO's current iteration for
the team (`work action=list_team_iterations timeframe=current`) → **exit 2 asking
for `--iter`** rather than guess a sprint. It does `add_child`
then a follow-up `update` for
the fields `add_child` can't set (`AssignedTo`, and `ReproSteps` for Bugs).
Use this instead of hand-crafting `wit_work_item_write` — it avoids the schema
trial-and-error (`add_child` needs `items` not `fields`; `update` needs JSON-Patch
`updates`; Bug description must go to `ReproSteps`, Task/PBI to `Description`).

```sh
# Bug (default): description -> Repro Steps
amcp ado-bug --parent 38667741 --title "..." --html-file /tmp/repro.html --assign xingfeixu@microsoft.com

# Task: --type Task; description -> Description (Task has no Repro Steps)
amcp ado-bug --type Task --parent 38667741 --title "..." --html "<b>...</b>" --assign xingfeixu@microsoft.com

# Preview the exact JSON-RPC payloads without creating anything:
amcp ado-bug --parent N --title "..." --html-file F --dry-run
```

Flags: `--parent N` (required), `--title T` (required), one of
`--html-file F` / `--html H` / `--html-stdin`, `--assign UPN`, `--type Bug|Task|...`,
`--project P`, `--area A`, `--iter I`, `--org ORG`, `--dry-run`. Prints the new
work item `id`, URL, the resolved `areaPath`/`iterationPath`, and `resolved_from`
(e.g. `{"area":"parent","iter":"ado-current-iteration"}`) so it is obvious which
sprint it landed in and why. `ADO_DEFAULTS` at the top of `~/.local/bin/amcp`
holds project/area/team/org — it deliberately has **no** `iter` key. Edit there,
not at call sites. Backups: `~/.local/bin/amcp.bak.*`.

`amcp` also normalizes args for `wit_work_item_link_write`
`action:link_to_pull_request`, which is the one ADO tool that requires **GUIDs**
for `repositoryId` *and* `projectId`. Pass plain names (`"repositoryId":"aks-rp"`,
`"project":"CloudNativeCompute"`) and amcp resolves + caches them in
`~/.local/agency/amcp_ado_ids.json`; explicit GUIDs still pass through untouched.

`amcp ev2-rollout` tracks an **Ev2 Managed SDP rollout end to end**, including the
per-ring child rollouts that a bare `get_rollout_summary` does not show:

```sh
amcp ev2-rollout --service-id <guid> --service-group <name>            # latest rollout, Prod
amcp ev2-rollout --service-id <guid> --service-group <name> \
                 --rollout-id <guid> --endpoint Test --json
```

Flags: `--service-id`/`--service-group` (required), `--rollout-id` (default: most
recent), `--endpoint Test|Prod` (default **Prod**), `--count 1-5`, `--shallow`
(ring status without a per-ring round trip), `--no-rings`, `--json`.

Use it instead of hand-calling `get_rollout_summary`: Managed SDP hangs the
`RingRolloutId` off a **child** stage, so the parent's is routinely `null` and it is
easy to wrongly conclude "this isn't ring-based". The recipe walks every stage,
expands each ring, and normalizes Ev2's several spellings of "absent" (the literal
string `"None"`, `0` for enums/counters, an all-null `ErrorInfo`, and
`0001-01-01T00:00:00` for "hasn't ended"). Full field-level notes, the
`ALLOWED_EV2_ENDPOINTS` hard guard, and the `dnx` wrapper requirement are in the
server-notes instructions.

For AKS the `serviceId` is `f1d1800e-d38e-41f2-b63c-72d59ecaf9c0` (the AKS service
tree GUID — same one the privacy tooling uses); it owns ~294 service groups, so
list them with
`amcp call ev2 get_service_group_registration '{"serviceIdentifier":"f1d1800e-…","endpoint":"Prod"}'`.
