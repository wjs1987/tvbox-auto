#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按接口真实 class 重写站点分类（标准化，不做手工补丁）。

为什么：
- 站点配置自带的 categories 常是旧版本/错序的，客户端按顺序建 tab，
  顺序对不上就会"点开分类一条都没有"（如 裤佬丨采集：配置首项是 4K电影，
  接口首项是 电影，且 电影 是空父类）。
- 接口 class 里有容器类（被条目 type_id_1 引用的父类），点进去必然是 0 条，
  留着只是无意义的空 tab。

做法（仅对能从接口拿到 class 的站点生效）：
  1) 分类名、顺序一律以接口 class 为准；
  2) 剔除父类（容器类）；
  3) 拿不到 class 的站保持原样，不做猜测。

用法: python fix_categories.py latest.json categories.json
"""
import json
import sys
from pathlib import Path


def main() -> int:
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    catp = Path(sys.argv[2] if len(sys.argv) > 2 else "categories.json")
    latest = json.loads(src.read_text(encoding="utf-8"))
    if not catp.exists():
        print("[分类修正] 缺少 categories.json，跳过")
        return 0
    cm = json.loads(catp.read_text(encoding="utf-8")).get("sites") or {}

    changed, kept, noinfo = [], 0, 0
    for s in latest.get("sites") or []:
        api = s.get("api") or ""
        info = cm.get(api) or {}
        classes = info.get("classes") or []
        if not classes:
            noinfo += 1
            continue
        parents = set(info.get("parents") or [])
        names = [c["name"] for c in classes if c.get("id") not in parents and c.get("name")]
        if len(names) < 2:          # 分类太少，判不出来就不动
            kept += 1
            continue
        old = s.get("categories") or []
        if old != names:
            s["categories"] = names
            changed.append((s.get("name"), len(old), len(names), len(parents)))
        else:
            kept += 1

    src.write_text(json.dumps(latest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[分类修正] 改写 {len(changed)} 个站，保持 {kept} 个，无 class 信息 {noinfo} 个")
    for n, o, k, p in changed:
        print(f"  [分类] {n}: {o} → {k}（剔除父类 {p} 个）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
