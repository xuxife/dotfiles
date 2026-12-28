---
keywords: [amcp, agency mcp, mcp servers, tool discovery]
last_verified: 2026-12-22
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 120
---

# Reference: Agency MCP overview

Discover integrations with `amcp search <words>` or browse `amcp inventory
[server]`. Use `amcp describe <server> <tool>` for every result, including
local CLIs, recipes and native Copilot tools. `amcp call` is for managed MCP
tools only. See [usage](agency-mcp-usage.md) for examples and coverage limits.
Agency and the other servers managed by `amcp` are one-shot, not registered
in the chat context. Where configured, Google Workspace and Google Maps
remain deferred native Copilot MCP tools. GitHub uses `gh`. Phone alerts go
through Bark (`agent-notify`); the Telegram server was retired on 2026-12-23.

Agency self-updates and only fish puts it on PATH, so a bare `agency` fails in
agent bash shells. amcp resolves it itself on every call, via
`~/.config/agency/CurrentVersion/agency`, falling back to the newest version
directory and then PATH; `AMCP_AGENCY=<path>` overrides it. For a direct
command such as `agency watch`, run `~/.config/agency/CurrentVersion/agency`.
