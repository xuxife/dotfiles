---
keywords: [ado task, work item, jash, aks dev infra, link work item to pr, release branch pr, aks-rp release branch, sprint, iteration, area path]
last_verified: 2026-09-15
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 120
---

# Reference: ADO task defaults

For Jash / AKS Dev Infra tracking tasks, apply these defaults when creating or
updating Azure DevOps work items:

- `System.Tags`: empty (remove all tags)
- `System.AreaPath`: `CloudNativeCompute\AKS\Dev Infra`
- `System.IterationPath`: **never hardcode a sprint.** `amcp ado-bug` resolves it,
  in order: explicit `--iter` → the parent work item's iteration → ADO's current
  iteration for the team → **fail loudly and ask**. A pinned constant silently
  goes stale each sprint, which is exactly how items once landed in a finished
  iteration.

To check the current sprint by hand (ADO owns the calendar — sprints are not on
tidy month/quarter boundaries, e.g. CY26C5 ran 2026-08-17..2026-09-25, so do not
derive it from today's date):

```sh
amcp call ado work '{"action":"list_team_iterations","project":"CloudNativeCompute",
  "team":"AKS Dev Infra","timeframe":"current"}' -- --org msazure
```

**Fast path — use the `amcp ado-bug` recipe** (see *Agency MCP usage*), which
bakes these defaults in and handles the ADO API quirks for you:

```sh
amcp ado-bug --parent <FEATURE_ID> --title "..." --html-file /tmp/desc.html --assign xingfeixu@microsoft.com          # Bug
amcp ado-bug --type Task --parent <FEATURE_ID> --title "..." --html "<b>...</b>" --assign xingfeixu@microsoft.com     # Task
```

Only drop to raw `amcp call ado wit_work_item_write` for cases the recipe
doesn't cover (non-child items, batch updates, custom fields). Raw-call gotchas:
create-as-child = `action:add_child` with an `items` array
(title/description/format/areaPath/iterationPath), not `fields`; edits =
`action:update` with JSON-Patch `updates` (`[{op,path:/fields/…,value,format}]`);
`add_child` can't set `AssignedTo`/`ReproSteps` (do a follow-up `update`); a Bug's
body is `Microsoft.VSTS.TCM.ReproSteps`, Task/PBI use `System.Description`;
`wit_work_item` get needs `id`, not `workItemId`.

**Linking a PR to a work item** — use `wit_work_item_link_write` with
`action:link_to_pull_request`. It is the one ADO tool that demands **GUIDs, not
names**, for *both* `repositoryId` and `projectId`, and passing `project` (the
name) instead yields only a bare `The 'projectId' parameter is required` error:

```sh
amcp call ado wit_work_item_link_write '{"action":"link_to_pull_request",
  "project":"CloudNativeCompute","workItemId":<WI>,"repositoryId":"aks-rp",
  "pullRequestId":<PR>}' -- --org msazure
```

`amcp` now **resolves those names to GUIDs for you** (and caches them in
`~/.local/agency/amcp_ado_ids.json`), so the plain-name form above works; passing
real GUIDs still works unchanged. Re-linking an existing link returns
`already exists`, which is harmless. For reference, aks-rp is repo
`45442779-e72f-4447-9cd5-d3d2e2329e6e` in project
`09706533-03bf-4b43-9a9b-b49c75429646`.

**Creating a PR** is `repo_pull_request_write` with `action:create` — *not*
`repo_pull_request`, which is read-only (`get`/`list`/`list_by_commits`/`get_changes`).
Abandoning one is the same write tool with `action:update` + `status:"abandoned"`.

## Opening a PR against an `aks-rp` release branch (`official/*`, `daily/*`)

These branches use the **hotfix template**
(`.azuredevops/pull_request_template/branches/official.md`), and the
`AKS Code Gates-Check PR Description` build enforces it with
`.pipelines/dev/scripts/prdescription/pr_description_guard.py`. Read that script
rather than guessing — three of its behaviours are not discoverable from the error
message.

**The guard keys off literal template prose, not just the checkboxes.** Each section
is matched by a regex bounded by two anchor strings:

| Section | Start anchor | End anchor |
|---|---|---|
| Hotfix Objective | `What is the purpose of this hotfix?` | `#### How the issue detected?` |
| How detected | `#### How the issue detected?` | `#### Release Mode` |
| Release Mode | `#### Release Mode` | `The release mode you selected will be executed automatically by the Release Controller.` |

Delete any one of those lines — including the easy-to-mistake-for-filler question
`What is the purpose of this hotfix?` — and `re.search` returns None, which the guard
reports as:

```
##[error]invalid Hotfix Objective: you need to make selection in the Hotfix
Objective section. Make sure to keep the original format of the PR template.
```

That message is misleading: it blames a missing selection when the selection is
present and the *section boundary* is what broke. Each section must also contain
**exactly one** `- [x]`; zero or two both fail.

**ADO caps PR descriptions at 4000 characters.** Over the limit, `az repos pr create`
exits 1 with `Invalid argument value. Parameter name: A description for a pull request
must not be longer than 4000 characters.` and **creates nothing**. This is what tempts
you to delete "redundant" template prose — don't; trim your own narrative instead. The
hotfix template has no external-impact checkbox and the guard `return`s before
checking one, so that line can be dropped for budget.

**Validate locally before pushing** — a CI round trip is ~4 min:

```python
import re
d = open('/tmp/pr-desc.md').read()
for rx, name in [
  (r'(What is the purpose of this hotfix\?)((?:.|\n)*)(#### How the issue detected?)', 'Hotfix Objective'),
  (r'(#### How the issue detected\?)((?:.|\n)*)(#### Release Mode)', 'How detected'),
  ('(#### Release Mode)((?:.|\n)*)(The release mode you selected will be executed automatically by the Release Controller.)', 'Release Mode')]:
    m = re.search(rx, d)
    sel = re.findall(r'(?i)- \[x\] (.*)', m.group(2)) if m else []
    print(name, 'OK' if len(sel) == 1 else f'FAIL {len(sel)} selections')
print(len(d), '/ 4000')
```

**Re-running a failed check after editing the description**: editing the description
does **not** re-trigger the policy build, and manually queueing the build with
`POST /_apis/build/builds` produces a *different* failure —
`failed to get pull request info, exit code: 400` — because the hand-queued run lacks
the PR context variables. Requeue the **policy evaluation** instead:

```sh
# find the evaluationId (note: api-version 7.1 is rejected; use 6.0-preview.1)
curl -s -G -H "Authorization: Bearer $TOKEN" \
  --data-urlencode "artifactId=vstfs:///CodeReview/CodeReviewId/$PROJECT_GUID/$PR_ID" \
  --data "api-version=6.0-preview.1" \
  "https://dev.azure.com/msazure/CloudNativeCompute/_apis/policy/evaluations" \
| jq -r '.value[] | select((.configuration.settings.displayName // "")|test("Check PR Description")) | .evaluationId'

curl -s -X PATCH -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{}' \
  "https://dev.azure.com/msazure/CloudNativeCompute/_apis/policy/evaluations/$EVAL_ID?api-version=6.0-preview.1"
```

`Release Mode` drives the Release Controller automatically, so it is a real
operational choice, not paperwork — **ask which mode is wanted**. `Start An Alongside
Release` runs a hotfix beside the in-flight release; `Abandon Current On-going Release`
kills it. Two policies stay red until a human acts and cannot be satisfied from the
CLI: **Proof Of Presence** and **Require a merge strategy**.
