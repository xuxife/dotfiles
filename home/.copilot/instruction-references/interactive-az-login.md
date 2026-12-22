---
keywords: [az login, azure cli login, entra login, device code, azureauth]
last_verified: 2026-09-29
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 180
---

# Reference: use interactive az login (NOT device code)

On this headless devbox, **always use the normal interactive `az login` browser
flow. Do NOT use `--use-device-code`.**

I have `~/.local/bin/xdg-open` installed, which reverse-tunnels the OAuth
`localhost` callback port back to this devbox over `iroh-ssh` (runs `open` on my
laptop). That means the standard interactive login callback works end-to-end
from here, so device-code flow is unnecessary.

```sh
# DO THIS — interactive; xdg-open bridges the browser + localhost callback:
az login
az login --tenant <tenant-id>

# NOT this:
# az login --use-device-code
```

- Applies to any Entra/OAuth login that opens a browser (az cli, gh, azureauth,
  git credential manager, etc.) — interactive flow is fine because xdg-open
  handles the callback tunnel.
- The browser/MFA step itself is interactive and must be completed by me. The
  agent may kick off the `az login` command and surface progress, but I finish
  the auth on my laptop.
