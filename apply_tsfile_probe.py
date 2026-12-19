#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 scan_tsfile.py 的探测结果（tsfile_probe.json）补进 live.txt。

规则：
- 只补「该台当前列表里还没有」的线路；
- 2026-12-19 起：补完后按云端探测到的 KB/s 重排（快的排前面），家宽测速结果已整体删除，
  速度只有一个来源（scan_tsfile 每轮全量实测）。没有测速记录的线路保持原相对顺序排在后面，
  录像线（ENDLIST）无论多快都垫到最末；
- 单台最多 16 条（与 live_backup 一致），快线优先补；
- 台名做归一化：CCTV8 这类没有横杠的写法并入「CCTV-8 …」那一行，避免同一个台出现两条；
- 2026-12-19 起：探测明确判死（连不上）和判录像（ENDLIST）的线路，从 live.txt 挪进
  live_hidden.txt（可恢复、不删除）；不清空、不覆盖历史条目；整台会因此变空则一律保留；
- 没有 tsfile_probe.json 就跳过，不影响正常构建。
"""
import json
import re
import sys
from pathlib import Path

MAX_LINES = 16   # 2026-12-19 由 8 放大
LIVE = Path(sys.argv[1] if len(sys.argv) > 1 else "live.txt")
PROBE = Path(sys.argv[2] if len(sys.argv) > 2 else "tsfile_probe.json")


def norm(name):
    """台名归一：CCTV8 / CCTV-8 电视剧 / CCTV-8高清 → cctv-8；其余原样小写去空格。"""
    s = re.sub(r"\s+", "", name)
    m = re.match(r"(?i)^(?:cctv|央视)[-]?(\d{1,2})(\+?)$", s)
    if m:
        return "cctv-%s%s" % (m.group(1), m.group(2))
    return s.lower()


def probe_meta(chans):
    """从探测结果里取 (录像地址集合, {地址: kb})。

    2026-12-19：家宽测速链路整体删除，录像判定改由 scan_tsfile 在探测时看 ENDLIST 得出，
    速度也全部来自云端实测。
    """
    rec_out, kb_out = set(), {}
    for recs in chans.values():
        for r in recs:
            u = r.get("u")
            if not u:
                continue
            if r.get("rec"):
                rec_out.add(u)
            elif (r.get("kb") or 0) > 0:
                kb_out[u] = max(kb_out.get(u, 0), float(r["kb"]))
    return rec_out, kb_out


def key_no_query(u):
    """去掉查询串再比：探测用的 ?key=... 和 live.txt 里的可能不一样，直接比整串会漏。"""
    return u.split("?", 1)[0].rstrip("/")


def append_hidden(entries, live_path):
    """把隐藏线路合并进 live_hidden.txt（只增不减，历史条目一律保留）。"""
    hp = live_path.with_name("live_hidden.txt")
    old = []
    if hp.exists():
        for ln in hp.read_text(encoding="utf-8").splitlines():
            if ln.strip().startswith("["):
                old.append(ln.rstrip())
    seen = []
    for ln in entries + old:
        if ln not in seen:
            seen.append(ln)
    head = ["# 直播隐藏线路（可恢复）：从 live.txt 移出的线路，按频道记录",
            "# 恢复：把地址粘回 live.txt 里同名频道那一行的 # 分隔列表中即可",
            "# 更新 %s" % __import__("time").strftime("%Y-%m-%d %H:%M:%S")]
    hp.write_text("\n".join(head + seen) + "\n", encoding="utf-8")


def main():
    if not LIVE.exists() or not PROBE.exists():
        print("[tsfile] 缺少 live.txt 或 tsfile_probe.json，跳过")
        return 0
    data = json.loads(PROBE.read_text(encoding="utf-8"))
    chans = data.get("channels") or {}
    if not chans:
        print("[tsfile] 探测结果为空，跳过")
        return 0

    rec_urls, kb_of = probe_meta(chans)

    lines = LIVE.read_text(encoding="utf-8").splitlines()
    # 建立 归一化台名 -> 行号
    index = {}
    group = ""
    for i, ln in enumerate(lines):
        s = ln.strip()
        if "#genre#" in s:
            group = s.split(",")[0].strip()
            continue
        if "," not in s or not s:
            continue
        name = s.split(",", 1)[0].strip()
        index.setdefault(norm(name), i)

    added = 0
    touched = 0
    for name, recs in chans.items():
        i = index.get(norm(name))
        if i is None:
            continue
        head, urls = lines[i].split(",", 1)
        parts = [u for u in urls.split("#") if u.strip()]
        if len(parts) >= MAX_LINES:
            continue
        cand = [r["u"] for r in sorted(recs, key=lambda x: -(x.get("kb") or 0))
                if r.get("kb", 0) > 0 and not r.get("rec") and r["u"] not in parts]
        if not cand:
            continue
        room = MAX_LINES - len(parts)
        for u in cand[:room]:
            parts.append(u)
            added += 1
        lines[i] = "{},{}".format(head, "#".join(parts))
        touched += 1

    # 判死/录像是按 (主机 + 台号) 来的，和 live.txt 里的查询串可能不同，按去查询串的 key 比
    # 判死两次才隐藏（2026-12-19）：单轮失败可能只是对方临时挂了、或把我们 IP 挡了，
    # 一次失手就把线挪走太激进。连续两轮都探不通才认定真死。
    # 计数写在 tsfile_dead_state.json 里，探通的地址计数清零。
    STATE = LIVE.with_name("tsfile_dead_state.json")
    try:
        st = json.loads(STATE.read_text(encoding="utf-8")).get("fails") or {}
    except Exception:
        st = {}
    tested_dead = {key_no_query(d["u"]): d.get("why", "dead")
                   for d in (data.get("dead") or []) if d.get("u")}
    live_keys = set()
    for ln in lines:
        s2 = ln.strip()
        if s2 and "," in s2 and not s2.startswith("#") and "#genre#" not in s2:
            for u in s2.split(",", 1)[1].split("#"):
                if u.strip():
                    live_keys.add(key_no_query(u))
    for k in list(st):
        if k not in tested_dead and k not in live_keys:
            st.pop(k, None)          # 线已经不在 live.txt 里了，状态也清掉
        elif k not in tested_dead:
            st.pop(k, None)          # 本轮探通了 → 清零
    confirmed = {}
    for k, why in tested_dead.items():
        st[k] = int(st.get(k, 0)) + 1
        if st[k] >= 2:
            confirmed[k] = why
    STATE.write_text(json.dumps({"fails": st}, ensure_ascii=False, indent=1), encoding="utf-8")
    dead_keys = confirmed
    pend = sum(1 for k, v in st.items() if v == 1)
    if pend:
        print("[tsfile] 首次判死、再探一轮确认：%d 条" % pend)

    # 保底①：tsfile_keep.txt 里的主机永不隐藏（云端探不到、家里实测能播的线放这里面）
    # 保底②：每个频道至少留 MIN_KEEP 条，不够就整台不动，防止把能用的台清空
    MIN_KEEP = 4
    try:
        KEEP = [x.strip() for x in LIVE.with_name("tsfile_keep.txt").read_text(encoding="utf-8").splitlines()
                if x.strip() and not x.strip().startswith("#")]
    except Exception:
        KEEP = []

    hidden_new = []
    dropped = 0
    if dead_keys:
        group = ""
        for i, ln in enumerate(lines):
            s2 = ln.strip()
            if "#genre#" in s2:
                group = s2.split(",")[0].strip()
                continue
            if not s2 or "," not in s2 or s2.startswith("#"):
                continue
            head, urls = ln.split(",", 1)
            parts = [u for u in urls.split("#") if u.strip()]
            keep = [u for u in parts
                    if key_no_query(u) not in dead_keys or any(x in u for x in KEEP)]
            if len(keep) == len(parts):
                continue          # 没有可隐藏的
            if len(keep) < MIN_KEEP:
                continue          # 藏完不足 4 条，整台不动（可用的太少，留着比没有强）
            for u in parts:
                k = key_no_query(u)
                if k in dead_keys:
                    hidden_new.append("[%s] %s  %s  %s" % (group, head.strip(), dead_keys[k], u))
            lines[i] = "{},{}".format(head, "#".join(keep))
            dropped += len(parts) - len(keep)

    # 按云端实测 KB/s 重排：快的在前，没测速数据的保持原相对顺序排在后面，
    # 录像线（ENDLIST）无论多快都垫到最末。
    reordered = 0
    for name in chans:
        i = index.get(norm(name))
        if i is None:
            continue
        head, urls = lines[i].split(",", 1)
        parts = [u for u in urls.split("#") if u.strip()]
        measured = sorted([u for u in parts if u in kb_of], key=lambda u: -kb_of[u])
        unknown = [u for u in parts if u not in kb_of and u not in rec_urls]
        recs_tail = [u for u in parts if u in rec_urls]
        new = measured + unknown + recs_tail
        if new != parts:
            lines[i] = "{},{}".format(head, "#".join(new))
            reordered += 1

    if hidden_new:
        append_hidden(hidden_new, LIVE)
    LIVE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("[tsfile] 判死/录像隐藏 %d 条；补线 %d 条，涉及 %d 个频道；按实测速度重排 %d 个频道"
          "（探测时间 %s，活线 %s/%s）"
          % (len(hidden_new), added, touched, reordered, data.get("generated", "?"),
             data.get("alive", "?"), data.get("tested", "?")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())