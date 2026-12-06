#!/data/data/com.termux/files/usr/bin/bash
# 家宽每日实测（名单全部来自 GitHub，手机不保存任何站点名单）
# 流程: 拉 GitHub 当天 test_queue.json -> 测点播 -> 拉 live.txt -> 测央视/卫视线路 -> 回传结果
# cron 下 HOME 可能不是 Termux 家目录，token（~/.gh_token）就会找不到：显式固定
#
# 2026-12-05 修订：三个阶段逐一判退出码，失败就留 STAGE_FAIL 标记。
# 之前是"顺跑不判返回码"，点播阶段超时崩掉也照样往下跑直播，结果只是"点播凭空消失、
# 日志里看不出异常"。现在谁失败、rc 多少、耗时多久，一行一行都在日志和标记文件里。
export HOME=/data/data/com.termux/files/home
export PREFIX=/data/data/com.termux/files/usr
# PATH 必须显式设：从 crond/job 拉起时继承的 PATH 可能只有 /system/bin，
# 那样 termux-wake-lock 会 "inaccessible or not found" 静默失败 → 无锁 → 熄屏后被冻结
export PATH=$PREFIX/bin:/system/bin
export LD_LIBRARY_PATH=$PREFIX/lib
cd $HOME
termux-wake-lock 2>/dev/null
LOG=auto_speed.log
STAMP="$HOME/.speed_ok"          # 当天跑完的戳记（job_guard.sh 靠它判断"今天不用再跑"）
FAILF="$HOME/.speed_fail"        # 有阶段失败时写这里，方便下次排查
STATUS="$HOME/speed_stage.txt"   # 每个阶段一行：名称/rc/耗时

# 从 /data/local/tmp 同步最新脚本（电脑 adb push 即可更新）
cp -f /data/local/tmp/speed_par.sh $HOME/speed_par.sh 2>/dev/null
cp -f /data/local/tmp/phone_vod.py $HOME/phone_vod.py 2>/dev/null
cp -f /data/local/tmp/live_test.py $HOME/live_test.py 2>/dev/null
cp -f /data/local/tmp/site_probe.py $HOME/site_probe.py 2>/dev/null

# 脚本自更新：再从 GitHub 拉一次仓库里的最新版覆盖（成功且语法通过才替换）。
# 这样改 GitHub 上的 phone/*.py|sh 就能直接生效，不必每次拿 adb push；
# 拉取失败或语法不过就保留上面 /data/local/tmp 的副本，绝不让坏脚本进流程。
RAW=https://raw.githubusercontent.com/WJS1987/tvbox-auto/main/phone
RAW2=https://gh-proxy.com/https://raw.githubusercontent.com/WJS1987/tvbox-auto/main/phone
upd() {
  local f="$1" tmp="$HOME/.upd.$$.$1"
  # raw 直连常被污染，失败就退回 gh-proxy 中转（和配置拉取用的是同一个中转）
  curl -fsSL --max-time 20 "$RAW/$f" -o "$tmp" 2>/dev/null \
    || curl -fsSL --max-time 25 "$RAW2/$f" -o "$tmp" 2>/dev/null \
    || { rm -f "$tmp"; echo "[自更新] $f 拉取失败，沿用本地版本"; return 1; }
  case "$f" in
    *.py) python -m py_compile "$tmp" 2>/dev/null || { rm -f "$tmp"; echo "[自更新] $f 语法不过，丢弃"; return 1; } ;;
    *.sh) bash -n "$tmp" 2>/dev/null || { rm -f "$tmp"; echo "[自更新] $f 语法不过，丢弃"; return 1; } ;;
  esac
  mv -f "$tmp" "$HOME/$f" && echo "[自更新] $f 已更新 $(wc -c < "$HOME/$f") 字节"
}
upd live_test.py; upd phone_vod.py; upd site_probe.py; upd speed_par.sh

FAILED=""
LAST_RC=0
: > "$STATUS"

# stage <显示名> <命令...>：跑一个阶段，记 rc 与耗时；结果留在 LAST_RC
stage() {
  local nm="$1"; shift
  echo "===== $(date '+%Y-%m-%d %H:%M:%S') $nm =====" >> $LOG
  local t0=$(date +%s)
  "$@" >> $LOG 2>&1
  local rc=$?
  local dt=$(( $(date +%s) - t0 ))
  LAST_RC=$rc
  echo "$(date '+%F %T') $nm rc=$rc ${dt}s" >> "$STATUS"
  echo "[阶段] $nm rc=$rc 用时${dt}s" >> $LOG
  if [ $rc -ne 0 ]; then
    FAILED="$FAILED ${nm}(rc=$rc)"
    echo "STAGE_FAIL $nm rc=$rc ${dt}s" >> $LOG
  fi
  return 0
}

stage "首页形态体检" python $HOME/site_probe.py; PROBE_RC=$LAST_RC
stage "点播稳态测速" python $HOME/phone_vod.py; VOD_RC=$LAST_RC

# 直播：平时只测央视/卫视，周日全量测所有频道组（地方/港澳台/轮播等）
LIVE_ARG=""
[ "$(date +%u)" = "7" ] && LIVE_ARG="--full"
[ "$FULL_LIVE" = "1" ] && LIVE_ARG="--full"
if [ -n "$LIVE_ARG" ]; then
  stage "直播线路实测(全量)" python $HOME/live_test.py --full
else
  stage "直播线路实测(央视/卫视)" python $HOME/live_test.py
fi

echo "===== $(date '+%Y-%m-%d %H:%M:%S') 全部完成 =====" >> $LOG

# 戳记：体检 + 点播这两段成功就给当天打戳（它们是"当天有没有数据"的判据）；
# 直播失败不阻止打戳，但会留在 .speed_fail 里，第二天日志仍能看到。
if [ "$PROBE_RC" = "0" ] && [ "$VOD_RC" = "0" ]; then
  date +%F > "$STAMP"
  echo "[阶段] 体检+点播成功 → 写入 .speed_ok=$(cat "$STAMP")" >> $LOG
else
  echo "[阶段] 体检或点播失败，不写 .speed_ok（窗口内下一次自检会重跑）" >> $LOG
fi
if [ -n "$FAILED" ]; then
  echo "$(date '+%F %T') fails:$FAILED" > "$FAILF"
  echo "[阶段] 失败项:$FAILED" >> $LOG
else
  rm -f "$FAILF"
fi

tail -80 $LOG > $HOME/speed_last.txt
cp -f $LOG /sdcard/Download/auto_speed.log 2>/dev/null
cp -f "$STATUS" /sdcard/Download/speed_stage.txt 2>/dev/null
termux-wake-unlock 2>/dev/null
