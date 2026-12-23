---
title: AKS E2E build investigation, babysitting, and failure buckets
keywords: [e2e, e2ev2, e2ev3, e2e build, babysit, failure bucket, flaky, flake, flaky test, flake rate, flaky scenario, retry recovered, passed on retry, hidden failure, e2e-flake-steward, flake steward, e2e-flake-triage, efs-, turn app, xiangyu, e2e status, deploy failed, akse2e, e2e_scenarios, runner, deploy controller, lts prerelease]
last_verified: 2026-12-23
sources: [sessions 494f17bb 1188aa4c 0f62cb5a 57c8a606 d89461d2 4ec4cc84 82c1709b 4b03d673 8d6d5e06 fdd8b037, ~/repo/aks-skills sigs/devinfra/skills/{babysit-e2e-build,e2e-flake-triage,e2e-runner-knowledge,requeue-e2e-pr-build-policy}/SKILL.md, ~/repo/aks-skills sigs/devinfra/skills/e2e-flake-triage/{README.md,steward.py,flake/queries.py,flake/aggregate.py}, ~/repo/aks-agentic-workflows teams/aks-devinfra/apps/e2e-flake-steward/{AGENTS.md,README.md,app.yaml,bootstrap.sh}]
freshness_days: 60
---

# E2E investigation and babysitting

## Builds and logs

```bash
B=https://dev.azure.com/msazure/CloudNativeCompute/_apis/build/builds
az rest --resource 499b84ac-1321-427f-aa17-267ca6975798 --url "$B?definitions=<id>&branchName=refs/heads/master&\$top=10&api-version=7.1"
az rest --resource 499b84ac-1321-427f-aa17-267ca6975798 --url "$B/<buildId>/timeline?api-version=7.1"
az rest --resource 499b84ac-1321-427f-aa17-267ca6975798 --url "$B/<buildId>/logs/<logId>?api-version=7.1"
```

`amcp call ado pipelines_build` / `pipelines_build_log` also work. Re-run failed
stages through the builds API; skipping then re-running has the same effect as retry.

## Kusto

Use `akse2e.westus2.kusto.windows.net` (the region-less host hit a cert error):
`AKSE2EVstsPipelineStatus` (AKSE2Ev2Activity, AKSE2Ev3, AKSE2Ev2Metrics) and
`UnderlayMetrics` (E2EUnderlayMetricSamples, AKSE2EUnderlayKubelet). Release and
provisioning state: `aksdevinfragbprod.westus2` / `AKSDevInfra`
(DeployControllerProvision, AKSDevInfraReleaseController). See `kusto-devinfra.md`.

## Live deploy state

```bash
kubectl --context msfteastus -n deploy-controller-system get deploys.apps.devinfra.aks.goms.io
kubectl --context msfteastus -n deploy-controller-system get appdeploys
az container logs -g <rg> -n <runner-aci>      # runner logs
```

## Flaky tests and flake rate

E2Ev3 retries a failed scenario up to 3 times inside the runner, E2Ev2 CI once,
and ADO shows only the final result. A flake is a failed attempt that a later
attempt of the same run passed. A run is one scenario of one suite in one build
(`buildVersion` × suite × `testScenario`); an attempt is one session. No single
official "flake rate" number was found, so use these definitions; they match
the steward code (`flake/aggregate.py`):

- flake (recovery) rate = runs with a failed and a passed attempt / runs (steward `masked_runs`)
- hard-fail rate = runs where every attempt failed / runs (`final_failed_runs`)
- attempt failure rate = failed attempts / attempts (steward `failure_rate`, per issue)

Query shape (verified 2026-12-23 on `akse2e.westus2` / `AKSE2EVstsPipelineStatus`,
about a minute for 7 days; pipe it to `aks-harness-kql query --cluster
akse2e.westus2.kusto.windows.net --database AKSE2EVstsPipelineStatus`):

```kql
e2e_scenarios(ago(7d), now())   // one row per attempt; source = v2 | v3
| where gitBranch == "refs/heads/master" or gitBranch startswith "refs/heads/daily/" or gitBranch startswith "refs/heads/official/"
| where buildVersion matches regex @"^(ebld|aksrcebld)\d+$"
| summarize attempts=count(), failed=countif(testPassed == false), passed=countif(testPassed == true) by buildVersion, source, testScenario
| summarize runs=count(), recovered=countif(failed > 0 and passed > 0), hardFailed=countif(failed > 0 and passed == 0) by testScenario
| where runs >= 20      // or: | where testScenario == "<name>"
| extend flakeRate=round(1.0*recovered/runs, 3), hardFailRate=round(1.0*hardFailed/runs, 3)
| top 20 by flakeRate desc
```

Unlike the steward, this keeps compatibility (`lastInProd`) runs and interrupted
attempts, so its numbers run a little higher. Do not use `retryTimes` as an
attempt index: v3 rows reach 46. Group by run, as in the query. The ADX dashboard
`e699294d-4e58-4b3a-8355-3d61140df025` ("E2E Scenario" page) already has
`isFlaky = (retryResult == "flaky")`. Two alerts do not help here: the Geneva
`[E2E Scenario Pass Rate][MasterValidation]` IcM is ignored (0 of 909 acked in
90 days), and the runner SIG alerts drop retry-recovered failures (`terminal_only`).

The 30-day retry analysis from 2026-12 (session 82c1709b) found the following.
About 46% of first-attempt failures passed on retry, and 21% of scenarios made up
93% of those recoveries. Scenarios that recovered in 10% or more of runs
hard-failed 12.8% of the time in the next 15 days, against 1.9% for scenarios with
no recoveries. So "passed on retry" is a real signal. The error text alone rarely
tells infra from product (only about 8% is clearly quota, network or RBAC).
Compare a failed and a passing attempt of the same run instead.

### Triage a suspected flaky test

1. Rerun evidence. Run the query for that scenario, split by branch and pipeline.
   Recovered runs mean flaky. If every recent run fails after a calm baseline,
   it is a regression (a burst), not a flake. If it fails only in one kind of
   build, scope it there: for example `lastInProd` compatibility builds, or an
   old `daily/` branch whose pipeline now tests a newer one. For one PR
   check-in failure, use the classification in aks-skills
   `requeue-e2e-pr-build-policy`: a `DeploymentActive` on a shared RG means
   requeue, and an error in the PR's own resources is a real failure.
2. Bucket by root cause, not by scenario. Use the failing step, the error code
   and the normalized message. One cause across scenarios is one issue. Use the
   steward's category (`scenario`, `common`, `aks`, `azure`, `region`,
   `unknown`) and pattern (`persistent`, `flaky`, `transient`, `unclear`) so
   our buckets match its threads. Name a culprit PR only if the failures start
   in the first builds that contain it and it touched the failing code.
3. Owner. For an accidental regression, the culprit's author. Otherwise the
   scenario author (`test/e2ev3/sigs/owners.go`, `e2e_ownership()`) or the
   nearest `owners.txt`. `common` goes to DevInfra. For `azure`/`region`,
   name the external team. Never route to a SIG lead or to anyone in
   e2e-runner-knowledge `do-not-mention.txt`.
4. Track. If the steward already has a thread for the cause, use it.
   Otherwise open one ADO Bug per root cause (`ado-task-defaults.md`; tag
   `AKS E2E Triage` like the steward's planned Bugs). Include the scenario,
   step, rates, example builds or ASI links, culprit and owner. Quarantine is
   only a proposal; the SIG lead decides. A team that wants the race to show
   can run a no-retry pipeline (`AKS_E2E_AUTO_RETRY_ENABLED=false`).
5. Verify the fix only in builds that contain the fix commit. The steward closes
   an issue after 20 clean attempts or 7 days.

### Xiangyu's e2e-flake-steward (Turn PoC)

The Turn App `aks-devinfra/e2e-flake-steward`, owned by Xiangyu Kuang
(`xikuan`), is discussed in the "E2E & Runner Agent" Teams chat. It reads
every E2Ev3/E2Ev2 attempt on master, `daily/*` and `official/*`, but not PR,
AgentBaker-bump or compatibility builds. It groups the failed attempts into
`efs-<10 hex>` issues, one per root cause; the IDs stay the same across runs.
Each issue gets one agent, which makes five checks (now, start, fixes, intent,
owner) and gives a confidence. The steward routes one owner, posts in Teams
(confidence 8 or more gets a thread, 6-7 goes only to the digest), opens draft
PRs for small test-only fixes and verifies fixes. Its entry points are `daily`
(16:00 UTC Mon-Fri), `burst` (every 3 h), `weekly` (Mon) and manual.

Where it lives: the App (`app.yaml`, the prompt in `AGENTS.md`,
`bootstrap.sh`) is in `~/repo/aks-agentic-workflows/teams/aks-devinfra/apps/e2e-flake-steward/`.
The code and the procedure are in `~/repo/aks-skills/sigs/devinfra/skills/e2e-flake-triage/`:
`SKILL.md` has the procedure and the diagnosis JSON, `README.md` the design and
scenarios S1-S16, and `steward.py` with `flake/` the engine. Each run pulls them
from aks-skills `main`, after `e2e-runner-knowledge/SKILL.md`.

Status on 2026-12-23: it is a PoC, still in shadow mode (it names owners but
mentions nobody). It posts only to the AKS Sandbox Teams Playground / `test`
channel. It writes its ledger to context-sync `aks/e2e-flake-steward-state`
and writes no ADO work items or IcM. It was validated end to end in msft-dev on
2026-12-09. It is in the msft-test overlay, but its README still says "not yet
deployed". Live state was not verified: the devbox has no `kubectl turn`, and
only the owner may invoke the App. Two changes need review before it goes to
production: live mode and the AKS Dev Infra channel (after at least 90% of
routings are judged right), and ADO Bug writes. A known miss on 2026-12-20: a
`lastInProd` compatibility failure was routed to the wrong owner, and
compatibility builds have been excluded since then.

To use it from the devbox, run `steward.py`, the canonical implementation,
read-only with a local ledger and `--dry-run`. This was verified on 2026-12-23.
It uses `~/.aks/bin/aks-harness-kql` and `az` tokens.

```bash
S=~/repo/aks-skills/sigs/devinfra/skills/e2e-flake-triage
L=<session folder>/files/flake-ledger.json           # never /tmp
export PYTHONDONTWRITEBYTECODE=1                     # keep the synced main clone clean
python3 $S/steward.py --ledger-file $L --dry-run collect            # 7-day window, ~35 s
python3 $S/steward.py --ledger-file $L --dry-run queue --limit 5    # issues, "X of Y attempts failed ... passed on retry"
python3 $S/steward.py --ledger-file $L --dry-run context --issue efs-<id>   # where and since when, per branch and pipeline
python3 $S/steward.py --ledger-file $L --dry-run prs --issue efs-<id> --grep '<terms>'   # fix, revert, port PRs
```

Locally, run only these commands and `show`/`recheck`. `publish`, `burst`,
`weekly`, `reply`, `fix-worktree`, `draft-pr`, `quarantine` and `dev-reset`
post or push, and `diagnose-all` starts Copilot agents. A local ledger does not
show what the bot posted, but the `efs-` IDs match its threads.

Hand off to the steward when a master, daily or official flake needs an owner
and follow-up over days. First check whether its `test` channel thread already
covers it. Ask Xiangyu or the E2E & Runner Agent chat, and post only with the
user's approval. Keep it here when the work is babysitting one build or PR, a PR
check-in failure, a branch or kind of build it skips, a runner (production
region) failure, or anything that needs an ADO or IcM write.

## Mental model corrections from xuxife

Each build's HCP databases are isolated per build, and the underlay is not shared
by multiple builds in the way it may look. Check before assuming cross-build
interference.

## Reporting

Report failure buckets as a table: bucket, count, example build, suspected cause,
owner, next action. Keep tracking in the main chat; use subagents for parallel
buckets.
