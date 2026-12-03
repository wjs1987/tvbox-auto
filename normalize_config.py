#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配置兼容性清理（只做两件事，其它字段一律不动）：

1) 同一个 key 出现多条 → 只保留一条，优先保留 ext 非空的那条（更完整），
   其余丢弃；避免客户端出现重复同名站点、条目互相覆盖。
2) type=3 且 ext 为空（只有引擎、没有站点定义）→ 打上 hide=1，
   界面不再露出，数据保留，日后补到 ext 可随时去掉 hide。

用法: python normalize_config.py latest.json
"""
import json, sys
from pathlib import Path


def main():
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    sites = data.get("sites") or []

    # 0) 去掉 api / name / key 首尾空白（配置里偶有 " https://..." 这种写法，
    #    带空格会让客户端解析失败，也会让下游类型判断把点播站误当功能源）
    fixed = []
    for s in sites:
        for f in ("api", "name", "key"):
            v = s.get(f)
            if isinstance(v, str) and v != v.strip():
                s[f] = v.strip()
                fixed.append(s.get("name"))
    if fixed:
        print(f"[修正] 去首尾空白 {len(set(fixed))} 站：{sorted(set(fixed))}")

    # 1) 按 key 去重，保留 ext 更完整的一条
    best, order, dropped = {}, [], []
    for s in sites:
        k = s.get("key") or s.get("name")
        if k not in best:
            best[k] = s
            order.append(k)
        else:
            keep_old = bool(str(best[k].get("ext") or "").strip())
            has_ext = bool(str(s.get("ext") or "").strip())
            if has_ext and not keep_old:
                dropped.append(best[k].get("name"))
                best[k] = s
            else:
                dropped.append(s.get("name"))

    # 2) type=3 且 ext 为空 → 隐藏
    hidden = []
    for s in best.values():
        # csp_ 内置爬虫（无 ext 属正常，靠 jar 提供实现）不在本次范围内，保留原样
        api = str(s.get("api") or "")
        if s.get("type") == 3 and not str(s.get("ext") or "").strip() and not api.startswith("csp_"):
            s = dict(s)
            s["hide"] = 1
            hidden.append(s.get("name"))
            best[s.get("key") or s.get("name")] = s

    data["sites"] = [best[k] for k in order]
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[清理] 主站 {len(sites)} → {len(data['sites'])}；去重 {len(dropped)}，隐藏空 ext 的 type3 {len(hidden)}")
    for n in dropped:
        print(f"  [去重] {n}")
    for n in hidden:
        print(f"  [隐藏] {n}（type3 无 ext）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
