---
keywords: [teams channel, teams triage, catch up teams, teams chat, unread messages]
last_verified: 2026-09-15
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 90
---

# Reference: Teams channel triage output

When helping me triage / catch up on a Microsoft Teams channel:

- **Always attach the Teams deep link to the item's title, in Markdown form**,
  so I can click straight through. Format the heading/bullet as a Markdown link:
  `**[<short title>](<teams-link>)**` — do NOT put the link on its own line
  below the title.
- Teams channel message deep-link format:
  `https://teams.microsoft.com/l/message/<channelId>/<messageId>?tenantId=<tenantId>&groupId=<groupId>&parentMessageId=<messageId>&teamName=<teamName>&channelName=<channelName>&createdTime=<messageId>`
  - `<channelId>` must be URL-encoded (e.g. `19%3A...%40thread.skype`).
  - `<parentMessageId>` and `<createdTime>` are the root message's id.
- For "yesterday to today" style requests, focus on items worth my attention
  (action required, direct asks, @-mentions of me, approvals/reviews pending,
  active incidents), and call out anything that **@-mentions me** separately.
- Do not use vague references like "style used in this chat"; always state the
  link format explicitly so instructions work across sessions.
