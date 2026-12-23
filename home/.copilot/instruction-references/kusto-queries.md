---
title: Common Kusto tables and KQL templates for DevInfra (appendix)
keywords: [kusto, kql, adx, kusto table, kusto 表, 查 kusto, 查表, 哪个表, 常用 kusto, 常用查询, kusto 模板, query template, which table, getschema, akse2e, AKSE2EVstsPipelineStatus, e2e_build, V3_Base_AKSE2Ev3_ScenarioResult, V3_ASI_Session_Log, AsyncContextActivity, AsyncQoSEvents, DeployerActivity, AKSDevInfraSkuProvider, no suitable sku, capacity, aksdevinfragbprod, AKSDevInfra, AKSE2Ev2Metrics, runner pass rate, runner 通过率, runner-beta, AKSDevInfraReleaseController, release state, AKSBuilderLog, ToggleMonitorActivity, toggle, AKSinfra, UnderlayNodeInfo, UnderlayKubelet, Deployer, KubePodSnapshot, underlay, hcp underlay, AKSprod, ManagedClusterSnapshot, AKSccplogs, KubeAudit, ccp namespace, IcmDataWarehouse, Incidents, icm kusto, ARMProd, HttpIncomingRequests, Unionizer, 429, WinterChimes, AzRF_WinterChimes, 1es, AzureDevOps, BuildTimelineRecord, agent pool]
last_verified: 2026-12-23
sources: [aks-harness-kql schema guide (static guide, updated 2026-06-15), live getschema / .show functions runs 2026-12-23 (session fdd8b037), sessions 1327ff2e 3d0998af cba70da2 3e8faa07 7a599e07 df2b71ab d7b30de9 d2d86af7 9214b89d b063420f 58286df1, ~/repo/aks-skills aks-agent-harness-preview/skills/aks-agent-harness/SKILL.md, ~/repo/aks-skills experimental/skills/{aks-kusto/kusto-meta.md,devinfra/knowledge/basics.md,diagnose-deployer-failure/SKILL.md,ado-pool-utilization/SKILL.md,aks-incident-troubleshoot/autonomous-incident-investigation/kql/runner/*.kql}, ~/repo/aks-skills sigs/devinfra/skills/{e2e-runner-knowledge,debug-e2e-capacity-exhaustion,cleanup-no-active-standalone}/SKILL.md]
freshness_days: 60
---

# Kusto query appendix for DevInfra

These are the queries that keep coming back in DevInfra work. Every template
below ran read-only on 2026-12-23 against the named cluster and database. Swap
the `<placeholders>` for real values and keep the time window small. How to run
them, how to discover other tables, and the cluster map are in
`kusto-devinfra.md`. If a column is missing, run `T | getschema` before you
guess, because these schemas drift.

```bash
export AKS_AGENT_HARNESS_TELEMETRY=0
~/.aks/bin/aks-harness-kql query --cluster akse2e --database AKSE2EVstsPipelineStatus --limit 50 --output json <<'KQL'
<template>
KQL
```

Each of these clusters also stores saved functions. List them with
`.show functions | project Name, Parameters, Folder`. On akse2e, folder
`e2e-common-v3` holds the V3 scenario and session helpers, and folder `xxf`
holds xuxife's own functions.

## E2E CI: akse2e.westus2 / AKSE2EVstsPipelineStatus

Q1. Which E2E pipelines are failing (ADO build results, with about one day of ETL lag)?
`VstsPipelineStatus` has had no rows since 2026-12-23, so use `e2e_build()`.
```kusto
e2e_build(1d)   // lookback; columns BuildId, DefinitionName, Result, Reason, SourceBranch, QueueTime, FinishTime
| where DefinitionName has "<CheckIn|MasterValidation|name part>"
| summarize total=count(), failed=countif(Result == "failed") by DefinitionName
| extend failRate = round(100.0 * failed / total, 1) | order by failed desc
```

Q2. Which E2Ev3 scenarios failed, and with what error? This works for PR/CI and,
with `deploy_env`, for staging.
```kusto
V3_Base_AKSE2Ev3_ScenarioResult()
| where PreciseTimeStamp > ago(1d) and deploy_env == "e2e"   // or: buildVersion == "ebld<buildId>"
| summarize runs=count(), failed=countif(not(testPassed)), sampleError=take_anyif(substring(error, 0, 200), not(testPassed)) by testScenario
| where failed > 0 | order by failed desc
```
To drill into one session, take `buildVersion`, `testScenario`, and `sessionId`
from Q2 and run
`V3_ASI_Session_Log("<ebldNNN>", "<Scenario_X>", "<sessionId>", 0)` for the log,
or `V3_ASI_Session_StepTimeline(...same args...)` for per-step timing.
`e2e_ccp_underlay("<buildId>")` lists the ccpNamespace and cx underlay that a
build used.

Q3. Which E2E underlays log a given RP error (the async side)?
```kusto
AsyncContextActivity
| where PreciseTimeStamp > ago(1h) and level == "error" and msg has "<error text>"
| summarize n=count(), ops=dcount(operationID), sample=take_any(substring(msg, 0, 160)) by Underlay
| order by n desc
```

Q4. Which standalone underlay runs which build, and is it failing operations?
This is the input for cleaning up standalone underlays.
```kusto
AsyncQoSEvents
| where PreciseTimeStamp > ago(1d) and Underlay startswith "standalone-"
| parse serviceBuild with "Version: " buildVersion " - Branch: " *
| summarize lastSeen=max(PreciseTimeStamp), ops=count(), failed=countif(resultCategory != "Success") by Underlay, buildVersion
| order by lastSeen desc
```

Q5. Why did the E2E deploy step fail? Look at the Deployer errors for one build.
```kusto
DeployerActivity
| where PreciseTimeStamp > ago(6h) and level == "error"
| where appVersion == "ebld<buildId>" or version has "akse2e.<buildId>"
| summarize n=count(), firstSeen=min(PreciseTimeStamp), sample=take_any(substring(msg, 0, 200)) by aksapp, appType, reason
| order by n desc
```

Q6. Is E2E capacity exhausted (SKU or subscription pool)? This table uses `TIMESTAMP`.
```kusto
AKSDevInfraSkuProvider
| where TIMESTAMP > ago(2d) and level == "error"
| where msg has "no resource available" or error has_any ("no resource available", "no suitable sku")
| summarize n=count() by day=bin(TIMESTAMP, 1d), DevInfraRegion, action, error=substring(error, 0, 80)
| order by day desc, n desc
```

## Runner: aksdevinfragbprod.westus2 / AKSDevInfra

Q7. What is the runner (v2) pass rate per region?
```kusto
AKSE2Ev2Metrics
| where PreciseTimeStamp > ago(1d) and event == "TestPlanFinish" and buildVersion in ("runner", "runner-beta")
| summarize runs=count(), passed=countif(testPassed) by DevInfraRegion, buildVersion
| extend passRate = round(100.0 * passed / runs, 1) | order by passRate asc
```
In this table `errorMessage` is mostly `null`. Get the error text from Q8 instead.

Q8. Which runner E2Ev3 scenarios fail, in how many regions, and why? Only
`runner-beta` and `runner-beta-s3` report here.
```kusto
V3_Base_AKSE2Ev3_ScenarioResult()
| where PreciseTimeStamp > ago(6h) and buildVersion startswith "runner" and deploy_env == "prod" and not(testPassed)
| summarize failed=count(), regions=dcount(region), sample=take_any(substring(error, 0, 200)) by buildVersion, testScenario
| order by failed desc
```
The same `V3_ASI_Session_Log` and `V3_ASI_Session_StepTimeline` functions exist
in this database.

## Release, rollout, toggles

Q9. Where is each DevInfra-managed service's release? (aksdevinfragbprod / AKSDevInfra)
```kusto
AKSDevInfraReleaseController
| where PreciseTimeStamp > ago(1d) and msg == "release state" and type == "official"   // train is `type`: official|daily|stagingDaily|hotfix
| summarize arg_max(PreciseTimeStamp, state, releaseName, releaseId, releaseGroup) by service
```

Q10. How is an EV2 CSE-app rollout going per region? (aksdevinfragbprod / AKSDevInfra)
```kusto
AKSBuilderLog
| where PreciseTimeStamp > ago(1d) and service == "<service>"   // rollout looks like "akscseapp.<service>"
| summarize lastSeen=max(PreciseTimeStamp), errors=countif(level == "error"), sampleError=take_anyif(substring(msg, 0, 160), level == "error") by rollout, location
| order by errors desc, lastSeen desc
```

Q11. What value does a toggle have per region, and which build serves it? (akshuba / AKSprod)
```kusto
ToggleMonitorActivity
| where PreciseTimeStamp > ago(2h) and toggleName == "<toggle>"
| extend serviceBuild = tostring(parse_json(log).serviceBuild)
| summarize arg_max(PreciseTimeStamp, toggleValue, toggleModifiedAt, serviceBuild) by toggleName, RPTenant, toggleDeployEnv
```

## Underlay / HCP: akshuba hub / AKSinfra

Hub queries fan out to every regional spoke. Filter by `UnderlayName` (the full
`hcp-underlay-<region>-cx-N` form) and keep the window to minutes. Unscoped
queries take more than 60 s.

Q12. How healthy are the nodes on each underlay?
```kusto
UnderlayNodeInfo
| where PreciseTimeStamp > ago(30m) and UnderlayName startswith "hcp-underlay-<region>"
| summarize arg_max(PreciseTimeStamp, K8sReady, K8sMemoryPressure, K8sDiskPressure, CPUUtil5, MemUsedPct) by UnderlayName, VMName
| summarize nodes=count(), notReady=countif(tostring(K8sReady) !~ "true"), memPressure=countif(tostring(K8sMemoryPressure) =~ "true") by UnderlayName
| order by notReady desc
```
For kubelet logs on that underlay, use
`UnderlayKubelet | where UnderlayName == "<underlay>" | where MESSAGE has_any ("NotReady", "PLEG", "eviction") | project PreciseTimeStamp, Host, MESSAGE`.

Q13. Which underlay deployer packages are failing?
```kusto
Deployer
| where PreciseTimeStamp > ago(1h)   // add: UnderlayName == "<underlay>"
| where level == "error" or isnotempty(DeployerErrorType) or isnotempty(PackageErrorType)
| summarize n=count(), underlays=dcount(UnderlayName), sample=take_any(substring(msg, 0, 160)) by PackageName, DeployerErrorType, PackageErrorType, ICMQueue
| order by n desc
```

Q14. Which CCP or underlay pods are unhealthy or restarting? This table uses
`TIMESTAMP`. For the same data in a kubectl-like view, use `aks-harness-ksl`.
```kusto
KubePodSnapshot
| where TIMESTAMP > ago(15m) and UnderlayName == "<underlay>"   // Namespace = ccpNamespace for CCP pods
| summarize arg_max(TIMESTAMP, Phase, Ready, RestartCount, NodeName, StatusReason) by Namespace, Name
| where Phase != "Running" or tostring(Ready) !~ "true" or RestartCount > 5
| order by RestartCount desc
```

## RP and CCP: akshuba hub / AKSprod, AKSccplogs

Q15. Which RP async operations fail in a region? (AKSprod)
```kusto
AsyncQoSEvents
| where PreciseTimeStamp > ago(30m) and RPTenant == "<region>" and resultCategory !~ "Success"   // success = resultCode "" + resultCategory "Success"
| summarize n=count(), clusters=dcount(resourceName), cxUnderlays=dcount(cxUnderlayName) by operationName, resultCode, resultCategory
| order by n desc
```
On QoS tables `UnderlayName` is always the svc underlay. The customer's CCP
underlay is in `cxUnderlayName`.

Q16. Who deleted or patched something in a CCP? Run `ManagedClusterSnapshot`
(AKSprod) first, then `KubeAudit` (AKSccplogs).
```kusto
// AKSprod: get the ccp id and underlay; snapshot column names differ from QoS tables
ManagedClusterSnapshot
| where PreciseTimeStamp > ago(1h) and subscription == "<sub>" and clusterName =~ "<cluster>"
| summarize arg_max(PreciseTimeStamp, namespace, UnderlayName, provisioningState, orchestratorProfile) by cluster_id
// AKSccplogs: mutating calls, actor = userAgent (user is often aksService)
KubeAudit
| where PreciseTimeStamp > ago(30m) and UnderlayName == "<underlay>" and namespace == "<ccpNamespace>"
| where verb in ("delete", "evict", "patch")
| summarize n=count(), lastSeen=max(PreciseTimeStamp) by verb, resource=tostring(objectRef.resource), userAgent=substring(userAgent, 0, 60)
```
On `ControlPlaneEvents` the `verb` column is empty for `kube-audit` rows. The
audit record is in `parse_json(tostring(parse_json(properties).log))`, so prefer
`KubeAudit`.

## IcM, ARM, security, 1ES

Q17. How many DevInfra IcMs were opened per day, and how many are still active?
(icmcluster / IcmDataWarehouse)
```kusto
Incidents
| where CreateDate > ago(7d) and OwningTeamName == @"AZUREKUBERNETESSERVICE\DevInfra"
| summarize arg_max(ModifiedDate, *) by IncidentId   // rows are versions; always dedupe
| summarize total=count(), active=countif(Status == "ACTIVE"), sev2=countif(Severity <= 2) by bin(CreateDate, 1d)
```
Swap the last line for `summarize n=count() by Title | top 20 by n` to find the
noisiest alerts. For a single incident, use `amcp icm` or
`aks-harness-icm incident show <id>`.

Q18. Does ARM throttle or fail calls to a provider? (armprodgbl.eastus / ARMProd)
The `ARMProd` database has no tables of its own; reach the regional data
through `Unionizer`.
```kusto
Unionizer("Requests", "HttpIncomingRequests")
| where TIMESTAMP > ago(15m) and targetResourceProvider =~ "Microsoft.ContainerService" and httpStatusCode >= 400
| summarize n=count(), subs=dcount(subscriptionId), p95ms=percentile(durationInMilliseconds, 95) by httpMethod, httpStatusCode
| order by n desc
```

Q19. Which actionable WinterChimes container-image findings are open?
(cdoops.westus2 / AzRF_WinterChimes)
```kusto
AzRF_WinterChimes_DRI_Details_Table
| where LastObservedTime > ago(1d) and IsActionable != false   // do not hard-filter RecordType; rolling ~24h window, rescanned ~8h
| where InWorkStream has "<workstream>" or ContainerImageName has "<image>"
| summarize assets=dcount(AssetId), lastSeen=max(LastObservedTime) by RecordType, ImageName
| order by assets desc
```

Q20. How loaded is an ADO agent pool? (1es.kusto.windows.net / AzureDevOps, ETL lag 5–7 h)
```kusto
BuildTimelineRecord
| where StartTime > ago(1d) and WorkerName startswith "<poolName>" and Type == "Job" and FinishTime > StartTime
| summarize jobs=count(), agents=dcount(WorkerName), p95min=percentile(datetime_diff("minute", FinishTime, StartTime), 95) by pool=tostring(split(WorkerName, " ")[0])
```
To map a queue to a pool and its `PoolSize`, use
`DistributedTaskQueue | where PoolName == "<pool>" | summarize arg_max(EtlIngestDate, *) by DistributedTaskQueueId`.
Count pool usage with `WorkerName` and never with `Build.QueuePoolId`.

## Traps hit while checking these

- `first` and `last` are reserved words. As column aliases they fail with
  SYN0002, so use `firstSeen` and `lastSeen`.
- Some functions are broken or empty. `e2e_underlay_active()` fails with
  SEM0100, and `GetRunnerIncidents()` returned no rows for 60 days, so do not
  rely on either.
- Two heavy hub queries back to back got `AllHubsUnavailable` (throttled on both
  akshuba and akshubb). Run queries one at a time and scope them by underlay.
