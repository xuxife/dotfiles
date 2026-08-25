# AzVPN on this Linux CDE devbox — runbook

How to get on **MSFT-AzVPN-Manual** from `devbox-hp`, and why every step is
needed. Everything here was established by testing on this machine, not copied
from a doc.

---

## 0. Why you need it at all

This box is a **CDE / TDC managed Linux VM** (RG `WSEnvironments-Linux-CNC-Prod`,
tags `TDCGroupId`/`TDCProgramId`). Its egress (`4.206.130.2`, Azure CanadaCentral)
is **not** an allowed corpnet network.

Most work does *not* need the VPN — ADO, Kusto, ARM, `az`, the AKS E2E flow all
work fine over plain egress. You need it for hosts behind the
**"VPN REQUIRED"** network gate:

| Host | Without VPN | With VPN |
|---|---|---|
| `eng.ms` | 403 | 302 |
| `mcp.eng.ms` (`amcp enghub`) | 403 | 405 → tools work |
| `eagleeye.trafficmanager.net` (EagleAI) | 403 | 200 |

Identify this gate by its signature: **HTTP 403 with an HTML body and no
`WWW-Authenticate` header**. A 401-then-challenge is an *auth* problem instead —
don't reach for the VPN for that.

> The official page (`aka.ms/DocVPN`) says "a cloud Dev Box" is auto-allowed, but
> that means **Microsoft Dev Box (Windows 365)**. CDE / Wave Managed Linux VM /
> TDC are not named, and this box's egress is demonstrably not allow-listed.
> It also states **GSA is not supported on Linux** — Azure VPN is the only path.

---

## 1. Connect (the happy path)

**Nothing to do — systemd keeps it connected.** The VPN comes up at boot and
reconnects itself if it drops; see §1a for the units. To check:

```sh
systemctl --user list-units 'azvpn-*'
ip -br addr | grep AzVPN
```

To connect by hand (or if you disabled the units):

```sh
~/azvpn/connect-headless.sh
```

Cold start (nothing running) takes ~65-80 s and is idempotent: if the tunnel is
already up it only re-applies the route fix and exits 0. See §1b for how the
headless mechanism works and when it can't help. RDP (§1c) is the fallback.

## 1a. The systemd user units

`Linger=yes` is set for this account, so the user manager — and therefore all of
this — starts at boot with **no login and no RDP session**.

| Unit | Type | Role |
| --- | --- | --- |
| `azvpn-xvfb.service` | simple, `Restart=always` | the headless X display `:99` |
| `azvpn-wm.service` | simple, `Restart=always` | `xfwm4`; without a WM the client's window stays 10x10 and never maps |
| `azvpn-client.service` | simple, `Restart=always` | the Azure VPN Client itself |
| `azvpn-connect.service` | oneshot | waits for the first frame, clicks **Connect**, then runs `fix-routes.sh` |
| `azvpn-connect.timer` | timer | `OnBootSec=1min`, then every 5 min |

Why it is split into four units rather than one: the long-running processes get
`Restart=always` supervision each, and they do **not** end up as orphans inside a
oneshot unit's cgroup. `azvpn-connect.service` therefore runs the script with
`AZVPN_NO_SPAWN=1`, which skips the start-everything logic and only does the
clicking. `azvpn-wm` and `azvpn-client` are `PartOf=azvpn-xvfb.service`, so
restarting the display restarts the stack above it.

**Self-healing.** Killing the client tears down the tunnel; systemd restarts the
client within seconds and the timer re-clicks Connect on its next tick, so the
worst case outage is ~5 min unattended. Re-running is cheap because the script
short-circuits when the tunnel is already up — and that same tick re-applies
`fix-routes.sh`, which is also the cure for Front Door IPs rotating into a
prefix the profile does not route.

Two ordering constraints that matter:

- `azvpn-client.service` is `After=keyring-unlock.service`. The client replays
  its cached MSAL refresh token out of gnome-keyring; if the secret service is
  not up yet it falls back to an Entra sign-in prompt that nobody is there to
  complete.
- `azvpn-connect.service` sets `PATH` explicitly. systemd's user PATH has no
  linuxbrew, and `ip` lives in `/usr/sbin` — the same trap that once made
  `repo-autopull` silently fail.

`azvpn-connect.service` declares `SuccessExitStatus=3` so a closed network gate
or an expired token is not treated as a unit failure and does not trigger a
restart loop; the reason is in the journal and the screenshots.

```sh
journalctl --user -u azvpn-connect.service -n 40    # what the last attempt did
systemctl --user disable --now azvpn-connect.timer azvpn-client azvpn-wm azvpn-xvfb   # opt out
```

## 1b. How the headless path works

The Azure VPN Client is GUI-only (see §4), but RDP was only ever needed to
supply an **X display** — nothing about it requires a *remote* desktop. So the
script builds a throwaway local one:

| Step | Why |
| --- | --- |
| `Xvfb :99` | headless X server |
| `xfwm4` | without a WM the GTK toplevel stays 10x10 and never maps |
| `LIBGL_ALWAYS_SOFTWARE=1` + llvmpipe | Xvfb has no hardware GLX; Flutter renders through OpenGL, so the window is **black** without software GL |
| wait for first frame | Flutter paints nothing until a resize event, and clicks sent before the first frame are **silently dropped** — the script polls screenshot size (blank ≈5 KB, painted >20 KB) |
| `xwininfo` for the origin | `xdotool getwindowgeometry` can be read before xfwm4 finishes reparenting and returns the wrong position |
| `xdotool` clicks | profile row → `...` menu → **Connect** (Flutter is one canvas, so there are no X11 widgets to target — blind coordinates only) |
| `fix-routes.sh` **as soon as the tunnel exists** | not after the gate opens: the profile lacks routes for some Front Door prefixes, so `mcp.eng.ms` can stay 403 indefinitely on a perfectly healthy tunnel. Ordering these the other way round deadlocks. |

**No Entra login is needed.** The client caches its MSAL tokens in
gnome-keyring (`org.freedesktop.secrets`, login collection item with
`account=microsoft-azurevpnclient.secureStorage`), the daemon runs with
`--unlock`, and the collection is unlocked without a graphical session — so
the refresh token is replayed silently. Confirmed in the UI log as
`Reading key from secure storage AzureVpnClient_AzVPNClientMsalcache_`.

Two things make this work at all, and both would break it if changed:

- The polkit rule in §5 keys off `subject.isInGroup("sudo")`, **not**
  `subject.active`. A process with no seat/session still gets the resolve1 DNS
  permissions, so there is no "Couldn't set DNS server/domains" failure.
- Tailscale's policy routing (`ip rule` 5270 → table 52) sits ahead of `main`,
  so the VPN cannot steal the link you are connected over. Verified: the tunnel
  took `100.96.x.x/21`, inside Tailscale's `100.64.0.0/10`, and
  `ip route get 100.81.237.36` still went out `tailscale0`.

**When it can't help:** if the cached refresh token has expired (or CA/MFA
forces re-auth), the UI will show a sign-in prompt instead of connecting and
the script exits 3 with screenshots in `/tmp/azvpn-headless/`. Interactive
Entra login still works headlessly though — the client shells out to
`~/.local/bin/xdg-open`, which opens the browser on the Mac and
reverse-tunnels the OAuth callback port back here.

Screenshots of every step land in `/tmp/azvpn-headless/`; view them to see
exactly what the UI was doing.

## 1c. Connect via RDP (fallback)

Use this if §1 exits 3, or if you need to change profile settings.

1. **RDP in from the Mac** — Windows App / Microsoft Remote Desktop to
   **`100.78.12.125`** (the Tailscale IP; port 3389 is not exposed publicly).
   Session: **Xfce**.

2. **Start the client from a terminal, not the menu icon:**
   ```sh
   PATH=/usr/bin:/bin /opt/microsoft/microsoft-azurevpnclient/microsoft-azurevpnclient
   ```
   The clean `PATH` matters: the client is a Flutter app that opens the **system
   browser** for Entra login via `url_launcher`. With the normal `PATH` it hits
   `~/.local/bin/xdg-open`, which reverse-tunnels the browser to the Mac.

3. **Import the profile** (only needed once; it persists in
   `~/.config/microsoft-azurevpnclient/profiles/MSFT-AzVPN-Manual`):
   ```
   ~/azvpn/MSFT-AzVPN-Manual-Linux.xml
   ```
   That file is **not in git** — it embeds a 256-byte `<serversecret>`. See §1d
   for how to re-download it.

## 1d. Where the profile XML comes from (it is deliberately not in git)

`~/azvpn/MSFT-AzVPN-Manual-Linux.xml` contains a `<serversecret>` (the OpenVPN
tls-auth key), so it must never be committed. Re-fetch it instead.

**Canonical source (verified 2026-08-25):**

```
https://aka.ms/azvpn
  -> 301 https://microsoft.sharepoint.com/:u:/r/sites/Network_Connectivity/
         Shared%20Documents/RemoteAccess/AzVPN/WinServer/MSFT-AzVPN-Manual.xml
```

Despite the `WinServer` folder name **this is the right file for Linux too.**
Verified by diffing it against the local copy: `fqdn`, `audience`, `tenant`,
`issuer`, the cert `hash`, and the `serversecret` are byte-identical. The Azure
VPN Client profile format is not OS-specific.

Layout of `.../RemoteAccess/AzVPN/` as of 2026-08-25:

| Path | Contents |
| --- | --- |
| `WinServer/` | **`MSFT-AzVPN-Manual.xml`** ← the one to download |
| `Linux/` | `AzVPN-Linux.docx` (deploy guide) + old `microsoft-azurevpnclient_3.0.0` .deb packages. **No profile XML.** |
| `AzVPN Configs/` | admin staging area, 128 files, versioned `MSFT-AzVPN-{Manual,Auto,China}-v12..v42.xml` |
| `MSFT-AzVPN-Manual-test.xml` | test profile |

**Two traps in the official docs — do not trust them blindly:**

- `AzVPN-Linux.docx` says *"Download **MSFT-AzVPN-Manual-Linux**
  (https://aka.ms/AzVPN-Temp)"*, but that shortlink actually resolves to
  `.../AzVPN-Manual-Temp/MSFT-AzVPN-TEST.xml` — a **test** profile whose name
  does not match. Use `aka.ms/azvpn`.
- There is no file literally named `MSFT-AzVPN-Manual-Linux.xml` anywhere in
  the library; our local name is a local rename.

Downloading needs an authenticated SharePoint session (plain `curl` gets a login
page). Either grab it in a browser, or via the SharePoint MCP:

```sh
# site id -> document library id -> folder id -> file id, then read it
amcp call sharepoint getSiteByPath '{"hostname":"microsoft.sharepoint.com","serverRelativePath":"/sites/Network_Connectivity"}'
amcp call sharepoint getFileOrFolderMetadataByUrl '{"fileOrFolderUrl":"https://microsoft.sharepoint.com/sites/Network_Connectivity/Shared%20Documents/RemoteAccess/AzVPN/WinServer/MSFT-AzVPN-Manual.xml"}'
amcp call sharepoint readSmallTextFile '{"documentLibraryId":"<drive-id>","fileId":"<file-id>"}'
```

Note the argument names: `hostname`+`serverRelativePath`, and
`fileOrFolderUrl` (not `url`) — the wrong name just returns an opaque
`An error occurred invoking ...` with a correlation id.

> **The upstream profile is newer than ours and would remove the need for
> `fix-routes.sh`.** The 2026-08-17 `WinServer/MSFT-AzVPN-Manual.xml` carries
> **1955 routes vs our 896**, and crucially includes **`150.171.0.0/16`**, which
> covers the `150.171.104.0/21` that `fix-routes.sh` adds by hand — and would
> also absorb Front Door IP rotation inside that /16. Re-importing it is the
> real fix; the route hack is a workaround for a stale profile.


4. **Connect**, complete Entra login.

5. **Patch the profile's route gaps:**
   ```sh
   ~/azvpn/fix-routes.sh
   ```
   Run this after *every* connect — the added routes are not persistent.

   > Re-run it if a gated host starts 403-ing again mid-session. `mcp.eng.ms`
   > **rotates across Front Door IPs** (`150.171.109.x` and `150.171.110.x` both
   > seen), so a DNS refresh can land on an address outside the routes added
   > earlier. The script covers `150.171.104.0/21`, chosen to include both while
   > overlapping none of the profile's deliberate `150.171.x` excludes.

Verify:
```sh
ip -br addr | grep MSFT-AzVPN        # tunnel + 100.96.32.x/19 address
curl -s -o /dev/null -w '%{http_code}\n' https://mcp.eng.ms/   # 405 = good
```

---

## 2. What the VPN does and does not capture

**It is a split tunnel.** The profile has **no `0.0.0.0/0`** — 414 include
prefixes (1038 routes on the interface) and 490 explicit excludes.

```
13.107.246.41 (eng.ms)      -> dev MSFT-AzVPN-Manu    tunnel
1.1.1.1       (internet)    -> via 10.201.32.1 eth0   direct
100.81.237.36 (your Mac)    -> dev tailscale0 table 52  Tailscale, unaffected
```

### Tailscale survives — and here is why

The tunnel hands out an address in **`100.96.32.0/19`**, and the profile
*includes* `100.64.0.0/10` — the same CGNAT space Tailscale uses. It still works
because Tailscale installs **policy routing**: `ip rule` priority **5270 → table
52**, which is consulted *before* the main table (32766), and table 52 holds a
`/32` host route per peer.

> Residual risk: if AzVPN ever inserted an `ip rule` with priority **< 5270** it
> would win and cut your Tailscale/RDP path. `~/azvpn/vpn-guard.sh` watches for
> exactly that and tears the VPN down if the path to the Mac breaks.

Local vnet is fine too: `10.0.0.0/8` is in the include list, but the local
`10.201.32.0/19` is more specific, so the default gateway is untouched.

---

## 3. Does disconnecting RDP kill the VPN?

**Not any more — under the systemd units (§1a) the VPN has nothing to do with
RDP at all.** The client is a child of `azvpn-client.service` in the user
manager, and `Linger=yes` keeps that alive with no session of any kind. A
reboot now brings the tunnel back on its own ~1 min after boot. The rest of
this section applies only if you ran the client by hand from an Xfce session.

If you *do* start it from RDP, the client process is a child of the Xfce
session, so:

| Action | VPN |
|---|---|
| Close / drop the RDP client (session persists) | **keeps running** |
| Log out, or the session gets reaped | dies with the session |
| Reboot / VM redeploy | gone — reconnect via GUI |

Verified: with **zero** RDP connections on port 3389, session `c13` stays
`active`, the client process keeps running, the tunnel holds its address, and
`amcp enghub` still returns its 7 tools.

`/etc/xrdp/sesman.ini` is deliberately set to `KillDisconnected=false` **and
`DisconnectedTimeLimit=0`** so a disconnected session is never auto-reaped.
Do not set `DisconnectedTimeLimit` to a non-zero value — it will silently kill
your VPN N seconds after you close the RDP window.

### When you must reconnect the GUI by hand

| Trigger | Why |
|---|---|
| Reboot / VM redeploy | no session, no client |
| You logged out of Xfce | client is a child of the session |
| Entra token finally expires and silent refresh fails | needs interactive login |
| `ip -br addr` shows no `MSFT-AzVPN-*` | tunnel dropped (gateway restart, long network outage) |

You do **not** need the GUI merely because a gated host started returning 403 —
check the tunnel first, and if it is up just re-run `~/azvpn/fix-routes.sh`
(the Front Door IP most likely rotated).

Quick health check from SSH:
```sh
ip -br addr | grep MSFT-AzVPN && \
curl -s -o /dev/null -w '%{http_code}\n' https://mcp.eng.ms/   # 405 = healthy
```

---

## 4. Why there is no CLI (and what it would take)

> **This section is about reimplementing the *protocol*, which is still a dead
> end. It is no longer the reason you need RDP** — §1b drives the real client
> headlessly on Xvfb, which gets you a scriptable one-liner without touching
> the wire protocol at all. Read on only if you care why a native CLI is
> impossible.

The wire protocol **is ordinary OpenVPN over TCP/443** — proven from
`/var/log/azurevpnclient/AzureVPNClient.log` (`OPENVPNCONNECTIONSTATE`,
`PUSH_REPLY`, `cipher AES-256-GCM`, `IV_PROTO`). Every parameter is recoverable
from the profile XML, and `~/azvpn/build-ovpn.sh` reconstructs a working
`.ovpn`:

| Piece | Value |
|---|---|
| remote | `wan.pyavow70e8r5rtijqiltqg7p6.vpn.azure.com:443` tcp |
| `<serversecret>` (256 B) | **tls-auth** key, `key-direction 1` (*not* tls-crypt) |
| `<servervalidation><Cert><hash>` | SHA1 of **DigiCert Global Root G2** (in the system CA store) |
| auth | Entra access token as the **password** |
| Entra client / scope | `c632b3df-fb67-4d84-bdcf-b95ad541b5c8` / `1282ea81-43de-494e-9ebe-fb55b6877066/.default` |

With a short dummy password, stock `openvpn` completes the whole handshake:

```
VERIFY OK: depth=3 DigiCert Global Root G2
VERIFY OK: depth=2 Microsoft TLS RSA Root G2
VERIFY OK: depth=1 Microsoft TLS G2 RSA CA OCSP 16
VERIFY EKU OK / VERIFY X509NAME OK: CN=wan.pyavow...vpn.azure.com
```

**The first blocker is token size.** `openvpn` caps the key-method-2 payload at
`TLS_CHANNEL_BUF_SIZE` (2048, `src/openvpn/common.h`); measured working limit on
the stock binary is between **1500 and 1800 bytes**, and the Entra token is
**~2232 bytes** → `TLS Error: Key Method #2 write failed`. That is why Microsoft
ships its own OpenVPN implementation (`libLinuxCore.so`) instead of calling
`/usr/sbin/openvpn`. `openvpn3` is not in the Ubuntu repos.

### The patched build (status: dead end — do not sink more time into it)

`~/azvpn/build/openvpn-2.6.19` is the Ubuntu source tree with four patches, built
and installed as **`/usr/local/sbin/openvpn-bigbuf`** (the distro
`/usr/sbin/openvpn` is untouched):

| Patch | File | Why |
|---|---|---|
| `TLS_CHANNEL_BUF_SIZE` 2048 → 8192 | `src/openvpn/common.h` | carry the ~2.2 KB Entra token |
| Azure peer-info when `AZVPN_PEER_INFO=1` | `src/openvpn/ssl.c` | gateway expects `IV_PLAT=AzLinux`, `IV_PROTO=1`, `IV_VER=3.1.0` |
| allow empty username when `AZVPN_ALLOW_EMPTY_USER=1` | `src/openvpn/misc.c` (2 guards) | the official client sends an **empty** username |
| verbatim options string via `AZVPN_OPTIONS_STRING` | `src/openvpn/ssl.c` | 2.6 cannot emit `link-mtu`/`keysize`/`auth [null-digest]` |

The size blocker is genuinely **gone** (`Key Method #2 write failed` no longer
occurs). But the connection still dies, and a `--verb 7` packet trace shows why:

```
TCPv4_CLIENT WRITE [750] ... P_CONTROL_V1     <- our TLS client finished
TCPv4_CLIENT READ  [62]  ... P_ACK_V1          <- gateway ACKs it
Connection reset
```

There is **never a `Control Channel: TLSv1.x` line** — the gateway resets while
the TLS handshake is still in flight, i.e. **before key-method-2 is ever sent**.
So the token/username/options patches address a stage the connection never
reaches; they were necessary but not sufficient, and no further tuning at that
layer can help.

The rejection is therefore in the **TLS handshake itself** — most likely the
gateway requires something in the ClientHello that identifies the Microsoft
client (the official one uses its own TLS stack in `libLinuxCore.so` and
negotiates TLSv1.3). Tried and rejected: `--compat-mode 2.4.0`, `--tun-mtu 1551`,
`--auth none` (conflicts with tls-auth), `--tls-version-min 1.3`,
`--tls-cipher DEFAULT:@SECLEVEL=0`.

**Verdict: use the GUI client (§1).** Going further would mean diffing the two
ClientHellos on the wire and likely reimplementing the client's TLS fingerprint —
far more work than the GUI costs. The tree and binary are kept only as reference.


---

## 5. Two host-level fixes that were required

Both are already applied; re-apply if the box is rebuilt.

### 5.1 polkit — the vendor package is broken on Ubuntu 24.04

Symptom: `Connection failed: Couldn't set DNS server/domains`, client times out
~43 s after Connect while a polkit dialog waits for you.

The package ships its allow-rule as a **`.pkla`**, but **polkitd ≥ 121 removed
the pkla backend** (Ubuntu 24.04 has 124), so it is silently ignored. Its
`.rules` file is *also* wrong — it uses `polkit.addAdminRule()` (which only
designates admin identities) and returns `polkit.Result.YES`, which authorizes
nothing.

Fix: `/etc/polkit-1/rules.d/49-microsoft-azurevpnclient.rules` grants the
`org.freedesktop.resolve1.*` actions to the `sudo` group via a correct
`polkit.addRule()`. Verify with:
```sh
pkcheck --action-id org.freedesktop.resolve1.set-dns-servers --process $$ && echo AUTHORIZED
```

### 5.2 xfce4-screensaver kills the RDP connection

Symptom: session works for ~10 min, then Windows App shows *"configuring remote
session"* and drops; reconnects fail at the TLS handshake.

Timeline that proved it: lock dialog at `02:53:52` → `xrdp_sec_recv failed` /
`SSL: unexpected eof` at `02:53:57` (5 s later) → subsequent `SSL_accept` failures.
A knock-on effect is an orphaned `:10` session; the reconnect then lands on a new
display and dies instantly, because **xfce4-session is a per-user singleton**
(`x-session-manager: X server already running`).

Disabled three ways: `~/.config/autostart/xfce4-screensaver.desktop`
(`Hidden=true`), xfconf `/saver/enabled` + `/lock/enabled` = false, and
`xset s off -dpms`.

Also required for xrdp on this image: `/etc/X11/Xwrapper.config` must be
`allowed_users=anybody` (default `console` gives a black screen), and the local
account needs a password (`passwd -S` must show `P`, not `L`).

---

## 6. Recovery — you cannot actually lock yourself out

SSH over Tailscale and RDP are **independent paths**. If RDP wedges, SSH in and:

```sh
loginctl list-sessions                     # find the stuck session id
loginctl terminate-session <id>            # clear an orphan
systemctl restart xrdp xrdp-sesman
```

Useful logs:

| What | Where |
|---|---|
| VPN client (detailed) | `/var/log/azurevpnclient/AzureVPNClient.log` |
| VPN client (UI-level) | `~/.config/microsoft-azurevpnclient/logs/AzureVPNClientUI.log` |
| xrdp / session manager | `/var/log/xrdp.log`, `/var/log/xrdp-sesman.log` |
| desktop startup | `~/.xsession-errors`, `~/.xorgxrdp.*.log` |

> When grepping root-owned logs, remember `sudo rg` fails silently — `rg`/`sd`
> live in linuxbrew, which is not on root's `secure_path`. Use
> `sudo "$(command -v rg)" ...`.

---

## Files in `~/azvpn/`

| File | Purpose |
|---|---|
| `connect-headless.sh` | **connect without RDP** (Xvfb + xdotool); driven by systemd, see §1a/§1b |
| `MSFT-AzVPN-Manual-Linux.xml` | the profile to import |
| `fix-routes.sh` | add the routes the profile misses; run after each connect |
| `vpn-guard.sh` | watchdog: tears the VPN down if Tailscale breaks; verifies the gate lifted |
| `build-ovpn.sh` | reconstruct an `.ovpn` + tls-auth key + token from the profile |
| `cli/` | generated OpenVPN configs (see §4) |
| `build/` | patched openvpn source tree (see §4) |

systemd user units (in `~/.config/systemd/user/`, see §1a):
`azvpn-xvfb.service`, `azvpn-wm.service`, `azvpn-client.service`,
`azvpn-connect.service`, `azvpn-connect.timer`.

Host packages the headless path depends on (installed 2026-08-25; re-install if
the box is rebuilt): `xvfb xdotool imagemagick x11-apps`, plus `xfwm4` from the
existing Xfce install. Also required: `loginctl enable-linger xingfeixu` (already
set) so the user manager starts at boot without a login.
