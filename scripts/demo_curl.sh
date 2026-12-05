#!/bin/sh
# Walk through the main endpoints with curl against a running server.
# Usage: sh scripts/demo_curl.sh [base_url]
# Tokens are long, so they are shortened to "..." in the printed output.
BASE=${1:-http://127.0.0.1:8080}
short() { sed 's/token=[A-Za-z0-9_.]*/token=.../g'; }

echo "== 1. ask for two ads, with auction debug info"
curl -s "$BASE/serve?slot=top&page=sports&kw=running+shoes&uid=reader1&n=2&debug=1" | short

echo
echo "== 2. ask for one ad and keep its click and view links"
AD=$(curl -s "$BASE/serve?slot=top&page=sports&kw=running+shoes&uid=reader2")
CLICK=$(echo "$AD" | python3 -c "import sys, json; print(json.load(sys.stdin)['ads'][0]['click_url'])")
VIEW=$(echo "$AD" | python3 -c "import sys, json; print(json.load(sys.stdin)['ads'][0]['view_url'])")
echo "$AD" | short

echo
echo "== 3. viewability beacon (what tag.js sends after 50% visible for 1s)"
curl -s -o /dev/null -w "HTTP %{http_code}\n" -X POST "$BASE$VIEW"

echo
echo "== 4. click: charged once, then 302 to the landing page"
curl -s -i "$BASE$CLICK" | short

echo
echo "== 5. same click again: still redirects, not charged"
curl -s -i "$BASE$CLICK" | short

echo
echo "== 6. tampered token: last two characters changed"
BAD=$(echo "$CLICK" | sed 's/..$/xx/')
curl -s -i "$BASE$BAD" | short

echo
echo "== 7. report"
curl -s "$BASE/report"
