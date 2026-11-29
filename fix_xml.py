#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
修复 type=0 站点被写成 JSON 接口导致的"点进去空白"。

背景（2026-11-29 实测）：
  OK影视(FongMi) 里 type=0 走苹果CMS XML 解析；若 api 实际返回 {"code":1,...} 这类 JSON，
  首页分类解析不出来 → 显示空白页。iqiyizy、subozy 都是这个原因。
  换成同站的 XML 出口（把 /at/json 换成 /at/xml，或补 /at/xml/）后立即正常。

做法：只处理 type=0 且有 http api 的站点；请求 api?ac=list，
  返回 JSON 时才尝试 XML 候选，命中 <?xml / <rss 就替换，未命中保持原样。
"""
import json
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = {"User-Agent": "okHttp/Mod-1.5.0.0"}
TIMEOUT = 8


def fetch(url, timeout=TIMEOUT):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(200000)
        enc = r.headers.get_content_charset() or "utf-8"
    return data.decode(enc, "ignore")


def norm(t):
    return t.lstrip("\ufeff").lstrip()


def is_xml(t):
    t = norm(t)
    return t.startswith("<?xml") or t.startswith("<rss")


def is_json(t):
    return norm(t).startswith("{")


def with_ac(u):
    if "ac=" in u:
        return u
    return u + ("&" if "?" in u else "?") + "ac=list"


def candidates(api):
    out = []
    a = api.strip()
    if "/at/json" in a:
        out.append(a.replace("/at/json", "/at/xml").rstrip("/") + "/")
    if "/at/xml" not in a:
        b = a.rstrip("/")
        out.append(b + "/at/xml/")
    return out


def repair(site):
    """返回 (动作, 新api)。动作：'xml' 改写、'drop' 剔除、None 不动。"""
    api = (site.get("api") or "").strip()
    if not api.startswith("http"):
        return (None, None)
    last = None
    for _ in range(2):
        try:
            t = fetch(with_ac(api))
            last = t
            break
        except Exception as e:
            last = e
    if last is None or isinstance(last, Exception):
        return ("drop", None)
    if not is_json(last):
        # 不是 JSON：若连 HTML/空内容都拿不到，也说明源不可用
        if not is_xml(last) and not norm(last):
            return ("drop", None)
        return (None, None)
    if "/at/xml" in api:
        return (None, None)
    for c in candidates(api):
        try:
            t2 = fetch(with_ac(c))
        except Exception:
            continue
        if is_xml(t2):
            return ("xml", c)
    return (None, None)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "latest.json"
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    sites = [s for s in cfg.get("sites", []) if int(s.get("type", 0) or 0) == 0]
    fixed = 0
    dropped = []
    with ThreadPoolExecutor(max_workers=16) as ex:
        for site, res in zip(sites, ex.map(repair, sites)):
            act, new = res
            if act == "xml":
                print("[XML修复] {}: {} -> {}".format(site.get("name"), site.get("api"), new))
                site["api"] = new
                fixed += 1
            elif act == "drop":
                print("[剔除] {} 接口不可达: {}".format(site.get("name"), site.get("api")))
                dropped.append(site)
    if dropped:
        dead = {id(d) for d in dropped}
        cfg["sites"] = [s for s in cfg["sites"] if id(s) not in dead]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, separators=(",", ":"))
    print("[XML修复] 完成，修复 {} 个站点，剔除 {} 个，输出 {}".format(fixed, len(dropped), path))


if __name__ == "__main__":
    main()
