#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把每个频道的「第 1 条线路」原样镜像到线路列表末尾（尾环）。

为什么需要：FongMi 内核的直播出错自动换线是这样的（LivePlaybackController.fallbackAfterError）：

    if (!LiveSetting.isChange() || channel == null || channel.isLast()) return;
    nextLine(true);

即「当前已经是最后一条」时直接放弃，不会绕回第一条。于是用户上次停在最后一条、
今天这条线又挂了，画面就死在那里不动。

配置层绕法：让最后一条线路的地址就是第 1 条的地址。这样
  - 切到末条 = 播第 1 条，通常就是最稳的那条；
  - 收藏里记的是地址，末条地址 = 首条地址，下次打开按地址找回时会落到第 1 条。

幂等：每次先删掉历史镜像（重复地址只保留第一次出现的位置），再追加到末尾。
必须放在 apply_tsfile_probe.py 排序之后执行，否则排序会把镜像项挪到中间。
"""
import sys

MAX_LINES = 16   # 与其它环节一致（2026-12-19 由 8 放大）
SKIP_GROUPS = ("更新时间",)


def main(path="live.txt"):
    lines = open(path, encoding="utf-8").read().splitlines()
    group = ""
    out = []
    looped = 0
    skipped = 0

    for ln in lines:
        s = ln.rstrip("\r")
        if "#genre#" in s:
            group = s.split(",")[0].strip()
            out.append(s)
            continue
        if not s or group in SKIP_GROUPS or "," not in s:
            out.append(s)
            continue

        name, urls = s.split(",", 1)
        parts = [u for u in urls.split("#") if u.strip()]
        if len(parts) < 2:
            # 只有一条线路，没什么可绕的
            out.append(s)
            skipped += 1
            continue

        # 1) 去重：保留每个地址第一次出现的位置
        uniq = []
        for u in parts:
            if u not in uniq:
                uniq.append(u)
        # 2) 尾部镜像：末条 = 首条
        if uniq[-1] != uniq[0]:
            if len(uniq) < MAX_LINES:
                uniq.append(uniq[0])
            else:
                # 已经满 8 条：把最末那条备线让位给首条镜像（备线每天会被外部列表重新补回来）
                uniq[-1] = uniq[0]
            looped += 1
        out.append("{},{}".format(name.strip(), "#".join(uniq)))

    open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")
    print("[尾环] 处理完成：{} 条频道已首尾相接，{} 条单线路跳过".format(looped, skipped))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "live.txt"))