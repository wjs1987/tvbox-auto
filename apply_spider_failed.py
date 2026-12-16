#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把「设备实测加载失败」的 type3 站压成隐藏态（hide=1 + searchable=0），不删除。

为什么要有这一步：csp_*Guard 这类爬虫包的实现是加密在 assets/*.guard 里，PC 侧
静态读不出内部类名，只有设备上真的加载一次才知道行不行。而 OK影视 遇到加载失败
不是抛异常，是 DexNative.getSpider 返回 null → JNI abort → 整个进程被杀 → 重启后
重新加载配置。搜索时 App 会并行实例化所有 jar 站，一个坏站就能把进程炸掉，所以
用户看到的就是「搜一下就重新加载配置」。

命中名单的站只隐藏、不删除（项目规则②），修好后从 spider_failed.json 里删掉那一条，
下一轮构建自动恢复可见。

用法：python apply_spider_failed.py latest.json [spider_failed.json]
"""
import json
import sys
from pathlib import Path

CONF = sys.argv[1] if len(sys.argv) > 1 else "latest.json"
FAILED = sys.argv[2] if len(sys.argv) > 2 else "spider_failed.json"


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main():
    cfg = load(CONF)
    if not Path(FAILED).exists():
        print(f"[spider闸门] 没有 {FAILED}，跳过")
        return 0
    try:
        items = load(FAILED).get("items") or []
    except Exception as e:
        print(f"[spider闸门] {FAILED} 解析失败: {e}")
        return 0

    # 失败指纹 = (类名, 包)。只封"这个包里的这个爬虫"，换了包自动放行——
    # 因为真正坏的是"包与爬虫的配对"，不是这个站名。这样不会变成永久黑名单。
    bad = {}
    paused = []
    for it in items:
        api = str(it.get("api") or "").strip()
        jar = str(it.get("jar") or "").strip()
        # enforce=false：保留案底但不封站（用于「换内核版本后复测」这类场景）
        if it.get("enforce") is False:
            if api:
                paused.append(it.get("name") or api)
            continue
        if api:
            bad[(api, jar)] = it.get("reason") or "设备实测加载失败"
    if paused:
        print(f"[spider闸门] 暂停执行 {len(paused)} 条（enforce=false）: {'、'.join(paused)}")
    if not bad:
        print("[spider闸门] 名单为空，跳过")
        return 0

    hit, already = [], []
    for s in cfg.get("sites", []):
        api = str(s.get("api") or "").strip()
        jar = str(s.get("jar") or "").strip()
        why = bad.get((api, jar))
        if not why:
            continue
        if s.get("hide") == 1 and s.get("searchable") == 0:
            already.append(s.get("name", ""))
            continue
        s["hide"] = 1
        s["searchable"] = 0
        # 顺带掐掉这些站点的样式改，免得界面上还留个空壳入口
        s.pop("style", None)
        hit.append(s.get("name", ""))

    Path(CONF).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    if hit:
        print(f"[spider闸门] 按设备实测失败名单隐藏 {len(hit)} 个站: {', '.join(hit)}")
    if already:
        print(f"[spider闸门] 已是隐藏态 {len(already)} 个: {', '.join(already)}")
    if not hit and not already:
        print(f"[spider闸门] 名单 {len(bad)} 个(类+包)指纹，但配置里没有完全匹配的站")
    return 0


if __name__ == "__main__":
    sys.exit(main())
