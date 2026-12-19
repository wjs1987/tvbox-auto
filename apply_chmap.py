#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按 tsfile_chmap.json 把「台名与画面不一致」的线路搬到它真正的频道。

背景（2026-12-19）：
    央视/卫视这些线路是按地址里的编号猜台名的（0003 → CCTV-3）。这套假设在部分主机上
    不成立：有的主机把 CCTV5+ 塞在 0016 位、有的前面多插一路导致后面整体错一位。
    结果就是用户点 CCTV-3 却看到 CCTV-5+ 的画面——"标着 A 播着 B"是最招人烦的一类错。

做法：
    - 对照表 tsfile_chmap.json 由抽帧+台标 OCR 一次性核对得出，之后每轮构建直接用，
      不需要在 CI 里再跑 ffmpeg；
    - 命中对照表的线路：搬到目标频道那一行末尾（目标行满了就不搬，原样留着）；
    - 目标频道在 live.txt 里不存在：搬进 live_hidden.txt（可恢复、不删除），并写明真实台；
    - 搬完会让源频道变成 0 条线路的，跳过不搬（宁可留一条错的，也不留一个空台）；
    - 幂等：搬对之后地址已经在正确行里，再跑一次不会重复搬。

位置：必须夹在 apply_tsfile_probe.py 之后、live_loop.py 之前（尾环要按最终列表重建镜像）。
"""
import json
import re
import sys
from pathlib import Path

from apply_tsfile_probe import MAX_LINES, append_hidden

LIVE = Path(sys.argv[1] if len(sys.argv) > 1 else "live.txt")
MAP = Path(sys.argv[2] if len(sys.argv) > 2 else "tsfile_chmap.json")

# 主机名也要认：vip1.xinketongxun.fun / hczn.x3322.net 这类域名主机同样会错位
# （2026-12-19 复核发现它们的 0016 也不是 CCTV-16）。
TSFILE = re.compile(r"^http://([\w\.\-]+):(\d+)/tsfile/live/(\d{4})_1\.m3u8")

# 目标台允许比常规上限多放 2 条：这些是"核对过确实属于这个台"的线路，
# 为一个硬上限把能用的线丢掉（或让它继续挂在错的台下面）都不划算。
HARD_CAP = MAX_LINES  # 2026-12-19 与 merge_live/apply_tsfile_probe/live_loop 统一为 16


def row_key(name):
    """台名归成频道键：CCTV-5+ 体育 / CCTV5+ / CCTV-5+ → cctv-5+；CCTV-8 电视剧 / CCTV8 → cctv-8。
    比 apply_tsfile_probe.norm() 宽松（那边不吃后面的中文名），这里只用来找目标行。"""
    s = re.sub(r"\s+", "", name)
    m = re.match(r"(?i)^(?:cctv|央视)[-]?(\d{1,2})\+", s)
    if m:
        return "cctv-%s+" % m.group(1)
    m = re.match(r"(?i)^(?:cctv|央视)[-]?(\d{1,2})(?![0-9Kk])", s)
    if m:
        return "cctv-%s" % m.group(1)
    return s.lower()


def has_cn(name):
    return bool(re.search(r"[\u4e00-\u9fa5]", name))


def group_of(lines, i):
    g = ""
    for ln in lines[:i]:
        if "#genre#" in ln:
            g = ln.split(",")[0].strip()
    return g


def main():
    if not LIVE.exists() or not MAP.exists():
        print("[chmap] 缺少 live.txt 或 tsfile_chmap.json，跳过")
        return 0
    raw = json.loads(MAP.read_text(encoding="utf-8"))
    table = {k: v for k, v in raw.items() if not k.startswith("_")}
    if not table:
        print("[chmap] 对照表为空，跳过")
        return 0

    lines = LIVE.read_text(encoding="utf-8").splitlines()
    rows = []          # {"line": 行号, "name": 台名, "urls": [线路]}
    index = {}         # norm(台名) -> [rows 下标]
    for i, ln in enumerate(lines):
        s = ln.strip()
        if "#genre#" in s or not s or "," not in s or s.startswith("#"):
            continue
        name, urls = s.split(",", 1)
        name = name.strip()
        parts = [u for u in urls.split("#") if u.strip()]
        index.setdefault(row_key(name), []).append(len(rows))
        rows.append({"line": i, "name": name, "urls": parts})

    def pick(key):
        """同名台可能有多行（历史遗留的 CCTV5+ / CCTV-5+ 体育 这种）：优先规范写法、
        线路多的那行；它满了就退到同名的另一行，都满才算放不下。"""
        cand = index.get(key)
        if not cand:
            return None
        cand = sorted(cand, key=lambda k: (has_cn(rows[k]["name"]),
                                           len(rows[k]["urls"]), "-" in rows[k]["name"]), reverse=True)
        for k in cand:
            if len(rows[k]["urls"]) < HARD_CAP:
                return k
        return None

    moved, hidden, skipped = [], [], []
    for r in rows:
        keep = []
        for u in r["urls"]:
            m = TSFILE.match(u)
            if not m:
                keep.append(u)
                continue
            hk = "%s:%s" % (m.group(1), m.group(2))
            num = m.group(3)
            tgt_name = (table.get(hk) or {}).get(num)
            if not tgt_name:
                keep.append(u)              # 不在对照表：核对过是对的，不动
                continue
            tk = row_key(tgt_name)
            if tk == row_key(r["name"]):
                keep.append(u)              # 已经在正确的台里
                continue
            if len(r["urls"]) <= 1:
                skipped.append((r["name"], u, tgt_name, "搬走会变成空台"))
                keep.append(u)
                continue
            t = pick(tk)
            if t is None:
                hidden.append("[%s] %s  台名不符(实为%s)  %s"
                              % (group_of(lines, r["line"]), r["name"], tgt_name, u))
                continue
            if len(rows[t]["urls"]) >= HARD_CAP:
                skipped.append((r["name"], u, tgt_name, "目标台已满 %d 条" % HARD_CAP))
                keep.append(u)
                continue
            if u in rows[t]["urls"]:
                continue                    # 目标台已有同一条线，直接去重
            rows[t]["urls"].append(u)
            moved.append((r["name"], rows[t]["name"], u))
        r["urls"] = keep

    out = list(lines)
    for r in rows:
        if r["urls"]:
            out[r["line"]] = "{},{}".format(r["name"], "#".join(r["urls"]))

    if hidden:
        append_hidden(hidden, LIVE)
    LIVE.write_text("\n".join(out) + "\n", encoding="utf-8")

    # 留痕，便于回溯（workflow 的 git add -A 会一起提交）
    LIVE.with_name("chmap_last_run.json").write_text(
        json.dumps({"moved": [{"from": a, "to": b, "u": u} for a, b, u in moved],
                    "hidden": hidden, "skipped": [list(x) for x in skipped]},
                   ensure_ascii=False, indent=1), encoding="utf-8")

    for a, b, u in moved:
        print("[chmap] 搬线 %s → %s  %s" % (a, b, u))
    for s in skipped:
        print("[chmap] 跳过 %s → %s（%s）%s" % (s[0], s[2], s[3], s[1]))
    print("[chmap] 搬线 %d 条，隐藏 %d 条，跳过 %d 条" % (len(moved), len(hidden), len(skipped)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
