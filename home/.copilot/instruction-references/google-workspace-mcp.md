---
keywords: [gmail, google drive, google calendar, google docs, email personal]
last_verified: 2026-12-21
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 120
---

# Reference: Google Workspace MCP

- Use the configured `google-workspace` MCP server for Gmail, Google Drive,
  Google Calendar, Google Tasks, and Google Contacts tasks. Do not look for separate `gmail`, `drive`, or
  `calendar` MCP servers; those old entries were replaced.
- The server is local stdio, launched by
  `~/.local/bin/workspace-mcp`. It uses the credentials under
  `~/.local/share/gworkspace-mcp/` and refreshes Google OAuth tokens itself.
- Tool names are service-prefixed, such as `search_gmail_messages`,
  `search_drive_files`, `list_calendars`, and `get_events`. Let MCP tool
  discovery provide the exact schemas rather than guessing argument names.
- The configured args are `--single-user --tools gmail drive calendar tasks
  contacts --tool-tier extended` (about 42 tools). The OAuth client lives in
  GCP project `xuxife`, which already has Docs, Sheets, and Slides APIs
  enabled. Adding services that need new scopes requires re-consent: run the
  launcher once, open the OAuth URL it prints, and verify the saved `scopes`
  list with `jq` without printing tokens. To add other Workspace services or change permissions, update the
  `workspace-mcp` arguments in `~/.copilot/mcp-config.json` deliberately.
- Never print, commit, or copy the OAuth client secret or refresh token.

## Google Maps (`google-maps` MCP server)

- Public Maps data (places, routes, weather, name/URL resolution) comes from
  Google's Maps agent tools MCP (`https://mapstools.googleapis.com/mcp`),
  reached through the local stdio bridge `~/.local/bin/maps-mcp`. The bridge
  sends the API key as `X-Goog-Api-Key` from
  `~/.local/share/maps-mcp/api_key` (mode 600); never print or copy it.
- The key `copilot-maps-mcp` belongs to project `xuxife` (billing linked, AUD)
  and is restricted to mapstools, places, routes, geocoding-backend, and
  weather. Budget "xuxife Maps-Workspace guard" (AU$8) only sends alerts; it
  does not cap spend. Personal use should stay in the free monthly tiers.
- Present Maps results with Google Maps attribution/links as the terms
  require. `search_along_route` and some options bill as the Pro SKU.
- Personal Maps data (saved lists, reviews) is not available through this
  server; it would need restricted Data Portability API scopes. Timeline is
  stored on-device and only exportable from the phone app.
- The Custom Search JSON API is closed to new customers, so web search is not
  available through Google tools.
