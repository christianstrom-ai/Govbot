#!/usr/bin/env bash
set -u
UA='Mozilla/5.0 (compatible; GovbotProbe/1.0)'
try() {
  local name="$1" url="$2"
  echo "===== $name ====="
  echo "$url"
  code=$(curl -sS -L -o /tmp/out -w '%{http_code}' --max-time 25 -A "$UA" "$url" || echo "curlfail:$?")
  echo "http=$code bytes=$(wc -c < /tmp/out 2>/dev/null || echo 0)"
  head -c 250 /tmp/out 2>/dev/null; echo
}

try direct 'https://webbdiarium.mprt.se/'
try jina 'https://r.jina.ai/https://webbdiarium.mprt.se/'
try allorigins 'https://api.allorigins.win/raw?url=https%3A%2F%2Fwebbdiarium.mprt.se%2F'
try codetabs 'https://api.codetabs.com/v1/proxy?quest=https://webbdiarium.mprt.se/'
try thingproxy 'https://thingproxy.freeboard.io/fetch/https://webbdiarium.mprt.se/'
try googlecache 'https://webcache.googleusercontent.com/search?q=cache:https://webbdiarium.mprt.se/'
try archive 'https://web.archive.org/web/2026/https://webbdiarium.mprt.se/'
try isomorphic 'https://cors.isomorphic-git.org/https://webbdiarium.mprt.se/'
try smmry 'https://api.codetabs.com/v1/proxy/?quest=https://webbdiarium.mediemyndigheten.se:8443/api/'
try jina_api 'https://r.jina.ai/https://webbdiarium.mediemyndigheten.se:8443/api/'
try translate 'https://translate.google.com/translate?sl=sv&tl=en&u=https://webbdiarium.mprt.se/'
try textise 'https://www.textise.net/showtext.aspx?strURL=https%3A//webbdiarium.mprt.se/'
