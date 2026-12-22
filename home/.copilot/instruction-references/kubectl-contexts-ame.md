---
keywords: [ame underlay, ame devinfra, host runner, kubeconfig ame, regional underlay]
last_verified: 2026-09-15
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 90
---

# Reference: kubeconfigs for AME devinfra regional underlays (host runner)

On the AME host runner machine, kubeconfigs for the AME devinfra regional underlay
clusters live at:

```
~/runner/kubeconfig/<deployEnv>-<region>
```

## File-name patterns

| File name pattern | Cluster type | What runs there |
| --- | --- | --- |
| `<deployEnv>-<region>` (e.g. `prod-eastus`) | **AME devinfra regional underlay** | e2e-controller (TestSuite CRs / E2Ev3 runner), sku-provider, gc |
| `pa-<deployEnv>-<region>` (e.g. `pa-prod-eastus`) | **prod-aware underlay** (`pa-underlay`) | `aksbazelbuildfarm` and other build/release-critical services |

`pa-` prefix stands for **prodAware** (GLOSSARY: `prod-aware underlay`, also
`paunderlay` / `prodAwareUnderlay`). The prod-aware underlay is a *sister* cluster
to the regular AME underlay — it lives in the same RG/subscription but is isolated
from it. Its primary workload is `aksbazelbuildfarm`.

## Examples

```sh
# Check what's deployed on the prod-eastus AME underlay (e2e-controller, sku-provider, etc.)
kubectl --kubeconfig ~/runner/kubeconfig/prod-eastus get pods -A

# Check the bazel build farm on the prodAware underlay for prod/eastus
kubectl --kubeconfig ~/runner/kubeconfig/pa-prod-eastus get pods -A
```

## Relationship to MSFTPROD kubectl contexts

The `msft<region>` kubectl *contexts* (see `personal-kubectl-contexts-msftprod`) are
for the **MSFTPROD** (MSFT tenant) devinfra underlay — that's a different footprint
(`deployEnv=msftprod`) used for the check-in E2E pipeline. The
`~/runner/kubeconfig/` files are for the **AME** footprint (`deployEnv=prod`, `int`,
etc.) used by the runner side.

These are released independently; a change live on MSFTPROD is not automatically
live on AME, and vice versa.
