#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""源名单登记表（GitHub 侧唯一权威名单）。

文件：registry.json
  {
    "updated": "...",
    "excluded_cap": 1000,
    "sites": { "<规范化api>": {...} },
    "excluded": ["<规范化api>", ...]      # 先进先出，超上限淘汰最早录入的
  }

每个站点：
  name / api / key / type
  first_seen / last_seen           首次/最近一次被搜到（YYYY-MM-DD）
  gh:    {alive, ms, play, count, checked}         GitHub 机房侧检测结果
  home:  {speed, tested, ok, fails, note}          手机家宽实测结果（KB/s）
  status: new（新发现未家宽实测）/ ok（家宽实测可用）/ excluded（已排除）
  reason / excluded_at

子命令：
  --apply <home_results.json>   应用手机回传的实测结果（状态流转 + 排除 + FIFO 淘汰）
  --sync                        用 candidates.json（爬取结果）更新/新增名单
  --queue                       生成 test_queue.json（手机当天要测的名单）
  --stats                       打印统计
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

REG = Path("registry.json")
CAND = Path("candidates.json")
QUEUE = Path("test_queue.json")
LATEST = Path("latest.json")
EXCLUDED_CAP = 1000

# 每天给手机的名额：在册站点（当前配置里）全测 + 新源若干
ACTIVE_PER_DAY = 90   # 覆盖配置里全部站点：速度排序要求每个站每天都有当天数据，否则会拿旧速度排
NEW_PER_DAY = 20
MAX_FAILS = 2          # 家宽连续失败几次判死（进排除名单）


def norm_api(u: str) -> str:
    u = (u or "").strip().lower()
    u = re.sub(r"^https?://", "", u)
    host_path = u.split("?")[0]
    return re.sub(r"/+$", "", host_path)


def today() -> str:
    return time.strftime("%Y-%m-%d")


def load() -> dict:
    if REG.exists():
        try:
            d = json.loads(REG.read_text(encoding="utf-8"))
            d.setdefault("sites", {})
            d.setdefault("excluded", [])
            return d
        except Exception as e:
            print("[registry] 读取失败，重建: %s" % e)
    return {"updated": "", "excluded_cap": EXCLUDED_CAP, "sites": {}, "excluded": []}


def save(d: dict) -> None:
    d["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    d["excluded_cap"] = EXCLUDED_CAP
    REG.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _entry(d: dict, api: str, name: str = "", **kw) -> dict:
    k = norm_api(api)
    e = d["sites"].get(k)
    if not e:
        e = {"api": api.strip(), "name": name.strip(), "first_seen": today(),
             "last_seen": today(), "status": "new", "gh": {}, "home": {},
             "key": "", "type": None}
        d["sites"][k] = e
        return e
    if name and not e.get("name"):
        e["name"] = name.strip()
    return e


def cfg_apis() -> set:
    """当前线上配置里实际挂着的站点 api（规范化），用于判断"在册/待收录"。"""
    out = set()
    if LATEST.exists():
        try:
            latest = json.loads(LATEST.read_text(encoding="utf-8"))
            for s in latest.get("sites") or []:
                if str(s.get("api", "")).startswith("http"):
                    out.add(norm_api(s.get("api")))
        except Exception as e:
            print("[registry] latest.json 读取失败: %s" % e)
    return out


def apply_results(d: dict, path: Path) -> None:
    if not path.exists():
        print("[registry] 没有 %s，跳过" % path)
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("results") or []
    now = today()
    run_day = str(data.get("updated") or "")[:10]
    ok_n = bad_n = new_ex = revived = 0
    for r in items:
        api = r.get("api") or ""
        if not api:
            continue
        e = _entry(d, api, r.get("name") or "")
        home = e.setdefault("home", {})
        if home.get("applied") == run_day:      # 同一份结果重复应用（workflow 重跑）不重复计数
            continue
        home["applied"] = run_day
        home["tested"] = now
        if r.get("ok"):
            home["speed"] = float(r.get("speed") or 0)
            home["ok"] = True
            home["fails"] = 0
            home["note"] = r.get("note") or ""
            key = norm_api(api)
            if e.get("status") == "excluded":
                # 复活：实测恢复可用就移出排除名单，让名单只是“当前观测”，不是永久判决
                if key in d["excluded"]:
                    d["excluded"].remove(key)
                e["status"] = "ok"
                e.pop("reason", None)
                e.pop("excluded_at", None)
                revived += 1
            else:
                e["status"] = "ok"
            ok_n += 1
        else:
            home["ok"] = False
            home["fails"] = int(home.get("fails") or 0) + 1
            home["note"] = r.get("note") or "fail"
            if home["fails"] >= MAX_FAILS and e.get("status") != "excluded":
                e["status"] = "excluded"
                e["reason"] = "home-fail:%s" % home["note"]
                e["excluded_at"] = now
                d["excluded"].append(norm_api(api))
                new_ex += 1
            bad_n += 1
    # 排除名单 FIFO：超过上限先淘汰最早录入的
    d["excluded"] = [k for k in d["excluded"] if k in d["sites"]]
    while len(d["excluded"]) > EXCLUDED_CAP:
        k = d["excluded"].pop(0)
        if k in d["sites"]:
            d["sites"].pop(k, None)
            print("[registry] 排除名单满 %d，淘汰最早: %s" % (EXCLUDED_CAP, k))
    save(d)
    print("[registry] 应用手机结果 %d 条：可用 %d / 失败 %d / 新排除 %d / 复活 %d；排除名单 %d 条"
          % (len(items), ok_n, bad_n, new_ex, revived, len(d["excluded"])))


def sync(d: dict, path: Path) -> None:
    if not path.exists():
        print("[registry] 没有 %s，跳过" % path)
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    now = today()
    added = updated = 0
    for s in data.get("sites") or []:
        api = s.get("api") or ""
        if not api.startswith("http"):
            continue
        existed = norm_api(api) in d["sites"]
        e = _entry(d, api, s.get("name") or "")
        if not existed:
            added += 1
        e["name"] = s.get("name") or e.get("name") or api
        e["key"] = s.get("key") or e.get("key") or ""
        e["type"] = s.get("type")
        e["last_seen"] = now
        gh = e.setdefault("gh", {})
        gh["checked"] = now
        if s.get("alive"):
            gh.update({"alive": True, "ms": s.get("ms"), "play": s.get("play"),
                       "count": s.get("count"), "count_server": s.get("count_server")})
            if e.get("status") == "new":
                pass
        else:
            gh.update({"alive": False, "play": False, "count": 0,
                       "note": s.get("note") or "gh-fail"})
        updated += 1
    # GitHub 侧连续不可达也纳入排除（避免每天白白占名额）
    for k, e in d["sites"].items():
        gh = e.get("gh") or {}
        if e.get("status") == "new" and gh.get("alive") is False:
            e["gh_fails"] = int(e.get("gh_fails") or 0) + 1
            if e["gh_fails"] >= 5:
                e["status"] = "excluded"
                e["reason"] = "gh-unreachable"
                e["excluded_at"] = now
                if k not in d["excluded"]:
                    d["excluded"].append(k)
    # 实测可用但还没选进配置的源，退回"新源"队列继续竞争；
    # 否则它们测过一次就被遗忘，永远进不了配置。
    cfg = cfg_apis()
    demoted = 0
    for k, e in d["sites"].items():
        if e.get("status") == "ok" and k not in cfg and not (e.get("home") or {}).get("fails"):
            e["status"] = "new"
            demoted += 1
    if demoted:
        print("[registry] %d 个实测可用但未入配置的源退回新源队列" % demoted)
    d["excluded"] = [k for k in d["excluded"] if k in d["sites"]]
    while len(d["excluded"]) > EXCLUDED_CAP:
        k = d["excluded"].pop(0)
        d["sites"].pop(k, None)
    save(d)
    print("[registry] 同步爬取结果 %d 条（新增 %d）；名单总量 %d，排除 %d"
          % (updated, added, len(d["sites"]), len(d["excluded"])))


def build_queue(d: dict, active_n: int, new_n: int) -> None:
    in_cfg = []
    if LATEST.exists():
        try:
            latest = json.loads(LATEST.read_text(encoding="utf-8"))
            in_cfg = [norm_api(s.get("api","")) for s in latest.get("sites") or []
                      if str(s.get("api","")).startswith("http")]
        except Exception as e:
            print("[registry] latest.json 读取失败: %s" % e)

    items = []
    seen = set()

    # 1) 当前配置内的站点：全部复测（按上次家宽速度从慢到快优先，尽量把可疑的先测）
    cfg_sites = []
    for k in set(in_cfg):
        e = d["sites"].get(k)
        if not e or e.get("status") == "excluded":
            continue
        cfg_sites.append((float((e.get("home") or {}).get("speed") or 0), k, e))
    cfg_sites.sort(key=lambda x: x[0])       # 慢的先测，快源留到后面
    for _, k, e in cfg_sites[:active_n]:
        items.append({"name": e.get("name") or e.get("api"), "api": e.get("api"),
                      "kind": "active", "key": e.get("key") or ""})
        seen.add(k)

    # 2) 新源/待复测源：GitHub 侧存活的，先测“失败过一次、还没成功过”的（观察区复测），
    #    再测从没测过的。否则进过观察区的源永远排不上队，等于变相永久黑名单。
    news = [(-(1 if (e.get("home") or {}).get("ok") else 0),
             -(1 if int((e.get("home") or {}).get("fails") or 0) >= 1 else 0),
             -int((e.get("gh") or {}).get("count") or 0), k, e)
            for k, e in d["sites"].items()
            if e.get("status") == "new" and k not in seen
            and (e.get("gh") or {}).get("alive") is True
            and int((e.get("home") or {}).get("fails") or 0) < MAX_FAILS]
    news.sort(key=lambda x: (x[0], x[1], x[2]))
    for _, _, _, k, e in news[:new_n]:
        items.append({"name": e.get("name") or e.get("api"), "api": e.get("api"),
                      "kind": "new", "key": e.get("key") or ""})
        seen.add(k)

    out = {"updated": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
           "active_total": sum(1 for i in items if i["kind"] == "active"),
           "new_total": sum(1 for i in items if i["kind"] == "new"),
           "items": items}
    QUEUE.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("[registry] 生成 test_queue.json：在册 %d + 新源 %d = %d 条"
          % (out["active_total"], out["new_total"], len(items)))


def stats(d: dict) -> None:
    from collections import Counter
    c = Counter(e.get("status") for e in d["sites"].values())
    tested = sum(1 for e in d["sites"].values() if (e.get("home") or {}).get("tested"))
    print("[registry] 站点 %d：new %d / ok %d / excluded %d；家宽已测 %d；排除名单 %d/%d"
          % (len(d["sites"]), c.get("new", 0), c.get("ok", 0), c.get("excluded", 0),
             tested, len(d["excluded"]), EXCLUDED_CAP))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", metavar="RESULTS", help="应用手机回传的 home_results.json")
    ap.add_argument("--sync", action="store_true", help="用 candidates.json 更新名单")
    ap.add_argument("--queue", action="store_true", help="生成 test_queue.json")
    ap.add_argument("--active", type=int, default=ACTIVE_PER_DAY)
    ap.add_argument("--new", type=int, default=NEW_PER_DAY)
    ap.add_argument("--stats", action="store_true")
    args = ap.parse_args()

    d = load()
    if args.apply:
        apply_results(d, Path(args.apply))
    if args.sync:
        sync(d, CAND)
    if args.queue:
        build_queue(d, args.active, args.new)
        save(d)
    if args.stats or not any([args.apply, args.sync, args.queue]):
        stats(d)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
