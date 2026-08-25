#!/usr/bin/env bash
# Re-apply routes the MSFT-AzVPN-Manual profile forgets.
#
# The profile's 414 include-routes miss some Microsoft Front Door prefixes, so a
# few gated hosts keep egressing via eth0 and stay behind the "VPN REQUIRED"
# gate even while the tunnel is up. mcp.eng.ms (150.171.110.0/24) is one:
# eng.ms itself (13.107.246.0/24) IS covered, mcp.eng.ms is not.
#
# Run this after each (re)connect. Safe to run repeatedly.
set -uo pipefail

IFACE=$(ip -br link show 2>/dev/null | awk '/^MSFT-AzVPN/ {sub(/:$/,"",$1); print $1; exit}')
if [ -z "${IFACE:-}" ]; then
  echo "AzVPN tunnel is not up - connect the Azure VPN Client first." >&2
  exit 1
fi
GW=$(ip -4 -br addr show dev "$IFACE" 2>/dev/null | awk '{print $3}' | cut -d/ -f1)
[ -n "$GW" ] || { echo "could not determine tunnel address on $IFACE" >&2; exit 1; }

MISSING_ROUTES=(
  # mcp.eng.ms (EngineeringHub MCP) rotates across this Front Door range —
  # 150.171.109.x and 150.171.110.x both observed, so a /24 is not enough.
  # This /21 (150.171.104.0-150.171.111.255) covers them and overlaps NONE of
  # the profile's deliberate 150.171.x excludes (15/18/19/20.0/24, 32/40.0/22).
  150.171.104.0/21
)

echo "tunnel: $IFACE  ($GW)"
for net in "${MISSING_ROUTES[@]}"; do
  if ip route show "$net" dev "$IFACE" 2>/dev/null | grep -q .; then
    echo "  = $net already routed via tunnel"
  elif sudo ip route replace "$net" via "$GW" dev "$IFACE" metric 119 2>/dev/null; then
    echo "  + $net -> tunnel"
  else
    echo "  ! $net FAILED" >&2
  fi
done

echo "verify:"
for h in eng.ms mcp.eng.ms eagleeye.trafficmanager.net; do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 12 "https://$h/" 2>/dev/null)
  case "$code" in
    403) verdict="STILL GATED" ;;
    000) verdict="unreachable" ;;
    *)   verdict="ok" ;;
  esac
  printf '  %-32s %s (%s)\n' "$h" "$code" "$verdict"
done
