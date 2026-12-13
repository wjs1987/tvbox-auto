#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把直播列表整理成“一个频道 = 一条，多个地址用 # 串联”的单一 live.txt。
- 同名频道合并（CCTV-1 只出现一次），线路最多保留 MAX_LINES 条
- 分组顺序沿用原文件；GitHub 发现到的直播引用也并进来
- OK影视 里只会看到“自建直播”一个入口；频道卡住时可在播放器里切线路
"""
import json
import os
import re
import sys
import urllib.request

UA = {"User-Agent": "okHttp/Mod-1.5.0.0"}
MAX_LINES = 8   # 2026-12-13 由 4 放大到 8：GitHub 抓到的新线路也要能进来
GROUP_ORDER = ["央视频道", "卫视频道", "地方频道", "港澳台", "影视轮播", "少儿动漫", "体育", "国际频道", "其他"]


def fetch(url, timeout=12):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(2_000_000)
        enc = r.headers.get_content_charset() or "utf-8"
    return data.decode(enc, "ignore")


def parse_txt(text):
    out = []
    cur = None
    for line in text.splitlines():
        line = line.strip().lstrip("\ufeff")
        if not line or line.startswith("#"):
            continue
        if line.endswith("#genre#"):
            cur = line[:-7].strip().strip(",")
            continue
        if "," not in line:
            continue
        name, url = line.split(",", 1)
        name, url = name.strip(), url.strip()
        if re.match(r"^https?://", url):
            out.append((cur or "其他", name, url))
    return out


def parse_m3u(text):
    out = []
    group = "其他"
    pending = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF"):
            m = re.search(r'group-title="([^"]+)"', line)
            if m:
                group = m.group(1).strip() or group
            pending = line.rsplit(",", 1)[-1].strip()
        elif line.startswith("http") and pending:
            out.append((group, pending, line))
            pending = None
    return out


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "live.txt"
    items = []
    seen = {}

    def add(group, name, urls):
        key = re.sub(r"\s+", "", name).lower()
        if not key:
            return
        if key in seen:
            cur = seen[key]
            for u in urls:
                if len(cur[2]) < MAX_LINES and u not in cur[2]:
                    cur[2].append(u)
            return
        entry = [group, name, list(dict.fromkeys(urls))]
        seen[key] = entry
        items.append(entry)

    text = open(path, encoding="utf-8").read()
    for g, n, u in parse_txt(text):
        add(g, n, u.split("#"))

    merged = "github_merged.json"
    if os.path.exists(merged):
        try:
            refs = json.load(open(merged, encoding="utf-8")).get("live_refs") or []
        except Exception:
            refs = []
        for ref in refs[:10]:
            url = ref.get("url") if isinstance(ref, dict) else str(ref)
            if not url:
                continue
            try:
                body = fetch(url)
            except Exception as e:
                print("[直播] 跳过 {}（{}）".format(url, e))
                continue
            rows = parse_m3u(body) if "#EXTM3U" in body[:500] else parse_txt(body)
            for g, n, u in rows:
                add(g or "其他", n, [u])

    buckets = {}
    for g, n, urls in items:
        buckets.setdefault(g, []).append((n, urls))
    order = [g for g in GROUP_ORDER if g in buckets] + [g for g in buckets if g not in GROUP_ORDER]

    lines = []
    for g in order:
        lines.append(g + ",#genre#")
        for n, urls in buckets[g]:
            lines.append("{},{}".format(n, "#".join(urls)))
    open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")

    total = sum(len(v) for v in buckets.values())
    multi = sum(1 for v in buckets.values() for _, u in v if len(u) > 1)
    print("[直播] 合并完成：{} 组 / {} 频道（{} 个多线路）→ {}".format(len(order), total, multi, path))


if __name__ == "__main__":
    main()
