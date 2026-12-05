#!/data/data/com.termux/files/usr/bin/bash
# 由 Android JobScheduler 每 15 分钟拉起一次（termux-job-scheduler，job id 1030，--network none）
# 只做判断，不做重活：命中 00:30-07:59 窗口且当天还没成功，才拉起测速，随即退出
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

# 远程自检钩子（应急通道）：存在 ~/.run_test 就后台跑一次 ~/tvtest.sh，随后退出。
# 用途：电脑侧 adb 触发「am start Termux + cmd jobscheduler run -f com.termux.api 1030」，
# 让脚本在 Termux 应用进程（有网络权限）里跑，不必等 00:30 窗口。
# run-as 起的进程没有网络权限，am startservice 又缺 RUN_COMMAND 权限，这是唯一可用的通道。
if [ -f "$HOME/.run_test" ]; then
    rm -f "$HOME/.run_test"
    echo "$(date '+%F %T') run_test 钩子命中，后台执行 tvtest.sh" >> "$LOG"
    nohup bash "$HOME/tvtest.sh" >/dev/null 2>&1 &
    exit 0
fi

# 每小时最多重登记一次，防 MIUI 把 job 冻结/清掉后链条断掉
RSTAMP="$HOME/.job_reg_stamp"
if [ ! -f "$RSTAMP" ] || [ $(( $(date +%s) - $(date -r "$RSTAMP" +%s 2>/dev/null || echo 0) )) -gt 3600 ]; then
    # 重登记必须留痕：以前整段重定向到 /dev/null，失败了也看不出来。
    # 实测（2026-12-05）PATH 不含 $PREFIX/bin 时，脚本里的 getopt 会走到
    # toybox 版本，报 "getopt: Unknown option 's'" 直接退出，job 就再也回不来。
    REG_OUT=$("$PREFIX/bin/termux-job-scheduler" -s "$HOME/job_guard.sh" --job-id 1030 \
              --period-ms 900000 --network none --persisted true 2>&1)
    REG_RC=$?
    if [ $REG_RC -eq 0 ]; then
        touch "$RSTAMP"
        echo "$(date '+%F %T') re-register job 1030 ok" >> "$LOG"
    else
        echo "$(date '+%F %T') re-register job 1030 FAIL rc=$REG_RC out=$REG_OUT" >> "$LOG"
    fi
fi

# 窗口 00:30 - 07:59，其余时间直接退出
if [ "$NOWMIN" -lt 30 ] || [ "$NOWMIN" -gt 479 ]; then exit 0; fi

# 当天已跑成功就不再跑
if [ "$(cat "$HOME/.speed_ok" 2>/dev/null)" = "$TODAY" ]; then exit 0; fi

# 已经在跑就不重复起
if pgrep -f "auto_speed.sh" >/dev/null 2>&1; then exit 0; fi

# 熄屏后 Wi-Fi 会被系统掐掉几分钟：先持锁，再等网（最多 10 分钟）
"$PREFIX/bin/termux-wake-lock" >/dev/null 2>&1
n=0
while [ $n -lt 20 ]; do
    code=$(curl -s -m 10 -o /dev/null -w "%{http_code}" https://api.github.com 2>/dev/null)
    [ "$code" = "200" ] && break
    echo "$(date '+%F %T') net_wait=$code try=$n" >> "$LOG"
    n=$((n+1)); sleep 30
done

echo "$(date '+%F %T') guard_trigger H=$H M=$M stamp=$(cat "$HOME/.speed_ok" 2>/dev/null) net=$code" >> "$LOG"
nohup "$PREFIX/bin/bash" "$HOME/auto_speed.sh" >> "$HOME/auto_speed.log" 2>&1 &
echo "$(date '+%F %T') started pid=$!" >> "$LOG"
exit 0
