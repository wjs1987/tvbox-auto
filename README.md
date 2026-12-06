# TVBox 自动维护仓库（自用 OK影视 源）

一个人的自建源：GitHub Actions 每天爬 GitHub 上的公开配置清单，测活、测速，产出 `latest.json`
给天猫魔屏里的 OK影视（`com.fongmi.android.tv`）使用。**纯云端，不需要家里的电脑开机参与。**

> **先看 `STATE.md`**：现状快照（链路、口径、待办）。历史决策在 `PROJECT_CONTEXT.md`，改动流水在 `HANDOFF.md`。

## 只做一件事：采集站

本仓库只维护“采集站（CMS）”这一条线，也就是别人已经搭好的影视接口。

- ✅ 采集站：别人有片库和接口，我们只负责挑、测、筛
- ❌ 网盘：要各自登录、分享链接易失效、解析要维护 —— 已彻底下线
- ❌ 全网汇总（超级源）：要自建聚合服务 —— 已彻底下线

## 流水线

每天北京时间 00:30 手机端由系统任务调度自动测速并回传触发构建（＋每次推送代码）；北京时间 06:30 还有一轮兜底定时，若当天已有成功构建则自动跳过，只在手机没回传或触发失败时补跑。构建步骤：

```
爬取 GitHub 上的配置清单（sources_pool.json，多仓递归一层）
→ 提取点播源 / 直播频道 / 直播源引用
→ 按 (type, 规范化 API) 去重
→ 并发测试：HTTP 存活 + 延迟 + 片单数据量 + 真实可播性
→ 剔除不达标源（规则判定：结构判死 / 家宽实测失败待复测 / 连续失败已排除）
→ 按 可播性 → 片单量 → CDN 速度 → 延迟 排序，取前 50 个
→ 生成 latest.json（+ report.md），自动提交回仓库
```

直播清单是人工核验过的成果（`live.txt`，只保留序列会前进的真直播），不再由每日任务重建，避免混入伪直播；配置里直播只放
**url 引用**，频道表等用户点进直播页才加载，主配置因此保持在 20KB 出头。

## 关键设计（别随手改）

- **站点 key 是 API 的短哈希**，不是序号；改成 `src1/src2` 递增会让客户端收藏全部失效。
- **jar 自托管在 `libs/`**，用 jsDelivr 的 `.png` 后缀分发（jsDelivr 对 `.jar` 返回 403，
  对 `.png` 秒开；客户端只校验字节和 md5，不看后缀）。raw 直连 2.7MB 的 jar 实测 142 秒后被重置。
- **quickSearch 只给 type=1 且无 jar/ext 的最快 6 个 CMS 源**；全开会让 1GB 内存的魔屏搜索页长时间空白。
- **直播外链**：`latest.json` 里 `lives` 只留 `live.txt` 的 url，别把几千个频道内联回去（会把配置撑到 400KB）。
- **只从 GitHub 取源**：格式统一（TVBox JSON）、免登录、无反爬；其他站点的 txt/网页/二维码
  一律不接，避免天天维护解析器。
- **不达标判定全部靠规则，不维护手写黑名单**：结构闸门判死（`site_gate.py`）+ 家宽实测状态机（失败进观察区不入选、连续失败进排除名单、实测恢复自动复活）；整域不可信（同域累计失败≥2 次且无一次成功）只拦该域名下没用过的新源。新源进来统一过这套判定，不再有手写域名/站点表。
- **速度闸门**：`speed_gate.py` 用手机家宽实测速度（`home_speed_rank.json`）定可见范围——稳态速度 >=200KB/s **且最慢分片 >=100KB/s** 的按速度从快到慢排前面；低于门槛或"平均够快但某个分片掉到 100KB/s 以下"的 `hide:1`（不删，实测变快自动恢复）；没有实测数据的保持可见、排在实测源之后。`speed` 是**稳态**值（末 3 片均值），不是首段突发值。阈值是 `SPEED_MIN` / `MIN_SEG` 两个常量，按体验调。
- **首页形态体检**（**已停用，2026-12-06**）：原由手机侧 `phone/site_probe.py` 每天对每个站请求一次 `api?ac=list`，构建侧 `apply_probe.py` 裁决——形态不符（HTML/空白/JSON 与 XML 反了）一次即 `hide:1`，连接失败连续两次才隐藏，恢复后自动取消隐藏；状态在 `probe_state.json`，不删站点数据。手机端退役后无人产出 `home_probe.json`，`apply_probe.py` 已加 2 天新鲜度闸门，届时自动跳过。

## 魔屏 OK影视 配置地址

```
首选：https://gh-proxy.com/https://raw.githubusercontent.com/WJS1987/tvbox-auto/main/latest.json
备用1：https://cdn.jsdelivr.net/gh/WJS1987/tvbox-auto@main/latest.json
备用2：https://raw.githubusercontent.com/WJS1987/tvbox-auto/main/latest.json
```

- jsDelivr 对 `@main` 有静态缓存（实测落后 9~10 小时），所以首选 gh-proxy（0.6 秒、实时）；
  raw 直连要 20 秒以上，只当最后兜底。
- 流水线每轮结束会主动 purge jsDelivr 的 `latest.json` / `live.txt` 缓存。

## 目录

| 文件 | 作用 |
|---|---|
| `check_sources.py` | 主流水线：爬取、测活、测速、生成 `latest.json` + `report.md` |
| `build_live.py` | 直播整理（手动）：抓列表、归一化分组、合并多线路 → `live.txt` |
| `live_verify.py` | 直播核验（手动）：同一 m3u8 隔 8 秒抓两次，序列不动的一律剔除 → `live_verified.txt` |
| `sources_pool.json` | GitHub 配置清单地址池（想加源就加一行） |
| `config/tv.json` | 种子配置：参数沿用（ads 黑名单）+ 兜底源 |
| `libs/spider.png` | 全局爬虫包（type3 源用），jsDelivr 分发副本 |
| `libs/pan_spider.png` | 磁力站爬虫包（SeedHub / New6V 用） |
| `latest.json` / `live.txt` | 成品（客户端用） |
| `report.md` | 每轮运行报告（存活/失效/精选明细） |
| `kids.json` | 儿童版配置（去成人站 + 只留安全分类），给家里小孩用 |
| `site_meta.json` | 各站 `ac=list` 实测分类（含成人标记），儿童版过滤依据；接口有增删时可在家宽环境重测 |

## 本地跑一次（可选）

```bash
python check_sources.py --auto --crawl-only   # 只爬取看清单质量，不联网测
python check_sources.py --auto --limit 20     # 快速试 20 个源
python check_sources.py --auto                # 全量
python build_live.py                          # 单独重建 live.txt（原始全量）
python live_verify.py live.txt live_verified.txt   # 再核验，只留真直播
```

## 注意

- 仓库是 Public，内容任何人可见；配置里不含任何账号信息。
- `sources_pool.json` 里的清单仓库随时可能停更，流水线会自动跳过失败的地址。
- 儿童版 `kids.json`：站名不可信（"百花/滴滴/大地"都是成人站），所以按实测分类判定——整站成人→不进；综合站里的成人分类→只屏蔽该分类（写进该站 `categories` 白名单）。新增站点在 `site_meta.json` 里没有实测记录时，默认不进儿童版。
- 冷启动 12~13 秒，瓶颈在 OK影视 自身首屏加载，配置侧已无优化空间。
