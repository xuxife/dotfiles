---
keywords: [mac, macbook, iroh-ssh, dev tunnel, android device, adb, ios app, xdg-open, open url on mac, oauth callback, remote login, agent host discovery]
last_verified: 2026-12-28
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 90
---

# Remote access to Xingfei's Mac

The devbox reaches the Mac through `iroh-ssh`, not Tailscale SSH. Do not guess
the local username from the devbox account, and do not try the old Tailscale
hostnames.

Use the same endpoint and proxy command as `~/.local/bin/xdg-open`:

```bash
ssh_opts=(
  -o BatchMode=yes
  -o ConnectTimeout=8
  -o ServerAliveInterval=15
  -o StrictHostKeyChecking=accept-new
  -o "ProxyCommand=/usr/local/bin/iroh-ssh proxy %h"
)

mac="${XDG_MAC_HOST:-xuxife@4cabec591f99968fd429f3fb4926e5558317510a8a4229c9e684a00eafe9f2e2}"
ssh "${ssh_opts[@]}" "$mac" '<command>'
```

The hostname is the Mac's iroh node ID. `XDG_MAC_HOSTS` may contain a
space-separated ordered list when multiple endpoints are configured;
`XDG_MAC_HOST` overrides the single default endpoint. The macOS account name is
`xuxife`.

If iroh connections to the Mac fail with `Connection timed out during banner
exchange` while relays are healthy, check whether sshd sessions have piled up.
`iroh-ssh server` on the Mac (LaunchAgent `dev.iroh-ssh.server`) does not always
close its loopback TCP connection to sshd when the remote client disappears, so
finished sessions linger. launchd caps sshd at `Instances = 42`, and once the cap
is reached new connections are rejected. The fix applied on 2026-10-01 was
`/etc/ssh/sshd_config.d/050-reap-dead-clients.conf` with
`ClientAliveInterval 30` and `ClientAliveCountMax 3`, so sshd drops dead clients
within about 90 seconds. To check the session count, run
`ps -axo pid,etime,command | grep 'sshd-session: xuxife@'` on the Mac. Without
sudo, you can still kill stale sessions you own; they are the
`sshd-session: xuxife@notty` processes. The Mac login shell is fish, so send
multi-line scripts as `ssh ... 'bash -s' < script.sh`.

For Android devices attached to the Mac over USB, run `adb` through this SSH
connection. Android platform-tools are installed with Homebrew and `adb` is at
`/opt/homebrew/bin/adb`.

Before changing a device, run:

```bash
adb devices -l
```

If the device is `unauthorized`, ask the user to unlock it and approve the
computer's USB debugging fingerprint. Do not expose the ADB server on a network
port; keep it local to the Mac and invoke it over SSH.

Corporate device policy repeatedly turns off macOS Remote Login (System
Settings → General → Sharing). When it is off, iroh-ssh also fails with
`Connection timed out during banner exchange`, so check this before chasing
sshd pile-ups: if the session count is low or the Mac is otherwise online, ask
the user to re-enable Remote Login (verified 2026-12-28).

## Opening URLs on the Mac without Remote Login

`~/.local/bin/xdg-open` first asks the Mac open bridge and only falls back to
the SSH path above when no bridge is connected (exit 3 from the queue). The Mac
LaunchAgent `dev.xuxife.mac-open-bridge` runs `~/.local/bin/mac-open-bridge`,
which keeps an outbound SSH session (`devbox-cf`, then `devbox-iroh`) running
`~/.local/bin/mac-open-queue serve` on the devbox. It only opens http(s) URLs
and, for a loopback OAuth callback port, adds a 180-second `-L` forward on the
same connection, so the browser's `localhost:<port>` reaches the devbox. Nothing
connects into the Mac and the devbox gets no Mac shell, so this keeps working
while policy has Remote Login off. Do not replace it with a user-level sshd;
that would undo the policy.

Check it with `ls ~/.local/state/mac-open/alive/` on the devbox (a file younger
than 30 seconds means a live bridge) and `~/Library/Logs/mac-open-bridge.log` on
the Mac, which logs URLs without their query strings. Sources live in
`~/.dotfiles/home/.local/bin/{xdg-open,mac-open-queue,mac-open-bridge}` and
`home/Library/LaunchAgents/dev.xuxife.mac-open-bridge.plist`; the Mac copies
were installed by hand, so copy them again after changes and run
`launchctl kickstart -k gui/$(id -u)/dev.xuxife.mac-open-bridge`. Verified
2026-12-28: `xdg-open http://localhost:38765/...` opened in the Mac browser in
about 1s and the request reached a devbox loopback server.

Agent Host discovery between the two machines uses VS Code's built-in remote
connections, not this bridge. As of 2026-12-28 both machines are discovered
through Mission Control (`chat.agentHost.remoteConnections: githubEnvironment`;
the devbox Agent Host log shows heartbeats), and the user chose to keep it even
though it mirrors session metadata to GitHub without end-to-end encryption.
Switching to Dev Tunnel only must be done from the Remote Connections menu:
editing the setting withdraws sharing immediately and only the UI starts the
tunnel, so it cannot be done over SSH alone. Devbox tunnel: `spiffy-book-ndp1ldd`;
Mac tunnel: `interesting-fog-rgrdjn6`; `devtunnel list` shows whether each has
a host connection.
