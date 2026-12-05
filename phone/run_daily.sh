#!/data/data/com.termux/files/usr/bin/bash
# crond 每日 00:30 入口（crontab: 30 0 * * * ~/run_daily.sh）
# 与 JobScheduler(job 1030) 互为备份：一条断了另一条还能点火。
export HOME=/data/data/com.termux/files/home
export PREFIX=/data/data/com.termux/files/usr
export PATH=$PREFIX/bin:/system/bin      # 缺这行 termux-wake-lock 会静默失败
export LD_LIBRARY_PATH=$PREFIX/lib
TODAY=$(date +%F)
[ "$(cat "$HOME/.speed_ok" 2>/dev/null)" = "$TODAY" ] && exit 0
pgrep -f "auto_speed.sh" >/dev/null 2>&1 && exit 0
exec "$PREFIX/bin/bash" "$HOME/auto_speed.sh"
