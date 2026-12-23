---
title: EV2 rollouts and Managed SDP releases for DevInfra services
keywords: [release, ev2, rollout, managed sdp, msdp, emergency, staging, sea, southeastasia, msfteastus, rollback, build and release, release status, stuck release, ev2 portal, rollout summary, classic release]
last_verified: 2026-12-21
sources: [sessions c8f76e84 f0f921e2 45651faf cea203a6 b3b69107 (2026-12-14..21), ~/repo/aks-skills sigs/devinfra/skills/release-devinfra-component-msftprod/SKILL.md, experimental/skills/ado-release-status/SKILL.md]
freshness_days: 45
---

# EV2 rollouts and Managed SDP releases (DevInfra)

Before changing anything, check `ccoa-change-freeze.md`; never pass a `wait_*`
below `PT1M` (`managed-sdp-wait-durations.md`). Discover EV2 tools with
`amcp search ev2 <words>` and call `ev2 get_ev2_best_practices` once first.

## Read a rollout

DevInfra serviceId `f1d1800e-d38e-41f2-b63c-72d59ecaf9c0`; service groups
`microsoft.azurekubernetesservice.devinfra`, `...DevInfra.Runner`,
`...devinfra.chatbot`. A portal URL
`ra.ev2portal.azure.net/#/rollouts/<Test|Prod>/<svc>/<sg>/<rolloutId>` maps
straight onto the arguments (`"endpoint":"Test"` for Test URLs).

```bash
amcp call ev2 get_rollout_summary '{"serviceId":"<svc>","serviceGroupName":"<sg>","rolloutId":"<id>","endpoint":"Prod"}' | jq .structuredContent
```

Then `get_rollout_details` (`filterResourceGroups`, `includeStatusMessages`),
`get_latest_rollouts`, `list_rollout_history_for_custom_time_period`,
`get_latest_rollout_review_step_detail`. Service-group names are case-sensitive.

## Queue a Managed SDP / release pipeline run

```bash
az rest --method post --resource 499b84ac-1321-427f-aa17-267ca6975798 \
  --url "https://dev.azure.com/msazure/CloudNativeCompute/_apis/pipelines/<id>/runs?api-version=7.1" \
  --body "$(jq -n '{resources:{repositories:{self:{refName:"refs/heads/master"}},
      pipelines:{drop_root:{version:"master.YYMMDD.N"}}},
    templateParameters:{rolloutType:"emergency",selectedRegions_gb:"staging-westus2,southeastasia",
      wait_staging:"PT1M",overrideManagedValidationDuration:"false",
      managedValidationDurationInHours:"0",icmIncidentId:"0"},
    previewRun:true}')"
```

Run once with `previewRun:true`, then drop it. "走 emergency 以及 PT1M" means
`rolloutType=emergency` and every `wait_*`=`PT1M`. Release pipeline ids seen:
442083, 448518, 448964, 452319, 493652, 462855, 413011, 441863, 454390; the
drop often comes from build pipeline 280730. Look up the right id from the
service's `.pipelines/` YAML rather than guessing.

## Watch

Poll `_apis/build/builds/<id>/timeline` for stage and approval state, then
switch to EV2 summaries once the stage starts. "Task Approval service pending",
`Checkpoint.Approval`, or `Checkpoint.Authorization` (permit) means he must act:
push `~/.local/bin/agent-notify say -kind input "<one sentence>"` at once, keep
watching, and never approve or permit yourself (`1es-pipeline-governance.md`).
Use an attached async loop that exits on a terminal state, and push the final
outcome with `-kind done`. Report as a table or a Mermaid PR → build → release
diagram.

## What the agent cannot do

`ev2 cancel_rollout` and `retry_rollout_action` failed in every attempt
(`UnauthorizedCaller`, `MitigationNotAllowedForAction`). Hand those to xuxife
(portal + JIT), or cancel the ADO pipeline run instead
(`PATCH _apis/build/builds/<id>` with `{"status":"cancelling"}`). Classic
releases (msftprod, definition 1368) run serially: cancel stale pending ones
first. msftprod releases are owned by Yuchen's separate pipeline.
