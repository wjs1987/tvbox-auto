#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""可见性对账（2026-12-16 新增）：hide 必须是"可解释的"，不允许无依据地一直藏着。

为什么需要
- hide 会被逐轮继承：某个站上个月被速度闸门隐藏过，速度闸门的记录（speed_state）后来
  被重算清掉，但站点对象上的 `hide:1` 还留着，于是这个站就**永久隐身**了。
  2026-12-16 实测：116 个纯接口站里 53 个不做展示，其中只有 6 个能对上"同库重复"，
  其余 47 个在任何一个闸门里都查不到依据——纯粹是历史残留。
- 拔掉爬虫站后名单本来就薄，再白藏 47 个等于把能用的站关掉一半。

口径（规则化，不认站名、不写黑名单）
1. 有依据的隐藏一律保留：
   - `speed_state.json` 的 hidden（连续探活失败）；
   - `dedupe_state.json` 的 hidden（同库重复入口）；
   - `site_gate.json` 判 dead / suspect；
   - 同一接口（canon 相同）在名单里出现多次时，只留第一个可见（与速度闸门同口径）。
2. 对不上任何依据的 hide → 现场轻探活一次（一次 `ac=list`）：
   - 拿得到内容 → 取消 hide，打印 `[恢复]`；
   - 拿不到 → 保留 hide，并补记进 `speed_state.json` 的 hidden，
     让它从此有"依据"、也能被速度闸门在探活转好时自动放出来。
3. 直播（live.txt）不参与，本脚本只碰 latest.json 的 sites。

用法: python visibility_reconcile.py latest.json speed_state.json dedupe_state.json site_gate.json
"""
import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

UA = "okhttp/3.12.0"
TIMEOUT = 10
WORKERS = 10


def canon(api: str) -> str:
    u = str(api or "").strip().lower()
    u = re.sub(r"^https?://", "", u)
    u = u.split("?")[0].split("#")[0]
    host, _, path = u.partition("/")
    return host + "/" + "/".join(x for x in path.split("/") if x)


def strip_at(c: str) -> str:
    return re.sub(r"/at/(xml|json|sea)?$", "", c).rstrip("/")


def load(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def probe(api: str) -> bool:
    base = (api or "").strip()
    if not base.startswith("http"):
        return False
    base = re.sub(r"/at/(xml|json|sea)/?$", "", base.split("?")[0]).rstrip("/")
    sep = "&" if "?" in base else "?"
    for u in (f"{base}{sep}ac=list", base):
        try:
            body = urllib.request.urlopen(
                urllib.request.Request(u, headers={"User-Agent": UA}),
                timeout=TIMEOUT).read(400_000).decode("utf-8", "ignore")
        except Exception:
            continue
        if re.search(r'"vod_name"|"list"\s*:\s*\[|<video|<name>', body):
            return True
    return False


def main() -> int:
    cfg_p = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    st_p = Path(sys.argv[2] if len(sys.argv) > 2 else "speed_state.json")
    dd_p = Path(sys.argv[3] if len(sys.argv) > 3 else "dedupe_state.json")
    sg_p = Path(sys.argv[4] if len(sys.argv) > 4 else "site_gate.json")

    cfg = load(cfg_p)
    if not isinstance(cfg, dict) or not isinstance(cfg.get("sites"), list):
        print("[对账] 配置异常，跳过")
        return 0

    st = load(st_p, {}) or {}
    dd = load(dd_p, {}) or {}
    sg = load(sg_p, {}) or {}

    claimed = set()
    for a in st.get("hidden") or []:
        claimed.add(strip_at(canon(a)))
    for h in dd.get("hidden") or []:
        claimed.add(strip_at(canon(h.get("api"))))
    sites_sg = sg.get("sites") or {}
    if isinstance(sites_sg, dict):
        for api, rec in sites_sg.items():
            verdict = (rec or {}).get("verdict") if isinstance(rec, dict) else rec
            if verdict in ("dead", "suspect"):
                claimed.add(strip_at(canon(api)))

    # 同接口重复：只留第一个可见
    seen, dup = set(), []
    for s in cfg["sites"]:
        k = strip_at(canon(s.get("api")))
        if not k:
            continue
        if k in seen:
            dup.append(s)
        else:
            seen.add(k)

    todo = [s for s in cfg["sites"]
            if s.get("hide") == 1
            and strip_at(canon(s.get("api"))) not in claimed
            and s not in dup
            and str(s.get("api") or "").startswith("http")]
    print(f"[对账] 隐藏站 {sum(1 for s in cfg['sites'] if s.get('hide') == 1)} 个，"
          f"其中无依据需复核 {len(todo)} 个")

    if todo:
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            ok = list(ex.map(lambda s: probe(s.get("api")), todo))
    else:
        ok = []

    recovered, kept = [], []
    st_hidden = set(st.get("hidden") or [])
    for s, good in zip(todo, ok):
        k = strip_at(canon(s.get("api")))
        if good:
            s.pop("hide", None)
            recovered.append(s.get("name"))
            st_hidden.discard(k)
        else:
            kept.append(s.get("name"))
            st_hidden.add(k)

    st["hidden"] = sorted(st_hidden)
    st_p.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    vis = sum(1 for s in cfg["sites"] if s.get("hide") != 1)
    print(f"[对账] 恢复 {len(recovered)} 个（实测可用）| 确认保留隐藏 {len(kept)} 个（实测不通）"
          f"| 现在可见 {vis} / 共 {len(cfg['sites'])}")
    if recovered:
        print("  [恢复]", "、".join(recovered[:12]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
