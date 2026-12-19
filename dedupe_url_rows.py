#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同一个地址被写成两个台 → 改名 / 定归属 / 隐藏 / 合并别名（2026-12-19，用户要求全部整改）。

问题：
    live.txt 里 51 个地址同时挂在两个台名下。大部分是"同一个台的两种叫法"
    （河北卫视 / Hebei TV、春晚1993 / 1993年春晚、CCTV第一剧场 / 第一剧场），
    但也有真错标：CCTV4K 与 CCTV-4 中文国际 共用 cctv4hd.m3u8、东南卫视 用了福州台的
    live.zohi.tv/fztv-3、新昌生活 与 延边卫视 共用 SXxinchang2 …… 用户点 A 播 B。

处理顺序（每一步都可解释，不猜内容）：
    1. rename：url_owner_map.json 里核对过的改名（例：浙江数码时代 → 之江纪录，抽帧台标就是之江纪录）；
       改完若同组已有同名的行，线路并过去、旧行去掉。
    2. hide：核对为占位页/不可播的地址，整条移入 live_hidden.txt（可恢复，不删除）。
    3. owner：核对过归属的地址只留在指定那一台上，其余行把它摘掉（行本身保留）。
    4. 同一台异名：别名归一相同（去空格/大小写/CCTV前缀、春晚年份两种写法、繁简字）→ 合并成一行，
       宿主挑"带中文名 → 线路多 → 靠前"，线路只搬不删。
    5. 剩下名字明显不同、又没核对结论的 → 不动数据，只登记 url_conflicts.json 等核。

地址按"协议无关"比较：http 与 https 指向同一路节目，算同一个地址（普陀台就是 http/https 各挂一行）。

幂等：重复跑 0 变化；留痕 dedupe_url_last_run.json。
位置：merge_dup_rows.py（同台同行归一）之后、cap_live_lines.py / live_loop.py 之前。
"""
import json
import re
import sys
import time
from pathlib import Path

from apply_chmap import has_cn
from apply_tsfile_probe import append_hidden

LIVE = Path(sys.argv[1] if len(sys.argv) > 1 else "live.txt")
MAP = LIVE.with_name("url_owner_map.json")
CONFLICT = LIVE.with_name("url_conflicts.json")
LOG = LIVE.with_name("dedupe_url_last_run.json")

# 台名里实际出现过的繁体字（trad2simp.json，由 zhconv 一次性生成；没有就用空表）
try:
    T2S = json.loads(LIVE.with_name("trad2simp.json").read_text(encoding="utf-8")).get("map") or {}
except Exception:
    T2S = {}


def simp(s):
    return "".join(T2S.get(c, c) for c in s)


ZZ = ("zzhed",)


def ukey(url):
    """地址归一：http/https 视为同一个（同一路节目）；纯缓存串 ?zzhed / 空 ? 不算地址的一部分。"""
    u = re.sub(r"^https?://", "//", url.strip())
    base, sep, q = u.partition("?")
    if not sep or not q or q.split("&")[0] in ZZ:
        return base
    return u


def alias_key(name):
    """把明显是同一个台的不同写法归一到同一个键。"""
    s = simp(name).strip().lower()
    s = re.sub(r"[\s\-_·・]+", "", s)
    s = re.sub(r"^(cctv|央视|中央台|中央)", "", s)
    m = re.match(r"^(?:(\d{4})年?春晚|春晚(\d{4}))$", s)
    if m:
        return "春晚" + (m.group(1) or m.group(2))
    # 注意：4K 不归一 —— CCTV-4K 是独立频道，苏州/苏州4K 也不是同一台，不能并
    s = re.sub(r"(高清|超清|蓝光|hd|频道|台)$", "", s)
    return s


def parse(lines):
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
        if name and parts:
            out.append({"i": i, "name": name, "urls": parts, "group": group})
    return out


def holders_of(rows, dropped):
    """ukey → [(row, 实际地址)]"""
    idx = {}
    for r in rows:
        if r["i"] in dropped:
            continue
        for u in dict.fromkeys(r["urls"]):
            idx.setdefault(ukey(u), []).append((r, u))
    return idx


def main():
    if not LIVE.exists():
        print("找不到 %s" % LIVE)
        return 1
    lines = LIVE.read_text(encoding="utf-8").splitlines()
    rows = parse(lines)

    m = {}
    if MAP.exists():
        try:
            m = json.loads(MAP.read_text(encoding="utf-8"))
        except Exception as e:
            print("[同址] 读 %s 失败：%s" % (MAP.name, e))
    owner = {ukey(k): v for k, v in (m.get("owner") or {}).items() if not k.startswith("_")}
    rename = {k: v for k, v in (m.get("rename") or {}).items() if not k.startswith("_")}
    hide = {ukey(k): v for k, v in (m.get("hide") or {}).items() if not k.startswith("_")}

    dropped = set()
    renamed, hid, hid_entries, moved_urls, merged = [], [], [], [], []
    inrow_dup = 0

    # ---- 0. 台内同址去重：http/https、查询串只在一条里换来的变体，保留最先出现（上游已按速度排好） ----
    for r in rows:
        seen, keep = set(), []
        last = len(r["urls"]) - 1
        for j, u in enumerate(r["urls"]):
            k = ukey(u)
            if k in seen and not (j == last and u == r["urls"][0]):
                inrow_dup += 1          # 末条镜像首条（live_loop 加的循环位）保留，不算重复
                continue
            seen.add(k)
            keep.append(u)
        r["urls"] = keep

    # ---- 1. 改名（同组内；与已有行同名则并线） ----
    for old, new in rename.items():
        for r in rows:
            if r["name"] != old or r["i"] in dropped:
                continue
            twin = next((x for x in rows
                         if x is not r and x["i"] not in dropped
                         and x["group"] == r["group"] and x["name"] == new), None)
            if twin is not None:
                have = {ukey(x) for x in twin["urls"]}
                for u in r["urls"]:
                    if ukey(u) not in have:
                        twin["urls"].append(u)
                        have.add(ukey(u))
                dropped.add(r["i"])
                renamed.append({"group": r["group"], "from": old, "to": new, "merged": True})
            else:
                r["name"] = new
                renamed.append({"group": r["group"], "from": old, "to": new, "merged": False})
            break

    # ---- 2. 隐藏占位/不可播地址（可恢复） ----
    for k, why in hide.items():
        for r in rows:
            if r["i"] in dropped:
                continue
            for u in [x for x in r["urls"] if ukey(x) == k]:
                r["urls"] = [x for x in r["urls"] if x != u] or r["urls"]
                r["urls"] = [x for x in r["urls"] if ukey(x) != k]
                hid_entries.append("[%s] %s  %s  %s" % (r["group"], r["name"], why, u))
                hid.append({"url": u, "row": r["name"], "why": why})

    # ---- 3. 只留核对过的归属 ----
    for k, want in owner.items():
        grp = holders_of(rows, dropped).get(k) or []
        names = list(dict.fromkeys(r["name"] for r, _ in grp))
        if len(names) < 2:
            continue
        keep = next((r for r, _ in grp if r["name"] == want), None)
        if keep is None:
            keep = next((r for r, _ in grp if alias_key(r["name"]) == alias_key(want)), None)
        if keep is None:
            continue          # 目标台这一轮不在表里（可能已被隐藏），不动
        for r, u in grp:
            if r is keep:
                continue
            before = len(r["urls"])
            r["urls"] = [x for x in r["urls"] if ukey(x) != k]
            if len(r["urls"]) != before:
                moved_urls.append({"url": u, "from": r["name"], "to": keep["name"]})

    # ---- 4. 同一台异名合并 ----
    for k, grp in holders_of(rows, dropped).items():
        names = list(dict.fromkeys(r["name"] for r, _ in grp))
        if len(names) < 2:
            continue
        if len({alias_key(n) for n in names}) != 1:
            continue
        keep = sorted({id(r): r for r, _ in grp}.values(),
                      key=lambda r: (0 if has_cn(r["name"]) else 1, -len(r["urls"]), r["i"]))[0]
        absorbed = []
        for r, _ in grp:
            if r is keep or r["i"] in dropped:
                continue
            absorbed.append(r["name"])
            have = {ukey(x) for x in keep["urls"]}
            for u2 in r["urls"]:
                if ukey(u2) not in have:
                    keep["urls"].append(u2)
                    have.add(ukey(u2))
            dropped.add(r["i"])
        merged.append({"key": alias_key(keep["name"]), "keep": keep["name"],
                       "absorbed": list(dict.fromkeys(absorbed))})

    # ---- 5. 剩余的多台共用地址：只登记，不改数据 ----
    conflicts = []
    for k, grp in holders_of(rows, dropped).items():
        names = list(dict.fromkeys(r["name"] for r, _ in grp))
        if len(names) > 1:
            conflicts.append({"url": grp[0][1], "names": names})

    # ---- 4.5 并线后再去一次重（并进来的线可能与本行重复）----
    for r in rows:
        if r["i"] in dropped:
            continue
        seen, keep, last = set(), [], len(r["urls"]) - 1
        for j, u in enumerate(r["urls"]):
            k = ukey(u)
            if k in seen and not (j == last and u == r["urls"][0]):
                inrow_dup += 1
                continue
            seen.add(k)
            keep.append(u)
        r["urls"] = keep

    # ---- 写回 ----
    for r in rows:
        if r["i"] in dropped:
            continue
        if not r["urls"]:
            dropped.add(r["i"])
            continue
        lines[r["i"]] = "{},{}".format(r["name"], "#".join(r["urls"]))

    out = [ln for i, ln in enumerate(lines) if i not in dropped]
    LIVE.write_text("\n".join(out) + "\n", encoding="utf-8")
    if hid_entries:
        append_hidden(hid_entries, LIVE)

    CONFLICT.write_text(json.dumps({
        "_说明": "同一地址挂在多个不同台名下、且尚未核对归属的清单。核对办法：对该 url 抽一帧看图/OCR 台标，"
                 "把结论写进 url_owner_map.json（owner=留在哪个台名下 / hide=占位不可播），本脚本下轮自动执行。",
        "when": time.strftime("%Y-%m-%d %H:%M:%S"),
        "count": len(conflicts), "items": conflicts}, ensure_ascii=False, indent=1), encoding="utf-8")
    LOG.write_text(json.dumps({"when": time.strftime("%Y-%m-%d %H:%M:%S"),
                               "renamed": renamed, "hidden": hid, "moved": moved_urls,
                               "in_row_dup": inrow_dup,
                               "merged": merged, "conflicts": len(conflicts)},
                              ensure_ascii=False, indent=2), encoding="utf-8")

    for x in renamed:
        print("[同址] 改名 %s → %s%s" % (x["from"], x["to"], "（并线）" if x["merged"] else ""))
    for x in hid:
        print("[同址] 隐藏 %-18s %s" % (x["row"], x["why"]))
    for x in moved_urls[:12]:
        print("[同址] 定归属 %-14s ← %s" % (x["to"], x["from"]))
    for x in merged:
        print("[同址] 并台 %-14s ← %s" % (x["keep"], "、".join(x["absorbed"])))
    print("[同址] 台内去重 %d、改名 %d、隐藏 %d、定归属 %d、并台 %d、待核对 %d；台行 %d → %d"
          % (inrow_dup, len(renamed), len(hid), len(moved_urls), len(merged), len(conflicts),
             len(rows), len(rows) - len(dropped)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
