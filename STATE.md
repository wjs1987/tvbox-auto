# 现状快照（STATE）

> 这个文件是**入口**：后续任何升级/改动，先看这里，不要从头翻对话。
> 每次推送成功、装机、或口径变更后刷新本文；历史叙事在 `HANDOFF.md`（追加式），口径细节在 `PROJECT_CONTEXT.md`。
> 最后更新：2026-12-13 18:10（仓库侧取消排序、改 3 天探活 hide；名单全量；直播线路 5→8）
> 上一版：2026-12-10 21:10（修复榜首脏值：接口写法双向匹配 + 同族兜底禁用历史 min + min≤speed 夹紧；新增"二次确认"观察组，首次达标不当第一）
> 上一版：2026-12-06 17:55（保鲜期 25 天，以源侧为准；单一口径原则入档）（加死站复活 + 实测通过优先入选/补源；App v3.9.7 待装）（及格制 + 选片轮换；App v3.9.7 待装）（队列已上线，Actions 289 产出 41 条：active 20 / new 16 / rot 5）

## 一、一句话现状

仓库 `WJS1987/tvbox-auto` 每天产出一份 OK影视配置（`latest.json` + `live.txt`）。
**唯一测速点是魔屏自研 App**（`lt.tvcast.speedtest`）。手机端脚本已于 2026-12-06 整体删除（`git` 历史可恢复），不再有第二处测速、不会出现两套数据打架。

## 二、链路

| 环节 | 谁在做 | 产物 |
|---|---|---|
| 点播测速 | 魔屏 App（读 `test_queue.json`，**26 条**：头部 20 + 新源 3 + 轮换 2 + 复活 1，3 并发，约 3.5~4 分钟） | `home_speed_rank.json`、`home_results.json`（`speed/min/drop`） |
| 直播测速 | 魔屏 App（读 `live.txt`；**每日只测央视频道** 169 线路 ≈5 分钟；其余所有组每周一次，902 线路 ≈30-40 分钟） | `live_speed.json`（`kb/br/st/mn/liv/dr/ns`） |
| 排序应用 | GitHub Actions：`speed_gate.py`（点播）、`apply_live_speed.py`（直播） | `latest.json`、`live.txt`、`live_hidden.txt` |
| 客户端 | 魔屏 OK影视（FongMi 5.9.1，配置地址手填） | — |

- **`lives` 固定只有 1 条**（`自建直播` → `live.txt` 外链）。**不要**再加虎牙/斗鱼/YY 等轮播入口（2026-12-04 已定，本文漏记，2026-12-06 补记）。
- 魔屏调度：开机广播 → **今天还没测过就跑**（3 分钟后起前台服务）；同一自然日内多次开关机不重复。没有 00:30 定时（休眠会清待执行闹钟）。
  即"多久测一次"等于"多久开机一次"：只要当天开机看过片，当天就有新数据；长期不开机也就不需要新数据。
- App 推送：`/sdcard/tvbox-speed/token.txt` 直推 GitHub；不在省电白名单的轮次写 `lowPower:true` 并**拒绝推送**。
- 仓库推送：云主机 `/home/user/.ghtok`，推法 `git push https://x-access-token:<TOK>@github.com/... HEAD:main`。

## 三、当前线上规模（2026-12-06 12:00 核对，取自 `git show origin/main:`）

- `live.txt`：**691 频道 / 1023 线路 / 14 分组**；`live_hidden.txt` 46 条（全 `dead`，无 `rec`）
- `live_speed.json`：84 频道 / 338 记录 / 可用 238，`updated 2026-12-06T10:43`
  - 分档：≥400 176 · 150-400 26 · <150 36 · 余量不足 7 · 真卡顿(st>0) 2
  - 判据成果：`rec` 2 条（湖南卫视 10479s、CCTV-5 体育 23s/ENDLIST），`dead` 70 条
- `latest.json`：110 站 / hide 23 / 62195 B；前四 玉兔 / 量子 / 非凡资源2 / 百花（历史档已按 `min` 排）
- `kids.json`：30 站，与 `latest.json` 共同站顺序零错位
- `registry.json`：703 站，`updated 2026-12-06T03:04`；`test_queue.json` 71 条同批生成
- 客户端可达：`gh-proxy.com/.../latest.json` HTTP 200 / 62195 B

## 四、排序口径（**2026-12-13 起：GitHub 不排序，排序只在设备侧**）

> **重大变更（2026-12-13，用户拍板）**：仓库侧取消一切排序，`latest.json` / `kids.json` 只出**全量名单**，
> 顺序固定不随机（旧站保位、新站追加）。排序改由魔屏 App 生成 `local.json` 时按**本机实测成绩**重排。
> 原因：在这边宽带测出来的快，换到别人家（或用别的 WiFi）完全没意义；仓库排的序只是"构建机视角"。
> 下面 2026-12-06 那套速度口径**只在设备侧继续生效**（App 的 `LocalCfg.scoreOf`），仓库脚本不再执行。

仓库侧现在的规则（`speed_gate.py` 已重写）：
- **不排序**：读 `speed_state.json` 的 `order`，旧站保持上一轮位置，新站（含新抓到的）按相对顺序追加到尾部。
- **hide 判据 = 连续 3 次探活失败**（`FAIL_DAYS=3`）：探活来自本轮 `candidates.json` 的 `alive`/`play`，
  `alive is False`（连不上/接口结构不合法）或 `play is False`（能连但播不出）算当天失败；
  成功一次即清零；同一天多次构建只计一次；当天没爬到该站则不计数也不清零。
  连续 3 次才 `hide:1`，有通过证据（当天探活 ok）自动恢复。`csp_*`/type 3 不参与判定。
- **全量入选**（`check_sources.py`）：采集站（type 0/1）不再按 `--top` 截断，体检过就进名单；
  只保留三道硬过滤——结构体检判死（`site_gate`）、家宽实测不可用（`registry` 排除/观察区）、站名重复。
  type 3 引擎源（依赖 jar）保留 `TYPE3_CAP=60` 个名额，否则会塞进几百个点开空白的入口。
- **同接口去重**：同一 canon 接口被不同写法抓进来两次时（https/http、尾斜杠、`?ac=list`），
  排序后只留第一个可见，其余 `hide:1`（可恢复、不删）；每轮重算，保留者消失第二个自动顶上。
  不算进 `state.hidden`（那份只记探活判隐的，用于下一轮恢复）。
- **GitHub 源淘汰也改按天**：`github_health.json` 新增 `fd`（连续失败天数），`discover_github.py` 只认 `fd>=3`，
  原"连续 3 次"会被同一天重跑两次凑够，单日抖动就误删好源。

设备侧（魔屏 App，v3.9.13 起）：
- 排序主键仍是 `mgn`（码率余量）→ `min` → `speed`，及格组按最慢片绝对速度降序（2026-12-06 口径不变）。
- **新增播放探针参与**：`probe_sessions.json` 里每次真实播放（≥30 秒）按播放域名（host）加权聚合，
  写回成绩库的 `pb`（加权平均 KB/s）、`pq`（卡顿率 %）、`pn`（会话数）。
  主动测速及格但探针显示卡顿率 ≥15%（`PROBE_BAD_STALL`）的站，降到 1.2 档——这是"测出来快、点进去卡"的正解。
  只有探针、没主动测速的站**无法归属**（没有 `h` 字段），暂不参与。

<details><summary>历史口径（2026-12-06，仅设备侧沿用）</summary>

点播：主键 **`mgn`（码率余量 = 片时长 ÷ 下载耗时）**，降序；次键 `min`，再次 `speed`。
- 为什么不是 `min`：`min` 是绝对速度，不知道站源码率。4K 源 200KB/s 必卡、720p 源 200KB/s 就够，
  按 `min` 排会把"慢站低码率"排在"快站高码率"前面。
- **画质下限**：码率（= `min ÷ mgn` 反推）< `MIN_BR`(100KB/s ≈0.8Mbps) 的站同档降级 ——
  余量再高也只说明"跑得动"，不说明"看得清"。
- 阈值：`mgn<1.0` 隐藏（下载慢于播放，必卡）；`1.0~1.3` 降档；`drop<0.7` 降档。
，同档（差 10% 内）用 `speed`；`min<60` 判死，`60~150` 排尾标弱；`drop<0.7`（越播越慢）降一档。
- **历史档也按 `min` 排**（2026-12-06 补）：隔天构建时数据判"过期"会走历史档，以前这里按 `speed` 排，导致 360资源ZZ 早上一度窜到第 2；现在历史档同样用 `min`，实测已回落到第 14。
- **停摆兜底也按 `min`**（2026-12-06）：数据超 2 天未更新时的"锁前 8 名"同样用 `min` 排序，不再按均值。
- **匹配 bug（2026-12-06 修）**：配置 api 被 `fix_xml` 改写成 `/at/xml/`，实测记录还是原写法，
  只做一级 `canon` 匹配会让这些站永远对不上实测（玉兔 `apiyutu` 长期走兜底就是这个原因）。已加 `strip_at` 二级匹配。
- **取消"今日档/历史档"分级**（2026-12-06）：所有通过测速的站同一档内按 `(掉速档, -min, -speed)` 混排，
  不再"今天测过的自动排历史站前面"。此前玉兔资源（min 162）因独占"今日实测档"长期压着量子（min 971）排第 1。
- **构建侧补源也按 `min`**（2026-12-06）：`check_sources.py` 选"家宽实测快源"、置顶前 8 的判据都改成 `min`。
- **App 侧也按 `min`**（v3.9.4）：`Vod.write` 排序、`Tester.ranked`、`State.ranked` 三处全部改 `min` 主键；`Github.pushRank` 补写 `min/drop` 字段（此前推送的 rank 只有 `speed`，导致构建侧拿不到 min，是"历史档缺 min"的根源）。
- 唯一回落：记录里**没有** `min` 时才回退到 `speed`（老数据兼容，跑一轮就补齐）。

**直播**：`kb` = 尾部 3 片里速率最低的那片（语义等同 `min`）；排序键 `(余量不足, -kb)`，余量 = `kb/br < 1.3` 降一档；
`liv=rec`（录像/回看）先不测速、永远垫底、溢出写 `live_hidden.txt`（不删除）。
- 判据：`ENDLIST` / `PLAYLIST-TYPE:VOD` / 总时长 > 600 秒 → `rec`；非 2xx、302 跳满 5 次、解析不出分片 → `dead`。
- 边界：**"结构合法但内容是广告"判不了**（湖南卫视线路2 就是这种），只能靠内容层，成本高、误判大，未做。

</details>

**直播线路数（2026-12-13）**：每台上限由 5 条放大到 **8 条**（`merge_live.py` 4→8、`live_backup.py` 5→8、
`apply_live_speed.py` 5→8）。顺序不变：`(余量不足, -kb)`，实测可用的快线在前、未测备线居中、录像线垫底；
GitHub 后续抓到的新线路会自动并进同名频道，最多到 8 条。直播测速范围仍是"央视每天 + 其余每周一次"。

## 五、设备

- 魔屏：`192.168.31.87:5555`，MagicProject NEX_LITE，Android 9 / armeabi-v7a / 2GB。连它的电脑是 `MM-202509082203`（`192.168.31.184`），**不是** `吴继顺` 那台。
- 手机：`24069RA21C`（peridot，纯 arm64），TLS 序列号 `adb-d0f68686-8w0eNT._adb-tls-connect._tcp`，本次掉线；`pm list packages` 要改用 `cmd package list packages -3`。
- 已装：OK影视 5.9.1（`com.fongmi.android.tv`，versionCode 591）。

## 六、待办 / 未决

1. ~~App v3.9 未装机~~ **已完成（2026-12-06 10:43）**：判据生效，湖南卫视春晚线已垫底第 4、未删除。
   - **待装 v3.9.3**（versionCode 33）：①跑完立刻切"分档"摘要；②开机判定从「6 小时内」改成「今天没测过」；
     ③`.mp4` 直链直接判 `rec`（广东卫视第一条挂的是 2023 春晚 mp4，曾以 8714 KB/s 排第 1）。
2. 湖南卫视公网无稳定源（芒果 token 403、gitv 403、aptv 404），现状是"能播但不推荐"。
3. 点播 `fresh` 是否放宽到 2 天，待用户拍板。
4. **测速队列改"头部 + 轮换"（2026-12-06）**：原先是"最慢的 50 全测"（每天 70 条、11 分钟）。
   现在只测头部 20（按及格制口径从快到慢选）+ 新源 3 + 轮换 2 = **25 条**（新源不足时名额自动让给轮换）。
   - 轮换 5 条是必须的补丁：只测头部的话，被 hide 的慢站永远排不进队列、永远拿不到新数据，"hide 可恢复"就是空话。
   - `KEEP_OK_DAYS` = **25 天**（以源侧为准）：全量轮转约 20 天，有效期必须 ≥ 轮转周期，否则大批站还没轮到就过期隐藏。
   - 代价：长尾不再每天刷新，可见站会比现在少一些（但都是有数据的）。
5. ~~手机端脚本~~ **已删（2026-12-06）**：`phone/` 整目录 + 根目录 `auto_speed.sh`、`phone_push.py`、`phone_speedtest.py`、`fetch_sites.py`。恢复用 `git checkout <commit> -- phone/`。
   - 新增线路质量（2026-12-06 10:43 那轮）：新增 101 条里仅 17 条可用，83 条被自动剔除、17 条进 `live.txt`（6 条排第 1）。
     失败线本来就不写入配置，所以"可用率 70.4%"是测速分母变大，不等于播放变差。
5. ~~`lives` 是否恢复轮播~~ **已定（2026-12-04，2026-12-06 补记）**：只留 `自建直播` 1 条，虎牙/斗鱼/YY 三个轮播**不要**。README 有、本文件漏记，导致核查时误当成缺失。
6. **域名体检闸门已停用**：`home_probe.json` 不再有人产出，`apply_probe.py` 加了「超过 2 天就跳过」的闸门（否则旧结论会把站永久冻结在 hide）。代价是"DNS 被污染"这类诊断不再生效，点播测速的失败判定仍照常兜底。
7. 魔屏 App 界面"直播分档统计"：**v3.9 已加**（跑完那行直接显示三档，不用点进去）。
8. 停摆兜底（`speed_gate.py` `STALL_DAYS=2`）：数据超 2 天未更新时锁定前 8 名，**仍按 `speed` 均值排**，与"历史档按 `min`"口径不一致，停摆超 2 天时 360资源ZZ 这类站会回升——是否统一待定。

## 七、维护约定（本文件怎么用）

- **谁改**：代码/口径/排序只在本对话改；魔屏对话只负责装 App、点跑、回传现象（版本号、红条、跑到第几条），不改代码。
- **何时刷新本文件**：任一条件满足即刷新 ——（a）一次推送成功；（b）装机或版本号变化；（c）口径/判据改动；（d）连续 20 轮以上没有刷新过。
- **验证不靠设备**：装完直接拉 GitHub 上的 `live_speed.json` 看 `liv` 字段，就能判断判据是否生效。
- **用户非技术专业（2026-12-06 备录）**：不要只做"用户说什么就改什么"。遇到口径、指标、采样方式这类专业判断，
   由我先给出「现状 → 风险 → 候选方案（含耗时/收益）」再让用户取舍；用户想不到的角度由我补。
   每次方案变动写进本文或 `PROJECT_CONTEXT.md`，不靠对话记忆。

---

## 直播测速范围调整（2026-12-12）

用户日常只看中央台，要求把每日直播测速收窄，减少每天的耗时。

- **每日**：`央视频道` 一组，47 频道 / 169 线路，约 5 分钟。
- **每周**：除央视以外的所有组（卫视 170、地方台 491、影视轮播、港澳台、体育、纪录、音乐、电影、数字、国际、其他），共 902 线路，约 30-40 分钟，断点续跑兜底。
- 周测判据：`/sdcard/tvbox-speed/weekly.txt` 记录上次周测日期，距上次 ≥6 天且当天第一次开机时跑；跑完即写日期，失败也写（避免天天重试）。
- 组列表不写死白名单：**"不是央视频道就是周测"**，`live.txt` 以后新增组（如新开一个"戏曲频道"）会自动纳入周测，不会漏掉永远不测。
- `live_speed.json` 的旧组数据由 `mergeOld` 保留 10 天，所以"每周一次"不会出现数据断档，`apply_live_speed.py` 在没测的那几天照常按旧成绩排。
- App 版本 3.9.7 → 3.9.8。

---

## 测速与排序本地化（方案 B，2026-12-13）

用户提出"测速太被动"，希望 GitHub 只出名单、本机测速本机排序。已确认 FongMi 配置地址支持本地路径，据此落地。

**分工**
- GitHub Actions：只负责采集源、出 `latest.json` / `kids.json` / `live.txt`，**不再承担排序职责**（线上排序逻辑保留不动，作为兜底和对照）。
- 魔屏本机：测速 → 写本机成绩库 → 重签名单 → OK影视 读本机文件。

**App 侧（3.9.8 → 3.9.9）**
- 新增 `LocalCfg.java`：拉 `latest.json` / `kids.json` / `live.txt`，用本机成绩库 `local_scores.json` 重排 `sites`，写 `/sdcard/tvbox-speed/local.json`、`local_kids.json`、`live_local.txt`（成功率低时退回 GitHub 原地址）。
- 成绩库 `local_scores.json` **累积**：每天测到的站更新覆盖，没测到的保留旧成绩，超过 30 天自动失效（降级为"无成绩"排最后，不删除站点）。
- 排序口径与线上 `speed_gate.py` 一致：及格（`mgn≥1.3` 且 `min≥100` 且 `drop≥0.7`）组按 `min` 降序，不及格组按 `mgn` 降序，无成绩保持原顺序垫底。
- 接口键归一 `key()`：去协议 / 查询串 / 尾斜杠 / `/at/…` 后缀，`.../vod`、`.../vod/at/xml`、`.../vod/at/?ac=list` 视为同一站。实测线上 `speed_state.ok` 37/37、`home_speed_rank` 15/15 全部命中。
- 本地配置里 `lives` 改写为 `file:///sdcard/tvbox-speed/live_local.txt`，直播不再依赖 GitHub 直连。
- 主界面新增「生成本地配置」按钮：不测速，只按已有成绩重签名单，便于单独验证。
- `Vod` 增加 `lastItems`，测速结束把结果交给 `LocalCfg.mergeScores`。

**OK影视 侧**
- 配置地址填 `file:///sdcard/tvbox-speed/local.json`（少儿用 `local_kids.json`）。
- 首次装上是"没有本机成绩"的状态，此时顺序 = GitHub 原顺序；随着每天测速，成绩库逐渐覆盖，排序才逐步转为本机实测。
- 覆盖速度：每天 26 个站，109 站约 4-5 天全量覆盖一轮，此后按成绩保鲜滚动。

**已知取舍**
- 魔屏与小米电视各自一套本机成绩，互不相通（多设备一致性问题保留待议）。
- 不及格组在"全部不及格"时仍会出现"第一名也偏卡"，这是及格制规则的结果，与线上一致；是否给不及格组加一条"最慢片底线"待定。

---

## 播放探针：不改 App，靠 OK影视 自己的接口观察真实播放（2026-12-13）

用户放弃改 APK（FongMi 半开源，mpv 播放库不公开，5.1.5 与 5.9.3 都编不出完整包），改为在魔屏 App 上做"旁观者"。

**依据（两版本接口一致，已逐项对比）**
- OK影视 加载配置时起一个局域网 HTTP 服务（`VodConfig`/`LiveConfig` → `Server.get().start()`，`HomeActivity.onDestroy` → `stop()`），端口 9978–9998 顺序试。
- `/media` 返回 `{url,state,speed,title,artist,artwork,duration,position}`。
- 5.1.5（本地 `v515` 分支 `Media.java` 逐项 `addProperty`）与 5.9.3（`snapshot` + `meta` 写法）**字段完全相同**，探针一套解析通吃。
- 实测：`state` 为 `PlaybackStateCompat` 常量（3 播放、6 缓冲、2 暂停），`duration/position` 单位毫秒，未就绪时可能出现 `Long.MIN_VALUE`。

**App 侧（3.9.9 → 3.9.10，`ProbeService.java`）**
- 独立前台服务，开机与启动 App 都自动拉起，无需手动开。
- 每 1.5 秒读一次 `/media`：取正在播放的 url（据此判站/线路）、state、position、duration；找不到服务时降频到 6 秒一次扫端口，避免空转。
- 速率：优先 `TrafficStats.getUidRxBytes(OK影视 uid)`，不可用时退回 `getTotalRxBytes()` 做差（看片时设备基本只有播放器在跑），再退回 `NetworkStatsManager`。样本里带 `rxSrc` 标明来源。
- 卡顿：`state==6` 记卡；播放中 position 连续 3 秒不动也记卡。
- 会话：同一来源连续播放算一次，暂停不断会话，停播 12 秒结束；落 `probe_sessions.json`（host/片名/时长/接收字节/平均 KB/s/卡次/卡顿占比）。
- 逐帧样本落 `probe.jsonl`（8MB 滚动覆盖）。
- 需要 `PACKAGE_USAGE_STATS`（已用 `appops set ... allow` 授权；换机需重新授权一次）。

**实测结果（2026-12-13 首日）**
- 点播《双城记 2026》→ `sd8.taopianplay1.com`，播放 51.8 秒，接收 9.89 MB，平均 186.5 KB/s，卡 1 次（占 5.9%），与 1080p 码率体感吻合。
- 直播 CCTV-1 → `38.75.136.137`，卡顿占比 42.9% 后报 Network Connection Failed，探针如实记录了这次失败。

**待办**
- host 是 CDN 域名（如 `sd8.taopianplay1.com`），与站点 api 域名不同，需要一张 host→站点映射表才能把成绩写回 `local.json` 排序。可行做法：主动测速时顺便记录"站点 → 播放直链 host"。
- 探针成绩如何参与排序（权重、是否与主动测速混合、累计几次生效）待数据积累后定。

---

## 本地配置在 OK影视 里怎么加载（2026-12-13 实测通过）

**手动加载路径（魔屏，OK影视 5.9.1 魔改版）**
1. 设置 → 点「点播」那一行（不要按菜单键，直接点行）弹出对话框：输入框 + 「远程输入 / 选择 / 确定 / 取消」。
2. 点「选择」→ 进内置文件浏览器（从 `/sdcard` 根开始，**目录排在最前、文件在后面**，按名字排序，区分大小写忽略）。
3. 向下滚到 `tvbox-speed` 目录（在 `TV`、`TVBox` 之后）→ 遥控器确定键进入 → 选 `local.json`（儿童版选 `local_kids.json`）。
4. 选中后界面显示 `file://tvbox-speed/local.json`（路径被自动缩成相对 sdcard 根），**点播和直播两栏会同时被改成这个文件**，无需再点「确定」即已保存并重载。

**踩过的坑：`lives` 必须是数组**
- 症状：配置指向 local.json 后，点播按钮点了没反应、「最近观看/更新推荐」空白；logcat 出现
  `ClassCastException: com.google.gson.JsonPrimitive cannot be cast to com.google.gson.JsonArray`
  at `com.github.catvod.utils.Json.safeListElement`。
- 根因：3.9.10 及以前，`LocalCfg.build()` 把直播源写成字符串 `root.put("lives", "file:///sdcard/tvbox-speed/live_local.txt")`。
  FongMi 用 `Json.safeListElement(object, "lives")` 解析 lives/sites/parses 三个字段，非数组一律抛异常，整份配置解析中断。
- 修复（3.9.11）：lives 写成数组，继承 latest.json 第一条直播源的 name/ua/timeout，只把 url 换成本地文件：
  ```json
  "lives":[{"name":"自建直播","url":"file:///sdcard/tvbox-speed/live_local.txt","ua":"okHttp/Mod-1.5.0.0","timeout":10}]
  ```
- 修复后实测：点播 106 站分类正常、封面能出；直播频道表正常出现（`001 CCTV-1 综合`），
  但 CCTV-1 各线路仍连不上（与探针 12-13 记录的 42.9% 卡顿后 Network Connection Failed 一致，属源本身问题，与配置无关）。

**检查清单（以后怀疑配置问题时按这个顺序看）**
- `adb shell ls -l /sdcard/tvbox-speed/local.json` 看生成时间对不对；
- 顶层键 `spider/sites/lives/parses/flags/ads` 的类型：sites/lives/parses 必须是数组；
- `adb logcat -d --pid=$(pidof com.fongmi.android.tv) | grep ClassCast` 有无报错。

## 2026-12-13 type3 终检闸门（爬虫加载失败收尾）

**怎么发现的**：拿 OK影视 515 版自带的局域网「爬蟲測試」页（`http://<设备IP>:9978/spider.html`）当验证通道，
逐站 POST `/spider-api/load`（body `api/jar/ext/timeout`，timeout 只能 1–300 秒），再 `GET /spider-api`
轮询到非 loading。设备实测抓出两类漏网：

1. `csp_4KZhinan`（指南 4K）→ `java.lang.IllegalArgumentException: Invalid Java crawler class`。
   dex 里确实有这个类名，但 catvod 反射加载按 Java 类名规则校验，**首字符是数字直接非法**。
2. 6 个站（玩偶 4K① / 测 玩我 哥哥 / 七新 2K / 短剧 视频 / 农民 直连 / 公众号：聚玩盒）的包
   `https://fs-im-kefu.7moor-fs1.com/.../fan.txt` 稳定 **HTTP 403**，build 的"保守保留"分支把它留在配置里，
   设备侧加载必失败。

**为什么前面两轮没抓到**：`build_latest` 里做了类名校验，但后面还有「保底合并 → 线上现有站点原样留下」，
上一轮 latest.json 里的坏站被无条件收回，绕过了校验。

**改法**（`check_sources.py` 写盘前新增 type3 终检闸门）：
- 类名必须匹配 `^[A-Za-z_$][A-Za-z0-9_$]*$`；
- 本轮已解析出类名的包，必须含该类；
- 本轮没解析到的包，现场复核一次：只有 **403/404** 判不可用，超时/抖动按"判断不了"保留，避免误杀；
- 包用不了但**别的可用包里有同类**时先换包救活（`_swap`），实在没有才剔除；
- 剔除名单追加进 `jar_unavailable.txt`（可恢复，不删站）。

**预演结果**（对 run 49101422387 的 latest.json）：122 个 type3 → 剔除 7 个（指南 4K + 6 个 403 站），保留 115 个。

## 2026-12-13 央视 1–17 全线换源（tsfile 国内 IPTV）

**症状**：用户报 CCTV-1 放不了。实测不是单台：央视频道组 17 个台里 **只有 CCTV-13 有一条活线**，
`38.75.136.137:98`、`204.12.221.218:8181`、`63.141.230.178:82`、`74.91.26.218:82` 这几个长期依赖的
境外/公益源集体失效（503 / 302 / 超时），iptv-org、zbefine、aptv 等公开列表里的同批地址也全死。

**换源思路**：国内 IPTV 的 `tsfile/live/{4位编号}_1.m3u8` 通道仍然是活的，且 **编号=频道号**
（0001=CCTV1 … 0017=CCTV17，已用 ffmpeg 抓帧核对台标：CCTV-1/2/5/6 全部对上）。
`?key=txiptv&playlive=0|1&authid=0` 是访问参数，不同服务器略有差异。

**做法**：对 live.txt 里出现过的 22 台 tsfile 服务器 × 0001–0017 全量探测（编号存在即返回 #EXTM3U），
再对每条线路下首个分片测速，每台取最快 3 条写回同名频道行；原死链移入 `live_hidden.txt`（可恢复，不删站）。
结果 17 个台全部有 ≥2 条活线，最快 600–1700 KB/s，1080p 余量充足。

**为什么以后会自愈**：`merge_live.py` 会每小时把外部列表里抓到的同名频道线路重新追加到末尾（最多 8 条），
`apply_live_speed.py` 再按设备回传的 `live_speed.json` 把实测失败的线路剔除。所以死链即使回来也只排在尾位，
设备测一轮就被清掉，主线路顺序不会被打乱。

## 2026-12-13 直播线路「尾环」：末条 = 首条

**用户问题**：上次停在最后一条线路，今天这条挂了，画面就死在那儿，不会回到第一条。

**源码依据**（FongMi/TV，分支 `fongmi`，`playback/live/LivePlaybackController.java`）：

```java
private void fallbackAfterError() {
    Channel channel = state.getChannel();
    if (!LiveSetting.isChange() || channel == null || channel.isLast()) return;
    nextLine(true);
}
```

出错自动切下一条，但**当前是最后一条时直接 return**，不绕回。手动切线路 `Channel.switchLine()` 是取模循环的，所以只有"自动"这条路径缺了回卷。
另外 `Live.setKeep()` 把「组 + 频道名 + 当前线路地址」写进 Home.keep，下次打开按地址找回（`LiveConfig.findKeepPosition` → `Channel.setIndex(String)`），所以会记住上次那条。

**配置层解法**（`live_loop.py`，放在 `apply_live_speed.py` 之后）：
每个多线路频道的列表末尾追加一份第 1 条线路的地址。于是
- 切到末条 = 播首条，通常就是最稳那条；
- 收藏按地址找回，末条地址与首条相同 → 落到第 1 条；
- 地址若被我们从列表剔除，`setIndex` 找不到 → 自动回落 index 0。
幂等：先按地址去重（保留首次出现位置），再追加到末尾；线路数 <2 或已满 8 条的频道不动。

**每日直播源的来源**（回答"GitHub 每天会不会重爬"）：
1. `discover_github.py` 按关键词（含 `tvbox live`）搜仓库，把配置里的 `lives` 记进 `github_merged.json/live_refs`（上限 200）；
2. `merge_live.py` 把这些 m3u 拉下来解析，同名频道按台名合并，最多 8 条；
3. `live_backup.py` 再从 iptv-api / fanmingming / aptv 三个公开列表补 1–3 条备线；
4. `apply_live_speed.py` 按设备回传实测排序、剔死线。
**但这四步都不会去扫国内 IPTV 的 tsfile 编号通道** —— 2026-12-13 换的那批央视源是手工全量探测写进去的，
靠 live.txt 本身留存。要不要加每日自动探测，待定。

## 2026-12-13 央视线路每日自动换血（scan_tsfile + apply_tsfile_probe）

**背景**：国内 IPTV 的 `/tsfile/live/{编号}_1.m3u8` 通道里 **0001–0017 = 央视 1–17 台**（多台服务器抓帧核对过台标），
但这批地址不在任何公开直播列表里，`discover_github` / `merge_live` / `live_backup` 都抓不到，
之前只能手工全量扫一次写进 live.txt，断了不会自愈。

**新增两步（都在主构建里）**：
1. `scan_tsfile.py`（放在 `merge_live` 之后）：从 live.txt 反推「服务器 → 访问参数」「服务器+编号 → 台名」，
   对每台服务器探 0001–0017（返回 `#EXTM3U` 且含 `.ts` 即活），对「当前列表里还没有」的活线再下首个分片估速度，
   结果写 `tsfile_probe.json`（服务器数 / 试了多少 / 活了多少 / 每台可用线路 + kb）。
2. `apply_tsfile_probe.py`（放在 `apply_live_speed` 之后、`live_loop` 之前）：把活线补进同名频道行，
   去重、单台上限 8 条、快的优先；台名做归一化（`CCTV8` 并入 `CCTV-8 …`）。没有 json 就跳过。

**为什么 0006 特殊**：个别服务器把 0006 配成 CCTV-5+，所以只在该服务器已有 0006 历史记录时才认它，
没记录就不补，避免把体育赛事频道补进电影频道。

**实测可行性**（关键）：GitHub Actions runner 出口**能访问**这批国内 IPTV 地址，
一次跑 372 个地址存活 120（云主机 110），耗时约 1 分 40 秒 —— 所以不需要依赖云主机定时任务。

## 2026-12-16 「搜索时反复加载配置」= App 被坏站炸掉重启（spider_failed 闸门）

**现象**：手机/电视用线上配置（`gh-proxy.com/.../latest.json`）搜索时，跳到别的站后画面一闪回到启动，配置重新加载一遍。

**真相**：不是配置在重新拉，是 App **进程被杀**后系统拉起。
- dropbox 里 11 次 `data_app_native_crash`，abort 信息完全一致：`JNI DETECTED ERROR IN APPLICATION: obj == null in call to CallObjectMethod from DexNative.getSpider`。
- 堆栈：`com.fongmi.android.tv.bean.Site.spider` → `MyDriveGuard.<init>` → `BaseSpiderGuard.<init>` → `Init.getSpider` → `DexNative.getSpider` 返回 null → JNI abort（SIGABRT）。
- 时间点与用户搜索完全重合：12-14 07:46/07:47/07:48/07:48/07:49、09:08/09:11，12-15 23:09，12-16 13:24/13:28/13:36。
- 搜索时 App 会**并行实例化所有 jar 站**，撞到一个坏站就整机崩；所以表现为"搜一下就重新加载配置"。

**元凶**：`csp_MyDriveGuard`「我的云盘 我配置」，jar=`https://szyyds.cn/tv/x.jpg`，ext=`{"Cloud-drive": "tvfan/Cloud-drive.txt"}`（别人的网盘配置模板，不是这个包里的爬虫类）。

**为什么静态查不出来**：`csp_*Guard` 的真实实现在 jar 的 `assets/*.guard` 里加密（该包 858KB 的 `ftyshinidie.guard` 无明文类名），PC 侧 dex 只看得到 Guard 外壳，`dex_spider_classes` 的"包里有没有这个类"必然放行。**只能设备实测。**

**机制（新增）**：
- `spider_failed.json`：设备实测加载失败的 type3 站名单，**按 api 类名匹配**（key 每轮爬取会变），附崩溃证据。
- `apply_spider_failed.py`：命中即 `hide=1` + `searchable=0`，**不删除**（项目规则②）；修好后从 items 删掉该条，下一轮自动恢复。
- 流水线位置：`Normalize config` 之后、`Build kids.json` 之前 → 儿童版同源继承隐藏态。
- `validate_config.py` 新增硬拦：名单里的 api 若以可搜索状态出现，整轮构建失败、不提交——防止顺序错乱把坏站又发到电视/魔屏。

**教训**：type3 闸门只能判"类名对不对、包下不下得来"，判不了"包里的加密实现能不能真的构造出来"。这类失败在 OK影视 里是进程级崩溃，不是异常，所以必须当作**发布阻断项**处理，而不是"点开才发现加载失败"。

### 2026-12-16 追加：把「拉黑」改成标准规则（不再需要一个个人肉发现）

**根因其实在我们自己的构建逻辑**：`csp_MyDriveGuard` 这个站在来源配置里**没有站点级 jar**（饭太硬 / ReneT3 单仓聚合，靠的是各仓自己的全局 spider）。旧逻辑 `pick_jar` 会"找一个 dex 里含同名的类"来配对，于是它被配到了 `https://szyyds.cn/tv/x.jpg` —— 这个包的 dex 里有 `MyDriveGuard` 外壳，但**加密实现里没有 MyDrive**，一构造就 JNI abort。

**所以定成两条标准规则（不是黑名单）**：

1. **type3 站只认来源自己的包**。站点 jar → 该来源配置的全局 `spider`；来源没带包 = App 内置爬虫，按原样保留。
   - 自己的包里没有这个类 → 说明这个来源没提供可用引擎，**宁可不要这个站，也不借别的包顶替**。
   - 自己的包本轮没下下来（超时/抖动）→ 判断不了，保守保留原样。
   - 落点：`check_sources.py` 的 `pick_jar()`（None=丢弃、""=不需要包）、写盘前的 type3 校验段、写盘前的终检闸门（去掉了 `_alt` 跨包救活分支）。
2. **失败指纹 = 类名 + 包**，不是站名。`spider_failed.json` / `apply_spider_failed.py` / `validate_config.py` 三处统一按 (api, jar) 匹配。
   - 站点换到正确的包后**自动放行**，不会变成永久拉黑；同一个类换到别的包还能再用。
   - 兜底名单只处理"加密实现里到底有没有这个爬虫"这种 PC 侧查不出来的情况。

**代价与观察点**：借包救活这条路封掉后，一部分"来源本身没给引擎"的 type3 站会消失（宁可少站也不炸机）。这些站会打印成 `来源包内无此类(不借包)` 并落进 `jar_unavailable.txt`；如果发现掉站太多，临时开关是 workflow 里的 `KEEP_T3_ALL=1`（会把它们放回来，但也就把崩溃风险放回来了）。

**为什么不在 GitHub 上验证运行时**：静态能查的（类名合法、包能下、dex 里有该类、ext 是合法 JSON、包与来源同源）已经全查了；运行时构造必须真的跑在 ART 上，而真实实现加密在 `assets/*.guard`，PC/CI 解不开。要覆盖"点开某一站也崩"的残余面，只能靠 Android 模拟器（Actions 的 Linux runner 有 KVM，但要 x86 版 APK、每天多花约 10 分钟，工程量大且易碎）或设备侧巡检（魔屏/手机夜间逐个 csp 站试开，结果回传 `spider_ok.json`）。目前选择的是：标准化规则 + 失败指纹兜底，不引入模拟器。
