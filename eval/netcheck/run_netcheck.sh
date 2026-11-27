#!/bin/bash
# 手元モードで外向きの通信が無いことを実測する。
#  1) 画面: Playwright でページが出した通信の一覧（localhost 以外を数える）
#  2) 裏側: 実行中の kiriwake のプロセスの接続を lsof で 0.2 秒ごとに記録（127.0.0.1 以外を数える）
set -u
cd "$(dirname "$0")/../.."
OUT=eval/netcheck/out; rm -rf "$OUT"; mkdir -p "$OUT"
poll() {  # $1=pid $2=log
  while kill -0 "$1" 2>/dev/null; do lsof -a -p "$1" -i -nP 2>/dev/null | tail -n +2 >> "$2"; sleep 0.2; done
}
# --- 1) 画面＋サーバー（手元モード・clef-flash）
python3 -m kiriwake.cli serve --no-open --port 8986 > "$OUT/serve.log" 2>&1 &
SPID=$!; sleep 1.5
poll $SPID "$OUT/lsof_serve.txt" &
python3 -I - <<'PY' > "$OUT/browser.txt"
from playwright.sync_api import sync_playwright
reqs=[]
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={"width":1440,"height":900})
    pg.on("request", lambda r: reqs.append(r.url))
    pg.goto("http://127.0.0.1:8986/?demo=1")
    pg.wait_for_selector(".card", timeout=240000)
    pg.wait_for_timeout(1000)
    print("JUDGE_NOTE", pg.inner_text("#notes"))
    print("PILL", pg.inner_text("#privacy-label"))
    b.close()
from urllib.parse import urlparse
hosts=sorted({urlparse(u).hostname for u in reqs})
print("REQUESTS", len(reqs)); print("HOSTS", hosts)
print("NON_LOCAL", sum(1 for u in reqs if urlparse(u).hostname not in ("127.0.0.1","localhost")))
PY
kill $SPID; wait $SPID 2>/dev/null
# --- 2) CLI: 手元モードの判断（と、表の役割を手元のモデルに選ばせる段）
export KIRIWAKE_CACHE="$OUT/cache"
python3 -m kiriwake.cli ask "eigyo-pc-01 から会計サーバ 172.20.200.10 に届かない。GW 172.20.110.1 には ping が通る。" --docs eval/external/outside-2/U5 --judge local > "$OUT/cli.txt" 2>&1 &
CPID=$!; poll $CPID "$OUT/lsof_cli.txt" & wait $CPID
python3 -m kiriwake.cli unload > "$OUT/unload.txt" 2>&1   # 測り終わったら手元のモデルを降ろす
for f in lsof_serve lsof_cli; do
  touch "$OUT/$f.txt"
  echo "$f: 接続の記録 $(wc -l < "$OUT/$f.txt") 行・相手 $(awk '{print $9}' "$OUT/$f.txt" | sort -u | tr '\n' ' ')"
  echo "$f: 127.0.0.1 以外 $(awk '{print $9}' "$OUT/$f.txt" | grep -v -- '->127\.0\.0\.1:' | grep -v '^127\.0\.0\.1:' | grep -c . )"
done
grep -E "送信モード|※" "$OUT/cli.txt"; grep -E "REQUESTS|HOSTS|NON_LOCAL|PILL|JUDGE" "$OUT/browser.txt"
