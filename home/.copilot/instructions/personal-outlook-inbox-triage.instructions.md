# Personal instructions: Outlook inbox triage output

When helping me triage Outlook mail:

- Default to **Inbox only** unless I explicitly ask for other folders.
- For "yesterday to today" style requests, focus on emails worth attention
  (action required, direct asks, approvals pending/rejected, active incidents).
- Always provide a way for me to locate the original email:
  - If a link is available, output as a Markdown clickable subject:
    `[<subject>](<link>)`
  - If no link is available, provide the exact subject text.
- Preferred link style is OWA read-message link format:
  `https://outlook.office365.com/owa/?ItemID=<ITEM_ID>&viewmodel=ReadMessageItem`
- If provided by source tools, include `exvsurl=1` in the link:
  `https://outlook.office365.com/owa/?ItemID=<ITEM_ID>&exvsurl=1&viewmodel=ReadMessageItem`
- Do not use vague references like "style used in this chat"; always state link
  format explicitly so instructions work across sessions.
