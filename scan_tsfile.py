#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫一遍 tsfile 主机池 × 频道号，把活着的线路记录下来。

背景：国内 IPTV 的 `/tsfile/live/{编号}_{线号}.m3u8` 通道里，**0001–0017 是央视 1–17 台**
（多台服务器抓帧核对过台标）。这套地址不在任何公开直播列表里，只能自己探。

做法：
1. 主机池 = live.txt 里出现过的服务器 + tsfile_hosts.txt 里的种子主机
   （2026-12-19 起：魔屏不再跑测速 App，候选池由仓库自己维护，从公开列表全量收割）；
2. 先对每台服务器抽 0001/0006 两个台号做存活预筛（1087 台全量探 17 个台号太贵），
   活的再探 0001–0017，返回 #EXTM3U 就算活；
2b. 2026-12-19 追加：央视/卫视里**不是 tsfile 格式**的线路也顺手探一遍（这批从来没人测过，
   死线一直留在列表里），判死的同样进隐藏清单；
3. 对全部活线下首个分片估速度（用于排序；只测新增候选会让老线失去 kb 而顺序抖动）；
4. 结果写 tsfile_probe.json，由构建里的 apply_tsfile_probe.py 补进 live.txt。

为什么不在构建里写 live.txt：探测要跑几百个请求，放在构建里会拖慢并加重冲突；
这个脚本可以由云主机定时跑，只提交一个 json。
"""
import concurrent.futures as cf
import os
import json
import re
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

UA = {"User-Agent": "okhttp/3.15"}
NUM_MIN, NUM_MAX = 1, 17          # 央视 1–17
AMBIGUOUS = {6}                   # 0006 在个别服务器是 CCTV-5+，没历史记录就不补
PROBE_TIMEOUT = 8
DEFAULT_Q = "?key=txiptv&playlive=1&authid=0"
HOSTS_FILE = "tsfile_hosts.txt"
VERIFIED6_FILE = "tsfile_verified6.txt"
PRESCAN_NUMS = ("0001", "0006")   # 存活预筛用的台号
SPEED_TIMEOUT = 12
SPEED_CAP = 2_000_000             # 单次测速最多读 2MB，防止极快线路读太久
SPEED_WINDOW = 4.0                # 固定 4 秒窗口算平均吞吐（2026-12-19：原来读满 400KB 就停，
                                  # 测到的是突发峰值，同一条线两次能差 3 倍，排序会抖）


def load_seeds(path=HOSTS_FILE):
    """种子主机：一行一个 base，可选用空格跟查询串。返回 {base: q}。"""
    seeds = {}
    p = Path(path)
    if not p.exists():
        return seeds
    for ln in p.read_text(encoding="utf-8").splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split()
        base = parts[0].rstrip("/")
        seeds[base] = parts[1] if len(parts) > 1 else DEFAULT_Q
    return seeds


def load_verified6(path=VERIFIED6_FILE):
    p = Path(path)
    if not p.exists():
        return set()
    return {ln.strip().rstrip("/") for ln in p.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")}


def load_live(path="live.txt"):
    text = open(path, encoding="utf-8").read()
    group = ""
    entries = []                  # (group, name, urls)
    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            continue
        if "#genre#" in s:
            group = s.split(",")[0].strip()
            continue
        if "," not in s:
            continue
        name, urls = s.split(",", 1)
        entries.append((group, name.strip(), [u for u in urls.split("#") if u.strip()]))
    return entries


def build_maps(entries):
    """服务器 → 参数模板；服务器+编号 → 台名；编号 → 台名（全局投票）。"""
    srv_q = defaultdict(Counter)
    srv_num_name = defaultdict(Counter)      # (base, num) -> Counter(台名)
    num_name = defaultdict(Counter)
    have = defaultdict(set)                  # 台名 -> 已有 URL 集合
    url_re = re.compile(r"^(https?://[^/]+)/tsfile/live/(\d{1,4})_\d+\.m3u8(\?[^\s#]*)?$")
    for _g, name, urls in entries:
        for u in urls:
            have[name].add(u)
            m = url_re.match(u)
            if not m:
                continue
            base, num, q = m.group(1), "%04d" % int(m.group(2)), m.group(3) or ""
            srv_q[base][q] += 1
            srv_num_name[(base, num)][name] += 1
            num_name[num][name] += 1
    return srv_q, srv_num_name, num_name, have


def http_state(u):
    """三态：'' 死线，'live' 真直播，'rec' 录像/回看（ENDLIST 或超长窗口就是整段视频冒充直播）。

    2026-12-19：原来这里只返回真假，录像靠家宽测速结果里的 liv 字段判；家宽那条链路整个
    删掉后，容器里的 ENDLIST 标记就成了唯一的判据，所以改在这里判。
    """
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=PROBE_TIMEOUT) as r:
            b = r.read(8192)
        if r.status != 200 or not b.startswith(b"#EXTM3U") or b".ts" not in b:
            return ""
        if b"ENDLIST" in b:
            return "rec"
        return "live"
    except Exception:
        return ""


def measure(u):
    """读 m3u8 → 下首个分片（限量）→ 估算 KB/s。返回 (kb, note)。"""
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=PROBE_TIMEOUT) as r:
            txt = r.read(8192).decode("utf-8", "ignore")
        seg = [l.strip() for l in txt.splitlines() if ".ts" in l and not l.startswith("#")]
        if not seg:
            return 0.0, "noseg"
        su = seg[0] if seg[0].startswith("http") else u.rsplit("/", 1)[0] + "/" + seg[0].lstrip("./")
        t0 = time.time()
        n = 0
        with urllib.request.urlopen(urllib.request.Request(su, headers=UA), timeout=SPEED_TIMEOUT) as r:
            while time.time() - t0 < SPEED_WINDOW and n < SPEED_CAP:
                b = r.read(65536)
                if not b:
                    break
                n += len(b)
        dt = max(time.time() - t0, 0.5)
        return round(n / dt / 1024, 1), ""
    except Exception as e:
        return 0.0, str(e)[:30]


def main(live_path="live.txt", out_path="tsfile_probe.json"):
    entries = load_live(live_path)
    srv_q, srv_num_name, num_name, have = build_maps(entries)
    verified6 = load_verified6()

    # 种子主机并进来：live.txt 里有记录的优先用它的查询串，其余用默认模板
    seeds = load_seeds()
    added_seed = 0
    for base, q in seeds.items():
        if base not in srv_q:
            srv_q[base][q] += 1
            added_seed += 1
    print("[探测] 主机池 %d 台（live.txt %d + 种子新增 %d）"
          % (len(srv_q), len(srv_q) - added_seed, added_seed))

    # 第一轮：存活预筛。每台只试 2 个台号，一台都不通的直接跳过，
    # 免得 1000+ 台 × 17 个台号全量扑空（那是 1.8 万个请求）。
    def _prenum(base):
        q = srv_q[base].most_common(1)[0][0]
        return [(base, n, "%s/tsfile/live/%s_1.m3u8%s" % (base, n, q)) for n in PRESCAN_NUMS]

    pre_jobs = [j for base in srv_q for j in _prenum(base)]
    alive_bases = set()
    workers = int(os.environ.get("PROBE_WORKERS", "64"))
    with cf.ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(http_state, j[2]): j for j in pre_jobs}
        for f in cf.as_completed(futs):
            if f.result():
                alive_bases.add(futs[f][0])
    print("[预筛] %d 台有响应 / %d 台（每台试 %s）"
          % (len(alive_bases), len(srv_q), "/".join(PRESCAN_NUMS)))

    # 第二轮：活下来的主机全量探 0001–0017
    jobs = []   # (base, q, num, 台名, 是否新增)
    for base in sorted(alive_bases):
        q = srv_q[base].most_common(1)[0][0]
        for num in range(NUM_MIN, NUM_MAX + 1):
            key = "%04d" % num
            names = srv_num_name.get((base, key))
            name = names.most_common(1)[0][0] if names else (
                num_name[key].most_common(1)[0][0] if key in num_name else None)
            if not name:
                continue
            if num in AMBIGUOUS and base in verified6:
                name = "CCTV-6 电影"   # 抽帧核对过的节点：0006 就是 CCTV-6，别被全局投票带偏
            elif num in AMBIGUOUS and not names:
                continue          # 0006 有 CCTV-5+/CCTV-6 两种，没核对过不瞎补
            u = "%s/tsfile/live/%s_1.m3u8%s" % (base, key, q)
            jobs.append((base, key, name, u, u not in have.get(name, set())))

    print("[探测] %d 个地址（其中新增候选 %d）" % (len(jobs), sum(1 for j in jobs if j[4])))

    dead = []           # 明确判死/判录像的地址，交给 apply_tsfile_probe 挪进隐藏清单
    alive = []          # (base, key, name, url, is_new, state)
    with cf.ThreadPoolExecutor(workers // 2) as ex:
        futs = {ex.submit(http_state, j[3]): j for j in jobs}
        for f in cf.as_completed(futs):
            st = f.result()
            if st == "live":
                alive.append(futs[f] + (st,))
            else:
                # '' = 连不上/不是直播流；'rec' = 录像冒充直播。两种都不该留在直播列表里
                b, k, nm, u, is_new = futs[f]
                dead.append({"u": u, "name": nm, "num": k, "srv": b,
                             "why": "rec" if st == "rec" else "dead"})
    print("[探测] 存活 %d/%d" % (len(alive), len(jobs)))

    # 对全部活线测速（2026-12-19 改：原来只测新增候选，导致一条线第二次上榜时就没有 kb，
    # 排序时被当成"未知"甩到末尾，几轮下来顺序会来回抖）。557 条活线测一轮约 4 分钟。
    fresh = alive
    speeds = {}
    if fresh:
        with cf.ThreadPoolExecutor(int(os.environ.get("SPEED_WORKERS", "16"))) as ex:
            futs = {ex.submit(measure, a[3]): a for a in fresh}
            for f in cf.as_completed(futs):
                kb, note = f.result()
                if kb > 0:
                    speeds[futs[f][3]] = kb
        print("[探测] 测速 %d/%d 条可用" % (len(speeds), len(fresh)))

    # 第三轮：央视/卫视里非 tsfile 格式的线路（这批是公开列表抓来的，从来没人测过）
    tsfile_url_re = re.compile(r"/tsfile/live/\d{1,4}_\d+\.m3u8")
    already = {a[3] for a in alive}
    extra_jobs = []
    for _g, name, urls in entries:
        if _g not in ("央视频道", "卫视频道"):
            continue
        for u in urls:
            if tsfile_url_re.search(u) or u in already:
                continue
            base = re.match(r"^(https?://[^/]+)/", u)
            extra_jobs.append((base.group(1) if base else "", name, u))
    # 去重
    seen_x, xjobs = set(), []
    for b, n, u in extra_jobs:
        if u in seen_x:
            continue
        seen_x.add(u)
        xjobs.append((b, n, u))
    print("[探测] 非 tsfile 的央视/卫视线路 %d 条，一并探活" % len(xjobs))
    if xjobs:
        with cf.ThreadPoolExecutor(workers // 2) as ex:
            futs = {ex.submit(http_state, j[2]): j for j in xjobs}
            for f in cf.as_completed(futs):
                st = f.result()
                b, nm, u = futs[f]
                if st == "live":
                    alive.append((b, "extra", nm, u, False, st))
                else:
                    dead.append({"u": u, "name": nm, "num": "extra", "srv": b,
                                 "why": "rec" if st == "rec" else "dead"})
        print("[探测] 非 tsfile 线路新增活线 %d 条"
              % sum(1 for a in alive if a[1] == "extra"))

    channels = defaultdict(list)
    for base, key, name, u, is_new, st in alive:
        channels[name].append({"u": u, "kb": speeds.get(u, 0), "srv": base, "num": key,
                               "new": is_new, "rec": st == "rec"})
    for name in channels:
        channels[name].sort(key=lambda x: (x["rec"], -x["kb"]))

    out = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "servers": len(srv_q),
        "alive_servers": len(alive_bases),
        "tested": len(jobs),
        "alive": len(alive),
        "channels": channels,
        "dead": dead,
    }
    json.dump(out, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("[探测] 写出 %s：%d 个频道有活线，判死/录像 %d 条" % (out_path, len(channels), len(dead)))
    for name in sorted(channels)[:20]:
        print("   %-16s %d 条" % (name, len(channels[name])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*(sys.argv[1:3] or ["live.txt", "tsfile_probe.json"])))