---
title: ADO pull request lifecycle (create, gates, Agency comments, merge, backport)
keywords: [pull request, pr, ado pr, pullrequest, ci check, gate, requeue, re-queue, policy evaluation, agency comment, blocking comment, merge conflict, draft, backport, cherry-pick, official branch, merge then release]
last_verified: 2026-12-21
sources: [sessions c8f76e84 1633a3dc 48039e9c d89461d2 45651faf (2026-12-14..21), ~/repo/aks-skills experimental/skills/ado-pr*/SKILL.md, sigs/devinfra/skills/requeue-e2e-pr-build-policy/SKILL.md]
freshness_days: 60
---

# ADO pull request lifecycle

Repo defaults: org `msazure`, project `CloudNativeCompute`, repo `aks-rp` unless
the link says otherwise. Branch names follow `xuxife/yy/mm/dd/<feature>`. Work
items, release-branch PR rules, and task linking are in `ado-task-defaults.md`.

## Done means merge-ready

A PR is ready for xuxife only when every CI check passes (including unit-test diff
coverage) and every Agency / bot review thread is answered and resolved. Keep the
diff clean: no commits from other branches. List PRs that need *his* approval or
PoP instead of trying to approve them yourself.

## Read state

```bash
amcp call ado repo_pull_request '{"action":"get","project":"CloudNativeCompute","repositoryId":"aks-rp","pullRequestId":N}' -- --org msazure
az repos pr show --id N --org https://dev.azure.com/msazure   # equivalent
```

`status=completed` means merged; reviewer `vote=10` means approved. Also check
`mergeStatus` (conflicts) and threads with `status=active` (blocking comments).

## Create, publish, abandon

```bash
az repos pr create --org https://dev.azure.com/msazure --project CloudNativeCompute \
  --repository aks-rp --source-branch xuxife/yy/mm/dd/<x> --target-branch master --title "..." [--draft]
az repos pr update --id N --draft false        # out of draft
az repos pr update --id N --status abandoned
```

## Agency / review threads

List with `amcp call ado repo_pull_request_thread '{"action":"list_comments",...}'`;
Agency bot threads have author "Agency". Fix or push back with a reason, then reply
and resolve:

```bash
B=https://dev.azure.com/msazure/CloudNativeCompute/_apis/git/repositories/aks-rp/pullRequests/N/threads
az rest --method post --resource 499b84ac-1321-427f-aa17-267ca6975798 --url "$B/T/comments?api-version=7.1" --body '{"parentCommentId":1,"content":"..."}'
az rest --method patch --resource 499b84ac-1321-427f-aa17-267ca6975798 --url "$B/T?api-version=7.1" --body '{"status":"fixed"}'
```

## Re-queue an expired or failed gate

Policy evaluations reject plain `7.1`; use `7.1-preview.1` (verified in 12
sessions) or `6.0-preview.1`. The artifact id uses the project GUID:

```bash
A="vstfs:///CodeReview/CodeReviewId/09706533-03bf-4b43-9a9b-b49c75429646/<PR>"
az rest --resource 499b84ac-1321-427f-aa17-267ca6975798 --url \
  "https://dev.azure.com/msazure/CloudNativeCompute/_apis/policy/evaluations?artifactId=$A&api-version=7.1-preview.1"
az rest --method patch --resource 499b84ac-1321-427f-aa17-267ca6975798 --body '{}' --url \
  "https://dev.azure.com/msazure/CloudNativeCompute/_apis/policy/evaluations/<evalId>?api-version=7.1-preview.1"
```

The PATCH returns `status: queued` and a build id. Gates seen: "AKS RP Unit Tests
V4", "E2E Build Only (Required)", "E2Ev2 (Default Toggle)", ev2 test builds.

## Merge, then build and release

When asked to "monitor and merge once approved", watch with an attached async
loop (`async-monitoring-pattern.md`). After merge, queue the build and release
immediately (`ev2-release.md`). Push blockers that need him with
`~/.local/bin/agent-notify say -kind input "<one sentence>"` and the final
outcome with `-kind done`. A build stuck at an approval, permit, or
authorization checkpoint is his action: notify at once and never approve or
permit it yourself (`1es-pipeline-governance.md`, which also covers MerlinBot
"missing inventory" disables and Network Isolation build failures).

## Backport

Fix on master first, then cherry-pick onto `official/vYYYYMMDD` in a fresh branch
and open a PR targeting that branch. Production changes stay with their owners;
E2E-only fixes we cherry-pick ourselves.
