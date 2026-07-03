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

`amcp doc` reads/summarizes an M365 document (Word/SharePoint/OneDrive,
**including files shared to me via a `:w:/p/…` link**) using `m365-copilot`
semantic retrieval. Use this to read a doc someone dropped in a Teams chat —
don't hand-roll `graph`/`sharepoint`/`onedrive` calls for shared docs.

```sh
amcp doc "Summarize the Word doc 'E2E DALEC Image Pulls via Shared Kubelet-Identity Group' by Dane Keahi"
amcp doc "<question>" --web              # allow web-search grounding
amcp doc "<question>" --timeout 200      # override the 290s default
```

It encodes two non-obvious things that otherwise waste a round-trip each time:
- **Long timeout (default 290s).** `m365-copilot` is slow; a plain
  `amcp call m365-copilot copilot_chat …` hits amcp's ~40–60s cap and returns
  `timeout/no-response`. The recipe bumps `run_one(..., timeout=290)`.
- **Answer is nested, not in `reply`.** `copilot_chat`'s top-level `reply` is
  usually empty; the real text is `rawResponse` (a JSON string) →
  `messages[-1].text` (message[0] just echoes the prompt). The recipe digs it out.

Paths that **fail** for a shared doc (don't retry them): `sharepoint` /
`onedrive` `getFileOrFolderMetadataByUrl` on a `:w:/p/` share link errors out,
and the `graph` server's `/shares/{id}/driveItem` returns **403** (its token
lacks Files/Sites scopes). `m365-copilot` (i.e. `amcp doc`) is the working route.
