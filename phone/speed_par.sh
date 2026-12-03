#!/system/bin/sh
# 并行版家宽测速: 主脚本负责分片调度，worker函数处理单个源
# 用法: sh speed_par.sh <sites文件> <输出文件> <并发数>

API_LIST="$1"
OUT="$2"
WORKERS="${3:-8}"
CAP=1048576
TIMEOUT=12
UA="okhttp/3.12.0"
TMPD="${SPEED_TMPD:-/data/local/tmp/speed_parts}"
rm -rf "$TMPD"; mkdir -p "$TMPD"

join_url() {
  base="$1"; ref="$2"
  case "$ref" in
    http*) echo "$ref" ;;
    /*)    echo "$base" | sed 's|\(://[^/]*\).*|\1|' | sed "s|\$|${ref}|" ;;
    *)     echo "$base" | sed 's|\(.*/\).*|\1|' | sed "s|\$|${ref}|" ;;
  esac
}

build_url() {
  # $1=API  $2=ac 值；API 自带 query（如 ...?ac=list）时不能直接再拼 ?ac=list，
  # 否则变成 "?ac=list?ac=list"，服务端直接返回空，误判 FAIL|list
  BASE="${1%%\?*}"
  QS=""
  case "$1" in *\?*) QS="${1#*\?}" ;; esac
  QS=$(echo "$QS" | sed 's/&*ac=[^&]*//g; s/^&//; s/&$//')
  if [ -n "$QS" ]; then echo "$BASE?$QS&ac=$2"; else echo "$BASE?ac=$2"; fi
}

test_one() {
  # $1=NAME $2=API  输出一行 NAME|结果
  NAME="$1"; API="$2"
  LISTURL=$(build_url "$API" list)
  BODY=$(curl -s -A "$UA" --max-time "$TIMEOUT" "$LISTURL" 2>/dev/null)
  if [ -z "$BODY" ]; then
    LISTURL=$(build_url "$API" videolist)
    BODY=$(curl -s -A "$UA" --max-time "$TIMEOUT" "$LISTURL" 2>/dev/null)
  fi
  [ -z "$BODY" ] && { echo "$NAME|FAIL|list"; return; }

  PLAY=$(echo "$BODY" | grep -o '"vod_play_url"[^,}]*' | head -1 | sed 's/.*"vod_play_url"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/')
  # XML（苹果CMS）：<dd flag="..."><![CDATA[第01集$http...]]>，JSON 取不到时走这里
  xmlplay() {
    echo "$1" | tr -d '\r' | grep -o 'CDATA\[[^]]*\$http[^]]*\]\]>' | head -1 | sed 's/^CDATA\[//; s/\]\]>$//' | cut -d'$' -f2
  }
  if [ -z "$PLAY" ]; then
    PLAY=$(xmlplay "$BODY")
  fi
  # 有些 XML 出口不带 CDATA（<dd flag="...">第01集$http://...</dd>），再兜一层
  if [ -z "$PLAY" ]; then
    PLAY=$(echo "$BODY" | tr -d '\r' | grep -o '\$http[^"<]*' | head -1 | cut -c2-)
  fi
  if [ -z "$PLAY" ]; then
    VID=$(echo "$BODY" | grep -o '"vod_id":[0-9]*' | head -1 | sed 's/.*://')
    [ -z "$VID" ] && VID=$(echo "$BODY" | sed -n 's:.*<id>\([0-9]*\)</id>.*:\1:p' | head -1)
    if [ -n "$VID" ]; then
      BASE=$(echo "$API" | cut -d'?' -f1)
      DETAIL=$(curl -s -A "$UA" --max-time "$TIMEOUT" "${BASE}?ac=detail&ids=${VID}" 2>/dev/null)
      PLAY=$(echo "$DETAIL" | grep -o '"vod_play_url"[^,}]*' | head -1 | sed 's/.*"vod_play_url"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/')
      [ -z "$PLAY" ] && PLAY=$(xmlplay "$DETAIL")
      [ -z "$PLAY" ] && PLAY=$(echo "$DETAIL" | tr -d '\r' | grep -o '\$http[^"<]*' | head -1 | cut -c2-)
    fi
  fi
  [ -z "$PLAY" ] && { echo "$NAME|FAIL|noplay"; return; }

  case "$PLAY" in
    http*) URL="$PLAY" ;;
    *)     URL=$(echo "$PLAY" | cut -d'$' -f2 | cut -d'#' -f1) ;;
  esac
  URL=$(echo "$URL" | sed 's|\\/|/|g')
  case "$URL" in http*) ;; *) echo "$NAME|FAIL|badurl"; return;; esac

  # 网页链接型源（返回视频网站页面需解析，无法直连播放）直接判FAIL
  case "$URL" in
    *".html"|*".html/"*|*"v.qq.com"*|*"youku.com"*|*"iqiyi.com"*|*"mgtv.com"*|*"bilibili.com"*|*"sohu.com"*|*"baidu.com"*)
      echo "$NAME|FAIL|html"; return;;
  esac

  SEG="$URL"
  case "$URL" in
    *m3u8*)
      M3U=$(curl -s -A "$UA" --max-time "$TIMEOUT" "$URL" 2>/dev/null)
      [ -z "$M3U" ] && { echo "$NAME|FAIL|m3u8"; return; }
      LINE=$(echo "$M3U" | grep -v '^#' | grep -v '^$' | head -1)
      [ -z "$LINE" ] && { echo "$NAME|FAIL|noseg"; return; }
      SEG=$(join_url "$URL" "$LINE")
      case "$SEG" in
        *m3u8*)
          M3U2=$(curl -s -A "$UA" --max-time "$TIMEOUT" "$SEG" 2>/dev/null)
          LINE2=$(echo "$M3U2" | grep -v '^#' | grep -v '^$' | head -1)
          [ -z "$LINE2" ] && { echo "$NAME|FAIL|noseg2"; return; }
          SEG=$(join_url "$SEG" "$LINE2")
          ;;
      esac
      ;;
  esac

  SPEED=$(curl -s -A "$UA" --max-time $((TIMEOUT+5)) -r 0-$CAP -o /dev/null -w '%{speed_download}' "$SEG" 2>/dev/null)
  if [ -n "$SPEED" ] && [ "$SPEED" != "0.000" ] && [ "$SPEED" != "0" ]; then
    KB=$(awk -v s="$SPEED" 'BEGIN{printf "%.1f", s/1024}')
    # 顺手回传首页 20 个 vod_id（内容指纹）：构建侧用它识别"同一库的多个入口"，
    # 不同站共用上游库时 id 会一样，靠域名/站名判断会误杀，只有内容能作证。
    IDS=$(echo "$BODY" | tr -d '\r' | grep -o '"vod_id"[[:space:]]*:[[:space:]]*[0-9]*' | head -20 | sed 's/.*:[[:space:]]*//' | sort -n | tr '\n' ',')
    if [ -z "$IDS" ]; then
      IDS=$(echo "$BODY" | tr -d '\r' | sed -n 's:.*<id>\([0-9]*\)</id>.*:\1:p' | head -20 | sort -n | tr '\n' ',')
    fi
    echo "$NAME|$KB|$IDS"
  else
    echo "$NAME|FAIL|download"
  fi
}

# 按并发数分片
TOTAL=$(grep -c . "$API_LIST")
PER=$(( (TOTAL + WORKERS - 1) / WORKERS ))
split -l "$PER" "$API_LIST" "$TMPD/chunk_"

echo "总数:$TOTAL 并发:$WORKERS 分片:$(ls "$TMPD" | grep -c chunk_)"

for f in "$TMPD"/chunk_*; do
  (
    OUTP="${f}.out"
    : > "$OUTP"
    while IFS='|' read -r NAME API TYPE; do
      [ -z "$NAME" ] && continue
      test_one "$NAME" "$API" >> "$OUTP"
    done < "$f"
    echo "done" > "${f}.flag"
  ) &
done

# 等待全部完成（最多25分钟）：分片文件 = chunk_xx（两位字母后缀），完成标记 = .flag
CHUNKS=$(ls "$TMPD" | grep -c '^chunk_[a-z][a-z]$')
echo "等待 $CHUNKS 个分片完成..."
i=0
while [ $i -lt 150 ]; do
  FLAGS=$(ls "$TMPD" 2>/dev/null | grep -c 'flag$')
  [ "$FLAGS" -ge "$CHUNKS" ] && break
  sleep 10
  i=$((i+1))
done
echo "分片完成数: $FLAGS/$CHUNKS"

# 汇总
: > "$OUT"
echo "家宽真实播放测速（单连接，8路并行）" >> "$OUT"
echo "时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$OUT"
echo "================================" >> "$OUT"
cat "$TMPD"/chunk_*.out 2>/dev/null >> "$OUT"
OK=$(grep -vc FAIL "$OUT" 2>/dev/null || echo 0)
echo "================================" >> "$OUT"
echo "完成: 可测速 $OK / $TOTAL" >> "$OUT"
echo "汇总完成 → $OUT"
