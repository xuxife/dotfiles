---
title: Kusto for DevInfra - where to find tables, how to run queries, clusters by use
keywords: [kusto, kql, adx, query, cluster, database, schema, getschema, which table, find kusto table, kusto 表, 查 kusto, 查 kql, 查表, 哪个表, 找表, 找 kusto, kusto 查询, kusto 集群, 跑 kusto, schema guide, aks-harness-kql, harness kql, ksl, aks-harness-ksl, adx dashboard, aks-harness-adx-dashboard, asi knowledge search, asi query, context-sync, datapedia, data catalog, aks-skills disabled, aks-kusto, kusto-query, akse2e, aksdevinfra, aksdevinfragbprod, akshuba, akshubb, hub failover, AllHubsUnavailable, spoke lag, clusters health, AKSprod, AKSinfra, AKSccplogs, icmcluster, winterchimes, armprod, 1es, deeplink, kusto query failed, SYN0002, SEM0100, 429 throttling]
last_verified: 2026-12-23
sources: [sessions (33+ with amcp kusto kusto_query, 2026-10..12; fdd8b037 harness CLI checks 2026-12-23), ~/.aks/bin/aks-harness-kql (schema guide, clusters list, --help), ~/repo/aks-skills aks-agent-harness-preview/skills/aks-agent-harness/SKILL.md, ~/repo/aks-skills experimental/skills/{kusto-query,aks-kusto}/SKILL.md, ~/repo/aks-skills experimental/skills/aks-kusto/kusto-meta.md, ~/repo/aks-skills experimental/skills/devinfra/knowledge/basics.md, agency-mcp-server-notes.md (kusto, datapedia)]
freshness_days: 90
---

# Kusto for DevInfra

The aks-skills plugins (devinfra, experimental, aks-agent-harness-preview) are
disabled, so no AKS skill text loads into a session any more. This runbook and
its appendix `kusto-queries.md` carry the knowledge we need. The appendix has
20 templates that were run on 2026-12-23. They cover E2E, the runner, release,
underlay, RP/CCP, IcM, ARM, WinterChimes and 1ES. The harness CLIs in
`~/.aks/bin` are still installed and work without the skill. Before you use
them, run `export AKS_AGENT_HARNESS_TELEMETRY=0`.

## Finding the right table

Go down this list in order and stop at the first source that answers the
question.

1. Start with `kusto-queries.md`, which has the common DevInfra questions with
   their cluster, database and a template.
2. `amcp describe kusto schema-guide` points to the static AKS guide. It covers the
   AKSprod, AKSccplogs, AKSinfra, AKSmetrics and AKSCCPMetrics tables, with
   column traps and query patterns. `aks-harness-kql clusters list --filter <x>`
   maps an alias or table name to its cluster and database.
3. Ask the live cluster with `.show tables`,
   `.show functions | project Name, Parameters, Folder` and `T | getschema`.
   Saved functions often already answer the question, for example the akse2e
   `e2e-common-v3` and `xxf` folders.
4. Search saved ASI queries with `amcp search asi saved query` →
   `amcp describe asi explore_content` → `amcp describe asi get_content`.
   Review KQL, parameters and data source, then use `amcp describe kusto
   kusto_query` for execution. See [examples](agency-mcp-usage.md#asi).
5. For TSGs that name tables, run
   `~/.aks/bin/context-sync search --in aks/aks-troubleshooting-guide '<symptom>'`
   (or use `--in troubleshoot-knowledge`).
6. Read the aks-skills text directly with `rg`/`view`. It is raw material: check
   it with `getschema` before you trust it. Useful files:
   `~/repo/aks-skills/experimental/skills/aks-kusto/kusto-meta.md`,
   `experimental/skills/devinfra/knowledge/basics.md`,
   `sigs/devinfra/skills/e2e-runner-knowledge/SKILL.md`, and the runnable `.kql`
   files under
   `experimental/skills/aks-incident-troubleshoot/autonomous-incident-investigation/kql/`.
7. For non-AKS datasets, use the datapedia catalog:
   `amcp call datapedia SearchDataCatalog '{"searchText":"..."}'`, then
   `GetDataset` / `GetDatasetColumns`. It needs a one-time browser sign-in by
   the user with `amcp datapedia-login`. If it reports `login-required`, ask the
   user; do not start the login yourself.
8. To lift the KQL out of an ADX dashboard, run
   `aks-harness-adx-dashboard inspect --dashboard-url <url>` (add `--page` or
   `--tile` to narrow it).

## Running queries

Use the harness CLI for any cluster in `clusters list`. It caches results for
5 minutes and retries on 429 and 5xx. For the hub databases (AKSprod, AKSinfra,
AKSccplogs, AKSmetrics) it also fails over between `akshuba.centralus` and
`akshubb.westus3` on its own, so do not wrap it in your own retry loop.

```bash
export AKS_AGENT_HARNESS_TELEMETRY=0
~/.aks/bin/aks-harness-kql query --cluster akse2e --database AKSE2EVstsPipelineStatus --limit 50 --output json <<'KQL'
TableName | where PreciseTimeStamp > ago(1h) | take 20
KQL
```

The `--limit` flag works like this: `-1` (the default) sets an output budget of
about 24k characters, `N` returns at most N rows, and `0` removes the CLI cap.
`--save f.json` writes the result to a file. `execute f.kql -p '_x=...'` runs a
`.kql` file that has front matter. `render draft.md` turns `[x](kql:<ref>)`
references into ADX links.

To check whether data is still arriving from a region, run
`aks-harness-kql clusters health --cluster <spoke host> --database AKSprod|AKSinfra|AKSmetrics`;
a lag of 15 minutes or less is healthy. `aks-harness-ksl` is a kubectl backed
by Kusto, for CCP and underlay pods only (`get`, `describe`, `logs`, `events`).
Set it up with
`aks-harness-ksl config set --underlay <hcp-underlay-...> --kusto-cluster https://akshuba.centralus.kusto.windows.net --database AKSinfra`.

Clusters that are not in the harness map (cdoops, 1es, oneespipelinesprod,
s360prodro) go through amcp:

```bash
amcp call kusto kusto_query "$(jq -nc --arg c https://<cluster>.kusto.windows.net --arg d <db> --arg q "$Q" '{cluster_uri:$c,database:$d,query:$q}')"
```

The harness CLI also accepts a full host name as `--cluster`. amcp does not
fail over: on a 429 or 503 from akshuba, retry once against
`akshubb.westus3`. Share a query with `kusto_deeplink_from_query`.

Run Kusto calls one at a time, never in parallel. Two heavy hub queries in a
row got `AllHubsUnavailable`. Always add a time filter and `take` or a
`summarize`. On hub tables, scope by `UnderlayName` or `RPTenant`. Use
`PreciseTimeStamp` on AKS tables; some tables (`AKSDevInfraSkuProvider`,
`KubePodSnapshot`, ARM) use `TIMESTAMP`.

Most query failures (`SYN0002`, `SEM0100`) come from a guessed column name, a
reserved word used as an alias (`first`, `last`), or a bare
`database(AKSprod)`. Write it quoted: `database('AKSprod')`.

## Clusters by use

| Cluster / database | Use |
| --- | --- |
| akse2e.westus2 / AKSE2EVstsPipelineStatus | E2E CI: `e2e_build()`, V3 scenario functions, AsyncQoSEvents, DeployerActivity, AKSDevInfraSkuProvider. Use the regional host; the region-less host hit a cert error |
| akse2e.westus2 / AKSDevInfraMSFTProdTelemetry, AKSE2ECustomer | E2E OTEL data (test plan owner), customer-side E2E logs |
| aksdevinfragbprod.westus2 / AKSDevInfra (alias `aksdevinfra`) | Runner (AKSE2Ev2Metrics, V3 results, OTELTraces), ReleaseController, AKSBuilderLog, DeployControllerProvision, GoProxy, Eno |
| aksdevinfra.westus2 / AKSShieldGuard, AZAKSRunner | CVE scanner; CLI runner (not checked 2026-12-23) |
| akshuba (hub) / AKSprod | RP telemetry (QoS, ContextActivity, ManagedClusterSnapshot), ToggleMonitorActivity, OverlaymgrEvents |
| akshuba (hub) / AKSinfra | Underlay: UnderlayNodeInfo, UnderlayKubelet, Deployer, KubePodSnapshot |
| akshuba (hub) / AKSccplogs | CCP: KubeAudit, ControlPlaneEvents, KubeAPIServer, Etcd |
| icmcluster / IcmDataWarehouse | IcM history (`Incidents`, dedupe with `arg_max(ModifiedDate, *)`) |
| armprodgbl.eastus / ARMProd | ARM requests through `Unionizer("Requests", "HttpIncomingRequests")`; resource owner discovery |
| cdoops.westus2 / AzRF_WinterChimes | WinterChimes red flags. Filter with `IsActionable != false`; do not hard-filter `RecordType == "AssetFinding"` |
| oneespipelinesprod.westus3 / oneespipelinetemplatesprod | NetIso runs |
| 1es / AzureDevOps | ADO build and pool telemetry (BuildTimelineRecord, DistributedTaskQueue) |

`azmsicl/CredsFree` returned 403 for us.
