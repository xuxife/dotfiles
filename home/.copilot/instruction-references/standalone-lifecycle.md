---
title: AKS standalone dev environments (inspect, create, delete, quota, stale cleanup)
keywords: [standalone, standalones, delete standalone, create standalone, expired standalone, stale standalone, e2eBuildVersion, deploy-controller, 3 standalones, standalone quota, standalone exception]
last_verified: 2026-12-18
sources: [sessions 7a599e07 f29f4d61 48c14a85 (2026-12), Copilot memory "Delete an AKS standalone via kubectl delete ... e2eBuildVersion", ~/repo/aks-skills experimental/skills/{create-standalone,delete-all-standalones}/SKILL.md, sigs/devinfra/skills/cleanup-no-active-standalone/SKILL.md]
freshness_days: 60
---

# Standalone lifecycle

Standalones are `deploys` objects in `deploy-controller-system` on the
`msfteastus` underlay context (`kubectl-contexts-msftprod.md`).

## Inspect

```bash
kubectl --context msfteastus -n deploy-controller-system get deploys.apps.devinfra.aks.goms.io --show-labels
kubectl --context msfteastus -n deploy-controller-system get appdeploys
```

The `e2eBuildVersion` label identifies the build a standalone came from;
`standalone-<yymmdd><suffix>` names map to it.

## Delete (the correct way)

```bash
kubectl delete --context msfteastus -n deploy-controller-system deploys -l e2eBuildVersion=<build version> --wait=false
```

Do not delete Azure resource groups by hand. If a delete is blocked by policy
(`RequestDisallowedByPolicy`) or needs JIT, ask xuxife to JIT.

## Create

Through the pipeline `.pipelines/e2e/aks-standalone-dev-deploy.yaml` in aks-rp;
destroy with `.pipelines/e2e/aks-e2e-destroy-standalone.yaml`. Read the pipeline
YAML for current parameters before queuing.

## Stale or outdated standalones

Standalones built from old branches often show up as WinterChimes / CVE findings.
If the image issue is fixed on master, upgrade or delete the standalone directly;
if master still has the issue, fix it at the source. "清理一下过期的 standalone"
means list by age and owner, then delete the expired ones with the command above.

## Quota questions

"How can I get 3 standalones / file an exception" recurs in the helpdesk channel.
We have not verified the current limit or exception path; look it up in aks-rp
(deploy-controller / standalone pipeline config) and record the answer here with
a source before replying.
