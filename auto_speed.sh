#!/data/data/com.termux/files/usr/bin/bash
# 家宽全自动测速+推送 定时任务（每周日凌晨3点）
# 流程: 拉线上最新源池合并名单 -> 并行测速 -> 结果转排名 -> 推送 GitHub
cd /data/data/com.termux/files/home
termux-wake-lock 2>/dev/null
LOG=auto_speed.log
echo "===== $(date '+%Y-%m-%d %H:%M:%S') 拉取线上最新源池 =====" >> $LOG
python fetch_sites.py >> $LOG 2>&1
echo "===== $(date '+%Y-%m-%d %H:%M:%S') 开始动态名单并行测速 =====" >> $LOG
sh /data/local/tmp/speed_par.sh /data/data/com.termux/files/home/sites_merged.txt /data/local/tmp/speed_big.txt 8 >> $LOG 2>&1
echo "===== $(date '+%Y-%m-%d %H:%M:%S') 测速完成，开始推送 =====" >> $LOG
cp /data/local/tmp/speed_big.txt /sdcard/Download/speed_big.txt 2>/dev/null
tail -6 /data/local/tmp/speed_big.txt >> $LOG 2>/dev/null
python phone_push.py >> $LOG 2>&1
echo "===== $(date '+%Y-%m-%d %H:%M:%S') 全部完成 =====" >> $LOG
tail -60 $LOG > speed_last.txt
cp $LOG /sdcard/Download/auto_speed.log 2>/dev/null
termux-wake-unlock 2>/dev/null
