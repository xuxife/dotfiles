---
keywords: [ccoa, change freeze, ccoaschedule, holiday freeze, release block, rollout date, decommission date]
last_verified: 2026-11-24
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 60
---

# CCOA (Critical Change Only Advisory) change freezes

## Where the schedule lives

- `aka.ms/ccoaschedule` → `aka.ms/CCOA/Schedule` →
  `https://eng.ms/docs/cloud-ai-platform/engops/cre/proactive-operations/critical-change-only-advisory/critical-change-only-advisory/schedule.html`.
  Read it with `amcp call enghub fetch '{"url":"<that URL without .html>"}'`
  (needs MSFT-AzVPN; verified 2026-11-24). Plain `curl` and the EV2 knowledge
  MCP (401) cannot read it. Source markdown:
  `msazure/One/_git/cre_ccoa_eng_ms` `/documentation/index.md`.
- The machine-readable mirror in aks-rp is `GlobalCCOAWindows` in
  `devinfraservices/releasecontroller/common/official_release_dates.go`. Release
  controller cuts no official release on any day inside a window (overrides
  cadence, AddDates and SkipDates). Per-group `SkipDates`/`AddDates` there show
  how owners planned around the freeze (e.g. 12-03 catch-up officials).

## CY2026-27 windows (from the eng.ms page, read 2026-11-24)

All start/end at 16:00 UTC. CCOA applies to PROD only (TEST, STAGING,
PPE/EUAP/Canary and AI-reserved regions are excluded).

| Window | Category | Start → End (16:00 UTC) | Scope |
|---|---|---|---|
| Microsoft Ignite | Banner (awareness only) | 2026-11-15 → 11-21 | US |
| Walmart Critical Sales | Targeted (WMT services) | 11-22 05:00 → 11-23 | eastus2, scus, westus, westus2 |
| Black Friday / Cyber Monday | Standard | 2026-11-23 → 12-02 | Public, Fairfax, USNat, USSec, Bleu |
| December Holiday / New Year | Standard | 2026-12-23 → 2027-01-04 | + Mooncake |
| New Year Controlled Exit | Standard | 2027-01-04 → 01-12 | + Mooncake; per-service exit date via vibehub "CCOA Controlled Exit Schedule" app |
| Lunar New Year | Standard | 2027-02-04 → 02-15 | Mooncake, East Asia, Southeast Asia |

The aks-rp mirror `GlobalCCOAWindows` (11-01→11-05, 11-23→12-02,
12-23→01-04) does **not** include the New Year Controlled Exit (01-04→01-12):
release controller resumes official cuts on 01-05 while EV2 prod rollouts
may still need exceptions until a service's controlled-exit date.

## What it blocks (observed)

- Production EV2 rollouts stall at the next stage during a window (the
  DevInfra runner rollout sat in eastus2 from 11-23 02:58 with no progress).
  Already-running Managed SDP runs are not cancelled; they just stop advancing.
- Exceptions need a manual SafeFly change request (R2D) approved by a lead.
  Release controller's auto R2D hard-codes `IsCCOARequest=false`, so it never
  requests an exception for you. Precedent: SafeFly CRs 1.44008–1.44012
  (security-only MISE hotfixes, 11-23).
- Merging to `master`, ADO variable-group edits and test-only pipeline changes are
  not EV2 rollouts, but during a window the only things shipping are exception
  hotfixes on old official branches, so avoid destabilizing their E2E/release
  gates. Old officials stay live longer because no new officials are cut.

## Planning rule of thumb

Put risky test-infra flips and service deletions outside the windows; land them
the first business day after a window closes, and keep rollback windows from
ending inside a freeze.
