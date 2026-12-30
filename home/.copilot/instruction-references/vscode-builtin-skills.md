---
title: VS Code Agents built-in skills vendored for the devbox Agent Host (choose, upgrade, retire)
keywords: [vscode builtin skills, built-in skill, builtin skill, vendored skill, vscode-ui, html-preview, agent host skills, ios agent app, phone session, phone-only session, skill shadowing, skill precedence, activeClientSet, upgrade built-in skills, retire skill, 内置 skill, 手机 session]
last_verified: 2026-12-30
sources: [VS Code 1.151.1 (5333c1dd) out/vs/platform/agentHost/node/agentHostMain.js, Copilot SDK types.d.ts plugin precedence, Mac skill-collision experiment in session e81cea36-85cc-41c6-a715-1278686b57e1 2026-12-30, xuxife/vscode-agent-ios v0.48.0 vscode-ui renderer]
freshness_days: 60
---

# VS Code Agents built-in skills on the devbox Agent Host

## Why these copies exist

The skills bundled with the VS Code Agents window (`vscode-ui`, `html-preview`,
`commit`, ...) live only in the desktop app
(`out/vs/sessions/skills/<name>/SKILL.md`); the VS Code Server on the devbox does
not ship them. VS Code puts them in a "VS Code Synced Data" plugin and publishes
it per session with AHP `session/activeClientSet`. A session therefore gets them
only while a VS Code desktop window is its active client; the Host drops a
client's customizations about 30 s after it disconnects. The iOS Agent app
(xuxife/vscode-agent-ios) sends no `activeClientSet`, so sessions driven only
from the phone used to see none of them.

So a curated set is vendored into `home/.agents/skills/<name>` and linked one by
one by `home/.config/scripts/link.sh`, like every personal skill.

| Skill | Why it is useful from both VS Code and the phone |
| --- | --- |
| `vscode-ui` | The iOS app renders `vscode-ui` fences natively since v0.48.0 |
| `html-preview` | The iOS app renders `html-preview` fences (static, script-free) since v0.37.0 |
| `commit`, `create-pr`, `create-draft-pr`, `update-pr`, `sync`, `sync-upstream` | Plain `git`/`gh` workflows with no VS Code client tool |
| `update-skills` | "learn!" — edits repository skills and instructions |

Deliberately not vendored: `merge` (relies on the main-worktree context block
that only the Agents window provides), `code-review` and `act-on-feedback`
(`listComments`/`addComment`), `automate` (`configureAutomation`),
`dev-container-handoff`, `generate-chat-background`, `generate-run-commands`,
`present-work`, and extension-provided skills such as `create-canvas` and
`record-video` — they all need VS Code client tools or UI.

## Precedence: why VS Code still gets its own, newer copy

Only one skill per name survives discovery. Verified with the Copilot runtime
that VS Code 1.151.1 bundles: project skills > session plugins (the VS Code
synced plugin) > `~/.copilot/skills` > `~/.agents/skills`. A session with a VS
Code window attached therefore uses VS Code's own copy, and these vendored copies
only take effect when no VS Code client is attached (phone-only sessions, new
sessions created from the iOS app). Nothing has to be pushed to VS Code.

Accepted side effect (2026-12-30): terminal `copilot` CLI sessions on the devbox
also discover these skills. A terminal cannot render `vscode-ui`/`html-preview`
fences; the skills are only loaded on demand, so this was accepted rather than
diverging from the upstream text.

## File format

Each `SKILL.md` is the upstream file byte for byte, plus five frontmatter lines
after `description`:

```yaml
upstream: microsoft/vscode src/vs/sessions/skills/<name>/SKILL.md
upstream_version: 1.151.1 (5333c1dd678257d8b3d71cbd683e0923ad2d3d0d)
upstream_sha256: <sha256 of the upstream file>
last_verified: <date>
freshness_days: 60
```

The upstream text is MIT licensed; keep its header comment and
`home/.agents/skills/LICENSE-vscode-builtin-skills.txt`.

## Upgrade check

Run it when `amcp find --stale` lists one of these skills, or after VS Code
updates. Any VS Code window that has opened an Agents session on this devbox
leaves its newest synced copy under `~/.vscode-server/data/agentPlugins`:

```bash
cd ~/.dotfiles/home/.agents/skills
for f in */SKILL.md; do
  n=${f%%/*}; pin=$(sed -n 's/^upstream_sha256: //p' "$f"); [ -n "$pin" ] || continue
  cur=$(ls -t ~/.vscode-server/data/agentPlugins/vscode-synced-customization-*/*/skills/"$n"/SKILL.md 2>/dev/null | head -1)
  if [ -z "$cur" ]; then echo "$n: no synced copy"
  elif [ "$(sha256sum < "$cur" | cut -d' ' -f1)" = "$pin" ]; then echo "$n: current"
  else echo "$n: CHANGED $cur"; fi
done
```

`no synced copy` means VS Code has not opened an Agents session here since its
update, or the skill was removed or renamed upstream; confirm on the Mac
(`/Applications/Visual Studio Code.app/Contents/Resources/app/out/vs/sessions/skills/`)
or in microsoft/vscode at the release commit. A synced copy can also be a
VS Code user override of the built-in skill; compare with upstream before
adopting it.

If every pinned skill is `current`, only bump `last_verified`.

## Upgrade procedure

1. Diff: `diff <(sed '/^upstream\|^last_verified\|^freshness_days/d' <name>/SKILL.md) "$cur"`.
2. For `vscode-ui` and `html-preview`, check the iOS renderer first. A new
   component, attribute or limit must be supported by the iOS app
   (xuxife/vscode-agent-ios `PoC/Core`, vscode-ui parser and `HTMLPreview.swift`)
   and released to the phone before the Host copy teaches it; otherwise the phone
   shows the fence as source. Until then keep the old pin.
3. Replace the body with the new upstream file, keep the five frontmatter lines
   and update `upstream_version`, `upstream_sha256` and `last_verified`.
4. Commit in dotfiles. New sessions pick the change up; no Host restart needed.

## Retire

Remove a skill (its directory, its `link.sh` entry and the dangling
`~/.agents/skills/<name>` link) when any of these holds:

- the iOS app publishes its own customizations through `activeClientSet`;
- the VS Code Server / Agent Host ships these skills Host-side (look for
  `out/vs/sessions/skills` or Host built-in skills in the server under
  `~/.vscode/cli/servers/*/server`);
- upstream removes or renames the skill, or it starts depending on VS Code
  client tools.

To add another built-in skill, it must work without VS Code client tools and
its output must render on the iOS app; vendor it with the same five lines.
