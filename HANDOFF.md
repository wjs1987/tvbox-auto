# 交接说明（当前状态 2026-11-28 · 已定稿）

这个仓库只有一件事：**每天自动产出一份能用的 OK影视 配置**。不需要本地电脑参与。

## 现在在跑什么

1. `build_live.py` → 抓 GitHub 上的 m3u 直播列表、归一化、分组、合并线路 → 写 `live.txt`
2. `check_sources.py --auto --top 50` → 爬 `sources_pool.json` 里的 GitHub 配置清单（多仓递归一层）
   → 提取源 → 并发测活/测速/试播 → 过三道判定（结构闸门 / 观察区 / 排除名单）→ 排序取 50 → 写 `latest.json` + `report.md`
3. Actions 自动提交；提交时用 `git pull --rebase -X theirs` 重试 5 次防并发冲突
4. 收尾 purge jsDelivr 的 `latest.json` / `live.txt` 缓存

定时：`.github/workflows/update.yml`，`cron: 0 22 * * *`（UTC）= 每天 06:30 北京时间，仅作兜底
（当天已有成功构建则 precheck 直接跳过）；主触发是手机 00:30 测速后 push，也可以手动 `workflow_dispatch`。

## 配置里是什么

- `sites`：50 个流水线精选的 CMS 采集站 + 2 个固定磁力站（SeedHub、New6V）
- `quickSearch`：只在最快 6 个纯 CMS 源上开（1GB 内存盒子并发搜索扛不住更多）
- `lives`：`自建直播` 指向 `live.txt`（外链），另加虎牙/斗鱼/YY 三个固定轮播 m3u
- `spider`：`libs/spider.png`（jsDelivr），客户端按字节和 md5 校验

## 已彻底删除，不要试图复活

| 功能 | 状态 |
|---|---|
| 全网汇总 / 超级源（EdgeOne 边缘函数、网盘播放、panck Cookie） | 代码与目录已删除，源站也已被删 |
| EdgeOne token 续签工作流 | 已删除 |
| 国内节点探测（EdgeOne 中转） | 已删除，改由家宽实测状态机（`registry.json`）兜底 |
| 网盘站（云盘搜索 / 我的云盘扫码登录 / 玩偶哥哥4K） | 已删除，网盘爬虫包 `libs/fty_spider.png` 一并删除 |
| 非 GitHub 源地址（gitee、ztha.top、nxog、qiaoji8、盒子迷、zbds 等） | 已删除，源池只留 GitHub |
| `device_test.py`（家宽端到端实测脚本） | 已删除（结论已定：瓶颈在 App 首屏） |

## 已知问题

- **冷启动 12~13 秒**：网络只占 1.5 秒，其余是 OK影视 首屏并发拉取与渲染。
  已排除配置体积、镜像速度、jar 预下载；实测更换默认站点最多省 0.5 秒，属 App 侧，无解。
- **海外机房测速不准**：`report.md` 里的延迟只作筛选参考，真实体验以魔屏为准。
- 直播频道在海外机房探测常显示"存活 0"，属正常（国内 IPTV 海外连不上），以设备实测为准。

## 增删源怎么做

- 加清单仓库：编辑 `sources_pool.json`，加一行 GitHub raw 地址
- 不手工屏蔽单个源：坏源由规则自动下沉（结构判死 / 家宽连续失败 / 失败观察区）；实测恢复会自动复活，无需人工放行
- 调数量：改 workflow 里的 `--top 50`（越大首页越重、加载越慢）

## 2026-12-05 排序口径改判（点播 min 优先 + 直播余量降档）

**动因**：实测 `home_results.json` 46 条可用站的 `speed` 与 `min` 相关系数仅 **0.140**（几乎无关），
`min` 中位数 125 KB/s，61% 的站 `min < 150`。按 `speed` 排序等于随机排稳定度：
`360资源ZZ` 按 speed 第 1（8248 KB/s）但 `min` 只有 178、drop 3.22（后段是前段 3 倍，属突发虚高），
按 min 实测只到第 15；`量子` min 971、drop 0.96 才是真稳。

**改法**：
- `speed_gate.py` 排序键 `(fresh, tier, -min, -speed, i, site)`：
  主键 `min`（最慢分片）降序，`-speed` 只做同 min 差的次级键；
  `tier`：`drop < DROP_WEAK(0.7)` 即"越播越慢"降一级，排在 drop 正常者的后面（不隐藏、只降序）。
  历史记录 / 同站兜底分支没有 min，用 speed 充当 min（口径不变、不虚降）。
- 可见判定不变：`speed >= SPEED_MIN(200)` 且 `min >= MIN_SEG(100)`。`min < 100` 仍直接 hide（比 60 更严）。
- `apply_live_speed.py` 排序键 `(weak, -kb)`：`kb < br*MIN_MARGIN(1.3)`（实测跑不过播放码率 1.3 倍）
  视为隐性卡顿，同频道内降一级再按 kb 排。`br` 缺失时 weak=0，保持原顺序。
  直播 `kb` 本身已是 `min(vals)`（3 片最差），与手机端 `live_test.py` 口径一致，无需改算法。

**验证**：本地以仓库现有 `home_results.json` 重跑 `speed_gate.py`，可见数仍 73（无站点被误隐藏），
排序首四变为 量子(min 971) / 玉兔(min 335) / 非凡影视(310) / 百花资源(294)，`360资源ZZ` 由第 1 降到第 15。
直播重跑 84 频道顺序零变化（余量不足的线路本就 kb 偏低、不在前 5 名额内），属安全改动。
