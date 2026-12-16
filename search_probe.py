#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""搜索面复核（2026-12-16）：把"其实能搜、却被标成搜不了"的接口站打开。

为什么要做
- 用户把注意力转到"搜索能搜到多少资源"上：GitHub 不再排序、不测速，搜索的覆盖面
  就等于名单里真正会响应的站点数。
- 配置源里 `searchable` 常是打包者随手写的（0/缺省），并不代表这个接口不支持 wd= 检索。
  接口站（type 0/1）只要对 `wd=` 返回条目，就属于"漏掉的搜索能力"。

口径（规则化，不认站名）
1. 只处理 type 0/1 且当前 `searchable` 不是 1 的站；
2. 依次试 `?ac=videolist&wd=测试`、`?ac=detail&wd=测试`、`?wd=测试`，任一返回 >=1 条即判"能搜"；
3. 能搜 → `searchable=1`；搜不到的保持原样，不判死（有的接口关键词过滤严格，不因此隐藏）。
4. 爬虫站（type3）不动：它们的搜索能力由包决定，设备侧才测得准。

用法: python search_probe.py latest.json
"""
import json
import re
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

UA = "okhttp/3.12.0"
TIMEOUT = 10
WORKERS = 10
WORD = "测试"


def probe(api: str) -> bool:
    base = (api or "").strip()
    if not base.startswith("http"):
        return False
    wd = urllib.parse.quote(WORD)
    sep = "&" if "?" in base else "?"
    tries = [
        f"{base}{sep}ac=videolist&wd={wd}",
        f"{base}{sep}ac=detail&wd={wd}",
        f"{base}{sep}wd={wd}",
    ]
    for u in tries:
        try:
            body = urllib.request.urlopen(
                urllib.request.Request(u, headers={"User-Agent": UA}),
                timeout=TIMEOUT).read(500_000).decode("utf-8", "ignore")
        except Exception:
            continue
        n = len(re.findall(r'"vod_id"|<id>|<video', body))
        if n >= 1:
            return True
    return False


def main() -> int:
    p = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    cfg = json.loads(p.read_text(encoding="utf-8"))
    todo = [s for s in cfg.get("sites", [])
            if int(s.get("type") or 0) in (0, 1)
            and s.get("searchable") != 1
            and str(s.get("api") or "").startswith("http")]
    if not todo:
        print("[搜索面] 没有需要复核的接口站")
        return 0

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        ok = list(ex.map(lambda s: probe(s.get("api")), todo))

    opened = []
    for s, good in zip(todo, ok):
        if good:
            s["searchable"] = 1
            opened.append(s.get("name"))

    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    live_in = sum(1 for s in cfg["sites"]
                  if s.get("searchable") == 1 and s.get("hide") != 1)
    print(f"[搜索面] 复核 {len(todo)} 个接口站，能搜的 {len(opened)} 个已打开"
          f"（可见且可搜索 {live_in} / 共 {len(cfg['sites'])}）")
    if opened:
        print("  [打开]", "、".join(opened[:12]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
