---
title: Kusto clusters and query pattern for DevInfra work
keywords: [kusto, kql, adx, query, cluster, database, schema, getschema, akse2e, aksdevinfra, winterchimes, armprod, deeplink, kusto query failed, SYN0002, SEM0100]
last_verified: 2026-12-17
sources: [sessions (33+ with amcp kusto kusto_query, 2026-10..12), ~/repo/aks-skills experimental/skills/{kusto-query,aks-kusto}/SKILL.md]
freshness_days: 90
---

# Kusto for DevInfra

## Query pattern

```bash
Q=$(cat <<'KQL'
TableName | where TIMESTAMP > ago(1d) | take 20
KQL
)
amcp call kusto kusto_query "$(jq -nc --arg c https://<cluster>.kusto.windows.net --arg d <db> --arg q "$Q" '{cluster_uri:$c,database:$d,query:$q}')"
```

Check the schema first (`| getschema` or `kusto_describe_database_entity`);
most failures (`SYN0002`, `SEM0100`) came from guessed column names. Always add a
time filter and `take`. Share with `kusto_deeplink_from_query`. For AKS customer
clusters, a saved ASI query (`amcp search asi <words>`) is a good start.

## Clusters by use

| Cluster / database | Use |
| --- | --- |
| akse2e.westus2 / AKSE2EVstsPipelineStatus, UnderlayMetrics | E2E builds, underlay metrics |
| aksdevinfragbprod.westus2 / AKSDevInfra | ReleaseController, DeployControllerProvision, GoProxy, Eno |
| cdoops.westus2 / AzRF_WinterChimes | WinterChimes red flags (`RecordType == "AssetFinding"`) |
| aksdevinfra.westus2 / AKSShieldGuard | CVE scanner |
| armprodgbl / ARMProd | resource owner discovery |
| akshuba / AKSprod | AKS RP telemetry |
| oneespipelinesprod.westus3 / oneespipelinetemplatesprod | NetIso runs |
| 1es / AzureDevOps | ADO build and pool telemetry |

`azmsicl/CredsFree` returned 403 for us.
