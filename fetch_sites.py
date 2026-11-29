#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测速前动态更新名单：拉线上 latest.json（每天 GitHub Actions 重建）提取采集站 api，
与本地 196 站固定名单合并去重 -> sites_merged.txt。新快源自动进来，死站逐步淘汰。
纯标准库，Termux 免 pip。
"""
import json, ssl, time, urllib.request

CTX = ssl.create_default_context()
OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    urllib.request.HTTPSHandler(context=CTX))

url = ("https://api.github.com/repos/WJS1987/tvbox-auto/contents/latest.json?ref=main&t=%d"
       % int(time.time()))
req = urllib.request.Request(url, headers={
    "Accept": "application/vnd.github.raw+json",
    "User-Agent": "phone-fetch"})
latest = json.loads(OPENER.open(req, timeout=30).read().decode("utf-8"))

merged, seen = [], set()

# 1) 线上源优先（GitHub 每日筛选重建的）
online = 0
for s in latest.get("sites", []):
    api = (s.get("api") or "").strip()
    name = (s.get("name") or "").strip() or "unnamed"
    if not api.startswith("http"):   # 跳过 csp_ 换壳 / 本地 js 壳
        continue
    key = api.split("?")[0].rstrip("/").lower()
    if key in seen:
        continue
    seen.add(key)
    online += 1
    merged.append("%s|%s" % (name, api))

# 2) 本地 196 站名单补充
local = 0
for line in open("/data/local/tmp/sites_big.txt", encoding="utf-8", errors="ignore"):
    parts = line.strip().split("|")
    if len(parts) >= 2:
        api = parts[1].strip()
        key = api.split("?")[0].rstrip("/").lower()
        if not api or key in seen:
            continue
        seen.add(key)
        local += 1
        merged.append(line.strip())

with open("sites_merged.txt", "w", encoding="utf-8") as f:
    f.write("\n".join(merged) + "\n")

print("[名单] 线上提取 %d + 本地补充 %d => 合计 %d 站 -> sites_merged.txt"
      % (online, local, len(merged)))
