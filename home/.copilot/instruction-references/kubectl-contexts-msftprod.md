---
keywords: [msftprod underlay, kubectl context, buildfarm, paunderlay, bazel remote cache, devinfra underlay]
last_verified: 2026-11-29
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 90
---

# Reference: kubectl contexts for MSFTPROD devinfra underlays

My local `kubectl` contexts map to the MSFTPROD devinfra regional underlay
clusters (the E2E environment / substrate) by region:

| `kubectl --context` | MSFTPROD region |
| --- | --- |
| `msfteastus` | MSFTPROD **eastus** |
| `msftwestus2` | MSFTPROD **westus2** |
| `msftsoutheastasia` | MSFTPROD **southeastasia** |

Pattern: `msft<region>` → `MSFTPROD <region>` (region spelled without separators,
e.g. `westus2`, `southeastasia`).

## MSFTPROD Bazel buildfarm (`msftpaeastus`)

The MSFTPROD Bazel buildfarm (namespace `aksbazelbuildfarm`) is **not** in the
`underlay` clusters above. It runs on a separate AKS cluster, `paunderlay`, in the
same resource group as `msfteastus`:

| `kubectl --context` | Cluster |
| --- | --- |
| `msftpaeastus` | `AKS Dev Infra` sub `4be8920b-2978-43d7-ab14-04d8549c1d05` / RG `devinfraregionalunderlay-msftprod-eastus` / `paunderlay` |

The chart targets it via `clusterName: paunderlay` in
`devinfraservices/aksbazelbuildfarm/aksservicemanifest.yaml`. Only eastus has a
`paunderlay` in MSFTPROD; westus2/southeastasia have only `underlay`.

As of 2026-11-29 Yuchen Wu was running a hand-applied NVMe experiment there:
nodepool `nvmev6` (16 × Standard_D64lds_v6, label `storage=nvme-v6`), worker
DaemonSets `aksbazelbuildfarm-shard-worker-{a,b,c}` (3 workers/node, 48 total) plus
an `nvme-init` DaemonSet, with the chart's `aksbazelbuildfarm-shard-worker`
StatefulSet scaled to 0. This is live drift from the repo chart (StatefulSet + PVC);
re-check current state before relying on it.

To recreate the context: `az aks get-credentials -g devinfraregionalunderlay-msftprod-eastus -n paunderlay --subscription 4be8920b-2978-43d7-ab14-04d8549c1d05 --context msftpaeastus`
(this switches the current context; switch back afterwards).

Use these when operating on the MSFTPROD underlay by hand — e.g. checking the
`acr-cleanup` CronJobs, or the `sku-provider` configmap that the `eastus` stage of
release `1370` updates. These context names are personal to my machine and must
**not** be written into repo specs (specs name the region/cluster, not my local
context alias).
