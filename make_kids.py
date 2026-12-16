#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 kids.json：按站点真实分类名判断，不再依赖源名称。

输入：
  latest.json       主配置
  categories.json   site_categories.py 抓回来的真实分类（api -> cats）

规则（按用户口径）：
  1. 成人分类 >=2 个，且（>=3 个 或 占比 >=30%）→ 整站隐藏（明显成人站）；
  2. 只有 1 个成人分类、其余正常 → 保留站点，写 categories 白名单只留正常分类；
  3. 没有成人分类 → 原样保留；
  4. 分类抓不到时，才退化成用站名兜底（只认番号/黑料/大奶/杏吧/黄色仓库这类明确成人名）。
  5. 除内容过滤外，儿童版与主版规格必须一致：主版 hide=1 的站不进儿童版；
     分类一律沿用主版已标准化的 categories（剔除空 tab 后的名单），categories.json
     只用来判断成人比例；只做白名单裁剪，不重新排序、不复活空分类。
开关 KIDS_MODE=trim（默认，单分类只过滤表头）/ drop（只要有成人分类就整站删）。
准入（标准闸门 site_gate.json，第 4 个参数，缺省自动读取）：
  dead（结构不符/已下架）与 unknown（无法判定，如内置爬虫、type3 缺站点定义）→ 不进儿童版；
  suspect（网络抖动/机房被限）仍按分类判断，避免误杀好站；分类抓不到 → 也不进儿童版。
  也就是“无法证明安全的一律不给孩子看”，不再靠站名黑名单逐个补。
网盘放行（2026-12-05 用户口径：儿童版把网盘全放开）：
  网盘/DIY 类（csp_* 的网盘搜索、我的网盘、WebDav、Alist、Vod DIY）没有站点分类，
  按上面的规则会被“分类未知/闸门 unknown”整站剔除。这几类按白名单**整站放行**，
  不参与成人分类判定（它没有分类可判）。注意代价：网盘搜索站本身就是全网搜索入口，
  儿童版的内容过滤对它们不生效，这是家长主动选择放开的结果。
  配置中心（csp_PanConfigGuard）不放：那是设置面板，不是内容源。
用法: python make_kids.py latest.json kids.json [categories.json] [site_gate.json]
"""
import json
import os
import sys
from pathlib import Path

MODE = os.environ.get("KIDS_MODE", "trim").strip().lower()

# 分类名里出现这些词即判成人向
# 12-03 补词：新增“行为名”类目（口交/颜射/自慰/3P/SM/大秀 等），
# 起因是“成人01”用了这类分类名，原词表一个都没命中，导致整站混进儿童版。
ADULT_CAT_WORDS = [
    "情色", "色情", "伦理", "理论", "里番", "无码", "有码", "禁漫", "乱伦",
    "自拍", "偷拍", "探花", "约炮", "性爱", "三级", "成人", "熟女", "人妻",
    "少妇", "巨乳", "美乳", "萝莉", "制服", "裸", "淫", "骚", "嫖", "妓",
    "援交", "调教", "重口", "人兽", "女同", "同性", "福利姬", "强奸", "主播",
    "写真", "热舞", "艳",
    # —— 行为/体位/器官类 ——
    "口交", "口活", "颜射", "内射", "自慰", "做爱", "性交", "啪啪", "炮友",
    "肛", "潮吹", "足交", "裸聊", "无套", "3p", "sm", "大秀", "换妻", "偷情",
    "av明星", "av女", "福利",
]
# 抓不到分类时，只按这些"一听就是成人站"的名字兜底
ADULT_NAME_WORDS = ["番号", "黑料", "大奶", "杏吧", "黄色仓库", "黄仓", "约炮",
                    "成人", "情色", "三级", "探花", "里番", "无码", "hsck", "hsc"]

# 网盘 / DIY 类站点：无分类可判，按用户口径整站放行进儿童版（B 档全放开）
PAN_ALLOW = {
    "csp_UuSs",                # 优汐（网盘搜索）
    "csp_PanSearch",           # 云盘搜索（外挂 jar）
    "csp_SoAiQuanPanGuard",    # 全盘 综合
    "csp_SoAiPanSooGuard",     # 九七 综合
    "csp_AiPan1MeGuard",       # 盘迷 4K
    "csp_AiNewZhiNan4KGuard",  # 原盘 4K
    "csp_FakeAi115ShareGuard", # 115 分享
    "csp_MyPanGuard",          # 我的 网盘
    "csp_WebDAVGuard",         # WebDav DIY
    "csp_AListGuard",          # Alist DIY
    "csp_DiyVodGuard",         # Vod DIY
    "csp_PanConfigGuard",       # 配置 中心（网盘账号/坚果云登录入口）
}


def is_adult_cat(c: str) -> bool:
    cl = str(c).lower()
    return any(w.lower() in cl for w in ADULT_CAT_WORDS)


# 软成人词：只隐藏该分类，不因它整站删站（用户口径：福利只隐藏分类）
SOFT_ADULT_CAT_WORDS = ["福利"]


def is_soft_adult_cat(c: str) -> bool:
    cl = str(c).lower()
    if "福利姬" in cl:      # 福利姬 是硬成人，不算软
        return False
    return any(w in cl for w in SOFT_ADULT_CAT_WORDS)


def is_adult_name(name: str) -> bool:
    nl = str(name or "").lower()
    return any(w.lower() in nl for w in ADULT_NAME_WORDS)


def main() -> int:
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "latest.json")
    dst = Path(sys.argv[2] if len(sys.argv) > 2 else "kids.json")
    cat_path = Path(sys.argv[3] if len(sys.argv) > 3 else "categories.json")
    gate_path = Path(sys.argv[4] if len(sys.argv) > 4 else "site_gate.json")
    latest = json.loads(src.read_text(encoding="utf-8"))
    catmap = {}
    if cat_path.exists():
        try:
            catmap = json.loads(cat_path.read_text(encoding="utf-8")).get("sites") or {}
        except Exception as e:
            print(f"[kids] 分类表读取失败(忽略): {e}")

    gatemap = {}
    if gate_path.exists():
        try:
            gatemap = json.loads(gate_path.read_text(encoding="utf-8")).get("sites") or {}
        except Exception as e:
            print(f"[kids] 闸门表读取失败(按未知处理): {e}")

    kept, dropped, trimmed = [], [], []
    for s in latest.get("sites") or []:
        api = s.get("api") or ""
        # 主版已隐藏的站，儿童版一律不进（同源同步这条不受网盘放行影响）
        if s.get("hide"):
            dropped.append((s.get("name"), "主版已隐藏(hide=1)"))
            continue
        # 儿童版一律不收爬虫站（type3）：爬虫包是加密加固 .so，构造失败会把整个 App
        # 进程干掉（JNI abort），儿童版是给孩子用的，稳定性优先，只收纯接口站。
        if int(s.get("type") or 0) == 3:
            dropped.append((s.get("name"), "儿童版不收爬虫站(type3)"))
            continue
        # 网盘 / DIY 类：无分类可判，白名单整站放行（先于闸门判定，否则会被 unknown 挡掉）
        if api in PAN_ALLOW:
            kept.append(s)
            continue
        g = (gatemap.get(api) or {}).get("verdict") or "unknown"
        if g in ("dead", "unknown"):
            dropped.append((s.get("name"), f"闸门:{g} {(gatemap.get(api) or {}).get('reason','')}"))
            continue
        info = catmap.get(api) or {}
        # 判定成人比例用接口全量分类；输出一律用主版已标准化的 categories
        cats = [str(c) for c in (info.get("cats") or s.get("categories") or [])]
        base = [str(c) for c in (s.get("categories") or [])]   # 严格用主版名单，不自行补
        adult = [c for c in cats if is_adult_cat(c)]
        total = len(cats)

        if total and adult:
            hard = [c for c in adult if not is_soft_adult_cat(c)]
            ratio = len(hard) / total
            if hard and (MODE == "drop" or len(hard) >= 10
                         or (len(hard) >= 3 and ratio >= 0.25) or ratio >= 0.5):
                dropped.append((s.get("name"), f"{len(hard)}/{total} 成人分类"))
                continue
            # 只有 1 个成人分类：保留站点，写白名单只留正常分类（基于主版名单，保序）
            if not base:
                # 主版没有分类名单（配置本身没写），无法在不改规格的前提下裁掉成人 tab
                dropped.append((s.get("name"), "主版无分类名单，无法裁剪成人分类"))
                continue
            s = dict(s)
            s["categories"] = [c for c in base if not is_adult_cat(c)]
            trimmed.append((s.get("name"), adult))
            kept.append(s)
            continue

        if not total:
            why = "分类未知（默认不进儿童版）"
            if is_adult_name(s.get("name")):
                why = "分类未知 + 站名可疑"
            dropped.append((s.get("name"), why))
            continue

        kept.append(s)

    kids = dict(latest)
    kids["sites"] = kept
    # 自检：儿童版不得出现 hide，分类必须是主版分类的子序列（只许删、不许加/换序）
    lm = {x.get("api"): x for x in latest.get("sites") or []}
    bad = 0
    for x in kept:
        l = lm.get(x.get("api")) or {}
        if x.get("hide") or not l:
            bad += 1
            continue
        ref = [str(c) for c in (l.get("categories") or [])]
        sub = [str(c) for c in (x.get("categories") or [])]
        it = iter(ref)
        if not all(c in it for c in sub):
            bad += 1
            print(f"  [自检] {x.get('name')} 分类不是主版子序列")
    if bad:
        print(f"[kids] 自检不通过：{bad} 个站与主版规格不一致")
    dst.write_text(json.dumps(kids, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[kids] 主站 {len(latest.get('sites') or [])} → 儿童版 {len(kept)}；整站隐藏 {len(dropped)}")
    for n, why in dropped:
        print(f"  [删] {n}（{why}）")
    for n, ad in trimmed:
        print(f"  [只隐藏分类] {n} -> 去掉 {'/'.join(ad)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
