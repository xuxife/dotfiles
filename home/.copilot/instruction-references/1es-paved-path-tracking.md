---
keywords: [1es paved path, container patching, copa, dalec, kpatch, overlay image, addon image, patching chats]
last_verified: 2026-12-18
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 120
---

# Reference: AKS 1ES paved path / container patching tracking

My role: AKS Dev Infra lead and owner of the **overlay image build** (aks-rp
official images built by aksbuilder/Bazel on OneBranch, plus the addon images
that ship to customer clusters). Goal of tracking: gather the positions of each
group and reach a decision on how overlay/addon images get onto the 1ES paved
path (and later, faster CVE patching). Report progress per chat, then what
changed for the decision; keep confirmed facts separate from proposals.

## Tracked Teams chats

Read with `amcp call teams ListChatMessages '{"chatId":"<id>","top":50}'`
(page with `nextLink`; probe serially). Only report messages newer than the
"last read" date below, then update that date.

| Chat | chatId | What it is | Last read |
|---|---|---|---|
| AKS 1P Image Patching | `19:a49bc3147a39422aa42fca7ecdaf36dd@thread.v2` | Org-level strategy: Sajay (SLT deck), Brittnie/Riya adoption, Guang Power BI dashboard, Brendan (Office as #2), Weinong/Jitendra (kpatch PoC) | 2026-12-17 (00:00Z) |
| Eric, Jeremy, Mauro, +2 | `19:e88e60f819f74b638b5d5ad9cc1846b7@thread.v2` | How AKS itself counts as paved path: Sajay, Jeremy Rickard (Dalec, PushContainerImage v2 POC), Mauro Giusti (Infra images, own buildkit + signed sha), Eric Trexel | 2026-12-17 (00:00Z) |
| 1ES Build Progress Update and Discussion | `19:meeting_ZTQwZjY1MDUtMmMyNS00OWEzLWI2MmEtZTllYmUyOTRmOTg3@thread.v2` | Dev Infra internal: Yuchen Wu PoC (PR 18209370), Carol Wu, Chudi Huang | 2026-12-17 (00:00Z) |

## Key artifacts

- Feature 41183845 "Build: onboard AKS official images to 1ES Container
  Security paved path" (owner xingfeixu, created 2026-12-15). Its description
  holds definition / current state / required changes / open questions; keep it
  in sync. Yuchen's PoC 40767173 is now a User Story under it.
- Yuchen's User Story 40767173 (1ES Build PoC) and readout wiki
  `PersonalPlayground/1288514/AKS-RP-Bazel-Value-Validation-and-1ES-Container-Build-Readout`.
- Yuchen PoC PR 18209370, branch `users/yuchenwu/rp-1es-container-poc-20261205`,
  `.pipelines/poc/`: Bazel builds the rules_oci image, its layer tars are
  replayed by a generated Dockerfile into `1ES.BuildContainerImage@1`
  (BuildKit, `SOURCE_DATE_EPOCH=0`, `--provenance=false`), then pushed with
  `1ES.PushContainerImage@1` (local image -> ACR). 7/7 images reproducible
  digests, deployed on a standalone (2026-12-14).
- Riya/Chris "Faster CVE Patching for AKS 1P Services Proposal" (IRM; read via
  `amcp m365-copilot copilot_chat` with `fileUris`): Dalec via 1ES template
  long term, Bricklayer+Copa bridge; 1d/3d/30d lanes; same-version revision only.
- Jitendra kpatch/Copa doc: eng.ms containers-secure-supply-chain/continuous_patching_v2.
- Decks: Sajay "SLT-Patching-WIP-Draft.pptx" (2026-12-09) and Gaurav "Patch Management
  Mission.pptx" (2026-12-17). Full categorized link list lives in the References section of
  Feature 41183845 (rev 22, 2026-12-18); refresh it there, not here.
- Jeremy's pointer: 1ES `PushContainerImage@1` Container Flow v2 accepts an
  image tarball / OCI layout (eng.ms 1es-container-security paved-path
  multi-platform-builds).

## Agent pool facts (verified 2026-12-15)

- Today's official build `.pipelines/dev/OneBranch.shared.yaml` extends
  `v2/OneBranch.Official.CrossPlat.yml` and runs Bazel on a OneBranch custom
  pool (`isCustom: true`, `$(1ES_DevInfra_Bazel_Build_Official_Pool_Name)` =
  `1ES-AKS-DevInfra-Bazel-Build-Official-<slot>`, E16as_v5, Stateful, max 5).
- 1ES PT Pre-Job rejects that pool: "Using an image without
  1es-pt-prerequisites artifact is not allowed". Cause: `prepare-1es-agent-pool.sh`
  falls back to `imageType=SharedGallery` for BIGOS images (1 TB data disk), and
  only the Managed image path in `aks-dev-1es-pool.json` adds
  `linux-1es-pt-prerequisites-v2`.
- Yuchen PoC therefore splits: Bazel export on our pool (separate non-1ES-PT
  pipeline `RP.BazelExport.yml`), assembly/push on
  `1ES-PT-Ubuntu-2404-Official-Stateless` (~2-3 slots), SDL on
  `1ES-PT-AKS-DevInfra-MMS-Windows-SDL`.
- Tracked as Bug 41183440 under Feature 40767173 (created 2026-12-15, unassigned).

## Paved path definition (eng.ms 1ES Container Security, read 2026-12-15)

- Definition (1es-container-security/index + governed-build-types): a 1P image
  built in ADO with 1ESPT or OneBranch where 1ES Container Security tasks run on
  the image. Only template-managed ops count: 1ESPT `1ES.BuildContainerImage@1`
  (and `1ES.PushContainerImage@1` with `pushSource: tarball` for prebuilt
  images); OneBranch `onebranch.pipeline.imagebuildinfo@1` (import prebuilt
  tarball via `importImageFromPath`/`importImageName`). Script `docker build` /
  push = outside paved path, judged per image per run; evidence is
  `ContainerSecuritySetup@0|@2` in the run timeline. V2 = `containerFlowV2`
  (1ESPT) / `containerBuildPreview` (OB). Docs say docker-in-script will be
  broken in future.
- Injected per image: Qualys/CoMET scan (system packages only), Copa patch
  (`automaticContainerPatching`, never fails build), SBOM to ARG, SDL/secret
  scan of files, metadata + signing. OB imagebuildinfo also runs CG on each image
  and fails the build by default.
- aks-rp today: zero pipelines use these tasks. The official build does NOT
  push at build time (corrected 2026-12-15): default is `aksbuilder build
  --tags ev2`; `--pushimages` only on the dormant `imageSigningSteps` path.
  Images ride as OCI tarballs inside `drop_ev2_build/<rollout>.regionagnostic.ev2`
  and are pushed during the Managed SDP EV2 rollout by the `DeployEnv-<image>`
  shell step (`aksbuilder publish image`, oras/crane from tarball, digest-checked)
  to `registry` (e.g. acsproddeployment) before `Deploy-<step>`. Digest =
  rules_oci `.json.sha256` -> `all.image.digests.tar` -> `<IMG>_IMAGE_DIGEST`
  substituted into the deployer package at EV2-generation time + scope binding;
  AksApp pins `@sha256:` (120 aksapp files). Full contract: openspec
  `devinfraservices/openspec/specs/official-image-build-release/spec.md`
  (worktree branch `xuxife/26/12/15/official-build-image-flow-spec`, uncommitted).
  Paved path does NOT require pushing in the build pipeline (corrected
  2026-12-15 after Carol Wu's finding): OneBranch docs
  `onebranch/build/containerbasedworkflow/dockerimagesandacr/publishcontainerpreview`
  (pilot; onboarding step 2 = follow the Ev2+ORAS page) and
  `.../publishdockerimagesusingev2` endorse: `imagebuildinfo@1` (with
  `containerBuildPreview`, `saveImageToPath`) in build -> tar packaged with Ev2
  specs in a BUILD stage (no files added at release, SBOM validated) -> release
  Ev2 shell + `oras cp --from-oci-layout` to each cloud. ORAS only; FAQ says
  Crane not supported (aksbuilder crane fallback is used by 3 manifests on Bazel
  6.5.0: aksdistroless deployboximage/devimages/distroless). Pilot caveats: Copa
  auto-patching NOT available with the pilot; `saveMetadataToPath` unsupported.
  Gap = route our Bazel tarballs through `imagebuildinfo@1` import at build time
  and push the task's output tar (digest must come from that output).
  CG (governed repo 121026):
  official def 287246 phases are `nonProductionByPolicy`, not tracked; only
  "AKS Component Governance" + checked-in files are tracked on master.
- Unverified: whether import on our `isCustom` Bazel pool works in OB; whether
  Copa/metadata changes the pushed digest (Copa adds a layer -> new digest, breaks
  reproducibility and zconfig digest pinning unless digest taken from task output);
  how Guang's dashboard counts (likely the same metadata events).

## Open decision questions (update as answered)

- Unblock single-pipeline 1ES PT on the Bazel pool: bake pt-prerequisites into
  the BIGOS Packer image, or drop the data disk so the Managed path works?
- Or stay on OneBranch custom pool: does OB + PushContainerImage v2 count?

- Does pushing a Bazel/rules_oci OCI tarball via PushContainerImage v2 (no
  BuildContainerImage) count as paved path on Guang's dashboard? (Jeremy asking
  Anish, 1ES; Xingfei asked push-only in the Eric/Jeremy/Mauro chat on
  2026-12-15 - check for replies.)
- If not, is "self-pave + labels + run Copa" acceptable (Sajay), and which labels?
- Overlay vs addon (customer) images: same path or different?
- Copa vs Trivy-gating vs Dalec for Go-only distroless images.

## Our current vuln checks for overlay/addon images (verified 2026-12-15)

Mauro asked (2026-12-15) how overlay deployer images are checked. Answer: no
build-time gate. `OneBranch.Official.yml` has CG `failOnAlert: false`,
`skipComponentGovernanceDetection: 'true'`, `DisableGoCliScan: 'true'` (go CLI
scan breaks with goproxy). Scanning is post-build: `vuln-to-kusto` Trivy
daemonset on E2E underlay nodes -> AKSShieldGuard -> `cve-e2e/alerts` IcM per
owning team (27 configs); fixable CVE older than 15d = Blocking
(`00019_AKSContainerVulnReport.kql:79`); `secops-pr-block` blocks the owning
team's PRs; S360 (Qualys) covers registry images for compliance/OOSLA.
No Copa anywhere in aks-rp pipelines today (Sajay: "at least run copa"):
official images are rules_oci + oci_push, bypassing OB/1ES container build
tasks; Buddy sets `automaticContainerPatching: false`; Yuchen PoC disables it
for parity. Copa mainly patches OS packages, so its value on distroless Go
images is limited.

## Chat developments 2026-12-15 (read 23:50Z)

- Dev Infra: Yuchen confirmed from OB source (GovernedTemplates/v2/Steps/Docker.Steps.yml)
  that imagebuildinfo@1 importImageFromPath + containerBuildPreview + saveImageToPath
  (enable_acr_push false) = paved path V2 and emits OCI tar with referrers for EV2+ORAS.
  Open: input tar format (rules_oci vs docker save), digest change. Our oras copy lacks
  `--recursive` (imagepublisher.go:281) -> would drop SBOM/signature referrers.
- Eric/Jeremy/Mauro: Sajay says key ask = attribution; 3 pillars (attribution, paved
  path builds, patch velocity); Thursday deck led by Gaurav. Mike/Mauro push for a
  check-and-stamp stage instead of mandated build tasks. Jeremy: CG needs only a metadata
  subset, can be invoked explicitly; CG one-pager coming, Jeremy prototypes this week.
  Copa can be disabled. 1ES push task injects labels (digest changes), signs after push,
  needs own ESRP service connection. OB->1ES migrations start July 2027. Oussema: OB
  tasks need compile-time image count. Mauro: Dockerfile builds get CG Dockerfile scan.
- Synced to Feature 41183845 ("Status update" section) 2026-12-15 23:56Z.

## Written definitions (shared by Guang, 2026-12-16)

- "Identifying Paved-Path Container Images" (1ES CS signed off, ARG in review): https://microsoft.sharepoint.com/:w:/t/1ES2/cQo9Wjuy6OJVRbTLKGD-E2qIEgUDhOhvaFw2n0VXA_CjD7WHKA
  — paved path = image has all three keys `<prefix>.image.build.pipelineTemplate`, `.image.build.containerTask`, `.image.push.pipelineTemplate` (prefix `com.visualstudio.msazure`); data in CloudMine `GovernedRepositoryBranchContainerImageDetails()` (aka.ms/cloudmine_access).
- "ContainerImage→ADOBuild Provenance Requirements" (CISO): https://microsoft.sharepoint.com/:w:/t/SKRIPT-proj-shared-php2shell/cQoxfb-CcSlwSI2QvvYrq7PgEgUBCQliuFL_zoIjaly_exnrrg
  — minimum labels: teamfoundationcollectionuri, teamproject, teamprojectid (new), pipelines.build.builduri; ACR push rejection proposed.
- Yuchen PoC 196299457 images carry none of the three keys (template labels disabled).
- Enforcement: ACIS first + ARG telemetry; comms Jan 2027, work Feb 2027.
- Status page: ADO Feature 41183845 (rewritten rev 13, 2026-12-17).

## Reading 1ES / OneBranch / CG source instead of running experiments (verified 2026-12-18)

- 1ES PT templates + agent scripts (YAML, Python, PowerShell, snapshot tests):
  ADO repo `msazure/1ESPipelineTemplates/_git/1ESPipelineTemplates`, branch `main`.
  Read a file with `GET .../_apis/git/repositories/1ESPipelineTemplates/items?path=<p>&versionDescriptor.version=main&includeContent=true&$format=text`.
  Useful: `scripts/build_docker_image.py` (labels/args), `scripts/write_container_image_build_event.py`,
  `scripts/container_image_events/*`, `v1/Core/Steps/Docker.*.yml`, `v1/Steps/ContainerImageBuild.yml`,
  and `test/PipelineSnapshot.Test/ShouldPass/Containers/*.verified.yml` (fully expanded pipelines).
- OneBranch templates: ADO repo `msazure/OneBranch.Pipelines/_git/GovernedTemplates`, `v2/Steps/Docker.Steps.yml`
  (imagebuildinfo expansion, ~line 400-700).
- ContainerSecurity* ADO tasks (Setup, CopyImage, Metadata, Copacetic, ...): no source repo found; download the
  task zip with `GET https://dev.azure.com/msazure/_apis/distributedtask/tasks/<taskId>/<version>` (minified `index.js` + `task.json`).
- CG: GitHub `microsoft/component-detection-internal` (clone with account xuxife). Event semantics: `docs/container-details-metadata.md`.
