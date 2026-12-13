#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫一遍 live.txt 里出现过的 tsfile 服务器 × 频道号，把活着的线路记录下来。

背景：国内 IPTV 的 `/tsfile/live/{编号}_{线号}.m3u8` 通道里，**0001–0017 是央视 1–17 台**
（多台服务器抓帧核对过台标）。这套地址不在任何公开直播列表里，只能自己探。

做法：
1. 从 live.txt 反推出「服务器 → 访问参数」和「服务器+编号 → 台名」；
2. 对每台服务器探 0001–0017，返回 #EXTM3U 就算活；
3. 对「该台当前列表里还没有」的活线再下首个分片估速度（用于排序）；
4. 结果写 tsfile_probe.json，由构建里的 apply_tsfile_probe.py 补进 live.txt。

为什么不在构建里写 live.txt：探测要跑几百个请求，放在构建里会拖慢并加重冲突；
这个脚本可以由云主机定时跑，只提交一个 json。
"""
import concurrent.futures as cf
import json
import re
import sys
import time
import urllib.request
from collections import Counter, defaultdict

UA = {"User-Agent": "okhttp/3.15"}
NUM_MIN, NUM_MAX = 1, 17          # 央视 1–17
AMBIGUOUS = {6}                   # 0006 在个别服务器是 CCTV-5+，没历史记录就不补
PROBE_TIMEOUT = 8
SPEED_TIMEOUT = 12
SPEED_CAP = 400_000               # 测速最多读 400KB，够判断快慢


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


def http_ok(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=PROBE_TIMEOUT) as r:
            b = r.read(4096)
            return r.status == 200 and b.startswith(b"#EXTM3U") and b".ts" in b
    except Exception:
        return False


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
            while n < SPEED_CAP:
                b = r.read(65536)
                if not b:
                    break
                n += len(b)
        dt = max(time.time() - t0, 0.05)
        return round(n / dt / 1024, 1), ""
    except Exception as e:
        return 0.0, str(e)[:30]


def main(live_path="live.txt", out_path="tsfile_probe.json"):
    entries = load_live(live_path)
    srv_q, srv_num_name, num_name, have = build_maps(entries)

    jobs = []   # (base, q, num, 台名, 是否新增)
    for base, qc in srv_q.items():
        q = qc.most_common(1)[0][0]
        for num in range(NUM_MIN, NUM_MAX + 1):
            key = "%04d" % num
            # 台名优先级：该服务器上有历史记录 > 全局投票
            names = srv_num_name.get((base, key))
            name = names.most_common(1)[0][0] if names else (
                num_name[key].most_common(1)[0][0] if key in num_name else None)
            if not name:
                continue
            if num in AMBIGUOUS and not names:
                continue          # 0006 有 CCTV-5+/CCTV-6 两种，没本地记录就不瞎补
            u = "%s/tsfile/live/%s_1.m3u8%s" % (base, key, q)
            jobs.append((base, key, name, u, u not in have.get(name, set())))

    print("[探测] 服务器 %d 台 × 央视 1–17 = %d 个地址（新增候选 %d）"
          % (len(srv_q), len(jobs), sum(1 for j in jobs if j[4])))

    alive = []
    with cf.ThreadPoolExecutor(16) as ex:
        futs = {ex.submit(http_ok, j[3]): j for j in jobs}
        for f in cf.as_completed(futs):
            if f.result():
                alive.append(futs[f])
    print("[探测] 存活 %d/%d" % (len(alive), len(jobs)))

    # 只对新增候选测速；已在列表里的不用再测（那是 App 的活）
    fresh = [a for a in alive if a[4]]
    speeds = {}
    if fresh:
        with cf.ThreadPoolExecutor(8) as ex:
            futs = {ex.submit(measure, a[3]): a for a in fresh}
            for f in cf.as_completed(futs):
                kb, note = f.result()
                if kb > 0:
                    speeds[futs[f][3]] = kb
        print("[探测] 新增候选测速 %d 条可用" % len(speeds))

    channels = defaultdict(list)
    for base, key, name, u, is_new in alive:
        channels[name].append({"u": u, "kb": speeds.get(u, 0), "srv": base, "num": key, "new": is_new})
    for name in channels:
        channels[name].sort(key=lambda x: -x["kb"])

    out = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "servers": len(srv_q),
        "tested": len(jobs),
        "alive": len(alive),
        "channels": channels,
    }
    json.dump(out, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("[探测] 写出 %s：%d 个频道有活线" % (out_path, len(channels)))
    for name in sorted(channels)[:20]:
        print("   %-16s %d 条" % (name, len(channels[name])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*(sys.argv[1:3] or ["live.txt", "tsfile_probe.json"])))