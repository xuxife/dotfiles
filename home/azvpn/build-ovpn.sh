#!/usr/bin/env bash
# Build an OpenVPN CLI config from the Azure VPN Client (AzVpnProfile) XML.
#
# Everything the GUI client does is reproducible on the CLI:
#   * wire protocol is plain OpenVPN over TCP/443   (proven from AzureVPNClient.log)
#   * <serversecret> (256 bytes) is the OpenVPN static key for tls-crypt/tls-auth
#   * <servervalidation><Cert><hash> is the DigiCert Global Root G2 SHA1 thumbprint
#   * auth = Entra access token for <audience>, passed as the OpenVPN password
#
# Usage: build-ovpn.sh [profile.xml] [outdir]
set -euo pipefail

PROFILE="${1:-$HOME/azvpn/MSFT-AzVPN-Manual-Linux.xml}"
OUT="${2:-$HOME/azvpn/cli}"
CA_CERT=/usr/share/ca-certificates/mozilla/DigiCert_Global_Root_G2.crt
VPN_CLIENT_ID=c632b3df-fb67-4d84-bdcf-b95ad541b5c8

mkdir -p "$OUT"; chmod 700 "$OUT"

read -r FQDN AUDIENCE TENANT_ID SECRET <<<"$(python3 - "$PROFILE" <<'PY'
import sys, xml.etree.ElementTree as ET
r = ET.parse(sys.argv[1]).getroot()
tag = lambda e: e.tag.split('}')[-1].lower()
v = {}
for el in r.iter():
    t, txt = tag(el), (el.text or '').strip()
    if t in ('fqdn', 'audience', 'tenant', 'serversecret') and txt and t not in v:
        v[t] = txt
tenant = v.get('tenant', '').rstrip('/').split('/')[-1]
print(v['fqdn'], v['audience'], tenant, v['serversecret'])
PY
)"

# 256-byte secret -> OpenVPN "Static key V1" (16 lines x 32 hex chars)
python3 - "$SECRET" "$OUT/tls.key" <<'PY'
import sys
secret, out = sys.argv[1], sys.argv[2]
assert len(secret) == 512, f"expected 512 hex chars, got {len(secret)}"
lines = [secret[i:i+32] for i in range(0, 512, 32)]
with open(out, 'w') as f:
    f.write("-----BEGIN OpenVPN Static key V1-----\n")
    f.write("\n".join(lines) + "\n")
    f.write("-----END OpenVPN Static key V1-----\n")
PY
chmod 600 "$OUT/tls.key"

gen_conf() {                      # $1 = tls-crypt | tls-auth
  local mode="$1" conf="$OUT/azvpn-$1.ovpn"
  {
    echo "client"
    echo "dev tun"
    echo "proto tcp-client"
    echo "remote $FQDN 443"
    echo "nobind"
    echo "persist-key"
    echo "persist-tun"
    echo "remote-cert-tls server"
    echo "verify-x509-name $FQDN name"
    echo "cipher AES-256-GCM"
    echo "auth SHA256"
    echo "tls-version-min 1.2"
    echo "resolv-retry infinite"
    echo "auth-user-pass $OUT/auth.txt"
    echo "auth-retry none"
    echo "ca $CA_CERT"
    if [ "$mode" = tls-auth ]; then echo "key-direction 1"; fi
    echo "<$mode>"; cat "$OUT/tls.key"; echo "</$mode>"
  } > "$conf"
  chmod 600 "$conf"
  echo "$conf"
}

TOKEN=$(azureauth aad --resource "$AUDIENCE" --client "$VPN_CLIENT_ID" \
          --tenant "$TENANT_ID" --domain microsoft.com --output token 2>/dev/null | tail -1)
[ -n "$TOKEN" ] || { echo "ERROR: could not acquire Entra token" >&2; exit 1; }
printf '%s\n%s\n' "$USER@microsoft.com" "$TOKEN" > "$OUT/auth.txt"
chmod 600 "$OUT/auth.txt"
unset TOKEN

gen_conf tls-crypt >/dev/null
gen_conf tls-auth  >/dev/null

echo "gateway : $FQDN"
echo "audience: $AUDIENCE"
echo "outdir  : $OUT  (configs: azvpn-tls-crypt.ovpn, azvpn-tls-auth.ovpn)"
