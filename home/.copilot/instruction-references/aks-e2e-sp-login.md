---
keywords: [aks-e2e-sp, e2e subscription access, test subscription, service principal login, sni, certificate login]
last_verified: 2026-11-25
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 120
---

# Reference: aks-e2e-sp SNI login fallback for E2E / test subscriptions

When your personal user account lacks access to an AKS E2E or test subscription
(for example `AKS E2E - Extension Conformance Tests`), the `aks-e2e-sp` service
principal may have Contributor/Owner access to it.

## Key identifiers

- **Service Principal**: `aks-e2e-sp` (App ID: `13bec9da-7208-4aa0-8fc7-47b25e26ff5d`)
- **Tenant**: Microsoft (`72f988bf-86f1-41af-91ab-2d7cd011db47`)
- **Key Vault**: `akse2ekeyvault` (in subscription `AKS Dev Infra`, RG `AKSE2EInfra`)
- **Certificate secret**: `aks-e2e-sp-s2s-cert` (stored as `application/x-pem-file`, CN `s2s.e2e.msft.aksdevinfra.io`)
  - Do **not** use `aks-e2e-sp-cert` (self-signed `CLIGetDefaultPolicy`) or `aks-e2e-sp-pi-e2e` (rejected by SNI subject check).

## Safe usage (isolated config dir + automatic cleanup)

Always use an isolated `AZURE_CONFIG_DIR` so you do not clobber your personal
`az` session, pass `--certificate` with `--use-cert-sn-issuer`, and delete the
temporary certificate immediately on exit:

```bash
set -e
TMPDIR=$(mktemp -d /tmp/e2esp.XXXXXX)
trap 'rm -rf "$TMPDIR"' EXIT

az keyvault secret download \
  --vault-name akse2ekeyvault \
  --name aks-e2e-sp-s2s-cert \
  -f "$TMPDIR/s2s.pem" -o none

export AZURE_CONFIG_DIR="$TMPDIR/azcfg"
az login --service-principal \
  -u 13bec9da-7208-4aa0-8fc7-47b25e26ff5d \
  --certificate "$TMPDIR/s2s.pem" \
  --use-cert-sn-issuer \
  --tenant 72f988bf-86f1-41af-91ab-2d7cd011db47 \
  --allow-no-subscriptions -o none

# Check access on target subscription:
az rest --method get \
  --url "https://management.azure.com/subscriptions/<SUB_ID>/providers/Microsoft.Authorization/permissions?api-version=2022-04-01" \
  --query "value[].actions" -o json
```

## Caveats

- Never print, log, or commit the downloaded PEM file.
- Use `--certificate` (not `-p` / `--password`, which newer Azure CLI rejects for certs).
- Only use this fallback when explicitly needed for E2E/test subscription operations where your personal account has no access.
