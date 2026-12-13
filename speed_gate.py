#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""可见性闸门（2026-12-13 重构）：GitHub 侧**不再排序**，只决定"隐不隐"。

为什么改
- 排序搬到设备侧：魔屏 App 按本机实测成绩把 `local.json` 重排。GitHub 排的序
  换到别人家/别的宽带就没意义（在这边快不等于在那边快），所以仓库只发名单。
- hide 判据换成"连续 3 次探活失败"：单日探活失败太脆（构建机在海外机房，
  家宽能播的站它也会失败），连续 3 天才隐藏，且**可恢复不删数据**。

口径
1. 顺序：固定不变。旧站沿用上一轮的位置（`speed_state.json` 的 `order`），
   新站按相对顺序追加到尾部。同一份名单每天顺序一致。
2. 探活：数据来自本轮 `candidates.json` 的 `alive` / `play`。
   `alive is False`（连不上/接口结构不合法）或 `play is False`（能连但播不出）= 当天失败。
   成功一次即清零；同一天多次构建只计一次；当天没爬到该站（无记录）不计数也不清零。
3. 连续失败 >= FAIL_DAYS(3) 次 → `hide:1`；恢复成功 → 自动取消 hide（只取消本闸门设的）。
4. `csp_*` / type 3（依赖 jar 的功能源）不参与探活判定，保持可见。
5. 不再看速度：`home_speed_rank.json` / `home_results.json` 两个参数仍然接收（工作流不变），
   但只用于兜底打印，不参与任何判定。

用法: python speed_gate.py latest.json home_speed_rank.json speed_state.json home_results.json probe_state.json candidates.json
"""
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

CST = timezone(timedelta(hours=8))

FAIL_DAYS = 3     # 连续探活失败多少次才隐藏（2026-12-13 用户拍板：3 天）


def _today():
    return datetime.now(CST).date().isoformat()


def canon(api):
    """接口归一：host + 路径，忽略协议/query(?ac=list)/尾斜杠/空白。
    同一接口的不同书写方式（含 /at/xml/）必须落到同一个键上，否则探活计数会断。"""
    u = str(api or "").strip().lower()
    u = re.sub(r"^https?://", "", u)
    u = u.split("?")[0].split("#")[0]
    host, _, path = u.partition("/")
    return host + "/" + "/".join(s for s in path.split("/") if s)


def strip_at(c):
    """去掉尾部 at/xml 形态差异：修复步骤会把 type0 的 api 改写成 /at/xml/。"""
    c = re.sub(r"/at/(xml|json|sea)?$", "", c)
    return c.rstrip("/")


def is_feature(s):
    """功能源：csp_ 引擎源 / type3（依赖 jar）/ 非 http 接口，不参与探活判定。"""
    api = str(s.get("api") or "").strip()
    if api.lower().startswith("csp_"):
        return True
    if not api.lower().startswith("http"):
        return True
    return int(s.get("type") or 0) == 3


def load_json(path, default=None):
    p = Path(path)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def main():
    cfg_path = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    state_path = Path(sys.argv[3] if len(sys.argv) > 3 else "speed_state.json")
    cand_path = Path(sys.argv[6] if len(sys.argv) > 6 else "candidates.json")
    if not cfg_path.exists():
        print("[可见性] 缺少 %s，跳过" % cfg_path)
        return 0

    cfg = load_json(cfg_path)
    if not cfg or not isinstance(cfg.get("sites"), list):
        print("[可见性] 配置结构异常，跳过")
        return 0

    state = load_json(state_path, {}) or {}
    today = _today()

    # ---------- 1. 收当天探活结果 ----------
    cand = load_json(cand_path, {}) or {}
    probe = {}
    for r in cand.get("sites") or []:
        k = strip_at(canon(r.get("api")))
        if not k:
            continue
        fail = (r.get("alive") is False) or (r.get("play") is False)
        # 同一接口写了多份时，只要有一份是好的就按"通过"算（不同写法/不同池子重复抓到）
        if probe.get(k) == "ok":
            continue
        probe[k] = "fail" if fail else "ok"

    # ---------- 2. 连续失败计数 ----------
    alive = state.get("alive") or {}
    for k, v in probe.items():
        rec = alive.get(k) or {"streak": 0, "last": "", "ok": ""}
        if v == "fail":
            if str(rec.get("last")) != today:
                rec["streak"] = int(rec.get("streak") or 0) + 1
                rec["last"] = today
        else:
            rec["streak"] = 0
            rec["ok"] = today
        alive[k] = rec

    # ---------- 3. 判隐 / 恢复 ----------
    prev_hidden = {strip_at(canon(a)) for a in (state.get("hidden") or [])}
    mine = set(prev_hidden)          # 本闸门隐藏过的，允许自己恢复
    newly, recovered = [], []

    for s in cfg["sites"]:
        if is_feature(s):
            continue
        k = strip_at(canon(s.get("api")))
        streak = int((alive.get(k) or {}).get("streak") or 0)
        if streak >= FAIL_DAYS:
            if s.get("hide") != 1:
                newly.append("%s 连续%d次探活失败" % (s.get("name"), streak))
            s["hide"] = 1
            mine.add(k)
        elif k in mine:
            # 恢复必须"有今天的通过证据"：当天探活明确 ok 才放出来。
            # 没爬到（无记录）就保持原状——否则结构判死的站会在迁移那一轮被误放出来。
            if s.get("hide") == 1 and probe.get(k) == "ok":
                s.pop("hide", None)
                recovered.append("%s(探活恢复)" % s.get("name"))
                mine.discard(k)
            elif probe.get(k) == "ok":
                mine.discard(k)

    # ---------- 4. 顺序稳定化：旧站保位，新站追加 ----------
    order = state.get("order") or []
    pos = {k: i for i, k in enumerate(order)}
    big = len(order) + 10000
    indexed = list(enumerate(cfg["sites"]))
    indexed.sort(key=lambda t: (pos.get(strip_at(canon(t[1].get("api"))), big), t[0]))
    cfg["sites"] = [s for _, s in indexed]

    # ---------- 5. 同接口去重：同一 canon 接口只留第一个可见，其余 hide（可恢复，不删） ----------
    # 全量名单后同一接口常以不同写法被抓进来两次（https/http、尾斜杠、?ac=list），
    # 在 OK影视 里就是两个同名入口。这里按"排序后的第一个"保留，后面的打 hide。
    # 不算进 state.hidden：下一轮重算（保留者若消失，第二个会自动顶上）。
    seen_api, dup_n = set(), []
    for s in cfg["sites"]:
        k = strip_at(canon(s.get("api")))
        if not k:
            continue
        if k in seen_api:
            if s.get("hide") != 1:
                s["hide"] = 1
                dup_n.append(s.get("name"))
        else:
            seen_api.add(k)

    # ---------- 6. 落盘 ----------
    keep = {strip_at(canon(s.get("api"))) for s in cfg["sites"]}
    state["alive"] = {k: v for k, v in alive.items() if k in keep}
    state["hidden"] = sorted(mine & keep)
    state["order"] = [strip_at(canon(s.get("api"))) for s in cfg["sites"]]
    state["updated"] = today
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    vis = [s for s in cfg["sites"] if s.get("hide") != 1]
    fail_rec = sum(1 for v in state["alive"].values() if int(v.get("streak") or 0) > 0)
    print("[可见性] 探活记录 %d 条（本轮 %d 条有结论）| 连续失败>=%d 隐藏 %d | 恢复 %d | 同接口重复隐藏 %d | 可见 %d / 共 %d"
          % (len(state["alive"]), len(probe), FAIL_DAYS, len(newly), len(recovered), len(dup_n), len(vis), len(cfg["sites"])))
    for n in newly[:10]:
        print("  [隐藏]", n)
    for n in recovered[:10]:
        print("  [恢复]", n)
    if fail_rec:
        print("  [累计] 有失败计数但未到 %d 次的站 %d 个" % (FAIL_DAYS, fail_rec))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())