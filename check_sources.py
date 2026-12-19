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


# ===== 爬虫站（type3）准入：2026-12-16 =====
# DROP_TYPE3=1 时整体不收爬虫站；KEEP_TYPE3_KEYWORDS 里的关键词（逗号分隔，匹配 csp_ 后面的类名）
# 是"例外放行"的类别——例如只放回网盘类：KEEP_TYPE3_KEYWORDS=pan,mypan,quanpan,qupan,misou,alist,emby
# 口径是"按类别/类名"，不是按站名拉白名单，符合"规则化准入"。
def _type3_keywords():
    return [k.strip().lower() for k in (os.environ.get("KEEP_TYPE3_KEYWORDS") or "").split(",") if k.strip()]


def keep_type3(site) -> bool:
    """这 个 type3 站本轮要不要收：不整体剔除 → 全收；整体剔除 → 只有命中关键词的类别放行。"""
    if int(site.get("type") or 0) != 3:
        return True
    if os.environ.get("DROP_TYPE3", "0") != "1":
        return True
    kws = _type3_keywords()
    if not kws:
        return False
    api = str(site.get("api") or "")
    cls = api[4:].lower() if api.startswith("csp_") else api.lower()
    return any(k in cls for k in kws)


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


def dex_spider_classes(body: bytes) -> set:
    """读出 jar 里 classes*.dex 中 com.github.catvod.spider.* 的类名。

    OK影视(FongMi) 的 JarLoader 按「api 去掉 csp_ 前缀」当类名反射加载，所以判断
    一个 type3 站能不能用，只看它的 jar 里有没有这个类名就够了。2026-12-13 的坑：
    配置里写的 spider 包不一定含这个站要的类（一批站共用一个加固包，包里只有
    MusicAiLunHui / XxxGuard，没有 AiPan / PanBaidu），点进去就弹「爬虫加载失败」。
    """
    import io as _io, re as _re, zipfile as _zip
    pat = _re.compile(rb"Lcom/github/catvod/spider/([A-Za-z0-9_$]+);")
    out = set()
    try:
        with _zip.ZipFile(_io.BytesIO(body)) as z:
            for n in z.namelist():
                if n.endswith(".dex"):
                    out |= {m.decode() for m in pat.findall(z.read(n))}
    except Exception:
        return set()
    return out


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
BAD_HOST_MIN_FAILS = 2      # 同一域名家宽累计失败达到这个数才算“整域不可信”


def _blocked_hosts() -> set:
    """整域不可信（规则自动推导，不维护手写域名表）：
    同一域名下所有源在家宽实测里累计失败 >= 2 次、且没有任何一次成功记录
    → 该域名下未验证的新源先不放进配置，避免再撞同一批打不开的接口。
    只要有任意一个源在该域名上实测成功，域名立即解除。"""
    global _BLOCKED_CACHE
    if _BLOCKED_CACHE is None:
        _BLOCKED_CACHE = set()
        try:
            d = json.loads(Path("registry.json").read_text(encoding="utf-8"))
        except Exception:
            return _BLOCKED_CACHE
        stat = {}
        for k, e in (d.get("sites") or {}).items():
            h = e.get("home") or {}
            host = k.split("/")[0].lower()
            if not host or "." not in host:
                continue
            a = stat.setdefault(host, {"fails": 0, "ok": 0})
            a["fails"] += int(h.get("fails") or 0)
            if h.get("ok") is True:
                a["ok"] += 1
        _BLOCKED_CACHE = {h for h, a in stat.items()
                          if a["fails"] >= BAD_HOST_MIN_FAILS and a["ok"] == 0}
        if _BLOCKED_CACHE:
            print(f"[整域] 家宽从未连通的域名 {len(_BLOCKED_CACHE)} 个（规则推导，可随实测恢复）")
    return _BLOCKED_CACHE


_PREV_APIS = None


def _prev_apis() -> set:
    """上一版配置里已经在用的接口（规范化 key）。整域规则只拦“没用过的新源”，
    已在用的站点继续给机会，由 API 级失败次数决定去留。"""
    global _PREV_APIS
    if _PREV_APIS is None:
        _PREV_APIS = set()
        try:
            d = json.loads(Path("latest.json").read_text(encoding="utf-8"))
            for x in d.get("sites") or []:
                a = str(x.get("api") or "")
                if a.startswith("http"):
                    _PREV_APIS.add(_dedupe_key_api(a))
        except Exception:
            pass
    return _PREV_APIS


def build_latest(seed_cfg: dict, selected_sites: list, alive_channels: list, live_refs: list,
                 spider_url: str, ok_jars=None, jar_cls=None) -> dict:
    sites = []
    skipped_jar = []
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
        # 先过淘汰判定，再占名字：否则被淘汰的同名条目会挡住后面可用（不同接口）的同名站
        if is_home_dead(s):
            continue
        # 整域不可信（由家宽实测数据推导）：该域名下从未连通过，新源先不放进配置
        if ak and "." in ak:
            host = ak.split("/")[0].lower()
            if host in _blocked_hosts() and ak not in _prev_apis():
                skipped_blocked.append(cn)
                continue
        if nk in used_names or (ak and ak in used_apis):
            # 同名或同接口 → 只留排名靠前的那一个（validate_config.py 会因重名/重复 key 拦截提交）
            continue
        used_names.add(nk)
        if ak:
            used_apis.add(ak)
        s = dict(s)
        s["name"] = cn
        # type3（csp_ 爬虫站）必须带上它自己那个仓的爬虫包。
        # 2026-12-13 之前的坑：所有 type3 共用一个"全局 spider"（从某个仓随便挑的），
        # 于是 AiPan / PanBaidu 这类站去那个包里去加载类，直接 ClassNotFoundException
        # → OK影视 弹"爬虫加载失败"。FongMi 的 Site 支持站点级 jar，这里按来源写回去。
        _sp = str(s.get("_spider") or "").strip()
        if s.get("type", 0) == 3:
            if jar_cls:
                # 有类名表时按类校验：包里有这个类才收录，否则点开必弹「爬虫加载失败」
                _cls = str(s.get("api") or "")
                _cls = _cls[4:] if _cls.startswith("csp_") else _cls
                if _sp.startswith("http") and _sp not in jar_cls:
                    s["jar"] = _sp      # 包没下下来，判断不了，保守保留原样
                elif _sp.startswith("http"):
                    # 【标准化 2026-12-16】只认来源自己的包，绝不跨源借包。
                    # 借包 = 拿一个"dex 里有同名外壳类、但加密实现里没有这个爬虫"的包顶替，
                    # 构造时 DexNative.getSpider 返回 null → JNI abort → 整个 App 被杀重启。
                    # 自己的包里没有这个类，就说明这个来源没提供可用引擎，宁可不要这个站。
                    if not _cls or _cls in (jar_cls.get(_sp) or set()):
                        s["jar"] = _sp
                    else:
                        skipped_jar.append(cn)
                        if not os.environ.get("KEEP_T3_ALL"):
                            continue
                else:
                    pass    # 来源没带包 → App 内置爬虫，按原样保留
            elif _sp.startswith("http"):
                if ok_jars is not None and _sp not in ok_jars:
                    skipped_jar.append(cn)
                    continue
                s["jar"] = _sp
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
    if skipped_jar:
        print(f"[jar] 跳过爬虫包打不开的 type3 站 {len(skipped_jar)} 个: "
              f"{', '.join(skipped_jar[:8])}")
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






_REGISTRY_EXCLUDED = None
_GATE_DEAD = None


def _gate_dead() -> set:
    """site_gate.json 里结构判死的源（HTML冒充JS、源已下架等），自动排除，无需人工加名单。"""
    global _GATE_DEAD
    if _GATE_DEAD is None:
        _GATE_DEAD = set()
        try:
            from pathlib import Path as _P
            p = _P("site_gate.json")
            if p.exists():
                d = json.loads(p.read_text(encoding="utf-8"))
                _GATE_DEAD = {_norm_api_key(k) for k, v in (d.get("sites") or {}).items()
                              if v.get("verdict") == "dead"}
                if _GATE_DEAD:
                    print(f"[闸门] 结构性判死 {len(_GATE_DEAD)} 条，自动排除")
        except Exception as e:
            print(f"[闸门] site_gate.json 读取失败(忽略): {e}")
    return _GATE_DEAD


def _norm_api_key(u: str) -> str:
    u = str(u or "").strip().lower()
    u = re.sub(r"^https?://", "", u)
    return re.sub(r"/+$", "", u.split("?")[0])


def _registry_excluded() -> set:
    """GitHub 侧名单里的排除名单（手机家宽连续失败 / 机房长期不可达）。"""
    global _REGISTRY_EXCLUDED
    if _REGISTRY_EXCLUDED is None:
        _REGISTRY_EXCLUDED = set()
        try:
            from pathlib import Path as _P
            p = _P("registry.json")
            if p.exists():
                d = json.loads(p.read_text(encoding="utf-8"))
                _REGISTRY_EXCLUDED = {_norm_api_key(k) for k in (d.get("excluded") or [])}
                print(f"[名单] 排除名单载入 {len(_REGISTRY_EXCLUDED)} 条")
        except Exception as e:
            print(f"[名单] registry.json 读取失败(忽略): {e}")
    return _REGISTRY_EXCLUDED


_HOME_HOLD = None


def _home_hold() -> set:
    """观察区：家宽实测失败过（fails>=1）且还没有一次成功记录的源，暂不入选。
    纯规则判定，与具体站点无关：实测恢复成功会把 fails 归零、自动回到候选。"""
    global _HOME_HOLD
    if _HOME_HOLD is None:
        _HOME_HOLD = set()
        try:
            from pathlib import Path as _P
            p = _P("registry.json")
            if p.exists():
                d = json.loads(p.read_text(encoding="utf-8"))
                # 已在用的站点给一次容错（一次失败不立刻下架，连续失败才排除）；
                # 没在用过的源零容错，失败过一次就不往配置里塞。
                prev = set()
                try:
                    from pathlib import Path as _Q
                    lp = _Q("latest.json")
                    if lp.exists():
                        prev = {_norm_api_key(x.get("api")) for x in
                                (json.loads(lp.read_text(encoding="utf-8")).get("sites") or [])}
                except Exception:
                    prev = set()
                for k, e in (d.get("sites") or {}).items():
                    h = e.get("home") or {}
                    if int(h.get("fails") or 0) >= 1 and h.get("ok") is not True \
                            and _norm_api_key(k) not in prev:
                        _HOME_HOLD.add(_norm_api_key(k))
                if _HOME_HOLD:
                    print(f"[观察区] 家宽失败待复测 {len(_HOME_HOLD)} 条，暂不入选")
        except Exception as e:
            print(f"[观察区] registry.json 读取失败(忽略): {e}")
    return _HOME_HOLD


_HOME_OK = None


def _home_ok() -> set:
    """家宽实测已通过的源（registry home.ok=True）。这些站优先入选配置：
    家宽能播比"GitHub 侧能连通"可信得多，不该被片单量少挤到 50 名之外。"""
    global _HOME_OK
    if _HOME_OK is None:
        _HOME_OK = set()
        try:
            d = json.loads(Path("registry.json").read_text(encoding="utf-8"))
            for k, e in (d.get("sites") or {}).items():
                if (e.get("home") or {}).get("ok") is True:
                    _HOME_OK.add(_norm_api_key(k))
        except Exception:
            pass
    return _HOME_OK


def is_home_dead(site: dict) -> bool:
    """站点是否该排除：结构判死（闸门）、家宽连续失败（排除名单）、失败待复测（观察区）。"""
    api = _norm_api_key(site.get("api") or "")
    return api in _registry_excluded() or api in _gate_dead() or api in _home_hold()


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

    if os.environ.get("DROP_TYPE3", "0") == "1":
        _b = len(deduped)
        deduped = [x for x in deduped if keep_type3(x)]
        if _b != len(deduped):
            print(f"[准入] 剔除 {_b - len(deduped)} 个不在放行类别里的爬虫站"
                  f"（放行关键词: {','.join(_type3_keywords()) or '无'}）")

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

    # GitHub 累计源的健康记录（2026-12-13 改口径）：连续 3 **天** 测不过的才淘汰，
    # 由 discover_github.py 下一轮剔除。原口径是"连续 3 次"——同一天重跑两次就凑够，
    # 单日抖动会把好源删掉；改成按自然日计数（fd = 连续失败天数），当天重复失败只算一天。
    try:
        hp = Path("github_health.json")
        health = json.loads(hp.read_text(encoding="utf-8")) if hp.exists() else {}
        today_s = time.strftime("%Y-%m-%d")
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
                rec["fd"] = 0
                rec["ok"] = rec.get("ok", 0) + 1
            else:
                rec["fail"] = rec.get("fail", 0) + 1
                if str(rec.get("t") or "") != today_s:
                    rec["fd"] = int(rec.get("fd") or 0) + 1
            rec["t"] = today_s
            health[k] = rec
        hp.write_text(json.dumps(health, ensure_ascii=False), encoding="utf-8")
        bad = sum(1 for v in health.values() if int(v.get("fd") or 0) >= 3)
        print(f"[健康] GitHub 源记录 {len(health)} 条，其中连续 3 天失败待淘汰 {bad} 个")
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
    good = [r for r in alive_sites if r["play"] is not False
            and not is_home_dead(r["site"])]  # play False 失效；家庭实测不可用的源（含 type 3）一律不进候选
    _ok_api = _home_ok()
    good.sort(key=lambda r: (r["play"] is not True,
                             0 if _norm_api_key(r["site"].get("api")) in _ok_api else 1,
                             -min(r["count"], 50), -(r.get("cdn_speed") or 0), r["ms"] or 99999))
    selected_sites = []
    seen_cn = set()
    # 2026-12-13 起：采集站（type 0/1）**全量入选，不再按 --top 截断**。
    # 排序搬到设备侧（魔屏 App 按本机实测重排 local.json），仓库只负责"把名单发全"。
    # 只做三件硬过滤：结构体检判死、家宽实测不可用（观察区/排除名单）、站名重复。
    # type 3（依赖 jar 的引擎源）仍按 jar 配对单独处理，并保留 TYPE3_CAP 个名额——
    # 这类源没有对应引擎包点开必空白，不加限制会塞进几百个死入口。
    TYPE3_CAP = 60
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

    # ===== 补源：家宽实测通过、但本次爬取没抓到的站 =====
    # 配置源（GitHub）把某个源删了/临时挂了，不代表它不能用。只要 registry 里还留有
    # "家宽实测通过"的记录，就不该让它在配置里凭空消失——否则用户会觉得"站少了"。
    _have = {_norm_api_key(s.get("api")) for s in selected_sites}
    _reg = {}
    try:
        _reg = json.loads(Path("registry.json").read_text(encoding="utf-8")).get("sites") or {}
    except Exception:
        _reg = {}
    _added = 0
    for _k, _e in _reg.items():
        if (_e.get("home") or {}).get("ok") is not True:
            continue
        if _e.get("status") not in ("ok", "new"):
            continue
        _a = str(_e.get("api") or "")
        if not _a.startswith("http"):
            continue
        _ak = _norm_api_key(_a)
        if _ak in _have or is_home_dead({"api": _a}):
            continue
        selected_sites.append({"name": _e.get("name") or _a, "api": _a,
                               "type": _e.get("type") if _e.get("type") is not None else 0})
        _have.add(_ak)
        _added += 1
    if _added:
        print(f"[补源] 家宽实测通过、本次爬取没抓到 {_added} 个，已补进候选")

    # ===== spider jar 测试：让 type 3 高质量源复活 =====
    spider_url = ""
    jar_results = []
    jar_cls = {}          # jar url -> 包里 com.github.catvod.spider.* 的类名集合
    t3_no_class = []      # 类不在任何可用包里的 type3 站（点了必然弹「爬虫加载失败」）
    if jar_candidates and os.environ.get("DROP_TYPE3", "0") == "1" and not _type3_keywords():
        print(f"[jar] 本次已整体剔除爬虫站，跳过 {len(jar_candidates)} 个爬虫包的下载与校验")
        jar_candidates = set()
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
                    u = futs[f]
                    jar_results.append(u)
                    jar_cls[u] = dex_spider_classes(body)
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

            def _want_class(site: dict) -> str:
                a = str(site.get("api") or "")
                return a[4:] if a.startswith("csp_") else a

            def pick_jar(site: dict):
                """只认来源自己的包：返回 None=该来源给不出引擎（丢弃），""=不需要包。

                2026-12-16 起不再"跨源借包救活"：借来的包 dex 里也许有同名外壳类，
                但加密实现里没有这个爬虫，构造时直接 JNI abort 把整个 App 干掉。
                自己的包下不下来时保守保留（判断不了），其余情况一律不借。
                """
                cls = _want_class(site)
                own = str(site.get("_spider") or "")
                if not own.startswith("http"):
                    return ""            # 来源没带包 → App 内置爬虫
                if own not in jar_cls:
                    return own           # 本轮没下下来，判断不了，保守保留原样
                if not cls or cls in (jar_cls.get(own) or set()):
                    return own
                return None

            # 所有存活 type3 源都按「类在不在包里」决定去留（不再只收与选中包配对的那批）
            t3 = [r for r in good if r["site"].get("type", 0) == 3]
            t3.sort(key=lambda r: r["ms"] or 99999)
            _t3 = sum(1 for s0 in selected_sites if s0.get("type", 0) == 3)
            for r in t3:
                site = r["site"]
                if _t3 >= TYPE3_CAP:
                    break
                cn = clean_name(site.get("name", ""))
                if cn in seen_cn or not cn:
                    continue
                pj = pick_jar(site)
                if pj is None:
                    t3_no_class.append(f"{cn}(csp_{_want_class(site)}) 来源包内无此类(不借包)")
                    if not os.environ.get("KEEP_T3_ALL"):
                        continue
                    pj = ""
                    # 想临时放回全部 type3 站：workflow 里设 KEEP_T3_ALL=1
                    if not os.environ.get("KEEP_T3_ALL"):
                        continue
                if pj != str(site.get("_spider") or ""):
                    site["_spider"] = pj        # 换成真正含该类的包
                seen_cn.add(cn)
                selected_sites.append(site)
                _t3 += 1
            print(f"[jar] 复活 type 3 源 {len(selected_sites)} 个总数中包含的 type3: "
                  f"{sum(1 for s in selected_sites if s.get('type', 0) == 3)}")
            if t3_no_class:
                print(f"[jar] 类不在任何可用包里的 type3 站 {len(t3_no_class)} 个已排除: "
                      f"{', '.join(t3_no_class[:8])}")
                try:
                    Path("jar_unavailable.txt").write_text(
                        "# 包里的 classes.dex 找不到对应类的 type3 站（点开必弹「爬虫加载失败」，已排除）\n"
                        + "\n".join(t3_no_class) + "\n", encoding="utf-8")
                except Exception:
                    pass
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

    # 1) 手机测速排名里的快源（已下线 2026-12-19，保留逻辑仅作回溯）
    try:
        rank_path = Path(args.out).with_name("home_speed_rank.retired")   # 手机测速已下线（2026-12-19）
        if rank_path.exists():
            hr = json.loads(rank_path.read_text(encoding="utf-8"))
            cand = [r for r in hr.get("rank", [])
                    if api_valid(r.get("api")) and (r.get("speed") or 0) >= 10
                    and not _is_blocked(r["api"]) and not is_home_dead({"api": r["api"]})]
            def _rv2(r):
                try:
                    m = float(r.get("min"))
                except (TypeError, ValueError):
                    m = 0.0
                return m if m > 0 else (r.get("speed") or 0)
            cand.sort(key=lambda r: -_rv2(r))
            n_add = 0
            for r in cand:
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
                if a in have_api or _is_blocked(s["api"]) or is_home_dead(s):
                    continue
                selected_sites.append(s)
                have_api.add(a)
                kept += 1
            print(f"[保底] 线上现有站点保留 {kept} 个，当前共 {len(selected_sites)} 个")
    except Exception as e:
        print(f"[保底] 线上现有站点合并失败(忽略): {e}")

    # ---------- 候选快照：registry.py 用它更新 GitHub 侧唯一名单 ----------
    try:
        cand = []
        for r in alive_sites:
            s = r.get("site") or {}
            cand.append({"name": s.get("name"), "api": s.get("api"), "key": s.get("key"),
                         "type": s.get("type"), "alive": True, "ms": r.get("ms"),
                         "play": r.get("play"), "count": r.get("count"),
                         # 构建机实测的视频分片下载速度（MB/s）：手机停摆时用它给长尾排序
                         "cdn_speed": r.get("cdn_speed")})
        for r in dead_sites:
            s = r.get("site") or {}
            cand.append({"name": s.get("name"), "api": s.get("api"), "key": s.get("key"),
                         "type": s.get("type"), "alive": False, "note": r.get("note")})
        cand_path = Path(args.out).with_name("candidates.json")
        cand_path.write_text(json.dumps(
            {"updated": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"), "sites": cand},
            ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[候选] 已写 {cand_path.name}（{len(cand)} 条）")
    except Exception as e:
        print(f"[候选] 快照写入失败(忽略): {e}")

    # 种子配置里的 flags/ads 等参数沿用
    seed_cfg = {}
    if args.seed and Path(args.seed).exists():
        try:
            seed_cfg = parse_config_text(Path(args.seed).read_text(encoding="utf-8-sig")) or {}
        except Exception:
            pass
    latest = build_latest(seed_cfg, selected_sites, alive_ch, alive_refs, spider_url,
                          set(jar_results) if jar_results else None,
                          jar_cls if jar_cls else None)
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

    # 只保留「自建直播」一个入口：家里老人不需要在多个直播源之间切换。
    # 之前这里会把 GitHub 搜到的外部 m3u/txt 也挂上来（"直播源·xxx"），
    # 导致 OK影视 的直播列表出现 2-3 个入口，已移除，改由 live.txt 内部做同频道多线路。


    # ---------- 套用家宽真实播放速度排名（手机测速已于 2026-12-19 下线，文件不再产出，此段恒跳过）----------
    # 匹配优先级: api地址(稳定,重建后key会重编号) > key > 名称去空格包含
    try:
        rank_path = Path(args.out).with_name("home_speed_rank.retired")   # 手机测速已下线（2026-12-19）
        if rank_path.exists():
            hr = json.loads(rank_path.read_text(encoding="utf-8"))

            def _norm_api(u):
                u = (u or "").lower().replace("https://", "").replace("http://", "")
                return u.split("?")[0].rstrip("/")

            def _norm_name(n):
                return re.sub(r"\s+", "", n or "")

            # 排序口径（2026-12-06 统一）：一律用 min（单站最差分片速率），缺 min 才回落 speed。
            def _rv(r):
                try:
                    m = float(r.get("min"))
                except (TypeError, ValueError):
                    m = 0.0
                return m if m > 0 else (r.get("speed") or 0)

            by_api, by_key, by_name = {}, {}, {}
            for r in hr.get("rank", []):
                if r.get("api"):
                    by_api.setdefault(_norm_api(r["api"]), _rv(r))
                if r.get("key"):
                    by_key.setdefault(r["key"], _rv(r))
                if r.get("name"):
                    by_name.setdefault(_norm_name(r["name"]), _rv(r))
            old_idx = {id(s): i for i, s in enumerate(latest.get("sites", []))}

            # —— 网盘/4K 类必须紧跟在"速度前 8"之后 ——
            # 原因：FongMi 客户端搜索是 20 线程 × 30 秒总超时，一次最多跑完前 ~40 个站，
            # 超出部分直接丢弃（连 tab 都不出现）。网盘/4K 类无测速记录，原本排在末尾
            # 永远搜不到，故固定插到前 8 名之后，保证第一轮就执行。
            _PAN_HINT = re.compile(r"(4K|4k|网盘|云盘|磁力|秒播|综合|盘迷|原盘|全盘|玩偶|木偶|花卷|观影)")

            def _is_pan(s):
                api = str(s.get("api") or "")
                if not api.startswith("csp_"):
                    return False
                if api == "csp_UuSs":       # 已知缺类，必抛 ClassNotFound，不占搜索位
                    return False
                return bool(_PAN_HINT.search(s.get("name") or ""))

            _top8_api = {k for _, k in sorted(
                ((v, k) for k, v in by_api.items() if v is not None),
                reverse=True)[:8]}

            def _home_rank(s):
                sp = by_api.get(_norm_api(s.get("api")))
                if sp is None:
                    sp = by_key.get(s.get("key"))
                if sp is None:
                    nm = _norm_name(s.get("name"))
                    for n, v in by_name.items():
                        if n and (n in nm or nm in n):
                            sp = v; break
                if sp is not None and _norm_api(s.get("api")) in _top8_api:
                    return (0, -sp, 0)                       # 速度前 8：置顶
                if _is_pan(s):
                    return (1, -(sp or 0), old_idx.get(id(s), 0))   # 网盘/4K：紧随其后
                if sp is None:
                    return (2, old_idx.get(id(s), 0), 0)     # 未测：保持原位
                if sp >= 10:
                    return (3, -sp, 0)                       # 其余快源
                return (4, sp, old_idx.get(id(s), 0))        # 慢源：沉底
            latest["sites"].sort(key=_home_rank)

            # —— 网盘/4K 站换 p_ 前缀新 key ——
            # FongMi 的 AppDatabase site 表按 key 记录 searchable，Site.sync() 用
            # setSearchable(Math.max(1, item.getSearchable()))；本地若为 2（曾关闭搜索）
            # 会把配置里的 1 覆盖成 2，该站永久不进搜索。换新 key 后本地无记录，
            # 配置的 searchable=1 才生效。
            _rk = 0
            for _s in latest["sites"]:
                if _is_pan(_s) and _s.get("searchable") == 1:
                    _k = _s.get("key") or ""
                    if _k and not _k.startswith("p_"):
                        _s["key"] = "p_" + _k
                        _rk += 1
            if _rk:
                print(f"[网盘换 key] {_rk} 个站点改用 p_ 前缀")
            print(f"[家宽排名] 已套用 {len(by_api)} 个源的真实播放速度排序")
    except Exception as e:
        print(f"[家宽排名] 套用失败（沿用默认排序）: {e}")

    # ===== 同接口去重：保底合并/复活阶段可能把同一个 api 用不同 key 又加回来 =====
    # 2026-12-13 撞到：csp_PanSearch 同时存在 src38（新抓）与 p_pan_search（上一轮），
    # latest 里两条，kids 里保留的却是另一条，kids_parity 直接拦停整轮推送。
    _seen_api2, _uniq2, _dups2 = set(), [], []
    for _s in latest.get("sites", []):
        _a2 = str(_s.get("api") or "").strip().lower()
        if _a2 and _a2 in _seen_api2:
            _dups2.append(str(_s.get("name") or _a2))
            continue
        if _a2:
            _seen_api2.add(_a2)
        _uniq2.append(_s)
    if _dups2:
        latest["sites"] = _uniq2
        print(f"[去重] 同接口重复站 {len(_dups2)} 个已合并: {', '.join(_dups2[:8])}")

    # ===== type3 终检闸门：类名必须合法 + 包必须真的含这个类 =====
    # 2026-12-13 用 OK影视 自带的 9978「爬蟲測試」通道逐站实测，发现两类漏网：
    # 1) api 类名以数字开头（如 csp_4KZhinan）—— dex 里确实有这个类名，但
    #    FongMi/catvod 反射加载时按 Java 类名规则校验，直接抛
    #    "Invalid Java crawler class"；点开必失败。
    # 2) jar 本身下载不下来（7moor 那个包稳定 403），"保守保留"分支把它留在
    #    配置里，设备侧同样加载失败。
    # 上面两条都逃过了 build_latest 的类名比对（因为上一轮 latest.json 里的站点
    # 会被"保底合并"原样收回），所以在写盘前统一再核一遍。
    try:
        import re as _re3
        _clsname_re = _re3.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
        # 复核本轮的包外 URL：只有 HTTP 403/404（明确取不到）才算不可用，
        # 网络抖动/超时按"判断不了"处理，避免误杀。
        _jar_bad = set()
        _need = {str(s.get("jar") or "").strip() for s in latest.get("sites", [])
                 if s.get("type") == 3 and str(s.get("jar") or "").startswith("http")}
        for _u in list(_need - set(jar_cls)):
            _body, _st = b"", None
            try:
                _rq = urllib.request.Request(ascii_url(_u), headers={"User-Agent": UA_OKHTTP})
                with OPENER.open(_rq, timeout=20) as _r:
                    _body = _r.read(4_000_000)
                _st = 200
            except urllib.error.HTTPError as _e:
                _st = _e.code
            except Exception:
                _st = None
            if _body[:4] == b"PK\x03\x04" and len(_body) >= 10_000:
                jar_cls[_u] = dex_spider_classes(_body)
                print(f"[type3闸门] 复核包 …{_u[-36:]} → 类 {len(jar_cls[_u])} 个")
            elif _st in (403, 404):
                _jar_bad.add(_u)
                print(f"[type3闸门] 复核包 …{_u[-36:]} → HTTP {_st}，包不可用")
            else:
                print(f"[type3闸门] 复核包 …{_u[-36:]} → 取不到（{_st}），保留不动")
        _keep, _drop = [], []
        for _s in latest.get("sites", []):
            if _s.get("type") != 3:
                _keep.append(_s)
                continue
            _a = str(_s.get("api") or "")
            _c = _a[4:] if _a.startswith("csp_") else _a
            _j = str(_s.get("jar") or "").strip()
            if not _clsname_re.match(_c):
                _drop.append(f"{_s.get('name', '')}(csp_{_c}) 类名不合法")
            elif not _j.startswith("http"):
                _drop.append(f"{_s.get('name', '')}(csp_{_c}) 缺爬虫包")
            elif _j in _jar_bad or (_j in jar_cls and _c not in jar_cls[_j]):
                # 【标准化 2026-12-16】不再跨包救活：借来的包容易"有壳无实现"，
                # 一构造就 JNI abort 把 App 杀掉。来源包不可用就丢弃这个站。
                _why = "爬虫包 HTTP 403/404" if _j in _jar_bad else "包里没有该类"
                _drop.append(f"{_s.get('name', '')}(csp_{_c}) {_why}（不借包顶替）")
            else:
                _keep.append(_s)
        if _drop:
            latest["sites"] = _keep
            print(f"[type3闸门] 剔除 {len(_drop)} 个 type3 站: {', '.join(_drop[:8])}")
            try:
                with open("jar_unavailable.txt", "a", encoding="utf-8") as _f:
                    _f.write("\n# 2026-12-13 设备实测加载失败的 type3 站"
                             "（类名不合法 / 包下不来 / 包里没该类）\n")
                    _f.write("\n".join(_drop) + "\n")
            except Exception:
                pass
    except Exception as e:
        print(f"[type3闸门] 复核失败（保留原样）: {e}")

    # ===== 可选：整体剔除 type3 爬虫站（2026-12-16 起默认开启，用户要求先只用纯接口站）=====
    # 爬虫包的实现是加密的加固 .so，构造失败时会直接把整个 App 进程干掉（JNI abort / SIGSEGV），
    # 用户实测"没加爬虫之前很稳"。这里做成开关，随时可以 DROP_TYPE3=0 放回来。
    if os.environ.get("DROP_TYPE3", "0") == "1":
        _before = len(latest.get("sites", []))
        latest["sites"] = [x for x in latest.get("sites", []) if keep_type3(x)]
        _n = _before - len(latest["sites"])
        if _n:
            print(f"[准入] 写盘前再剔除 {_n} 个爬虫站，剩 {len(latest['sites'])} 个站")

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
    args = ap.parse_args()

    if args.legacy:
        legacy_mode(args)
    elif args.auto:
        auto_mode(args)
    else:
        ap.print_help()


if __name__ == "__main__":
    sys.exit(main())
