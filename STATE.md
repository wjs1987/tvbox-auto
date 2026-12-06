# 现状快照（STATE）

> 这个文件是**入口**：后续任何升级/改动，先看这里，不要从头翻对话。
> 每次推送成功、装机、或口径变更后刷新本文；历史叙事在 `HANDOFF.md`（追加式），口径细节在 `PROJECT_CONTEXT.md`。
> 最后更新：2026-12-06 10:55

## 一、一句话现状

仓库 `WJS1987/tvbox-auto` 每天产出一份 OK影视配置（`latest.json` + `live.txt`）。
**测速主战场已从手机 Termux 换到魔屏自研 App**（`lt.tvcast.speedtest`），手机脚本只剩历史价值。

## 二、链路

| 环节 | 谁在做 | 产物 |
|---|---|---|
| 点播测速 | 魔屏 App（读 `test_queue.json`，70 条，3 并发，约 11 分钟） | `home_speed_rank.json`、`home_results.json`（`speed/min/drop`） |
| 直播测速 | 魔屏 App（读 `live.txt`，央视+卫视，约 13 分钟） | `live_speed.json`（`kb/br/st/mn/liv/dr/ns`） |
| 排序应用 | GitHub Actions：`speed_gate.py`（点播）、`apply_live_speed.py`（直播） | `latest.json`、`live.txt`、`live_hidden.txt` |
| 客户端 | 魔屏 OK影视（FongMi 5.9.1，配置地址手填） | — |

- 魔屏调度：开机广播 → 3 分钟一次性闹钟 → 前台服务；6 小时内跑过就跳过；**没有 00:30 定时**（休眠会清待执行闹钟）。
- App 推送：`/sdcard/tvbox-speed/token.txt` 直推 GitHub；不在省电白名单的轮次写 `lowPower:true` 并**拒绝推送**。
- 仓库推送：云主机 `/home/user/.ghtok`，推法 `git push https://x-access-token:<TOK>@github.com/... HEAD:main`。

## 三、当前线上规模（2026-12-06 10:15 核对）

- `live.txt`：**691 频道 / 1060 线路 / 14 分组**
- `live_speed.json`：84 频道 / 338 记录 / 可用 238，`updated 2026-12-06T10:43`（魔屏 App v3.9，**已带 `liv`**）
  - 分档：≥400 176 · 150-400 26 · <150 36 · 余量不足 7 · 真卡顿(st>0) 2
  - 判据成果：`rec` 2 条（湖南卫视 10479s、CCTV-5 体育 23s/ENDLIST），`dead` 70 条
- `home_speed_rank.json`：46 条，`updated 2026-12-05T22:58`（魔屏 App，点播口径尚未按 min 重排过）
- `latest.json`：106 个可见站，前六 玉兔 / 360资源ZZ / 爱奇艺采集 / 量子 / 爱奇艺资源 / 百花

## 四、排序口径（记住这几条就够）

**点播**：主键 `min`（最慢分片）降序，同档（差 10% 内）用 `speed`；`min<60` 判死，`60~150` 排尾标弱；`drop<0.7`（越播越慢）降一档。
- 坑：`fresh` 只认**当天**数据。隔天兜底构建（06:38）会整体退回按 `speed` 排，360资源ZZ 会重新窜到前列。是否放宽到「≤2 天算新鲜」**未确认**。

**直播**：`kb` = 尾部 3 片里最慢那片；排序键 `(余量不足, -kb)`，余量 = `kb/br < 1.3` 降一档；
`liv=rec`（录像/回看）先不测速、永远垫底、溢出写 `live_hidden.txt`（不删除）。
- 判据：`ENDLIST` / `PLAYLIST-TYPE:VOD` / 总时长 > 600 秒 → `rec`；非 2xx、302 跳满 5 次、解析不出分片 → `dead`。
- 边界：**"结构合法但内容是广告"判不了**（湖南卫视线路2 就是这种），只能靠内容层，成本高、误判大，未做。

## 五、设备

- 魔屏：`192.168.31.87:5555`，MagicProject NEX_LITE，Android 9 / armeabi-v7a / 2GB。连它的电脑是 `MM-202509082203`（`192.168.31.184`），**不是** `吴继顺` 那台。
- 手机：`24069RA21C`（peridot，纯 arm64），TLS 序列号 `adb-d0f68686-8w0eNT._adb-tls-connect._tcp`，本次掉线；`pm list packages` 要改用 `cmd package list packages -3`。
- 已装：OK影视 5.9.1（`com.fongmi.android.tv`，versionCode 591）。

## 六、待办 / 未决

1. ~~App v3.9 未装机~~ **已完成（2026-12-06 10:43）**：判据生效，湖南卫视春晚线已垫底第 4、未删除。
   - 待装（不急）：**v3.9.1**（versionCode 31），只改一处——跑完立刻切成"分档"摘要，不用冷启动才看到。建议攒到下次实质改动一起装。
2. 湖南卫视公网无稳定源（芒果 token 403、gitv 403、aptv 404），现状是"能播但不推荐"。
3. 点播 `fresh` 是否放宽到 2 天，待用户拍板。
4. 手机端 `phone/live_test.py`、`auto_speed.sh` 的改动已无实际作用（App 接管），是否删除待定。
   - 新增线路质量（2026-12-06 10:43 那轮）：新增 101 条里仅 17 条可用，83 条被自动剔除、17 条进 `live.txt`（6 条排第 1）。
     失败线本来就不写入配置，所以"可用率 70.4%"是测速分母变大，不等于播放变差。
5. 魔屏 App 界面"直播分档统计"（≥400 / 150–400 / 卡顿）是否加，待定。

## 七、维护约定（本文件怎么用）

- **谁改**：代码/口径/排序只在本对话改；魔屏对话只负责装 App、点跑、回传现象（版本号、红条、跑到第几条），不改代码。
- **何时刷新本文件**：任一条件满足即刷新 ——（a）一次推送成功；（b）装机或版本号变化；（c）口径/判据改动；（d）连续 20 轮以上没有刷新过。
- **验证不靠设备**：装完直接拉 GitHub 上的 `live_speed.json` 看 `liv` 字段，就能判断判据是否生效。
