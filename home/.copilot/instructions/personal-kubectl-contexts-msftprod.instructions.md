# Personal instructions: kubectl contexts for MSFTPROD devinfra underlays

My local `kubectl` contexts map to the MSFTPROD devinfra regional underlay
clusters (the E2E environment / substrate) by region:

| `kubectl --context` | MSFTPROD region |
| --- | --- |
| `msfteastus` | MSFTPROD **eastus** |
| `msftwestus2` | MSFTPROD **westus2** |
| `msftsoutheastasia` | MSFTPROD **southeastasia** |

Pattern: `msft<region>` → `MSFTPROD <region>` (region spelled without separators,
e.g. `westus2`, `southeastasia`).

Use these when operating on the MSFTPROD underlay by hand — e.g. checking the
`acr-cleanup` CronJobs, or the `sku-provider` configmap that the `eastus` stage of
release `1370` updates. These context names are personal to my machine and must
**not** be written into repo specs (specs name the region/cluster, not my local
context alias).
