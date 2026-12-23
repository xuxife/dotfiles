---
keywords: [managed sdp, msdp, wait duration, bake time, waitregion, validationfailed, pt1m, manual msdp run, sdp]
last_verified: 2026-12-16
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 60
---

# Managed SDP `wait_*` durations (manual runs)

## How `wait_*` reaches EV2

The aks-rp shared Managed SDP templates (`.pipelines/dev/managedsdp/managed-sdp-template.yaml`,
`managed-sdp-template-prod.yaml`, `toggles/service/pipelines/managed-sdp-toggle-template.yaml`)
turn each `wait_*` run parameter into an `sdp_wait_*` job variable:

```
coalesce(sdp_wait_override_<phase>, sdp_wait_override_all, parameters.wait_<phase>)
```

The release controller sets `sdp_wait_override_*` as queue-time variables
(`devinfraservices/releasecontroller/release/managedsdp_client.go`). The value goes into
the `Ev2RARollout` `ConfigurationOverrides`, replacing the per-stamp `WAIT_DURATION`
for one fixed region/stamp. That value drives the `waitRegion` step after that region,
so it applies even in a single-region run that selects that region. The aksbuilder
artifact (`RegionalConfiguration.json`, zconfig `devinfra.deploymentWaitDuration`) is
overridden, not consulted.

| Parameter | Region/stamp |
|---|---|
| `wait_staging` | westus2 `stamp_2` |
| `wait_canary_1` | eastus2euap `stamp_1` |
| `wait_canary_2` | centraluseuap `stamp_1` |
| `wait_uspilot` | westcentralus and westcentralusfre `stamp_1` |
| `wait_asiapilot` | eastasia `stamp_1` |
| `wait_medium` | uksouth `stamp_1` |
| `wait_heavy` | centralus `stamp_1` |
| `wait_pilot` | usgovtexas `stamp_1` (Fairfax) |

## Rule: never use a wait below 1 minute

EV2 `RegionAgnosticRollout` waits must be 1 minute to 7 days. To skip or shorten a
bake, use **`PT1M`**, never `PT0H`/`PT0M`/`PT30S`. The templates do not clamp it
(a clamp PR, !18335722, was abandoned in favor of this rule).

Failure signature: `healthcheck-<region>-1 / wait/waitRegion` fails with
`ValidationFailed: Specified Wait 'duration' in rollout parameters file is not in
allowed range 1 minute - 7 days for RegionAgnosticRollout`, retried hourly by
`onFailure.retry` indefinitely. Confirm in the ADO "Ev2 Managed SDP Rollout" log by
reading `configurationOverrides` (the artifact still shows the zconfig value).
Seen 2026-12: Devinfra-GoProxy (def 448518) runs 192715176 and 196311155, eastasia-only,
`wait_asiapilot=PT0H`. Runs selecting non-mapped regions (e.g. southeastasia) pass
with PT0H only because no override applies to them.

Cancelling the ADO run does not stop the EV2 rollout; the owner must cancel it in the
AME EV2 portal. Never run `az` against AME.

## Verifying `$[ ]` runtime expressions

ADO pipeline preview (`_apis/pipelines/<id>/preview`) and `yq` do not evaluate `$[ ]`
runtime expressions: preview "compiles" even with an unknown function or unbalanced
parentheses. To verify, run a temporary non-deploying pipeline on the Microsoft-hosted
`Azure Pipelines` queue that copies the expressions verbatim, injects overrides as
queue-time variables (declared `allowOverride` on the definition), asserts resolved
values, and includes a negative-control run. Generator used in 2026-12:
session `dca53acd-6486-4960-b0b4-01325e640144` `files/waitclamp-gen.py`.
