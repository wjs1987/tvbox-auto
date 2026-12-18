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

## 2026-12-06 直播线路加活性判据（录像/回看不再冒充直播）

**动因**：用户报「湖南卫视线路1 是春节联欢晚会，两个多小时、可快进；线路2 是广告」。
线上 `live.txt` 里湖南卫视线路1 实测为
`https://txmov2.a.kwimgs.com/bs3/video-hls/5199687338554291078_hlsb.m3u8`：
**2096 个分片、可见总时长 10479 秒（约 2 小时 55 分）、带 `#EXT-X-ENDLIST`、`MEDIA-SEQUENCE` 恒为 0**
——这是一段完整的点播视频（快手 CDN 的固定文件），不是直播流。因为测速够快，被排到第一条，
用户点进去自然看到几小时前的老节目，且能随意拖动。

**判据（L 层，只看播放列表元数据；不额外请求、不下载分片，手机端零成本）**
| 标签 | 判定 | 含义 |
|---|---|---|
| `rec` | `#EXT-X-ENDLIST` / `PLAYLIST-TYPE:VOD` / 可见总时长 > 600s | 整段录像、回看，冒充直播 |
| `dead` | 非 2xx、连不上、撞重定向上限、解析不出分片 | 死链、签名跳转盘 |
| `live` | 其余（滑动窗口 3~10 片、无 ENDLIST） | 真直播 |

参数：`VOD_DUR_LIMIT=600`、`REDIR_LIMIT=5`（`phone/live_test.py` 顶部）。
依据：真直播 HLS 是滑动窗口，永远不会有 ENDLIST；整段点播必然有 ENDLIST 或声明 VOD，
或能看到几十分钟的总时长。签名跳转盘（每次 302 回自己换新 token）会撞到重定向上限。

**落地**
- `phone/live_test.py`：`parse_segs` 改为返回 `(segs, meta)`，`meta` 含 `code/redir/ns/dr/el/vd`；
  `test_one` 打 `liv` 标签；`rec` 直接不测速（省流量，反正不进排序）；
  `live_speed.json` 每条线路新增 `liv/dr/ns` 字段；`live_speed.txt` 里带 `[录像10479s]` 标注。
- `apply_live_speed.py`：排序改为 真直播(测速通过) → 未测新备线 → 录像永远垫底；
  一条通线都没有时保留原样（`dead+rec`），避免整台消失；
  被移出 `live.txt` 的线路写 `live_hidden.txt`（可恢复，不删除）。
  向后兼容：旧 `live_speed.json` 没有 `liv` 字段时按 `live` 处理，行为不变。
- 启用条件：手机端要跑到新版 `live_test.py`（`auto_speed.sh` 从 `/data/local/tmp/live_test.py` 同步），
  否则不产出 `liv` 字段，等于没改。

**已验证**
- `liv_of` 单测（VM 真实抓取）：线路1 → `rec`（10479s/ENDLIST）、线路2 `74.91.26.218` → `dead`（302 自我跳转）、
  线路3 `gitv` → `dead`（403 token 过期）、线路4 `63.141.230.178` → `dead`（连不上）。
- `apply_live_speed.py` 用造数据跑通：湖南卫视的春晚线被压到第 5 位；有真直播线的频道，录像直接被 5 条名额挤掉。

**没解决的部分（诚实记录）**
- 「内容不对但结构合法」的线（例如湖南卫视线路2 能出画面却是广告）**元数据判据管不了**：
  它的播放列表和真直播一模一样（3 片/30 秒/无 ENDLIST/`MEDIA-SEQUENCE` 在推进）。
  要判只能做内容层（抓片抽帧 + 同频道多线画面指纹互证 / 台标检测），需要 ffmpeg 且误判风险高，
  湖南卫视当前只剩 1 条能出画面的线，没有第三条可比对 —— 交叉校验也救不了，属"源本身就不对"。
- 湖南卫视公网源现状（2026-12-06 实测）：芒果 TV `hlsal-ldvt.qing.mgtv.com` token 403、
  `jxcbn.ws-cdn.gitv.tv` 403（token 2024-07 就过期）、aptv 的 `101.35.240.114:88/live.php` 404，
  备线池补不出真直播。卫视频道正版直播受版权限制，公网稳定源基本没有。

## 2026-12-06 与魔屏测速 App 对接（判据落到 App 侧）

**背景**：测速主战场已从手机 Termux 切到魔屏自研 App（`lt.tvcast.speedtest`，工程在
`/home/user/Doubao/chats/38457770648124418/speedtest/`）。手机端 `live_test.py` 产出的
`liv` 字段 App 不会产出，导致 `apply_live_speed.py` 的 rec 分层永远不触发 —— 判据等于没上线。

**实测证据（线上 `live_speed.json`，2026-12-05T22:19 那轮，84 频道）**：
`湖南卫视` 的春晚线 `txmov2.a.kwimgs.com/...5199687338554291078_hlsb.m3u8`
被 App 判为 `ok=True / kb=1462.7 / br=304.6`，排在频道第 1 位 —— 正是"录像冒充直播排第一"。

**App 侧改动（v3.9 / versionCode 30，`LiveTest.java`）**：
- `parseSegs(url, Meta)` 在媒体列表上填 `el`（EXT-X-ENDLIST）、`vd`（PLAYLIST-TYPE:VOD）、
  `dr`（EXTINF 累加总时长）、`ns`（分片数）；变体列表下钻后以子列表为准。
- `fetchPl()` 自带 302 跟随并记录 `code`/`hop`，跳数达 `REDIR_LIMIT=5` 直接判死（签名跳转盘）。
- `livOf()` 与手机端 `liv_of` 同义：非 2xx / 撞跳转上限 / `ns==0` → `dead`；
  `el || vd || dr > VOD_DUR_LIMIT(600)` → `rec`；其余 `live`。
- `testOne()`：`rec` 直接不测速（`note=rec<时长>`，`ok=false`），`dead` 也不降级盲测。
- `live_speed.json` / `live_partial.json` 每条新增 `liv/dr/ns`；
  写盘时**录像线优先占用名额**（否则按 ok 优先截断会把 rec 挤出前几条，仓库侧看不到就当成"未测新线"排中间）。

**仓库侧修复**：`apply_live_speed.py` 恢复 `3c98fe5` 的「余量 < 1.3 降档」（之前被 rec 那次改动覆盖），
现在排序键是 `(weak, -kb)`，与 rec 分层并存。

**已验证**：用线上真实 `live_speed.json`（84 频道、无 liv 字段）回归，跑完与线上 `live.txt` **零差异**（向后兼容）；
注入湖南卫视 `liv=rec/dr=10479` 后，该线被压到频道第 5 位、未删除，其余 4 条顺序不变。

## 2026-12-06 判据上线验证（魔屏 App v3.9 装好，跑完第一轮）

**结论：判据生效，湖南卫视春晚线不再排第一。**

- `live_speed.json`（10:43，84 频道 / 338 记录）**全部带 `liv` 字段**（338/338，无遗漏）。
- `rec` 2 条：`湖南卫视 txmov2.a.kwimgs.com`（10479s、2096 片、ENDLIST）、`CCTV-5 体育 107.150.60.122/live/cctv5hd.m3u8`（23s、ENDLIST）。
- `dead` 70 条（403/404/连不上/签名跳转盘）。
- 重排后湖南卫视：`107.150.60.122`(1259kb) → `63.141.230.178`(990) → `74.91.26.218`(572) → `txmov2`（录像，垫底第 4），未被删除。
- 分档：可用 238（≥400 176 · 150-400 26 · <150 36 · 余量不足 7 · st>0 2）。

**新增线路评估**：与昨天 268 条对比，url 差集新增 101 条、消失 39 条；新增里仅 17 条可用（17%），
83 条被剔除不进配置，17 条进 `live.txt`（其中 6 条排到频道第 1）。失败线不进配置，所以
"可用率从 85% 掉到 70.4%"只是分母变大，不代表播放变差 —— 结论：不必为新线单独做取舍，机制已经自动处理。

**仍需注意**：`74.91.26.218`（湖南卫视线路2，广告盘）结构合法、实测 572 KB/s，判 `live` 排第 3 —— 元数据判据的边界，符合事先说明。

## 2026-12-06 手机端退役（单测速点）

- 删除 `phone/` 全目录 + 根目录 `auto_speed.sh` / `phone_push.py` / `phone_speedtest.py` / `fetch_sites.py`。
  流水线不引用这些文件，`update.yml` 只调 `registry.py` / `apply_probe.py` / `speed_gate.py`，构建不受影响。
- 配套：App v3.9.2 把开机判定改成 `ranToday()`（跨天必跑）；`speed_gate.py` 历史档改按 `min` 排；
  `apply_probe.py` 加 2 天新鲜度闸门（`home_probe.json` 停更后会永久冻结 hide 状态）。
- 验证：用线上真实数据跑 `speed_gate.py`，360资源ZZ 从第 2 掉出前八，前八回到
  玉兔 → 量子 → 非凡资源2 → 百花 → 非凡资源 → 奥斯卡 → 鸡坤 → CK资源采集接口。

## 2026-12-19 直播主机池扩容（魔屏停测速）

- **背景**：魔屏侧测速 App 停用（只代表"家里这一条宽带"，换地方就失真）。
  直播线路的候选池改由仓库自己维护，不再依赖单一地点回传。
- **新增 `tsfile_hosts.txt`（1087 台）**：国内 IPTV 的 `/tsfile/live/{台号}_1.m3u8` 通道，
  同一路节目在全国多家节点都有镜像，路径相同、只是主机不同。这批主机从 300 个公开
  直播列表全量收割（原池只有 26 台，且 CCTV-6 实际只有 1 条能播的慢线 306 KB/s）。
- **新增 `tsfile_verified6.txt`（8 台）**：台号 `0006` 在部分节点其实是 CCTV-5+，
  这 8 台已抽帧核对台标为 CCTV-6。未核对过的节点仍不补 `0006`（沿用原 `AMBIGUOUS` 规则）。
- **`scan_tsfile.py` 改两级**：先对每台抽 `0001/0006` 做存活预筛，活的再全量探 17 个台号。
  1087 台全量探 17 个台号是 1.8 万个请求，预筛后实际只有 50 台进入第二轮。
  实测：主机池 1088 → 预筛 50 台有响应 → 探 809 个地址 → 存活 561 → 新增候选测速 494。
- **每台线路上限 8 → 16**：`merge_live.py` / `live_backup.py` / `apply_live_speed.py` /
  `apply_tsfile_probe.py` / `live_loop.py` 同步改，保持一致（原 2026-12-13 由 5 放大到 8）。
- **`apply_live_speed.py` 加 30 天过期闸**：魔屏停测后 `live_speed.json` 不会再更新，
  超过 30 天就整轮跳过（不按旧数据删线/排序），避免用过期的"死线"名单误杀好线。
- **本次落地效果**：`live.txt` 99,571 → 110,821 B；补线 138 条涉及 17 个频道；
  CCTV-6 从 4 条 → 12 条（新增 vip1 / 113.90.154.189 / 110.80.17.38 / 218.104.239.114 /
  59.39.89.130 / 221.7.49.226 / 180.113.167.105 / 118.193.115.2 等）。
- **排序口径不变**：源里不按云端测速重排（云端快≠家宽快），排序仍由播放端自己学。
