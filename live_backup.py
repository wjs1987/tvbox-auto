#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给央视/卫视频道补 1-3 条"备线"（来自其他公开列表，未做速度实测，仅作切换备选）。
已实测的主线排第一，备线追加在后面；同一频道最多 4 条。"""
import re
import sys
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0"}
# (主地址, 备用地址)：构建跑在 GitHub Actions 上，直连 raw 最快最稳；
# 主地址失败再退回 ghproxy 中转（手机端拉取仍然走 gh-proxy，与此无关）。
LISTS = [
    ("iptv-api",
     "https://raw.githubusercontent.com/Guovin/iptv-api/gd/output/result.m3u",
     "https://ghproxy.net/https://raw.githubusercontent.com/Guovin/iptv-api/gd/output/result.m3u"),
    ("fanmingming",
     "https://raw.githubusercontent.com/fanmingming/live/main/tv/m3u/index.m3u",
     "https://ghproxy.net/https://raw.githubusercontent.com/fanmingming/live/main/tv/m3u/index.m3u"),
    ("aptv",
     "https://raw.githubusercontent.com/Kimentanm/aptv/master/m3u/iptv.m3u",
     "https://ghproxy.net/https://raw.githubusercontent.com/Kimentanm/aptv/master/m3u/iptv.m3u"),
]
TARGET_GROUPS = ("央视频道", "卫视频道")
MAX_LINES = 16  # 央视/卫视每台最多 16 条（2026-12-19 由 8 放大），留给手动切换+新线路


def key(name):
    """台名归一化：CCTV+数字 一律归到同一个键，后面跟什么后缀都不影响
    （CCTV-6 / CCTV-6 电影 / CCTV6高清 / CCTV-6总决赛 都是同一台）。"""
    s = re.sub(r"\s+", "", name)
    m = re.match(r"(?i)^(?:cctv|央视)[-]?(\d+)(\+?)", s)
    if m:
        return "CCTV-" + m.group(1) + m.group(2)
    s = re.sub(r"(综合|高清|超清|蓝光|HD|频道|台)$", "", s, flags=re.I)
    s = re.sub(r"(高清|超清|蓝光|HD)$", "", s, flags=re.I)
    return s.lower()


def fetch(u):
    req = urllib.request.Request(u, headers=UA)
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read(3_000_000).decode("utf-8", "ignore")


def main(path="live.txt"):
    backups = {}
    for label, primary, fallback in LISTS:
        body = None
        for u in (primary, fallback):
            try:
                body = fetch(u)
                print("[备线] {} 拉取成功（{}）".format(label, "直连" if u == primary else "中转"))
                break
            except Exception as e:
                print("[备线] {} 拉取失败 {} ({})".format(label, u, e))
        if body is None:
            continue
        name = None
        for line in body.splitlines():
            line = line.strip()
            if line.startswith("#EXTINF"):
                name = line.rsplit(",", 1)[-1].strip()
            elif line.startswith("http") and name:
                backups.setdefault(key(name), set()).add(line)
                name = None

    out = []
    group = None
    added = 0
    for line in open(path, encoding="utf-8").read().splitlines():
        line = line.rstrip()
        if line.endswith("#genre#"):
            group = line[:-7].strip().strip(",")
            out.append(line)
            continue
        if "," not in line or not re.match(r"^[^#].*,\s*https?://", line):
            out.append(line)
            continue
        name, urls = line.split(",", 1)
        parts = [u for u in urls.split("#") if u]
        if group in TARGET_GROUPS and len(parts) < MAX_LINES:
            extra = [u for u in backups.get(key(name), []) if u not in parts]
            for u in extra[: MAX_LINES - len(parts)]:
                parts.append(u)
                added += 1
        out.append("{},{}".format(name, "#".join(parts)))
    open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")
    print("[备线] 追加 {} 条备线".format(added))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "live.txt")
