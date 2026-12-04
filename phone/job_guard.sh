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

# 窗口 00:30 - 07:59，其余时间直接退出
if [ "$NOWMIN" -lt 30 ] || [ "$NOWMIN" -gt 479 ]; then exit 0; fi

# 当天已跑成功
if [ "$(cat "$HOME/.speed_ok" 2>/dev/null)" = "$TODAY" ]; then exit 0; fi

# 已经在跑
if pgrep -f "auto_speed.sh" >/dev/null 2>&1; then exit 0; fi

echo "$(date '+%F %T') guard_trigger H=$H M=$M stamp=$(cat "$HOME/.speed_ok" 2>/dev/null)" >> "$LOG"
nohup "$PREFIX/bin/bash" "$HOME/auto_speed.sh" >> "$HOME/auto_speed.log" 2>&1 &
echo "$(date '+%F %T') started pid=$!" >> "$LOG"
exit 0
