#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把上游列表里的「假台」从 live.txt 剔除（2026-12-19，用户要求全部整改）。

背景：
    live.txt 的线路来自一堆公开直播列表，其中有些列表把自己的签名行也写成了"频道"：
      - 一整组叫 `更新时间` 的，43 行台名全是时间戳（2026-12-19 06:11:22）或网址（www.izbds.com），
        地址全是同一支 bdstatic 的 mp4 —— 这是列表作者的"我什么时候更新的"水印；
      - 央视频道里还混了一行 `支持作者`，地址就是那支"求关注"的 mp4，于是"央视频道 40 个台"
        里第 40 个其实是广告。
    App 侧（Source.parse）已经硬跳过 `更新时间` 这一组，但文件本身脏着：别的播放器会照单全收，
    而且这些行还会参与合并/排序，白占线路名额。

做法（只剔除、不猜内容）：
    1. 整组剔除：组名命中 GROUP_JUNK（更新时间 等）；
    2. 单行剔除：台名是时间戳、是网址、或命中 NAME_JUNK（支持作者 等）；
    3. 被剔的每一行原样写进 live_junk_removed.txt（留痕、可恢复，不静默丢数据）；
    4. 幂等：再跑一次 0 变化；留痕 clean_junk_last_run.json。

位置：紧跟 merge_live.py 之后（合并会从外部列表再并进来一遍，必须先合后清）。
"""
import json
import re
import sys
import time
from pathlib import Path

LIVE = Path(sys.argv[1] if len(sys.argv) > 1 else "live.txt")
REMOVED = LIVE.with_name("live_junk_removed.txt")
LOG = LIVE.with_name("clean_junk_last_run.json")

GROUP_JUNK = ("更新时间", "更新时间戳", "更新日期", "更新", "声明", "公告")
NAME_JUNK = ("支持作者", "支持本站", "支持一下", "打赏", "声明", "免责声明", "公告")

RE_TS = re.compile(r"^\d{4}[-/年\.]\d{1,2}[-/月\.]\d{1,2}")          # 2026-12-19 06:11:22
RE_DOMAIN = re.compile(r"^(?:www\.)?[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)+\.?$")  # www.izbds.com
RE_ONLYNUM = re.compile(r"^[\d\s:/\-年月日\.]+$")


def junk_reason(group, name):
    """返回剔除原因；不是假台返回 None。"""
    if group.strip() in GROUP_JUNK:
        return "组名=更新时间"
    n = name.strip()
    if not n:
        return "空台名"
    if n in NAME_JUNK:
        return "水印台名"
    if RE_TS.match(n):
        return "台名是时间戳"
    if RE_DOMAIN.match(n):
        return "台名是网址"
    if RE_ONLYNUM.match(n):
        return "台名只有数字/日期"
    return None


def main():
    if not LIVE.exists():
        print("找不到 %s" % LIVE)
        return 1
    lines = LIVE.read_text(encoding="utf-8").splitlines()

    group = ""
    keep, removed = [], []
    for ln in lines:
        s = ln.strip()
        if not s:
            keep.append(ln)
            continue
        if "#genre#" in s:
            group = s.split(",")[0].strip()
            keep.append(ln)
            continue
        if "," not in s:
            keep.append(ln)
            continue
        name = s.split(",", 1)[0].strip()
        why = junk_reason(group, name)
        if why:
            removed.append("[%s] %s  (%s)" % (group, name, why))
            continue
        keep.append(ln)

    # 空组清理：整组被剔光后，组头也一起去掉（否则 App 里留一个空分组）
    names = {}
    g = ""
    for ln in keep:
        s = ln.strip()
        if "#genre#" in s:
            g = s.split(",")[0].strip()
            names[g] = 0
        elif "," in s and g:
            names[g] = names.get(g, 0) + 1
    out = []
    for ln in keep:
        s = ln.strip()
        if "#genre#" in s:
            g = s.split(",")[0].strip()
            if names.get(g, 0) == 0:
                continue
        out.append(ln)

    if not removed:
        print("没有假台需要剔除（%d 行）" % len(lines))
        return 0

    LIVE.write_text("\n".join(out) + "\n", encoding="utf-8")

    old = []
    if REMOVED.exists():
        old = [x for x in REMOVED.read_text(encoding="utf-8").splitlines()
               if x.strip().startswith("[")]
    seen, merged = [], []
    for x in removed + old:
        if x not in seen:
            seen.append(x)
            merged.append(x)
    head = ["# 从 live.txt 剔除的假台/水印行（留痕可恢复，2026-12-19 起）",
            "# 恢复：原样粘回 live.txt 对应分组的下一行即可",
            "# 更新 %s" % time.strftime("%Y-%m-%d %H:%M:%S")]
    REMOVED.write_text("\n".join(head + merged) + "\n", encoding="utf-8")

    LOG.write_text(json.dumps({"when": time.strftime("%Y-%m-%d %H:%M:%S"),
                               "removed": len(removed),
                               "detail": removed}, ensure_ascii=False, indent=2), encoding="utf-8")
    why_cnt = {}
    for x in removed:
        w = x.rsplit("(", 1)[-1].rstrip(")")
        why_cnt[w] = why_cnt.get(w, 0) + 1
    print("[清洗] 剔除 %d 行：%s；文件 %d → %d 行" % (
        len(removed), "、".join("%s %d" % (k, v) for k, v in why_cnt.items()),
        len(lines), len(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
