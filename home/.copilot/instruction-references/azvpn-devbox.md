---
keywords: [azvpn, msft-azvpn, vpn, 403 vpn gate, network gated, corpnet]
last_verified: 2026-09-15
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 90
---

# Reference: MSFT-AzVPN on the Linux CDE devbox

This devbox (`devbox-hp`) is a **CDE / TDC managed Linux VM** — RG
`WSEnvironments-Linux-CNC-Prod`, tags `TDCGroupId`/`TDCProgramId`. Its egress
(`4.206.130.2`, Azure CanadaCentral) is **not** an allowed corpnet network, so
anything behind the Microsoft "VPN REQUIRED" network gate is blocked by default.

**It CAN connect MSFT-AzVPN, and it now stays connected on its own** — systemd
user units bring the tunnel up at boot and reconnect it if it drops, with no
RDP and no login. Full runbook lives at `~/azvpn/INSTRUCTIONS.md` — read it
before touching any of this.

## When the VPN is actually needed

Most work does **not** need it — ADO, Kusto, ARM, `az`, GitHub, the AKS E2E flow
all work over plain egress. It is required only for network-gated hosts:

| Target | No VPN | With VPN |
|---|---|---|
| `amcp enghub` / `eng.ms` | 403 | works (7 tools) |
| `amcp eagleai` / EagleEye | unreachable / 403 | works |
| `change-ledger`, `security-context` | 403 | expected to work |
| non-prod Azure private IPs, high-risk ports (Simply Secure v2) | blocked by NSG | allowed |

**Diagnostic rule — don't confuse these two:**

| Symptom | Meaning |
|---|---|
| `403` + HTML body, **no** `WWW-Authenticate` | network gate → needs VPN |
| `401` → challenge → token → later `403`/`200` | auth/authorization path → retry or check perms |

Corollary: `m365-copilot` and `sharepoint` 403s are **not** VPN problems. They
go through `agent365.svc.cloud.microsoft`, answer 401-then-challenge, and are
usually a cold-start token race — **just retry serially** and they return 1 and
36 tools respectively.

## Checking / connecting

Health check over SSH (no GUI needed):

```sh
ip -br addr | grep MSFT-AzVPN && \
curl -s -o /dev/null -w '%{http_code}\n' https://mcp.eng.ms/   # 405 = healthy
```

**Connecting is automatic — RDP is no longer required.** systemd user units keep
the tunnel up across reboots and reconnect it if it drops (`Linger=yes` means
they start at boot with no login):

| Unit | Role |
|---|---|
| `azvpn-xvfb.service` | headless X display `:99` |
| `azvpn-wm.service` | `xfwm4` (no WM ⇒ the client window stays 10x10 and never maps) |
| `azvpn-client.service` | the Azure VPN Client itself |
| `azvpn-connect.service` | clicks **Connect** via `xdotool`, then runs `fix-routes.sh` |
| `azvpn-connect.timer` | `OnBootSec=1min`, then every 5 min (self-heal + route refresh) |

```sh
systemctl --user list-units 'azvpn-*'
journalctl --user -u azvpn-connect.service -n 40
~/azvpn/connect-headless.sh          # manual equivalent, idempotent, ~65-80 s
```

The trick is that the GUI-only client never needed a *remote* desktop — it only
needed **an X display**. `~/azvpn/connect-headless.sh` supplies a throwaway
local one (Xvfb) and drives the three clicks with `xdotool`. **No Entra login
is required**: the client replays its cached MSAL refresh token out of
gnome-keyring, which is unlocked headlessly by `keyring-unlock.service`.

Measured: ~65 s cold start; after `kill`-ing the client, systemd restarted it
and the timer restored the tunnel in 220 s with zero intervention.

Only fall back to RDP (`100.78.12.125`, Xfce) if the cached token has expired
and the UI is asking to sign in, or you need to edit profile settings. See
`~/azvpn/INSTRUCTIONS.md` §1a-§1c.

## Things that will bite you

- **Split tunnel.** No `0.0.0.0/0`; only ~414 Microsoft/Azure prefixes are
  tunneled. Normal internet and **Tailscale keep working** (Tailscale wins via
  policy routing `ip rule 5270 → table 52`, ahead of the main table). Verified
  even though the tunnel address itself sits inside Tailscale's `100.64.0.0/10`.
- **Front Door IPs rotate.** If `enghub` starts 403-ing *while the tunnel is up*,
  do **not** assume the VPN dropped — it is a missing route
  (`mcp.eng.ms` has been seen on both `150.171.109.x` and `150.171.110.x`).
  The 5-minute timer now re-applies `~/azvpn/fix-routes.sh` on its own, so this
  should self-correct; run it by hand if you are impatient.
- **RDP no longer matters to the VPN.** The client is a child of
  `azvpn-client.service` in the user manager, not of an Xfce session, so
  disconnecting or never opening RDP changes nothing. The old
  `/etc/xrdp/sesman.ini` settings (`KillDisconnected=false`,
  `DisconnectedTimeLimit=0`) are still correct but are now only relevant for
  hand-run GUI sessions.
- **No CLI, and building one is a dead end.** The wire protocol *is* OpenVPN
  (tls-auth, Entra token as password), and `~/azvpn/build-ovpn.sh` reconstructs a
  valid `.ovpn`, but stock `openvpn` can't carry the ~2.2 KB token
  (`TLS_CHANNEL_BUF_SIZE` 2048). A patched build at
  `/usr/local/sbin/openvpn-bigbuf` lifts that limit and matches the client's
  peer-info/options/empty-username, yet the gateway still resets **during the TLS
  handshake, before key-method-2 is ever sent** — it appears to require the
  Microsoft client's own TLS stack. Don't re-litigate this. Note this is about
  reimplementing the *protocol*; it is **not** a reason to use RDP, since the
  headless path above drives the real client.

## Host fixes already applied (re-apply if the box is rebuilt)

- `/etc/polkit-1/rules.d/49-microsoft-azurevpnclient.rules` — the vendor package
  ships its DNS allow-rule as a `.pkla` (**polkitd ≥ 121 dropped pkla**) and its
  `.rules` misuses `polkit.addAdminRule()`, so on Ubuntu 24.04 the client blocks
  on a polkit prompt and dies with `Couldn't set DNS server/domains`.
  It keys off `subject.isInGroup("sudo")`, **not** `subject.active` — which is
  precisely why the headless, session-less path can program DNS at all. Don't
  "tighten" it to `subject.active`.
- **`loginctl enable-linger xingfeixu`** — without it the user manager (and so
  every `azvpn-*` unit) would not start until someone logs in.
- Packages for the headless path: `xvfb xdotool imagemagick x11-apps` (+ `xfwm4`
  from the existing Xfce install).
- **xfce4-screensaver disabled** (`~/.config/autostart`, xfconf, `xset s off`).
  Its lock screen kills the xrdp connection ~5 s after activating, and every
  reconnect then fails at the TLS handshake.
- `/etc/X11/Xwrapper.config` → `allowed_users=anybody`, and the local account
  needs a password (`passwd -S` shows `P`) for xrdp PAM auth.
