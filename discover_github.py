#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GitHub 资源"滚雪球"发现器：每天只抓一小批没抓过的配置，把源慢慢积累起来。

规则：
- 每天轮换 8 个仓库、抓 30 个没抓过的配置文件（github_state.json 记录已抓过的）；
- 抓到的点播接口/直播地址累积进 github_merged.json，已存在的只更新"最近一次见到"；
- 连续 3 天测速不过（github_health.json 的 fd 字段，由 check_sources.py 按自然日记录）的源自动删除；
- 30 天没在任何配置里再出现的源也删除，防止仓库过期后一直拖着。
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
REPOS_PER_DAY = 8       # 每天列几个仓库的目录（轮换，避免每天全扫）
CONFIGS_PER_DAY = 30    # 每天实际抓几个没抓过的配置
MAX_ACC = 700           # 累计池上限（超过就淘汰最久没见到的）
MAX_SITES_PER_CFG = 120

NAME_OK = re.compile(r"(config|tvbox|接口|api|box|vod|movie|tv|影视|源|index|main)", re.I)
RELEVANT = re.compile(r"(tvbox|影视|电视|直播|iptv|m3u|源)", re.I)
BAD_PATH = re.compile(r"(package\.json|package-lock|tsconfig|composer\.json|manifest\.json|"
                      r"node_modules/|\.github/|README|LICENSE|CHANGELOG|example|demo|test)", re.I)


def today():
    return time.strftime("%Y-%m-%d")


def load(path, default):
    p = Path(path)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def dump(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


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
            desc = (it.get("description") or "")
            # 关键词过滤：只要 TVBox/影视/直播/IP TV 相关的仓库，
            # 否则会混进 GitHubDaily、reader、logo 包这类纯噪音，白白占掉每天的名额
            if not RELEVANT.search(fn + " " + desc):
                continue
            if fn not in found and it.get("stargazers_count", 0) >= 3:
                found[fn] = {"full_name": fn, "branch": it.get("default_branch") or "main",
                             "stars": it.get("stargazers_count", 0)}
        time.sleep(0.8)
    return found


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
    out.sort(key=lambda c: (c["path"].count("/"), len(c["path"])))
    return out


def fetch_cfg(c):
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
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)     # 去掉 /* */ 注释
    text = re.sub(r",\s*(?=[}\]])", "", text)            # 去掉尾逗号（很多仓库手写配置带这个）
    try:
        cfg = json.loads(text)
    except Exception:
        return None
    if isinstance(cfg, list):
        return {"sites": [x for x in cfg if isinstance(x, dict)]}
    if not isinstance(cfg, dict):
        return None
    if isinstance(cfg.get("sites"), list):
        return cfg
    if cfg.get("api") and cfg.get("name"):
        return {"sites": [cfg]}
    if cfg.get("lives"):
        return {"sites": [], "lives": cfg["lives"]}
    return None


def api_key(api):
    return api.lower().replace("https://", "").replace("http://", "").split("?")[0].rstrip("/")


def main():
    t0 = time.time()
    state = load("github_state.json", {"seen": {}, "repos": {}, "dry": {}})
    acc = load("github_merged.json", {"sites": [], "live_refs": []})
    health = load("github_health.json", {})
    seen = state.get("seen") or {}
    repos_cnt = state.get("repos") or {}
    dry = state.get("dry") or {}

    # 1) 找仓库，按"还没怎么处理过"优先轮换；连着一个配置文件都没有的仓库跳过
    repos = search_repos()
    pool = [r for r in repos.values() if dry.get(r["full_name"], 0) < 2]
    order = sorted(pool, key=lambda r: (repos_cnt.get(r["full_name"], 0), -r["stars"]))
    picked_repos = order[:REPOS_PER_DAY]
    print(f"[发现] 仓库池 {len(repos)} 个（可用 {len(pool)}），本轮轮换 {len(picked_repos)} 个："
          + ", ".join(r["full_name"] for r in picked_repos[:4]) + " ...", flush=True)

    # 2) 只挑没抓过的配置
    cands = []
    per_repo = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(repo_configs, r): r for r in picked_repos}
        for f in as_completed(futs):
            r = futs[f]
            got = 0
            for c in f.result() or []:
                key = f"{c['repo']}:{c['path']}"
                if key in seen:
                    continue
                c["key"] = key
                cands.append(c)
                got += 1
            per_repo[r["full_name"]] = got
            if got == 0:
                dry[r["full_name"]] = dry.get(r["full_name"], 0) + 1
    print(f"[发现] 新配置候选 {len(cands)} 个，取前 {CONFIGS_PER_DAY} 个抓取", flush=True)
    batch = cands[:CONFIGS_PER_DAY]

    # 3) 抓取解析
    cfgs = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(fetch_cfg, c): c for c in batch}
        for f in as_completed(futs):
            cfg = f.result()
            c = futs[f]
            seen[c["key"]] = today()          # 抓到与否都记为"处理过"，避免明天重复
            if cfg:
                cfgs.append(cfg)
    print(f"[发现] 本轮抓到可用配置 {len(cfgs)}/{len(batch)}", flush=True)

    # 4) 合并进累计池
    sites = {(r.get("_gh_key") or api_key(r.get("api", ""))): r
             for r in acc.get("sites", []) if isinstance(r, dict)}
    lives = {r.get("url"): r for r in acc.get("live_refs", []) if isinstance(r, dict) and r.get("url")}
    d = today()
    new_s = new_l = 0
    for cfg in cfgs:
        for s in (cfg.get("sites") or [])[:MAX_SITES_PER_CFG]:
            if not isinstance(s, dict):
                continue
            api = str(s.get("api") or "").strip()
            if not api:
                continue
            k = api_key(api)
            if not k:
                continue
            if k in sites:
                sites[k]["_gh_seen"] = d
            else:
                s = dict(s)
                s["_gh_key"] = k
                s["_gh_added"] = d
                s["_gh_seen"] = d
                sites[k] = s
                new_s += 1
        for lv in cfg.get("lives") or []:
            if not isinstance(lv, dict):
                continue
            urls = []
            if lv.get("url"):
                urls.append((lv.get("name") or lv["url"], lv["url"]))
            for ch in lv.get("channels") or []:
                if isinstance(ch, dict) and ch.get("url"):
                    urls.append((ch.get("name") or ch["url"], ch["url"]))
            for nm, u in urls[:20]:
                if not str(u).startswith("http"):
                    continue
                if u in lives:
                    lives[u]["_gh_seen"] = d
                else:
                    lives[u] = {"name": nm, "url": u, "_gh_added": d, "_gh_seen": d}
                    new_l += 1

    # 5) 淘汰：连续 3 **天** 探活失败 / 30 天没再出现
    # 2026-12-13 改口径：原按"连续 3 次"计数，同一天重跑两次就凑够，单日抖动会误删好源；
    # 现在只认 fd（连续失败天数，由 check_sources.py 按自然日累计）。老记录没有 fd 的一律保留。
    def keep_site(r):
        if int((health.get(r.get("_gh_key") or "") or {}).get("fd") or 0) >= 3:
            return False
        last = r.get("_gh_seen") or r.get("_gh_added") or d
        return (time.mktime(time.strptime(last, "%Y-%m-%d"))
                > time.time() - 30 * 86400)
    before = len(sites)
    sites = {k: v for k, v in sites.items() if keep_site(v)}
    dropped = before - len(sites)

    merged_sites = list(sites.values())
    if len(merged_sites) > MAX_ACC:
        merged_sites.sort(key=lambda r: str(r.get("_gh_seen") or r.get("_gh_added") or ""), reverse=True)
        merged_sites = merged_sites[:MAX_ACC]
    merged = {"name": "GitHub累计发现",
              "sites": merged_sites,
              "live_refs": [v for v in lives.values() if keep_site(v)][:200]}
    dump("github_merged.json", merged)

    state["seen"] = seen
    state["repos"] = {r["full_name"]: repos_cnt.get(r["full_name"], 0) + 1 for r in picked_repos}
    for k, v in repos_cnt.items():
        state["repos"].setdefault(k, v)
    state["dry"] = dry
    dump("github_state.json", state)
    dump("github_found.json", {
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "repos_total": len(repos), "repos_this_round": [r["full_name"] for r in picked_repos],
        "configs_fetched": len(cfgs), "configs_in_batch": len(batch),
        "new_sites": new_s, "new_live": new_l,
        "acc_sites": len(merged["sites"]), "acc_live": len(merged["live_refs"]),
        "dropped_stale": dropped, "health": len(health),
        "processed_total": len(seen),
    })
    print(f"[发现] 新增点播源 {new_s}、直播源 {new_l}；累计 {len(merged['sites'])} / {len(merged['live_refs'])}；"
          f"淘汰失效 {dropped}；本次 {int(time.time()-t0)}s", flush=True)


if __name__ == "__main__":
    main()
