#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""手机端点播测速：名单全部来自 GitHub，手机不保存任何站点名单。

流程：拉 test_queue.json（GitHub 每天生成的"在册站点 + 新源"清单）
      -> 写成 queue.txt -> 调 speed_par.sh 并行测速
      -> 回传 home_speed_rank.json（给构建排序用）+ home_results.json（给名单状态流转用）
"""
import json, os, subprocess, sys, time, base64, ssl, urllib.request, urllib.error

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
        return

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
    env = dict(os.environ, SPEED_TMPD=os.path.join(HOME, "speed_parts"))
    t0 = time.time()
    p = subprocess.run(["sh", os.path.join(HOME, "speed_par.sh"), qpath, rpath, "8"],
                       env=env, capture_output=True, timeout=1800)
    out = (p.stdout or b"").decode("utf-8", "ignore")
    print(out[-1500:])
    if p.returncode != 0:
        print("[点播] speed_par.sh 退出码 %s" % p.returncode)

    results = {}
    if os.path.exists(rpath):
        for line in open(rpath, encoding="utf-8", errors="ignore"):
            parts = line.rstrip("\n").split("|")
            if len(parts) < 2:
                continue
            name, val = parts[0], parts[1]
            if val == "FAIL":
                results[name] = {"ok": False, "speed": 0.0,
                                 "note": parts[2] if len(parts) > 2 else "fail"}
            else:
                # 第 3 段是首页 20 个 vod_id（内容指纹），用于构建侧识别同一库的多个入口
                ids = parts[2].strip().strip(",") if len(parts) > 2 else ""
                try:
                    results[name] = {"ok": True, "speed": float(val), "note": "", "ids": ids}
                except ValueError:
                    results[name] = {"ok": False, "speed": 0.0, "note": "parse"}

    rank, res = [], []
    for tag, it in indexed:
        name, api = it.get("name") or "unnamed", it.get("api") or ""
        r = results.get(tag) or {"ok": False, "speed": 0.0, "note": "not-tested"}
        res.append({"name": name, "api": api, "ok": r["ok"],
                    "speed": r["speed"], "note": r["note"],
                    "ids": r.get("ids") or ""})
        if r["ok"]:
            rank.append({"name": name, "api": api,
                         "key": it.get("key") or "", "speed": r["speed"]})

    rank.sort(key=lambda x: -x["speed"])
    now = time.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    rank_txt = json.dumps({"updated": now, "rank": rank}, ensure_ascii=False, indent=1)
    res_txt = json.dumps({"updated": now, "results": res}, ensure_ascii=False, indent=1)
    open(os.path.join(HOME, "home_speed_rank.json"), "w", encoding="utf-8").write(rank_txt)
    open(os.path.join(HOME, "home_results.json"), "w", encoding="utf-8").write(res_txt)

    ok = sum(1 for r in res if r["ok"])
    print("[点播] 完成：可用 %d / %d，耗时 %.0f 秒" % (ok, len(res), time.time() - t0))
    if dry:
        print("[点播] dry-run，不推送")
        return
    push_file("home_speed_rank.json", rank_txt, "home speed %s" % time.strftime("%Y-%m-%d"))
    push_file("home_results.json", res_txt, "home results %s" % time.strftime("%Y-%m-%d"))
    print("[点播] 已推送 home_speed_rank.json / home_results.json")


if __name__ == "__main__":
    main()
