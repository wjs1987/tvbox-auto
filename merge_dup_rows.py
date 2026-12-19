#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把「同一个台被写成两行」的频道合并成一行（同组内），其余线路接在后面。

背景（2026-12-19，用户确认后执行）：
    live.txt 里央视有一批重复台：`CCTV-3 综艺` 与 `CCTV3`、`CCTV-8 电视剧` 与 `CCTV8`、
    `CCTV-5+ 体育` 与 `CCTV5+` … 同名两台在列表里各占一行，点哪个都能看同一个台，
    但列表凭空多出一半央视台，且两行的线路集合不同（一行偏 tsfile 内网、一行偏公开 CDN），
    好线散落在两行里，谁都没排到最前面。

做法：
    - 用 apply_chmap.row_key() 归一（CCTV-8 电视剧 / CCTV8 / CCTV8高清 → cctv-8），
      只合并**同一个分组内**的同一个键，跨组不动（避免把"港澳台"里的同号台并进"央视频道"）；
    - 保留"带中文名、线路更多"的那一行做宿主（`CCTV-8 电视剧`），另一行的线路去重后接在后面；
    - 线路只搬不删：两行并起来多少条就是多少条，不做上限裁剪（排序与判死由
      apply_tsfile_probe.py 负责，它会把快的排前面、把两轮确认的死线写进 live_hidden.txt）；
    - 幂等：合并完就没有重复键了，再跑一次 0 变化；
    - 留痕：merge_dup_last_run.json 记录这次并了哪些、各搬了几条。

位置：紧跟 merge_live.py（同名精确合并）之后、scan_tsfile.py 之前。
    放在探测/排序之前，是因为合并后这一行才是完整的线路集合，后面排序才排得对。
"""
import json
import sys
import time
from pathlib import Path

from apply_chmap import has_cn, row_key

LIVE = Path(sys.argv[1] if len(sys.argv) > 1 else "live.txt")
LOG = LIVE.with_name("merge_dup_last_run.json")


def parse(lines):
    """→ [(idx, name, [urls], group)]，group 取该行上方最近的 #genre# 组名。"""
    out, group = [], ""
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s:
            continue
        if "#genre#" in s:
            group = s.split(",")[0].strip()
            continue
        if "," not in s:
            continue
        name, urls = s.split(",", 1)
        name = name.strip()
        parts = [u.strip() for u in urls.split("#") if u.strip()]
        if not name or not parts:
            continue
        out.append((i, name, parts, group))
    return out


def pick(rows):
    """挑宿主：带中文名优先，其次线路多，再其次靠前。"""
    return sorted(rows, key=lambda r: (0 if has_cn(r[1]) else 1, -len(r[2]), r[0]))[0]


def main():
    if not LIVE.exists():
        print("找不到 %s" % LIVE)
        return 1
    lines = LIVE.read_text(encoding="utf-8").splitlines()
    rows = parse(lines)

    buckets = {}
    for r in rows:
        buckets.setdefault((r[3], row_key(r[1])), []).append(r)

    drop, merged, moved_total = set(), [], 0
    for (group, key), group_rows in sorted(buckets.items()):
        if len(group_rows) < 2:
            continue
        keep = pick(group_rows)
        keep_urls = list(keep[2])
        detail = []
        for r in sorted(group_rows, key=lambda x: x[0]):
            if r is keep:
                continue
            moved = 0
            for u in r[2]:
                if u not in keep_urls:
                    keep_urls.append(u)
                    moved += 1
            drop.add(r[0])
            moved_total += moved
            detail.append({"row": r[1], "moved": moved, "dup": len(r[2]) - moved})
        lines[keep[0]] = "{},{}".format(keep[1], "#".join(keep_urls))
        merged.append({"group": group, "key": key, "keep": keep[1],
                       "lines": len(keep_urls), "absorbed": detail})

    if not merged:
        print("没有可合并的重复台（%d 行台表）" % len(rows))
        return 0

    out = [ln for i, ln in enumerate(lines) if i not in drop]
    LIVE.write_text("\n".join(out) + "\n", encoding="utf-8")

    LOG.write_text(json.dumps({"when": time.strftime("%Y-%m-%d %H:%M:%S"),
                               "moved": moved_total, "merged": merged},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    for m in merged:
        print("并台 %-18s ← %s（现 %d 条）" % (
            m["keep"], "、".join("%s +%d" % (d["row"], d["moved"]) for d in m["absorbed"]), m["lines"]))
    print("合计并 %d 组、搬 %d 条、去掉 %d 个重复台行；台行 %d → %d"
          % (len(merged), moved_total, len(drop), len(rows), len(rows) - len(drop)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
