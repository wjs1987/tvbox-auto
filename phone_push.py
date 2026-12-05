#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
手机端：把 speed_par.sh 的 196 站测速结果转成家宽速度排名，
套用三组排序后推送 latest.json + home_speed_rank.json 到 GitHub。

纯标准库，Termux 免 pip。用法:
    python push_rank.py              # 正常：测速结果 -> 排序 -> 推送
    python push_rank.py --dry-run    # 只预览，不推送（本地验证用）
"""
import json, re, os, time, base64, ssl, urllib.request, urllib.error

TOKEN = "gho_替换成你的token"  # 入库版不含token，手机部署版已带token
REPO = "WJS1987/tvbox-auto"
BRANCH = "main"
GH = "https://api.github.com"
DRY = "--dry-run" in __import__("sys").argv

CTX = ssl.create_default_context()
OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    urllib.request.HTTPSHandler(context=CTX))


def find(*paths):
    for p in paths:
        if p and os.path.exists(p):
            return p
    return None


RESULT = find("/sdcard/Download/speed_big.txt", "speed_big.txt",
              "/data/local/tmp/speed_big.txt")
SITES = find("sites_merged.txt",
             "/data/local/tmp/sites_big.txt",
             "/sdcard/Download/sites_big.txt")

if not RESULT or not SITES:
    print("[错误] 找不到测速结果或 196 站名单：%s / %s" % (RESULT, SITES))
    raise SystemExit(1)


def gh_get_raw(path):
    """走 API 读文件，绕过 gh-proxy 的 CDN 缓存。"""
    url = "%s/repos/%s/contents/%s?ref=%s&t=%d" % (
        GH, REPO, path, BRANCH, int(time.time()))
    req = urllib.request.Request(url, headers={
        "Authorization": "token " + TOKEN,
        "Accept": "application/vnd.github.raw+json",
        "User-Agent": "phone-rank"})
    with OPENER.open(req, timeout=30) as r:
        return r.read().decode("utf-8")


def push_file(path, content, msg, retries=3):
    """带 sha 重取重试，避开与 GitHub Actions 同时写文件的 409/412 冲突。"""
    for attempt in range(retries):
        try:
            meta = "%s/repos/%s/contents/%s?ref=%s" % (GH, REPO, path, BRANCH)
            req = urllib.request.Request(meta, headers={
                "Authorization": "token " + TOKEN,
                "Accept": "application/vnd.github+json",
                "User-Agent": "phone-rank"})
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
                         "User-Agent": "phone-rank"})
            with OPENER.open(req2, timeout=30) as r:
                return r.status
        except urllib.error.HTTPError as e:
            if e.code in (409, 412, 422) and attempt < retries - 1:
                print("  [重试] %s HTTP %s，2 秒后重取 sha" % (path, e.code), flush=True)
                time.sleep(2)
                continue
            raise
    return 0


def norm(u):
    u = (u or "").lower().replace("https://", "").replace("http://", "")
    return u.split("?")[0].rstrip("/")


def nname(n):
    return re.sub(r"\s+", "", n or "")


# ---------- 1. 读测速结果（同名取最快）----------
measured = {}
for line in open(RESULT, encoding="utf-8", errors="ignore"):
    line = line.strip()
    if "|" not in line:
        continue
    name, rest = line.split("|", 1)
    m = re.match(r"^([0-9.]+)$", rest.strip())
    if m and float(m.group(1)) > 0:
        sp = float(m.group(1))
        if name not in measured or sp > measured[name]:
            measured[name] = sp

# ---------- 2. 名单 name -> api ----------
name2api = {}
for line in open(SITES, encoding="utf-8", errors="ignore"):
    parts = line.strip().split("|")
    if len(parts) >= 2:
        name2api.setdefault(parts[0], parts[1])

print("[结果] %s: 测出 %d 个源的速度" % (RESULT, len(measured)), flush=True)
print("[名单] %s: %d 个采集站" % (SITES, len(name2api)), flush=True)

# ---------- 3. 拉线上最新配置（无缓存）----------
latest = json.loads(gh_get_raw("latest.json"))
print("[配置] 线上 %d 个源" % len(latest.get("sites", [])), flush=True)

# ---------- 4. 生成排名（api 优先，保留旧排名中本次未测到的源）----------
entries = {}
for name, sp in measured.items():
    api = name2api.get(name, "")
    entries[norm(api) or nname(name)] = {"name": name, "api": api, "speed": sp}

try:
    old = json.loads(gh_get_raw("home_speed_rank.json"))
    kept = 0
    for r in old.get("rank", []):
        k = norm(r.get("api")) or nname(r.get("name"))
        if k not in entries and r.get("speed"):
            entries[k] = {"name": r.get("name"), "api": r.get("api", ""),
                          "speed": r["speed"]}
            kept += 1
    print("[排名] 沿用上次未重测的 %d 个源" % kept, flush=True)
except Exception as e:
    print("[排名] 读取旧排名失败(忽略): %s" % e, flush=True)

api2key = {}
for s in latest["sites"]:
    api2key.setdefault(norm(s.get("api")), s.get("key"))
for k, e in entries.items():
    e["key"] = api2key.get(norm(e.get("api")), "")

rank = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "unit": "KB/s",
        "source": "home broadband single-connection, phone 196 sites",
        "rank": [e for e in entries.values() if e.get("speed")]}
print("[排名] 合计 %d 个源" % len(rank["rank"]), flush=True)

# ---------- 5. 排序：速度前8 → 网盘/4K → 未测原位 → 其余快源 → 慢源 ----------
# 客户端搜索是 20 线程 × 30 秒总超时，一次最多跑完前 ~40 个站，超出直接丢弃。
# 网盘/4K 类无测速记录，原本沉在末尾永远搜不到，故固定插到前 8 名之后。
PAN_HINT = re.compile(r"(4K|4k|网盘|云盘|磁力|秒播|综合|盘迷|原盘|全盘|玩偶|木偶|花卷|观影)")


def is_pan(s):
    api = str(s.get("api") or "")
    if not api.startswith("csp_"):
        return False
    if api == "csp_UuSs":          # 已知缺类，必抛 ClassNotFound，不占搜索位
        return False
    return bool(PAN_HINT.search(s.get("name") or ""))


top8_api = {k for _, k in sorted(
    ((v, k) for k, v in speed_api.items() if v is not None), reverse=True)[:8]}


def home_rank(s):
    sp = speed_api.get(norm(s.get("api")))
    if sp is None:
        nm = nname(s.get("name"))
        for n, v in speed_name.items():
            if n and (n in nm or nm in n):
                sp = v
                break
    if sp is not None and norm(s.get("api")) in top8_api:
        return (0, -sp, 0)
    if is_pan(s):
        return (1, -(sp or 0), old_idx[id(s)])
    if sp is None:
        return (2, old_idx[id(s)], 0)
    if sp >= 10:
        return (3, -sp, 0)
    return (4, sp, old_idx[id(s)])


latest["sites"].sort(key=home_rank)

# —— 网盘/4K 站换 p_ 前缀新 key ——
# FongMi 的 AppDatabase site 表按 key 记 searchable，Site.sync() 用
# setSearchable(Math.max(1, item.getSearchable()))；本地若为 2（曾关搜索）会把
# 配置的 1 覆盖成 2，该站永久不进搜索。换新 key 后本地无记录，配置才生效。
_rk = 0
for _s in latest["sites"]:
    if is_pan(_s) and _s.get("searchable") == 1:
        _k = _s.get("key") or ""
        if _k and not _k.startswith("p_"):
            _s["key"] = "p_" + _k
            _rk += 1
if _rk:
    print("[网盘换 key] %d 个站点改用 p_ 前缀" % _rk, flush=True)

top = sorted(rank["rank"], key=lambda x: -x["speed"])[:6]
print("[TOP6] " + ", ".join("%s %.0f" % (e["name"], e["speed"]) for e in top), flush=True)
print("[前8] " + " / ".join(s.get("name", "") for s in latest["sites"][:8]), flush=True)
print("[后4] " + " / ".join(s.get("name", "") for s in latest["sites"][-4:]), flush=True)

if DRY:
    print("[dry-run] 仅预览，未推送", flush=True)
    raise SystemExit(0)

# ---------- 6. 推送（[skip ci] 避免触发 update.yml 从零重建覆盖排序）----------
stamp = time.strftime("%Y-%m-%d %H:%M")
content = json.dumps(latest, ensure_ascii=False, separators=(",", ":"))
print("[推送] latest.json ...", flush=True)
print("  HTTP %s" % push_file(
    "latest.json", content,
    "perf: 手机定时测速重排(196站家宽实测 %s) [skip ci]" % stamp), flush=True)

print("[推送] home_speed_rank.json ...", flush=True)
print("  HTTP %s" % push_file(
    "home_speed_rank.json",
    json.dumps(rank, ensure_ascii=False, indent=1),
    "chore: 手机定时更新家宽速度排名(%s) [skip ci]" % stamp), flush=True)

print("===== 完成: 测速 %d / 排名 %d / 配置 %d 源 =====" %
      (len(measured), len(rank["rank"]), len(latest["sites"])), flush=True)
