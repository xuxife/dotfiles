#!/usr/bin/env bash
# Connect MSFT-AzVPN without RDP.
#
# The Azure VPN Client is GTK/Flutter GUI-only (no CLI), so the usual runbook
# says "RDP in and click Connect". But RDP is only needed for the *X display* -
# a headless Xvfb plus xdotool clicks works just as well, and the client's MSAL
# token cache lives in gnome-keyring, so no interactive Entra login is needed
# as long as that refresh token is still valid.
#
# Requires: xvfb, xdotool, imagemagick, xfwm4 (all installed 2026-08-25).
#
# Two modes:
#   (default)          start Xvfb + xfwm4 + client itself, then connect.
#   AZVPN_NO_SPAWN=1   assume something else already runs them and only do the
#                      connect clicks. Used by azvpn-connect.service, so that
#                      systemd owns the long-running processes and can apply
#                      Restart=always to them instead of leaving orphans in a
#                      oneshot unit's cgroup.
#
# Exit codes: 0 = connected   2 = client/UI failed   3 = timeout waiting for gate
set -uo pipefail

DISP="${AZVPN_DISPLAY:-:99}"
PROFILE="${AZVPN_PROFILE:-MSFT-AzVPN-Manual}"
CLIENT=/opt/microsoft/microsoft-azurevpnclient/microsoft-azurevpnclient
SHOTDIR="${AZVPN_SHOTDIR:-/tmp/azvpn-headless}"
GATE_URL=https://mcp.eng.ms/
NO_SPAWN="${AZVPN_NO_SPAWN:-0}"

export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=/run/user/$(id -u)/bus}"

say() { echo "$(date '+%H:%M:%S') $*"; }
shot() { DISPLAY="$DISP" import -window root "$SHOTDIR/$1.png" 2>/dev/null; }

mkdir -p "$SHOTDIR"

gate_open() {
  local c
  c=$(curl -s -o /dev/null -w '%{http_code}' --max-time 12 "$GATE_URL" 2>/dev/null)
  [ -n "$c" ] && [ "$c" != "403" ] && [ "$c" != "000" ]
}

if ip -br addr 2>/dev/null | grep -q AzVPN; then
  say "already connected: $(ip -br addr | grep AzVPN | awk '{print $1, $3}')"
  "$(dirname "$0")/fix-routes.sh"
  exit 0
fi

# 1. headless X server
if ! DISPLAY="$DISP" xdpyinfo >/dev/null 2>&1; then
  if [ "$NO_SPAWN" = 1 ]; then
    say "FATAL: no display $DISP (azvpn-xvfb.service should provide it)"; exit 2
  fi
  say "starting Xvfb on $DISP"
  setsid Xvfb "$DISP" -screen 0 1280x900x24 -nolisten tcp >/tmp/xvfb.log 2>&1 </dev/null &
  for _ in $(seq 10); do sleep 1; DISPLAY="$DISP" xdpyinfo >/dev/null 2>&1 && break; done
fi
DISPLAY="$DISP" xdpyinfo >/dev/null 2>&1 || { say "FATAL: no display $DISP"; exit 2; }

# 2. a window manager, so the GTK toplevel gets mapped and sized
if [ "$NO_SPAWN" != 1 ] && ! DISPLAY="$DISP" xdotool search --class Xfwm4 >/dev/null 2>&1; then
  say "starting xfwm4"
  DISPLAY="$DISP" setsid xfwm4 --replace >/tmp/xfwm4.log 2>&1 </dev/null &
  sleep 4
fi

# 3. the client itself. Software GL: Xvfb has no hardware GLX and Flutter
#    renders through OpenGL, otherwise the window stays black.
if [ "$NO_SPAWN" != 1 ] && ! pgrep -f "$CLIENT" >/dev/null 2>&1; then
  say "starting Azure VPN Client on $DISP"
  DISPLAY="$DISP" LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe GDK_BACKEND=x11 \
    setsid "$CLIENT" >/tmp/azvpn-client.log 2>&1 </dev/null &
fi

# 4. wait for the real toplevel ("Azure VPN Client"); the 10x10 window that
#    shares the binary name is a hidden GtkApplication window, not the UI.
win=""
for _ in $(seq 30); do
  sleep 2
  win=$(DISPLAY="$DISP" xdotool search --name '^Azure VPN Client$' 2>/dev/null | head -1)
  [ -n "$win" ] && break
done
[ -n "$win" ] || { say "FATAL: UI window never appeared"; exit 2; }

DISPLAY="$DISP" xdotool windowactivate "$win" 2>/dev/null

# Flutter paints nothing until it gets a resize event on a fresh Xvfb, and
# clicks dispatched before the first frame are silently dropped. A blank
# 1280x900 screenshot compresses to ~5 KB; the painted UI is >20 KB, so use
# the screenshot size as the "is it actually drawn yet" signal.
painted=0
for _ in $(seq 12); do
  DISPLAY="$DISP" xdotool windowsize "$win" 1200 700; sleep 2
  DISPLAY="$DISP" xdotool windowsize "$win" 1280 720; sleep 4
  shot 1-idle
  if [ "$(stat -c %s "$SHOTDIR/1-idle.png" 2>/dev/null || echo 0)" -gt 20000 ]; then
    painted=1; break
  fi
  say "waiting for first frame..."
done
[ "$painted" = 1 ] || { say "FATAL: UI never painted"; exit 2; }

# Absolute content origin (xwininfo accounts for the WM frame; xdotool's
# Position can be read before xfwm4 finishes reparenting and be wrong).
read -r wx wy < <(DISPLAY="$DISP" xwininfo -id "$win" \
  | awk '/Absolute upper-left X/{x=$4} /Absolute upper-left Y/{y=$4} END{print x, y}')
say "UI painted; content origin +$wx+$wy"

# 5. select profile -> open its "..." menu -> Connect.
#    Offsets are relative to the content origin, first profile row.
click() { DISPLAY="$DISP" xdotool mousemove $((wx + $1)) $((wy + $2)) click 1; sleep "${3:-4}"; }
attempt_connect() {
  say "selecting profile $PROFILE"
  click 105 87 5;  shot 2-selected
  say "opening context menu"
  click 363 87 4;  shot 3-menu
  say "clicking Connect"
  click 361 128 8; shot 4-connecting
}

# 6. click, then wait for the tunnel; retry the click sequence a couple of
#    times in case a frame was still settling. The route fix must run as soon
#    as the tunnel exists, NOT after the gate opens: the profile is missing
#    routes for some Front Door prefixes, so without it mcp.eng.ms can stay
#    403 forever even though the tunnel is healthy.
for attempt in 1 2 3; do
  say "connect attempt $attempt/3"
  attempt_connect
  for i in $(seq 24); do
    if ip -br addr 2>/dev/null | grep -q AzVPN; then
      say "tunnel up: $(ip -br addr | grep AzVPN | awk '{print $1, $3}')"
      "$(dirname "$0")/fix-routes.sh"
      for _ in $(seq 6); do
        gate_open && { shot 5-connected; say "network gate lifted - done"; exit 0; }
        sleep 5
        "$(dirname "$0")/fix-routes.sh" >/dev/null 2>&1
      done
      shot 8-gate-stuck
      say "WARN: tunnel is up but $GATE_URL still 403 - Front Door IP may have"
      say "      rotated into a prefix the profile does not route. Re-run fix-routes.sh."
      exit 3
    fi
    sleep 5
    [ $((i % 6)) -eq 0 ] && say "waiting for tunnel (${i}0s)"
  done
done

shot 9-timeout
say "TIMEOUT: the Connect click never produced a tunnel. Screenshots in $SHOTDIR"
say "If the UI shows a sign-in prompt, the cached MSAL refresh token expired -"
say "\$HOME/.local/bin/xdg-open will bounce the Entra login to the Mac browser."
exit 3
