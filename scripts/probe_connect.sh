#!/usr/bin/env bash
set -u
echo "runner=$(uname -a)"
echo -n "public_ip="; curl -4 -sS --max-time 10 https://ifconfig.me || true; echo
echo -n "public_ip6="; curl -6 -sS --max-time 8 https://ifconfig.me || true; echo

probe_tcp() {
  local host="$1" port="$2"
  echo "--- TCP $host:$port ---"
  python3 - "$host" "$port" <<'PY'
import socket, sys, time
host, port = sys.argv[1], int(sys.argv[2])
for family, label in ((socket.AF_INET, "ipv4"), (socket.AF_INET6, "ipv6")):
    try:
        infos = socket.getaddrinfo(host, port, family, socket.SOCK_STREAM)
    except Exception as e:
        print(label, "dns", e)
        continue
    addr = infos[0][4]
    s = socket.socket(family, socket.SOCK_STREAM)
    s.settimeout(12)
    t0 = time.time()
    try:
        s.connect(addr)
        print(label, "connect_ok", addr, f"{time.time()-t0:.2f}s")
    except Exception as e:
        print(label, "connect_fail", addr, type(e).__name__, e, f"{time.time()-t0:.2f}s")
    finally:
        s.close()
PY
}

probe_curl() {
  local url="$1"
  echo "--- curl $url ---"
  curl -4 -sS -o /tmp/body -D - --max-time 20 -A "Mozilla/5.0" "$url" | head -20
  echo "curl_exit=${PIPESTATUS[0]}"
  head -c 200 /tmp/body 2>/dev/null; echo
}

for host in webbdiarium.mprt.se webbdiarium.mediemyndigheten.se mediemyndigheten.se github.com; do
  echo "DNS $host: $(getent ahostsv4 "$host" | awk '{print $1}' | sort -u | tr '\n' ' ')"
done

probe_tcp webbdiarium.mprt.se 443
probe_tcp webbdiarium.mprt.se 80
probe_tcp webbdiarium.mediemyndigheten.se 8443
probe_tcp mediemyndigheten.se 443

probe_curl https://mediemyndigheten.se/
probe_curl https://webbdiarium.mprt.se/
probe_curl https://webbdiarium.mediemyndigheten.se:8443/api/
probe_curl http://webbdiarium.mprt.se/

echo "--- openssl ---"
echo | timeout 15 openssl s_client -connect webbdiarium.mprt.se:443 -servername webbdiarium.mprt.se -4 2>&1 | tail -15
echo | timeout 15 openssl s_client -connect webbdiarium.mediemyndigheten.se:8443 -servername webbdiarium.mediemyndigheten.se -4 2>&1 | tail -15

echo "--- traceroute 443 ---"
(command -v traceroute >/dev/null && traceroute -T -p 443 -w 2 -q 1 -m 12 213.179.10.67) || \
(command -v tracepath >/dev/null && tracepath -n 213.179.10.67) || \
echo "no traceroute"
