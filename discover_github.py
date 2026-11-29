#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 GitHub 自动发现 TVBox 资源（点播配置 + 直播源），生成候选池供 check_sources.py 爬取。
思路：按关键词搜仓库 → 列每个仓库里的配置文件 → 只挑"像主配置"的文件进池，
避免把几万个 json 全拖进来导致每日流水线跑不完。
输出：sources_pool_full.json（原 sources_pool.json + GitHub 发现）
      github_found.json（发现明细，便于排查）
"""
import json
import os
import re
import ssl
import sys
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
MAX_REPOS = 60          # 每天检查的仓库数（按 star 排序）
MAX_CONFIGS = 150       # 每天新增进池的配置数（控制流水线时长）
MIN_STARS = 3

NAME_OK = re.compile(r"(config|tvbox|接口|api|box|vod|movie|tv|影视|源|index|main)", re.I)
BAD_PATH = re.compile(r"(package\.json|package-lock|tsconfig|composer\.json|manifest\.json|"
                      r"node_modules/|\.github/|README|LICENSE|CHANGELOG|example|demo|test)", re.I)


def get(url, raw=False, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                "Authorization": "token " + TOKEN if TOKEN else "",
                "User-Agent": "tvbox-discover",
                "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json",
            })
            with urllib.request.urlopen(req, timeout=25, context=CTX) as r:
                body = r.read()
                return body.decode("utf-8", "replace") if raw else json.loads(body)
        except urllib.error.HTTPError as e:
            if e.code in (403, 429):
                time.sleep(5 + i * 4)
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
        r = get(url) or {}
        for it in r.get("items") or []:
            fn = it["full_name"]
            if fn in found or it.get("stargazers_count", 0) < MIN_STARS:
                continue
            found[fn] = {
                "full_name": fn,
                "branch": it.get("default_branch") or "main",
                "stars": it.get("stargazers_count", 0),
            }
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
        if size > 800_000 or BAD_PATH.search(p):
            continue
        if not p.lower().endswith(".json"):
            continue
        fname = p.rsplit("/", 1)[-1]
        if not NAME_OK.search(fname):
            continue
        depth = p.count("/")
        if depth > 4:
            continue
        out.append({
            "repo": fn, "path": p, "size": size, "stars": repo["stars"],
            "url": f"https://raw.githubusercontent.com/{fn}/{br}/{urllib.parse.quote(p)}",
        })
    out.sort(key=lambda c: (-c["stars"], c["path"].count("/"), len(c["path"])))
    return out


def fetch_json(url, tries=2, timeout=8):
    """拿回配置文本并解析；解析不出但确实是 JSON 对象的，包装成单站配置。"""
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "tvbox-discover"},
                                         )
            with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
                if r.status != 200:
                    return None
                body = r.read(1_200_000).decode("utf-8", "replace")
        except Exception:
            time.sleep(1)
            continue
        t = body.lstrip("\ufeff")
        t = re.sub(r"^\s*//.*$", "", t, flags=re.M)
        try:
            cfg = json.loads(t)
        except Exception:
            return None
        if not isinstance(cfg, dict):
            return None
        if isinstance(cfg.get("sites"), list):
            return cfg
        if cfg.get("api") and cfg.get("name"):
            return {"sites": [cfg]}      # 仓库里按"一站一文件"放的配置
        return {"sites": [], "lives": cfg.get("lives") or []} if cfg.get("lives") else None


def verify(cands):
    """只留真能打开的配置，避免每天把 404 的旧仓库塞进池里白跑一遍。"""
    good, single = [], 0
    with ThreadPoolExecutor(max_workers=16) as ex:
        futs = {ex.submit(fetch_json, c["url"]): c for c in cands}
        for f in as_completed(futs):
            c = futs[f]
            cfg = f.result()
            if not cfg:
                continue
            if len(cfg.get("sites") or []) == 1 and cfg["sites"][0].get("api"):
                single += 1
                c = dict(c, single=True)
            good.append(c)
    return good, single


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
            cand += f.result() or []
    print(f"[发现] 配置候选文件 {len(cand)} 个", flush=True)

    seen = set(old)
    ranked = [c for c in cand if c["url"] not in seen]
    shortlist = ranked[:MAX_CONFIGS * 2]
    print(f"[发现] 抽查可达性 {len(shortlist)} 个配置 ...", flush=True)
    good, single = verify(shortlist)
    good.sort(key=lambda c: (-c["stars"], c["path"].count("/"), len(c["path"])))
    picked = good[:MAX_CONFIGS]
    print(f"[发现] 可达 {len(good)} 个（其中单站配置 {single} 个），入池 {len(picked)} 个", flush=True)

    pool = old + [c["url"] for c in picked]
    Path("sources_pool_full.json").write_text(
        json.dumps({"urls": pool}, ensure_ascii=False, indent=1), encoding="utf-8")
    Path("github_found.json").write_text(
        json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "repos": len(repos), "candidates": len(cand), "picked": picked},
                   ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[发现] 新增进池 {len(picked)} 个（合计 {len(pool)}），耗时 {int(time.time()-t0)}s", flush=True)
    for c in picked[:5]:
        print(f"   + {c['repo']} :: {c['path']}", flush=True)


if __name__ == "__main__":
    main()
