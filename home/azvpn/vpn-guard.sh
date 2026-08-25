#!/usr/bin/env bash
# AzVPN first-connect guard + verifier.
#
# Watches two things while you connect the Azure VPN Client in the RDP session:
#   1. RESCUE  - if the Tailscale path to the Mac breaks (AzVPN stealing
#                100.64.0.0/10), tear the VPN down so you don't get locked out.
#   2. VERIFY  - if mcp.eng.ms stops returning 403, the network gate lifted.
#
# Exit codes: 0 = gate lifted (success)   2 = rescue fired   3 = timeout
set -uo pipefail

MAC_TS_IP="${MAC_TS_IP:-100.81.237.36}"
VERDICT=/tmp/azvpn-verdict.txt
PROGRESS=/tmp/azvpn-guard.log
INTERVAL=10
MAX_POLLS="${MAX_POLLS:-150}"    # default 150 * 10s = 25 min
BREAK_LIMIT=3          # 3 consecutive failures (~30s) before rescuing

say() { echo "$(date '+%H:%M:%S') $*" | tee -a "$PROGRESS"; }

tailscale_path_ok() {
  ip route get "$MAC_TS_IP" 2>/dev/null | grep -q 'dev tailscale0' || return 1
  [ "$(tailscale status --json 2>/dev/null | jq -r '.BackendState // empty')" = "Running" ]
}

teardown_vpn() {
  local pids p
  pids=$(ps -eo pid,args --no-headers 2>/dev/null \
         | grep -E '(microsoft-azurevpnclient|openvpn)' \
         | grep -v grep | awk '{print $1}')
  for p in $pids; do
    say "rescue: killing pid $p"
    sudo -n kill "$p" 2>/dev/null || kill "$p" 2>/dev/null
  done
  sleep 3
  for p in $pids; do
    sudo -n kill -9 "$p" 2>/dev/null || true
  done
}

: > "$PROGRESS"
say "guard started (mac=$MAC_TS_IP, timeout=$((MAX_POLLS*INTERVAL))s)"
breaks=0

for ((i=1; i<=MAX_POLLS; i++)); do
  if tailscale_path_ok; then
    breaks=0
  else
    breaks=$((breaks+1))
    say "WARN tailscale path degraded ($breaks/$BREAK_LIMIT)"
    if [ "$breaks" -ge "$BREAK_LIMIT" ]; then
      teardown_vpn
      sleep 5
      if tailscale_path_ok; then
        say "rescue OK - tailscale path restored"
      else
        say "rescue ran but path still degraded - check console"
      fi
      { echo "RESULT: RESCUE"
        echo "Tailscale path to $MAC_TS_IP broke after VPN connect; VPN torn down."
        echo "Reconnect RDP and inspect: ip rule show / ip route get $MAC_TS_IP"
      } > "$VERDICT"
      exit 2
    fi
  fi

  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 12 https://mcp.eng.ms/ 2>/dev/null)
  if [ -n "$code" ] && [ "$code" != "403" ] && [ "$code" != "000" ]; then
    say "gate lifted: mcp.eng.ms -> $code"
    { echo "RESULT: SUCCESS"
      echo "mcp.eng.ms returned HTTP $code (was 403) - VPN network gate lifted."
      echo "tunnel ifaces: $(ip -br addr 2>/dev/null | grep -Ev 'lo|eth0|enP|tailscale0' | awk '{print $1}' | tr '\n' ' ')"
    } > "$VERDICT"
    exit 0
  fi
  [ $((i % 6)) -eq 0 ] && say "poll $i/$MAX_POLLS (${SECONDS}s elapsed): mcp.eng.ms=$code, tailscale ok"
  sleep "$INTERVAL"
done

{ echo "RESULT: TIMEOUT"
  echo "mcp.eng.ms still 403 after ${SECONDS}s - VPN not connected yet."
} > "$VERDICT"
exit 3
