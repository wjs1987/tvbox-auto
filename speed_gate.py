#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按家宽实测结果定可见范围：测过且通、够快才放行；快的排前面（全部规则化，无手写黑名单）。

口径（2026-12-05 修订，数据来自手机实测 home_speed_rank.json / home_results.json）：
0. speed 字段已改为**稳态速度**（末 3 片均值，非首 1MB 突发值），另带 min（最慢分片）
   与 drop（掉速比）。稳态 >= SPEED_MIN 且最慢分片 >= MIN_SEG 才可见——只看平均值
   会漏掉"冲一下后就掉到几 KB/s"的站，那种站排前面点开必卡。
1. 匹配以「接口归一后的地址」为准：忽略大小写、协议、query(?ac=list)、尾斜杠、/from/<段>、/at/<格式>；
   同一接口不同格式写法视为同一站；key/名称兜底必须同域名，杜绝 key 重名串台。
2. 实测通过且速度 >= SPEED_MIN  → 可见，按速度从快到慢排；
3. 实测了但不合格（播放失败 m3u8/noplay/noseg2/list，或速度 < SPEED_MIN）→ hide（可恢复，不删数据）；
4. 从没测过的（新源）→ 给 NEW_SITE_GRACE_DAYS 天宽限，到期仍未测到 → hide；
5. 有历史通过记录但超过 KEEP_OK_DAYS 天没复测 → hide（数据过期，避免旧速度撑门面）；
6. csp_*（jar/spider 功能源：网盘/直播/体育/短剧/磁力/DIY）手机脚本不可测 → 不参与速度闸门，保持可见，排在最后。

用法: python speed_gate.py latest.json home_speed_rank.json speed_state.json [home_results.json]
"""
import json, re, sys
from datetime import datetime, timedelta, timezone

# 业务时区固定 +08:00：GitHub Actions 运行器是 UTC，用 date.today() 会在北京时间
# 00:00–08:00 之间把"今天刚回传的数据"判成昨天的数据（实测 06:50 那轮被误判成
# 历史口径，今日实测放行从 21 掉到 2）。所有日期比较一律用手机回传的 +08:00 口径。
CST = timezone(timedelta(hours=8))


def _today():
    return datetime.now(CST).date()
from pathlib import Path

SPEED_MIN = 200.0         # KB/s；稳态下限（2026-12-03 由 80 上调，12-05 改为稳态口径）
DROP_WEAK = 0.7            # 掉速比下限：后段/前段 < 0.7 = 越播越慢，同档内降一级
MIN_SEG = 100.0           # KB/s；最慢分片下限。低于这个值说明"冲一下后会掉到卡顿"
MIN_BR = 100.0             # KB/s；估算码率下限（约 0.8 Mbps）。低于它的源"很顺但很糊"，
                           # 不能排第一（余量高只说明跑得动，不说明画质能看）。码率 = min / mgn 反推。
MIN_MARGIN = 1.3           # 码率余量下限：实测速率/片源码率 < 1.3 视为"余量不足"，同档内降一级。
                           # < 1.0 表示下载比播放还慢，必然卡 → 直接隐藏（可恢复）。
                           # 直播侧早就有这个判据（kb/br），点播侧 2026-12-06 补上。
NEW_SITE_GRACE_DAYS = 1   # 全新源宽限天数（当天还没轮到测，先放行一天）
KEEP_OK_DAYS = 25          # 历史通过记录有效期（天）。2026-12-06 用户拍板：以源侧对话为准，定为 25。
                           # 理由：每天 26 条（头部20+新源3+轮换2+复活1），49 个可测站约 18~20 天轮一圈，
                           # 有效期必须 ≥ 轮转周期，否则站还没轮到就被判过期隐藏。
                           # 注意：此值只在本对话（源侧）改；魔屏对话不掌握队列参数，不要再单独调它。
STALL_DAYS = 2            # 手机回传超过这么多天没更新 -> 切兜底名单（头部锁手机前 N 名）
LOCK_TOP_N = 8            # 兜底时锁定"最后一次手机实测"的前 N 名，不让位给构建机结果


def canon(api):
    """接口归一：host + 路径，忽略协议/query(?ac=list)/尾斜杠/空白。同一条接口的书写差异视为同一项。"""
    u = str(api or "").strip().lower()
    u = re.sub(r"^https?://", "", u)
    u = u.split("?")[0].split("#")[0]
    host, _, path = u.partition("/")
    return host + "/" + "/".join(s for s in path.split("/") if s)


def strip_at(c):
    """去掉尾部 at/xml 形态差异：修复步骤会把 type0 的 api 改写成 /at/xml/，而手机回传的是改动前的写法。"""
    c = re.sub(r"/at/(xml|json|sea)?$", "", c)
    return c.rstrip("/")


def name_core(n):
    """站名归一：去掉 [123ms|我的] 这类前缀标记和符号，只留中英文数字。"""
    t = re.sub(r"^\[[^\]]*\]", "", str(n or ""))
    t = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", t)
    return t


def family(api):
    """同一域名的同一类采集接口（用于唯一性兜底匹配）。"""
    c = canon(api)
    host, _, path = c.partition("/")
    if "provide/vod" in path:
        return host + "|provide/vod"
    return ""


def host_of(api):
    u = re.sub(r"^https?://", "", str(api or "").strip().lower())
    return u.split("/")[0].split("?")[0]


def nm(n):
    return re.sub(r"\s+", "", n or "")


def dsize(path, field="updated"):
    if not path.exists():
        return ""
    try:
        return json.loads(path.read_text(encoding="utf-8")).get(field, "") or ""
    except Exception:
        return ""


def expand_keys(d):
    """把同一接口的书写差异互为别名（2026-12-10 新增）。

    背景：配置里的 api 会被 fix_xml 改写成 /at/xml/，设备回传的是改动前的写法；
    过去只在"配置 → 实测"方向做了一次 strip_at 兜底，反方向（实测是 /at/xml、配置是 base）
    仍然匹配不上。360资源站采集接口 12-10 就是这样没对上当天实测，走了同族兜底，
    拿 12-06 的旧 min(7291.9) 排到了第一，实际只有 171KB/s。
    现在两个方向都登记，同一条接口无论怎么写都能命中同一次实测。
    """
    out = dict(d)
    for k, v in d.items():
        b = strip_at(k)
        if not b:
            continue
        for var in (b, b + "/at/xml", b + "/at/json"):
            out.setdefault(var, v)
    return out


def load_rank(path):
    """rank 里只有通过的项：canon(api) -> speed"""
    out = {}
    if not path.exists():
        return out
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return out
    for r in data.get("rank") or []:
        if r.get("api"):
            out.setdefault(canon(r["api"]), float(r.get("speed") or 0))
    return expand_keys(out)


def load_results(path):
    """results 是全部实测项：canon(api) -> {ok, speed, note}"""
    out = {}
    if not path.exists():
        return out
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return out
    for r in data.get("results") or []:
        if r.get("api"):
            _sp = float(r.get("speed") or 0)
            _mn = float(r.get("min") or 0)
            # 防守：min 是最慢分片、speed 是均值，min 不可能大于 speed。
            # 出现反例只可能是历史档/同族兜底把两个来源混在一起（2026-12-10 榜首就是这种脏值）。
            if _sp > 0 and _mn > _sp:
                _mn = _sp
            out[canon(r["api"])] = {
                "ok": bool(r.get("ok")),
                "speed": _sp,
                "note": r.get("note") or "",
                "min": _mn,
                "drop": float(r.get("drop") or 1.0),
                "mgn": float(r.get("mgn") or 0),
            }
    return expand_keys(out)


def days_since(d):
    try:
        return (_today() - datetime.strptime(str(d)[:10], "%Y-%m-%d").date()).days
    except Exception:
        return 9999


def main():
    cfg_path = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    rank_path = Path(sys.argv[2] if len(sys.argv) > 2 else "home_speed_rank.json")
    state_path = Path(sys.argv[3] if len(sys.argv) > 3 else "speed_state.json")
    res_path = Path(sys.argv[4] if len(sys.argv) > 4 else "home_results.json")
    probe_path = Path(sys.argv[5] if len(sys.argv) > 5 else "probe_state.json")
    cand_path = Path(sys.argv[6] if len(sys.argv) > 6 else "candidates.json")
    if not cfg_path.exists():
        return 0
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    rank = load_rank(rank_path)
    results = load_results(res_path)
    if not rank and not results:
        print("[速度] 没有实测数据，跳过（不改可见性）")
        return 0
    # 手机端超时抢救的部分结果（partial=true）：名单没测全，不能据此判"未测到=隐藏"，
    # 否则一次超时会把大批站误藏。这种日子保持昨天的可见性不动。
    try:
        if json.loads(rank_path.read_text(encoding="utf-8")).get("partial"):
            print("[速度] 手机这次是超时部分回传（partial），名单不完整 → 本次不做可见性判定")
            return 0
    except Exception:
        pass

    # 同域名同类接口的速度集合：只有一个取值时才允许当作“同站”兜底，避免多个不同站点互相套用
    fam_speed = {}
    for c, d in results.items():
        if d["ok"] and d["speed"] > 0:
            fam_speed.setdefault(family(c), set()).add(int(round(d["speed"])))
    for c, sp in rank.items():
        if sp > 0:
            fam_speed.setdefault(family(c), set()).add(int(round(sp)))
    # 同域名同类接口：整组全部达标 → 视为同站可用，取组内最低速度（保守）；整组全不达标 → 同站不合格
    fam_ok = {f: min(v) for f, v in fam_speed.items() if f and v and min(v) >= SPEED_MIN}
    fam_bad = {f: max(v) for f, v in fam_speed.items() if f and v and max(v) < SPEED_MIN}
    # 同族的 min（缺 min 回落 speed）：同站兜底时排序也用 min，口径与实测一致
    _fam_minv = {}
    for c, d in results.items():
        if d["ok"]:
            mv = float(d.get("min") or 0) or float(d["speed"] or 0)
            if mv > 0:
                _fam_minv.setdefault(family(c), set()).add(round(mv, 1))
    fam_min = {f: min(v) for f, v in _fam_minv.items() if f and v}

    state = {}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    # 旧状态里的 hidden 是“未加协议的接口串”，统一走 canon 迁移到新口径
    mine = {strip_at(canon(x)) for x in (state.get("hidden") or [])}   # 本闸门自己隐藏的，允许自己恢复

    def _norm_state(d):
        """状态键统一成 strip_at 口径（2026-12-12）。

        同一个接口在配置里可能写成 /provide/vod，在实测/历史里是 /provide/vod/at/xml，
        两种写法会让"历史档找不到"——360资源ZZ 12-10 之后就是因为历史挂在 /at/xml 键上、
        配置是 base 键，读不到自己的成绩，被打进宽限组，一路沉到第 31 位。
        这里把 ok / seen / reason 的键全部归一，重复的保留信息更全的那条。
        """
        out = {}
        for k, v in (d or {}).items():
            kk = strip_at(str(k))
            if kk not in out:
                out[kk] = v
                continue
            old = out[kk]
            if isinstance(v, dict) and isinstance(old, dict):
                if str(v.get("date") or "") > str(old.get("date") or ""):
                    out[kk] = v
                elif float(v.get("min") or 0) > float(old.get("min") or 0):
                    out[kk] = v
        return out

    seen = _norm_state(state.get("seen"))    # canon -> 首次见到日期
    okhist = _norm_state(state.get("ok"))    # canon -> {"speed":x,"date":"YYYY-MM-DD"}
    reason = _norm_state(state.get("reason"))
    today = _today().isoformat()
    mdate = (dsize(rank_path) or dsize(res_path) or today)[:10]
    fresh = days_since(mdate) == 0
    if not fresh:
        print("[速度] 实测数据不是今天的（%s），按历史口径处理，不做新判定" % mdate)


    # ---------- 手机长期停摆：头部锁手机前 N 名，长尾按构建机实测填充 ----------
    # 触发条件：手机回传数据超过 STALL_DAYS 天没更新（坏了/换机/忘了测）。
    # 逻辑：家宽实测是最可靠的头部证据，短期内采集站不会集体失效，所以锁定不退；
    # 长尾本来就该频繁换，用构建机（GitHub Actions）实测的视频分片下载速度排序填充，
    # 保证榜单不空、不出现大面积死链。手机一恢复，当天就切回正常口径。
    if days_since(mdate) >= STALL_DAYS:
        cands = {}
        if cand_path.exists():
            try:
                for r in (json.loads(cand_path.read_text(encoding="utf-8")).get("sites") or []):
                    c = canon(r.get("api"))
                    if c:
                        cands[c] = r
            except Exception:
                cands = {}

        def dead_by_crawl(c, s):
            r = cands.get(c)
            if not r:
                return False                      # 构建机没抓到它的记录，不据此判死
            if r.get("alive") is False:
                return True
            return r.get("play") is False

        def cdn(c):
            r = cands.get(c) or {}
            v = r.get("cdn_speed")
            return float(v) if isinstance(v, (int, float)) else -1.0

        feat, locked, tail, dead = [], [], [], []
        # 兜底口径没有新数据，沿用上一轮实测的隐藏结论（避免把已判不合格的站又放出来）
        _prev_hide = {strip_at(canon(a0)) for a0 in (state.get("hidden") or [])}
        # 手机回传的 api 写法与配置里可能不同（修复步骤会把 type0 改写成 /at/xml/，
        # 手机测的还是改动前的写法），锁定名额按三级匹配：canon 全等 → 去 at 尾部全等 → 站名包含
        cfg_by_canon = {canon(s0.get("api")): s0 for s0 in (cfg.get("sites") or [])}
        raw = []
        try:
            raw = json.loads(rank_path.read_text(encoding="utf-8")).get("rank") or []
        except Exception:
            raw = [{"api": a, "speed": sp} for a, sp in rank.items()]
        raw = [x for x in raw if (x.get("speed") or 0) > 0]
        # 锁定名额与排序一律"最慢片优先"，与正常/历史档口径一致：
        # 以前这里按 speed 均值排，停摆两天后 360资源ZZ 这类"均值虚高、最慢片很慢"的会回升（2026-12-06 统一）。
        def _mk(x):
            h = float(x.get("speed") or 0)
            m = float(x.get("min") or 0) or h
            d = float(x.get("drop") or 1.0)
            return (0 if d >= DROP_WEAK else 1, -m, -h)
        raw.sort(key=_mk)
        lock_set, lock_min, used = set(), {}, set()
        for x in raw:
            if len(lock_set) >= LOCK_TOP_N:
                break
            c = canon(x.get("api"))
            hit = c if (c in cfg_by_canon and c not in used) else None
            if not hit:
                for c2 in cfg_by_canon:
                    if c2 not in used and strip_at(c2) == strip_at(c):
                        hit = c2
                        break
            if not hit:
                rn = name_core(x.get("name"))
                if rn:
                    for c2, s2 in cfg_by_canon.items():
                        if c2 in used:
                            continue
                        cn = name_core(s2.get("name"))
                        if cn and (cn in rn or rn in cn):
                            hit = c2
                            break
            if hit:
                if strip_at(canon(cfg_by_canon[hit].get("api"))) in _prev_hide:
                    continue                      # 上一轮判定该隐藏的站，不占锁定名额
                lock_set.add(hit)
                lock_min[hit] = (float(x.get("min") or 0) or float(x.get("speed") or 0))
                used.add(hit)
        for i, s in enumerate(cfg.get("sites") or []):
            api = str(s.get("api") or "").strip()
            c = canon(api)
            if api.lower().startswith("csp_") or not api.lower().startswith("http") or int(s.get("type") or 0) == 3:
                feat.append((1, i, s))
                continue
            if dead_by_crawl(c, s):
                s["hide"] = 1
                dead.append(s.get("name"))
                continue
            if strip_at(c) in _prev_hide:
                s["hide"] = 1
            else:
                s.pop("hide", None)
            if c in lock_set:
                locked.append((-lock_min.get(c, float(rank.get(c) or 0)), i, s))
            else:
                tail.append((0 if cdn(c) >= 0 else 1, -cdn(c), i, s))
        locked.sort(key=lambda x: (x[0], x[1]))
        tail.sort(key=lambda x: (x[0], x[1], x[2]))
        cfg["sites"] = ([x[2] for x in locked] + [x[3] for x in tail]
                        + [x[2] for x in feat])
        state["hidden"] = sorted({canon(x.get("api")) for x in cfg["sites"] if x.get("hide") == 1})
        state["reason"] = {k: v for k, v in reason.items() if k in {canon(y.get("api")) for y in cfg["sites"]}}
        state["updated"] = mdate
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        vis = [x for x in cfg["sites"] if x.get("hide") != 1]
        print("[速度] 设备已 %d 天未回传（最后 %s）→ 兜底名单：锁上次实测前 %d 名（实际 %d，按最慢片）+ 构建机排序 %d + 功能源 %d，判死 %d，可见 %d"
              % (days_since(mdate), mdate, LOCK_TOP_N, len(locked), len(tail), len(feat), len(dead), len(vis)))
        for n in dead[:8]:
            print("  [兜底判死]", n)
        return 0

    # 体检闸门（dns/tls/空白）已经判死的站，速度再快也不复活，避免两道闸门互相打脸
    probed_dead = set()
    if probe_path.exists():
        try:
            ps = json.loads(probe_path.read_text(encoding="utf-8")).get("sites") or {}
            probed_dead = {strip_at(canon(kk)) for kk, v in ps.items() if v.get("hidden")}
        except Exception:
            probed_dead = set()

    fast, grace, feature, held, expired = [], [], [], [], []
    hidden_new, recovered = [], []

    for i, s in enumerate(cfg.get("sites") or []):
        api = str(s.get("api") or "").strip()
        name = s.get("name")
        c = canon(api)
        k = strip_at(c)          # 状态键统一口径：同一接口的 base / at-xml 两种写法只占一个键
        if api.lower().startswith("csp_") or not api.lower().startswith("http") or int(s.get("type") or 0) == 3:
            feature.append((1, i, s))
            continue

        d = results.get(c)
        if d is None:
            # 配置里的 api 会被 fix_xml 改写成 /at/xml/，而实测记录还是原始写法，
            # 只做一级匹配会让这些站永远对不上实测（玉兔 api 就是这种，长期匹配不到→走兜底）。
            c2 = strip_at(c)
            if c2 != c:
                d = results.get(c2)
        # 1) 今天实测过
        if d is not None and not fresh:
            # 数据过期：通过的记成历史（带原始日期），失败的不新判，交给历史/宽限逻辑
            if d["ok"]:
                okhist[k] = {"speed": d["speed"] if d["speed"] > 0 else rank.get(c, 0.0),
                             "min": d.get("min") or 0.0, "drop": d.get("drop") or 1.0,
                             "mgn": d.get("mgn") or 0.0, "date": mdate}
            elif s.get("hide") == 1:
                held.append((3, i, s))
                continue
            else:
                grace.append((2, i, s))
                continue
        if d is not None and fresh:
            sp = d["speed"] if d["speed"] > 0 else rank.get(c, 0.0)
            mn = d.get("min") or 0.0
            mg = float(d.get("mgn") or 0)     # 码率余量（分片时长/下载耗时），0 表示老数据没有
            # 会卡的三类判定（都可恢复，不删除）：
            # ① 最慢分片跌破 MIN_SEG；② 下载比播放还慢（余量 <1）；③ 稳态本身不达标（下面 held）
            if d["ok"] and sp >= SPEED_MIN and ((mn and mn < MIN_SEG) or (0 < mg < 1.0)):
                why = ("余量不足(%.2f×)" % mg) if (0 < mg < 1.0) else ("掉速(稳态%.0f 最慢%.0fKB/s)" % (sp, mn))
                if s.get("hide") != 1:
                    hidden_new.append("%s %s" % (name, why))
                s["hide"] = 1
                mine.add(k)
                reason[k] = why
                held.append((3, i, s))
                continue
            if d["ok"] and sp >= SPEED_MIN:
                # 排序口径（2026-12-06 修订二）：主键 = mgn（码率余量，最差那一片的"能播时长/下载耗时"）。
                # 理由：min 是绝对速度，不知道站源码率，4K 源 200KB/s 必卡、720p 源 200KB/s 就够；
                # 余量是同尺度的"喂不喂得饱"，跨站可比。min 降为次键（余量相同看绝对速度）。
                # 无 mgn 的老数据（v3.9.5 之前）排在有 mgn 的之后，等跑一轮自然补齐。
                _mn = float(mn or sp)
                _dr = float(d.get("drop") or 1.0)
                _br = (_mn / mg) if mg > 0 else 0.0        # 估算码率（KB/s）
                _lowbr = _br > 0 and _br < MIN_BR
                _weak = 1 if (_dr < DROP_WEAK or (0 < mg < MIN_MARGIN) or _lowbr) else 0
                # 排序口径（2026-12-06 修订三·及格制）：mgn 只当门槛。
                # 及格组（余量够、画质够、没掉速）内部按 min（最慢分片绝对速度）降序 →
                # "第一"是"既放得动、又绝对快"，而不是"码率最虚高的源"。
                # 不及格组仍按 mgn 排，保证"能播"优先于"快但糊"。
                _pk = -_mn if _weak == 0 else -mg
                # 二次确认（2026-12-10 新增）：首次达标的站只进"观察组"，排在"已验证"之后。
                # 理由：单日单样本对"第一名"太脆——选片轮换会换到不同线路，同一站 12-06 测出 7.2MB/s、
                # 12-10 换片后只有 171KB/s。观察组依然可见（不隐藏、不删除），只是不占第一，明天仍达标就升上去。
                _prev = okhist.get(k)
                _verified = 0
                if not _prev or str(_prev.get("date"))[:10] == today or float(_prev.get("mgn") or 0) < MIN_MARGIN:
                    _verified = 1
                if mg > 0:
                    fast.append((0, _weak, _verified, _pk, -_mn, -sp, i, s))
                else:
                    fast.append((1, 0, 2, 0.0, -_mn, -sp, i, s))
                okhist[k] = {"speed": sp, "min": float(mn or sp), "drop": _dr, "mgn": mg, "date": today}
                if s.get("hide") == 1 and k in mine and k not in probed_dead:
                    s.pop("hide", None)
                    recovered.append("%s(%.0fKB/s)" % (name, sp))
                mine.discard(k)
                reason.pop(k, None)
                continue
            why = "播放失败(%s)" % (d["note"] or "ok=false") if not d["ok"] else "速度%.0fKB/s" % sp
            if s.get("hide") != 1:
                hidden_new.append("%s %s" % (name, why))
            s["hide"] = 1
            mine.add(k)
            reason[k] = why
            held.append((3, i, s))
            continue

        # 今天没测到：先看是不是本闸门之前就判过不合格/未测 → 维持隐藏（不因缺数据而复活）
        if s.get("hide") == 1 and (k in probed_dead or (k in mine and d is None)):
            held.append((3, i, s))
            continue

        # 2) 今天没测到但同域名同类接口只有一个速度取值 → 视为同站实测值
        fam = family(api)
        fsp = fam_ok.get(fam)
        if d is None and fsp is None and fam in fam_bad:
            fsp = fam_bad[fam]
        if d is None and fsp is not None:
            if fsp >= SPEED_MIN:
                # 同族兜底的 min 只能来自"今天"的同族实测，且不得超过本族实测速度；
                # 拿不到就退回 fsp 本身，绝不允许回落到历史档的 min。
                # （2026-12-10 榜首脏值：speed=529 配 min=7291.9，就是这个位置漏了约束）
                _fm = float(fam_min.get(fam) or 0)
                if _fm <= 0 or _fm > float(fsp):
                    _fm = float(fsp)
                fast.append((1, 0, 2, 0.0, -_fm, -float(fsp), i, s))
                okhist[k] = {"speed": float(fsp), "min": _fm, "drop": 1.0, "date": today}
                if s.get("hide") == 1 and k in mine and k not in probed_dead:
                    s.pop("hide", None)
                    recovered.append("%s(%dKB/s 同站)" % (name, fsp))
                mine.discard(k)
                reason.pop(k, None)
                continue
            if s.get("hide") != 1:
                hidden_new.append("%s 同站速度%dKB/s" % (name, fsp))
            s["hide"] = 1
            mine.add(k)
            reason[k] = "同站速度%dKB/s" % fsp
            held.append((3, i, s))
            continue

        # 3) 今天没测到，但有历史通过记录且在有效期内
        h = okhist.get(k)
        if h and days_since(h.get("date")) <= KEEP_OK_DAYS:
            # 历史档也用"最差片优先"排，否则隔天构建会整体退回按平均速度排，
            # 360资源ZZ 这类"均值虚高、最慢片很慢"的站会重新窜到前列（2026-12-06 实测）。
            _h = float(h.get("speed") or 0)
            _hm = float(h.get("min") or 0) or _h
            if _h > 0 and _hm > _h:
                _hm = _h          # 防守：历史档也不允许 min 大于均值
            _hd = float(h.get("drop") or 1.0)
            _hg = float(h.get("mgn") or 0)
            _hbr = (_hm / _hg) if _hg > 0 else 0.0
            _weak = 1 if (_hd < DROP_WEAK or (0 < _hg < MIN_MARGIN) or (0 < _hbr < MIN_BR)) else 0
            _pk = -_hm if _weak == 0 else -_hg
            if _hg > 0:
                fast.append((0, _weak, 0, _pk, -_hm, -_h, i, s))
            else:
                fast.append((1, 0, 2, 0.0, -_hm, -_h, i, s))
            # 历史档也要判定可见性：数据没变，结论就不该变（2026-12-12 百花资源 70KB/s 霸榜修复）
            if _h >= SPEED_MIN and ((_hm and _hm < MIN_SEG) or (0 < _hg < 1.0)):
                if s.get("hide") != 1:
                    hidden_new.append("%s 历史档最慢片%.0fKB/s" % (name, _hm) if _hm else "%s 历史档余量%.2f×" % (name, _hg))
                s["hide"] = 1
            elif s.get("hide") == 1 and k not in probed_dead:
                s.pop("hide", None)
            expired.append((name, h.get("date")))
            continue

        # 3) 从没测过 → 宽限
        if c not in seen:
            seen[k] = today
            grace.append((2, i, s))
            continue
        if days_since(seen.get(k)) < NEW_SITE_GRACE_DAYS:
            grace.append((2, i, s))
            continue

        # 4) 过了宽限仍无数据
        if s.get("hide") != 1:
            hidden_new.append("%s 未测到(首次见 %s)" % (name, seen.get(k)))
        s["hide"] = 1
        mine.add(k)
        reason[k] = "未测到"
        held.append((3, i, s))


    fast.sort(key=lambda x: (x[0], x[1], x[2], x[3], x[4], x[5], x[6]))
    cfg["sites"] = [x[7] for x in fast] + [x[2] for x in grace] + [x[2] for x in feature] + [x[2] for x in held]

    alive = {strip_at(canon(s.get("api"))) for s in cfg["sites"] if str(s.get("api") or "").lower().startswith("http")}
    state["hidden"] = sorted(mine & alive)
    state["seen"] = {k: v for k, v in seen.items() if k in alive}
    state["ok"] = {k: v for k, v in okhist.items() if k in alive}
    state["reason"] = {k: v for k, v in reason.items() if k in alive}
    state["updated"] = dsize(rank_path) or dsize(res_path) or today
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    vis = [s for s in cfg["sites"] if s.get("hide") != 1]
    has_m = len([x for x in fast if x[2] == 0])
    obs_n = len([x for x in fast if x[2] == 1])
    no_m = len([x for x in fast if x[2] == 2])
    print("[速度] 下限 %.0fKB/s | 通过 %d（已验证 %d / 观察 %d / 无余量 %d）| 新源宽限 %d | 功能源 %d | 今日隐藏 %d | 可见 %d"
          % (SPEED_MIN, len(fast), has_m, obs_n, no_m, len(grace), len(feature), len(hidden_new), len(vis)))
    for n in hidden_new:
        print("  [隐藏]", n)
    for n in recovered:
        print("  [恢复]", n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
