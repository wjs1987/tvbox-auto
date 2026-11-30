#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""手机端“首页信息体检”：不测播放，只判断每个站点首页能不能正常出内容。

客户端打开一个站点的第一步是 api?ac=list：
- type=0 必须返回 XML（<?xml / <rss），type=1 必须返回 JSON；
- 返回 HTML、空白、404/5xx、连接失败 → 点进去就是空白页。

结果写 home_probe.json 回传，构建端按“连续坏”决定隐藏，恢复后自动取消隐藏。
"""
import json, os, time, base64, ssl, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

REPO = "WJS1987/tvbox-auto"
BRANCH = "main"
GH = "https://api.github.com"
UA = {"User-Agent": "okHttp/Mod-1.5.0.0"}
TIMEOUT = 10


def token():
    t = os.environ.get("GH_TOKEN")
    if t:
        return t.strip()
    p = os.path.expanduser("~/.gh_token")
    if os.path.exists(p):
        return open(p).read().strip()
    raise SystemExit("缺少 GitHub token")


TOKEN = token()
CTX = ssl.create_default_context()
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                     urllib.request.HTTPSHandler(context=CTX))


def gh_get_raw(path):
    url = "%s/repos/%s/contents/%s?ref=%s&t=%d" % (GH, REPO, path, BRANCH, int(time.time()))
    req = urllib.request.Request(url, headers={"Authorization": "token " + TOKEN,
                                               "Accept": "application/vnd.github.raw+json",
                                               "User-Agent": "site-probe"})
    with OPENER.open(req, timeout=40) as r:
        return r.read().decode("utf-8")


def push_file(path, content, msg):
    payload = {"message": msg, "branch": BRANCH,
               "content": base64.b64encode(content.encode()).decode()}
    # 文件已存在时必须带 sha，否则 GitHub 返回 422
    try:
        req = urllib.request.Request("%s/repos/%s/contents/%s?ref=%s&t=%d" % (GH, REPO, path, BRANCH, int(time.time())),
                                     headers={"Authorization": "token " + TOKEN,
                                              "Accept": "application/vnd.github+json",
                                              "User-Agent": "site-probe"})
        with OPENER.open(req, timeout=30) as r:
            payload["sha"] = json.loads(r.read().decode()).get("sha")
    except Exception:
        pass
    data = json.dumps(payload).encode()
    req = urllib.request.Request("%s/repos/%s/contents/%s" % (GH, REPO, path), data=data, method="PUT",
                                 headers={"Authorization": "token " + TOKEN,
                                          "Content-Type": "application/json", "User-Agent": "site-probe"})
    with OPENER.open(req, timeout=40) as r:
        return r.status


def probe(s):
    api = str(s.get("api") or "").strip()
    url = api if "ac=" in api else api.rstrip("/") + ("&" if "?" in api else "?") + "ac=list"
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=TIMEOUT)
        code, body = r.status, r.read(4000)
    except urllib.error.HTTPError as e:
        return {"api": api, "name": s.get("name"), "type": int(s.get("type") or 0),
                "verdict": "http_%d" % e.code, "code": e.code, "size": 0}
    except Exception:
        return {"api": api, "name": s.get("name"), "type": int(s.get("type") or 0),
                "verdict": "unreachable", "code": 0, "size": 0}
    t = body.decode("utf-8", "ignore").lstrip("\ufeff").lstrip()
    low = t[:200].lower()
    typ = int(s.get("type") or 0)
    if not t:
        v = "empty"
    elif low.startswith("<!doctype") or low.startswith("<html"):
        v = "html"
    elif t[:1] in "{[":
        v = "json" if typ == 1 else "json_on_xml"
    elif t.startswith("<?xml") or "<rss" in low or "<list" in low:
        v = "xml" if typ == 0 else "xml_on_json"
    else:
        v = "unknown"
    return {"api": api, "name": s.get("name"), "type": typ, "verdict": v, "code": code, "size": len(body)}


def main():
    cfg = json.loads(gh_get_raw("latest.json"))
    sites = [s for s in cfg.get("sites") or []
             if str(s.get("api") or "").startswith("http") and int(s.get("type") or 0) != 3]
    with ThreadPoolExecutor(max_workers=8) as ex:
        res = list(ex.map(probe, sites))
    out = {"updated": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"), "results": res}
    ok = sum(1 for r in res if r["verdict"] in ("xml", "json"))
    bad = [r for r in res if r["verdict"] not in ("xml", "json")]
    path = os.path.join(os.path.expanduser("~"), "home_probe.json")
    open(path, "w", encoding="utf-8").write(json.dumps(out, ensure_ascii=False, indent=1))
    push_file("home_probe.json", json.dumps(out, ensure_ascii=False, indent=1),
              "phone: 首页形态体检 %d/%d 正常" % (ok, len(res)))
    print("[体检] %d 站：正常 %d，异常 %d" % (len(res), ok, len(bad)))
    for r in bad:
        print("  %-12s %s (%s)" % (r["verdict"], r["name"], r["api"]))


if __name__ == "__main__":
    main()
