#!/usr/bin/env bash
set -euo pipefail

echo "=== before warp ==="
echo -n "ip="; curl -4 -sS --max-time 10 https://ifconfig.me || true; echo
curl -4 -sS -o /dev/null -w "diary_https:%{http_code} time:%{time_total}\n" --max-time 12 https://webbdiarium.mprt.se/ || echo "diary_https_fail:$?"
curl -4 -sS -o /dev/null -w "api:%{http_code} time:%{time_total}\n" --max-time 12 https://webbdiarium.mediemyndigheten.se:8443/api/ || echo "api_fail:$?"

echo "=== install warp ==="
. /etc/os-release
echo "os=$ID $VERSION_CODENAME"
CODENAME="${VERSION_CODENAME:-noble}"
# Cloudflare packages often lag new Ubuntu releases; fall back to noble.
if ! curl -fsI "https://pkg.cloudflareclient.com/dists/${CODENAME}/Release" >/dev/null; then
  echo "no warp repo for $CODENAME, using noble"
  CODENAME=noble
fi
curl -fsSL https://pkg.cloudflareclient.com/pubkey.gpg | sudo gpg --yes --dearmor -o /usr/share/keyrings/cloudflare-warp-archive-keyring.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/cloudflare-warp-archive-keyring.gpg] https://pkg.cloudflareclient.com/ ${CODENAME} main" | sudo tee /etc/apt/sources.list.d/cloudflare-client.list
sudo apt-get update
sudo apt-get install -y cloudflare-warp
sudo warp-cli --accept-tos registration new
sudo warp-cli --accept-tos mode warp
sudo warp-cli --accept-tos connect
for i in $(seq 1 30); do
  if curl -4 -sS --max-time 8 https://www.cloudflare.com/cdn-cgi/trace | tee /tmp/trace.txt | grep -q 'warp=on'; then
    break
  fi
  sleep 2
done
echo "=== trace ==="
cat /tmp/trace.txt || true
echo "=== after warp ==="
echo -n "ip="; curl -4 -sS --max-time 10 https://ifconfig.me || true; echo
curl -4 -sS -D - -o /tmp/diary.html --max-time 25 -A "Mozilla/5.0" https://webbdiarium.mprt.se/ | head -20 || echo "diary_https_fail:$?"
echo "diary_bytes=$(wc -c < /tmp/diary.html 2>/dev/null || echo 0)"
head -c 400 /tmp/diary.html 2>/dev/null; echo
curl -4 -skS -D - -o /tmp/api.txt --max-time 25 https://webbdiarium.mediemyndigheten.se:8443/api/ | head -20 || echo "api_fail:$?"
echo "api_bytes=$(wc -c < /tmp/api.txt 2>/dev/null || echo 0)"
head -c 300 /tmp/api.txt 2>/dev/null; echo
