#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单台线路数统一封顶（2026-12-19，用户要求"全部整改"）。

背景：merge_live / apply_tsfile_probe / live_loop 都是 16 条，apply_chmap 却是 18 条，
口径不统一，导致 CCTV-5 24 条、CCTV-15 24 条这样"第一个出现的台不裁剪"的台一直超标。
线路越多，魔屏上换线越慢、App 自测排队越长（用户 1.0.16 后仍有"后台探测排队"体感）。

规则：
- 每台最多 MAX_LINES（16）条**有效线路**；live_loop 最后追加的"末条镜像首条"不算有效线路，
  所以本脚本先摘掉末尾镜像再截断，写回时保持"前 16 条 + 镜像"的形态。
- 超出的线路不删除，原样写入 live_hidden.txt（理由写明"超出单台 16 条上限"），随时可恢复。
- 幂等：复跑 0 变化；留痕 cap_live_last_run.json。
位置：dedupe_url_rows.py 之后、live_loop.py 之前。
"""
import json
import sys
import time
from pathlib import Path

from apply_tsfile_probe import MAX_LINES, append_hidden

LIVE = Path(sys.argv[1] if len(sys.argv) > 1 else "live.txt")
LOG = LIVE.with_name("cap_live_last_run.json")


def main():
    if not LIVE.exists():
        print("[封顶] 找不到 %s" % LIVE)
        return 1
    lines = LIVE.read_text(encoding="utf-8").splitlines()
    out, entries, capped = [], [], []
    group = ""

    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if "#genre#" in s:
            group = s.split(",")[0].strip()
            out.append(ln)
            continue
        if "," not in s:
            out.append(ln)
            continue
        name, urls = s.split(",", 1)
        name = name.strip()
        parts = [u.strip() for u in urls.split("#") if u.strip()]
        mirror = len(parts) > 1 and parts[-1] == parts[0]
        body = parts[:-1] if mirror else parts
        if len(body) > MAX_LINES:
            for u in body[MAX_LINES:]:
                entries.append("[%s] %s  超出单台 %d 条上限  %s" % (group, name, MAX_LINES, u))
            capped.append({"group": group, "name": name, "was": len(body), "now": MAX_LINES})
            body = body[:MAX_LINES]
        if mirror:
            body = body + [body[0]]
        out.append("{},{}".format(name, "#".join(body)))

    LIVE.write_text("\n".join(out) + "\n", encoding="utf-8")
    if entries:
        append_hidden(entries, LIVE)
    LOG.write_text(json.dumps({"when": time.strftime("%Y-%m-%d %H:%M:%S"),
                               "max_lines": MAX_LINES, "capped": capped},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    for c in capped:
        print("[封顶] %-16s %d → %d 条" % (c["name"], c["was"], c["now"]))
    print("[封顶] 上限 %d 条，本次裁掉 %d 条（已写入 live_hidden.txt，可恢复）；超标的台 %d 个"
          % (MAX_LINES, len(entries), len(capped)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
