#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把手机实测结果（live_speed.json）应用到 live.txt：
- 处理 live_speed.json 里测过的所有频道组（央视/卫视每日测，其余组每周一次）；
- 同一频道内按实测速度排序：可用线路（快→慢）在前，未测的新备线次之，实测失败的剔除；
- 若某频道所有线路都失败，则原样保留（避免整条频道消失）；
- 每频道最多 4 条线路。

没有 live_speed.json 时直接跳过，不影响正常构建。
"""
import json, sys
from pathlib import Path

LIVE = Path(sys.argv[1] if len(sys.argv) > 1 else "live.txt")
SPEED = Path(sys.argv[2] if len(sys.argv) > 2 else "live_speed.json")
SKIP_GROUPS = ("更新时间",)
MIN_MARGIN = 1.3  # 余量下限：实测 kb < 播放码率 1.3 倍 = 隐性卡顿，同档内降一级
MAX_LINES = 5   # 与 live_backup.py 一致：每台最多 5 条


def main():
    if not LIVE.exists():
        print("[直播排序] 缺少 live.txt，跳过")
        return 0
    if not SPEED.exists():
        print("[直播排序] 缺少 live_speed.json（手机还没回传），跳过")
        return 0

    data = json.loads(SPEED.read_text(encoding="utf-8"))
    chans = data.get("channels") or {}
    if not chans:
        print("[直播排序] live_speed.json 为空，跳过")
        return 0

    lines = LIVE.read_text(encoding="utf-8").splitlines()
    group = ""
    out = []
    tested_ch = 0
    removed = 0
    kept_ok = 0

    for ln in lines:
        s = ln.rstrip("\r")
        if "#genre#" in s:
            group = s.split(",")[0].strip()
            out.append(s)
            continue
        if not s or group in SKIP_GROUPS or "," not in s:
            out.append(s)
            continue

        name, urls = s.split(",", 1)
        name = name.strip()
        if name not in chans:
            out.append(s)
            continue
        members = [u for u in urls.split("#") if u.strip()]
        chrec = chans.get(name) or []
        # 同名频道可能出现在不同组里：组对不上就不动
        if any(r.get("g") and r["g"] != group for r in chrec):
            out.append(s)
            continue
        recs = {r["url"]: r for r in chrec}

        ok = [u for u in members if recs.get(u, {}).get("ok")]
        unknown = [u for u in members if u not in recs]
        fail = [u for u in members if u in recs and not recs[u].get("ok")]

        def _rank(u):
            kb = float(recs[u].get("kb") or 0)
            br = float(recs[u].get("br") or 0)
            weak = 1 if (br > 0 and kb < br * MIN_MARGIN) else 0
            return (weak, -kb)
        ok.sort(key=_rank)
        if ok or unknown:
            new_members = (ok + unknown)[:MAX_LINES]
            dropped = len(fail)
        else:
            new_members = members[:MAX_LINES]
            dropped = 0

        removed += dropped
        kept_ok += len(ok[:MAX_LINES])
        tested_ch += 1
        out.append(name + "," + "#".join(new_members))

    LIVE.write_text("\n".join(out) + "\n", encoding="utf-8")
    data["channels"] = chans
    print("[直播排序] 频道 %d 个参与排序，剔除实测失败线路 %d 条，保留可用线路 %d 条"
          % (tested_ch, removed, kept_ok))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
