---
keywords: [privacy manager, privacy review, s360 gdpr, gdpr, manifest tagging, data classification, annual privacy]
last_verified: 2026-09-15
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 90
---

# Reference: Privacy Manager + S360 Compliance via amcp

Two **different** systems are involved in the annual privacy review and the GDPR
tagging KPIs. Both are now native `amcp` servers. Keep them straight:

| `amcp` server | What it actually is | Read/Write |
|---|---|---|
| **`privacy-review`** | **Privacy Manager** (`mcp.privacymanager.microsoft.com`) — the annual **privacy review questionnaire**: scoping, data inventory, data use, GDPR readiness, reviewer comments. 49 tools, real MCP. | both |
| **`s360-compliance`** | The REST backend behind the **vnext.s360 Compliance blade** (`s360-compliance-prod-westus.azurewebsites.net`) — GDPR **manifest inventory + tagging**. Not MCP; amcp wraps it in a tool-shaped facade. | write |
| `s360-breeze` | (existing agency server) the **rest of S360**: KPI metadata, action items, exceptions, SLA state. **Not** the compliance blade. | both |
| `kusto` → `gdprdata.westus3` / `GdprDataProd` | The GDPR **data catalog feed** — the evidence layer (what is tagged, by whom, when). ETL snapshot, lags writes by hours. | read |

Rule of thumb: *questionnaire* → `privacy-review`; *tag/scope on an asset* →
`s360-compliance`; *"is this KPI firing / who owns it"* → `s360-breeze`;
*"what is actually tagged today"* → `kusto` GDPR feed.

## privacy-review — the annual questionnaire

```sh
amcp tools privacy-review                # 49 tools
amcp call privacy-review get_review_status '{"serviceId":"f1d1800e-d38e-41f2-b63c-72d59ecaf9c0"}'
```

`f1d1800e-d38e-41f2-b63c-72d59ecaf9c0` is the AKS service tree ID. Auth (scope
`api://df101433-3443-409a-8d7a-9c08e5fb3d77/.default`) is built in and minted
silently by `azureauth`; nothing to configure.

Do **not** use the Agency CLI plugin (`trusted-platform-privacy-review` in
`agency-microsoft/playground`). Its Phase 1 code scan takes ~68 min and its
Phase 2 MCP import **hangs on interactive OAuth** — unusable headlessly. Known
Phase-1 blockers if you ever do run it: `python` missing from PATH (needs a
shim), missing `azure-kusto-data` / `azure-identity`, `DefaultAzureCredential`
picking the devbox MSI (set `AZURE_TOKEN_CREDENTIALS=AzureCliCredential`), and
for a large service the GDPR manifest count exceeds Kusto result limits — its
`gdpr_catalog_lookup.py` must be patched to aggregate server-side. Run it with
`AGENCY_NO_INSTALLED_PLUGINS=true`.

## s360-compliance — reading and editing tags / GDPR scope

```sh
amcp tools s360-compliance                       # 7 tools

# READ — real-time, unlike the Kusto feed
amcp call s360-compliance get_manifest          '{"manifestKey":"<key>"}'
amcp call s360-compliance get_manifest_changes  '{"manifestKey":"<key>"}'
amcp call s360-compliance get_privacy_tag_options '{"tagType":"ProcessorColumnTag"}'
amcp call s360-compliance get_tag_delete_reasons '{}'

# WRITE — both are batch
amcp call s360-compliance delete_manifest_column_tags \
  '{"manifestId":"<key>","columns":["TIMESTAMP","level"],"tags":["Privacy.DataType.ManagedService.Related"]}'
amcp call s360-compliance set_manifest_gdpr_status \
  '{"manifestIds":["<key>"],"inGdprScope":false}'          # false = Out of Scope
amcp call s360-compliance reject_auto_applied_in_scope_tags \
  '{"manifestKey":"<key>","reason":"Contains test data not belonging to any user"}'

# anything not wrapped yet
amcp call s360-compliance gdpr_operation \
  '{"controller":"GdprOperation","action":"GetMaConfigs","params":{"manifestKey":"<key>"}}'
```

`<key>` is the manifest key — the GUID in the
`https://vnext.s360.msftcloudes.com/blades/compliance/<key>` URL, and the
`ManifestKey` column in the GDPR Kusto feed. So a KPI action item's URL gives you
the argument directly.

**`get_manifest` is the one to reach for first.** With `includeDetails` (default
true) it returns `GDPRStatus`, `UnReviewedAutoTagCount`, and every column with its
tags — and it is **live**, so it is how you confirm a write landed. It also
distinguishes an *applied* tag from a *rejected suggestion*: look at
`Tags[].TagData.actionStatus` (`ReviewRejected` means the suggestion was declined
and does not count) plus `source` / `via` / `updatedBy` / `confidence`.

Things that cost time to (re)discover:

- **Two endpoint shapes.** Most operations are wrapped in the
  `/v1/gdpr/GdprOperationProxy` envelope
  (`Controller` / `Action` / `HttpRequestMethod` / `HttpRequestParams` /
  `HttpRequestBody` / `HttpRequestHeaders`, always with header
  `GDPR-Action-Client: S360 GDPR Compliance`). A few are plain routes:
  `POST /v1/Compliance/DeleteManifestColumnTags` and
  `GET /v1/gdpr/GetManifestChanges?manifestKey=`. The envelope is generic, hence
  the `gdpr_operation` passthrough — new operations usually need no code change.
  Known controllers: `S360Compliance` (Manifest, GTASConfig, GetPrivacyTagOptions,
  SetManifestGdprStatus), `GdprCatalog` (DataTagsByTagType, GetDataHandlingNgpTags,
  RejectAllAutoAppliedInScopeTagsWithReason), `GdprOperation` (GetMaConfigs).
- **Body keys are inconsistently cased.** `inGDPRScope` inside
  `SetManifestGdprStatus`, but `manifestKey` (lowercase m) inside the reject call.
  Copy them exactly as captured.
- **Both write APIs are batch.** The UI makes you click column by column, but
  `ManifestIdAndColumnNames` and `ManifestIds` are arrays — 33 columns in one call.
- **Auth is reproducible headlessly.** Audience
  `https://microsoft.onmicrosoft.com/Service360`, scope `.default`; the
  az-default client (`04b07795`) mints it silently. The browser's `Authorization`
  header does not need to be copied, and its `OPTIONS` preflight is a browser-only
  CORS requirement — do not reproduce it.
- **Verify with `get_manifest`, not the Kusto feed.** Write success looks like
  `{"status":200,"result":{"Successful":true,"Results":[{"Success":true,"HttpResult":200}]}}`.
  The `GdprDataProd` feed is an ETL snapshot and still shows the old tags for hours.
- **Order matters when going Out of Scope.** An asset that is *In Scope with only*
  the tag you are removing becomes "In Scope + zero tags" → immediately trips
  **Tagging Required**. Strip tags *and* set `inGdprScope:false` in the same sitting.
- **Removing vs rejecting a tag is not the same thing.**
  `delete_manifest_column_tags` clears applied tags; a scanner may re-suggest them.
  `reject_auto_applied_in_scope_tags` records a justified rejection, which is the
  right move when DataScan mis-inferred personal data.
- **Justifications come from a fixed list — do not invent one.**
  `get_tag_delete_reasons` (`GdprCatalog/GetTagDeleteReasons`) returns the 9 accepted
  strings; pass one **verbatim**:
  `Contains OII data not In Scope for GDPR` · `Contains System Metadata not in Scope
  for GDPR` · `Contains Public Non-Personal data not In scope for GDPR` · `Contains
  Access Control Data not In Scope for GDPR` · `Contains Non-User Identifiable
  data(NPI)` · `Contains Test data not belonging to any user` · `Incorrectly tagged` ·
  `Not stored anymore` · `Other`. Note the inconsistent capitalisation
  (`not in Scope` vs `not In Scope`) — copy, don't retype.
- ⚠️ **`DeleteManifestColumnTags` does NOT record a justification.** Its body has no
  reason field, and adding one is silently ignored — verified by sending
  `"Reason": "..."` and then finding no reason in `get_manifest_changes` (the audit
  entry only has `changeType`/`action`/`changeObject`/`originalValue`/`timestamp`/
  `changedBy`/`source`/`client`). The `GetTagDeleteReasons` list feeds a *different*
  flow — the rejection dialog. So if a decision needs to be on the record, either use
  `reject_auto_applied_in_scope_tags` (auto-applied tags only) or write the rationale
  somewhere durable (work item / PR / review comment); do not assume the delete call
  captured it.
- **`actionStatus` on a tag tells you whether it counts.** `Final` = applied and live;
  `Unreviewed` = applied but nobody confirmed it; `Recommended` = a suggestion that was
  never applied; `ReviewRejected` = declined. Only `Final`/`Unreviewed` drive the KPIs,
  so an asset showing solely `Recommended`/`ReviewRejected` entries is effectively
  untagged.
- **The proxy answers `null` for an action it does not know**, with HTTP 200 and no
  error. So probing for an endpoint name proves nothing — capture the real call from
  the UI instead. (Guessing `GetRejectionReasons` returned `null` five different ways;
  the real name was `GetTagDeleteReasons`.)
- **`get_data_classification_recommendation` is cached; `get_manifest` is live.** After
  clearing tags on four assets, the recommendation tool still listed all four as
  carrying `Managed Service Data`, while `get_manifest` showed them clean. Use
  `get_manifest` for verification and treat the recommendation tool as a
  planning/overview aid only. S360 action items lag further still (~24h refresh).

If a capability is missing, capture it from the browser (DevTools → Network →
right-click → Copy as cURL), try it through `gdpr_operation` first, and only add a
named tool if it is worth the shorthand. **Delete the capture afterwards — it
contains a live bearer token.**

## ⚠️ `amcp s360-untag` is temporary

A one-off recipe for the 2026 Data Privacy Tagging cleanup: resolve every column
carrying a tag from the GDPR feed and strip them in one batch (dry-run by
default, `--yes` to apply).

```sh
amcp s360-untag --manifest <key> [--tag T] [--columns a,b] [--yes]
```

It hardcodes one KPI's remediation shape and is **not** meant to survive.
**Delete it once that KPI is cleared** — the durable surface is
`amcp call s360-compliance ...`.

## ⭐ The single most useful tool: `get_review_status`

```sh
amcp call privacy-review get_review_status '{"serviceId":"f1d1800e-d38e-41f2-b63c-72d59ecaf9c0"}'
```

Returns `readyToSubmit`, `totalFinishedQuestions/totalRequiredQuestions`, and
**per-section `blockingQuestionIds` + `topBlocker`**. This is the authoritative
readiness check.

**Use it FIRST and use it OFTEN.** I wasted a lot of effort reasoning about which
fields were "missing" from the UI when this tool would have said in one call that
the section was already complete and the real blocker was elsewhere. There is
**no submit/validate tool** — submission happens in the UI.

Other frequently used tools:

| Need | Tool |
|---|---|
| Whole review incl. all section answers | `get_privacy_profile {"serviceId": …}` |
| Reviewer + service-owner comments | `get_privacy_review_comments {"reviewId": …}` |
| Data inventory rows | `get_processor_data_inventory_by_review_id {"reviewId": …}` |
| S360 KPI backlog / SLA state | `get_s360_privacy_kpis {"serviceId": …}` |
| Docs Q&A (slow, ~30-60 s, sometimes vague) | `chat_documentation {"message": …}` |

Argument names are inconsistent across tools — some want `serviceId`, some
`reviewId`, some both. When one errors, read the message; it names the missing arg.

## Writing answers — `save_section`

```json
{"reviewId": "...", "serviceId": "...",
 "sectionName": "ReviewDataResidencyTab",
 "answers": [{"$type": "single-select", "questionId": "...", "value": "..."}]}
```

All four args are required, and it is `sectionName` (**not** `sectionId`).
`$type` discriminators: `text`, `textarea`, `single-select`, `multi-select`,
`multi-select-data-type`, `data-type-response`, `controller-data-type-response`,
`data-use-mapping`, `data-use-mapping-controller`, `cloud-environment`, `file`,
`consent-table`, `communications-table`.

### ⚠️ `save_section` does NOT validate enum values

A probe value `__probe_invalid__` on a `single-select` was accepted and persisted
with **HTTP 200**. **Never discover valid options by writing.** A wrong value sits
silently in the review, which is worse than leaving the field empty. Read the
option list from the UI, or from the inventory workbook's *Dropdown options* sheet.

### Other write gotchas

- Merging is **per-question**, not per-row. Array/grid answers
  (`data-use-mapping`, `data-type-response`, consent/communications tables)
  **replace the entire grid** — omitted rows are deleted.
- **`save_section_comments` OVERWRITES.** Always read-modify-write:
  `get_privacy_review_comments` → find the editable
  (`isReadOnly: false`) comment for that section → append → save. I destroyed a
  9,170-char reply this way once.
- Comments from previous rounds are `isReadOnly: true` and **cannot be edited**.
  A false statement in a locked reply can only be corrected by a new comment in
  the current round — so correct it explicitly rather than hoping nobody rereads.
- Dropdown strings must match **exactly**: `N/A - Not Personal Data` (capital
  P/D), `ms-employee-data` (not `microsoft-employee-data`).
- Tab visibility is driven by `UIExposed` on InitialAssessment. Setting it to
  `none` hides CookiesBanners/Notice from writes while submit-validation still
  requires them — a deadlock.
- Changing scoping (Processor ↔ Both) **silently wipes** answers on already-approved
  tabs. Snapshot `get_privacy_profile` before any scoping change.

## Data inventory is an xlsx upload, not `save_section`

```sh
amcp call privacy-review create_data_inventory_upload_session \
  '{"reviewId":"<RID>","type":"Processor"}'
# -> {"uploadUrl": ..., "fileId": ..., "expiresAt": ...}
# HTTP PUT the file to uploadUrl with headers:
#   x-ms-blob-type: BlockBlob
#   Content-Type: application/octet-stream
#   x-ms-meta-filename: <name>.xlsx
amcp call privacy-review upload_data_inventory_file \
  '{"fileId":"<fileId>","reviewId":"<RID>","type":"Processor"}'
```

`export_data_inventory_file` gives a download URL for the current workbook — the
**authoritative** source for valid dropdown values (sheets *Dropdown options* and
*Drop-down lists*), which is worth checking before asserting a classification does
or does not exist.

- The workbook's *Dropdown options* sheet contains **non-breaking spaces (`\xa0`)**
  in the option strings, but the backend only accepts the **normal-space** form.
  Copying a value out of that sheet fails with HTTP 400.
- **Non-personal-data rows must leave the geo-boundary columns blank**
  (`dataStoreCustomerBoundary`, `dataTransferOutsideBoundary`), or the upload
  fails with "Dependency violations". Personal-data rows must have them set.
- Upload errors are actually good — they name the exact row and column.

## GDPR data catalog (Kusto) — the evidence behind the review

Cluster `https://gdprdata.westus3.kusto.windows.net`, database `GDPRDataProd`.

### ⚠️⚠️ Query `Manifests_Snapshot`, NOT `Manifest`

**This is the single biggest trap and it invalidated an entire analysis.** The raw
`Manifest` / `ManifestSchemaColumnTag` tables retain assets that have already left
the catalog — a platform-wide cleanup on 2026-06-04 removed 455,109 Kusto
manifests across 161 services, and the raw table still holds them. `Manifests_Snapshot`
is the pre-filtered set that S360 and the tooling actually use.

Correct scope query:

```kql
Manifests_Snapshot
| where ServiceOid == "<service-tree-guid>"
// join tags with the liveness filter:
//   ManifestSchemaColumnTag.Status == 1   (not decommissioned)
//   IsFinal == true                        (applied, not a suggestion)
//   Tag.Type == 99                         (the taxonomy the S360 view shows)
```

Querying the raw tables produced bucket sizes ~3.6x too large and reversed an
outlier conclusion. Everything below assumes the liveness filter is applied.

### Reading tag provenance

`ManifestSchemaColumnTag` has `UpdatedBy`, `Via`, `Source`, `IsFinal`, `Confidence`.

- **`Source = "Manual"` does NOT mean a human reviewed it.** It only means "not an
  automated scanner inference". Most such rows are written by the service principal
  `b1dbc3a8-53f2-411b-8ae3-5a08a3250993` (`GdprServiceProd`) via the catalog API,
  through taggers named `Generic Code Tagging` / `urn:ms-platform:trustedplatform`.
- Real human tagging shows as `Via = "S360 GDPR Compliance"` with a real UPN in
  `UpdatedBy`.
- `<alias>+<guid>` in `UpdatedBy` is **automation running as that person**, not
  that person clicking.
- `IsFinal = false` rows are suggestions and were never applied.
- `Tag.Type` matters: 99 is the taxonomy the S360 view shows; 93 (DataScan v3
  sampler) is not and should be excluded.

So "who tagged this?" is answerable, and "almost nobody actually reviewed it" is
a legitimate, evidence-backed argument for re-tagging.

### Useful clusters

| Purpose | Cluster / DB |
|---|---|
| GDPR catalog | `gdprdata.westus3` / `GDPRDataProd` |
| AKS control-plane telemetry | `akshuba.centralus`, `akshubb.westus3` / `AKSprod` |
| CCP logs incl. kube-audit | `aksccplogsbl.eastus`, `aksccplogsdm.centralus`, `aksccplogsmwh.westus2` / `AKSccplogs` |

⚠️ **`aksccplogs.centralus` DOES exist — an earlier version of this note claimed it
did not, and that correction was itself wrong.** Re-verified 2026-09-10: it answers
with a Kusto **403 `UnauthorizedDatabaseAccessException`** — *"Principal
'aaduser=…' is not authorized to read database 'AKSccplogs'"*, `serviceAlias:
AKSCCPLOGS`. A non-existent cluster cannot return a database-level authorization
error, so the cluster is real and my principal simply lacks read access there.
**`akshuba.centralus` + `AKSccplogs` works** and is the path to use.

The durable lesson is still the original one, just stated correctly: **read the 403
body before drawing a conclusion from it.** `UnauthorizedDatabaseAccessException`
means "exists, no access"; a DNS/connection failure means "no such cluster"; an
empty `.show tables` means neither (see the ARM entity-group case). And enumerate
real cluster names from the catalog — the catalog registers ~60 **regional**
clusters, which is why the regional `aksccplogs*` names above return 200.

## Working rules for this kind of review

- **Verify every claim before writing it to a reviewer.** A retraction costs far
  more credibility than an "unknown". Prefer "we could not determine X" over a
  confident inference.
- **State the evidence boundary.** If only 3 of 438 repos were scanned, negative
  claims ("no component does X") must be scoped to what was actually examined.
- Kusto **query journals are role-gated** (`.show commands-and-queries` returns
  only your own queries without `AllDatabasesAdmin`). So a consumer list derived
  from repo grep is a **floor, not a complete picture** — say so.
- Read-only when investigating production: schema and access state only, never
  personal data, and never a mutating command.

## Verifying a data-exposure claim without reading the data

Claims like "this store contains Customer Content" are usually made from **source
analysis** (a config template) or **catalog tags**. Both can be wrong — the
deployed config may differ from the template, and catalog tags are mostly written
by automated taggers. **Verify against the live store**, but never retrieve values.

Safe primitives, in increasing order of what they reveal:

```kql
// 1. Is the field populated at all?
| summarize n=count(), populated=countif(isnotempty(requestObject))

// 2. How big is it? (distinguishes a real body from a "{}" stub)
| extend L=strlen(tostring(requestObject))
| summarize p50=percentile(L,50), p95=percentile(L,95), maxlen=max(L)

// 3. What is the SHAPE? bag_keys() returns key NAMES, never values.
| extend topkeys=tostring(bag_keys(todynamic(requestObject)))
| summarize n=count() by topkeys

// 4. Do specific sensitive sub-fields exist? Count keys, don't read them.
| mv-expand c=ro.spec.containers
| extend k=tostring(bag_keys(c))
| summarize has_env=countif(k has "env"), has_args=countif(k has "args")
```

**Classify instead of printing.** To answer "is this customer data or our own?",
bucket the value rather than displaying it:

```kql
// namespace: AKS-managed vs customer-owned, without printing customer names
| extend cls = iff(ns in ("kube-system","calico-system",…), "aks-managed", "CUSTOMER")

// source IP: public (customer's real address, EUII) vs internal
| extend cls = case(ipv4_is_private(ip), "private", isnotempty(ip), "PUBLIC-IP", "absent")
```

**The shared-value trick** — when you must characterize identity strings: a value
appearing across **many distinct clusters** is by definition a shared system
identity and is safe to display; one appearing on a single cluster may be
customer-specific, so only count it and report its *shape*.

```kql
| summarize rows=count(), clusters=dcount(cluster_id) by usr
| extend shown = iff(clusters >= 20, usr,
                     strcat("<cluster-specific, len=", tostring(strlen(usr)),
                            ", hasAt=", tostring(usr contains "@"), ">"))
```

**Always state sampling limits.** One regional cluster of ~60, a few hours, and
Kusto `take` is non-deterministic. Such numbers prove the exposure **exists** and
give an order of magnitude — they are not fleet-wide rates. Say so.

This approach found that a source-derived claim was **right about Customer Content
but wrong about which field carried the EUII** — the actor username was almost
always a service identity, while `sourceIPs` held public customer IPs on 42% of
rows. Both the confirmation and the correction came from aggregates alone.

## Looking up a data classification authoritatively

"Is X EUII?" is settled by two sources, not by intuition.

**1. The standard's own glossary** (`cai-standard.txt` §5):
> "EUII is data that directly identifies or could be used to identify the
> **authenticated C1 or C2 user of a Microsoft service**. EUII does not contain
> C1 admin data."

C1 = the enterprise customer, C1/C2 user = a user of that customer. **A Microsoft
engineer operating the service is not a C1/C2 user**, so employee data is not EUII.
The word "employee" appears nowhere in the standard.

**2. The machine-readable mapping** — the GDPR catalog `Tag` table has a
`ProcessorCategory` column that maps every tag to its taxonomy classification.
This is the definitive lookup and takes one query:

```kql
Tag
| where Name startswith "Privacy.Subject"
| project Name, ProcessorCategory, ProcessorSubCategory, ControllerCategory, Taxonomy, Type
```

| Tag | ProcessorCategory |
|---|---|
| `Privacy.Subject.EmailAccount` | End User Identifiable Information (EUII) |
| `Privacy.Subject.Name` | EUII |
| `Privacy.Subject.IPAddress` | EUII |
| `Privacy.Subject.User.ObjectId` | End User Pseudonymous Identifiers (EUPI) |
| `Privacy.Subject.MicrosoftEmployee.EmailAccount` | **Microsoft Employee Data** |
| `Privacy.Subject.MicrosoftEmployee.EmployeeId` | **Microsoft Employee Data** |

The taxonomy keeps a **separate `MicrosoftEmployee.*` tag family** so the two are
never conflated. Since **Customer Data = Customer Content + EUII**, and Microsoft
Employee Data is neither, **Requirement 4 (JIT + SAW) does not apply to it**.
EUPI is likewise not Customer Data.

That distinction decides scope, so check it before accepting or rejecting a claim
that some field "is only internal identities".

## 📖 The complete privacy tag → classification map

Three sources, in descending authority:

1. **`Enterprise Data Taxonomy (Asset Classification Standard)` PDF** (v3.95) —
   defines the *classifications*. On the privacy SharePoint:
   `/sites/privacy/Privacy Documents/Enterprise Online Services Asset Classification Standard/`.
   Reachable via `amcp call m365-copilot copilot_chat` (it cites the PDF verbatim).
2. **eng.ms `GDPR Tag Definitions`** — defines the *tags* and maps them to
   classifications, with per-tag guidance and exclusions:
   `.../meet-gdpr-compliance/gdpr-engineering-guidance/gdpr-tag-definitions`
   (fetch with `amcp call enghub fetch`; **needs MSFT-AzVPN**).
3. **The live API** — always current, and the one to trust when the docs lag:
   ```sh
   amcp call s360-compliance get_privacy_tag_options '{"tagType":"ProcessorColumnTag"}'
   ```
   Returns `Value`, `Category`, `SubCategory`, `RequiresInGdprScope`, `Deprecated`
   per tag. The GDPR catalog `Tag` table (`ProcessorCategory` / `ControllerCategory`)
   carries the same mapping but **no useful descriptions** — its `Description` column
   is only ever `GDPR scope determinant` or `Deprecated`.

**36 processor column tags across 12 categories.** In-scope categories first:

| Tag | Classification | Meaning / gotcha |
|---|---|---|
| `Privacy.DataType.CustomerContent.Related` | **Customer Content** | Documents, photos, videos, music uploaded to MS storage (incl. metadata naming that content) |
| `Privacy.DataType.Biometric.Related` | **Customer Content** | Facial/speaker verification, iris, fingerprint, posture |
| `Privacy.Subject.Name` | **EUII** | Name of the data subject. **Do NOT tag** resource group names, customer company names, computer names |
| `Privacy.Subject.EmailAccount` | **EUII** | Subject's email. Use the `MicrosoftEmployee.*` tag instead for MS staff |
| `Privacy.Subject.IPAddress` | **EUII** | Must be the **end user's** IP; MS employee IPs use the employee tag |
| `Privacy.Subject.PhoneNumber` | **EUII** | |
| `Privacy.Subject.ExternalIdentifier` | **EUII** | Other external identifier |
| `Privacy.Subject.Foreign` | **EUII** | Foreign subject |
| `Privacy.DataType.EUII.Related` | **EUII** | Catch-all for EUII not covered above |
| `Privacy.DataType.PreciseUserLocation.Related` | **EUII** | |
| `Privacy.DataType.DeviceConnectivityAndConfiguration.Related` | **EUII** | |
| `Privacy.DataType.SoftwareSetupAndInventory.Related` | **EUII** | |
| `Privacy.Subject.User.ObjectId` | **EUPI** | AAD object id — 128-bit UUID, immutable and non-reusable |
| `Privacy.Subject.User.Puid` | **EUPI** | Hash of the PUID; may persist after sign-out |
| `Privacy.Subject.User.OrgIdPuid` | **EUPI** | AAD PUID |
| `Privacy.Subject.User.OrgIdCid` | **EUPI** | Hash of AAD PUID + account creation date |
| `Privacy.Subject.User.Anid` | **EUPI** | |
| `Privacy.Subject.User.Sid` | **EUPI** | Windows security identifier |
| `Privacy.Subject.User.Xuid` | **EUPI** | Xbox Live account (1:1 with PUID) |
| `Privacy.Subject.User.OtherIdentifier` | **EUPI** | Fallback for any other user identifier |
| `Privacy.Subject.Device.OtherIdentifier` | **EUPI** | Device connectivity/config data |
| `Privacy.Subject.MicrosoftEmployee.EmailAccount` | **Microsoft Employee Data** | MS employee emails/aliases. **Auto-tagged centrally for Geneva streams**; non-Geneva assets must tag manually |
| `Privacy.Subject.MicrosoftEmployee.EmployeeId` | **Microsoft Employee Data** | |
| `Privacy.DataType.Account.Related` | **Account Data** | A field related to an Enterprise account |
| `Privacy.DataType.Support.Related` | **Support Data** | |
| `Privacy.DataType.FeedbackAndRatings.Related` | **Feedback Data** | |
| `Privacy.DataType.PublicPersonal.Related` | **Public Personal Data** | |
| `Privacy.DataType.ManagedService.Related` | **Managed Service Data** | ⚠️ see the warning below — very narrow, frequently misapplied |

**Not** in GDPR scope (`RequiresInGdprScope: false`):

| Tag | Classification | Meaning |
|---|---|---|
| `Privacy.Column.TenantId` | **OII** | AAD TenantId. Not a sufficient subject alone, but meaningful with an OrgIdPuid/ObjectId |
| `Privacy.Subject.User.HomeTenantId` | **OII** | Tenant that is home to an account |
| `Privacy.Subject.User.ResourceTenantId` | **OII** | Tenant that is *not* home to an account |

**Deprecated — never apply** (`Deprecated: true`): `Privacy.Related`,
`Privacy.NotRelated`, `Privacy.Datatype.Privacy.PSA` (all classified **Invalid**),
plus `Privacy.Datatype.AccountData.Payment` and
`Privacy.Datatype.PublicPersonalData.Related` (note the lowercase `Datatype` —
that spelling is the deprecated form; current tags use `DataType`).

Classification → GDPR scope: **In scope** = Customer Content, EUII, EUPI, Support
Data, Account Data, Feedback Data, MS Employee Data, Public Personal Data,
**Managed Service Data**. **Out of scope** = OII, System Metadata (Cloud Service
Data), Public Non-Personal Data, Access Data.

### ⚠️ `Privacy.DataType.ManagedService.Related` is almost never what you want

Per the Enterprise Data Taxonomy v3.95, a **Managed Service** is:

> "an adjunct, value-add service associated to one or more Microsoft Online
> Services providing **expert human capital resources** that provide real-time
> subject matter expertise to help the Customer operate and maintain the
> underlying services. These activities typically require **consented access to
> the customer's data** inside the online service."

and Managed Service Data is "all data provided to Microsoft by the Managed Service
customer and/or the **Managed Service personnel** as part of a Managed Service
**engagement**." It is limited to offerings **formally designated as managed
services** and explicitly does not apply to ordinary SaaS.

So it means *consulting-engagement artifacts* — case notes, recordings,
communications, customer data extracted with consent. It does **not** mean "data
from a managed service like AKS". Ordinary service-generated operational telemetry
is **System Metadata**: "data generated in the course of running the service, not
linkable to a user or tenant."

This tag is also **the only one of the 36 with an empty `SubCategory`** and is
**absent from the eng.ms `GDPR Tag Definitions` page** (which documents 28 tags) —
consistent with it being a niche classification rather than a general-purpose one.

Two practical consequences:

- Applying it to log/telemetry columns (`TIMESTAMP`, `level`, `stream`, `pod`,
  `source_line`) is **wrong** — those are System Metadata, and System Metadata is
  correctly represented by **no tag at all**, not by a "non-personal" tag.
- Because Privacy Manager's Scoping `DataCollectionTypes` has no
  `managed-service-data` value, the platform normalises it to **`Unknown`**, which
  is what makes it the sole trigger of the **Data Type Discrepancy** KPI. Verify
  with `amcp call privacy-review get_data_classification_recommendation`.

Correct fix for a mis-tagged telemetry asset: remove the tag (justification
`Contains System Metadata not in Scope for GDPR`, or `Incorrectly tagged`), and if
the asset then has no personal columns at all, set it Out of Scope.

### Domain classification without printing identities

To test "is this field only Microsoft employees?", extract **only the domain** and
bucket it — never display the principal:

```kql
| extend dom = tolower(tostring(split(clientPrincipalName, "@")[1]))
| extend isMs = dom == "microsoft.com" or dom endswith ".microsoft.com"
              or dom endswith "ame.gbl" or dom == "microsoft.onmicrosoft.com"
| summarize rows=count(), principals=dcount(clientPrincipalName),
            tenants=dcount(tenantID) by isMs
```

⚠️ **Do not write `dom endswith "onmicrosoft.com"`** — that is the *default* Entra
domain for **every** tenant including customers, so it silently reclassifies
customer identities as Microsoft and inverts the result. Match
`microsoft.onmicrosoft.com` exactly. I made this mistake once mid-analysis.

Counting **distinct tenants** alongside distinct principals is the strongest
signal: many tenants ⇒ many separate customer organisations, not internal operators.
