#!/data/data/com.termux/files/usr/bin/bash
# 由 Android JobScheduler 每 15 分钟拉起一次（termux-job-scheduler，job id 1030）
# 只做判断，不做重活：命中 00:30-07:59 窗口且当天还没成功，才 nohup 起测速，随即退出
export HOME=/data/data/com.termux/files/home
export PREFIX=/data/data/com.termux/files/usr
export PATH=$PREFIX/bin:/system/bin
export TMPDIR=$PREFIX/tmp
export LD_LIBRARY_PATH=$PREFIX/lib

LOG="$HOME/job_guard.log"
H=$((10#$(date +%H)))
M=$((10#$(date +%M)))
NOWMIN=$((H * 60 + M))
TODAY=$(date +%F)

# 心跳：每次被拉起都留一行，用它判断 JobScheduler 到底有没有在跑
echo "$(date '+%F %T') tick H=$H M=$M ok=$(cat "$HOME/.speed_ok" 2>/dev/null)" >> "$LOG"
if [ "$(wc -c < "$LOG" 2>/dev/null || echo 0)" -gt 204800 ]; then
    tail -n 500 "$LOG" > "$LOG.tmp" 2>/dev/null && mv "$LOG.tmp" "$LOG"
fi

# 每小时至少重登记一次，防 MIUI 把 job 冻结/清掉后链条断掉
RSTAMP="$HOME/.job_reg_stamp"
if [ ! -f "$RSTAMP" ] || [ $(( $(date +%s) - $(date -r "$RSTAMP" +%s 2>/dev/null || echo 0) )) -gt 3600 ]; then
    "$PREFIX/bin/termux-job-scheduler" -s "$HOME/job_guard.sh" --job-id 1030 --period-ms 900000 --persisted true >/dev/null 2>&1
    touch "$RSTAMP"
    echo "$(date '+%F %T') re-register job 1030" >> "$LOG"
fi

# 窗口 00:30 - 07:59，其余时间直接退出
if [ "$NOWMIN" -lt 30 ] || [ "$NOWMIN" -gt 479 ]; then exit 0; fi

# 当天已跑成功就不再跑
if [ "$(cat "$HOME/.speed_ok" 2>/dev/null)" = "$TODAY" ]; then exit 0; fi

# 已经在跑就不重复起
if pgrep -f "auto_speed.sh" >/dev/null 2>&1; then exit 0; fi

echo "$(date '+%F %T') guard_trigger H=$H M=$M stamp=$(cat "$HOME/.speed_ok" 2>/dev/null)" >> "$LOG"
nohup "$PREFIX/bin/bash" "$HOME/auto_speed.sh" >> "$HOME/auto_speed.log" 2>&1 &
echo "$(date '+%F %T') started pid=$!" >> "$LOG"
exit 0
