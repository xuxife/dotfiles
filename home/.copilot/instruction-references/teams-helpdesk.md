---
title: Teams helpdesk threads (read, draft replies) and Graph quirks
keywords: [teams, teams message, teams thread, helpdesk, reply draft, draft, channel message, aks dev infra channel, teams 403, teams 429, ListChannelMessageReplies]
last_verified: 2026-12-18
sources: [sessions f29f4d61 394744b1 243c3761 4c3d34a6 1608fee8 2392cfeb (2026-12), skill ~/.agents/skills/teams-channel-triage]
freshness_days: 60
---

# Teams helpdesk threads

Daily channel scans use the `teams-channel-triage` skill. This runbook covers a
single pasted Teams message link.

## Read

AKS team `e121dbfd-0ec1-40ea-8af5-26075f6a731b`; aks-dev-infra channel
`19:813211c8a8f74e1c922c4fa932435933@thread.skype`.

```bash
amcp call teams ListChannelMessageReplies '{"teamId":"<team>","channelId":"<channel>","messageId":"<id>","include":"attachments"}'
amcp call teams GetChatMessage '{"chatId":"<chat>","messageId":"<id>"}'
amcp call teams ListChatMessages '{"chatId":"<chat>","top":50}' > /tmp/t.json; jq -r '.content[0].text' /tmp/t.json
```

Read the whole thread and verify any PR or IcM claims with amcp before drafting.

## Reply

Never post without explicit approval: prepare a draft. xuxife's style is Chinese
(or the asker's language) with a short table of resource / problem / action and
inline `**[title](url)**` links. Do not stress "not our problem"; help triage.

## Quirks

Graph throttles bursts with 429: serialize and wait 60 s. A
`403 Scope 'McpServers.Teams.All'` means the cached client in
`~/.local/agency/amcp_header_auth.json` is wrong; set `.teams.client_id` to
`aebc6443-996d-45c2-90f0-388ff96faa56`. Large list outputs spill to a file; use
`top` and `select`.
