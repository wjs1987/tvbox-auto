#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把手机实测结果（live_speed.json）应用到 live.txt：
- 处理 live_speed.json 里测过的所有频道组（央视/卫视每日测，其余组每周一次）；
- 2026-12-16：默认不再按速度排序（用户拍板：哪条流畅自己选）。只做"活/死"分层：
  可用线路按原顺序在前，未测新备线次之，实测失败的剔除；想恢复按速度排：LIVE_SORT_BY_SPEED=1。
- 若某频道所有线路都失败，则原样保留（避免整条频道消失）；
- 每频道最多 4 条线路。

没有 live_speed.json 时直接跳过，不影响正常构建。
"""
import json, os, sys, time
from pathlib import Path

LIVE = Path(sys.argv[1] if len(sys.argv) > 1 else "live.txt")
SPEED = Path(sys.argv[2] if len(sys.argv) > 2 else "live_speed.json")
SKIP_GROUPS = ("更新时间",)
MIN_MARGIN = 1.3  # 余量下限：实测 kb < 播放码率 1.3 倍 = 隐性卡顿，同档内降一级
STALE_DAYS = 30   # 测速结果超过这么多天就不再用它删线/排序（魔屏已停测速，结果迟早会过期）
MAX_LINES = 16  # 每台最多 16 条（2026-12-19 由 8 放大：候选主机池扩到 1000+ 台，多留切换余地）


def main():
    if not LIVE.exists():
        print("[直播排序] 缺少 live.txt，跳过")
        return 0
    if not SPEED.exists():
        print("[直播排序] 缺少 live_speed.json（手机还没回传），跳过")
        return 0

    data = json.loads(SPEED.read_text(encoding="utf-8"))
    # 魔屏 2026-12-19 起不再跑测速 App，live_speed.json 不会再更新。
    # 旧结果只代表"当时那一条宽带"，过期后仍拿它删线会把好线误杀，所以超期直接不用。
    stale = False
    try:
        upd = time.mktime(time.strptime(data.get("updated", "")[:19], "%Y-%m-%dT%H:%M:%S"))
        stale = (time.time() - upd) / 86400 > STALE_DAYS
    except Exception:
        stale = False
    if stale:
        print("[直播排序] live_speed.json 已过期（%s，超过 %d 天），本轮不按它删线/排序"
              % (data.get("updated", "?"), STALE_DAYS))
        return 0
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
    hidden = []   # (组, 频道, 原因, 地址)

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

        # 活性分层：rec=整段录像/回看（ENDLIST/超长窗口），dead=拉不到，live=真直播。
        # 录像线即使测速很快也不算可用 —— 它就是"视频回放冒充直播"，能快进正是不直播的证据。
        rec = [u for u in members if recs.get(u, {}).get("liv") == "rec"]
        ok = [u for u in members
              if recs.get(u, {}).get("ok") and recs[u].get("liv", "live") != "rec"]
        unknown = [u for u in members if u not in recs]
        fail = [u for u in members if u in recs and not recs[u].get("ok")]

        def _rank(u):
            kb = float(recs[u].get("kb") or 0)
            br = float(recs[u].get("br") or 0)
            # 余量不足 = 隐性卡顿（实测吞吐还不到播放码率的 1.3 倍），同档内降到后面
            weak = 1 if (br > 0 and kb < br * MIN_MARGIN) else 0
            return (weak, -kb)
        if os.environ.get("LIVE_SORT_BY_SPEED", "0") == "1":
            ok.sort(key=_rank)
        # 排序口径：真直播且够快 → 未测的新备线 → （无通线时才用到）其余原有线+录像。
        # 录像/回看永远垫底、不占"默认播放"的第一条：它就是"能快进的整段视频冒充直播"，
        # 排第一时用户点进去必然是几小时前的老节目。但也不删，避免整台消失。
        dead = [u for u in fail if recs[u].get("liv", "dead") != "rec"]
        if ok or unknown:
            new_members = (ok + unknown + rec)[:MAX_LINES]
        else:
            new_members = (dead + rec)[:MAX_LINES] if (dead or rec) else members[:MAX_LINES]
        dropped = max(0, len(members) - len(new_members))

        for u in rec:
            if u not in new_members:
                hidden.append((group, name, "rec%ds" % int(recs[u].get("dr") or 0), u))
        for u in fail:
            if u not in new_members:
                hidden.append((group, name, recs[u].get("liv", "dead"), u))

        removed += dropped
        kept_ok += len(ok[:MAX_LINES])
        tested_ch += 1
        out.append(name + "," + "#".join(new_members))

    LIVE.write_text("\n".join(out) + "\n", encoding="utf-8")

    # 隐藏清单落盘：只从 live.txt 移出、不删除，随时可以手工粘回对应频道行
    # 隐藏清单落盘：只从 live.txt 移出、不删除，随时可以手工粘回对应频道行。
    # 2026-12-19：改成「合并」而不是「重写」——某轮没有新隐藏线路时，不能把历史清单清空
    # （历史条目已经不在 live.txt 里了，不会再被检测到，重写就等于永久丢档）。
    hp = LIVE.with_name("live_hidden.txt")
    old_entries = []
    if hp.exists():
        for ln in hp.read_text(encoding="utf-8").splitlines():
            if ln.strip().startswith("["):
                old_entries.append(ln.rstrip())
    fresh = ["[%s] %s  %s  %s" % (g, n, why, u) for g, n, why, u in hidden]
    seen = []
    for ln in fresh + old_entries:
        if ln not in seen:
            seen.append(ln)
    hlines = ["# 直播隐藏线路（可恢复）：从 live.txt 移出的线路，按频道记录",
              "# 恢复：把地址粘回 live.txt 里同名频道那一行的 # 分隔列表中即可",
              "# 更新 %s" % time.strftime("%Y-%m-%d %H:%M:%S")]
    hp.write_text("\n".join(hlines + seen) + "\n", encoding="utf-8")

    data["channels"] = chans
    print("[直播排序] 频道 %d 个参与排序，隐藏线路 %d 条（录像 %d / 不可用 %d），保留可用线路 %d 条"
          % (tested_ch, len(hidden),
             sum(1 for x in hidden if x[2].startswith("rec")),
             sum(1 for x in hidden if not x[2].startswith("rec")),
             kept_ok))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
