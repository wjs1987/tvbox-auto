#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 kids.json 与 latest.json 规格一致（除内容过滤外必须同源同步）。

规则：
  1. 儿童版不得出现 hide=1 的站（主版隐藏了，儿童版也必须没有）；
  2. 儿童版每个站必须在主版里存在（api 相同），且除 categories/name 外关键字段一致；
  3. 儿童版 categories 必须是主版 categories 的子序列（只允许删掉成人分类，不允许
     重新排序、不允许把已剔除的空分类加回来）。

用法: python kids_parity.py latest.json kids.json
不通过则退出码 1，让构建直接失败，避免"一份改了另一份没改"的配置被发布。
"""
import json
import sys
from pathlib import Path

# 允许两份不同的字段：过滤只动这两个，其余必须一模一样
ALLOW_DIFF = {"categories", "name"}
CHECK_FIELDS = ("key", "type", "api", "searchable", "quickSearch", "filterable",
                "timeout", "ext", "playUrl", "playerType", "clickSelector", "header")


def main() -> int:
    lp = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    kp = Path(sys.argv[2] if len(sys.argv) > 2 else "kids.json")
    latest = json.loads(lp.read_text(encoding="utf-8"))
    kids = json.loads(kp.read_text(encoding="utf-8"))
    lm = {s.get("api"): s for s in latest.get("sites") or []}

    problems = []
    for s in kids.get("sites") or []:
        name = s.get("name")
        if s.get("hide"):
            problems.append(f"{name}: 儿童版出现 hide=1")
            continue
        l = lm.get(s.get("api"))
        if not l:
            problems.append(f"{name}: 主版没有这个站（api 不一致）")
            continue
        for f in CHECK_FIELDS:
            if s.get(f) != l.get(f):
                problems.append(f"{name}: 字段 {f} 不一致（kids={s.get(f)!r} latest={l.get(f)!r}）")
        ref = [str(c) for c in (l.get("categories") or [])]
        sub = [str(c) for c in (s.get("categories") or [])]
        it = iter(ref)
        if not all(c in it for c in sub):
            extra = [c for c in sub if c not in ref]
            problems.append(f"{name}: 分类不是主版子序列（多出 {extra[:3] or '顺序不同'}）")

    n_latest = len(latest.get("sites") or [])
    n_kids = len(kids.get("sites") or [])
    print(f"[kidspar] 主版 {n_latest} 站 / 儿童版 {n_kids} 站，检查 {n_kids} 站")
    if problems:
        print(f"[kidspar] 不一致 {len(problems)} 处：")
        for p in problems[:40]:
            print("  - " + p)
        return 1
    print("[kidspar] 通过：儿童版与主版规格一致（仅少站点/少成人分类）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
