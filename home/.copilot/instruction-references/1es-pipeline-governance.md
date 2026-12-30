---
title: 1ES pipeline governance (MerlinBot inventory disables, Network Isolation, approval/permit checkpoints)
keywords: [merlinbot, missing inventory, inventory, product catalog, prodcatpipelinedisablement, artifact tags, service tree, pipeline disabled, disabled pipeline, queuestatus, nonproduction, production classification, inventory compliance, pipelineclassificationerror, netiso, network isolation, defaultdeny, permissive, cfsclean, policymap, startright, operation not permitted, blocked connections, goproxyprod, goms.io, pkix, approval, permit, checkpoint.authorization, checkpoint.approval, approvalservice, 卡在 approval, fcib, adodecluttering]
last_verified: 2026-12-23
sources: [sessions e1c31ad7 07e1d8bd 93efe199 85f62d09 5dc81afa 6439a18f 45651faf 4c3d34a6 9484b272 fb94cac6 5c8f142d 7e76b7f1 f0f921e2 (2026-12-02..23), ~/repo/aks-rp/test/e2eci/cmd/pipeline-reconciler/prod_catalog.go, https://networkisolationconfigs.blob.core.windows.net/config/config-msazure.zip (commit 621e72bc)]
freshness_days: 30
---

# 1ES pipeline governance

Three 1ES mechanisms keep stopping our pipelines. MerlinBot disables
definitions that have no Product Catalog inventory. Network Isolation (NetIso)
blocks outbound traffic during a build. Approval and permit checkpoints pause a
run until a human acts. Defaults: org `msazure` (id
`41bf5486-7392-4b7a-a7e3-a735c767e3b3`), project `CloudNativeCompute` (id
`09706533-03bf-4b43-9a9b-b49c75429646`). Discover ADO tools with
`amcp search --server ado <words>`; `pipelines_definition` returns its data as a
JSON string in `.content[0].text`.

## Approval, permit, authorization: a human action, notify at once

When a run waits on a person, tell xuxife right away instead of polling
silently, then keep watching:

```bash
~/.local/bin/agent-notify say -kind input "Build <id> of <pipeline> is waiting at <checkpoint>; please approve/permit in ADO"
```

Never approve, permit, or authorize anything yourself. A Permit grants the
pipeline access to a protected resource (agent queue, service connection,
environment, repo), so it is a permission change, and approvals belong to the
named approvers. The user wants to be asked promptly (7e76b7f1). Send one
notification per waiting checkpoint; do not repeat it on every poll.

In `_apis/build/builds/<id>/timeline` these show up as records with state
`pending`. `Checkpoint.Authorization` means a resource needs permission (the
Permit button). `Checkpoint.Approval` is a classic approval. OneBranch and
Managed SDP approvals appear as a Phase or Job named `ApprovalService`
("Task Approval service pending"), not as `Checkpoint.Approval`. To see which
resource or approver is blocking, read
`GET _apis/pipelines/checks/runs/<checkSuiteId>?$expand=1`, where
`checkSuiteId` is the `parentId` of the checkpoint record.
`Checkpoint.ProductionReadinessCheck` is not a human action: the first runs of
a new definition wait 10-60 minutes there, so just keep watching.

## MerlinBot "missing inventory" disables

1ES requires every build definition to be mapped to a Service Tree service in
Product Catalog (prod) and tagged production or nonproduction. A definition
without inventory is disabled by "GitOps (Build HighPriv)" (older revisions say
"MerlinBot"). The disables come in waves; 466944, 491023, 473048 and 491603 were
all hit around 17:30Z on 2026-12-20/21.

### Detect

The definition's `queueStatus` is `Disabled` and its latest revision says
`Disabled due to missing inventory. Check more at aka.ms/prodcatpipelinedisablement`.

```bash
amcp call ado pipelines_definition '{"action":"list","project":"CloudNativeCompute","definitionIds":[<id>]}' -- --org msazure \
  | jq -r '.content[0].text' | jq -r '.items[] | [.id,.queueStatus,.name] | @tsv'
amcp call ado pipelines_definition '{"action":"list_revisions","project":"CloudNativeCompute","definitionId":<id>}' -- --org msazure \
  | jq -r '.content[0].text' | jq -r '.[] | [.revision,.changedDate,.changedBy.displayName,.comment] | @tsv'
```

The `list` action prints "write operations need user approval" but still
returns data. Other disables look different. `Disabled build definition
inactive for at least 90|180 days ... aka.ms/adodecluttering` is inactivity
cleanup (5dc81afa): re-enable only if the pipeline is still wanted, no
inventory work is needed. A manual disable carries a free-text comment from a
person.

### Fix: map and tag (two PUTs)

Use a user token from `az login` (interactive browser login, see
`interactive-az-login.md`); the reconciler's service principal cannot call
these APIs (IcM 572307584). The same token works for both services. The
reference implementation is `MapAndTagArtifact` in
`~/repo/aks-rp/test/e2eci/cmd/pipeline-reconciler/prod_catalog.go:17-60`
(clients in `toolkit/devinfra/{prodcatalog,artifacttags}`). The UI alternative
is `https://product-catalog-web.prod.space.microsoft.com/ownership/build/41bf5486-7392-4b7a-a7e3-a735c767e3b3/09706533-03bf-4b43-9a9b-b49c75429646/<id>`.

```bash
def=<id>
id="vsts://41bf5486-7392-4b7a-a7e3-a735c767e3b3/09706533-03bf-4b43-9a9b-b49c75429646/$def"
at="Microsoft.AzureDevOps/BuildDefinition"
q=$(jq -rn --arg i "$id" --arg t "$at" '"artifactId=\($i|@uri)&artifactType=\($t|@uri)"')
tok=$(az account get-access-token --resource 56d81567-f53d-45dd-a7f3-c29843630b75 --query accessToken -o tsv)
pc=https://product-catalog-api.prod.space.microsoft.com
tg=https://artifact-tags-api.prod.space.microsoft.com
svc=f1d1800e-d38e-41f2-b63c-72d59ecaf9c0   # Service Tree: Azure Kubernetes Service (AKS)
h=(-H "Authorization: Bearer $tok" -H 'Content-Type: application/json')

# Read first: owning products and current tags
curl -sS "${h[@]}" "$pc/products?$q" | jq .
curl -sS "${h[@]}" "$tg/tags?$q" | jq .

# 1) map to the service (query string AND body both carry artifactType/artifactId)
curl -sS -X PUT "${h[@]}" "$pc/products/$svc/artifacts?$q" \
  -d "$(jq -nc --arg i "$id" --arg t "$at" '{artifactType:$t,artifactId:$i}')"
# 2) tag: nonproduction or production
curl -sS -X PUT "${h[@]}" "$tg/tags?$q" -d '{"tags":["nonproduction"]}'

# Verify
curl -sS "${h[@]}" "$pc/products/$svc/artifacts?$q" | jq .
curl -sS "${h[@]}" "$tg/tags?$q" | jq .
```

These are writes to Product Catalog and Artifact Tags; do them when the user
asked for the fix. `GET $pc/ownership/artifacts?$q` returned 404 "No ownership
document found" even after a good mapping (466944, 473048); that is index lag,
ignore it.

Choose the tag by what the pipeline does. E2E, validation, Buddy, DevInfra and
MSFTPROD pipelines are `nonproduction` under AKS (every one we mapped so far:
466944 AKS OpenSpec Validate, 491023 AgentBaker script signing test, 493867
Managed SDP Underlay Addons). A pipeline that extends the OneBranch **Official**
template must be `production`; otherwise its "Inventory Compliance Validation"
task fails with `PipelineClassificationError` ("must be classified as
Production"), as 493408 did. The code also knows OSTC_SubscriptionContainer
(`fa48b1ac-fdb1-4883-98d8-72ca1d94d580`), but none of our pipelines use it.

### Re-enable and verify

MerlinBot usually re-enables the definition by itself within minutes to an
hour after the inventory change (revision comment `Pipeline enabled by
MerlinBot in response to user inventory action...`; 466944, 491023). Re-read
`queueStatus` first. Only if it is still disabled, flip it (an ADO write; do it
on request):

```bash
ado=$(az account get-access-token --resource 499b84ac-1321-427f-aa17-267ca6975798 --query accessToken -o tsv)
u="https://dev.azure.com/msazure/CloudNativeCompute/_apis/build/definitions/$def?api-version=7.1"
curl -sS -H "Authorization: Bearer $ado" "$u" | jq -c '.queueStatus="enabled"' \
  | curl -sS -X PUT -H "Authorization: Bearer $ado" -H 'Content-Type: application/json' --data-binary @- "$u" \
  | jq -r .queueStatus
```

Then queue one run on master
(`POST _apis/pipelines/<id>/runs?api-version=7.1` with
`{"resources":{"repositories":{"self":{"refName":"refs/heads/master"}}}}`) and
confirm it gets past "Inventory Compliance Validation" (07e1d8bd: build
197867891 succeeded). If a definition was re-enabled by hand but its tags are
still `[]`, expect another disable: 473048 was in that state on 2026-12-23,
and 491603 was still disabled for missing inventory.

### Other MerlinBot policies

"1ES Inventory Policy" is a PR status policy (statusGenre
`MerlinBot-SpaceCodeOwnership`). "FCIB Governance" (statusGenre
`MerlinBot-FileAffordance`, author "GitOps Core Platform") checks Foreign
Checked-In Binaries: its presence forces PRs on that branch, but it only blocks
when a binary is detected; the ways out are the "Exempt" FCIB status or the
bypass-policies permission (6439a18f).

## 1ES Network Isolation (NetIso)

OneBranch and 1ES Pipeline Templates inject `1ESNetworkIsolation-linux-x64@1`
("🔒 Start Network Isolation") at the start of each job. The Start log shows the
mode (Enforce or Audit) and the selected policies (`PerPipelineConfig`,
`PerPipelineRequiredConfig`); the Stop task at the end lists "Blocked
connections:". Read the Blocked connections list itself; a "COMPLIANT" line in
the Stop log does not prove nothing was blocked.

### Recognize it

Symptoms we have hit:

- Go: `dial tcp <ip>:443: ... operation not permitted` to
  `goproxyprod.goms.io` (ARO Billing 287386 under DefaultDeny).
- `SocketException ... Operation not permitted` (eBPF block) to
  `files.pythonhosted.org` (Envoy 376167, fb94cac6).
- apt or PyPI to `archive.ubuntu.com` / `pypi.org` blocked by CFSClean
  (deploybox 285001, build 193445638, 9484b272).
- Bazel `PKIX path building failed`: the NetIso Linux HTTPS proxy re-signs
  GitHub/Maven/PyPI traffic and Bazel's JVM ignores `JAVA_TOOL_OPTIONS`
  (PSR 486632, 4c3d34a6).

Not NetIso: "Inventory Compliance Validation" failures (Product Catalog, above),
`Checkpoint.Authorization` (permit, above), ACR 401s (auth).

### Check a pipeline's policy

The config is public and keyed by build definition id:

```bash
curl -sSf https://networkisolationconfigs.blob.core.windows.net/config/config-msazure.zip | python3 -c '
import io,json,sys,zipfile
z=zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read()))
p=json.loads(z.read("Policies/msazure/policymap.json"))
print(json.dumps(p["StartRightPolicyMap"]))
for d in sys.argv[1:]: print(d, json.dumps(p["PolicyMap"].get(d, "UNMAPPED")))' <id> [<id>...]
```

Each entry has `Policies`, `RequiredPolicies`, and optional `MigrationBlocks`
and `Comments`. A pipeline is locked when `RequiredPolicies` contains
`DefaultDeny`; then `featureFlags.networkisolation.policy: Permissive` in YAML
is ignored (345569 and 491023 are locked, 287246 is not). A `MigrationBlocks`
entry is a dated grace period, e.g. 287386 and 323658 carry
`{"Policy":"DefaultDeny","DueDate":"2027-01-10","Comments":"[dawright] Rare outreaches to goproxyprod.goms.io"}`.
Unmapped definitions (466944, 473048, 492982) fall back to
`StartRightPolicyMap` by id threshold: Permissive, plus CFSClean from 439938,
CFSClean2 from 445096, CFSClean3 from 451131.

`Policies/NetIso.Shared.json` (JSON with comments; strip them before `jq`)
defines the chain DefaultDeny (the limit) → MigrationCandidate → Okay → Good →
Preferred; Preferred includes GoTool (`goproxy.devpackages.microsoft.io`).
`AllowedAdditionalDomainPatterns` only admits Azure service patterns, so
`*.goms.io` cannot be self-added. `FeatureFlags.json` →
`SetUpHttpProxyInLinux` has a SelectiveDisable list of
`org/project/repo/defId` (aks-rp 321372 is there for the Bazel case,
WI 2485895). The source repo is `mseng/Domino/_git/NetworkIsolationConfigs`.
Telemetry: Kusto `oneespipelinesprod.westus3` / `oneespipelinetemplatesprod`,
tables `NetworkIsolationRuns` and `NetworkIsolationAudit` (entitlement
TM-1ES-Pipelines-Telemetry-Readers); portal aka.ms/1es/netiso/portal.

1ES auto-locks pipelines that look clean (Stay-Clean tiers: Fast 14 days with
at least 8 runs plus an S360 item, Medium 40 days with 4 runs, Slow 90 days).
aksbuilder pipelines look clean while the warm-pool Go cache serves modules,
then break on the next `go.mod` bump after the lock.

### Fixes we used, in order of preference

1. **Route the traffic through CFS / approved feeds.** goproxyprod now forwards
   public modules to CFS (PRs !18320295, !18372208, !18421402; all six regions
   since 2026-12-18). Envoy rewrites `files.pythonhosted.org` to the Azure
   Artifacts feed `CloudNativeCompute_PublicPackages` with a Bazel downloader
   config plus `RULES_PYTHON_PIP_ISOLATED=0` (PR 18355265, Task 41205098).
   deploybox uses `azure.archive.ubuntu.com` for apt and installs azure-cli as a
   deb from packages.microsoft.com.
2. **Ask 1ES for an exception.** Endpoint vetting needs the endpoint owner as
   sponsor; the Bazel PKIX case is fixed by adding the definition to
   `SetUpHttpProxyInLinux` SelectiveDisable; an S360 exception goes through
   leadership. David Wright allowlisted `go.goms.io` and `goproxyprod.goms.io`
   for every policy, DefaultDeny included (NetworkIsolationConfigs PR 987688,
   merged 2026-12-22: rule "Global: goproxy.devpackages.microsoft.io" →
   endpoint `goms.io` in `NetIso.Shared.json`; US 41165236).
3. **Stopgap: a permissive clone.** A new definition starts Permissive under
   StartRight. Clones made: 488798 (of 345569), 489091 (323658), 490237
   (412291), 492982 (281162), 493408 (287386). Use queue 12818, authorize queue
   327606 and the service connections and repos (a Permit: ask the user), wait
   out ProductionReadinessCheck, and tag the clone `production` if it extends
   the Official template. Clones get re-locked eventually. After the goms.io
   allowlist was verified (2026-12-30) the originals 287386, 323658 and 345569
   are canonical again: 493408 deleted, 488798/489091/492982 disabled. Only
   Longhaul clone 490237 stays while GC/Longhaul are blocked on ACR
   `aksdevinfrareadonlyeastus.azurecr.io` (Task 41361875); Bazel
   `bcr.bazel.build`/`mirror.bazel.build` still violate DefaultDeny (Task 41361874).
   Validate on a DefaultDeny-locked original and read the Stop log's
   "Policy violations (not blocked)" list; a Permissive run passing proves little.

Testing goproxyprod (verified 2026-12-30): use a user token,
`az account get-access-token --resource https://microsoft.onmicrosoft.com/AKSGoProxyMSFT`,
as the basic-auth password (`curl -u "x:$TOK" https://goproxyprod.goms.io/...`).
The `x-aks-goproxy-upstream` response header shows `cfs` or `athens`. az CLI
cannot get a CFS token (AADSTS65001), so test CFS from inside a
`goproxy-api-2-0` pod with its mounted token. Proxy errors (`goproxy: cfs upstream request failed`) are logged in Kusto
`aksdevinfragbprod.westus2` / `AKSDevInfra` / `AKSDevInfraGoProxy`
(`log has "upstream request for"`; see session 45651faf).

Untested idea for Bazel: `--host_jvm_args=-Djavax.net.ssl.trustStore=/etc/1es-network-isolation/proxy-cacerts.jks`.

### Contacts and tracking

Ask in the Teams channel "Support - Network Isolation"
(`https://teams.microsoft.com/l/channel/19%3A2c774d8123cf459db0afb5de20fcb784%40thread.tacv2/Support%20-%20Network%20Isolation?groupId=886b1d22-e648-4492-af5f-6fbe81e73d4a&tenantId=72f988bf-86f1-41af-91ab-2d7cd011db47`)
or mail netiso@microsoft.com; posting needs the user's approval. People: David
Wright (NetIso), Paul Malmsten (CFS/Terrapin); group chat "GoTool and Network
Isolation" (`19:c4ef1695c0384d13b5e4e305c85ced17@thread.v2`). TSG: eng.ms
1es-build/networkisolation/resolving-defaultdeny-s360-items. S360 KPI
`0f27291c-bc52-49fa-a978-7b4a9c362107` ("[SFI-ES4.2.4] Network Isolation for
CFS endpoints") via `amcp s360-breeze`.

There is no saved ADO query. The anchor is User Story 41165236 "[NetIso] AKS
goproxy (goproxyprod.goms.io) blocked by 1ES Network Isolation DefaultDeny"
(parent 40765689); find related items with a WIQL title search:

```bash
W="SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project AND ([System.Title] CONTAINS 'NetIso' OR [System.Title] CONTAINS 'Network Isolation') AND [System.ChangedDate] >= @today - 60 ORDER BY [System.ChangedDate] DESC"
amcp call ado wit_query "$(jq -nc --arg w "$W" '{action:"wiql",project:"CloudNativeCompute",wiql:$w,top:30}')" -- --org msazure
```
