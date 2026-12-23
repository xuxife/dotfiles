---
title: AKS E2E build investigation, babysitting, and failure buckets
keywords: [e2e, e2ev2, e2ev3, e2e build, babysit, failure bucket, flaky, flake, e2e status, deploy failed, akse2e, runner, deploy controller, lts prerelease]
last_verified: 2026-12-15
sources: [sessions 494f17bb 1188aa4c 0f62cb5a 57c8a606 d89461d2 4ec4cc84, ~/repo/aks-skills sigs/devinfra/skills/{babysit-e2e-build,e2e-flake-triage,e2e-runner-knowledge}/SKILL.md]
freshness_days: 60
---

# E2E investigation and babysitting

## Builds and logs

```bash
B=https://dev.azure.com/msazure/CloudNativeCompute/_apis/build/builds
az rest --resource 499b84ac-1321-427f-aa17-267ca6975798 --url "$B?definitions=<id>&branchName=refs/heads/master&\$top=10&api-version=7.1"
az rest --resource 499b84ac-1321-427f-aa17-267ca6975798 --url "$B/<buildId>/timeline?api-version=7.1"
az rest --resource 499b84ac-1321-427f-aa17-267ca6975798 --url "$B/<buildId>/logs/<logId>?api-version=7.1"
```

`amcp call ado pipelines_build` / `pipelines_build_log` also work. Re-run failed
stages through the builds API; skipping then re-running has the same effect as retry.

## Kusto

Use `akse2e.westus2.kusto.windows.net` (the region-less host hit a cert error):
`AKSE2EVstsPipelineStatus` (AKSE2Ev2Activity, AKSE2Ev3, AKSE2Ev2Metrics) and
`UnderlayMetrics` (E2EUnderlayMetricSamples, AKSE2EUnderlayKubelet). Release and
provisioning state: `aksdevinfragbprod.westus2` / `AKSDevInfra`
(DeployControllerProvision, AKSDevInfraReleaseController). See `kusto-devinfra.md`.

## Live deploy state

```bash
kubectl --context msfteastus -n deploy-controller-system get deploys.apps.devinfra.aks.goms.io
kubectl --context msfteastus -n deploy-controller-system get appdeploys
az container logs -g <rg> -n <runner-aci>      # runner logs
```

## Mental model corrections from xuxife

Each build's HCP databases are isolated per build, and the underlay is not shared
by multiple builds in the way it may look. Check before assuming cross-build
interference.

## Reporting

Report failure buckets as a table: bucket, count, example build, suspected cause,
owner, next action. Keep tracking in the main chat; use subagents for parallel
buckets.
