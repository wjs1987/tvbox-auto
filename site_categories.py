#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓每个站点真实分类名（配置里没有分类，必须现场问接口）。

产物 categories.json：
  {"updated": "...", "sites": {"<api>": {"name": "...", "cats": ["电影", ...], "ok": true, "note": ""}}}

用法: python site_categories.py latest.json categories.json
"""
import json, re, sys, time, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

UA = "okhttp/3.12.0"
TIMEOUT = 12
WORKERS = 10


def build_url(api: str, ac: str = "list") -> str:
    base, _, qs = api.partition("?")
    qs = re.sub(r"&*ac=[^&]*", "", qs).strip("&")
    return f"{base}?{qs + '&' if qs else ''}ac={ac}"


def fetch(api: str):
    url = build_url(api)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        body = urllib.request.urlopen(req, timeout=TIMEOUT).read().decode("utf-8", "ignore")
    except Exception as e:
        return [], False, str(e)[:60]
    cats = []
    # JSON: {"class":[{"type_id":1,"type_name":"亚洲情色"}, ...]}
    m = re.search(r'"class"\s*:\s*\[(.*?)\]', body, re.S)
    if m:
        cats += re.findall(r'"type_name"\s*:\s*"([^"]*)"', m.group(1))
    # XML: <class><ty id="1">电影</ty>...</class>
    if not cats:
        cats += re.findall(r"<ty[^>]*>([^<]+)</ty>", body)
    cats = [c.strip() for c in cats if c and c.strip()]
    if not cats:
        return [], False, "no-class"
    return cats, True, ""


def main():
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    dst = Path(sys.argv[2] if len(sys.argv) > 2 else "categories.json")
    latest = json.loads(src.read_text(encoding="utf-8"))
    sites = [s for s in latest.get("sites") or [] if str(s.get("api", "")).startswith("http")]
    out, ok_n = {}, 0
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {ex.submit(fetch, s["api"]): s for s in sites}
        for fu in as_completed(futs):
            s = futs[fu]
            cats, ok, note = fu.result()
            out[s["api"]] = {"name": s.get("name"), "cats": cats, "ok": ok, "note": note}
            if ok:
                ok_n += 1
    dst.write_text(json.dumps({"updated": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
                               "sites": out}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[分类] {ok_n}/{len(sites)} 个站点拿到分类 -> {dst.name}")
    for a, v in out.items():
        if not v["ok"]:
            print(f"[分类] 取不到: {v['name']} ({v['note']})")


if __name__ == "__main__":
    main()
