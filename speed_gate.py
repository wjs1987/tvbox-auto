#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按家宽实测速度定可见范围：快的排前面，慢到没意义的隐藏（可自动恢复）。

口径（全部来自手机凌晨实测的 home_speed_rank.json）：
- 实测速度 >= SPEED_MIN(KB/s)  → 可见，按速度从快到慢排；
- 实测速度 < SPEED_MIN         → hide:1（不删数据，客户端不露出），下次实测变快自动取消；
- 没有实测数据的（新源/没排进当天队列）→ 不判慢，保持可见，排在实测源之后。

用法: python speed_gate.py latest.json home_speed_rank.json speed_state.json
"""
import json, re, sys
from pathlib import Path

SPEED_MIN = 80.0   # KB/s；低于这个值实测基本是“点开转圈”，具体数值可按体验调


def norm_api(u):
    u = (u or "").lower().replace("https://", "").replace("http://", "")
    return u.split("?")[0].rstrip("/")


def norm_name(n):
    return re.sub(r"\s+", "", n or "")


def load_rank(path):
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    by_api, by_key, by_name = {}, {}, {}
    for r in data.get("rank") or []:
        if r.get("api"):
            by_api.setdefault(norm_api(r["api"]), r.get("speed"))
        if r.get("key"):
            by_key.setdefault(r["key"], r.get("speed"))
        if r.get("name"):
            by_name.setdefault(norm_name(r["name"]), r.get("speed"))
    return by_api, by_key, by_name


def speed_of(site, rank):
    by_api, by_key, by_name = rank
    v = by_api.get(norm_api(site.get("api")))
    if v is None:
        v = by_key.get(site.get("key"))
    if v is None:
        nm = norm_name(site.get("name"))
        for n, x in by_name.items():
            if n and (n in nm or nm in n):
                v = x
                break
    return v


def main():
    cfg_path = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    rank_path = Path(sys.argv[2] if len(sys.argv) > 2 else "home_speed_rank.json")
    state_path = Path(sys.argv[3] if len(sys.argv) > 3 else "speed_state.json")
    if not cfg_path.exists():
        return 0
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    rank = load_rank(rank_path)
    if rank is None:
        print("[速度] 没有 home_speed_rank.json，跳过")
        return 0
    state = {"updated": "", "hidden": []}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    mine = set(state.get("hidden") or [])

    sites = cfg.get("sites") or []
    scored, unscored = [], []
    hidden_new, recovered = [], []
    for i, s in enumerate(sites):
        if not str(s.get("api") or "").startswith("http") or int(s.get("type") or 0) == 3:
            unscored.append((1, i, s))
            continue
        v = speed_of(s, rank)
        if v is None:
            unscored.append((1, i, s))
            continue
        k = norm_api(s.get("api"))
        if float(v) < SPEED_MIN:
            if s.get("hide") != 1:
                s["hide"] = 1
                hidden_new.append("%s(%.0fKB/s)" % (s.get("name"), v))
            mine.add(k)
            scored.append((2, -float(v), i, s))
        else:
            if k in mine and s.get("hide") == 1:
                s.pop("hide", None)
                mine.discard(k)
                recovered.append("%s(%.0fKB/s)" % (s.get("name"), v))
            scored.append((0, -float(v), i, s))

    scored.sort(key=lambda x: (x[0], x[1], x[2]))
    cfg["sites"] = [x[3] for x in scored] + [x[2] for x in unscored]
    state["hidden"] = sorted(mine)
    state["updated"] = json.loads(rank_path.read_text(encoding="utf-8")).get("updated", "")
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[速度] 速度下限 %.0fKB/s：新隐藏 %d 个，恢复 %d 个，可见 %d 站"
          % (SPEED_MIN, len(hidden_new), len(recovered), len(cfg["sites"]) - len([x for x in cfg["sites"] if x.get("hide") == 1])))
    for n in hidden_new:
        print("  [慢源隐藏]", n)
    for n in recovered:
        print("  [恢复]", n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
