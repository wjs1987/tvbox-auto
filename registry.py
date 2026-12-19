#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""源名单登记表（GitHub 侧唯一权威名单）。

文件：registry.json
  {
    "updated": "...",
    "excluded_cap": 2000,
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
EXCLUDED_CAP = 2000

# 每天给手机的名额：在册站点（当前配置里）全测 + 新源若干
ACTIVE_PER_DAY = 20   # 只测"头部 20"（按上次家宽实测从快到慢）。其余名额给新源/轮换。
NEW_PER_DAY = 3       # 新搜出来的源（每天消化 3 个积压；清空后名额自动让给轮换）
ROT_PER_DAY = 2       # 轮换复测：从第 21 名往后按天轮着选。
REVIVE_PER_DAY = 1    # 死站复活：每天从排除池捞 1 个"最久没验证"的复测，活了自动复活。
# 每天总量 = 25 条：20 头部 + 3 新源 + 2 轮换（新源不足时名额自动让给轮换）。
# 在册可测 49 + 新源待测 ~60 = 109 个源，≈20 天跑完一遍（用户要求"半个月到一个月"即可）。
# 有效期 KEEP_OK_DAYS 放到 25 天，覆盖轮转周期，避免还没轮到就被判过期隐藏。
# 时间代价：25 条 ≈ 3.5~4 分钟（原 40 条 ≈ 6~7 分钟）。
                      # 必不可少的补丁：只测头部会让被 hide 的慢站永远没有新数据、永远无法恢复。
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
        # 只从"排除队列"里退场，站点记录保留：删记录等于永久遗忘，和"不要黑名单"相冲突。
        k = d["excluded"].pop(0)
        print("[registry] 排除队列满 %d，最早一条退队（站点记录保留）: %s" % (EXCLUDED_CAP, k))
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


def build_queue(d: dict, active_n: int, new_n: int, rot_n: int = 0, revive_n: int = 0) -> None:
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

    # 头部 20 必须按"和配置同样的口径"选，否则选出来的不是用户看到的前 20。
    # registry 的 home 只有 speed/ok，没有 min，所以优先读 home_speed_rank.json 的 min。
    rank_v = {}
    RANK = Path("home_speed_rank.retired")   # 2026-12-19 手机测速下线：文件不再产出，此分支只留兜底
    if RANK.exists():
        try:
            for r in (json.loads(RANK.read_text(encoding="utf-8")).get("rank") or []):
                a = norm_api(r.get("api", ""))
                m = float(r.get("min") or 0) or float(r.get("speed") or 0)
                if a and m > 0:
                    rank_v[a] = m
        except Exception as e:
            print("[registry] 读 home_speed_rank 失败: %s" % e)

    # 1) 头部：按上次实测的最差分片速度从快到慢取前 active_n（2026-12-06 改：原先按"慢的先测"取 50+，
    #    但那等于每天把魔屏耗在长尾上；头部才决定用户点进去看的第一名。）
    cfg_sites = []
    for k in set(in_cfg):
        e = d["sites"].get(k)
        if not e or e.get("status") == "excluded":
            continue
        cfg_sites.append((float(rank_v.get(k) or (e.get("home") or {}).get("speed") or 0), k, e))
    cfg_sites.sort(key=lambda x: -x[0])      # 快的在前
    for _, k, e in cfg_sites[:active_n]:
        items.append({"name": e.get("name") or e.get("api"), "api": e.get("api"),
                      "kind": "active", "key": e.get("key") or ""})
        seen.add(k)

    # 先算新源积压量：新源不够 5 个时，空出来的名额自动转给轮换（总条数恒定，不浪费）。
    _pre_news = [k for k, e in d["sites"].items()
                 if e.get("status") == "new"
                 and (e.get("gh") or {}).get("alive") is True
                 and int((e.get("home") or {}).get("fails") or 0) < MAX_FAILS
                 and norm_api(e.get("api", "")) not in seen]
    rot_n = rot_n + max(0, new_n - len(_pre_news))

    # 2) 轮换复测：第 21 名往后的站按天轮着取 rot_n 个。没有这一档，被 hide 的慢站
    #    永远排不进队列、永远拿不到新数据，"hide 可恢复"就成了空话。
    rest = [(float(rank_v.get(k) or (e.get("home") or {}).get("speed") or 0), k, e) for _, k, e in cfg_sites[active_n:]]
    rest.sort(key=lambda x: (0 if not ((x[2].get("home") or {}).get("ok")) else 1, x[0], x[1]))
    if rest and rot_n > 0:
        day = int(time.strftime("%j"))          # 一年中的第几天，用来做轮换偏移
        off = (day * rot_n) % len(rest)
        for i in range(min(rot_n, len(rest))):
            _, k, e = rest[(off + i) % len(rest)]
            items.append({"name": e.get("name") or e.get("api"), "api": e.get("api"),
                          "kind": "rot", "key": e.get("key") or ""})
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

    # 5) 死站复活：每天捞 revive_n 个"最久没验证（excluded_at 最早）"的排除站复测一次。
    #    排除只是"当前观测"，不是永久判决：apply_results() 里实测 ok 会把它移出 excluded、status 回 ok。
    #    只挑 GitHub 侧仍存活的（gh.alive=True），彻底死掉的没必要占名额。
    if revive_n > 0:
        _rv = [(e.get("excluded_at") or "", k, e) for k, e in d["sites"].items()
               if e.get("status") == "excluded" and k not in seen
               and (e.get("gh") or {}).get("alive") is True]
        _rv.sort(key=lambda x: (x[0], x[1]))
        for _, k, e in _rv[:revive_n]:
            items.append({"name": e.get("name") or e.get("api"), "api": e.get("api"),
                          "kind": "revive", "key": e.get("key") or ""})
            seen.add(k)

    out = {"updated": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
           "active_total": sum(1 for i in items if i["kind"] == "active"),
           "new_total": sum(1 for i in items if i["kind"] == "new"),
           "rot_total": sum(1 for i in items if i["kind"] == "rot"),
           "revive_total": sum(1 for i in items if i["kind"] == "revive"),
           "items": items}
    QUEUE.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("[registry] 生成 test_queue.json：头部 %d + 新源 %d + 轮换 %d + 复活 %d = %d 条"
          % (out["active_total"], out["new_total"], out["rot_total"], out["revive_total"], len(items)))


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
    ap.add_argument("--rot", type=int, default=ROT_PER_DAY)
    ap.add_argument("--revive", type=int, default=REVIVE_PER_DAY)
    ap.add_argument("--stats", action="store_true")
    args = ap.parse_args()

    d = load()
    if args.apply:
        apply_results(d, Path(args.apply))
    if args.sync:
        sync(d, CAND)
    if args.queue:
        build_queue(d, args.active, args.new, args.rot, args.revive)
        save(d)
    if args.stats or not any([args.apply, args.sync, args.queue]):
        stats(d)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
