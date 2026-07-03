# Personal instructions: Agency MCP usage

Usage:

```sh
amcp tools <server>                      # list a server's tools + schemas
amcp call  <server> <tool> '<json-args>' # invoke one tool
amcp tools <server> -- <extra-args>      # pass args through to `agency mcp`
```

Examples:

```sh
amcp tools kusto
amcp tools ado -- --org msazure
amcp call icm get_incident '{"id":123456789}'
```

## Recipes (prefer these over raw `call` — they encode the correct fields/format)

`amcp ado-bug` creates an ADO work item **as a child** of a parent, in ONE
command, with my ADO defaults baked in (project `CloudNativeCompute`, area
`CloudNativeCompute\AKS\Dev Infra`, iteration `CloudNativeCompute\AKS\Rb\MMM\CY26C4`,
org `msazure`, tags empty). It does `add_child` then a follow-up `update` for
the fields `add_child` can't set (`AssignedTo`, and `ReproSteps` for Bugs).
Use this instead of hand-crafting `wit_work_item_write` — it avoids the schema
trial-and-error (`add_child` needs `items` not `fields`; `update` needs JSON-Patch
`updates`; Bug description must go to `ReproSteps`, Task/PBI to `Description`).

```sh
# Bug (default): description -> Repro Steps
amcp ado-bug --parent 38667741 --title "..." --html-file /tmp/repro.html --assign xingfeixu@microsoft.com

# Task: --type Task; description -> Description (Task has no Repro Steps)
amcp ado-bug --type Task --parent 38667741 --title "..." --html "<b>...</b>" --assign xingfeixu@microsoft.com

# Preview the exact JSON-RPC payloads without creating anything:
amcp ado-bug --parent N --title "..." --html-file F --dry-run
```

Flags: `--parent N` (required), `--title T` (required), one of
`--html-file F` / `--html H` / `--html-stdin`, `--assign UPN`, `--type Bug|Task|...`,
`--project P`, `--area A`, `--iter I`, `--org ORG`, `--dry-run`. Prints the new
work item `id` and URL. Defaults live in `ADO_DEFAULTS` at the top of
`~/.local/bin/amcp` — edit there, not at call sites. Backups: `~/.local/bin/amcp.bak.*`.

## Reading a Word doc — use the `word` server (no recipe needed)

To read a Word doc (Word/SharePoint/OneDrive, **including a `:w:/p/…` link
someone shared in a Teams chat**), call the `word` server directly:

```sh
amcp call word GetDocumentContent '{"url":"<SharePoint/OneDrive sharing URL>"}'
```

It returns the **real plain-text content** plus `comments`, `fileName`, `size`,
`driveId`, `documentId`, `sensitivityLabel` — deterministic, **read-only, leaves
no copy**. This is the right path; use it, not `m365-copilot`, for a known doc.

Don't waste calls on these — they **don't** work for reading a shared doc:
- `m365-copilot` → only a slow (needs ~290s), non-deterministic LLM *summary*,
  and the text is buried in `rawResponse → messages[-1].text` (top-level `reply`
  is empty). Only use it for cross-doc semantic *questions*, never to read a
  known file.
- `sharepoint`/`onedrive` `getFileOrFolderMetadataByUrl` (param is
  `fileOrFolderUrl`, not `url`) → returns **metadata only** (id/size/driveId/
  webUrl), no body. Its `@content.downloadUrlNoAuth` **401s** with plain curl.
- `graph` server `/shares/{id}/driveItem` (or `/drives/.../content`) → **403**,
  its token lacks Files/Sites scope.
- `sharepoint uploadFileFromUrl` (copy into my drive then read) → **400**, and
  even if it worked it would **leave a copy** in my OneDrive. Never use it.
