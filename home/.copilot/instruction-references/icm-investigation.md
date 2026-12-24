---
keywords: [icm, incident, live-site, livesite, on-call, oncall, cri, sev2, production debugging, mitigation, icm queue, oncall queue, owningteamid, devinfra queue, ostc triage, aks rp queue, cluster crud, ccp mp secops, tsg, context-sync, aks-harness-icm, aks-harness-ksl, security incident, s360, cve]
last_verified: 2026-12-23
verified_by: hub subagent 2026-12-23 (team ids via amcp icm get_team_by_id; CLI --help and read-only incident query run)
sources: [amcp icm get_team_by_id + search_teams_or_services (2026-12-23), ~/hub/state/automations.md intake row, aks-wiki ICM-queues.md, ~/repo/aks-skills aks-agent-harness-preview/skills/{aks-agent-harness,aks-incident-troubleshoot}/SKILL.md + workflows/{incident,security-incident}.md, ADO WI 40991318]
freshness_days: 60
---

# Reference: investigating an IcM incident

Applies to any session whose purpose is **investigating an IcM incident** — on-call
triage, CRI follow-up, a Sev2 system alert, or "what happened with incident N".

## Queues — which IcM queues are ours

Two kinds of queue land on me. The three DevInfra queues are mine every day (the
09:30 intake automation lists them). The AKS queues are mine only during my turn
on the big AKS on-call rotation; outside that turn, treat them as read-only context.
Team ids below were confirmed on 2026-12-23 with `amcp call icm get_team_by_id
'{"teamId":N}'`; the dashboard for any of them is
`https://portal.microsofticm.com/imp/v3/administration/teamdashboard/details?id=<id>`.

| Queue (`Tenant\Team` as IcM shows it) | Display name | Team id | When it is ours |
|---|---|---|---|
| `AZUREKUBERNETESSERVICE\DevInfra` | Dev Infra | 77638 ✓ | DevInfra, daily |
| `OSTC_SUBSCRIPTIONCONTAINER\Triage` | Triage | 142544 ✓ | DevInfra, daily (OSTC subscription container) |
| `OSTC_SUBSCRIPTIONCONTAINER\IncidentManager` | Incident Manager | 142546 ✓ | DevInfra, daily (OSTC subscription container) |
| `AZURECONTAINERSERVICE\RP` | RP | 50381 ✓ | AKS on-call rotation: default CRI queue, untriaged work |
| `AZUREKUBERNETESSERVICE\ClusterCRUD` | Cluster CRUD | 74059 ✓ | AKS on-call rotation: triaged sub-queue |
| `AZUREKUBERNETESSERVICE\CCPandManagementPlane` | CCP MP SecOps | 118299 ✓ | AKS on-call rotation: triaged sub-queue (wiki calls it "CCP Management Plane and SecOps") |

Note the AKS RP queue still lives under the old `AZURECONTAINERSERVICE` public id
even though its tenant is "Azure Kubernetes Service" (tenant id 22547); the OSTC
queues are tenant `OSTC_SubscriptionContainer` (39867). `get_teams_by_public_id`
returned an empty list for every one of these, including valid ones, so look ids
up with `get_team_by_id`, or browse a whole tenant with `amcp call icm
search_teams_or_services '{"request":{"serviceId":22547,"top":100}}'`.

To list what is open in a queue, read-only:

```sh
export AKS_AGENT_HARNESS_TELEMETRY=0
~/.aks/bin/aks-harness-icm incident query --filter "OwningTeamId eq 77638 and State eq 'Active'" --top 20
~/.aks/bin/aks-harness-icm incident query --filter "OwningTeamId eq 50381 and State ne 'Resolved'" --top 20 --output json
```

`OwningTeamId` is an Int64, so a quoted `Tenant\Team` string fails with HTTP 400.
`contains(Title,'...')` works and `startswith()` is rejected. The JSON `count` is
the number of rows returned (capped by `--top`), not the queue total, and a failure
comes back in an `error` field, so check it before reading an empty list as "queue
clear". In this listing `owning_team` is the team name, while `incident show`
reports the numeric id. Only top-level incidents are returned unless you add
`--include-children`.

For which sub-queue owns what, and the "Doesn't handle" lists, see "Routing an
incident" below; that wiki page is authoritative.

## Tools, in the order to reach for them

### 1. General incident investigation — the harness CLIs

Start with `amcp search --server icm <task>`; `amcp inventory icm` covers the
harness, recipes and known MCP operations. Follow `amcp describe` for usage.
Read the incident and discussion first; discovery is never approval to write.

The `aks-agent-harness-preview` plugin is disabled on this devbox, so its slash
commands (`/aks-agent-harness-preview:aks-incident-troubleshoot`,
`/aks-agent-harness-preview:aks-agent-harness`) no longer exist. The CLIs it
installed under `~/.aks/bin` still work (verified 2026-12-23); call them by full
path, set `AKS_AGENT_HARNESS_TELEMETRY=0`, and run `--help` before the first
functional call in a task, since they change often.

| Need | Command |
|---|---|
| Read one incident (Markdown, discussions inlined) | `~/.aks/bin/aks-harness-icm incident show <id> [--output json] [--exclude-discussions]` |
| Keep screenshots | `... incident show <id> --output-dir ./incident-<id> --download-images` (a project dir, never `/tmp`) |
| List a queue or saved query | `~/.aks/bin/aks-harness-icm incident query <saved-query-id or link>` or `--filter "<OData>"` (see Queues) |
| Find a TSG by symptom | `~/.aks/bin/context-sync search --in aks/aks-troubleshooting-guide '<symptom>'` |
| Read a TSG | `~/.aks/bin/context-sync get aks/aks-troubleshooting-guide@latest/<path>` |
| Search past incidents, Teams, on-call digest too | `~/.aks/bin/context-sync search --in troubleshoot-knowledge '<symptom>'` |
| AKS Kusto schema and curated query patterns, offline | `~/.aks/bin/aks-harness-kql schema guide` |
| Run a parameterised `.kql` / ad-hoc KQL | `aks-harness-kql execute <file.kql> -p '_param=value'` (single-quote `-p`) / `aks-harness-kql query --cluster aks --database AKSprod --query '...'` |
| Curated ASI queries and pages | `amcp describe asi explore_content` then `amcp describe asi get_content` ([example](agency-mcp-usage.md#asi)) |
| The KQL behind an ADX dashboard linked from the incident | `~/.aks/bin/aks-harness-adx-dashboard inspect ...` / `query ...` |
| Historical CCP / underlay pod and node state (kubectl over Kusto) | `~/.aks/bin/aks-harness-ksl get po -n <ns> --start <RFC3339> --duration 1h`, also `describe`, `logs`, `events` |
| Search, similar incidents, owning team by name, writes | `amcp icm` tools (see §3a); `amcp search --server icm <words>` first |

`aks-harness-ksl` reads the `AKSinfra` snapshot tables on `akshuba.centralus` and
is configured once with `aks-harness-ksl config set --underlay <UnderlayName>
--kusto-cluster https://akshuba.centralus.kusto.windows.net --database AKSinfra`.
Always pass `--start` and `--duration` for an old incident. It sees only CCP pods
and underlay nodes, never the customer's overlay. On 2026-12-23 both `ksl ping` and
`ksl get` returned 403 Forbidden for my identity, so expect to need AKSinfra read
access before relying on it.

The investigation flow worth keeping from the harness's incident skill:

1. **Fetch and extract.** `incident show` gives title, severity, state, creation
   time, owning team, affected resource, the Trigger KQL (decoded, parameters
   bound), the human TSG link, and the full discussion. Read the discussion first
   (see "Read the incident before investigating it").
2. **Classify.** A title like `[AKS Runner][<env>][<tenant>] runner is unhealthy in
   this region` is a Runner incident (see §2). An incident with a Trigger KQL, or
   machine-filed with a TSG link, is a QoS/system alert; `[AKS Application CVE]` and
   `[AKS Container CVE]` alerts are CVE tracking (see the Security section). A
   `CRI-AKS |` title, an `AKSManagedCluster` resource, or anything else is a CRI.
3. **Resolve the human TSG locally.** The TSG link points at eng.ms, which needs a
   browser. Take the slug from the URL and run `context-sync grep -i '<slug>' --in
   aks/aks-troubleshooting-guide@latest -m 5`, then `context-sync get` the matched
   path.
4. **Query the layer that failed, on that layer's cluster.** RP failures live in
   `AKSprod` (`FrontEnd*`, `Async*`, `OutgoingRequestTrace`) on `akshuba.centralus`,
   with ARM in `ARMProd` on `armprodgbl.eastus`. Underlay and CCP state is
   `aks-harness-ksl` plus `AKSinfra` (`ProcessInfo`, `UnderlayKubelet`,
   `KubeNodeSnapshot`). The customer overlay is only visible through `KubeAudit` in
   `AKSccplogs` on `akshuba.centralus`, keyed by `cluster_id` (the 24-hex ccpID from
   `ManagedClusterSnapshot.namespace`). An empty result from the wrong cluster is
   not evidence that the component was absent.
5. **Descend to a cause.** "Not ready", "timed out", "transient" and
   "self-resolved" are states to explain, not root causes. BRAIN and CoBe
   correlation notes are unverified hypotheses; test them against this incident's
   own timeline (see `incident-hypothesis-discipline.md`).
6. **Correlate once, at the end.** After you have a telemetry-backed finding, read
   `context-sync get aks/oncall-digest@latest/current.md` for cross-incident
   patterns. Reading it earlier anchors you on someone else's conclusion.
7. **Security check before anything is written back.** If the incident or the
   evidence shows a possible security event, stop and follow the Security section
   below before posting or mitigating.

Source for the flow: `~/repo/aks-skills/aks-agent-harness-preview/skills/` (raw
material only; this section is the version to follow).

### 2. Runner / E2E failures — `e2e-investigation.md`

Anything of the form `[AKS Runner][<env>][<region>] runner is unhealthy in this
region`, an E2E pipeline alert, or a TestSuite/e2e-controller problem follows the
E2E runbook (`e2e-investigation.md` in this folder), not the general flow. The
`/diagnose-e2e`, `autoreversion` and `babysit-e2e-build` skills came from the
now-disabled aks-skills plugins; use that runbook instead.

### 3. Has someone already looked at this? — Teams + IcM MCP

**Before** doing your own investigation, spend one round trip checking whether this
is already known:

- Search the **[AKS On Call](https://teams.microsoft.com/l/channel/19%3A4758c01d7d634aa6b6c86a5a2e81451b%40thread.skype/AKS%20On%20Call?groupId=e121dbfd-0ec1-40ea-8af5-26075f6a731b&tenantId=72f988bf-86f1-41af-91ab-2d7cd011db47)**
  channel for the incident id, the cluster/underlay name, or the alert title.
  Channel ids for deep links (see the Teams-triage instructions for the link format):
  - `channelId` = `19:4758c01d7d634aa6b6c86a5a2e81451b@thread.skype`
  - `groupId`   = `e121dbfd-0ec1-40ea-8af5-26075f6a731b`
  - `tenantId`  = `72f988bf-86f1-41af-91ab-2d7cd011db47`
- Look for **recent similar incidents** via the IcM MCP (see the next section for
  which of the two IcM clients to use):
  ```sh
  amcp call icm search_incidents '{"incidentAdvancedSearchRequest":{...}}'
  amcp call icm get_incident_discussion_entries_and_insights '{"request":{...}}'
  ```
  Never guess a tool name — `amcp tools icm` first.

A repeat of a known issue usually turns a 40-minute investigation into a link.

### 3a. Two IcM clients — `aks-harness-icm` vs `amcp call icm`

They are **not** alternatives; they are complementary, and the default is the CLI.

| | `aks-harness-icm` (CLI) | `amcp call icm` (MCP) |
|---|---|---|
| Where | `~/.aks/bin/aks-harness-icm` (installed) | agency `icm` server, 38 tools |
| Surface | `incident show` / `query` / `resolve` / `reactivate` | full read **and** write |
| Output | **clean Markdown** (or JSON), discussions inlined chronologically | **raw HTML with `\u003C` escaping** |
| Auth | `az account get-access-token`, stdlib only | header-auth via `amcp` |

**Default to `aks-harness-icm incident show <id>` for reading an incident.** Verified
side by side on 747378827: the MCP returns the summary as escaped HTML
(`\u003Cdiv\u003E…`) that costs tokens and needs decoding, while the CLI returns
rendered Markdown with the discussion thread already in time order.

Three things only the CLI gives you:

- **`trigger_kqls` — the alert's own KQL, decoded.** It pulls the gzip+base64 query
  out of the incident's deeplinks (`*.kusto.windows.net`,
  `portal.microsoftgeneva.com`, `dataexplorer.azure.com`) and hands you a runnable
  query **with the alert's real parameters already bound**. On 746692234 it produced
  the monitor's query with `_startTime` / `_endTime` / `_region = "koreasouth"`
  filled in. This is usually the fastest possible start to a system-alert
  investigation — do not hand-write a query before checking it.
- **`--download-images`** decodes the embedded base64 sparklines into an `images/`
  directory and rewrites the Markdown references, instead of dumping a giant data
  URI into context.
- **`tsg_id`** — the human-written TSG attached to the incident.

Three things only the MCP gives you:

- **Human-readable triage metadata.** The CLI reports `owning_team` as a **numeric
  id** (`"118299"`), the MCP resolves it to `owningTeamName: "CCP MP SecOps"`. The
  number is still useful — it cross-references the queue ids on the ICM-queues wiki
  page (118299 *is* the CCP MP SecOps sub-queue).
- **Fields the CLI does not carry at all**: `assignedTo`, `contactAlias`, `hitCount`,
  `howFixed` (e.g. `"By Design"`), `isCustomerImpacting`, `isNoise`,
  `isSecurityRisk`, `isSupportEngagement`, `impactStartTime`, `mitigateTime` /
  `mitigateData`, `tags`, `type`. These are what you need to judge whether an alert
  was noise or real, and how a sibling was closed.
- **Search and write.** `search_incidents`, `get_ai_summary`, `get_incident_context`,
  and the whole write surface (`post_discussion_entry`, `update_incident`,
  `transfer`, ack/mitigate/…). The CLI writes only `resolve` / `reactivate`, and
  gates them behind an explicit `--yes` (with `--dry-run` to preview).

So in practice:

| Need | Use |
|---|---|
| Read one incident, understand what happened | **CLI** `incident show <id>` |
| The query the alert itself fired on | **CLI** `trigger_kqls` |
| Is it noise / customer-impacting / how was a sibling fixed | **MCP** `get_incident_details_by_id` |
| Which team owns it, by name | **MCP** (`owningTeamName`) |
| Find similar / sibling incidents | **MCP** `search_incidents` |
| Run a saved IcM query or raw OData `$filter` | **CLI** `incident query` |
| Post anything back to the incident | **MCP** `post_discussion_entry` — it works; see "Posting a discussion" below before doubting it |

Two operational notes: the CLI tries the `api/user` OData surface first and falls
back to `api2/incidentapi` (some large MSRC-connector ids only resolve on one), and
it **degrades instead of failing** when only discussions are 403 — the entity still
renders with `discussions_error` set. If `AKS_HARNESS_ICM_DISABLED_MESSAGE` is set
the CLI short-circuits by design (that tenant's identity has no IcM access), which
is a signal to use the MCP, not a bug to debug.

⚠️ **The CLI's `## Discussions` section shows only hand-typed entries.** It is built
from the OData `DescriptionEntries` collection, which does not contain API-posted
entries. **Never use the CLI to check whether your own post landed** — it will
always look missing. Use `get_incident_discussion_entries_and_insights` (MCP); see
the posting section below.

### 4. TSG — `context-sync`, then `~/repo/aks-troubleshooting-guide`

The published AKS Troubleshooting Guide (aka.ms/aks/tsg) is synced as the
`aks/aks-troubleshooting-guide` context-sync collection. Search it by symptom with
`~/.aks/bin/context-sync search --in aks/aks-troubleshooting-guide '<symptom>'`
(hybrid ranked plus literal matches; the DOCUMENT column is the path) and read a
hit with `~/.aks/bin/context-sync get aks/aks-troubleshooting-guide@latest/<path>`.
The local clone `~/repo/aks-troubleshooting-guide` is the grep fallback (`doc/`).
It is the canonical answer for known failure modes, so cite the TSG page rather
than re-deriving its content.

### 5. Geneva Actions — `~/repo/Compute-ContainerServices-GenevaActions`

The source of the AKS Geneva Actions (the JIT-invocable operational actions). Read
`src/` there when you need to know **what an action actually does**, what
parameters it takes, or whether an action exists for a given remediation — instead
of guessing from the Geneva portal UI.

#### ⚠️ ALWAYS supply the Endpoint (region) — it is not in the source code

Every Geneva Action invocation needs an **Endpoint**, i.e. the **region the cluster
lives in**. It is a portal/ACIS-level selector, so it does **not** appear in the
operation's `Parameters` list in `src/` — which makes it exactly the thing that gets
forgotten. **When handing me an action to run, always include the Endpoint together
with the parameters**, never just the parameter table.

Resolve the region from telemetry rather than assuming — one query gives it plus
three cross-checks:

```kql
// cluster: akshuba.centralus   database: AKSprod
ManagedClusterSnapshot
| where PreciseTimeStamp > ago(6h)
| where clusterName == "<cluster>"
| summarize arg_max(PreciseTimeStamp, *) by clusterName
| project clusterName, location, RPTenant, UnderlayName,
          managedClusterResourceGroup, Cloud, Environment
```

`location` **is** the Endpoint. Confirm it against `RPTenant`, the `MC_<rg>_<cluster>_<region>`
suffix of `managedClusterResourceGroup`, and the `hcp-underlay-<region>-cx-N` underlay
name — all four must agree. `Cloud`/`Environment` tell you whether it is Public prod
at all (a Mooncake/Fairfax cluster is a SAW job — see §6).

#### Node log collection — `CustomerNode - Run VM read command`

The action for pulling logs off a customer agent node — source at
`src/AKSExtension/Operations/Lockbox/LockboxCustomerNodeRunVMReadCommandOperation.cs`.
Two parameters are routinely filled in wrong:

- **`ResourceGroup` is the CUSTOMER RG, not the `MC_` node RG.** The URL is built as
  the ManagedCluster ARM path (`ManagedClusterRelativeUri`):
  `admin/subscriptions/{sub}/resourceGroups/{rg}/providers/Microsoft.ContainerService/managedclusters/{resource}/nodes/{vmName}/actions/{action}`.
  Passing `MC_...` yields a 404.
- **`VmName` is `<vmss-name>_<decimal instanceId>`, NOT the Kubernetes node name.**
  Per `AKSVmName.HelpText`: `aks-nodepool1-40022152-vmss_1`. So `..._10`, never
  `...vmss00000a`. The k8s node suffix is **base36** — convert it (`00000a` → 10,
  `00001P` → 61) before filling this in.

`Action` values (`AKSActionNameReadOnly`): `getKubeletLog`, `getClusterProvisionLog`,
`getCloudInitOutputLog`, `getContainerdLog`, `getContainerdPanicLog`,
`getTunnelFrontLog`, `getDockerDaemonLog`, `getCalicoNodeLog`,
`getCalicoInstallCNILog`, `getPrivateClusterHostsConfigAgentLog`.

These sit in `LockboxCustomerDataOperationGroup` with
`DataClassificationLevel.CustomerContent` → **JIT + Customer Lockbox approval
required**. Flag that lead time to whoever is waiting on the data.

When a node "boots fine but never registers", also queue the **control sample**: the
same action against a healthy node in the same cluster, so the two logs can be diffed.

### 6. Sovereign clouds (MC / FF) — hand me the KQL, don't run it

Mooncake (China) and Fairfax (USGov) Kusto is only reachable from a **SAW**. Do
**not** attempt to query it, and do not report "access denied" as a finding.
Instead **produce the finished KQL** — fully parameterised, with the cluster and
database named — so I can paste it on the SAW, e.g.:

```
// cluster: <mc/ff cluster>   database: <db>
<query>
```

Public-cloud queries you run yourself; MC/FF you write out.

### 7. Release status — the ev2 MCP (see `ev2-release.md`)

To answer "is the fix out yet / which regions have it / what is rolling now"
(the `/experimental:release-tracker` skill is gone with the aks-skills plugins):

```
amcp ev2-rollout --service-id f1d1800e-d38e-41f2-b63c-72d59ecaf9c0 --service-group <name>
```

`f1d1800e-d38e-41f2-b63c-72d59ecaf9c0` is the AKS service tree id. Use the
`amcp ev2-rollout` recipe rather than hand-calling `get_rollout_summary` — Managed
SDP hangs `RingRolloutId` off a *child* stage, so the parent's is routinely null.
See the agency MCP server-notes instructions for the field-level traps.

#### ⚠️ "Why is this rollout stuck?" — a clean top level does NOT mean healthy

`RolloutOperationInfo` is the **wrong place to judge health**. On a real stuck AKS RP
rollout it read `Status: Running`, `InterventionState: None`, `RunningManualWaits: 0`
and an all-null `ErrorInfo` — while three deployment/health actions underneath had
already **Failed**. Per-action failures do not bubble up to the parent. I read the top
level, concluded "healthy, just soaking", and contradicted a colleague who had said
days earlier that the rollout looked failed. He was right.

Always drill into
`ResourceGroups[].Resources[].Actions[].{Status, ActionOperationInfo.ErrorInfo}`:

```sh
amcp ev2-rollout --service-id <svc> --service-group <sg> --rollout-id <id> --json
# then walk ResourceGroups[] -> Resources[] -> Actions[]; look for Status Failed
amcp call ev2 get_rollout_details '{"serviceId":"…","serviceGroupName":"…",
  "rolloutId":"…","filterResourceGroups":"health-check-<region>-1",
  "includeStatusMessages":true,"endpoint":"Prod"}'
```

`get_rollout_details` **requires** at least one filter, and its payload arrives under
**`structuredContent`**, not in `content[0].text` (which is only a one-line
"Retrieved detailed operations…" banner). Parsing the banner looks like an empty result.

Two more things that hide the real state:

- **A health check that times out looks like progress.** `mdmhealthcheck` honors
  `maxElasticDurationInMinutes` (360 = 6h), so each attempt burns six hours before it
  fails. Three consecutive failures span nearly a day while the stage still says
  "Running". Ev2 auto-retries ~5 times, then stops and waits for a human to click
  Retry/Skip — see the Managed SDP TSG.
- **The gates are sequential, and clearing one reveals the next.** After
  `aksbinversionvalidation` finally passed, the same resource group immediately showed
  `mdmhealthcheck/aksrunnerv2health` `CheckInProgress` with
  **`maxElasticDurationInMinutes: 1260` (21 hours)**. So "the failing check went away"
  is not "the stage is about to finish" — re-read the action list and check the *new*
  in-progress action's elastic window before quoting any ETA.
- **Every failed action files its own IcM**, carried in `ErrorInfo.IncidentId` /
  `IncidentLink`. Those are worth pulling: they are the fastest confirmation that a
  failure is real. But note they are routinely **Sev 3 owned by
  `ev2 notification (testing)`**, a queue nobody watches — three of them sat ACTIVE
  and unacknowledged for a day. Their absence from anyone's radar is not evidence
  that the rollout is fine.

#### ⚠️⚠️ Follow the causal chain upward — the health check is usually the symptom

The single biggest error I made: I found a failing version-validation health check
(`aksbinversion_mono_version_check` reporting `SomeErrorReports` because the region
was half-upgraded) and reported **that** as the root cause. It was the last link in
the chain, not the first. The real order was:

```
an E2E scenario fails in the canary region      <- ROOT CAUSE
   -> runner signal goes unhealthy (its own Sev 2 IcM, owned by the feature team)
      -> progressive rollout is gated on the runner signal and stops advancing
         -> the region stays half-upgraded (some replicas new, some old)
            -> the binary-version watchdog reports unhealthy
               -> mdmhealthcheck fails every 6h            <- what I saw first
```

So when a Managed SDP rollout is stuck at canary, **do not stop at the Ev2 error**.
Ask what the rollout is *gated on*. For AKS that is normally the **runner signal**, so
search IcM for `[AKS Runner][<env>][<region>] runner is unhealthy in this region` and
read the failing scenario name — that names the actual defect and the owning team.
A version/health check failing is the expected *consequence* of a rollout that was
stopped for some other reason; treating it as the cause sends you to the wrong team.

**Ask the humans before writing the RCA.** The whole chain above was already stated in
the AKS On Call channel — the blocking IcM id, the failing scenario, and the fix PR —
hours before I derived a partial version of it from telemetry. Search Teams for the
region name and the release version first (§3); it is one round trip and it routinely
supplies the top of the chain, which telemetry alone cannot.

### 8. Kusto — the cluster/table catalog, and ARM logs

#### The catalog: `aks-kusto` in aks-skills

**Do not reconstruct the cluster/database map from memory** — aks-skills ships a
full one:

| File | What it holds |
|---|---|
| `~/repo/aks-skills/experimental/skills/aks-kusto/kusto-meta.md` | **The registry.** 16 clusters across AKS core / support / usage / platform, each with databases, key tables, retention, access group, and connection string. Plus a quick-reference card and a **deprecated-cluster list**. |
| `.../aks-kusto/kqls/` | ~1,440 ready-made `.kql` files |
| `.../aks-kusto/kusto_table_samples.md` | per-table sample rows |
| `.../aks-kusto/kusto_dashboard_kqls.md` | the dashboard queries |
| `.../ccpsecops-oncall/references/kusto-tables/` | 21 deep per-table docs (AKSprod / AKSinfra / AKSccplogs / AzureACEDb / AzureCP / Sparkle) — incl. `KubeAudit`, `Guard`, `OverlaymgrEvents`, `EnoEvents`, `UnderlayNodeInfo` |
| `.../aks-asi-kusto/references/queries.md` | curated cluster-diagnosis query templates |
| `.../kusto-query/` | the executor (`kusto_run.py`, `kusto_explore.py`) |

The registry covers far more than AKS: **ARM** (`armprodgbl.eastus`/`ARMProd`),
**CRP** (`azcore.centralus`/`Crp`), **NRP** (`nrp`), **ICM**
(`icmcluster`/`IcmDataWarehouse`), support (`supportrptwus3prod.westus3`,
`elixirdata.westus2`), usage/billing (`accia`, `apadata.westus`, `aipddprod`), and
E2E (`akse2e.westus2`, `aksdevinfragbprod.westus2`).

⚠️ **It is a doc, not ground truth — verify before trusting a specific entry.**
Two of its claims are wrong as of 2026-09 (both verified against the live clusters):

- **ARM: the direct table reference it documents does not work.** `kusto-meta.md`
  says `cluster('…armprodgbl…').database('ARMProd').HttpIncomingRequests`, which
  fails with `SEM0100: Failed to resolve table or column expression named
  'HttpIncomingRequests'`. Use the `macro-expand` form below.
- **`aksccplogs.centralus` is reachable but I lack DB access** (Kusto 403
  `UnauthorizedDatabaseAccessException`, serviceAlias `AKSCCPLOGS`) — that is an
  authorization result, not a missing cluster. **`akshuba.centralus` +
  `AKSccplogs` works** and is the path to use.

For anything the registry does not answer ("which table has X / what columns / who
owns it"), use the **`datapedia`** MCP — the Kusto data catalog:

```sh
amcp call datapedia SearchDataCatalog '{"searchText":"HttpIncomingRequests","top":5}'
amcp call datapedia GetDataset        '{"id":"<guid>"}'      # owner, cluster, db, sample KQL
amcp call datapedia GetDatasetColumns '{"id":"<guid>"}'
```

Always `SearchDataCatalog` first; the other tools take its **GUID**, not a table name.

#### Running queries — the `kusto` MCP

```sh
amcp call kusto kusto_query '{"cluster_uri":"https://<cluster>.kusto.windows.net","database":"<db>","query":"..."}'
```

Also useful: `kusto_list_entities`, `kusto_describe_database`,
`kusto_sample_entity`, `kusto_show_queryplan` (validates KQL **without running it**
— good for the MC/FF queries in §6), and `kusto_deeplink_from_query` to hand me a
clickable ADX link.

#### ARM logs — `armprodgbl.eastus` / `ARMProd`

<https://dataexplorer.azure.com/clusters/armprodgbl.eastus/databases/ARMProd>

ARM telemetry is sharded across an **entity group** (`ARMProdEG`), so query it with
`macro-expand`; the plain table reference does not resolve:

```kql
macro-expand isfuzzy=true ARMProdEG as X
(
    X.database('Requests').HttpIncomingRequests
    | take 1
)
```

Note the database inside the expansion is **`Requests`**, while the connection's
database is `ARMProd`. `macro-expand` returns **one row set per underlying
cluster**, so a `take 1` yields several rows and any aggregation must be repeated
on the outside.

### 9. Networking problems — the `eagleai` MCP

When the investigation centres on **Azure networking resources** (VPN Gateway,
ExpressRoute, Load Balancer, App Gateway, Front Door, Private Link, NSGs, VM
connectivity, topology), use EagleAI rather than the AKS control-plane path:

```sh
amcp tools eagleai
amcp call eagleai <tool> '{...}'
```

⚠️ It needs **MSFT-AzVPN**. Without the tunnel `amcp` returns
`{"error":"network-unreachable"}` — that is the network gate, not a credential
problem, so connect the VPN instead of debugging auth. Keep the AKS harness for
control-plane / node issues.

### 9a. Container Networking (DNC / CNS / CNI / Swift) — we CAN read ACN's Kusto

⚠️ **Do not assume partner telemetry is out of reach.** The AKS identity already
has read access to the **ACN (Azure Container Networking)** cluster — verified
2026-09-14 on IcM 865775785. Reach for it whenever an investigation lands on
`DNCCleanupServiceError`, Swift, DNC-RC, CNS, CNI, NC (network container), or
pod-subnet plumbing.

| Cloud | Cluster | Databases |
|---|---|---|
| Public | `https://aznwsdn.kusto.windows.net` | **`ACN`**, `aznwmds` |
| Fairfax | `https://aznwff.kusto.usgovcloudapi.net` | `aznwmds` |

The one table that matters is **`DNCCNSLogs`**:

```kql
// cluster https://aznwsdn.kusto.windows.net   database ACN
DNCCNSLogs
| where Timestamp > ago(1h)
| where Region == 'EastUS2EUAP'        // note: region casing is mixed, see below
| summarize count(), max(Timestamp) by Component
```

Columns: `Timestamp, Component (DNC|CNS|CNI), Message, Region, Subscription,
VMSS, VMName, VMId, Properties, OperationId`. `aznwmds` holds the ACN Kusto
**functions** (`Function -> ACN` folder), e.g. `GetNC('<ncid>')`.

**Three traps that made me wrongly report "no access" for a whole day:**

- **`dnc` / `dncrc` / `dncrp` are empty on this cluster.** Probing those and
  seeing 0 rows looks exactly like a permissions problem. It is not — query
  `DNCCNSLogs`.
- **The populated table uses `Timestamp`, not `TIMESTAMP`.** Filtering on the
  wrong case silently returns nothing.
- **Region casing is inconsistent**: `EastUS2EUAP` and `CentralUSEUAP` (not
  `eastus2euap`), while others are lowercase (`eastus2`, `westeurope`). Use
  `Region contains 'eastus2'` when unsure.

Before concluding "no data", also check `.show table <T> policy row_level_security`
— if it returns `null`, RLS is not filtering you and the table is genuinely empty.

**If access is ever actually missing**, the TSG is
`msazure/One/Azure-Container-Networking-TSGs` → `/tsgs/logs/kusto.md`: add
yourself to the **`ACN kusto viewers`** security group on <http://idweb>
(`User` role instead if you need to edit functions). Allow ~1 day for idweb →
Kusto.Join sync.

**Related: regional AKS RP clusters exist too.** `aksrpcbn.eastus2euap.kusto.windows.net`
/ `AKSprod` (377 tables) is readable and is where `OutgoingRequestTrace` carries
the raw outbound calls — including the dnccleanup URI, which is the clean way to
extract a stuck CCP id:

```kql
OutgoingRequestTrace
| where targetURI startswith 'http://dnc-cleanup-svc.swift.svc.cluster.local/clean/'
| extend CCP = extract(@'/clean/([0-9a-f]{24})(?:$|[/?])', 1, targetURI)
| summarize arg_max(PreciseTimeStamp, statusCode) by CCP
| where statusCode == '202'      // 202 = still cleaning; 404 = done
```

### 10. Node image / bootstrap changes — AgentBaker releases on GitHub

**AgentBaker is public**: <https://github.com/Azure/AgentBaker/releases>. This is
the way to answer "what changed in the node image?" for a CSE failure, a node
bootstrap regression, a NotReady-after-node-image-upgrade report, or a GPU-driver
question — without digging through ADO.

Use `gh` (the active account `xingfeixu_microsoft` is correct for the Azure org):

```sh
gh release list --repo Azure/AgentBaker --limit 10
gh release view <tag> --repo Azure/AgentBaker --json body --jq .body
gh api repos/Azure/AgentBaker/compare/<olderTag>...<newerTag> --jq '.commits | length'
```

**Tags are `v0.YYYYMMDD.N`** (e.g. `v0.20260903.2`), so the date component lines up
with the node image version's date (`AKSUbuntu-2204gen2containerd-2026<MM>.<DD>.N`).
Use that to find the **candidate** release, then confirm against the release body /
compare link — the trailing `.N` is not guaranteed to match the VHD's.

Release bodies are categorised: `Features`, `Fixes`, `Build/Test`, `Windows`,
`Misc`, `Dependabot Updates`, **`VHD Component Updates`**, `New Contributors`, and a
`Full Changelog` compare link.

**`VHD Component Updates` is the section that matters for a node incident** — it is
where containerd / runc / GPU driver / ip-masq-agent / node-exporter / trivy /
inspektor-gadget version bumps are listed. Pull just that section:

```sh
gh release view <tag> --repo Azure/AgentBaker --json body --jq .body \
  | awk '/^### VHD Component Updates/{f=1} f&&/^### /&&!/VHD Component/{f=0} f'
```

⚠️ **"Latest" is not the newest release.** AgentBaker publishes pre-releases, and a
bare `gh release view --repo Azure/AgentBaker` returns the newest **non**-prerelease
— verified 2026-09-10: it returned `v0.20260903.2` (published 09-04) while
`v0.20260909.0` (09-09) existed as a pre-release. Always `gh release list` first and
read the `Pre-release` column; never assume the bare view is the current tip.

For the AgentBaker↔RP integration itself, see the repo's own domain-knowledge note
`.github/.copilot/domain_knowledge/agentbaker_integration.md` in `aks-rp`.

## Security / S360 / CVE incidents

These are per-incident: each one is tied to a specific IcM and usually to a work
item, and the context lives in past sessions rather than in this file. Start with
the `recall` skill on the incident id, the S360 item or CVE id, and the component
name (it searches past sessions and the hub journal), then read the bound ADO work
item. For example, the WinterChimes red flag is tracked in
[WI 40991318](https://msazure.visualstudio.com/CloudNativeCompute/_workitems/edit/40991318).

The tools are `amcp s360-breeze` (S360 programs, KPIs, exceptions), `amcp dvdr`
(Trivy image and project CVE scans, remediation planning), `amcp security-context`
(security alerts and assessments; needs the VPN, see `azvpn-devbox.md`), and the
`amcp s360-untag` recipe (a temporary tagging-KPI helper; it takes `--yes`, so
preview first). amcp labels many of these tools `[write]` even when they only
fetch, so `amcp describe` each one before calling it. Container image patching
work is tracked in `1es-paved-path-tracking.md`.

`[AKS Application CVE]` and `[AKS Container CVE]` alerts are vulnerability
tracking, not security incidents. A possible security incident is different: a
`[Security]` or `[MSRC]` title or an SIR number, compromised or leaked credentials,
a first-party identity used from an unexpected client, unauthorized access to
customer data, or RunCommand / Custom Script / unexpected VM extensions on an
AKS-managed host. For those, the DRI reports it at
[Report It Now](https://reportitnow.microsoft.com/) and makes no mutating change to
production until the security team advises; when unsure, treat it as a match.

IcM is the cross-team record, so keep anything shared there short and put the
details in the work item. Never write to the IcM (discussion, mitigate, transfer,
acknowledge) without explicit approval for that exact write; see "NEVER write to an IcM" below.

## Routing an incident — the two wiki pages that own it

Two wiki pages are authoritative; **read them rather than routing from memory.**
Both are real files in the local `aks-wiki` clone, so grep them instead of fetching
the web page:

| Scope | Wiki | Local file |
|---|---|---|
| **Internal** — AKS's own queues | [ICM queues (92811)](https://msazure.visualstudio.com/CloudNativeCompute/_wiki/wikis/CloudNativeCompute.wiki/92811/ICM-queues) | `~/repo/aks-wiki/AKS/Ops-and-On%2DCall/On-call-and-Production-Quality-Responsibilities/AKS-on%2Dcall-readiness/ICM-queues.md` |
| **External** — other Azure teams | [AKS Partner Dependency Escalation Path (9011)](https://msazure.visualstudio.com/CloudNativeCompute/_wiki/wikis/CloudNativeCompute.wiki/9011/AKS-Partner-Dependency-Escalation-Path) | `~/repo/aks-wiki/AKS/Ops-and-On%2DCall/Handling-incidents/AKS-Partner-Dependency-Escalation-Path.md` |

They change often (ICM-queues was edited 2026-09-09), and the partner table is ~90
rows, so **never answer "which queue?" from this instruction alone** — grep the file
and quote it.

### Internal: three tiers, and the gate between them

The single most important structural fact — the tiers are **not** interchangeable,
each one only accepts work in a given state:

| Tier | Accepts | Job |
|---|---|---|
| **AKS RP** (default queue, 50381) | incoming / untriaged | initial investigation + triage; make sure it meets the bar for an incident |
| **Sub queues** (9, with on-call rotations) | **triaged** incidents only | initial RCA far enough to **mitigate** |
| **SIG queues** | **mitigated** incidents only | full RCA + repair items |

⚠️ **Do not transfer an unmitigated incident to a SIG queue** — SIG queues are for
RCA/repair-item follow-up, not live-site. Mitigate at the sub-queue tier first.

Sub queues: Cluster CRUD (74059) · CCP Management Plane and SecOps (118299) ·
Service Platform and DevX/DPlat (118931) · Node Lifecycle (74902) · Cluster
Autoscaler (74068) · Observability (97206) · Fleet (97313) · Traffic (103791) ·
Industry (133996).

**The `Doesn't handle` lists are the highest-value part of the page.** Most SIG
sections end with one, and they are what prevents transfer ping-pong. Grep for them
before transferring:

```sh
rg -n -A3 "Doesn't handle" ~/repo/aks-wiki/AKS/Ops-and-On%2DCall/On-call-and-Production-Quality-Responsibilities/AKS-on%2Dcall-readiness/ICM-queues.md
```

Boundaries that repeatedly catch people out:

- **Control-plane upgrade ≠ Cluster CRUD.** Cluster CRUD explicitly does not take
  control-plane upgrades; Control Plane Upgrade does not take CCP component runtime
  errors.
- **Upgrade *failure* → Cluster CRUD**, but the *scheduling* of auto-upgrade
  (maintenance window, auto K8s / node-OS upgrade) → **Planned Maintenance**.
- **Node NotReady is split by cause**: unknown/other → Node Lifecycle; networking →
  Container Networking; disk/CPU/memory saturation → Perf & Scale.
- **Live Migration–caused API server failures are not CCP MP's**: sev 3/4 →
  `EEE RDOS`; higher → `OneFleet Node/Live Migration Node Platform`.
- **Observability owns Shoebox *metrics*, Infra owns Shoebox *logs*.** Likewise CCP
  kube-state-metrics is Observability, underlay KSM is Infra.
- **Linux-only for NPD / Node Exporter** — the Windows equivalents sit with the
  Windows SIG in the Node queue.
- **Partner addon runtime or CVE patching is not Cluster Addon's** — it goes to the
  partner team via the escalation path below.

Also on that page: **AKS USNat/USSec Triage is a mirror queue** — the lowside
reflection of air-gapped-cloud incidents, routed by the `Cloud Instance` field.
Those tickets are intentionally sparse; do not treat the missing detail as neglect.
SIG leads/PMs are in [SIGs and Teams (189272)](https://msazure.visualstudio.com/CloudNativeCompute/_wiki/wikis/CloudNativeCompute.wiki/189272/SIGs-and-Teams).

RP on-call has three documented escape hatches: the **AKS PM on-call queue** (when
support/account insists on direct customer contact), the **AKS incident manager**
(when the customer rejects the action plan or distrusts the RCA), and **backup /
control-plane / data-plane on-call** for a second opinion.

### External: context first, bridge before transfer

Before escalating to any partner, the page requires you to supply — because **they
have no Kubernetes knowledge**:

- region, timeframe
- subscriptionID + resource group + resource name (usually the **`MC_` RG**)
- the impact, quantified (QoS dropped X%, Y customers cannot create in region Z)
- for ARM/RP operations: **correlation IDs** and the observed errors

Record all of it in the incident and update the title so it reads sensibly.

⚠️ **For a Sev-2 you must open a bridge *before* transferring or requesting
assistance**, bring the partner up to speed on the bridge, and then see the
mitigation through and confirm impact is actually mitigated.

Transfer-mechanics gotchas from the table — these are not guessable:

| Situation | Rule |
|---|---|
| **Kusto / ADX problems** | **Do not file an IcM.** Use the **Gaia** bot; a directly-filed ticket is auto-closed. |
| Container Networking (Swift CP, and Datapath) | **Direct transfer, NO RA.** |
| Container Storage | Prefer `Azure Kubernetes Service/ContainerStorage`; you generally cannot RA `Xstore/Triage`. |
| Azure Policy / Defender for Cloud | If the issue is policy **non-compliance**, go to **AKS/Security first**. |
| Azure Resource Graph | **RA the Azure Policy team first.** |
| Azure Front Door | `CLOUDNET \ AFD DataPlane General`, falling back to `CLOUDNET \ Azure Front Door (AFD)` if the first does not allow RA. |
| Upstream addons (eraser, Secrets Store CSI, Workload Identity, Gatekeeper) | `AzureUpstreamInfrastructure/Rotation` — but **OSS-only issues go to GitHub, not IcM**. |

Stale entries exist in the table (`nrphot@` is marked *not valid*; the Dapr queue no
longer exists) — treat a contact as a lead, not a guarantee.

The page also carries a **mermaid decision tree for network routing** (addon →
AKS/Traffic; Calico or Kubenet → AKS/Traffic; DNC/DNC-RC/DNC-Cleanup/CNS/Retina →
AzNet Swift CP; active sev2 → AzNet/DPE; otherwise AzNet Datapath & Observability),
plus the **Windows Platform SME** team list and the **TrustedAccess** partner
mapping. Use the tree for anything networking — it is the fastest way out of the
CNI/datapath/addon ambiguity.

### Tie-in: you cannot set the routing fields from the MCP

`AKSResponsibleTeam` and `AKSClassification` are the fields that record this routing
decision, and they are **read-only through the icm MCP** (see below). So when an
investigation concludes "this belongs to CRP", say plainly that the dropdowns still
need a human in the portal.

## 🛑 NEVER write to an IcM without my explicit approval FIRST

**This is an absolute rule and it overrides any instinct to "be helpful by
finishing the task".** Every write to IcM — `post_discussion_entry`,
`post_incident_insight`, `update_incident`, `acknowledge`/`mitigate`/`resolve`/
`reactivate`/`transfer` — is **permanently irreversible** (see the section below:
no delete tool exists, and the portal's delete is structurally broken for
API-posted entries). A post I did not ask for cannot be taken back, and it is
visible to every DRI, partner team, and incident manager on that ticket.

So the workflow is always **draft → show me → wait → post**:

1. Write the full entry and **show it to me in chat**, exactly as it will be
   posted, with the target incident id(s) named.
2. **Ask for approval and stop.** Use the `ask_user` tool; do not continue in the
   same turn.
3. Post **only** after I say yes, and **only to the incidents I approved**.

Specific failure modes that have already happened, each of which this rule exists
to prevent:

- **"The analysis was finished, so I posted it."** Finishing the analysis is not
  approval to publish it. I asked you to *write* the RCA; deciding *when it goes
  on a live Sev 2* is mine.
- **Fanning out to related incidents.** Approval for one incident is **not**
  approval for its siblings, the partner team's incident, or the two runner
  alerts. Posting to a *partner team's* ticket (e.g. an MSI or CRP incident) is
  strictly worse — it is an external-facing statement made on AKS's behalf, so it
  needs approval every single time, no exceptions.
- **Discovering the API's shape by posting.** Never bisect a rejection against a
  live incident; reason it out from the schema (`amcp tools icm --full`).

Reading is always fine — `get_incident_details_by_id`, `search_incidents`,
`get_incident_discussion_entries_and_insights`, `aks-harness-icm incident show`
and every Kusto query need no approval. **The gate is on writes only.**

If I have explicitly pre-authorised a specific write in the current conversation
("go post it", "mitigate that one"), that authorisation covers **that write
only** — not the next one, and not a re-post after an edit.

## Posting a discussion: `post_discussion_entry` IS the way — don't re-litigate this

**`amcp call icm post_discussion_entry` posts a real, human-visible discussion
entry.** It is the only supported path; there is no better one, and looking for
one wastes a lot of time. **Subject to the approval gate above — draft it, show
it to me, wait for a yes, then post.**

### ⚠️ The trap that will make you think it failed

The entry **does not appear in the OData `DescriptionEntries` collection**, so
every "did it land?" check that reads that collection will say *no* — including
`aks-harness-icm incident show`, whose `## Discussions` section is built from it.
**This is a storage-layer difference, not a visibility problem.** API-posted
entries are stored as *enrichment/automation* rows; hand-typed ones are stored as
DescriptionEntries. Both render together in the portal's Discussion view.

Verify with the MCP instead, and expect this shape:

```sh
amcp call icm get_incident_discussion_entries_and_insights \
  '{"request":{"incidentId":<id>,"top":5}}'
# -> aggregatedDiagnosticResults.Data[0]
#      Category      = "Discussion"     <- correct
#      DataSource    = "IcMMCP"         <- marks it as API-posted
#      Content       = null             <- normal; body is under .Diagnostic.Content
#      Diagnostic.Content = "<your markdown>"
```

`DataSource: IcMMCP` + body nested under `Diagnostic` is **success**, not failure.
A hand-typed entry instead has `DataSource: <alias>` and a top-level `Content`.

Proof it is genuinely visible: on 865419090 the throwaway probe entries were
posted this exact way, and they showed up in the portal well enough that I was
asked to delete them (see the irreversibility warning below).

### Dead ends — already tried on 21000001982557, do not repeat

Reaching the DescriptionEntries store directly does **not** work, despite the
token being easy to mint (`az account get-access-token --scope
api://icmmcpapi-prod/mcp.tools`, the scope `aks-harness-icm` itself uses — note
it is `icmmcpapi-prod`, **not** `icmapi-prod`, which fails with AADSTS65001):

| Attempt | Result |
|---|---|
| `POST /api/user/incidents({id})/DescriptionEntries` | **404** — "No action was found on the controller 'Incidents' that matches the name 'PostDescriptionEntries'" |
| `PATCH /api2/incidentapi/incidents({id})` with a `Descriptions` array | **204 but silently ignored** — entry count unchanged |
| Searching both `$metadata` surfaces for an add-discussion action | none exists; `CreateComment` binds to `PostmortemModel` (postmortems, not incidents), `DescriptionEntries` is a read-only `Function` |

Both failures are harmless (nothing is written on a 4xx, and the 204 wrote
nothing), but they cost a round of investigation each. Read is fine and useful:
`GET /api/user/incidents({id})/DescriptionEntries` returns the hand-typed entries.

## ⚠️ Writing to an incident is EFFECTIVELY IRREVERSIBLE — never test against a live one

**An entry posted with `post_discussion_entry` cannot be deleted. By anyone. Ever**
(short of a support ticket to the IcM team). Verified the hard way on 865419090:

- The `icm` MCP has **37 tools and none of them delete** — the write surface is
  `post_discussion_entry`, `post_incident_insight`, `update_incident`,
  `update_incident_severity`, `acknowledge`/`mitigate`/`resolve`/`reactivate`/
  `transfer`. There is no delete, edit, redact, or retract.
- The **portal UI delete also fails** on API-posted entries:
  `Failed to delete selected discussion entry. Error converting value {null} to
  type 'System.Int64'. Path 'descriptionId'`. Re-confirmed by hand 2026-09-11.

#### Why it fails — two entity types, and the API-posted one has no key

**This is NOT a missing parameter on the post call**, which is the natural first
guess. `post_discussion_entry` takes exactly six fields — `incidentId`, `title`,
`content`, `dataClassificationTag` (all required), plus optional `contentType` and
`dataSource`. **None of them can set a `descriptionId`** or route the entry into a
different table. There is nothing to omit.

The real cause is visible in the IcM OData metadata
(`GET https://prod.microsofticm.com/api/user/$metadata`, read-only, token scope
`api://icmmcpapi-prod/mcp.tools`), which declares **two** description types:

| | `DescriptionEntry` (hand-typed) | `DescriptionEntryWithEnrichment` (API-posted) |
|---|---|---|
| OData Key | `DescriptionEntryId` | **none declared** |
| Identifier | `DescriptionEntryId` = `Edm.Int64` | `EnrichmentId` = **`Edm.String`** |

The portal's delete addresses an entry by `descriptionId` as an **Int64**. An
enrichment row has no `DescriptionEntryId` at all → the client sends `null`; and
even its own `EnrichmentId` is a **String**, so it could not satisfy that parameter
either. A two-layer structural mismatch, unfixable from the caller side.

Corroborating: the `dataSource` parameter is documented as "logical name of the
system or automation that produced the insight (e.g. `GenevaAutoMitigation`),
defaults to `IcMMCP`" — these entries are *modelled as automation enrichment* by
design. Changing `dataSource` relabels the row; it does not move it to the keyed
table.

And there is no delete path on either surface: the `api/user` metadata exposes 17
`FunctionImport`s (`AcknowledgeIncident`, `MitigateIncident`, `TransferIncident`,
`CreateAttachment`, `RemoveExternalLink`, …) — **none deletes a description
entry** (`RemoveExternalLink` removes external links) — and the MCP's 39 tools
contain zero `delete_`/`remove_`/`redact`/`retract`.

Confirmed via `get_support_answer`: the only remaining path is a support ticket to
the IcM team.

#### Live proof, available read-only — do not re-run the experiment

Incident **865419090 still carries 12 `DataSource: IcMMCP` entries**, 8 of which are
pure junk from an earlier title-length bisection (`triage probe`, `size probe
500/1000/2000/3000/6000`, `char probe`, `content half probe`). They were asked to be
deleted and **are still there**. Verify with:

```sh
amcp call icm get_incident_discussion_entries_and_insights \
  '{"request":{"incidentId":865419090,"top":40}}'
```

So when asked to "test whether IcM writes are reversible", **do not post to a live
incident** — the deletability question cannot even be exercised from the API (no
delete tool exists), so a fresh post adds junk and answers nothing. The existing 8
probes are the correct test subject.

So the rule is absolute:

> **Never discover the API's shape by posting to a real incident.** Compose the
> entry once, in full, and post it once.

If a post is rejected and the payload has to be debugged, **reason it out from the
schema (`amcp tools icm --full`) rather than bisecting against production.** I
bisected a rejection with ~8 throwaway posts (`triage probe`, `size probe N`,
`char probe`, …) and permanently defaced a live Sev2 timeline to learn one number.

### The rejection that caused it: `post_discussion_entry` has an undocumented title cap

The error message is actively misleading — it blames the incident and "required
fields", neither of which is the problem:

```
Bad request posting incident insight. Verify the incident exists and that all
required fields are valid.
```

Observed: a **107-char title succeeded**, a **148-char title was rejected**. Content
is *not* the constraint (6,000 chars of body, markdown tables, backticks, quotes and
arrows all posted fine). The schema advertises no `maxLength` on `title` (only
`keywords` declares one, 256).

**Keep discussion-entry titles under ~100 characters** and put the detail in the
body. If a post is rejected and the body is large, suspect the *title* first.

### `update_incident` cannot set the AKS custom fields

It only accepts **Title / Summary / Keywords / Tags**. The two fields that actually
drive triage routing —

| Field | Example value |
|---|---|
| `AKSResponsibleTeam` | `CRP`, `Cluster CRUD` |
| `AKSClassification` | `Partner Dependency Issue`, `System Issue` |

— are `customFields` and are **readable** (`get_incident_details_by_id`) but **not
writable** through the MCP. Setting keywords/tags is a usable proxy, but say plainly
that the dropdowns still need a human in the portal; do not imply the incident was
re-classified when it was not.

## amcp IcM write limits (observed 2026-12)

`icm transfer_incident` fails from the agent ("requires client support for form
elicitation"): draft the target queue and reason and hand the transfer to xuxife
in the portal. `acknowledge_incident` errors if the incident is already
acknowledged. `get_incident_details_by_id` output is large; extract it with
`jq '.content[].text|fromjson'`. Sources: sessions 15780ce3, 96b83813, e842e017.

## Mitigating an incident — `mitigate_incident` and its three traps

```sh
amcp call icm mitigate_incident '{"request":{"incidentId":N,
  "mitigateContactAlias":"xingfeixu","mitigation":"...","howFixed":"False Alarm",
  "isCustomerImpacting":false,"isNoise":true,"rootCauseNeedsInvestigation":false}}' \
  --elicit-accept
```

`howFixed` accepted values: `By Design`, `Customer Error`, `External`, `False Alarm`,
`False Alarm/Transient`, `Fixed By Automation`, `Fixed with Ad-Hoc steps`,
`Fixed with Hotfix`, `Fixed with TSG`, `Other`, `Transient`, `Unable to reproduce`,
`Won't Fix`. `isCustomerImpacting` and `isNoise` are **required** — the API mirrors the
portal in forcing an explicit choice.

1. **Sev 2+ requires `--elicit-accept`.** Without it the call fails with
   `This operation/tool requires client support for elicitation`. The server sends a
   confirmation form (`Incident N is severity 2. Are you sure you want to mitigate?`
   → `ConfirmMitigation: boolean`), and `amcp` declines to answer it unless you opt in
   per invocation. That gate is deliberate: **only pass the flag once the human has
   actually approved this specific mitigation.**
2. **⚠️ `mitigation` is silently truncated at ~199 characters.** No error, no warning —
   the call returns `Success` and the stored text is cut mid-sentence. The schema
   declares no `maxLength`. **Put the verdict in the first ~190 chars and the analysis
   in a discussion entry**, then point at it (`Details in discussion.`).
3. **It is one-shot.** A second call fails with `Incident N is in 'MITIGATED' state.
   Incident is already mitigated or resolved.`, and `update_incident` cannot edit
   mitigation fields. So a truncated or wrong `mitigation` string is permanent —
   compose it correctly the first time, exactly as with `post_discussion_entry`.

## ⚠️ "MITIGATED" does not mean the condition stopped

Two distinct mechanisms make the IcM state a bad proxy for whether a problem is still
happening. Both bit me in one shift.

- **Runner-style alerts auto-mitigate on a timer.** The AKS runner monitor is
  configured `Execute Every 15m0s` / **`Auto Mitigate After 4h0m0s`**. So a Sev 2
  flips to MITIGATED on its own and a *new* incident with the same title opens later.
  I read `MITIGATED` + `mitigatedBy: <alias>` and reported the blocker as cleared; in
  fact a fresh ACTIVE incident had been filed 90 minutes earlier and the same
  scenario was still failing.
- **A recurring alert gets downgraded into a Sev 4 aggregate that absorbs re-fires.**
  Two regions each had an ACTIVE **Sev 4** incident with `hitCount` 10 and 16 quietly
  collecting every new firing, so no new Sev 2 appeared even while the condition kept
  crossing threshold. **"No new Sev 2" is not evidence the alert stopped.**

Judge recovery from the **signal**, not the ticket: re-run the monitor's own query
over recent windows and count how many would have fired.

```kql
// per-15m windows that would trip the monitor, last 30h, by region
... | summarize total=count(), authFail=countif(code==401 or code==403)
        by bin(TIMESTAMP,15m), RPTenant, ingress
| extend ratePct = round(todecimal(authFail)/total*100,3)
| where ratePct > 1.0 and authFail > 9      // the monitor's own thresholds
| summarize windows=count(), lastFire=max(TIMESTAMP) by RPTenant
```

Also reproduce the **grouping** the alert uses. This monitor computes its ratio
`by ... ingress, vhost, backendService`; aggregating across all ingresses diluted the
failures with unrelated healthy traffic and understated the rate ~2.4x, which nearly
made me contradict a correct analysis. Copy the `summarize ... by` clause from the
trigger KQL verbatim.

## Proportionality: do not escalate a false positive into a production change

The mistake worth not repeating from this shift. A preview feature's rollout gate was
returning HTTP 403, an ingress monitor counted that as an ARM auth failure, and five
Sev 2 false alarms fired in a week. The fix (403 → 400) was already merged and sitting
on the next release train, but that train was stuck at canary with no ETA, so I
cherry-picked it onto the in-flight `official/*` hotfix train, opened a PR, got the
gates green, and pushed for an incident-manager approval. **It was abandoned, and that
was the right call.**

What was wrong with it, in order of importance:

- **The impact did not justify a production change.** Zero customer impact — the 403
  was the intended rejection of a preview nobody had opted into, returned in
  milliseconds inside a Portal blade fan-out whose sibling calls all succeeded. The
  entire cost was on-call annoyance. A hotfix to a branch serving 50 regions carries
  more risk than the noise it removes.
- **Someone was already fixing the real blocker.** The rollout was gated on a runner
  signal, and a colleague had already merged the scenario fix and started a runner
  hotfix hours earlier. My PR did not accelerate anything; it added a second moving
  part to an already-moving situation.
- **My ETA was pessimistic because I mis-modelled the blockage.** I projected "~2.5
  more weeks" from the previous train's 19-day fleet-wide pace. In reality canary
  cleared roughly a day later and the fix was verified in production. Extrapolating a
  full-fleet duration to answer "when does this stop hurting?" overstates the wait —
  the pain usually stops when the *first* affected regions get the fix.

Before proposing a hotfix, cherry-pick, or any release-branch change, answer these:

| Question | If the answer is… |
|---|---|
| Is there customer impact? | No ⇒ almost never justifies a hotfix |
| Is anyone already driving a fix? (**check Teams first**) | Yes ⇒ support them, don't open a parallel track |
| Is the existing train actually stuck, or just slow? | Slow ⇒ wait; drill into per-action state before saying "stuck" |
| What breaks if I do nothing for 48h? | "More false alarms" ⇒ mitigate + document instead |

The proportionate response to a noisy false positive is: **mitigate the incidents,
write the analysis into the discussion and the on-call wiki, and file the monitor
improvement.** Doing the cherry-pick anyway cost several hours and produced an
abandoned PR. Offer it as an option with its cost stated — do not drive it.

## Read the incident before investigating it

Reading the discussion thread is **step 1, not step 10.** In practice that means
`aks-harness-icm incident show <id>`, which inlines the whole thread in time order
in one call (see §3a); reach for the MCP's
`get_incident_discussion_entries_and_insights` when you specifically need the
insights/enrichment rows or the raw entry structure. On
865419090 the **Azure SRE Agent** had already posted a full investigation — correct
root cause, sibling-incident chain, hour-by-hour failure counts, and raw evidence I
could not otherwise reach (`remoteAddr`, `statusCode 0`, `connReused true`). I spent
~30 minutes of Kusto work rediscovering most of it.

Also read what the *automation* posted (`BRAIN` dependency health, `CoBe` region
insights, SRE Agent) — those are free, already-computed context.

### Always check whether the incident is a recurrence

A firing alert is often not the first one. Pull the siblings:

```sh
amcp call icm search_incidents '{"incidentAdvancedSearchRequest":{"incidentIds":[...]}}'
amcp call icm get_incident_details_by_id '{"incidentId":N}'   # customFields live here
```

Group by the monitor's `correlationId` (e.g.
`rp-alerts/resourceprovider-frontend-qos://<region>/<operation>`). 865419090 turned
out to be the **4th** firing of one continuous ~58h condition; the **first** sibling
had already been correctly classified `CRP / Partner Dependency Issue`, which
settled the attribution argument instantly. `search_incidents` returns rows under
**`value`**, not `items`/`incidents`.

Two prior siblings had been mitigated *while still failing*, because a low-rate
fault (1-10 failures/hour out of ~250 requests) lets the alert's own window fall
below threshold between failure clusters. **"No QoS failure now" is not a recovery
criterion** for such faults — judge recovery on the upstream metric, and require
consecutive clean windows.

## Diagnosing "is it us or upstream?"

Signature that says **upstream tail-latency regression**, not client-side fault:
**p50/p90 flat while p99/max explode.** Percentile dashboards hide this when volume
is dominated by cache hits (ARM's SKU API: 600k requests per 6h bucket, p50 = 0 ms,
while max went from ~20 s to 108 minutes). **Track `max` and a `countif(> threshold)`
alongside percentiles**, or the step change is invisible.

Discriminating checks worth running before blaming a partner — each one is a
falsifiable alternative hypothesis:

| Hypothesis | Query |
|---|---|
| Our deployment regressed | `serviceBuild` distinct values across the window |
| We increased load | call volume + `dcount(subscriptionID)` per bin |
| One bad pod/replica | slow-rate grouped `by pod` (even spread ⇒ not us) |
| We are being throttled | search logs for `429` / `TooManyRequests` / `Retry-After` |
| The whole dependency is slow | split the error by API — SKU-specific vs all-ARM |
| Global outage | same percentile query grouped `by region` |

Then confirm from the **dependency's own telemetry**, not just ours. Our view is
`RP → dependency`; the dependency's view separates "they are slow" from "we call
them badly". The decisive evidence on 865419090 was ARM's `HttpIncomingRequests`
showing **non-AKS callers across 72 subscriptions** and **ARM's own `ARM-BlackBox`
synthetic prober** hitting multi-minute responses on the same API — first-party
proof it was not an AKS bug.

### `.show tables` returning empty is NOT proof of missing access

`armprodgbl.eastus/ARMProd` answers `.show tables` with **zero rows**, which looks
exactly like a permissions problem — I wrongly reported "no ARM access" on that
basis. The tables live in an **entity group** that must be fanned out with
`macro-expand` (see §8 above). Before concluding "no access", try the cluster's
actual query idiom; and note `macro-expand` returns **one row set per underlying
cluster**, so aggregate again on the outside or the same time bin appears several
times.

## Always: write the result to the on-call wiki page

**Every investigation ends with a wiki write-up.** The page is the per-shift
CRI & Sev2 review note, e.g.
<https://msazure.visualstudio.com/CloudNativeCompute/_wiki/wikis/CloudNativeCompute.wiki/1225363/20260910-20260911-(xingfeixu)>
— the **date range changes every shift**, so resolve the current page rather than
reusing a remembered id.

It is a real file in the `aks-wiki` repo:

```
~/repo/aks-wiki/AKS/Ops-and-On%2DCall/Weekly-Meetings/CRI&Sev2-Review/<YYYYMMDD>%2D<YYYYMMDD>-(xingfeixu).md
```

Note the URL-encoding in the *file names*: a literal `-` inside a wiki page/folder
title is `%2D` (`Ops-and-On%2DCall`, `20260910%2D20260911`), while `-` elsewhere is
a space. Check for an existing file for the current shift **before** creating one —
append to it rather than starting a second page.

Edit it in a **worktree** (`~/repo/aks-wiki.worktrees/<topic>`, branch
`xuxife/yy/mm/dd/<feature>`), never in the main clone, and open a PR. Default
branch is `wikiMaster`, and the clone is shallow.

### Page shape (follow the existing pages)

Three sections, in this order:

```markdown
# Sev 2 CRI
# Sev 2 System Alerts
# Sev 3 CRI
```

Per entry:

```markdown
## <one-line title that states the finding, not the symptom>
[Incident <id>](https://portal.microsofticm.com/imp/v5/incidents/details/<id>/summary) <CRI-AKS | original incident title>

**Behavior**: <one sentence>

**Root Cause**: <one sentence>

**Mitigations**: <one sentence>

**Takeaways**: <one sentence>
```

### 🛑 ONE SENTENCE per section. This is a hard limit, not a style preference.

**Behavior / Root Cause / Mitigations / Takeaways get exactly one sentence each —
four sentences per incident, full stop.** No extra paragraphs between them, no
sub-bullets, no tables, no numbered release-step lists, no "two things made this
hard to see" asides. If a section runs to a second paragraph, it is wrong and must
be cut, not reflowed.

This is the correction to a real failure: a three-incident page was written at
~92 lines with multi-paragraph sections, evidence tables and a numbered release
pipeline breakdown, and had to be rewritten to ~40 lines. **Roughly 12-14 lines
per incident is the target.**

Techniques for staying inside one sentence without losing the substance:

- Use an em dash or semicolon to attach the single most important qualifier, and
  drop everything else. One compound sentence is fine; two sentences are not.
- Put a genuinely load-bearing loose end in parentheses at the end of
  **Mitigations** (e.g. the tracking bug, or that the cluster still needs a
  customer reconcile) rather than giving it its own paragraph.
- **Takeaways is singular in practice** — pick the one or two lessons worth
  carrying and join them with "and". Do not emit a bullet list.
- Investigation detail that does not fit belongs in the IcM discussion entry or a
  TSG page, **not here**. Link to it instead of restating it.

### Order within each section: real defects first, noise last

**Sort every section by how much a reader in the weekly review needs it**, not by
incident id or by when it fired. Highest first: a real defect with a repair item
or an open fix. Lowest last: anything that turned out to be **a false alarm, a
transient blip, or a self-recovering condition** — i.e. anything closed
`False Alarm`, `Transient`, `By Design`, or mitigated with no operator action.

**A false-alarm / transient entry gets NO `**Takeaways**` line at all.** Three
sentences, then stop. If the alert fired and nothing was wrong, there is no
lesson worth a reader's attention, and printing one dilutes the entries that do
carry a lesson. Resist the urge to keep a "good" takeaway on a noise entry — if
it is genuinely valuable it belongs in the TSG or a monitor bug, not here.

Two things that are *not* takeaways and may stay in the three remaining lines:

- The discriminating fact itself belongs in **Behavior** (e.g. "every failing row
  carried a populated `upstream_status = 403` — the one-field discriminator").
- Recurrence counts belong in **Mitigations** (e.g. "this alert family has fired
  ~30 times on chinanorth2 in two months and almost always auto-mitigates with no
  operator action"). That is the strongest possible argument for a monitor fix and
  it is a statement of fact about mitigation, not a lesson.

Judgement calls: a **partner outage** (`External`) is a real entry and keeps its
Takeaways — someone else's service genuinely broke. A **customer misconfiguration**
with real impact is also real. Only "the alert was wrong" or "it fixed itself
before anyone looked" go to the back.

### Condense harder than feels comfortable

One sentence is the ceiling, not the target. On a second pass over an existing
page, **shorten Behavior / Root Cause / Mitigations again**: cut restated symptoms,
collapse "X, and because of that Y" into "X, so Y", drop adjectives that carry no
diagnostic weight, and delete any clause the reader can infer from the next line.
Takeaways is the one line worth spending words on, because it is the only part
that changes what someone does next time.

Preserve without exception, however much you cut: **every incident link, PR link,
bug id, Geneva action name, error string, toggle name and timestamp.** Those are
the searchable anchors — prose is what gets shortened, identifiers never do. After
rewriting a page, diff the extracted link sets old vs new and confirm they are
identical before committing.

Other rules:

- `Need RCA.` is a legitimate one-sentence Root Cause — say so rather than
  inventing a cause.
- Include the Teams deep link when the discussion happened in AKS On Call.

### 🛑 ONE ITEM PER PROBLEM, not one item per incident

**An entry is a *problem*, not a ticket.** When several incidents share a root
cause, they get **one** `##` entry, with **every** incident link stacked
underneath the heading and a single set of Behavior / Root Cause / Mitigations /
Takeaways covering all of them:

```markdown
## <one-line title that states the shared finding>
[Incident <id-1>](https://portal.microsofticm.com/imp/v5/incidents/details/<id-1>/summary) <original title>
[Incident <id-2>](https://portal.microsofticm.com/imp/v5/incidents/details/<id-2>/summary) <original title>
[Incident <id-3>](https://portal.microsofticm.com/imp/v5/incidents/details/<id-3>/summary) <original title>

**Behavior**: <one sentence>
...
```

This applies to **all three sections**, not just system alerts. It is the norm,
not an optimization for unusually noisy days — a single partner outage routinely
produces a region-level Sev 2 per region, a matching QoS Sev 2, several SIG-level
sub-alerts, and the partner's own incident. Writing those as eight entries
repeats one root cause eight times and buries the fact that they are one event.

Ordering inside the link block: **our region/Sev 2 incidents first, then the
scenario/SIG-level children, then the partner's own incident last**, marking the
last one (e.g. `(MSI's own)`) so the reader can see where the boundary is.

Two judgement calls worth making explicitly:

- **Do not group on coincidence.** Same hour and same region is not a shared root
  cause. If the failing scenarios/error codes differ, they are separate entries —
  e.g. a same-window runner alert in a *public cloud* region that failed on
  entirely different scenarios did not belong in a Mooncake MSI entry.
- **Exclude incidents the monitor itself excludes.** A `Scenario_Fleet*` alert
  cannot be a cause of the region-level runner alert when `Scenario_Fleet*` is in
  that monitor's exclusion list — it comes from a different monitor and is a
  different problem.

These pages are read in the weekly review, so the value is the cause and the
action, not the transcript of the investigation.
