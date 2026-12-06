#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
手机端直播线路实测（默认只测 央视频道 / 卫视频道；--full 测全部频道组，每周跑一次）。

流程：拉线上 live.txt -> 拆频道线路 -> 并发逐条测 -> 写 live_speed.json -> 推送 GitHub。

口径（2026-12-05 修订）：不再只看"首段前 512KB"，改为**按片内码率判定**——
从播放列表尾部取 LIVE_SEGS 片连续下载（直播列表很短，尾片就是当前正在播的片），
每片用 #EXTINF 时长算出该流真实码率（bitrate = 分片字节 / 时长），
再看实测吞吐能不能以 1.3 倍余量喂饱它：喂不饱即记一次 stall。
  kb  = 实测最低吞吐（排序用，等于“最差那一秒能跑多快”）
  br  = 流码率（KB/s，播放器实际需要的速度）
  st  = stall 占比（0~1，>0.2 视为“看着会卡”）
这样才和"点进去冲一下、后面掉速"对得上：单看首段永远显示很快。

GitHub 端 apply_live_speed.py 会用这份结果给 live.txt 排序、剔除死线。
纯标准库 + 系统 curl，Termux 免 pip。

用法:
    python live_test.py                 # 正常：测完推送 live_speed.json
    python live_test.py --dry-run       # 只测不推，写本地 live_speed.json / live_speed.txt
    python live_test.py --limit 12      # 只测前 12 条线路（调试用）
    python live_test.py --full          # 全量：测所有频道组（每周一次）
    python live_test.py --groups "地方频道,港澳台"   # 指定组
"""
import json, os, re, ssl, subprocess, sys, time, base64
import urllib.request, urllib.error, urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

def _load_token():
    t = os.environ.get("GH_TOKEN")
    if t:
        return t.strip()
    p = os.path.expanduser("~/.gh_token")
    if os.path.exists(p):
        return open(p).read().strip()
    raise SystemExit("缺少 GitHub token：请写入 ~/.gh_token")

TOKEN = _load_token()
REPO = "WJS1987/tvbox-auto"
BRANCH = "main"
GH = "https://api.github.com"
UA = "okhttp/3.12.0"
DAILY_GROUPS = ("央视频道", "卫视频道")
SKIP_GROUPS = ("更新时间",)
TARGET_GROUPS = DAILY_GROUPS
WORKERS = 8
LIVE_SEGS = 3                 # 连续测几片（直播列表短，取尾部=当前正在播的片）
PL_TIMEOUT = 10               # 拉 m3u8 列表
SEG_TIME = 8                  # 单片最长下载秒数
MIN_MARGIN = 1.3              # 吞吐至少要是码率的 1.3 倍，否则播放器会缓冲
MAX_LINES = 4

# ---- 活性判据（L 层）：只看播放列表元数据，不额外请求、不下载分片 ----
# 目的：把"录像/回看冒充直播"和"死链/跳转盘"从直播线路里挑出来，排序时压到最后并隐藏。
# 依据：真直播的 HLS 是滑动窗口（一般 3~10 片、窗口 ≤ 90 秒，永远没有 ENDLIST）；
#      整段点播文件必然是 ENDLIST 或 PLAYLIST-TYPE:VOD，且能看到几十分钟的总时长。
#      签名跳转盘（每次 302 回自己、换新 token）会撞到重定向上限，正常播放器拿不到稳定列表。
VOD_DUR_LIMIT = 600           # 播放列表可见总时长超过这个秒数 -> 按整段录像处理
REDIR_LIMIT = 5               # 重定向次数达这个数 -> 按跳转盘/死链处理

DRY = "--dry-run" in sys.argv
FULL = "--full" in sys.argv
LIMIT = 0
for i, a in enumerate(sys.argv):
    if a == "--limit" and i + 1 < len(sys.argv):
        LIMIT = int(sys.argv[i + 1])

for i, a in enumerate(sys.argv):
    if a == "--groups" and i + 1 < len(sys.argv):
        TARGET_GROUPS = tuple(x.strip() for x in sys.argv[i + 1].split(",") if x.strip())
    elif a == "--full":
        TARGET_GROUPS = None   # None 表示全部组（除 SKIP_GROUPS）

CTX = ssl.create_default_context()
OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    urllib.request.HTTPSHandler(context=CTX))


def gh_get_raw(path):
    url = "%s/repos/%s/contents/%s?ref=%s&t=%d" % (GH, REPO, path, BRANCH, int(time.time()))
    req = urllib.request.Request(url, headers={
        "Authorization": "token " + TOKEN,
        "Accept": "application/vnd.github.raw+json",
        "User-Agent": "phone-live"})
    with OPENER.open(req, timeout=40) as r:
        return r.read().decode("utf-8")


def push_file(path, content, msg, retries=3):
    for attempt in range(retries):
        try:
            meta = "%s/repos/%s/contents/%s?ref=%s" % (GH, REPO, path, BRANCH)
            req = urllib.request.Request(meta, headers={
                "Authorization": "token " + TOKEN,
                "Accept": "application/vnd.github+json",
                "User-Agent": "phone-live"})
            sha = None
            try:
                with OPENER.open(req, timeout=20) as r:
                    sha = json.loads(r.read().decode()).get("sha")
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
            payload = {"message": msg,
                       "content": base64.b64encode(content.encode()).decode(),
                       "branch": BRANCH}
            if sha:
                payload["sha"] = sha
            req2 = urllib.request.Request(
                "%s/repos/%s/contents/%s" % (GH, REPO, path),
                data=json.dumps(payload).encode(), method="PUT",
                headers={"Authorization": "token " + TOKEN,
                         "Accept": "application/vnd.github+json",
                         "Content-Type": "application/json",
                         "User-Agent": "phone-live"})
            with OPENER.open(req2, timeout=40) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code in (409, 412) and attempt < retries - 1:
                time.sleep(3)
                continue
            raise


def curl_fetch(url, timeout):
    """返回 (正文, 重定向后的最终地址)。相对分片必须基于最终地址拼接。"""
    try:
        p = subprocess.run(["curl", "-s", "-L", "-A", UA,
                            "--max-time", str(timeout),
                            "--connect-timeout", "5",
                            "-w", "\n%{url_effective}", url],
                           capture_output=True, timeout=timeout + 5)
        raw = p.stdout.decode("utf-8", "ignore")
        if "\n" in raw:
            body, eff = raw.rsplit("\n", 1)
            return body, eff.strip() or url
        return raw, url
    except Exception:
        return "", url


def curl_text(url, timeout):
    return curl_fetch(url, timeout)[0]


def curl_pl(url, timeout):
    """拉播放列表，额外带回 http_code 与重定向次数（活性判定要用）。
    返回 (正文, 最终地址, http_code, 重定向次数)。"""
    try:
        p = subprocess.run(["curl", "-s", "-L", "-A", UA,
                            "--max-time", str(timeout),
                            "--connect-timeout", "5",
                            "--max-redirs", str(REDIR_LIMIT),
                            "-w", "\n__C__%{http_code}__R__%{num_redirects}__E__%{url_effective}", url],
                           capture_output=True, timeout=timeout + 5)
        raw = p.stdout.decode("utf-8", "ignore")
        body, code, redir, eff = raw, "000", 0, url
        if "\n__C__" in raw:
            body, tail = raw.rsplit("\n__C__", 1)
            tail = tail.strip()
            code = tail[:3] if len(tail) >= 3 else "000"
            m = re.search(r"__R__(\d+)", tail)
            redir = int(m.group(1)) if m else 0
            m2 = re.search(r"__E__(.*)$", tail, re.S)
            eff = (m2.group(1).strip() if m2 else url) or url
        return body, eff, code, redir
    except Exception:
        return "", url, "000", 0


def pl_meta(txt, code="000", redir=0):
    """播放列表元数据：ns=片段数，dr=可见总时长(秒)，el=有 ENDLIST，vd=声明为点播。"""
    t = txt or ""
    durs = []
    for m in re.findall(r"#EXTINF:\s*([\d.]+)", t):
        try:
            durs.append(float(m))
        except Exception:
            pass
    return {"code": code, "redir": redir, "ns": len(durs),
            "dr": round(sum(durs), 1),
            "el": "EXT-X-ENDLIST" in t,
            "vd": "PLAYLIST-TYPE:VOD" in t}


def liv_of(meta):
    """给一条线路打活性标签：
      live = 真直播（滑动窗口、无 ENDLIST）
      rec  = 整段录像/回看（ENDLIST、或声明 VOD、或可见时长 > VOD_DUR_LIMIT）
      dead = 拉不到列表（非 2xx / 连不上 / 撞重定向上限 / 解析不出片段）
    """
    if not meta:
        return "live"
    if not str(meta.get("code", "000")).startswith("2"):
        return "dead"
    if meta.get("redir", 0) >= REDIR_LIMIT:
        return "dead"
    if meta.get("el") or meta.get("vd"):
        return "rec"
    if meta.get("dr", 0) > VOD_DUR_LIMIT:
        return "rec"
    if meta.get("ns", 0) == 0:
        return "dead"
    return "live"


def curl_speed(url, timeout):
    """返回 (http_code, 传输速率KB/s, 下载字节数, 总耗时)。
    速率按"去掉首字节等待"的传输段计算，否则短分片会被 DNS/握手延迟拖成假低速。"""
    try:
        p = subprocess.run(["curl", "-s", "-L", "-o", os.devnull, "-A", UA,
                            "--max-time", str(timeout), "--connect-timeout", "5",
                            "-r", "0-",
                            "-w", "%{http_code} %{size_download} %{time_starttransfer} %{time_total}",
                            url], capture_output=True, timeout=timeout + 8)
        out = p.stdout.decode().strip().split()
        if len(out) >= 4:
            code, size, tfirst, total = out[0], int(float(out[1] or 0)), float(out[2] or 0), float(out[3] or 0)
            span = total - tfirst
            kbps = round(size / span / 1024.0, 1) if span > 0.05 else 0.0
            return code, kbps, size, total
        return "000", 0.0, 0, 0.0
    except Exception:
        return "000", 0.0, 0, 0.0


def parse_segs(url):
    """返回 ([(片时长秒, 绝对分片地址)], meta)。
    变体列表自动挑码率最高那条再下钻；meta 供活性判定（不额外发请求）。"""
    txt, eff, code, redir = curl_pl(url, PL_TIMEOUT)
    meta = pl_meta(txt, code, redir)
    for _ in range(3):
        if not txt:
            return [], meta
        if "EXT-X-STREAM-INF" in txt:
            lines = txt.splitlines()
            best = None
            for i, l in enumerate(lines):
                if l.startswith("#EXT-X-STREAM-INF") and i + 1 < len(lines):
                    m = re.search(r"BANDWIDTH=(\d+)", l)
                    bw = int(m.group(1)) if m else 0
                    if best is None or bw > best[0]:
                        best = (bw, lines[i + 1].strip())
            if not best:
                return [], meta
            txt, eff, code, redir = curl_pl(urllib.parse.urljoin(eff, best[1]), PL_TIMEOUT)
            meta = pl_meta(txt, code, redir)
            continue
        out, dur = [], 0.0
        for l in txt.splitlines():
            s = l.strip()
            if not s:
                continue
            if s.startswith("#EXTINF:"):
                try:
                    dur = float(s.split(":", 1)[1].split(",")[0])
                except Exception:
                    dur = 0.0
            elif not s.startswith("#"):
                if dur > 0:
                    out.append((dur, urllib.parse.urljoin(eff, s)))
                dur = 0.0
        return out, meta
    return [], meta


def test_one(url):
    url = url.strip()
    if not re.match(r"(?i)^https?://", url):
        return {"url": url, "kb": 0.0, "ok": False, "note": "badurl"}

    meta = {}
    if ".m3u8" in url.lower():
        segs, meta = parse_segs(url)
        liv = liv_of(meta)
        # 整段录像/回看：不测速（省流量），直接标记返回；排序时会被压到最后并隐藏
        if liv == "rec":
            return {"url": url, "kb": 0.0, "ok": False, "note": "rec(%ds)" % meta.get("dr", 0),
                    "liv": "rec", "dr": meta.get("dr", 0), "ns": meta.get("ns", 0)}
        pick = segs[-LIVE_SEGS:] if segs else [(0.0, url)]   # 列表解析失败 -> 降级测原地址
    else:
        liv = "live"
        pick = [(0.0, url)]

    vals, brs, stalls, last_size = [], [], [], 0
    for dur, seg in pick:
        code, kbps, size, total = curl_speed(seg, SEG_TIME)
        if not str(code).startswith("2") or size < 8192:
            continue
        vals.append(kbps)
        last_size = size
        # 只有在限时内**完整下完**该片时才用它算码率（否则是网络慢导致的截断，不能当码率）
        if dur > 0 and total < SEG_TIME - 0.3:
            br = size / dur / 1024.0
            if br > 10:
                brs.append(br)
                stalls.append(1 if kbps < br * MIN_MARGIN else 0)

    if not vals:
        return {"url": url, "kb": 0.0, "ok": False,
                "note": "fail" if liv == "live" else liv,
                "liv": liv, "dr": meta.get("dr", 0), "ns": meta.get("ns", 0)}

    kb = min(vals)                                     # 最差一片 = 卡顿时刻的真实速度
    br = round(sorted(brs)[len(brs) // 2], 1) if brs else 0.0
    st = round(sum(stalls) / len(stalls), 2) if stalls else 0.0
    ok = True
    note = ""
    if st > 0.0:
        note = "stall%.2f" % st
    if st > 0.2:
        note = "stall%.2f(码率%.0fKB/s)" % (st, br)
    elif kb < 30:
        note = "slow"
    elif kb < 60:
        note = "low"
    return {"url": url, "kb": kb, "ok": ok, "note": note,
            "br": br, "st": st, "mn": round(min(vals), 1),
            "liv": liv, "dr": meta.get("dr", 0), "ns": meta.get("ns", 0)}


def main():
    raw = gh_get_raw("live.txt")
    lines = raw.splitlines()
    group = ""
    all_groups = []
    for ln in lines:
        if "#genre#" in ln:
            g = ln.split("#genre#")[0].split(",")[0].strip()
            if g and g not in SKIP_GROUPS and g not in all_groups:
                all_groups.append(g)
    groups = tuple(all_groups) if TARGET_GROUPS is None else TARGET_GROUPS
    print("[直播] 本次测试组：%s" % "、".join(groups))

    group = ""
    targets = []   # (group, name, [urls])
    for ln in lines:
        s = ln.rstrip("\r")
        if "#genre#" in s:
            group = s.split(",")[0].strip()
            continue
        if not s or group not in groups:
            continue
        if "," not in s:
            continue
        name, urls = s.split(",", 1)
        members = [u for u in urls.split("#") if u.strip()]
        if members:
            targets.append((group, name.strip(), members))

    flat = [(g, n, u) for g, n, us in targets for u in us]
    if LIMIT:
        flat = flat[:LIMIT]
    print("[直播] 目标频道 %d 个，线路 %d 条，并发 %d" % (
        len(targets), len(flat), WORKERS))

    results = []
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {ex.submit(test_one, u): (g, n, u) for g, n, u in flat}
        done = 0
        for f in as_completed(futs):
            g, n, u = futs[f]
            try:
                r = f.result()
            except Exception as e:
                r = {"url": u, "kb": 0.0, "ok": False, "note": "exc:%s" % e}
            results.append((g, n, r))
            done += 1
            if done % 20 == 0 or done == len(flat):
                print("  %d/%d" % (done, len(flat)))

    # 并发的带宽挤占会压低读数：低速项 / 有 stall 的项串行复测一次，避免排序被并发噪声带偏
    slow_idx = [i for i, (g, n, r) in enumerate(results)
                if r["ok"] and (r["kb"] < 60 or r.get("st", 0) > 0)]
    if slow_idx:
        print("[直播] 低速项串行复测 %d 条" % len(slow_idx))
        for k, i in enumerate(slow_idx):
            g, n, r = results[i]
            r2 = test_one(r["url"])
            if r2["ok"]:
                results[i] = (g, n, r2)
            if (k + 1) % 20 == 0:
                print("  复测 %d/%d" % (k + 1, len(slow_idx)))

    by_ch = {}
    for g, n, r in results:
        by_ch.setdefault((g, n), []).append(r)

    today = time.strftime("%Y-%m-%d")
    data = {"updated": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
            "groups": list(groups),
            "channels": {}}
    ok_lines = 0
    for (g, n), rs in by_ch.items():
        rs.sort(key=lambda x: (not x["ok"], -x["kb"]))
        ok_lines += sum(1 for x in rs if x["ok"])
        data["channels"][n] = [{"url": x["url"], "kb": x["kb"], "ok": x["ok"],
                               "note": x["note"], "g": g, "t": today,
                               "br": x.get("br", 0.0), "st": x.get("st", 0.0),
                               "mn": x.get("mn", 0.0), "liv": x.get("liv", "live"),
                               "dr": x.get("dr", 0), "ns": x.get("ns", 0)}
                               for x in rs[:MAX_LINES + 2]]

    # 非本次测试组的老数据沿用（最长 10 天），避免每周只测一次后排序隔天就失效
    if not FULL:
        try:
            old = json.loads(gh_get_raw("live_speed.json"))
            kept = 0
            cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - 10 * 86400))
            for n, rs in (old.get("channels") or {}).items():
                if n in data["channels"]:
                    continue
                if all((r.get("t") or "") >= cutoff for r in rs):
                    data["channels"][n] = rs
                    g0 = rs[0].get("g")
                    if g0 and g0 not in data["groups"]:
                        data["groups"].append(g0)
                    kept += 1
            print("[直播] 沿用上次其它频道组结果 %d 个" % kept)
        except Exception as e:
            print("[直播] 沿用旧结果失败（忽略）：%s" % e)

    txt = ["# 直播线路实测 %s（%s）" % (data["updated"], "、".join(data["groups"]))]
    for (g, n), rs in sorted(by_ch.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        txt.append("[%s] %s  可用 %d/%d" % (g, n, sum(1 for x in rs if x["ok"]), len(rs)))
        for x in rs:
            if x["ok"]:
                tag = "OK %7.1f KB/s" % x["kb"]
                if x.get("br"):
                    tag += " 码率%6.1f 余量%.2f" % (x["br"], x["kb"] / x["br"] if x["br"] else 0)
                if x.get("st"):
                    tag += " STALL %.2f" % x["st"]
            else:
                tag = "FAIL %-6s" % x["note"]
            lv = x.get("liv")
            if lv and lv != "live":
                tag = "%s[%s]" % (tag, "录像%ds" % x.get("dr", 0) if lv == "rec" else lv)
            txt.append("    %s  %s" % (tag, x["url"][:110]))
    open("live_speed.txt", "w", encoding="utf-8").write("\n".join(txt) + "\n")

    body = json.dumps(data, ensure_ascii=False, indent=1)
    open("live_speed.json", "w", encoding="utf-8").write(body)

    print("[直播] 完成：可用线路 %d / %d，耗时 %.0f 秒" % (ok_lines, len(flat), time.time() - t0))
    print("[直播] 本地已写 live_speed.txt / live_speed.json")
    if DRY:
        print("[直播] --dry-run，不推送")
        return
    push_file("live_speed.json", body, "live speed %s" % time.strftime("%Y-%m-%d"))
    print("[直播] 已推送 live_speed.json")


if __name__ == "__main__":
    main()
