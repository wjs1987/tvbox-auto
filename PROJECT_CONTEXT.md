# 项目上下文（当前版 · 2026-11-28 定稿）

## 一句话

用 GitHub Actions 每天从 **GitHub 上的公开配置清单**里爬源、测活、测速，产出一份纯静态的
`latest.json`，供家里的天猫魔屏（`com.fongmi.android.tv`，OK影视）直接拉取。全免费、纯云端。
只做“采集站”这一条线，网盘与全网汇总已彻底下线。

## 组成

| 组件 | 位置 | 作用 |
|---|---|---|
| 源清单池 | `sources_pool.json` | 13 条 GitHub raw 地址（ReneT3 系列 11 条 + niubihu1 + xiaolong69），流水线从这里爬 |
| 种子配置 | `config/tv.json` | 参数沿用（ads 黑名单等）+ 兜底源 + 直播频道原料 |
| 主流水线 | `check_sources.py` | 爬取 → 去重 → 测活/测速/试播 → 排序精选 → 写 `latest.json`、`report.md` |
| 直播整理 | `build_live.py` | 抓 GitHub m3u → 归一化分组 → 多线路合并 → 写 `live.txt` |
| 定时任务 | `.github/workflows/update.yml` | 主触发为手机 04:30 push（小米自动任务 04:25 打开 Termux）；06:30 兜底，当天已成功则跳过；跑完提交并 purge jsDelivr |
| 自托管 jar | `libs/*.png` | `spider.png`（全局 type3）、`pan_spider.png`（磁力站），jsDelivr 分发 |

## 客户端地址

```
https://gh-proxy.com/https://raw.githubusercontent.com/WJS1987/tvbox-auto/main/latest.json
```

备用：`https://cdn.jsdelivr.net/gh/WJS1987/tvbox-auto@main/latest.json`、raw 直连。

## 产物规格

- `latest.json`：约 25KB、50 精选 + 2 磁力，quickSearch 6 个，直播 4 条（1 外链 + 3 轮播 m3u）
- `live.txt`：约 85KB，由 GitHub m3u 合并去重生成
- 冷启动：12~13 秒（瓶颈在 App 首屏）

## 不要做

- 不要把直播频道内联回 `latest.json`（会从 20KB 涨到 400KB，冷启动显著变慢）
- 不要改站点 `key` 生成规则（会让客户端收藏/进度全部失效）
- 不要把 jar 直连 GitHub raw（2.7MB 会被重置，必须走 jsDelivr `.png`）
- 不要再引入网盘、聚合汇总、非 GitHub 源地址（都已明确放弃并删除）

## 分类与儿童版口径（标准化，不做手工补丁）

**站内分类（所有站点通用）**

- 名字与顺序**一律以接口真实 `class` 为准**，不用配置自带的 categories（旧配置常缺项/错序，会导致「点开分类一条都没有」）。
- **剔除父类（容器类）**：凡是只被条目 `type_id_1` 引用、自己从不作为条目 `type_id` 出现的 id，点进去必然 0 条，属于无意义空 tab，不写进 categories。
  判定方式：抓一页真实条目反推，不写死「电影/电视剧/综艺/动漫」这类具体 id。
- 拿不到 `class` 的站点保持原样，不猜。

**儿童版（kids.json）**

- 整站删除只看**硬成人分类占比**：硬成人分类 ≥10 个，或 ≥3 个且占比 ≥25%，或占比 ≥50%。
- 达不到上述阈值的站点**保留站点、只裁掉成人分类**（写 categories 白名单）。
- 软词（如「福利」）只裁分类，永不计入删站判定；「福利姬」仍算硬词。
- 站名兜底只在分类完全抓不到时启用，分类能拿到就不看站名。
- 分类抓不到、或闸门判 dead/unknown 的站，不进儿童版。

**家宽可达性口径（2026-12-03 增补）**

- 手机端首页体检 `phone/site_probe.py` 在请求前先做一次域名解析体检：解析失败、或解析到 1.1.1.1 / 0.0.0.0 / 127.x（不可能提供内容的地址）→ 判 `dns`，即"域名被污染/解析异常"，不用等超时去猜。
- TLS 握手被重置 → 判 `tls`。
- 判定阈值：`dns` / `tls` / 返回错格式（html、empty、json_on_xml、xml_on_json、unknown）属**确定性坏**，一次即 `hide`；`timeout` / `conn` 属抖动，连续 2 次才 `hide`。恢复正常后自动取消 hide。
- 被 hide 的站仍在配置与数据里，只是客户端不露出，可随时恢复；不删站、不加站名黑名单。
- 已知案例：`api.wsyzy.net`（裤佬丨采集）与 `bfzy2.tv`（暴风 资源）在家宽解析到 1.1.1.1，TLS 握手被重置，属于线路侧拦截，本地改 DNS 无效。
