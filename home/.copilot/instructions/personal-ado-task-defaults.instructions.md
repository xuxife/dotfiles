# Personal instructions: ADO task defaults

For Jash / AKS Dev Infra tracking tasks, apply these defaults when creating or
updating Azure DevOps work items:

- `System.Tags`: empty (remove all tags)
- `System.AreaPath`: `CloudNativeCompute\AKS\Dev Infra`
- `System.IterationPath`: `CloudNativeCompute\AKS\Rb\MMM\CY26C4`

**Fast path — use the `amcp ado-bug` recipe** (see *Agency MCP usage*), which
bakes these defaults in and handles the ADO API quirks for you:

```sh
amcp ado-bug --parent <FEATURE_ID> --title "..." --html-file /tmp/desc.html --assign xingfeixu@microsoft.com          # Bug
amcp ado-bug --type Task --parent <FEATURE_ID> --title "..." --html "<b>...</b>" --assign xingfeixu@microsoft.com     # Task
```

Only drop to raw `amcp call ado wit_work_item_write` for cases the recipe
doesn't cover (non-child items, batch updates, custom fields). ADO API gotchas
to remember there: create-as-child = `action:add_child` with an `items` array
(title/description/format/areaPath/iterationPath), not `fields`; edits =
`action:update` with JSON-Patch `updates` (`[{op,path:/fields/…,value,format}]`);
`add_child` cannot set `AssignedTo`/`ReproSteps` (do a follow-up `update`); a
Bug's body field is `Microsoft.VSTS.TCM.ReproSteps`, Tasks/PBIs use
`System.Description`; `wit_work_item` get needs `id`, not `workItemId`.
