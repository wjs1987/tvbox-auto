#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 scan_tsfile.py 的探测结果（tsfile_probe.json）补进 live.txt。

规则：
- 只补「该台当前列表里还没有」的线路，已有的一条不动（顺序交给 apply_live_speed / live_loop）；
- 单台最多 8 条（与 live_backup / apply_live_speed 一致），快线优先补；
- 台名做归一化：CCTV8 这类没有横杠的写法并入「CCTV-8 …」那一行，避免同一个台出现两条；
- 没有 tsfile_probe.json 就跳过，不影响正常构建。
"""
import json
import re
import sys
from pathlib import Path

MAX_LINES = 16   # 2026-12-19 由 8 放大
LIVE = Path(sys.argv[1] if len(sys.argv) > 1 else "live.txt")
PROBE = Path(sys.argv[2] if len(sys.argv) > 2 else "tsfile_probe.json")


def norm(name):
    """台名归一：CCTV8 / CCTV-8 电视剧 / CCTV-8高清 → cctv-8；其余原样小写去空格。"""
    s = re.sub(r"\s+", "", name)
    m = re.match(r"(?i)^(?:cctv|央视)[-]?(\d{1,2})(\+?)$", s)
    if m:
        return "cctv-%s%s" % (m.group(1), m.group(2))
    return s.lower()


def main():
    if not LIVE.exists() or not PROBE.exists():
        print("[tsfile] 缺少 live.txt 或 tsfile_probe.json，跳过")
        return 0
    data = json.loads(PROBE.read_text(encoding="utf-8"))
    chans = data.get("channels") or {}
    if not chans:
        print("[tsfile] 探测结果为空，跳过")
        return 0

    lines = LIVE.read_text(encoding="utf-8").splitlines()
    # 建立 归一化台名 -> 行号
    index = {}
    group = ""
    for i, ln in enumerate(lines):
        s = ln.strip()
        if "#genre#" in s:
            group = s.split(",")[0].strip()
            continue
        if "," not in s or not s:
            continue
        name = s.split(",", 1)[0].strip()
        index.setdefault(norm(name), i)

    added = 0
    touched = 0
    for name, recs in chans.items():
        i = index.get(norm(name))
        if i is None:
            continue
        head, urls = lines[i].split(",", 1)
        parts = [u for u in urls.split("#") if u.strip()]
        if len(parts) >= MAX_LINES:
            continue
        cand = [r["u"] for r in sorted(recs, key=lambda x: -(x.get("kb") or 0))
                if r.get("kb", 0) > 0 and r["u"] not in parts]
        if not cand:
            continue
        room = MAX_LINES - len(parts)
        for u in cand[:room]:
            parts.append(u)
            added += 1
        lines[i] = "{},{}".format(head, "#".join(parts))
        touched += 1

    LIVE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("[tsfile] 补线 %d 条，涉及 %d 个频道（探测时间 %s，活线 %s/%s）"
          % (added, touched, data.get("generated", "?"), data.get("alive", "?"), data.get("tested", "?")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())