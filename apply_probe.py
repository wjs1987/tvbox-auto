#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把手机首页体检结果落到配置上：连续异常 → hide（不删站），恢复 → 取消 hide。

判定（与具体站点无关）：
- 形态正常（xml / json）      → 坏计数清零；
- 超时/连接被拒               → 坏计数 +1（可能是网络抖动，连续 2 次才隐藏）；
- 域名解析失败(dns)/TLS 握手被重置(tls) → 确定性错误，一次就隐藏（每次必坏）；
- HTML/空内容/类型不符        → 坏计数直接到阈值（确定性错误，一次就隐藏）。

用法: python apply_probe.py latest.json home_probe.json probe_state.json
"""
import json, sys
from pathlib import Path

PROBE_MAX_DAYS = 2   # 体检数据最多用几天；超期直接跳过（手机端已退役，不再产出）
THRESHOLD = 2
GOOD = {"xml", "json"}
# 确定性坏（每次必坏，一次就隐藏）：返回了错的格式、空白、域名解析失败、TLS 握手被重置
HARD_BAD = {"html", "empty", "json_on_xml", "xml_on_json", "unknown", "dns", "tls"}
# 抖动型坏（连续 2 次才隐藏）：超时、连接被拒
SOFT_BAD = {"timeout", "conn", "unreachable"}


def key(api):
    return str(api or "").strip().rstrip("/").lower()


def main():
    cfg_path = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    probe_path = Path(sys.argv[2] if len(sys.argv) > 2 else "home_probe.json")
    state_path = Path(sys.argv[3] if len(sys.argv) > 3 else "probe_state.json")
    if not cfg_path.exists():
        return 0
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    state = {"updated": "", "sites": {}}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    sites_state = state.get("sites") or {}
    if not probe_path.exists():
        print("[体检] 没有 home_probe.json，跳过")
        return 0
    probe = json.loads(probe_path.read_text(encoding="utf-8"))

    # 新鲜度闸门（2026-12-06）：手机端已退役，home_probe.json 不再更新。
    # 旧结论每天重复应用会把站点永久冻结在 hide 状态（站早恢复了也放不出来），
    # 所以超过 PROBE_MAX_DAYS 天就跳过：这道闸门宁可停用，也不复用旧结论。
    upd = str(probe.get("updated") or "")
    if upd:
        try:
            from datetime import datetime, timedelta, timezone
            d = datetime.strptime(upd[:19], "%Y-%m-%dT%H:%M:%S")
            # updated 是 +08:00 的本地时间，按北京时间比
            now_local = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=8)
            age = (now_local - d).total_seconds() / 86400.0
            if age > PROBE_MAX_DAYS:
                print("[体检] home_probe.json 已 %.1f 天未更新（上限 %d 天），跳过，不重复应用旧结论"
                      % (age, PROBE_MAX_DAYS))
                return 0
            print("[体检] 体检数据 %.1f 天前，仍在有效期内" % age)
        except Exception as e:
            print("[体检] 日期解析失败（%s），按正常流程继续" % e)

    verdict = {key(r.get("api")): r.get("verdict") for r in probe.get("results") or []}
    hidden_now, recovered = [], []
    kept = set()
    for s in cfg.get("sites") or []:
        api = key(s.get("api"))
        if not api.startswith("http") or int(s.get("type") or 0) == 3:
            continue
        v = verdict.get(api)
        if v is None:
            continue
        kept.add(api)
        st = sites_state.setdefault(api, {"bad": 0, "hidden": False})
        was_hidden = s.get("hide") == 1 and st.get("hidden")
        if v in GOOD:
            st["bad"] = 0
            if st.get("hidden"):
                if s.get("hide") == 1:
                    s.pop("hide", None)
                st["hidden"] = False
                if was_hidden:
                    recovered.append(s.get("name"))
        else:
            st["bad"] = THRESHOLD if v in HARD_BAD else int(st.get("bad") or 0) + 1
            if st["bad"] >= THRESHOLD:
                # 状态与实际配置分开看：配置里没 hide 就补上（上次构建可能重建了站点对象）
                if s.get("hide") != 1:
                    s["hide"] = 1
                    hidden_now.append("%s(%s)" % (s.get("name"), v))
                st["hidden"] = True
    # 只保留仍在配置里的状态，防止文件膨胀
    state["sites"] = {k: v for k, v in sites_state.items() if k in kept}
    state["updated"] = probe.get("updated") or ""
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print("[体检] 隐藏 %d 个（首页打不开），恢复 %d 个" % (len(hidden_now), len(recovered)))
    for n in hidden_now:
        print("  [隐藏]", n)
    for n in recovered:
        print("  [恢复]", n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
