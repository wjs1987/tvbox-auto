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


def parse_classes(body: str):
    """从 class 块里抽出 (type_id, type_name) 对；顺带识别父类（被条目的 type_id_1 引用的 id）。"""
    classes, parents = [], set()
    m = re.search(r'"class"\s*:\s*\[(.*?)\]', body, re.S)
    if m:
        block = m.group(1)
        pairs = re.findall(r'"type_id"\s*:\s*"?(\d+)"?[^}]*?"type_name"\s*:\s*"([^"]*)"', block)
        if not pairs:
            pairs = [(i, n) for n, i in re.findall(
                r'"type_name"\s*:\s*"([^"]*)"[^}]*?"type_id"\s*:\s*"?(\d+)"?', block)]
        classes = [{"id": int(i), "name": n.strip()} for i, n in pairs if n.strip()]
    for pid in re.findall(r'"type_id_1"\s*:\s*"?(\d+)"?', body):
        if int(pid) > 0:
            parents.add(int(pid))
    return classes, parents


def parse_cats(body: str):
    classes, parents = parse_classes(body)
    cats = [c["name"] for c in classes]
    if not cats:
        cats = re.findall(r'<ty[^>]*>([^<]+)</ty>', body)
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
    return uniq, src, classes, parents



def fetch_parents(api: str):
    """class 里没带父类线索时，抽一页真实条目，用 type_id_1 反推容器类。

    判定：某 id 被条目的 type_id_1 引用、却从未作为条目自己的 type_id 出现 → 它是父类（点进去必然 0 条）。
    """
    base = strip_ac(api).rstrip("/")
    urls = [f"{base}?ac=detail&pg=1"]
    if "/at/xml" in base:
        b2 = base[: base.rfind("/at/")].rstrip("/")
        urls.insert(0, f"{b2}/at/?ac=detail&pg=1")
    seen_t1, seen_t = set(), set()
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            body = urllib.request.urlopen(req, timeout=TIMEOUT).read().decode("utf-8", "ignore")
        except Exception:
            continue
        for t, t1 in re.findall(r'"type_id"\s*:\s*"?(\d+)"?[^}]*?"type_id_1"\s*:\s*"?(\d+)"?', body):
            seen_t.add(int(t))
            if int(t1) > 0:
                seen_t1.add(int(t1))
        if seen_t1:
            break
    if not seen_t1:
        return set()
    return {i for i in seen_t1 if i not in seen_t}


def probe_totals(api: str, ids, workers: int = 4):
    """直接问接口"这个分类有多少条"，返回 {id: total}；问不到的不返回（不据此判定）。

    这是唯一可靠的“空分类”判据：父容器 id 查出来 total=0，个别父类（如短剧汇总）其实有货，
    靠结构猜会误删，所以一律以接口返回的 total 为准。
    """
    base = strip_ac(api).rstrip("/")
    urls = [f"{base}?ac=list&t={{t}}&pg=1"]
    if "/at/xml" in base:
        b2 = base[: base.rfind("/at/")].rstrip("/")
        urls.append(f"{b2}/at/?ac=list&t={{t}}&pg=1")

    def one(tid):
        for u in urls:
            try:
                req = urllib.request.Request(u.format(t=tid), headers={"User-Agent": UA})
                body = urllib.request.urlopen(req, timeout=TIMEOUT).read().decode("utf-8", "ignore")
            except Exception:
                continue
            m = re.search(r'"total"\s*:\s*"?(\d+)"?', body)
            if m:
                return tid, int(m.group(1))
        return tid, None

    out = {}
    ids = [i for i in ids if str(i).isdigit() or isinstance(i, int)]
    if not ids:
        return out
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for tid, total in ex.map(one, ids):
            if total is not None:
                out[int(tid)] = total
    return out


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
            cats, src, classes, parents = parse_cats(body)
            if cats:
                if classes and not parents:
                    parents = fetch_parents(api)
                if classes:
                    # 以接口 total 为准剔除空分类：父容器/无影片的分类点进去就是空白 tab
                    totals = probe_totals(api, [c["id"] for c in classes])
                    empty = {i for i, t in totals.items() if t == 0}
                    if len(empty) > 0 and len(classes) - len(empty) >= 2:
                        parents = set(parents) | empty
                return cats, True, "", src, classes, parents
            last = "no-class"
    return [], False, last, "", [], set()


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
            cats, ok, note, how, classes, parents = fu.result()
            if not ok:
                old = prev.get(s["api"]) or {}
                if old.get("cats"):
                    cats, ok, how = old["cats"], True, "prev"
                    classes, parents = old.get("classes") or [], set(old.get("parents") or [])
                    reuse += 1
            out[s["api"]] = {"name": s.get("name"), "cats": cats, "ok": ok,
                             "note": note, "src": how,
                             "classes": classes, "parents": sorted(parents)}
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
