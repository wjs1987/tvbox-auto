#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
手机端直播线路实测（默认只测 央视频道 / 卫视频道；--full 测全部频道组，每周跑一次）。

流程：拉线上 live.txt -> 拆频道线路 -> 8 并发逐条测（读 m3u8 首段，range 0-512KB 测速）
      -> 写 live_speed.json（频道下每条线路的实测速度/失败原因）-> 推送 GitHub。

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
SEG_CAP = "0-524287"          # 512KB 足够判断线路是否可用且能算出速度
PL_TIMEOUT = 10               # 拉 m3u8 列表
SEG_TIMEOUT = 15              # 拉首段
MAX_LINES = 4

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


def curl_speed(url, timeout):
    """返回 (http_code, 传输速率KB/s, 下载字节数)。速率按"去掉首字节等待"的传输段计算，
    否则小分片会被 DNS/握手延迟拖成假低速。"""
    try:
        p = subprocess.run(["curl", "-s", "-L", "-o", os.devnull, "-A", UA,
                            "--max-time", str(timeout), "--connect-timeout", "5",
                            "-r", SEG_CAP,
                            "-w", "%{http_code} %{size_download} %{time_starttransfer} %{time_total}",
                            url], capture_output=True, timeout=timeout + 8)
        out = p.stdout.decode().strip().split()
        if len(out) >= 4:
            code, size, tfirst, total = out[0], int(float(out[1] or 0)), float(out[2] or 0), float(out[3] or 0)
            span = total - tfirst
            kbps = round(size / span / 1024.0, 1) if span > 0.05 else 0.0
            return code, kbps, size
        return "000", 0.0, 0
    except Exception:
        return "000", 0.0, 0


def first_segment(url):
    """从 m3u8 里取第一段（基于重定向后的地址拼相对路径）；若还是 m3u8 再下一层。"""
    txt, eff = curl_fetch(url, PL_TIMEOUT)
    if not txt:
        return ""
    lines = [l.strip() for l in txt.splitlines() if l.strip() and not l.strip().startswith("#")]
    if not lines:
        return ""
    seg = urllib.parse.urljoin(eff, lines[0])
    if seg.lower().split("?")[0].endswith(".m3u8"):
        txt2, eff2 = curl_fetch(seg, PL_TIMEOUT)
        lines2 = [l.strip() for l in txt2.splitlines() if l.strip() and not l.strip().startswith("#")]
        if lines2:
            seg = urllib.parse.urljoin(eff2, lines2[0])
    return seg


def test_one(url):
    url = url.strip()
    if not re.match(r"(?i)^https?://", url):
        return {"url": url, "kb": 0.0, "ok": False, "note": "badurl"}
    seg = first_segment(url) if ".m3u8" in url.lower() else url
    if not seg:
        # 列表拉不到时，直接对原地址降级测一次（有些源把 m3u8 参数写在别处）
        seg = url
    code, kbps, size = curl_speed(seg, SEG_TIMEOUT)
    if str(code).startswith("2") and size >= 16384:
        return {"url": url, "kb": kbps, "ok": True,
                "note": "" if kbps >= 30 else "slow"}
    if str(code).startswith("2") and size > 0:
        return {"url": url, "kb": kbps, "ok": True, "note": "small"}
    return {"url": url, "kb": 0.0, "ok": False,
            "note": "http" + str(code) if str(code) != "000" else "fail"}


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

    # 8 并发会互相挤占带宽/触发对端限速，低速项再串行复测一次，避免排序被并发噪声带偏
    slow_idx = [i for i, (g, n, r) in enumerate(results)
                if r["ok"] and r["kb"] < 40]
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
                               "note": x["note"], "g": g, "t": today}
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
            txt.append("    %s  %s" % ("OK %7.1f KB/s" % x["kb"] if x["ok"] else "FAIL %-6s" % x["note"], x["url"][:110]))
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
