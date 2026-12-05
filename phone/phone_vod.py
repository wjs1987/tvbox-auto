#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""手机端点播测速：名单全部来自 GitHub，手机不保存任何站点名单。

流程：拉 test_queue.json（GitHub 每天生成的"在册站点 + 新源"清单）
      -> 写成 queue.txt -> 调 speed_par.sh 并行测速
      -> 回传 home_speed_rank.json（给构建排序用）+ home_results.json（给名单状态流转用）

2026-12-05 修订：
1. 超时上限 1800 → 3600 秒，且 TimeoutExpired 不再直接抛崩：超时后照样把
   **已测完的部分**解析出来并推送（以前是抛异常 → 整段点播结果凭空消失，
   home_speed_rank.json 不更新、不报错，表现为"今天没有点播数据"）。
2. 结果优先从 speed_par.sh 的分片增量文件（$HOME/speed_parts/chunk_*.out）读取，
   这样即使外层超时杀掉进程，已完成的分片结果也不丢。
3. 携带稳态口径的三个新字段：speed=稳态、min=最慢分片、drop=掉速比。
4. 卡死看门狗：连续 10 分钟没有任何新分片完成（系统冻结 Termux、或某站连接挂死）
   就整组杀掉并按已落盘的部分回传。实测 MIUI 会在熄屏后冻结 Termux 进程，
   表现就是 curl 停在原地不动、整轮永不结束。
"""
import glob
import json, os, signal, subprocess, sys, time, base64, ssl, urllib.request, urllib.error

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
HOME = "/data/data/com.termux/files/home"

VOD_TIMEOUT = 3600      # 单轮点播最长等待（秒）；务必 > speed_par.sh 自己的 50 分钟等待上限
VOD_WORKERS = "3"       # 稳态测量必须低并发：8 路同拉会互相抢带宽，测出来全都偏慢
STALL_GRACE = 600       # 开跑 10 分钟后才开始检查"是否还有进展"
STALL_KILL = 600        # 连续 10 分钟没有任何新分片完成 -> 判定卡死，强制收尾

CTX = ssl.create_default_context()
OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    urllib.request.HTTPSHandler(context=CTX))


def gh_get_raw(path):
    url = "%s/repos/%s/contents/%s?ref=%s&t=%d" % (GH, REPO, path, BRANCH, int(time.time()))
    req = urllib.request.Request(url, headers={
        "Authorization": "token " + TOKEN,
        "Accept": "application/vnd.github.raw+json",
        "User-Agent": "phone-vod"})
    with OPENER.open(req, timeout=40) as r:
        return r.read().decode("utf-8")


def push_file(path, content, msg, retries=3):
    for attempt in range(retries):
        try:
            meta = "%s/repos/%s/contents/%s?ref=%s" % (GH, REPO, path, BRANCH)
            req = urllib.request.Request(meta, headers={
                "Authorization": "token " + TOKEN,
                "Accept": "application/vnd.github+json",
                "User-Agent": "phone-vod"})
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
                         "User-Agent": "phone-vod"})
            with OPENER.open(req2, timeout=40) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code in (409, 412) and attempt < retries - 1:
                time.sleep(3)
                continue
            raise


def collect_lines(tmpd, rpath):
    """优先读 speed_par.sh 的分片增量结果（每片测完即落盘），兜底读汇总文件。"""
    lines = []
    for fn in sorted(glob.glob(os.path.join(tmpd, "chunk_*.out"))):
        try:
            lines += open(fn, encoding="utf-8", errors="ignore").read().splitlines()
        except Exception:
            pass
    if not lines and os.path.exists(rpath):
        lines = open(rpath, encoding="utf-8", errors="ignore").read().splitlines()
    return lines


def progress_lines(tmpd):
    """已完成的结果行数（分片 .out 增量落盘），看门狗据此判断"还有没有进展"。"""
    n = 0
    for fn in glob.glob(os.path.join(tmpd, "chunk_*.out")):
        try:
            n += sum(1 for _ in open(fn, encoding="utf-8", errors="ignore"))
        except Exception:
            pass
    return n


def parse_results(lines):
    """NAME|STEADY|IDS|MIN|DROP  或  NAME|FAIL|reason"""
    results = {}
    for line in lines:
        parts = line.rstrip("\n").split("|")
        if len(parts) < 2 or not parts[0].startswith("s"):
            continue
        name, val = parts[0], parts[1]
        if val == "FAIL":
            results[name] = {"ok": False, "speed": 0.0,
                             "note": parts[2] if len(parts) > 2 else "fail"}
            continue
        try:
            speed = float(val)
        except ValueError:
            results[name] = {"ok": False, "speed": 0.0, "note": "parse"}
            continue
        ids = parts[2].strip().strip(",") if len(parts) > 2 else ""
        try:
            mn = float(parts[3]) if len(parts) > 3 and parts[3] else 0.0
        except ValueError:
            mn = 0.0
        try:
            dr = float(parts[4]) if len(parts) > 4 and parts[4] else 1.0
        except ValueError:
            dr = 1.0
        results[name] = {"ok": True, "speed": speed, "note": "",
                         "ids": ids, "min": mn, "drop": dr}
    return results


def main():
    limit = 0
    if "--limit" in sys.argv:
        try:
            limit = int(sys.argv[sys.argv.index("--limit") + 1])
        except Exception:
            limit = 0
    dry = "--dry-run" in sys.argv
    queue = json.loads(gh_get_raw("test_queue.json"))
    items = queue.get("items") or []
    if limit:
        items = items[:limit]
    if not items:
        print("[点播] test_queue.json 为空，跳过")
        return 0

    print("[点播] 今日名单 %d 条（在册 %d + 新源 %d）" % (
        len(items), queue.get("active_total", 0), queue.get("new_total", 0)))

    qpath = os.path.join(HOME, "queue.txt")
    # 用编号代替站名传参：站点名里常带 "|"（"[117ms|xxx] 名字"），
    # 直接当 NAME 会把 speed_par.sh 输出的分隔符撑坏，解析全乱。
    indexed = []
    with open(qpath, "w", encoding="utf-8") as f:
        for n, it in enumerate(items):
            tag = "s%04d" % n
            indexed.append((tag, it))
            f.write("%s|%s\n" % (tag, it.get("api") or ""))

    rpath = os.path.join(HOME, "queue_result.txt")
    tmpd = os.path.join(HOME, "speed_parts")
    # 上一轮的汇总文件必须删掉：否则本轮超时被杀时会把旧结果当成新结果推上去
    try:
        os.remove(rpath)
    except OSError:
        pass

    env = dict(os.environ, SPEED_TMPD=tmpd)
    t0 = time.time()
    timed_out = False
    kill_reason = ""
    outp = os.path.join(HOME, "vod_stdout.log")  # 不能放 speed_parts：speed_par.sh 开头 rm -rf 整个目录
    last_n, last_change = -1, time.time()
    proc = None
    with open(outp, "wb") as fo:
        proc = subprocess.Popen(["sh", os.path.join(HOME, "speed_par.sh"),
                                 qpath, rpath, VOD_WORKERS],
                                env=env, stdout=fo, stderr=subprocess.STDOUT,
                                start_new_session=True)
        while proc.poll() is None:
            time.sleep(20)
            n = progress_lines(tmpd)
            if n != last_n:                      # 有新分片/新站完成 -> 刷新计时
                last_n, last_change = n, time.time()
            el = time.time() - t0
            if el > VOD_TIMEOUT:
                kill_reason = "超过 %d 秒仍未测完" % VOD_TIMEOUT
                break
            if el > STALL_GRACE and time.time() - last_change > STALL_KILL:
                kill_reason = "连续 %d 分钟没有任何新结果（疑似被系统冻结或网络卡死）" % (STALL_KILL // 60)
                break
        if proc.poll() is None:                  # 到点仍未退出：整组杀掉，只收拾已落盘的分片
            timed_out = True
            print("[点播] %s，杀人收尾，转用已落盘的分片结果（部分回传）" % kill_reason)
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(os.getpgid(proc.pid), sig)
                except Exception:
                    pass
                try:
                    proc.wait(timeout=5)
                    break
                except Exception:
                    pass
        rc = proc.returncode
        if rc not in (0, None) and not timed_out:
            print("[点播] speed_par.sh 退出码 %s" % rc)
    try:
        out = open(outp, encoding="utf-8", errors="ignore").read()
        print(out[-1500:])
    except Exception:
        pass

    results = parse_results(collect_lines(tmpd, rpath))

    rank, res = [], []
    for tag, it in indexed:
        name, api = it.get("name") or "unnamed", it.get("api") or ""
        r = results.get(tag) or {"ok": False, "speed": 0.0, "note": "not-tested"}
        res.append({"name": name, "api": api, "ok": r["ok"],
                    "speed": r["speed"], "note": r["note"],
                    "ids": r.get("ids") or "", "min": r.get("min") or 0.0,
                    "drop": r.get("drop") if r.get("drop") is not None else 1.0})
        if r["ok"]:
            rank.append({"name": name, "api": api,
                         "key": it.get("key") or "", "speed": r["speed"],
                         "min": r.get("min") or 0.0,
                         "drop": r.get("drop") if r.get("drop") is not None else 1.0})

    # 排序口径：稳态速度（speed 已是稳态值），同速时最慢分片更高的排前面
    rank.sort(key=lambda x: (-x["speed"], -x.get("min", 0)))
    now = time.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    rank_txt = json.dumps({"updated": now, "rank": rank,
                           "partial": timed_out}, ensure_ascii=False, indent=1)
    res_txt = json.dumps({"updated": now, "results": res,
                          "partial": timed_out}, ensure_ascii=False, indent=1)
    open(os.path.join(HOME, "home_speed_rank.json"), "w", encoding="utf-8").write(rank_txt)
    open(os.path.join(HOME, "home_results.json"), "w", encoding="utf-8").write(res_txt)

    ok = sum(1 for r in res if r["ok"])
    print("[点播] 完成：可用 %d / %d，耗时 %.0f 秒%s" % (
        ok, len(res), time.time() - t0,
        "（超时部分回传：已测 %d 条）" % len(results) if timed_out else ""))
    # 掉速诊断：drop < 0.7 的站单独列出来，方便肉眼复核"冲一下后掉速"
    drops = [r for r in res if r["ok"] and r.get("drop") and r["drop"] < 0.7]
    if drops:
        print("[点播] 掉速明显（后半段<70%%前半段）%d 个：%s" % (
            len(drops), "、".join("%s(%.2f)" % (x["name"], x["drop"]) for x in drops[:10])))
    slow = [r for r in res if r["ok"] and r.get("min") and r["min"] < 100]
    if slow:
        print("[点播] 最慢分片<100KB/s（易卡顿）%d 个：%s" % (
            len(slow), "、".join("%s(%.0fKB/s)" % (x["name"], x["min"]) for x in slow[:10])))

    if dry:
        print("[点播] dry-run，不推送")
        return 0
    push_file("home_speed_rank.json", rank_txt, "home speed %s%s" % (
        time.strftime("%Y-%m-%d"), " (partial)" if timed_out else ""))
    push_file("home_results.json", res_txt, "home results %s%s" % (
        time.strftime("%Y-%m-%d"), " (partial)" if timed_out else ""))
    print("[点播] 已推送 home_speed_rank.json / home_results.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
