#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 GitHub 搜索 TVBox 资源仓库（点播配置 + 直播源），抓下来合并成 github_merged.json。
为什么走 contents API 而不是 raw 直链：raw.githubusercontent / jsDelivr 在批量拉取时会被限流，
实测 147 个配置只有 4 个能拿到；走带 token 的 contents API 稳定得多（每小时 5000 次）。
"""
import base64
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

TOKEN = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

QUERIES = [
    "tvbox in:name,description,readme",
    "tvbox config in:name,description,readme",
    "tvbox 接口 in:name,description,readme",
    "影视仓 配置 in:name,description,readme",
    "直播源 m3u in:name,description,readme",
    "tvbox live in:name,description,readme",
    "topic:tvbox",
    "topic:tvbox-config",
]
MAX_REPOS = 60
MAX_CONFIGS = 150
MAX_SITES = 800
MIN_STARS = 3

NAME_OK = re.compile(r"(config|tvbox|接口|api|box|vod|movie|tv|影视|源|index|main)", re.I)
BAD_PATH = re.compile(r"(package\.json|package-lock|tsconfig|composer\.json|manifest\.json|"
                      r"node_modules/|\.github/|README|LICENSE|CHANGELOG|example|demo|test)", re.I)


def get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                "Authorization": "token " + TOKEN if TOKEN else "",
                "User-Agent": "tvbox-discover",
                "Accept": "application/vnd.github+json",
            })
            with urllib.request.urlopen(req, timeout=25, context=CTX) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (403, 429):
                time.sleep(6 + i * 5)
                continue
            return None
        except Exception:
            time.sleep(2)
    return None


def search_repos():
    found = {}
    for q in QUERIES:
        url = ("https://api.github.com/search/repositories?q=" + urllib.parse.quote(q)
               + "&sort=stars&order=desc&per_page=50&page=1")
        for it in (get(url) or {}).get("items") or []:
            fn = it["full_name"]
            if fn in found or it.get("stargazers_count", 0) < MIN_STARS:
                continue
            found[fn] = {"full_name": fn, "branch": it.get("default_branch") or "main",
                         "stars": it.get("stargazers_count", 0)}
        time.sleep(0.8)
    return sorted(found.values(), key=lambda r: -r["stars"])[:MAX_REPOS]


def repo_configs(repo):
    fn, br = repo["full_name"], repo["branch"]
    tree = get(f"https://api.github.com/repos/{fn}/git/trees/{br}?recursive=1") or {}
    out = []
    for b in tree.get("tree") or []:
        if b.get("type") != "blob":
            continue
        p, size = b["path"], b.get("size") or 0
        if size > 800_000 or size < 200 or BAD_PATH.search(p) or not p.lower().endswith(".json"):
            continue
        if not NAME_OK.search(p.rsplit("/", 1)[-1]) or p.count("/") > 4:
            continue
        out.append({"repo": fn, "branch": br, "path": p, "size": size, "stars": repo["stars"]})
    out.sort(key=lambda c: (-c["stars"], c["path"].count("/"), len(c["path"])))
    return out


def fetch_cfg(c):
    """用 contents API 拿配置（base64），比 raw 直链稳定。"""
    u = (f"https://api.github.com/repos/{c['repo']}/contents/"
         + urllib.parse.quote(c["path"]) + f"?ref={c['branch']}")
    r = get(u, tries=2)
    if not r or r.get("encoding") != "base64":
        return None
    try:
        text = base64.b64decode(r["content"]).decode("utf-8", "replace")
    except Exception:
        return None
    text = re.sub(r"^\s*//.*$", "", text.lstrip("\ufeff"), flags=re.M)
    try:
        cfg = json.loads(text)
    except Exception:
        return None
    if not isinstance(cfg, dict):
        return None
    if isinstance(cfg.get("sites"), list):
        return cfg
    if cfg.get("api") and cfg.get("name"):
        return {"sites": [cfg]}
    if cfg.get("lives"):
        return {"sites": [], "lives": cfg["lives"]}
    return None


def main():
    t0 = time.time()
    base = Path("sources_pool.json")
    old = []
    if base.exists():
        d = json.loads(base.read_text(encoding="utf-8"))
        old = [u for u in (d if isinstance(d, list) else d.get("urls", []))
               if isinstance(u, str) and u.startswith("http")]
    print(f"[发现] 原始池 {len(old)} 个聚合配置站", flush=True)

    repos = search_repos()
    print(f"[发现] 命中仓库 {len(repos)} 个（按 star 取前 {MAX_REPOS}）", flush=True)

    cand = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(repo_configs, r): r for r in repos}
        for f in as_completed(futs):
            if f.result():
                cand += f.result()
    print(f"[发现] 配置候选文件 {len(cand)} 个", flush=True)

    short = cand[:MAX_CONFIGS * 2]
    print(f"[发现] 用 contents API 抓取 {len(short)} 个 ...", flush=True)
    cfgs, ok = [], 0
    with ThreadPoolExecutor(max_workers=5) as ex:
        futs = {ex.submit(fetch_cfg, c): c for c in short}
        for f in as_completed(futs):
            cfg = f.result()
            if cfg:
                ok += 1
                cfgs.append((futs[f], cfg))
    print(f"[发现] 抓到 {ok} 个可用配置", flush=True)

    sites, lives = {}, {}
    for c, cfg in cfgs:
        for s in cfg.get("sites") or []:
            if not isinstance(s, dict):
                continue
            api = str(s.get("api") or "").strip()
            if not api:
                continue
            k = api.lower().replace("https://", "").replace("http://", "").split("?")[0].rstrip("/")
            if k and k not in sites:
                sites[k] = s
        for lv in cfg.get("lives") or []:
            if isinstance(lv, dict):
                if lv.get("url"):
                    lives[lv["url"]] = lv.get("name") or lv["url"]
                for ch in lv.get("channels") or []:
                    if isinstance(ch, dict) and ch.get("url"):
                        lives[ch["url"]] = ch.get("name") or ch["url"]

    merged = {
        "name": "GitHub每日发现",
        "sites": list(sites.values())[:MAX_SITES],
        "live_refs": [{"name": v, "url": k} for k, v in list(lives.items())[:200] if k.startswith("http")],
    }
    Path("github_merged.json").write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
    Path("sources_pool_full.json").write_text(json.dumps({"urls": old}, ensure_ascii=False), encoding="utf-8")
    Path("github_found.json").write_text(json.dumps({
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "repos": len(repos), "candidates": len(cand), "fetched": ok,
        "sites": len(merged["sites"]), "live_refs": len(merged["live_refs"]),
        "from": [{"repo": c["repo"], "path": c["path"]} for c, _ in cfgs][:300],
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[发现] 合并入 github_merged.json：点播源 {len(merged['sites'])} 个，"
          f"直播源 {len(merged['live_refs'])} 个，耗时 {int(time.time()-t0)}s", flush=True)


if __name__ == "__main__":
    main()
