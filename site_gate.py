#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""源准入闸门（标准化判定，替代“发现一个拉黑一个”）。

对 latest.json 里每个站点做结构化体检，产出 site_gate.json：
  {"updated": "...", "ok": [...], "unknown": [...], "dead": [...],
   "sites": {"<api>": {"name","verdict":"ok|dead|unknown","reason","kind"}}}

判定标准（对所有源一致，不看名字）：
  A. api 不是 http 地址（csp_ 内置爬虫 / jar 内置源）→ unknown：可用但无法判定内容
  B. 请求失败（超时 / 4xx / 5xx / 521 / 523 / 403 挑战页）→ dead
  C. 返回内容与类型不符：
       - JS 源（type=3 或 api 以 .js 结尾）：必须是 JS 代码（import/function/var/const，体积>1500B）
         返回 HTML、验证页、“文件已下架” JSON → dead
       - CMS 源：必须是 JSON（{ 或 [）或 XML（<?xml）→ 否则 dead
  D. type=3 的 JS 源 ext 为空 → unknown（只有引擎没有站点定义，内容不可控）
  E. 其余 → ok

下游用法：
  - check_sources.py：dead 进排除表，不再选进最新配置；
  - make_kids.py：非 ok（dead/unknown）一律不进儿童版（默认拒绝，而不是默认保留）。
人工白名单：gate_allow.json（api 列表），命中即视为 ok。
"""
import json, re, sys, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

UA = "okhttp/3.12.0"
TIMEOUT = 12
WORKERS = 12
RETRY = 2
JS_HINTS = ("import ", "function", "(function", "var ", "const ", "export ", "=>")


def probe(api: str):
    last = ""
    for _ in range(RETRY):
        try:
            req = urllib.request.Request(api, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                body = r.read(200_000).decode("utf-8", "ignore")
                status = r.status
                ctype = (r.headers.get("Content-Type") or "").lower()
            return body, status, ctype, ""
        except urllib.error.HTTPError as e:
            try:
                body = e.read(4096).decode("utf-8", "ignore")
            except Exception:
                body = ""
            return body, e.code, "", "HTTP %s" % e.code
        except Exception as e:
            last = str(e)[:60]
            time.sleep(0.6)
    return "", 0, "", last or "timeout"


def looks_js(body: str) -> bool:
    head = body[:4000]
    if "<html" in head.lower() or "<!doctype" in head.lower():
        return False
    if len(body) < 1500:
        return False
    return any(h in head for h in JS_HINTS)


def looks_cms(body: str) -> bool:
    s = body.lstrip("\ufeff \r\n\t")
    return s.startswith("{") or s.startswith("[") or s.startswith("<?xml") or s.startswith("<rss")


CHALLENGE_HINTS = ("just a moment", "attention required", "cf-challenge", "验证")


def is_challenge(body: str) -> bool:
    low = body[:2000].lower()
    return any(h in low for h in CHALLENGE_HINTS)


def judge(site: dict, allow: set, prev_suspect: set):
    api = str(site.get("api") or "")
    if api in allow:
        return "ok", "白名单"
    if not api.startswith("http"):
        return "unknown", "内置爬虫/无接口，内容不可判定"
    body, status, ctype, note = probe(api)
    if status == 0 or status >= 400 or note:
        # 网络类失败（5xx/超时/403 挑战/429）多为机房 IP 被限，不当场判死：
        # 交给人手实测（registry 家宽连续失败 2 次 / 机房连续 5 天）走淘汰；
        # 只有 404/410 这种“源方明确删除”才在这里直接判死。
        if status in (404, 410):
            return "dead", "HTTP %s（源已下架）" % status
        return "suspect", note or ("HTTP %s" % status)
    is_js = site.get("type") == 3 or api.split("?")[0].endswith(".js")
    if is_js:
        if not looks_js(body):
            return "dead", "非JS内容（HTML/验证页/下架页）"
        if site.get("type") == 3 and not str(site.get("ext") or "").strip():
            return "unknown", "type3 只有引擎、ext 为空，站点定义缺失"
        return "ok", ""
    if not looks_cms(body):
        return "dead", "非CMS响应（%s，%dB）" % (ctype, len(body))
    return "ok", ""


def main():
    latest = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    dst = Path(sys.argv[2] if len(sys.argv) > 2 else "site_gate.json")
    allow_path = Path(sys.argv[3] if len(sys.argv) > 3 else "gate_allow.json")
    sites = json.loads(latest.read_text(encoding="utf-8")).get("sites") or []
    prev_suspect = set()
    if dst.exists():
        try:
            prev = json.loads(dst.read_text(encoding="utf-8"))
            prev_suspect = {a for a, v in (prev.get("sites") or {}).items()
                            if v.get("verdict") in ("suspect", "unknown")}
        except Exception:
            prev_suspect = set()
    allow = set()
    if allow_path.exists():
        try:
            allow = set(json.loads(allow_path.read_text(encoding="utf-8")).get("allow") or [])
        except Exception:
            pass
    out, counts = {}, {"ok": 0, "unknown": 0, "suspect": 0, "dead": 0}
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {ex.submit(judge, s, allow, prev_suspect): s for s in sites}
        for fu in as_completed(futs):
            s = futs[fu]
            try:
                verdict, reason = fu.result()
            except Exception as e:
                verdict, reason = "unknown", "判定异常:%s" % e
            out[s.get("api") or s.get("name")] = {"name": s.get("name"), "verdict": verdict,
                                                  "reason": reason, "kind": s.get("type")}
            counts[verdict] = counts.get(verdict, 0) + 1
    dst.write_text(json.dumps({"updated": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
                               "counts": counts, "sites": out},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[闸门] ok {counts['ok']} / unknown {counts['unknown']} / suspect {counts['suspect']} / dead {counts['dead']}")
    for a, v in out.items():
        if v["verdict"] != "ok":
            print(f"[闸门] {v['verdict']:7s} {v['name']}：{v['reason']}")


if __name__ == "__main__":
    main()
