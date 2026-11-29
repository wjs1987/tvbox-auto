#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓每个站点真实分类名（配置里没有分类，必须现场问接口）。

产物 categories.json：
  {"updated": "...", "sites": {"<api>": {"name","cats":[...],"ok":bool,"note":"","src":"class|type|prev"}}}

要点（都是踩过的坑）：
- api 自带 ?ac=list 的，先剥掉旧 ac 再拼，否则 "?ac=list?ac=list" 返回空；
- XML 出口多数没有 <class>，只有每条视频的 <type>，用首页样本分类兜底；
- 部分站 /at/xml/ 走 Cloudflare 会 523，自动回退到 /at/ 的 JSON 出口与 http；
- 本次抓不到就沿用上次成功抓到的分类，避免过滤结果忽好忽坏。
"""
import json, re, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

UA = "okhttp/3.12.0"
TIMEOUT = 12
WORKERS = 10
RETRY = 2


def strip_ac(url: str) -> str:
    base, _, qs = url.partition("?")
    qs = re.sub(r"&*ac=[^&]*", "", qs).strip("&")
    return base + ("?" + qs if qs else "")


def variants(api: str):
    """同一接口的多个可用写法，按优先级排列。"""
    base = strip_ac(api).rstrip("/")
    out = [f"{base}?ac=list"]
    for suffix in ("/at/xml/", "/at/xml", "/at/"):
        if base.endswith(suffix.rstrip("/")) or suffix.strip("/") in base:
            b2 = base[: base.rfind(suffix.strip("/"))].rstrip("/")
            out += [f"{b2}/at/?ac=list", f"{b2}?ac=list"]
            break
    if base.startswith("https://"):
        out += [u.replace("https://", "http://", 1) for u in list(out)]
    seen, uniq = set(), []
    for u in out:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    return uniq


def parse_cats(body: str):
    cats = []
    m = re.search(r'"class"\s*:\s*\[(.*?)\]', body, re.S)
    if m:
        cats += re.findall(r'"type_name"\s*:\s*"([^"]*)"', m.group(1))
    if not cats:
        cats += re.findall(r"<ty[^>]*>([^<]+)</ty>", body)
    src = "class"
    if not cats:
        # XML 没有 class 列表时，用首页视频的 <type> 当分类样本
        cats += re.findall(r"<type>([^<]+)</type>", body)
        src = "type"
    if not cats:
        # JSON 首页视频里的 type_name
        cats += re.findall(r'"type_name"\s*:\s*"([^"]*)"', body)
        src = "type"
    uniq = []
    for c in cats:
        c = c.strip()
        if c and c not in uniq:
            uniq.append(c)
    return uniq, src


def fetch(api: str):
    last = ""
    for url in variants(api):
        for _ in range(RETRY):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                body = urllib.request.urlopen(req, timeout=TIMEOUT).read().decode("utf-8", "ignore")
            except Exception as e:
                last = str(e)[:70]
                time.sleep(0.8)
                continue
            if not body.strip():
                last = "empty"
                continue
            cats, src = parse_cats(body)
            if cats:
                return cats, True, "", src
            last = "no-class"
    return [], False, last, ""


def main():
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    dst = Path(sys.argv[2] if len(sys.argv) > 2 else "categories.json")
    prev = {}
    if dst.exists():
        try:
            prev = json.loads(dst.read_text(encoding="utf-8")).get("sites") or {}
        except Exception:
            prev = {}
    latest = json.loads(src.read_text(encoding="utf-8"))
    sites = [s for s in latest.get("sites") or [] if str(s.get("api", "")).startswith("http")]
    out, ok_n, reuse = {}, 0, 0
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {ex.submit(fetch, s["api"]): s for s in sites}
        for fu in as_completed(futs):
            s = futs[fu]
            cats, ok, note, how = fu.result()
            if not ok:
                old = prev.get(s["api"]) or {}
                if old.get("cats"):
                    cats, ok, how = old["cats"], True, "prev"
                    reuse += 1
            out[s["api"]] = {"name": s.get("name"), "cats": cats, "ok": ok,
                             "note": note, "src": how}
            if ok:
                ok_n += 1
    dst.write_text(json.dumps({"updated": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
                               "sites": out}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[分类] {ok_n}/{len(sites)} 个站点拿到分类（其中沿用上次 {reuse} 个）-> {dst.name}")
    for a, v in out.items():
        if not v["ok"]:
            print(f"[分类] 取不到: {v['name']} ({v['note']})")


if __name__ == "__main__":
    main()
