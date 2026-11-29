#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 latest.json 生成 kids.json（儿童版）。

规则（按用户要求"只隐藏极少量、其余照常"）：
  1. 站点分类里含成人向分类名（伦理/理论片/里番/无码/有码/禁漫/乱伦）→ 整站隐藏；
  2. 站名本身是明确成人站（番号/黑料/大杏/大奶/杏吧/黄色仓库/裸/约炮…）→ 整站隐藏；
  3. 其余站点原样保留，顺序、key、排序结果全部继承 latest.json。

注意：OK影视(FongMi) 没有"在某个站点里隐藏单个分类"的开关，
所以做不到"保留站点只去掉伦理片这一栏"，只能用整站隐藏近似实现；
本脚本只在命中以上两条时才隐藏，命中的通常就是那几个站点，数量变化很小。
"""
import json
import sys
from pathlib import Path

CAT_WORDS = ["伦理", "理论片", "里番", "无码", "有码", "禁漫", "乱伦"]
NAME_WORDS = ["番号", "黑料", "大杏", "大奶", "奶子", "杏吧", "黄色仓库", "黄仓",
              "约炮", "裸", "成人", "情色", "三级", "自拍", "偷拍", "探花", "搜av"]


def is_adult(site: dict) -> bool:
    cats = site.get("categories") or []
    cat_blob = " ".join(str(c) for c in cats).lower()
    if any(w.lower() in cat_blob for w in CAT_WORDS):
        return True
    name = str(site.get("name") or "").lower()
    return any(w.lower() in name for w in NAME_WORDS)


def main() -> int:
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    dst = Path(sys.argv[2] if len(sys.argv) > 2 else "kids.json")
    if not src.exists():
        print(f"[kids] 找不到 {src}")
        return 1
    latest = json.loads(src.read_text(encoding="utf-8"))
    sites = latest.get("sites") or []
    kept, dropped = [], []
    for s in sites:
        if is_adult(s):
            dropped.append(s.get("name"))
        else:
            kept.append(s)
    kids = dict(latest)
    kids["sites"] = kept
    dst.write_text(json.dumps(kids, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[kids] 主站 {len(sites)} → 儿童版 {len(kept)}（隐藏 {len(dropped)} 个：{', '.join(str(x) for x in dropped) or '无'}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
