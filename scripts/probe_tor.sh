#!/usr/bin/env bash
set -euo pipefail
sudo apt-get update
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y tor
sudo tee /etc/tor/torrc >/dev/null <<'EOF'
SocksPort 9050
ExitNodes {se}
StrictNodes 1
EOF
sudo systemctl restart tor
for i in $(seq 1 40); do
  if curl -sS --max-time 8 --socks5-hostname 127.0.0.1:9050 https://check.torproject.org/api/ip | tee /tmp/torip.json | grep -q '"IsTor":true'; then
    break
  fi
  sleep 3
done
echo "=== tor ip ==="
cat /tmp/torip.json; echo
echo "=== diary via tor ==="
curl -sS -D - -o /tmp/diary.html --max-time 40 --socks5-hostname 127.0.0.1:9050 -A 'Mozilla/5.0' https://webbdiarium.mprt.se/ | head -20 || echo diary_fail:$?
echo "diary_bytes=$(wc -c < /tmp/diary.html 2>/dev/null || echo 0)"
head -c 400 /tmp/diary.html 2>/dev/null; echo
echo "=== api via tor ==="
curl -skS -D - -o /tmp/api.txt --max-time 40 --socks5-hostname 127.0.0.1:9050 https://webbdiarium.mediemyndigheten.se:8443/api/ | head -20 || echo api_fail:$?
echo "api_bytes=$(wc -c < /tmp/api.txt 2>/dev/null || echo 0)"
head -c 300 /tmp/api.txt 2>/dev/null; echo
# If strict SE exits fail, retry without country lock
if [ ! -s /tmp/diary.html ]; then
  echo "=== retry tor without StrictNodes ==="
  sudo tee /etc/tor/torrc >/dev/null <<'EOF'
SocksPort 9050
EOF
  sudo systemctl restart tor
  sleep 12
  curl -sS --max-time 15 --socks5-hostname 127.0.0.1:9050 https://check.torproject.org/api/ip; echo
  curl -sS -D - -o /tmp/diary2.html --max-time 40 --socks5-hostname 127.0.0.1:9050 -A 'Mozilla/5.0' https://webbdiarium.mprt.se/ | head -20 || echo diary2_fail:$?
  echo "diary2_bytes=$(wc -c < /tmp/diary2.html 2>/dev/null || echo 0)"
  head -c 400 /tmp/diary2.html 2>/dev/null; echo
fi
