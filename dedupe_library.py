#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同库入口合并：同一个资源库挂在多个接口/域名上时，只留最快的一条，其余 hide。

为什么需要：
- 榜单前几名常被"同一个库的多个入口"占满（360资源ZZ / 360资源站采集接口 / 360采集 /
  360资源 / 360zy 实测内容完全一样），等于浪费席位、把真正的差异站挤下去；
- 但按域名词/站名去合并会误杀：api.ukuapi88.com 上同时挂着 U酷影视、U酷资源、樱花资源，
  同域名不等于同内容。唯一可靠判据是**内容指纹**。

口径（规则化，不写死任何站名）：
1. 指纹 = 手机家宽测速时顺带回传的首页 20 个 vod_id（speed_par.sh 里 GET `ac=list` 的 BODY）；
2. 两站指纹的 Jaccard 相似度 >= 0.85 且共同 id >= 8 → 判为同一库；
3. 同库内只让**当前可见且速度最快**的那条留在榜上，其余 `hide=1`（可恢复、不删站）；
4. 指纹缺失 → 不动它（宁可留着重复，也不误删差异站）；
5. 每天重算，天然自愈：留下的那条哪天掉线被速度闸门隐藏，组内次快的当天就会顶上来。

用法: python dedupe_library.py latest.json home_results.json dedupe_state.json
（2026-12-19 起手机测速下线：不再读 home_speed_rank.json，只用首页内容指纹判重）
"""
import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

UA = "okhttp/3.12.0"
PROBE_TIMEOUT = 8
PROBE_WORKERS = 6

JACCARD = 0.85
MIN_SHARED = 8


def canon(api: str) -> str:
    a = (api or "").strip()
    a = re.sub(r"^https?://", "", a)
    a = a.split("#")[0].split("?")[0].rstrip("/")
    return a


def load_fingerprints(res_path: Path):
    """{canon(api): set(ids)}，只收有 >=MIN_SHARED 个 id 的记录。"""
    fps = {}
    try:
        data = json.loads(res_path.read_text(encoding="utf-8"))
    except Exception:
        return fps
    for r in data.get("results") or []:
        raw = str(r.get("ids") or "").strip().strip(",")
        if not raw:
            continue
        ids = {x.strip() for x in raw.split(",") if x.strip().isdigit()}
        if len(ids) >= MIN_SHARED:
            fps[canon(r.get("api"))] = ids
    return fps


def probe_ids(api: str):
    """手机还没回传指纹时，构建机自己抓一次首页 vod_id 兜底（手机数据优先）。"""
    base = (api or "").strip().split("?")[0].rstrip("/")
    base = re.sub(r"/at/xml.*$", "", base)
    for u in (f"{base}?ac=list&pg=1", f"{base}?ac=detail&pg=1"):
        try:
            body = urllib.request.urlopen(
                urllib.request.Request(u, headers={"User-Agent": UA}),
                timeout=PROBE_TIMEOUT).read().decode("utf-8", "ignore")
        except Exception:
            continue
        ids = re.findall(r'"vod_id"\s*:\s*"?(\d+)"?', body)[:20]
        if not ids:
            ids = re.findall(r"<id>(\d+)</id>", body)[:20]
        if ids:
            return {i for i in ids}
    return set()


def jac(a: set, b: set) -> float:
    inter = len(a & b)
    if inter < MIN_SHARED:
        return 0.0
    return inter / float(len(a | b))


def main() -> int:
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    res_path = Path(sys.argv[2] if len(sys.argv) > 2 else "home_results.json")
    state_path = Path(sys.argv[3] if len(sys.argv) > 3 else "dedupe_state.json")
    # 2026-12-19 手机测速下线：home_speed_rank.json 不再产出。这里指向一个永不存在的名字，
    # 下面两处继续走 try/except 兜底，既不会崩也不再引入测速数据。
    rank_path = Path("home_speed_rank.retired")
    cfg = json.loads(src.read_text(encoding="utf-8"))
    fps = load_fingerprints(res_path)

    sites = cfg.get("sites") or []
    # 逐站打分：可见的优先留，其次速度快的（速度来自 home_speed_rank / 状态里的记录）
    cand = []
    for i, s in enumerate(sites):
        api = s.get("api") or ""
        if not api.strip().startswith("http") or api.startswith("csp_"):
            continue
        if s.get("type") == 3:
            continue
        fp = fps.get(canon(api))
        if fp:
            cand.append((i, s, fp))

    def speed_of(s):
        v = s.get("_speed")
        return v if isinstance(v, (int, float)) else 0.0

    # 用 home_speed_rank 补速度（2026-12-19 停用：手机测速下线，文件不再产出；保留分支便于回溯）
    if rank_path.exists():
        try:
            for it in (json.loads(rank_path.read_text(encoding="utf-8")).get("rank") or []):
                c = canon(it.get("api"))
                for _, s, _ in cand:
                    if canon(s.get("api")) == c:
                        s["_speed"] = it.get("speed") or 0.0
        except Exception:
            pass

    # 兜底探测：只对"当前可见但没有指纹"的站点补抓，避免全量请求拖慢构建
    have = {canon(s.get("api")) for _, s, _ in cand}
    todo = [s for s in sites
            if s.get("hide") != 1
            and (s.get("api") or "").strip().startswith("http")
            and not (s.get("api") or "").startswith("csp_")
            and s.get("type") != 3
            and canon(s.get("api")) not in have]
    probed = 0
    if todo:
        with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as ex:
            for s, ids in zip(todo, ex.map(lambda x: probe_ids(x.get("api")), todo)):
                if len(ids) >= MIN_SHARED:
                    cand.append((sites.index(s), s, ids))
                    fps[canon(s.get("api"))] = ids
                    probed += 1
    if probed:
        print(f"[同库] 构建机兜底补抓指纹 {probed} 个站（手机未回传的部分）")

    groups, used = [], set()
    for i, s, fp in cand:
        if i in used:
            continue
        grp = [(i, s, fp)]
        used.add(i)
        for j, s2, fp2 in cand:
            if j in used or i == j:
                continue
            if jac(fp, fp2) >= JACCARD:
                grp.append((j, s2, fp2))
                used.add(j)
        if len(grp) > 1:
            groups.append(grp)

    # ── 自愈补丁 2026-12-16：原来只在本组"≥2 条可见"时合并，
    # 导致留下的那条哪天挂了（被别的闸门隐藏/接口失效），组里活着的镜像永远上不来，
    # 整组变死。现在改成：可见的那条活着就按速度挑最快的可见；可见的全挂就从
    # "上一轮被本脚本隐藏的成员"里把活着的、最快的顶回来（绝不碰其他闸门判死的站）。
    prev_mine = set()
    try:
        for h in (json.loads(state_path.read_text(encoding="utf-8")).get("hidden") or []):
            prev_mine.add(canon(h.get("api")))
    except Exception:
        pass

    alive_set = set()
    try:
        for r in (json.loads(res_path.read_text(encoding="utf-8")).get("results") or []):
            if str(r.get("ids") or "").strip():
                alive_set.add(canon(r.get("api")))
    except Exception:
        pass
    try:
        for it in (json.loads(rank_path.read_text(encoding="utf-8")).get("rank") or []):
            if (it.get("speed") or 0) > 0:
                alive_set.add(canon(it.get("api")))
    except Exception:
        pass

    def is_alive(s):
        c = canon(s.get("api"))
        return (c in alive_set) or speed_of(s) > 0

    kept, hidden, report = [], [], []
    for grp in groups:
        members = [(s, speed_of(s)) for _, s, _ in grp]
        vis_all = [(s, sp) for s, sp in members if s.get("hide") != 1]
        vis_alive = [(s, sp) for s, sp in vis_all if is_alive(s)]
        if vis_alive:
            # 2026-12-16：不再按速度挑"留哪条"（用户拍板取消测速），按名单原顺序留第一条活着的
            keep = vis_alive[0][0]
        else:
            pool = [(s, sp) for s, sp in members
                    if s.get("hide") == 1 and canon(s.get("api")) in prev_mine
                    and is_alive(s)]
            if not pool:
                continue                      # 全组没一条实测活着，保持原状等明天
            keep = pool[0][0]
            keep.pop("hide", None)
            print(f"  [同库自愈] 组内可见入口全不通，顶回 {keep.get('name')}")

        kn = keep.get("name")
        kept.append({"name": kn, "api": keep.get("api")})
        for s, sp in members:
            if s is keep:
                continue
            c = canon(s.get("api"))
            if s.get("hide") == 1:
                # 之前被本脚本隐藏的：继续记账（下次它才是可被顶回的候选）
                if c in prev_mine:
                    hidden.append({"name": s.get("name"), "api": s.get("api"),
                                   "kept": kn, "speed": sp,
                                   "kept_speed": speed_of(keep)})
                continue
            s["hide"] = 1
            hidden.append({"name": s.get("name"), "api": s.get("api"),
                           "kept": kn, "speed": sp,
                           "kept_speed": speed_of(keep)})
        report.append({"kept": kn, "members": [m[0].get("name") for m in members]})

    # 清掉临时字段，配置里不留脏数据
    for s in sites:
        s.pop("_speed", None)
    src.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    now = False
    try:
        import time
        now = time.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    except Exception:
        now = ""
    state_path.write_text(json.dumps(
        {"updated": now, "groups": report, "hidden": hidden},
        ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"[同库] 指纹站点 {len(cand)} 个，识别同库组 {len(report)} 组，隐藏重复入口 {len(hidden)} 个")
    for g in report:
        print(f"  [同库] 留 {g['kept']}，其余 {[n for n in g['members'] if n != g['kept']]} 隐藏")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
