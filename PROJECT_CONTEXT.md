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
| 定时任务 | `.github/workflows/update.yml` | 主触发为手机 00:30 测速后 push（Android JobScheduler 定时自检，见文末「手机端定时触发机制」）；06:30 兜底，当天已成功则跳过；跑完提交并 purge jsDelivr |
| 自托管 jar | `libs/*.png` | `spider.png`（全局 type3）、`pan_spider.png`（磁力站），jsDelivr 分发 |

## 客户端地址

```
https://gh-proxy.com/https://raw.githubusercontent.com/WJS1987/tvbox-auto/main/latest.json
```

备用：`https://cdn.jsdelivr.net/gh/WJS1987/tvbox-auto@main/latest.json`、raw 直连。

## 产物规格

- `latest.json`：约 62KB、110 站；**`lives` 只有 1 条**（`自建直播` → `live.txt` 外链）。
  - ⚠️ 此处原写"直播 4 条（1 外链 + 3 轮播 m3u）"是过期记录，2026-12-06 修正：**2026-12-04 起就只要 1 条**，虎牙/斗鱼/YY 轮播一律不加。
- `live.txt`：约 80KB，691 频道 / 1023 线路，由 GitHub m3u 合并 + 央卫补备线生成
- 冷启动：12~13 秒（瓶颈在 App 首屏）

## 不要做

- 不要把直播频道内联回 `latest.json`（会从 20KB 涨到 400KB，冷启动显著变慢）
- 不要改站点 `key` 生成规则（会让客户端收藏/进度全部失效）
- 不要把 jar 直连 GitHub raw（2.7MB 会被重置，必须走 jsDelivr `.png`）
- 不要再引入网盘、聚合汇总、非 GitHub 源地址（都已明确放弃并删除）

## 分类与儿童版口径（标准化，不做手工补丁）

**站内分类（所有站点通用）**

- 名字与顺序**一律以接口真实 `class` 为准**，不用配置自带的 categories（旧配置常缺项/错序，会导致「点开分类一条都没有」）。
- **剔除空分类（以接口实测为准）**：抓完 class 后逐类问一次 `?ac=list&t=<id>&pg=1` 的 `total`，`total==0` 才是空 tab，才剔除。不能靠结构猜：有的接口条目不带 `type_id_1`（如 360资源ZZ），父类剔不掉；也有父类其实有货（360资源ZZ 的 `t=46 爽文短剧` = 28297 条），结构法会误删。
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

**可见性与排序口径（2026-12-03 修订，取代旧的“没数据就保持可见”）**

- 唯一依据：手机家宽实测 `home_results.json`（全量）+ `home_speed_rank.json`（通过项）+ 首页体检 `home_probe.json`。
- 匹配以**接口归一**为准：忽略协议、query(?ac=list)、尾斜杠、首尾空白。同一域名的同一类 `provide/vod` 接口，**整组全部达标**才允许按“同站”套用（取组内最低速度）；整组有快有慢视为不同站，不互相套用；key/名称不做兜底，杜绝 key 重名串台。
- 判定：实测通过、稳态 ≥ `SPEED_MIN`(200KB/s，2026-12-03 由 80 上调：80 仍会卡) **且最慢分片 ≥ `MIN_SEG`(100KB/s)** → 可见并按速度从快到慢排；播放失败（`m3u8`/`noplay`/`noseg2`/`list`）或低于下限、或"稳态够但某一分片掉到 100KB/s 以下" → `hide`（可恢复）。
- 新源宽限 `NEW_SITE_GRACE_DAYS`(1 天)：从没测到的先放行一天，到期仍无数据即 `hide`。
- 历史数据有效期 `KEEP_OK_DAYS`(3 天)：通过记录过期即 `hide`，避免旧速度长期撑门面；实测文件本身不是当天时，整轮按历史口径处理、不做新判定。
- 体检闸门（dns/tls/空白）已判死的站，速度再快也不复活，两道闸门互斥。
- `csp_*`（jar/spider 功能源：网盘、直播、体育、短剧、磁力、DIY）手机脚本不可测 → 不参与速度闸门，保持可见，排在实测站之后。
- `hide` 只是客户端不露出，站点与数据都保留，实测通过会自动恢复；不删站、不加站名黑名单。
- 主版**不做内容维度过滤或降权**：成人向站点只要实测够快就按速度排（可能占据前列），这是 2026-12-03 用户明确拍板的口径，不再讨论、不再询问；内容隔离只发生在 `kids.json`。

**测速口径：稳态，不是突发（2026-12-05 修订，取代“首片前 1MB”口径）**

- 现象：点进一个站/线路，头几秒速度很高，冲一下之后掉下来，播放仍然卡。旧口径只测 `range 0-1MB`（直播是 `0-512KB`）的**首段突发**，量出来的是 CDN 预热/边缘缓存的速度，和"能不能持续喂饱播放器"无关，所以榜单排序天然乐观。
- 点播（`phone/speed_par.sh`）：取 m3u8 播放列表的**中段分片**，跳过前 20% 预热，连续拉 `SEGS`(6) 片、单片限时 `SEG_TIME`(5 秒)；`speed` = 末 3 片均值（稳态），`min` = 最慢一片，`drop` = 后半段均值/前半段均值（<1 表示越播越慢）。直链（mp4/ts）连跑两轮，第二次当稳态。
- 线路选择：`vod_play_url` 用 `$$$` 分线路、`#` 分集数，**优先选能直连播放的地址**（含 `m3u8`/`.mp4`/`.ts`/`.flv`/`.mkv`）。第一线路常是 `share` 网页（返回 HTML），直接测它必然 0KB/s，会误判 FAIL。
- 直播（`phone/live_test.py`）：从播放列表**尾部**取 3 片（直播列表短，尾片=当前正在播），用 `#EXTINF` 时长反算该流真实码率 `br`，实测吞吐 ≥ 1.3×码率才算喂得饱；`st` = stall 占比（>0.2 视为"看着会卡"），`kb` = 最低吞吐（排序用）。
- 并发：稳态测量并行降到 **3 路**（8 路同拉会互相抢带宽，测出来全都偏慢）。单站耗时从 ~12 秒涨到 ~30 秒，但远小于 `phone_vod.py` 的 3600 秒上限。
- 超时兜底：`phone_vod.py` 超时不再抛异常崩掉，改为解析 `speed_parts/chunk_*.out` 里**已测完的分片结果**照常推送，并在 JSON 里标 `partial=true`；`speed_gate.py` 见到 `partial=true` 直接**跳过当轮可见性判定**，避免"名单没测全→大批站被误判未测到"。
- 阶段失败留痕：`auto_speed.sh` 三个阶段逐一记 `rc` 与耗时（`~/speed_stage.txt`、日志里的 `STAGE_FAIL` 行），失败项写 `~/.speed_fail`；体检+点播成功才写 `~/.speed_ok`（此前只读不写，靠人工 adb 打戳）。
- 局限：测速只能筛掉"基线差"的站；当晚某个片源节点临时拥塞测不出来，那种只能靠换源/多线路兜底。

**双配置同源规则（2026-12-03，长期约束）**

- `kids.json` 是 `latest.json` 的**同规格过滤版**：除内容过滤（删成人站 / 去掉成人分类）外，排序、可见性、分类标准化、接口归一、字段结构必须完全一致，不允许各改各的。
- 生成顺序固定：`Crawl → Repair api → Normalize config → Apply probe → Speed gate → Fetch categories → Site gate → Fix categories(latest) → Make kids(读 latest 的 categories) → 校验同源`。
- `make_kids.py` 只允许对主版 `categories` 做“删分类、删站”两种操作：不重排、不补分类、不复活已剔除的空分类；主版 `hide=1` 的站不进儿童版；主版没有分类名单的站无法安全裁剪 → 整站不进儿童版。
- `kids_parity.py` 作为硬闸门挂在构建里，校验 hide、关键字段、分类子序列，不一致直接构建失败。
- 网盘放行（2026-12-05 用户拍板 B 档：全放开）：`make_kids.py` 里的 `PAN_ALLOW` 白名单让网盘/DIY 类整站进儿童版——优汐(网盘搜索)、云盘搜索、全盘综合、九七综合、盘迷4K、原盘4K、115分享、我的网盘、WebDav DIY、Alist DIY、Vod DIY。原因：这些是 type3/jar 站、没有分类可判，按"分类未知/闸门 unknown"规则会被整站剔除，而用户实测网盘资源更全、速度更快。代价已确认：网盘搜索站本身是全网搜索入口，儿童版的内容过滤对它们不生效。`配置中心`（`csp_PanConfigGuard`）不放（是设置面板不是内容源）。

**手机停摆兜底（2026-12-03）**

- 触发：`home_speed_rank.json` 的 `updated` 距今 ≥ `STALL_DAYS`(2) 天（手机坏了/换机/长期忘了测）。正常情况下这套逻辑一行不生效。
- 头部：锁定**最后一次手机实测的前 `LOCK_TOP_N`(8) 名**，置顶保留、不让位给构建机结果。依据是家宽实测最可信，采集站短期内不会集体失效。
- 长尾：按构建机实测的视频分片下载速度（`check_sources.cdn_speed_check`，已写入 `candidates.json` 的 `cdn_speed` 字段，MB/s）降序填充；`play=false` / `alive=false` 的不放进来。
- 判死：构建侧 crawl 判死的（下架/结构不符/播不了）在兜底模式下也 `hide`，避免锁死车头变死链。
- 机房测速与家宽不可比，`cdn_speed` **只用于长尾排序**，不当绝对门槛（不套 200KB/s）。
- 恢复：手机一有当天数据，立刻切回正常口径，锁定自动失效。

**同库入口合并（2026-12-03）**

- 现象：同一个资源库会以多个接口/域名出现在榜单里（`360资源ZZ` 与 `360资源站采集接口` 同为 `360zyzz.com`；`360 采集/360资源/360zy` 同为 `360zy.com` 的三种写法），内容、`vod_id`、分类完全一致，等于用多个席位占住榜前列。
- 判据只能是**内容指纹**：手机测速时 `speed_par.sh` 顺手把首页 20 个 `vod_id` 写进 `home_results.json` 的 `ids` 字段；构建侧 `dedupe_library.py` 按 Jaccard ≥ 0.85 且共同 id ≥ 8 判同库。按域名/站名会误杀（`api.ukuapi88.com` 上同时挂着 U酷影视、U酷资源、樱花资源三个不同库）。
- 处理：同库内只留“当前可见且最快”的一条，其余 `hide=1`（可恢复、不删站）；指纹缺失的站不动；每天重算，留下的那条掉线后组内次快当天自动顶上。
- 顺序：`Speed gate → Dedupe same-library → Fetch categories → Site gate → Fix categories → Build kids → Check kids parity`，儿童版因此自动跟随。
- 以后任何新规则（新增字段、改排序、改闸门）都必须同时落到两份配置，并同步更新本节。

**手机端定时触发机制（2026-12-04 定稿，取代小米「自动任务」）**

- 结论：小米「自动任务 → 打开应用」在**息屏锁屏下不可能**驱动 Termux 跑脚本。实测 20:10 触发日志：`NewAutoTask: performOperation: com.termux` → Activity `Displayed ... +371ms` → **20 毫秒内被 `STOP_ACTIVITY_ITEM` + `performDestroy` 销毁**，终端会话没建立，`~/.bashrc` 未执行（`~/.bashrc_run.log` 无对应记录）。此前"偶尔能跑"都是"人开过一次 Termux"造成的假象，不是自动任务生效。
- 现行方案：走 Android **JobScheduler**。Termux 内装 `termux-api` 包（提供 `termux-job-scheduler` 命令），配套装 **Termux:API**（GitHub 版，与 Termux 同签名）。
- 注册命令（Termux 内执行，job id 固定 1030，周期 15 分钟、重启后仍保留，**必须带 `--network none`**）：
  `termux-job-scheduler -s $HOME/job_guard.sh --job-id 1030 --period-ms 900000 --network none --persisted true`
- 为什么必须 `--network none`（2026-12-04 实测）：默认注册会带上 NET 约束，而熄屏后 Wi-Fi 会被系统掐掉几分钟，约束不满足任务就一直 `READY` 不跑（实测 22:02–22:34 全程未执行）。改成无网络约束后，等网这件事交给 `job_guard.sh` 自己轮询（每 30 秒探一次 `https://api.github.com`，最多等 10 分钟）。
- `job_guard.sh` 只做判断、不做重活：当前是否落在 **00:30–07:59** 窗口、`.speed_ok` 是否已是今天、`auto_speed.sh` 是否已在跑；三者都满足才 `nohup` 起测速并立即返回。非窗口时间毫秒级退出，不耗电。
- 三条前置条件（缺任一条，任务会被系统静默取消，日志里查不到报错）：
  1. `Termux:API` 装完必须**启动一次**，否则包保持 `stopped=true`，系统会取消它挂载的全部 Job（2026-12-04 20:47「任务凭空消失」即此因）。
  2. `com.termux.api` 要进 deviceidle 白名单：`cmd deviceidle whitelist +com.termux.api`（`com.termux` 本就在名单里）。
  3. 系统省电设置里不要对 `com.termux` / `com.termux.api` 做「限制后台」。
  4. **MIUI 省电策略里把「Termux」和「Termux:API」都设成「无限制」**，并允许自启动/后台运行。MIUI 的 `SmartPower` 一旦强停这两个 App，它挂的全部 Job 会被系统静默取消（2026-12-04 22:37 两个 job 在 15 秒内同时消失即此因），日志里查不到任何报错。
  5. 把 `com.termux.api` 的待机桶设为 ACTIVE：`am set-standby-bucket com.termux.api active`。不改这条，MIUI 会在后台把它的 Job 冻结清掉——2026-12-04 21:01 第二次「job 1030 凭空消失」（`stopped=false`、进程存活，非 force-stop）就是 MIUI 冻结所致，`dumpsys jobscheduler` 里只剩一条 `Frozen status uid: 10287 id:1030` 线索。
- 实测证据（2026-12-04）：亮屏 20:31:01 执行；**锁屏灭屏** 20:50:39 执行（当时 `mWakefulness=Dozing`）；**强制深度休眠**（`mState=IDLE`）20:51:47 登记、20:51:51 执行，延迟 4 秒。
- 心跳与自愈（2026-12-04 追加）：`job_guard.sh` 每次被拉起都往 `~/job_guard.log` 写一行 `tick H=.. M=.. ok=..`，这就是"JobScheduler 到底有没有在跑"的唯一硬证据；同时脚本每小时最多重登记一次 job 1030（用 `~/.job_reg_stamp` 限流，避免反复登记形成 20 秒一轮的死循环），MIUI 把 job 清掉后链条能自己接回来。日志超过 200KB 自动截到末 500 行。
- 长进程必须持唤醒锁（2026-12-04 实测）：锁屏后 MIUI 会把 `com.termux` 进程冻死/清掉（`ActivityManager: Killing com.termux (adj 701): clean_up_mem`），`nohup` 起的长任务在锁屏后 1 分钟内就停（干跑只写出 `beat=1` 就断）。`job_guard.sh` 在拉起前先 `termux-wake-lock`（实测能拿到 `PARTIAL_WAKE_LOCK termux:service-wakelock`，设备不进深度休眠），`auto_speed.sh` 自己收尾时 `termux-wake-unlock`。
- 执行时长：JobScheduler 只负责"点火"，测速本体是 `nohup` 起的长进程（20–30 分钟），靠 `termux-wake-lock` + 白名单存活。
- 三重保险：① JobScheduler 每 15 分钟自检（主）；② 人打开 Termux 时 `.bashrc` 在窗口内补跑（辅）；③ GitHub Actions 06:30 兜底（当天已成功则跳过）。
- 换机 / 重装 Termux 后的恢复顺序：装 Termux → `apt install termux-api` → 装并**启动一次** Termux:API → `cmd deviceidle whitelist +com.termux.api` → `am set-standby-bucket com.termux.api active` → 注册 job 1030 → 次日看 `~/job_guard.log` 有没有连续的 `tick` 行、有没有 `guard_trigger`。

### 手机测速：冻结卡死的兜底（2026-12-05）
- 实测证据：09:47 起的全量测速（未持唤醒锁的手工通道 `tvtest.sh`）在 **10:02 前后整组进程被冻结**——`ps` 里 curl 停在 `--max-time 12` 的请求上却 8 分钟不动、`chunk_*.out` 行数卡在 63/72；执行 `am start -n com.termux/.HomeActivity` 把 App 拉到前台后立刻恢复，2 分钟补完剩下 9 站。结论：**MIUI 冻结的是整个进程组，`--max-time` 也照样停摆**。
- 因此 `auto_speed.sh` 的 `termux-wake-lock` 是必需品（缺了就会这样）；手工通道 `tvtest.sh` 也必须先持锁。
- 追加看门狗（`phone_vod.py`）：开跑 10 分钟后，若连续 10 分钟没有任何新分片完成，整组 `killpg` 收尾并按 `chunk_*.out` 已落盘部分回传（`partial:true`）。这样即使再次被冻结/某站连接挂死，本轮也只是"少测几站"，不会像 12-04 那样整段点播凭空消失。
- 已有的兜底：`cmd deviceidle whitelist +com.termux / +com.termux.api`、`am set-standby-bucket com.termux.api active`、MIUI 省电「无限制」。

### 2026-12-05 追查：job 1030 为什么会消失（真因已定位）
- 症状：`cmd jobscheduler run -f com.termux.api 1030` 报 `Could not find job 1030 in package com.termux.api / user 0`，且 `dumpsys jobscheduler` 里 1030 只剩下历史记录（`onStartJob returned false`），没有注册项。此时自动链条**只剩"打开 Termux"和 crond 两条腿**。
- 真因：`termux-job-scheduler` 是 bash 脚本，内部用 `getopt ... -s bash` 解析参数。当 **PATH 里没有 `$PREFIX/bin`** 时，`getopt` 会命中 `/system/bin/getopt`（toybox 版，不支持 `-s`），直接报 `getopt: Unknown option 's'` 退出——而 `job_guard.sh` 的老写法把这段重定向进了 `/dev/null`，所以每次"重登记"都是静默失败，job 一旦被 MIUI 清掉就永远回不来（这就是 12-04 两次"凭空消失"后没有自愈的原因）。
- 修复：① `job_guard.sh` 重登记改捕获 rc 并写日志（成功 `ok`／失败 `FAIL rc= out=`），只有成功才更新时间戳；② `auto_speed.sh`、`run_daily.sh`、`.bashrc` 全部显式 `export PATH=$PREFIX/bin:/system/bin`（缺这行 `termux-wake-lock` 同样会静默失败）；③ `.bashrc` 每次开壳补登记一次 job（幂等，同 id 覆盖）；④ `run_daily.sh`、`bashrc` 纳入仓库（此前只在手机上，换机即丢）。
- 现场验证（2026-12-05 10:55）：重新注册后 `cmd jobscheduler run -f` 返回 `Running job [FORCED]`，`job_guard.log` 出现 `run_test 钩子命中`；`dumpsys power` 拿到 `PARTIAL_WAKE_LOCK 'termux:service-wakelock' ACQ (uid=10287 pkg=com.termux)`。
- 结论（息屏）：**持锁后熄屏不影响**。`termux-wake-lock` rc=0 且系统侧确认锁存在，进程不会被冻结；不持锁时实测 10~15 分钟就被整组冻结（见上一节）。

## 排序口径：及格制（2026-12-06 定稿，取代 mgn 主键版）

**为什么改**：mgn（码率余量）虽然跨站同尺度，但只测"列表第一条"那一部片，一个站里既有 4K 也有压缩老片，
单片就是单点估计，任何指标都会被这一条样本带偏；且用户点进去关心的是"绝对快不快"，不是"这一部片的余量"。

**现在怎么排**：

- **门槛（及格）**：`mgn ≥ 1.3`（这一片下载跟得上播放）且 估算码率 `min/mgn ≥ 100KB/s` 且 `drop ≥ 0.7`（没掉速）。
- **及格组内排序**：按 `min`（最差分片绝对速度）降序 —— 第一名是"既放得动、又绝对快"。
- **不及格组**：按 `mgn` 降序垫底，保证"能播"优先于"快但糊"；`mgn < 1.0` 直接隐藏（下载慢于播放，必卡）。
- `min` 仍是次键，`speed` 再次。

**配套：选片轮换（v3.9.7）**。App 不再永远取列表第一条，改为按 `站名 + 日期` 散列挑片/挑 id：
今天测这部、明天测那部，一周覆盖这个站不同片源与清晰度。零成本，把"单点估计"变成"多点覆盖"。

## 测速队列怎么分配（2026-12-06 定稿）

`registry.py --queue` 每次生成 **25 条**，三段（2026-12-06 二次下调：在册+新源共约 109 个，20 天一轮即可，不必每天跑 40 条）：

| 段 | 条数 | 选法 | 为什么要有 |
|---|---|---|---|
| 头部 `active` | 20 | 按及格制口径从快到慢 | 用户点开第一眼看到的前 20，必须每天新鲜 |
| 新源 `new` | 3 | GitHub 侧存活、还没测过的 | 不进新源，新站永远发现不了；60 个积压约 20 天清完 |
| 轮换 `rot` | 2 | 第 21 名往后按天轮换（新源不足时自动补位） | **没有这段，被 hide 的慢站永远排不进队列、永远无法恢复** |
| 复活 `revive` | 1 | 排除池里"最久没验证"（`excluded_at` 最早）、GitHub 侧仍存活的 | **没有这段，判死的站永远没机会翻身，等于永久黑名单** |

每天总量 26 条 ≈ 4 分钟。在册可测 49 + 新源待测 ~60 = 109 个源，**约 20 天跑完一遍**。

配套：`KEEP_OK_DAYS` = **25 天**。必须 ≥ 轮转周期（约 20 天），否则站还没轮到就被判过期隐藏。
分级保鲜（按 min 分档给 3/7/14 天）**暂不做**，等这一周实际表现再定。

代价：长尾约 20 天才刷新一次，个别站可能已经失效还没被发现；换来的是魔屏每次只跑 4 分钟（原 11 分钟）。

## 名单闭环：判死可复活，不设永久黑名单（2026-12-06 定稿）

用户的红线：**名单只是"当前观测"，不是永久判决**。三道闸门全部可逆：

| 闸门 | 判据 | 恢复方式 |
|---|---|---|
| `registry.excluded` | 家宽实测连续 3 次失败 | ① 每天 `revive` 档捞 1 个最久没验证的复测；② 测 ok 后 `apply_results` 自动移出排除名单 |
| `_gate_dead`（结构判死） | m3u8/接口结构不合格 | 源站修好后自然通过 |
| `_blocked_hosts`（整域拦截） | 同域累计失败 ≥2 且从未成功 | 该域任意一个源实测成功即整域解除 |
| `_home_hold`（观察区） | 失败过 1 次、从未成功 | 实测成功 fails 归零，自动回候选 |

另修两个"漏站"缺口（2026-12-06，防御性改动，当前数据未实际触发）：
1. `check_sources` 选站原来只按"片单量 + CDN 速度"排，家宽实测通过的站会被片单量大的挤到 50 名外 → 现在**实测通过优先**。
2. 配置源把某个源删了/临时挂了，实测通过的站会从配置里凭空消失 → 现在从 registry **补源**（home.ok 的站不在本次抓取结果里也补进候选）。
3. `EXCLUDED_CAP` 1000 → **2000**，且超限时**只退队不删站点记录**（删记录＝永久遗忘，与"不要黑名单"冲突）。

**核查结论（2026-12-06）**：家宽实测通过（`home.ok=True`）的 http 站 52 个，逐个按域名归并核对，
**全部已以某种接口写法在配置内，无漏站**。表面"ok 但不在配置"的条目，一是同站不同写法（`/at/xml` 与 `?ac=list`
指向同一域名），二是 `status=ok` 只代表"曾经通过"、最近一次实测已失败（在观察区，按规则本就不该入选）。

## 单一口径原则（2026-12-06 定）

同一套参数只能在**一个对话**里改，避免两个对话各改各的、互相打架。

- **以源侧对话（38456921702119938）为准**：测速队列参数（`ACTIVE/NEW/ROT/REVIVE_PER_DAY`）、
  `KEEP_OK_DAYS`、排序口径、闸门阈值，全部在本对话决定并落库。
- **魔屏对话（38457770648124418）只做**：装机、跑测速、回传结果、截图排查。**不改**上述参数。
  它上下文里的参数值可能是旧的，看到不一致以仓库 `main` 为准。

## 备录：技术方案由 AI 主动提出（2026-12-06 定稿）

用户非技术专业背景（自述"很多情况我是想不到的"）。约定：

- **不要只按字面执行**。指标怎么算、采样多长、要不要加长、阈值定多少，这类专业判断由我主动给出结论和理由。
- **给方案要带取舍信息**：现状 → 风险 → 2~3 个候选（各自的耗时/收益/风险），让用户做选择而不是做推导。
- **方案变更必须落文档**（本文或 `STATE.md`），不靠对话记忆；用户明确要求"做备录"。

本次应用实例（点播测速标准）：

| 项 | 旧 | 新（v3.9.5） | 理由 |
|---|---|---|---|
| 采样位置 | 只从 20% 往后连着 6 片 | 起始 2 + 正中 2 + 尾声 2 | 耗时不变，但能看到"越播越慢"，旧方案只覆盖开头一截 |
| 段数 | 6 片 × 5 秒 | 不变 | 单纯加段耗时翻倍、性质不变，收益低 |
| 码率余量 | 无（只有绝对下限 min≥100、speed≥200） | 新增 `mgn` = 片时长 ÷ 下载耗时 | 绝对 KB/s 判断不了"这个片的码率比你的速度还高"；直播侧早有 kb/br≥1.3，点播侧补齐 |

实测背景（2026-12-06，46 个站）：`min` 中位数 125 KB/s≈1 Mbps，≥200 只有 11 条 → 榜单"排序正确"但"绝对流畅"的站不多。

## 排序口径标准化：mgn 主键（2026-12-06 定稿，取代同日"min 主键"版）

**主键 = `mgn`（码率余量）= 分片时长 ÷ 下载该分片耗时。** 1.0 表示下载与播放打平，>1.3 有余量。
它把"速度"和"站源码率"放在同一把尺子上，跨站可比；`min`（绝对速度）降为次键，`speed` 再次。

为什么不用 min 做唯一主键：`min` 不知道码率。同一个 200KB/s，对 1Mbps 的 720p 源是 1.6 倍够用，
对 8Mbps 的 4K 源只有五分之一必卡。按 min 排会把"慢站低码率"排在"快站高码率"前面。

**画质闸**：码率（= `min ÷ mgn`）低于 100KB/s（≈0.8Mbps）的源降一档。否则会出现
"余量 2.6 但码率 0.5Mbps"的站排第一——很顺、很糊。

**判定**：`mgn<1.0` → 隐藏（下载慢于播放，必卡）；`1.0~1.3` → 降档；`drop<0.7` → 降档。
无 `mgn` 的老数据排在有余量数据之后，跑一轮自然补齐。

落地位置（改排序时必须全部一致，漏一处就会出现"同一份数据两套名次"）：

| 位置 | 用 `min` 的地方 |
|---|---|
| `speed_gate.py` | 主路径 `fast` 键 `(weak, -min, -speed)`；历史档同键；停摆兜底 `lock_min` |
| `check_sources.py` | `by_api/by_key/by_name` 取值、`_top8_api` 置顶、补源 `cand.sort` |
| `apply_live_speed.py` | 直播用 `kb`（尾部 3 片里最慢那片，语义等同 `min`），键 `(weak, -kb)` |
| 魔屏 App `Vod.write` | `okList.sort`：`drop<0.7` 降档 → `min` → `speed` |
| 魔屏 App `Tester.ranked` / `State.ranked` | 界面与本地排名的次序 |
| 魔屏 App `Github.pushRank` | 推 `home_speed_rank.json` 时必须带 `min/drop`（缺了构建侧就只能回落 `speed`） |

**兼容规则**：记录里没有 `min` 时才回落 `speed`；`min=0` 视同没有。新跑一轮即补齐。

## 测速链路分工与唯一事实源（2026-12-06 定稿）

测速口径横跨「仓库排序脚本」和「魔屏 App」两端，过去因为两边各改各的，出过一次覆盖事故
（`apply_live_speed.py` 的余量降档被另一处的提交盖掉）。现在按**职责**切，不按文件搬。

| 谁 | 负责 | 不碰 |
|---|---|---|
| 本对话（源侧） | 测什么、怎么判、怎么排：`speed_gate.py`、`apply_live_speed.py`；App 里 `LiveTest` 的抓取/判速/活性判据/输出字段；APK 编译；结果验证与分析 | 不碰设备 |
| 魔屏对话（设备侧） | 装 APK、触发一次测速、看界面状态（红条/进度/是否中断）、补省电白名单；**只回传现象** | 不改代码、不改口径、不做判断 |

- 交接格式：源侧给「装 vX.Y + 动作」→ 设备侧回「版本号 + 界面最后一行 + 有无红条 + 跑到第几条」。
- 验证闭环在源侧：装完直接拉 GitHub 上的 `live_speed.json` 看 `liv` 字段、看目标频道的线路位置，不需要设备。
- 同一文件只在一处改：`LiveTest.java` 的「怎么测/怎么判」归源侧，「界面/开机/白名单」归设备侧；`apply_*.py`、`speed_gate.py` 只归源侧。

**入口文档**：日常先看 `STATE.md`（现状快照，滚动刷新）；历史决策看本文件；改动流水看 `HANDOFF.md`（追加式）。

## 手机端测速整体退役（2026-12-06 定稿）

**决定**：只保留魔屏 App 一个测速点。理由不是"手机没用"，而是**两个测速点会给出两套数据**，
同一站点在两端的排名不一致，反而制造争议；单点数据只有一个真相。

**删掉的东西**（`git` 历史可恢复）：`phone/` 整目录（`phone_vod.py`、`live_test.py`、`speed_par.sh`、
`auto_speed.sh`、`job_guard.sh`、`site_probe.py`、`run_daily.sh`、`bashrc`），
根目录 `auto_speed.sh`、`phone_push.py`、`phone_speedtest.py`、`fetch_sites.py`。
流水线不依赖这些脚本（`update.yml` 只调 `registry.py` / `apply_probe.py` / `speed_gate.py`），删除不影响构建。

**配套改动（缺一条就会退化）**：
1. **魔屏 App「跨天必跑」**（v3.9.2）：开机判定从 `ranRecently(6h)` 改成 `ranToday()`。
   语义变成"今天没测过就跑"，等于"多久测一次 = 多久开一次机"，不再依赖 00:30 定时。
2. **点播历史档也按最差分片排**（`speed_gate.py`）：数据判"过期"时走历史档，这里原来按平均速度排，
   隔天构建会让 360资源ZZ 这种"均值虚高、最慢片很慢"的站窜到第 2；已改成同样按 `min` 排，实测回落。
3. **体检闸门**（`apply_probe.py`）：`home_probe.json` 不再更新，加「`updated` 超过 2 天就跳过」。
   不加的话旧结论每天重复应用，站点早恢复了也会被永久 hide。

**已知代价**：域名污染体检（解析到 1.1.1.1/0.0.0.0 判 `dns`）不再产出。
点播测速本身仍会判出连不上/失败，"播不了"的站照样会被 hide，只是少了"为什么播不了"的诊断。
