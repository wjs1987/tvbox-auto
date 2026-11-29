#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TVBox/OK影视 源自动采集 + 检测 + 生成工具 v2

流程（--auto 全自动模式）：
  1. 爬取 sources_pool.json 里的聚合配置站（含多仓递归展开）
  2. 提取所有 点播源(sites) 和 直播源(lives)，按 (type, api) 去重
  3. 并发检测：存活 + 延迟 + 质量评分（返回片单数据量）
  4. 生成 latest.json（只含合格源，按速度排序）+ report.md 检测报告

其他模式：
  python check_sources.py <文件> --check     # 旧模式：只检测单个配置文件
  python check_sources.py --auto --crawl-only# 只爬取统计，不联网测源
"""
import argparse
import json
import os
import re
import ssl
import sys
import time
import urllib.request
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

UA_BROWSER = "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
UA_OKHTTP = "okhttp/3.12.0"  # 聚合配置站大多只认 okhttp UA
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE
# 强制直连：测源必须反映真实网络。若本机设了 HTTP_PROXY，urllib 默认走代理，
# 会把"家宽直连可达"的源误判为失效（实测 43333 图片域被代理返回 502）。
# GitHub Actions 上本来就没有代理，行为不变。
OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=CTX))


# ---------- 网络基础 ----------
def ascii_url(u: str) -> str:
    """中文域名/路径转 ASCII，urllib 才能处理（如 肥猫.com）。"""
    try:
        p = urllib.parse.urlsplit(u.strip())
        host = p.hostname or ""
        try:
            host = host.encode("idna").decode()
        except Exception:
            pass
        netloc = host if p.port is None else f"{host}:{p.port}"
        return urllib.parse.urlunsplit((p.scheme, netloc,
                                        urllib.parse.quote(p.path or ""),
                                        urllib.parse.quote(p.query, safe="=&?/:+"), ""))
    except Exception:
        return u


def fetch(url: str, timeout: float = 8, ua: str = UA_OKHTTP, max_bytes: int = 3_000_000,
          headers: dict = None):
    """抓文本。headers 用于携带站点自带请求头（如超级源的 eo_token Cookie）。"""
    try:
        h = {"User-Agent": ua}
        if headers:
            h.update(headers)
        req = urllib.request.Request(ascii_url(url), headers=h)
        with OPENER.open(req, timeout=timeout) as r:
            return r.read(max_bytes).decode("utf-8", errors="replace")
    except Exception:
        return None


def fetch_bytes(url: str, timeout: float = 8, headers: dict = None,
                max_bytes: int = 3_000_000):
    """抓原始字节（jar/zip 校验用）。返回 (bytes|None, 耗时ms)，避免 decode 后字节数失真。"""
    h = {"User-Agent": UA_OKHTTP}
    if headers:
        h.update(headers)
    t0 = time.perf_counter()
    try:
        req = urllib.request.Request(ascii_url(url), headers=h)
        with OPENER.open(req, timeout=timeout) as r:
            return r.read(max_bytes), int((time.perf_counter() - t0) * 1000)
    except Exception:
        return None, int((time.perf_counter() - t0) * 1000)


def parse_config_text(text: str):
    """容错解析配置 JSON（跳过 # 注释行、容忍尾逗号——TVBox 配置常见写法）。"""
    import re as _re
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    body = "\n".join(lines)
    body = _re.sub(r",\s*([}\]])", r"\1", body)  # 去除尾逗号
    try:
        data = json.loads(body)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


# ---------- 爬取聚合配置 ----------
def parse_spider(sp) -> str:
    """spider 字段可能是 'url;md5;...' 格式，取第一段 url。"""
    if not isinstance(sp, str):
        return ""
    first = sp.split(";")[0].strip()
    # 很多仓把 jar 伪装成 .png/.jpg/.txt 等链接，只要求 http 开头即可，
    # 真伪由后续下载验证（大小 >= 10KB 且 ZIP 头 PK）判定
    return first if first.startswith("http") else ""


def crawl_pool(pool_urls: list, timeout: float):
    """BFS 爬取多仓配置（深度 2），返回 (configs列表, 失败列表, 直播源引用列表)。"""
    configs, failed, live_refs = [], [], []
    jar_candidates = set()
    visited = set()
    queue = [(u, 0, "pool") for u in pool_urls]
    while queue:
        url, depth, tag = queue.pop(0)
        if url in visited:
            continue
        visited.add(url)
        text = fetch(url, timeout=timeout)
        if text is None:
            failed.append(f"{tag}: {url[:60]}")
            continue
        cfg = parse_config_text(text)
        if cfg is None:
            # 不是 JSON → 尝试识别为直播列表文件 (m3u / txt genre 格式)
            head = text[:500].lstrip()
            if head.startswith("#EXTM3U") or "#genre#" in head:
                live_refs.append({"name": f"直播-{tag}", "type": 0, "url": url})
            else:
                failed.append(f"解析失败: {url[:60]}")
            continue
        # 多仓格式1: {"urls": ["...", ...]}
        if isinstance(cfg.get("urls"), list) and depth < 2:
            for sub in cfg["urls"]:
                if isinstance(sub, str) and sub.startswith("http"):
                    queue.append((sub, depth + 1, tag + "/sub"))
            continue
        # 多仓格式2: {"storeHouse": [{"sourceUrl": ...}]}
        if isinstance(cfg.get("storeHouse"), list) and depth < 2:
            for item in cfg["storeHouse"]:
                su = (item or {}).get("sourceUrl", "")
                if isinstance(su, str) and su.startswith("http"):
                    queue.append((su, depth + 1, tag + "/house"))
            continue
        if cfg.get("sites"):
            configs.append((tag, url, cfg))
            # 收集该仓自带的 spider jar 候选（type 3 源靠它才能工作）
            sp = parse_spider(cfg.get("spider"))
            if sp:
                jar_candidates.add(sp)
        # JSON 配置里的直播引用（{"name":..., "type":0, "url":"...txt"}）
        for lv in cfg.get("lives", []):
            if isinstance(lv, dict) and lv.get("type") == 0 and isinstance(lv.get("url"), str) \
                    and lv["url"].startswith("http"):
                live_refs.append({"name": lv.get("name") or f"直播-{tag}", "type": 0, "url": lv["url"]})
    return configs, failed, live_refs, jar_candidates


def extract_sites(configs: list) -> list:
    """提取并标准化所有点播源（按 api 去重）。"""
    sites, seen = [], set()
    n = 0
    for tag, src_url, cfg in configs:
        for s in cfg.get("sites", []):
            if not isinstance(s, dict):
                continue
            api = (s.get("api") or "").strip()
            if not api.startswith("http") and not api.startswith("csp_"):
                continue
            key = (s.get("type", 0), api.strip().rstrip("/").lower())
            if key in seen:
                continue
            seen.add(key)
            n += 1
            site = dict(s)
            site["key"] = f"src{n}"
            site["_src"] = tag
            sp = parse_spider(cfg.get("spider"))
            if sp:
                site["_spider"] = sp  # 记录该源所属仓的 jar，便于配对复活 type 3
            sites.append(site)
    return sites


def extract_lives(configs: list) -> list:
    """提取直播频道：[{name, urls:[...]}]，按地址去重。"""
    channels, seen = [], set()
    for tag, src_url, cfg in configs:
        for group in cfg.get("lives", []):
            if not isinstance(group, dict):
                continue
            # 两种字段名都兼容：老配置用 channels，build_live.py 输出用 channel
            for ch in (group.get("channel") or group.get("channels") or []):
                if not isinstance(ch, dict):
                    continue
                urls = ch.get("urls") or []
                u0 = urls[0] if urls else None
                if not u0 or u0 in seen:
                    continue
                seen.add(u0)
                channels.append({"name": ch.get("name", "未命名"), "urls": urls})
    return channels


# ---------- 检测 ----------
def clean_name(name: str) -> str:
    """清理源名称：去 emoji、装饰符号、来源后缀，便于去重和展示。"""
    import re
    n = name or ""
    # 聚合站常把测速信息塞进名字，如 "[128ms https://clun.top/fun.json]｜鸡坤 采集"，先剥掉
    n = re.sub(r"^\[[^\]]*\]\s*", "", n)
    n = re.sub(r"[┃│|｜/\\◆★☆⚡→←➕·•●○]+", " ", n)
    n = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE00-\uFE0F\u2B00-\u2BFF]", "", n)
    n = re.sub(r"\s+", " ", n).strip()
    return n or (name or "").strip()


def api_valid(u: str) -> bool:
    """接口地址合法性：聚合站里经常混进被截断的 api（如 https://x.com/api.），
    这种塞进配置会让 OK影视 校验直接失败，必须在生成端丢掉。"""
    import re
    u = (u or "").strip()
    if u.startswith("csp_") or u.startswith("py_"):
        return True          # TVBox 原生 csp/自定义 JS 源，不是 http 也合法
    if not re.match(r"^https?://[A-Za-z0-9.-]+(:\d+)?(/\S*)?$", u):
        return False
    if u.endswith(".") or u.endswith("/api.") or u.endswith("/api"):
        return False
    host = re.sub(r"^https?://", "", u).split("/")[0].split(":")[0]
    return "." in host and not host.endswith(".")


def play_check(list_url: str, t: int, timeout: float, headers: dict = None):
    """真实可播性测试：优先从列表响应直接找播放链接（多数采集站列表自带），
    找不到再取首部影片详情验证。True=可播 / False=不可播 / None=无法判断。"""
    import re as _re
    try:
        body = fetch(list_url, timeout=timeout, max_bytes=3_000_000, headers=headers)
        if not body:
            return None
        if t == 1:  # JSON
            data = json.loads(body)
            lst = data.get("list") or data.get("vod_list") or []
            if not lst:
                return None
            # 1) 列表自带播放链接
            p = str(lst[0].get("vod_play_url") or "")
            if p and "$" in p:
                return True
            # 2) 请求首部影片详情
            vid = lst[0].get("vod_id") or lst[0].get("id")
            if vid is None:
                return None
            base = list_url.split("?")[0]
            sep = "&" if "?" in list_url else "?"
            for q in (f"ac=detail&ids={vid}", f"ac=videolist&ids={vid}"):
                d = fetch(base + "?" + q, timeout=timeout, max_bytes=3_000_000, headers=headers)
                if not d:
                    continue
                dl = json.loads(d).get("list") or []
                if dl:
                    return bool(str(dl[0].get("vod_play_url") or "") and "$" in dl[0]["vod_play_url"])
            return None
        else:  # XML (type 0)
            # 1) 列表自带播放节点
            if "<dd" in body and "$" in body:
                return True
            # 2) 请求首部影片详情
            m = _re.search(r"<id>([^<]+)</id>", body)
            if not m:
                return None
            base = list_url.split("?")[0]
            sep = "&" if "?" in list_url else "?"
            d = fetch(base + "?" + f"ac=videolist&ids={m.group(1)}", timeout=timeout,
                      max_bytes=3_000_000, headers=headers)
            if not d:
                return None
            return ("<dd" in d and "$" in d)
    except Exception:
        return None


def get_first_play_url(list_url: str, t: int, timeout: float, headers: dict = None):
    """取第一个真实播放直链（m3u8/mp4）。失败返回 None。"""
    import re as _re
    try:
        body = fetch(list_url, timeout=timeout, max_bytes=3_000_000, headers=headers)
        if not body:
            return None
        pu = None
        if t == 1:
            data = json.loads(body)
            lst = data.get("list") or data.get("vod_list") or []
            if lst:
                pu = str(lst[0].get("vod_play_url") or "")
            if not (pu and "$" in pu):
                vid = lst[0].get("vod_id") if lst else None
                if vid is None:
                    return None
                base = list_url.split("?")[0]
                sep = "&" if "?" in list_url else "?"
                d = fetch(base + "?" + f"ac=detail&ids={vid}", timeout=timeout,
                          max_bytes=3_000_000, headers=headers)
                if d:
                    dl = json.loads(d).get("list") or []
                    if dl:
                        pu = str(dl[0].get("vod_play_url") or "")
        else:  # XML
            m = _re.search(r"<dd[^>]*>([^<]+)</dd>", body) or _re.search(r"<play[^>]*>([^<]+)</play>", body)
            pu = m.group(1) if m else ""
            if not (pu and "$" in pu):
                return None
        if not pu or "$" not in pu:
            return None
        first = pu.split("#")[0]
        url = first.split("$", 1)[-1].strip()
        low = url.lower()
        if url.startswith("http") and not any(
                low.startswith(p) for p in ("magnet:", "ed2k:", "thunder:", "115://", "p3p://")):
            return url
        return None
    except Exception:
        return None


def cdn_speed_check(list_url: str, t: int, timeout: float, headers: dict = None):
    """真实播放测速：下载 m3u8 索引 + 第一个视频分片（限512KB），
    返回 MB/s；无法测出返回 None。"""
    try:
        play = get_first_play_url(list_url, t, timeout, headers)
        if not play:
            return None
        segurl = play
        if ".m3u8" in play.lower():
            m3u8 = fetch(play, timeout=timeout, max_bytes=200_000, headers=headers)
            if not m3u8:
                return None
            seg = next((l.strip() for l in m3u8.splitlines()
                        if l.strip().endswith(".ts") and not l.startswith("#")), None)
            if not seg:
                # 索引里可能还有一层 m3u8（master → media playlist）
                sub = next((l.strip() for l in m3u8.splitlines()
                            if l.strip().endswith(".m3u8") and not l.startswith("#")), None)
                if sub:
                    base = play.rsplit("/", 1)[0]
                    if not sub.startswith("http"):
                        sub = urllib.parse.urljoin(play, sub)
                    m3u8 = fetch(sub, timeout=timeout, max_bytes=200_000, headers=headers) or ""
                    seg = next((l.strip() for l in m3u8.splitlines()
                                if l.strip().endswith(".ts") and not l.startswith("#")), None)
                    segurl = sub  # 相对分片路径要基于二级索引解析
            if not seg:
                return None
            segurl = urllib.parse.urljoin(segurl, seg)
        t0 = time.perf_counter()
        body = fetch(segurl, timeout=timeout + 5, max_bytes=512_000, headers=headers)
        if not body:
            return None
        dt = time.perf_counter() - t0
        if dt <= 0.05:
            dt = 0.05
        return round(len(body.encode("utf-8", errors="ignore")) / dt / 1024 / 1024, 2)
    except Exception:
        return None


def test_site(site: dict, timeout: float) -> dict:
    """存活 + 延迟 + 质量评分(片单数量) + 真实可播性。
    type 3 只测 ext 规则文件可达性。"""
    t = site.get("type", 0)
    api = (site.get("api") or "").strip()
    headers = site.get("header") if isinstance(site.get("header"), dict) else None
    name = site.get("name") or site.get("key", "?")
    r = {"site": site, "ok": False, "ms": None, "count": 0, "play": None,
         "cdn_speed": None, "note": ""}
    if t == 3:
        ext = site.get("ext")
        if isinstance(ext, dict):  # 内联规则对象，无需外部文件
            r.update(ok=True, ms=0, note="内联规则")
            return r
        if api.startswith("csp_"):  # 内核内置 CSP 爬虫（云盘搜索/SeedHub 等），无 ext 也有效
            r.update(ok=True, ms=0, note="内置 CSP")
            return r
        url = (ext if isinstance(ext, str) else "").strip()
        if not url or not url.startswith("http"):
            r["note"] = "type3 无 ext"
            return r
        t0 = time.perf_counter()
        body = fetch(url, timeout=timeout, ua=UA_BROWSER)
        if body and len(body) > 20:
            r.update(ok=True, ms=int((time.perf_counter() - t0) * 1000),
                     note="规则文件可达")
        else:
            r["note"] = "ext 不可达"
        return r
    if not api.startswith("http"):
        r["note"] = "api 非法"
        return r
    sep = "&" if "?" in api else "?"
    if t == 1:
        url = api + sep + "ac=list"
    else:
        url = api if "ac=" in api else api + sep + "ac=videolist"
    t0 = time.perf_counter()
    body = fetch(url, timeout=timeout, ua=UA_OKHTTP, max_bytes=500_000, headers=headers)
    if body is None:
        r["note"] = "超时/连接失败"
        return r
    r["ms"] = int((time.perf_counter() - t0) * 1000)
    txt = body.strip()
    low = txt[:3000].lower()
    if "<video" in low or "<list" in low:
        r.update(ok=True, count=txt.count("<video"), note="XML")
    else:
        try:
            data = json.loads(txt)
            lst = data.get("list") if isinstance(data, dict) else data
            if isinstance(data, dict) and data.get("vod_list"):
                lst = data["vod_list"]
            if isinstance(lst, list) and lst:
                r.update(ok=True, count=len(lst), note="JSON")
            else:
                r["note"] = "JSON 无片单"
        except Exception:
            r["note"] = "内容非 XML/JSON"
    if r["ok"] and t in (0, 1):
        r["play"] = play_check(url, t, timeout, headers)  # 真实可播性
        if r["play"] is False:
            r["note"] += " + 播放链接无效"
            r["ok"] = False  # 有片单但播不了 = 判定失效
    if r["ok"] and r["play"] is True:
        r["cdn_speed"] = cdn_speed_check(url, t, timeout, headers)  # 真实视频CDN下载测速
    return r


def test_channel(ch: dict, timeout: float) -> dict:
    url = (ch.get("urls") or [""])[0]
    ok, ms = False, None
    if url:
        t0 = time.perf_counter()
        body = fetch(url, timeout=timeout, ua=UA_BROWSER, max_bytes=60_000)
        ms = int((time.perf_counter() - t0) * 1000)
        if body and ("#EXTM3U" in body[:200] or "<" in body[:200]):
            ok = True
    return {"ch": ch, "ok": ok, "ms": ms}


# ---------- 生成 ----------
def _dedupe_key_name(n: str) -> str:
    """去重用的名字指纹：再去掉所有空白和大小写差异，避免 '天涯资源' / '天涯 资源' 逃过去重。"""
    return re.sub(r"\s+", "", clean_name(n)).lower()


def _dedupe_key_api(u: str) -> str:
    """去重用的接口指纹：同一接口换 http/https、带不带参数都算同一个站。"""
    u = (u or "").lower()
    u = u.replace("https://", "").replace("http://", "")
    return u.split("?")[0].rstrip("/")


_BLOCKED_CACHE = None


def _blocked_hosts() -> set:
    """家宽黑名单域名（home_blocklist.json），命中就不进配置，省得用户点进空白站。"""
    global _BLOCKED_CACHE
    if _BLOCKED_CACHE is None:
        _BLOCKED_CACHE = set()
        p = Path("home_blocklist.json")
        if p.exists():
            try:
                _BLOCKED_CACHE = {str(x).lower() for x in
                                  json.loads(p.read_text(encoding="utf-8")).get("hosts", [])}
            except Exception:
                _BLOCKED_CACHE = set()
    return _BLOCKED_CACHE


def build_latest(seed_cfg: dict, selected_sites: list, alive_channels: list, live_refs: list, spider_url: str) -> dict:
    sites = []
    used_names = set()
    used_apis = set()
    used_keys = set()
    skipped_blocked = []
    for s in selected_sites:
        cn = clean_name(s.get("name", ""))
        nk = _dedupe_key_name(cn)
        api = s.get("api") or ""
        if not api_valid(api):
            continue          # 截断的 api 会让整份配置校验失败，直接不要
        ak = _dedupe_key_api(api) if api.startswith("http") else ""
        if nk in used_names or (ak and ak in used_apis):
            # 同名或同接口 → 只留排名靠前的那一个（validate_config.py 会因重名/重复 key 拦截提交）
            continue
        used_names.add(nk)
        if ak:
            used_apis.add(ak)
        # 家宽黑名单：这些域名在家里打不开，留在配置里只会让用户点到"空白"站点
        if ak and "." in ak:
            host = ak.split("/")[0].lower()
            if host in _blocked_hosts():
                skipped_blocked.append(cn)
                continue
        s = dict(s)
        s["name"] = cn
        # 去掉所有内部标记字段（_src / _spider / _gh_key 等），只把 OK影视 认识的字段写进配置
        for _k in [k for k in list(s.keys()) if k.startswith("_")]:
            s.pop(_k, None)
        s.setdefault("timeout", 15)
        # key 必须非空且唯一，否则 OK影视 配置校验直接失败（聚合站抓来的站经常没有 key）
        k = str(s.get("key") or "").strip()
        if not k or k in used_keys:
            import hashlib
            base = ak or cn or "site"
            k = "s" + hashlib.md5(base.encode("utf-8")).hexdigest()[:8]
            i = 1
            while k in used_keys:
                k = "s" + hashlib.md5(f"{base}#{i}".encode("utf-8")).hexdigest()[:8]
                i += 1
        s["key"] = k
        used_keys.add(k)
        # 字段归一化：聚合站里 categories 经常是字符串、ext 经常不是 JSON，原样带出去会通不过发布校验
        cats = s.get("categories")
        if not isinstance(cats, list):
            if isinstance(cats, str) and cats.strip():
                try:
                    cats = json.loads(cats)
                except Exception:
                    cats = None
            else:
                cats = None
        if isinstance(cats, list):
            vals = [str(c).strip() for c in cats if str(c).strip()]
            if vals:
                s["categories"] = vals
            else:
                s.pop("categories", None)
        else:
            s.pop("categories", None)
        ext = s.get("ext")
        if isinstance(ext, dict):
            s["ext"] = json.dumps(ext, ensure_ascii=False)
        elif isinstance(ext, str) and ext.strip():
            try:
                json.loads(ext)
            except Exception:
                s.pop("ext", None)   # 非 JSON 的 ext（多半是误抓的 URL）对点播源无用，直接丢弃
        sites.append(s)
    # ---------- 固定精选：网盘/磁力爬虫源 ----------
    # OK影视(FongMi)原生迅雷引擎可直接播磁力/ed2k；云盘搜索聚合夸克/UC/阿里等公开分享
    # jar 来自 regtostudy/TVBox_warehouse（PizazzGY 原仓库已失效，此 fork 保持同步）
    # 用 raw 直连：实测 gh-proxy 转 jar 2.7MB 要 51 秒，raw 直连仅 2 秒；
    # 魔屏加载配置时下载 jar 是同步等待，这 50 秒会直接变成黑屏等待。
    PAN_JAR = ("https://raw.githubusercontent.com/"
               "regtostudy/TVBox_warehouse/main/spider.jar")
    sites.extend([
        {"key": "pan_search", "name": "云盘搜索", "type": 3, "api": "csp_PanSearch",
         "jar": PAN_JAR, "searchable": 1, "quickSearch": 1, "filterable": 0, "timeout": 15},
        {"key": "seedhub", "name": "SeedHub磁力", "type": 3, "api": "csp_SeedHub",
         "jar": PAN_JAR, "searchable": 1, "quickSearch": 1, "filterable": 1, "timeout": 15},
        {"key": "new6v", "name": "New6V磁力", "type": 3, "api": "csp_New6v", "jar": PAN_JAR,
         "ext": "https://www.xb6v.com", "searchable": 1, "quickSearch": 1, "filterable": 1, "timeout": 15},
    ])
    if skipped_blocked:
        print(f"[黑名单] 跳过家宽打不开的 {len(skipped_blocked)} 个站: "
              f"{', '.join(skipped_blocked[:8])}")
    lives = list(live_refs)
    if alive_channels:
        lives.append({"group": "精选直播", "channels": alive_channels})
    out = {
        "spider": spider_url or "",
        "sites": sites,
        "lives": lives,
        "parses": [{"name": "Json轮询", "type": 2, "url": "Sequence"}],
        "flags": ["youku", "qq", "iqiyi", "qiyi", "letv", "sohu", "tudou", "pptv", "mgtv", "wasu", "bilibili"],
        "ads": seed_cfg.get("ads", []),
    }
    return out


def grade(ms):
    if ms is None:
        return "?"
    if ms < 800:
        return "极快"
    if ms < 2000:
        return "快"
    if ms < 5000:
        return "一般"
    return "慢"


# ---------- 超级源（全网汇总）置顶 ----------
SUPER_SOURCE_DOMAIN = os.environ.get("SUPER_SOURCE_DOMAIN", "tvbox-juxu-spegz3xv.edgeone.cool")
SUPER_SOURCE_PROJECT = os.environ.get("SUPER_SOURCE_PROJECT", "makers-lxb2wlvf61qz")
SUPER_SOURCE_NAME = "全网汇总"


def mint_super_token(api_token: str):
    """调用 EdgeOne API 为超级源域名签发新的预览访问 token（有效期约 3 小时）。"""
    body = json.dumps({
        "Action": "DescribePagesEncipherToken",
        "Region": "ap-guangzhou",
        "ProjectId": SUPER_SOURCE_PROJECT,
        "Text": SUPER_SOURCE_DOMAIN,
    }).encode()
    req = urllib.request.Request(
        "https://pages-api.cloud.tencent.com/v1", data=body,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + api_token})
    with urllib.request.urlopen(req, timeout=20) as r:
        d = json.loads(r.read().decode())
    resp = d.get("Data", {}).get("Response", d)
    tok = resp.get("Token")
    ts = resp.get("Timestamp")
    if not tok or not ts:
        raise RuntimeError(f"token 签发失败: {str(d)[:200]}")
    return tok, ts


def upsert_super_source(latest: dict, api_token: str) -> bool:
    """在 latest.json 的 sites 列表置顶插入"全网汇总"超级源（带新鲜 token）。"""
    try:
        tok, ts = mint_super_token(api_token)
    except Exception as e:
        print(f"[超级源] token 签发失败，本轮跳过: {e}")
        return False
    # 实测：URL 带 eo_token 会触发 EdgeOne 的 302 换 cookie 流程（FongMi 无 CookieJar 会卡死）；
    # 只有 Cookie 请求头 + 干净 URL 才直连 200。token 只放 header，不放 URL。
    url = f"https://{SUPER_SOURCE_DOMAIN}/api"
    site = {"key": "super", "name": SUPER_SOURCE_NAME, "type": 1, "api": url,
            # FongMi/TV 无 CookieJar，无法跟随 EdgeOne 的 302 换 cookie 流程，
            # 必须把 token 直接放进请求头，才能通过 EdgeOne 域名验证
            "header": {"Cookie": f"eo_token={tok}; eo_time={ts}"},
            # 官方规范字段：style 控制海报卡片样式（竖版海报3:4），timeout 延长汇总源响应时间
            "searchable": 1, "quickSearch": 1, "filterable": 1,
            "style": {"type": "rect", "ratio": 0.75}, "timeout": 20}
    latest["sites"] = [s for s in latest.get("sites", []) if s.get("key") != "super"]
    latest["sites"].insert(0, site)
    print(f"[超级源] 已置顶 {SUPER_SOURCE_NAME}（token 有效期约 3 小时）")
    return True


# ==================== 超级源目录生成（super_catalog.json） ====================
# 将"聚合片单"这一重活从边缘函数挪到流水线：Actions 深挖生成静态目录，
# 边缘函数只做秒级加载+内存检索，根治 KV 未批期间冷启动 9 秒重建的卡顿。

FIXED_CLASSES_PY = [
    {"type_id": "c_all", "type_name": "全部"},
    {"type_id": "c_movie", "type_name": "电影"},
    {"type_id": "c_tv", "type_name": "剧集"},
    {"type_id": "c_variety", "type_name": "综艺"},
    {"type_id": "c_anime", "type_name": "动漫"},
    {"type_id": "c_doc", "type_name": "纪录"},
]
CAT_RULES_PY = [
    (re.compile(r"电影|院线|动作|喜剧|爱情|科幻|恐怖|剧情|战争|犯罪|奇幻|冒险|灾难"), "c_movie"),
    (re.compile(r"剧|连续|国产|港台|韩|美|海外"), "c_tv"),
    (re.compile(r"综艺|娱乐|真人秀|脱口"), "c_variety"),
    (re.compile(r"动漫|动画|番剧|漫画"), "c_anime"),
    (re.compile(r"纪录|纪实|解说"), "c_doc"),
]
MAIN_CAT_PY = re.compile(r"电影|剧集|电视剧|综艺|动漫|动画|片|连续")

# 家庭网络实测稳定失效的源（GitHub 海外机房测出来是活的，但国内连不上，点进去一直转圈）。
# 2026-11-27 家里网络两轮探测均为 0 成功。按完整 API 地址匹配，避免误杀同域名的正常源。
# 源若日后恢复，从本列表删除对应行即可重新入选。
HOME_DEAD_APIS = [
    "https://ikunzyapi.com/api.php/provide/vod",
    "https://apilj.com/api.php/provide/vod/at/json/",
    "https://shayuapi.com/api.php/provide/vod/",
    "https://lbapi9.com/api.php/provide/vod/at/xml",
    "https://jszyapi.com/api.php/provide/vod/",
    "https://suoniapi.com/api.php/provide/vod/",
    "https://suoniapi.com/api.php/provide/vod/?ac=list",
    "http://api.xinlangapi.com/xinlangapi.php/provide/vod/",
    "http://caiji.dyttzyapi.com/api.php/provide/vod/from/dyttm3u8/at/m3u8/",
    "http://caiji.dyttzyapi.com/api.php/provide/vod",
]


def is_home_dead(site: dict) -> bool:
    """站点 API 是否在家庭网络实测失效名单里（去尾部斜杠后精确匹配）。"""
    api = str(site.get("api") or "").strip().rstrip("/")
    return any(api == str(d).strip().rstrip("/") for d in HOME_DEAD_APIS)


def norm_name_py(s: str) -> str:
    """对齐 JS normName: toLowerCase + 去除空白/标点/符号。"""
    import unicodedata
    s = str(s or "").lower()
    out = []
    for ch in s:
        cat = unicodedata.category(ch)
        if ch.isspace() or cat.startswith(("P", "S")):
            continue
        out.append(ch)
    return "".join(out)


def js_hash_id(s: str) -> str:
    """对齐 JS hashId: uint32 h*131+charCodeAt, base36, 前缀 m。charCodeAt 按 UTF-16 码元。"""
    units = s.encode("utf-16-le")
    h = 0
    for i in range(0, len(units), 2):
        code = units[i] | (units[i + 1] << 8)
        h = (h * 131 + code) & 0xFFFFFFFF
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    if h == 0:
        b36 = "0"
    else:
        b36 = ""
        while h:
            b36 = digits[h % 36] + b36
            h //= 36
    return "m" + b36


def classify_py(name: str, cat: str, remarks: str) -> str:
    """对齐 JS 分类规则：第N期优先判综艺，再按关键词顺序匹配。"""
    if re.search(r"第\d+期", remarks or ""):
        return "c_variety"
    for rx, cid in CAT_RULES_PY:
        if rx.search(cat or "") or rx.search(name or ""):
            return cid
    return "c_all"


def build_super_catalog(selected_sites: list, timeout: float = 8,
                        latest_pages: int = 20, cat_pages: int = 12,
                        max_cats: int = 20, max_items: int = 30000,
                        max_lines: int = 4) -> dict:
    """深挖各上游源生成汇总目录（去重+多源线路+分类），输出超级源静态目录。"""
    upstreams = [s for s in selected_sites
                 if s.get("type", 0) in (0, 1) and s.get("api") and not is_home_dead(s)]
    if not upstreams:
        return {"updated": "", "upstreams": [], "classes": FIXED_CLASSES_PY, "items": []}
    print(f"[目录] 深挖 {len(upstreams)} 个上游（最新{latest_pages}页 + 主流分类{cat_pages}页）...")

    def sep(u):
        return "&" if "?" in u else "?"

    def pjson(u):
        # 部分采集站对并发突发限流：失败退避重试2次（0.5s/1.5s）
        for delay in (0, 0.5, 1.5):
            if delay:
                time.sleep(delay)
            try:
                return json.loads(fetch(u, timeout=timeout, ua=UA_OKHTTP))
            except Exception:
                continue
        return None

    jobs = []  # (src_name, api, v)
    for site in upstreams:
        api = site["api"]
        base = f"{api}{sep(api)}"
        # 1) 分类表
        cls = pjson(api) or {}
        cat_list = [(str(c.get("type_id")), str(c.get("type_name") or ""))
                    for c in (cls.get("class") or []) if c.get("type_id") is not None]
        # 2) 探测 t 参数是否有效：无效的源（如淘片）改为往深翻页
        first = pjson(f"{base}ac=list&pg=1")
        t_ok = False
        if cat_list and first and first.get("list"):
            probe = pjson(f"{base}ac=list&t={cat_list[0][0]}&pg=1")
            fids = [v.get("vod_id") for v in first.get("list", [])[:10]]
            pids = [v.get("vod_id") for v in (probe or {}).get("list", [])[:10]]
            t_ok = bool(pids) and pids != fids  # 同页码下列表不同=分类过滤生效
        # 3) 生成抓取 URL
        urls = []
        if t_ok:
            main = [c for c in cat_list if MAIN_CAT_PY.search(c[1])]
            rest = [c for c in cat_list if c not in main]
            for _tid, _cname in (main + rest)[:max_cats]:
                urls += [f"{base}ac=list&t={_tid}&pg={p}" for p in range(1, cat_pages + 1)]
        else:
            # t 无效：深翻最新列表（片库按更新排序，翻得越深片越多）
            urls = [f"{base}ac=list&pg={p}" for p in range(1, latest_pages + 1)]
        for u in urls:
            jobs.append((site.get("name") or "", api, u))
        print(f"[目录] {site.get('name','')[:12]}: t参数{'有效' if t_ok else '无效(深翻页)'}，任务 {len(urls)} 个")

    print(f"[目录] 共 {len(jobs)} 个抓取任务，并发拉取 ...")
    fetched = {}  # api -> list of (src_name, data)
    def work(job):
        name, api, u = job
        d = pjson(u)
        return (name, api, d)
    # 注意：采集站对高并发限流（16并发全被拒），用低并发+重试保证成功率
    with ThreadPoolExecutor(max_workers=6) as ex:
        for name, api, d in ex.map(work, jobs):
            if d and isinstance(d.get("list"), list):
                fetched.setdefault(api, []).append((name, d))

    # 3) 去重合并（按源优先级，同片名保留多源作备用线路）
    seen = {}
    for site in upstreams:  # 按排名顺序处理，保证优先级
        api = site["api"]
        src_name = site.get("name") or ""
        for _name, d in fetched.get(api, []):
            for v in d["list"]:
                vn = v.get("vod_name")
                if not vn or v.get("vod_id") is None:
                    continue
                vn = str(vn)
                key = norm_name_py(vn)
                if not key:
                    continue
                entry = seen.get(key)
                if entry:
                    if len(entry["srcs"]) < max_lines:
                        entry["srcs"].append({"oid": str(v["vod_id"]), "api": api, "name": src_name})
                    continue
                seen[key] = {
                    "id": js_hash_id(key),
                    "name": vn,
                    "pic": str(v.get("vod_pic") or ""),
                    "remarks": str(v.get("vod_remarks") or ""),
                    "cat": classify_py(str(vn), str(v.get("type_name") or ""), str(v.get("vod_remarks") or "")),
                    "srcs": [{"oid": str(v["vod_id"]), "api": api, "name": src_name}],
                }

    items = list(seen.values())[:max_items]
    catalog = {
        "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "upstreams": [s.get("name") or "" for s in upstreams],
        "classes": FIXED_CLASSES_PY,
        "items": items,
    }
    print(f"[目录] 完成：{len(items)} 部去重片单（深挖前合并 {sum(len(e['srcs']) for e in seen.values())} 条记录）")
    return catalog


def write_report(path, alive_sites, dead_sites, alive_ch, dead_ch, crawl_failed, crawl_stats, selected_sites):
    alive_sites.sort(key=lambda r: (r["play"] is not True, -min(r["count"], 50), -(r.get("cdn_speed") or 0), r["ms"] or 99999))
    selected_keys = {id(s) for s in selected_sites}
    L = ["# 源自动采集检测报告", "",
         "> 注意：本报告延迟由 GitHub 海外机房测得，**不代表国内家庭网络的真实速度**。",
         "> 国内实测请在家里电脑运行 `python device_test.py`，生成 `device_report.md`。", "",
         f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
         f"- 爬取聚合配置：{crawl_stats}",
         f"- 点播源：采集去重 {len(alive_sites) + len(dead_sites)} → 存活 {len(alive_sites)} / 失效 {len(dead_sites)}"
         f" → **精选保留 {len(selected_sites)} 个**（可播性+片单量+速度综合排名）",
         f"- 直播频道：去重 {len(alive_ch) + len(dead_ch)} → 存活 {len(alive_ch)}",
         f"- 配置站失效：{len(crawl_failed)} 个", "",
         "## 点播源（综合排名，✔=已确认可播）", "",
         "| 精选 | 可播 | 速度 | 延迟 | 片单数 | 名称 |", "|---|---|---|---|---|---|"]
    for r in alive_sites[:80]:
        star = "⭐" if id(r["site"]) in selected_keys else ""
        play = {True: "✔", False: "✘"}.get(r.get("play"), "?")
        L.append(f"| {star} | {play} | {grade(r['ms'])} | {r['ms']}ms | {r['count']} | {r['site'].get('name','')} |")
    L += ["", "## 失效点播源（前40）", "", "| 名称 | 原因 |", "|---|---|"]
    for r in dead_sites[:40]:
        L.append(f"| {r['site'].get('name','')} | {r['note']} |")
    Path(path).write_text("\n".join(L), encoding="utf-8")


# ---------- 旧模式：检测单个文件 ----------
def legacy_mode(args):
    p = Path(args.legacy)
    raw = p.read_text(encoding="utf-8-sig")
    lines = [ln for ln in raw.splitlines() if not ln.lstrip().startswith("#")]
    cfg = json.loads("\n".join(lines))
    sites = cfg.get("sites", [])
    seen, deduped = set(), []
    for s in sites:
        key = (s.get("type", 0), (s.get("api") or "").strip().rstrip("/").lower())
        if key in seen:
            continue
        seen.add(key)
        deduped.append(s)
    print(f"[解析] {len(sites)} → 去重 {len(deduped)}")
    if not args.check:
        return
    results = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(test_site, s, args.timeout) for s in deduped]
        for i, f in enumerate(as_completed(futs), 1):
            results.append(f.result())
            if i % 20 == 0 or i == len(futs):
                print(f"[进度] {i}/{len(futs)}")
    alive = [r for r in results if r["ok"]]
    alive.sort(key=lambda r: (r["count"] == 0, r["ms"] or 99999))
    out_cfg = dict(cfg)
    out_cfg["sites"] = [r["site"] for r in alive]
    Path(str(p.with_name(p.stem + "_clean.json"))).write_text(
        json.dumps(out_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[结果] 存活 {len(alive)} / 失效 {len(results) - len(alive)}")


# ---------- 全自动模式 ----------
def auto_mode(args):
    pool = json.loads(Path(args.pool).read_text(encoding="utf-8"))
    urls = [u for u in (pool if isinstance(pool, list) else pool.get("urls", []))
            if isinstance(u, str) and u.startswith("http")]
    print(f"[爬取] 聚合配置站 {len(urls)} 个 ...")
    configs, failed, live_refs, jar_candidates = crawl_pool(urls, args.timeout)
    crawl_stats = f"成功 {len(configs)} / 失败 {len(failed)}"
    print(f"[爬取] {crawl_stats}")

    sites = extract_sites(configs)
    channels = extract_lives(configs)
    # 用户的种子配置也参与（视为一个来源）
    if args.seed and Path(args.seed).exists():
        try:
            seed = parse_config_text(Path(args.seed).read_text(encoding="utf-8-sig"))
            if seed:
                sites += extract_sites([("seed", "local", seed)])
                channels += extract_lives([("seed", "local", seed)])
        except Exception:
            pass

    # GitHub 每日发现（discover_github.py 产出）：直接并入候选池，省掉二次抓取
    if args.extra and Path(args.extra).exists():
        try:
            ex = json.loads(Path(args.extra).read_text(encoding="utf-8"))
            ex_sites = [s for s in ex.get("sites", [])
                        if isinstance(s, dict) and api_valid(s.get("api"))]
            sites += [dict(s, _src="github") for s in ex_sites]
            n_ref = 0
            for r in ex.get("live_refs") or []:
                if isinstance(r, dict) and str(r.get("url", "")).startswith("http"):
                    live_refs.append({"name": r.get("name") or "GH直播", "url": r["url"]})
                    n_ref += 1
            print(f"[GitHub] 并入发现源 {len(ex_sites)} 个，直播引用 {n_ref} 个")
        except Exception as e:
            print(f"[GitHub] 合并失败(忽略): {e}")

    # 线上现有配置也并进候选池：保证每日重建"只增不减"，
    # 手机辛苦测出的好源不会因为本轮聚合站没爬到就被丢掉（历史问题：59 站重建后只剩 37 站）
    prev_out = Path(args.out)
    if prev_out.exists():
        try:
            prev = json.loads(prev_out.read_text(encoding="utf-8"))
            prev_sites = [s for s in prev.get("sites", [])
                          if isinstance(s, dict) and api_valid(s.get("api"))]
            sites += [dict(s, _src="prev") for s in prev_sites]
            print(f"[并入] 线上现有 {len(prev_sites)} 个站并入候选池")
        except Exception as e:
            print(f"[并入] 读取线上配置失败(忽略): {e}")

    # 兜底去重
    seen, deduped = set(), []
    for s in sites:
        key = (s.get("type", 0), (s.get("api") or "").strip().rstrip("/").lower())
        if key in seen:
            continue
        seen.add(key)
        deduped.append(s)
    seen_u, ch_deduped = set(), []
    for c in channels:
        u0 = (c.get("urls") or [""])[0]
        if u0 and u0 not in seen_u:
            seen_u.add(u0)
            ch_deduped.append(c)
    # 直播源引用（txt/m3u 文件整体引用）按 url 去重
    seen_ref, ref_deduped = set(), []
    for ref in live_refs:
        if ref["url"] not in seen_ref:
            seen_ref.add(ref["url"])
            ref_deduped.append(ref)

    print(f"[采集] 点播源 {len(deduped)} 个，直播频道 {len(ch_deduped)} 个，直播源引用 {len(ref_deduped)} 个（已去重）")

    # 丢掉被截断的非法 api（如 https://x.com/api.），否则生成的配置校验会直接失败
    bad_api = [s for s in deduped if not api_valid(s.get("api"))]
    if bad_api:
        deduped = [s for s in deduped if api_valid(s.get("api"))]
        print(f"[过滤] 丢弃 api 非法的源 {len(bad_api)} 个（例: {bad_api[0].get('name','')} / {bad_api[0].get('api','')[:50]}）")
    if args.crawl_only:
        print("[结束] crawl-only 模式，不联网测源。")
        return

    if args.limit:
        deduped = deduped[:args.limit]
        ch_deduped = ch_deduped[:min(args.limit, 50)]
        print(f"[限制] 本次仅测前 {args.limit} 个")

    print(f"[检测] 点播源并发测试（{args.workers} 线程）...")
    site_results = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(test_site, s, args.timeout) for s in deduped]
        for i, f in enumerate(as_completed(futs), 1):
            site_results.append(f.result())
            if i % 25 == 0 or i == len(futs):
                print(f"  {i}/{len(futs)}")
    alive_sites = [r for r in site_results if r["ok"]]
    dead_sites = [r for r in site_results if not r["ok"]]

    # GitHub 累计源的健康记录：连续 3 次测不过的，由 discover_github.py 下一轮剔除
    try:
        hp = Path("github_health.json")
        health = json.loads(hp.read_text(encoding="utf-8")) if hp.exists() else {}
        for r in site_results:
            s = r["site"]
            if s.get("_src") != "github":
                continue
            k = (s.get("_gh_key") or (s.get("api") or "").lower()
                 .replace("https://", "").replace("http://", "").split("?")[0].rstrip("/"))
            if not k:
                continue
            rec = health.get(k) or {"fail": 0, "ok": 0}
            if r["ok"]:
                rec["fail"] = 0
                rec["ok"] = rec.get("ok", 0) + 1
            else:
                rec["fail"] = rec.get("fail", 0) + 1
            rec["t"] = time.strftime("%Y-%m-%d")
            health[k] = rec
        hp.write_text(json.dumps(health, ensure_ascii=False), encoding="utf-8")
        bad = sum(1 for v in health.values() if v.get("fail", 0) >= 3)
        print(f"[健康] GitHub 源记录 {len(health)} 条，其中待淘汰 {bad} 个")
    except Exception as e:
        print(f"[健康] 记录失败（忽略）: {e}")

    print("[检测] 直播频道并发测试...")
    ch_results = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(test_channel, c, args.timeout) for c in ch_deduped]
        for i, f in enumerate(as_completed(futs), 1):
            ch_results.append(f.result())
            if i % 50 == 0 or i == len(futs):
                print(f"  {i}/{len(futs)}")
    alive_ch = [r["ch"] for r in ch_results if r["ok"]]
    dead_ch = [r for r in ch_results if not r["ok"]]

    # 测试直播源引用（整个文件可达即算存活），并发检测后按速度排序
    def test_ref(ref):
        t0 = time.perf_counter()
        body = fetch(ref["url"], timeout=args.timeout, ua=UA_BROWSER, max_bytes=20_000)
        ms = int((time.perf_counter() - t0) * 1000)
        if body and ("#EXTM3U" in body[:300] or "genre#" in body[:300] or "#EXTINF" in body[:300]):
            return {"ref": ref, "ms": ms}
        return None
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        ref_results = [r for r in ex.map(test_ref, ref_deduped) if r]
    ref_results.sort(key=lambda x: x["ms"])
    alive_refs = [r["ref"] for r in ref_results[:args.top_lives] if r["ms"] <= 5000]
    print(f"[检测] 直播源引用存活 {len(ref_results)}/{len(ref_deduped)}，精选最快 {len(alive_refs)} 个")

    # ===== 点播源分拣：可播性优先 → 片单量 → 速度，只留前 top 个 =====
    good = [r for r in alive_sites if r["play"] is not False]  # play False 已在检测时标记失效
    good.sort(key=lambda r: (r["play"] is not True, -min(r["count"], 50), -(r.get("cdn_speed") or 0), r["ms"] or 99999))
    selected_sites = []
    seen_cn = set()
    # 有 jar 候选时给 type 3 高级源预留 3 个名额，避免普通源占满后高级源无位可进
    reserve = min(3, len(jar_candidates)) if jar_candidates else 0
    cap = max(1, args.top - reserve)
    for r in good:
        if r["site"].get("type", 0) != 0 and r["site"].get("type", 0) != 1:
            continue  # type 3 后面按 jar 配对单独处理
        if is_home_dead(r["site"]):
            continue  # 家庭网络实测打不开的源，剔除（否则点进去一直转圈）
        cn = clean_name(r["site"].get("name", ""))
        if cn in seen_cn:
            continue
        seen_cn.add(cn)
        selected_sites.append(r["site"])
        if len(selected_sites) >= cap:
            break

    # ===== spider jar 测试：让 type 3 高质量源复活 =====
    spider_url = ""
    if jar_candidates:
        print(f"[jar] 测试 {len(jar_candidates)} 个爬虫包 ...")
        jar_results = []
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = {ex.submit(fetch_bytes, j, args.timeout, None, 3_000_000): j
                    for j in jar_candidates}
            for f in as_completed(futs):
                body, _ms = f.result()
                # jar 是 ZIP 包（PK\x03\x04 头），按字节校验：decode 后字节数会失真，
                # 用 str 比较 "PK" 也可能把 HTML 错误页误判为可用包
                if body and len(body) >= 10_000 and body[:4] == b"PK\x03\x04":
                    jar_results.append(futs[f])
        if jar_results:
            # 选出能配对最多 type 3 存活源的 jar（并列时取源响应最快的）
            from collections import Counter as _C
            alive_t3 = [r for r in good if r["site"].get("type", 0) == 3]
            jar2cnt = _C(r["site"].get("_spider", "") for r in alive_t3
                         if r["site"].get("_spider") in jar_results)
            spider_url = max(jar_results, key=lambda j: jar2cnt.get(j, 0)) if jar2cnt \
                else jar_results[0]
            print(f"[jar] 可用 {len(jar_results)} 个，选用: {spider_url[:60]}"
                  f"（配对 {jar2cnt.get(spider_url, 0)} 个 type3 存活源）")
            # 加入与该 jar 配对的 type 3 源（如 玩偶/哔哩/Emby 等高级源）
            t3 = [r for r in good if r["site"].get("type", 0) == 3
                  and r["site"].get("_spider") == spider_url]
            t3.sort(key=lambda r: r["ms"] or 99999)
            for r in t3:
                if len(selected_sites) >= args.top:
                    break
                cn = clean_name(r["site"].get("name", ""))
                if cn in seen_cn or not cn:
                    continue
                seen_cn.add(cn)
                selected_sites.append(r["site"])
            print(f"[jar] 复活 type 3 源 {len(selected_sites)} 个总数中包含的 type3: "
                  f"{sum(1 for s in selected_sites if s.get('type', 0) == 3)}")
        else:
            print("[jar] 无可用爬虫包，type 3 源全部排除")

    # ===== 保底合并：手机家宽测速排名里的好源 + 线上现有站点，本轮没选上也要留住 =====
    # 历史问题：每天从零重筛，GitHub 海外机房测不过的手机好源会被砍掉，
    # 曾经 59 个站一天缩到 37 个，最快的 iqiyizy 直接消失。
    def _api_norm(u):
        u = (u or "").lower().replace("https://", "").replace("http://", "")
        return u.split("?")[0].rstrip("/")

    blocked_hosts = _blocked_hosts()
    have_api = {_api_norm(s.get("api")) for s in selected_sites}

    def _is_blocked(u):
        try:
            host = urllib.parse.urlsplit(u).hostname or ""
        except Exception:
            return False
        return any(host == h or host.endswith("." + h) for h in blocked_hosts)

    # 1) 手机测速排名里的快源（>=10 说明家宽实测能播，不是网页占位）
    try:
        rank_path = Path(args.out).with_name("home_speed_rank.json")
        if rank_path.exists():
            hr = json.loads(rank_path.read_text(encoding="utf-8"))
            cand = [r for r in hr.get("rank", [])
                    if api_valid(r.get("api")) and (r.get("speed") or 0) >= 10
                    and not _is_blocked(r["api"])]
            cand.sort(key=lambda r: -(r.get("speed") or 0))
            n_add = 0
            for r in cand:
                if len(selected_sites) >= args.top + 10:
                    break
                a = _api_norm(r["api"])
                if a in have_api:
                    continue
                selected_sites.append({
                    "key": r.get("key") or "",
                    "name": r.get("name") or a,
                    "type": 0,
                    "api": r["api"],
                    "searchable": 1,
                    "quickSearch": 1,
                    "filterable": 1,
                })
                have_api.add(a)
                n_add += 1
            print(f"[保底] 手机排名补回快源 {n_add} 个，当前共 {len(selected_sites)} 个")
    except Exception as e:
        print(f"[保底] 手机排名合并失败(忽略): {e}")

    # 2) 线上现有配置里的站点（上一轮已经验证活着的，原样留下）
    try:
        prev_path = Path(args.out)
        if prev_path.exists():
            prev = json.loads(prev_path.read_text(encoding="utf-8"))
            kept = 0
            for s in prev.get("sites", []):
                if not isinstance(s, dict) or not api_valid(s.get("api")):
                    continue
                a = _api_norm(s["api"])
                if a in have_api or _is_blocked(s["api"]):
                    continue
                selected_sites.append(s)
                have_api.add(a)
                kept += 1
            print(f"[保底] 线上现有站点保留 {kept} 个，当前共 {len(selected_sites)} 个")
    except Exception as e:
        print(f"[保底] 线上现有站点合并失败(忽略): {e}")

    # 种子配置里的 flags/ads 等参数沿用
    seed_cfg = {}
    if args.seed and Path(args.seed).exists():
        try:
            seed_cfg = parse_config_text(Path(args.seed).read_text(encoding="utf-8-sig")) or {}
        except Exception:
            pass
    latest = build_latest(seed_cfg, selected_sites, alive_ch, alive_refs, spider_url)
    super_token = os.environ.get("EDGEONE_TOKEN", "")
    if super_token:
        upsert_super_source(latest, super_token)

    # 自建直播：本地实测过的 live.json 优先；没有则用流水线抓取的 live_raw.json（未测速）
    for live_name in ("live.json", "live_raw.json"):
        live_path = Path(live_name)
        if not live_path.exists():
            continue
        try:
            gen = json.loads(live_path.read_text(encoding="utf-8"))
            if gen.get("lives"):
                latest["lives"] = gen["lives"]
                print(f"[直播] 采用 {live_name}：{len(gen['lives'])} 个直播源")
                break
        except Exception as e:
            print(f"[直播] {live_name} 读取失败，沿用种子直播源: {e}")

    # 直播入口固定指向仓库里自建的 live.txt。
    # 之前的坑：仓库里并没有 live.json，脚本找不到就回退成种子配置里的外部 m3u，
    # 结果每天重建一次，就把我们调好的 26 个卫视换掉了。
    if Path("live.txt").exists():
        latest["lives"] = [{
            "name": "自建直播",
            "url": "https://gh-proxy.com/https://raw.githubusercontent.com/WJS1987/tvbox-auto/main/live.txt",
            "ua": "okHttp/Mod-1.5.0.0",
            "timeout": 10,
        }]
        print("[直播] lives 固定指向自建 live.txt")

    # 自建直播后面再挂几个本轮实测最快的直播源文件（GitHub 搜到的仓库里带的 m3u/txt），
    # 只取 3 秒内能打开的，避免点进去转圈；自建那份永远排第一。
    try:
        extra = []
        for ref in alive_refs:
            u = (ref or {}).get("url") or ""
            if not u.startswith("http") or u.endswith("live.txt"):
                continue
            host = urllib.parse.urlsplit(u).hostname or "live"
            extra.append({"name": f"直播源·{host[:18]}", "url": u,
                          "ua": "okHttp/Mod-1.5.0.0", "timeout": 10})
            if len(extra) >= 3:
                break
        if extra:
            latest["lives"] = latest["lives"] + extra
            print(f"[直播] 追加实测可用的外部直播源 {len(extra)} 个")
    except Exception as e:
        print(f"[直播] 追加外部直播源失败(忽略): {e}")

    # 生成超级源静态目录（边缘函数直接秒级加载，不再实时聚合）
    try:
        catalog = build_super_catalog(selected_sites, timeout=args.timeout)
        catalog_path = Path(args.out).with_name("super_catalog.json")
        catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, separators=(",", ":")),
                                encoding="utf-8")
        print(f"[输出] {catalog_path.name}（{catalog_path.stat().st_size // 1024}KB）")
    except Exception as e:
        print(f"[目录] 生成失败（边缘函数会回退到实时聚合）: {e}")

    # ---------- 套用家宽真实播放速度排名（手机定时测速上传 home_speed_rank.json）----------
    # 匹配优先级: api地址(稳定,重建后key会重编号) > key > 名称去空格包含
    try:
        rank_path = Path(args.out).with_name("home_speed_rank.json")
        if rank_path.exists():
            hr = json.loads(rank_path.read_text(encoding="utf-8"))

            def _norm_api(u):
                u = (u or "").lower().replace("https://", "").replace("http://", "")
                return u.split("?")[0].rstrip("/")

            def _norm_name(n):
                return re.sub(r"\s+", "", n or "")

            by_api, by_key, by_name = {}, {}, {}
            for r in hr.get("rank", []):
                if r.get("api"):
                    by_api.setdefault(_norm_api(r["api"]), r.get("speed"))
                if r.get("key"):
                    by_key.setdefault(r["key"], r.get("speed"))
                if r.get("name"):
                    by_name.setdefault(_norm_name(r["name"]), r.get("speed"))
            old_idx = {id(s): i for i, s in enumerate(latest.get("sites", []))}
            def _home_rank(s):
                sp = by_api.get(_norm_api(s.get("api")))
                if sp is None:
                    sp = by_key.get(s.get("key"))
                if sp is None:
                    nm = _norm_name(s.get("name"))
                    for n, v in by_name.items():
                        if n and (n in nm or nm in n):
                            sp = v; break
                if sp is None:
                    return (1, old_idx.get(id(s), 0), 0)     # 未测：保持原位
                if sp >= 10:
                    return (0, -sp, 0)                       # 快源：置顶
                return (2, sp, old_idx.get(id(s), 0))        # 慢源：沉底
            latest["sites"].sort(key=_home_rank)
            print(f"[家宽排名] 已套用 {len(by_api)} 个源的真实播放速度排序")
    except Exception as e:
        print(f"[家宽排名] 套用失败（沿用默认排序）: {e}")

    Path(args.out).write_text(json.dumps(latest, ensure_ascii=False, indent=2), encoding="utf-8")
    write_report(args.report, alive_sites, dead_sites, alive_ch, dead_ch, failed, crawl_stats, selected_sites)

    alive_sites.sort(key=lambda r: (r["play"] is not True, -min(r["count"], 50), -(r.get("cdn_speed") or 0), r["ms"] or 99999))
    fastest = alive_sites[0] if alive_sites else None
    print(f"\n[结果] 点播存活 {len(alive_sites)}"
          + (f"（最快: {fastest['ms']}ms {fastest['site'].get('name','')[:20]}）" if fastest else "")
          + f" / 精选保留 {len(selected_sites)} 个 / 直播源 {len(alive_refs)} 个")
    print(f"[输出] {args.out} + {args.report}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("legacy", nargs="?", help="旧模式：单个配置文件路径")
    ap.add_argument("--auto", action="store_true", help="全自动：爬取+检测+生成")
    ap.add_argument("--crawl-only", action="store_true", help="只爬取统计，不测源")
    ap.add_argument("--pool", default="sources_pool.json")
    ap.add_argument("--extra", default="github_merged.json",
                    help="GitHub 每日发现合并文件（点播源+直播源），不存在则忽略")
    ap.add_argument("--seed", default="config/tv.json", help="种子配置（参数沿用+兜底源）")
    ap.add_argument("--workers", type=int, default=30)
    ap.add_argument("--timeout", type=float, default=8.0)
    ap.add_argument("--limit", type=int, default=0, help="限制本次测试数量（调试用）")
    ap.add_argument("--top", type=int, default=25, help="最终精选保留多少个点播源")
    ap.add_argument("--top-lives", type=int, default=3, help="精选保留多少个直播源引用")
    ap.add_argument("--out", default="latest.json")
    ap.add_argument("--report", default="report.md")
    ap.add_argument("--check", action="store_true", help="旧模式参数：联网检测")
    ap.add_argument("--refresh-super", action="store_true",
                    help="只刷新超级源 token 并更新 latest.json（轻量，每小时跑）")
    args = ap.parse_args()

    if args.legacy:
        legacy_mode(args)
    elif args.auto:
        auto_mode(args)
    elif args.refresh_super:
        token = os.environ.get("EDGEONE_TOKEN", "")
        if not token:
            print("[超级源] 缺少 EDGEONE_TOKEN 环境变量")
            return 1
        p = Path(args.out)
        latest = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"sites": [], "lives": []}
        if upsert_super_source(latest, token):
            p.write_text(json.dumps(latest, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[输出] {args.out}")
            return 0
        return 1
    else:
        ap.print_help()


if __name__ == "__main__":
    sys.exit(main())
