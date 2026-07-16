# Personal instructions: Agency MCP usage

Usage:

```sh
amcp tools <server>                      # compact one-liners: tool(req*, opt): desc
amcp tools <server> --full               # full JSON incl. inputSchema (for writing call args)
amcp call  <server> <tool> '<json-args>' # invoke one tool
amcp tools <server> -- <extra-args>      # pass args through to `agency mcp`
```

`amcp tools <server>` prints a compact, token-cheap summary — one line per tool
as `tool_name(req1*, req2*, opt1, opt2): first line of description` (params
marked `*` are required). This is ~5x smaller than the raw JSON, so it's the
fast way to see what a server offers. When you actually need a tool's parameter
types/enums to build `call` args, re-run with `--full` to get the JSON schemas.

Examples:

```sh
amcp tools kusto                         # compact overview of kusto's 13 tools
amcp tools ado -- --org msazure          # compact; pass-through args go after --
amcp tools ado --full -- --org msazure   # full schemas + pass-through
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
