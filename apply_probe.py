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
