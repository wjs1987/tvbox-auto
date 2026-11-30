#!/data/data/com.termux/files/usr/bin/bash
# 家宽每日实测（名单全部来自 GitHub，手机不保存任何站点名单）
# 流程: 拉 GitHub 当天 test_queue.json -> 测点播 -> 拉 live.txt -> 测央视/卫视线路 -> 回传结果
# cron 下 HOME 可能不是 Termux 家目录，token（~/.gh_token）就会找不到：显式固定
export HOME=/data/data/com.termux/files/home
cd $HOME
termux-wake-lock 2>/dev/null
LOG=auto_speed.log

# 从 /data/local/tmp 同步最新脚本（电脑 adb push 即可更新）
cp -f /data/local/tmp/speed_par.sh $HOME/speed_par.sh 2>/dev/null
cp -f /data/local/tmp/phone_vod.py $HOME/phone_vod.py 2>/dev/null
cp -f /data/local/tmp/live_test.py $HOME/live_test.py 2>/dev/null
cp -f /data/local/tmp/site_probe.py $HOME/site_probe.py 2>/dev/null

echo "===== $(date '+%Y-%m-%d %H:%M:%S') 首页形态体检（每个站点 api?ac=list） =====" >> $LOG
python $HOME/site_probe.py >> $LOG 2>&1

echo "===== $(date '+%Y-%m-%d %H:%M:%S') 开始点播实测（名单来自 GitHub） =====" >> $LOG
python $HOME/phone_vod.py >> $LOG 2>&1

# 直播：平时只测央视/卫视，周日全量测所有频道组（地方/港澳台/轮播等）
LIVE_ARG=""
[ "$(date +%u)" = "7" ] && LIVE_ARG="--full"
[ "$FULL_LIVE" = "1" ] && LIVE_ARG="--full"
echo "===== $(date '+%Y-%m-%d %H:%M:%S') 直播线路实测（${LIVE_ARG:-央视频道/卫视频道}） =====" >> $LOG
python $HOME/live_test.py $LIVE_ARG >> $LOG 2>&1

echo "===== $(date '+%Y-%m-%d %H:%M:%S') 全部完成 =====" >> $LOG
tail -60 $LOG > $HOME/speed_last.txt
cp -f $LOG /sdcard/Download/auto_speed.log 2>/dev/null
termux-wake-unlock 2>/dev/null