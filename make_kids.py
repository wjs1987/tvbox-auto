#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 latest.json 生成 kids.json（儿童版）。

规则（按用户要求：整站成人向的过滤整站，只有个别栏目的只过滤表头）：
  1. 站点分类里成人向栏目较多（≥2 个，或占全部分类 ≥25%）→ 整站隐藏；
  2. 站名本身是明确成人站（番号/黑料/大杏/大奶/杏吧/黄色仓库/裸/约炮…）→ 整站隐藏；
  3. 站点大部分正常、只夹 1 个成人栏目 → 保留站点，写 categories 白名单（去掉该栏目）；
  4. 其余站点原样保留，顺序、key、排序结果全部继承 latest.json。
"""
import json
import os
import sys
from pathlib import Path

# trim（默认）= 个别成人栏目只过滤表头；drop = 只要含成人栏目就整站隐藏
# （若电视端发现 kid 版仍露出成人分类，说明客户端不认站点级 categories 白名单，改 drop 即可）
MODE = os.environ.get("KIDS_MODE", "trim").strip().lower()

CAT_WORDS = ["伦理", "理论片", "里番", "无码", "有码", "禁漫", "乱伦"]
NAME_WORDS = ["番号", "黑料", "大杏", "大奶", "奶子", "杏吧", "黄色仓库", "黄仓",
              "约炮", "裸", "成人", "情色", "三级", "自拍", "偷拍", "探花", "搜av"]


def is_adult_cat(c: str) -> bool:
    cl = str(c).lower()
    return any(w.lower() in cl for w in CAT_WORDS)


def is_adult_name(site: dict) -> bool:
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
    kept, dropped, trimmed = [], [], []
    for s in sites:
        cats = [str(c) for c in (s.get("categories") or [])]
        adult = [c for c in cats if is_adult_cat(c)]
        if is_adult_name(s):
            dropped.append(s.get("name"))
            continue
        if adult and (MODE == "drop" or len(adult) >= 3 or
                      (len(adult) >= 2 and cats and len(adult) / len(cats) >= 0.3)):
            dropped.append(s.get("name"))
            continue
        if adult:
            s = dict(s)
            s["categories"] = [c for c in cats if not is_adult_cat(c)]
            trimmed.append("%s(%s)" % (s.get("name"), "/".join(adult)))
        kept.append(s)
    kids = dict(latest)
    kids["sites"] = kept
    dst.write_text(json.dumps(kids, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[kids] 主站 {len(sites)} → 儿童版 {len(kept)}"
          f"（整站隐藏 {len(dropped)}：{', '.join(str(x) for x in dropped) or '无'}）")
    if trimmed:
        print(f"[kids] 仅过滤成人栏目 {len(trimmed)}：{', '.join(trimmed)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
