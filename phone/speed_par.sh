#!/system/bin/sh
# 并行版家宽测速（稳态口径）
# 用法: sh speed_par.sh <sites文件> <输出文件> <并发数>
#
# 口径（2026-12-05 修订）：不再测"首片前 1MB 的突发速度"，改为测**持续吞吐**。
# 原因：首 1MB 走的是 CDN 预热/突发通道，数字好看但撑不住播放——表现为"点进去
# 瞬间飞快、冲一下后掉速、看着还是卡"。新口径按下面四条取值：
#   1. m3u8 取播放列表的**中段**分片（跳过前 20% 预热段），连续拉 SEGS 片；
#   2. 每片限时 SEG_TIME 秒、限流量 SEG_CAP 字节，按该片真实传输算速率；
#   3. 稳态 steady = 最后 3 片的平均（前期突发已被排除）；
#      最慢片 min_seg、掉速比 drop = 后半段均值 / 前半段均值（<1 说明越播越慢）；
#   4. 直链（mp4/ts 等）连跑两次 TX_TIME 秒，第二次当 steady（第一次含握手/首包预热）。
# 输出行: NAME|STEADY_KB|IDS|MIN_KB|DROP
#
API_LIST="$1"
OUT="$2"
WORKERS="${3:-3}"
TIMEOUT=12          # 拉站点列表/播放列表的超时
SEGS=6              # 稳态测量分片数
SEG_TIME=5          # 单片最长测量秒数
SEG_CAP=12582911    # 单片最多下 12MB（防止极速节点白烧流量）
TX_TIME=8           # 直链单次测量秒数
TX_CAP=41943039     # 直链最多下 40MB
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

# 一次下载统计: _curlstat <url> <最长秒> <字节上限> -> "code size tfirst ttotal"
_curlstat() {
  curl -s -L -A "$UA" --connect-timeout 5 --max-time "$2" -r "0-$3" \
       -o /dev/null -w '%{http_code} %{size_download} %{time_starttransfer} %{time_total}' \
       "$1" 2>/dev/null
}

# 速率 = 字节 / (总耗时 - 首字节等待)，避免 DNS/握手把速率拖成假低
kb_of() {
  echo "$1" | awk '{code=$1; size=$2+0; tf=$3+0; tt=$4+0;
    span=tt-tf;
    if (span<0.05 || size<=0 || code !~ /^2/) { print "0.0" }
    else { printf "%.1f", size/span/1024 }}'
}

# 播放列表解析: list_segs <url> -> 每行一个绝对分片地址
# 变体列表（#EXT-X-STREAM-INF）自动挑 BANDWIDTH 最大的那条，最多下钻 3 层
list_segs() {
  u="$1"; d=0
  while [ "$d" -lt 3 ]; do
    # -L 跟随 302：很多 share 线路本身就是跳转，不跟随会被当成失败；
    # 同时取 url_effective，相对分片必须基于**最终**地址拼，否则拼出来的路径是错的
    raw=$(curl -s -L -A "$UA" --max-time "$TIMEOUT" -w '\n@EFF@%{url_effective}' "$u" 2>/dev/null)
    eff="${raw##*@EFF@}"
    txt="${raw%@EFF@*}"
    [ -z "$txt" ] && return
    [ -z "$eff" ] && eff="$u"
    # CDN 有时会把错误页当 200 返回（"upstream connect error..."），不校验会把错误文本
    # 当成分片地址去拼，拼出一串垃圾被判 download 失败。只认含 #EXT 的播放列表。
    case "$txt" in *"#EXT"*) ;; *) return ;; esac
    case "$txt" in
      *EXT-X-STREAM-INF*)
        nb=$(printf '%s\n' "$txt" | awk '
          /^#EXT-X-STREAM-INF/ {
            bw=0
            if (match($0, /BANDWIDTH=[0-9]+/)) bw=substr($0, RSTART+10, RLENGTH-10)+0
            nxt=""; getline nxt
            if (bw>best) { best=bw; line=nxt }
          }
          END { print line }')
        [ -z "$nb" ] && return
        case "$nb" in
          http*) u="$nb" ;;
          *)     u=$(join_url "$eff" "$nb") ;;
        esac
        d=$((d+1))
        continue
        ;;
      *)
        printf '%s\n' "$txt" | grep -v '^#' | grep -v '^$' \
          | while IFS= read -r l; do join_url "$eff" "$l"; done
        return
        ;;
    esac
  done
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

  # 一个源的 vod_play_url 通常有"第01集$url#第02集$url$$$线路2..."，线路之间用 $$$ 分隔。
  # 第一线路经常是 **share 网页**（vip.xxx.com/share/<hash>，返回 HTML 不是视频），
  # 直接测它必然 0KB/s，会把好站误判 FAIL。所以先按线路拆开，优先取能直连播放的地址。
  CANDS=$(printf '%s' "$PLAY" | sed 's|\$\$\$|\n|g' | tr '#' '\n' | awk '{
    line=$0
    sub(/^[^$]*\$/, "", line)
    sub(/#.*/, "", line)
    gsub(/\\\//, "/", line)
    if (line ~ /^https?:\/\//) print line
  }')

  URL=""; FALLBACK=""
  while IFS= read -r u; do
    [ -z "$u" ] && continue
    case "$u" in
      *m3u8*|*.mp4*|*.ts*|*.flv*|*.mkv*) URL="$u"; break ;;
    esac
    [ -z "$FALLBACK" ] && FALLBACK="$u"
  done <<EOF
$CANDS
EOF
  [ -z "$URL" ] && URL="$FALLBACK"
  case "$URL" in http*) ;; *) echo "$NAME|FAIL|badurl"; return;; esac
  URL=$(echo "$URL" | sed 's|\\/|/|g')

  # 网页链接型源（返回视频网站页面需解析，无法直连播放）直接判FAIL
  case "$URL" in
    *".html"|*".html/"*|*"v.qq.com"*|*"youku.com"*|*"iqiyi.com"*|*"mgtv.com"*|*"bilibili.com"*|*"sohu.com"*|*"baidu.com"*)
      echo "$NAME|FAIL|html"; return;;
  esac

  KV=""
  SEGF="$TMPD/segs_$NAME"
  case "$URL" in
    *m3u8*)
      SEALL=$(list_segs "$URL")
      TOT=$(printf '%s\n' "$SEALL" | grep -c .)
      [ "$TOT" -eq 0 ] && { echo "$NAME|FAIL|noseg"; return; }
      # 跳过播放列表前 20%（那几片通常是预热/起始缓冲，速率虚高）
      if [ "$TOT" -ge $((SEGS * 3)) ]; then START=$((TOT / 5 + 1)); else START=1; fi
      printf '%s\n' "$SEALL" | sed -n "${START},$((START + SEGS - 1))p" > "$SEGF"
      while IFS= read -r s; do
        [ -z "$s" ] && continue
        k=$(kb_of "$(_curlstat "$s" "$SEG_TIME" "$SEG_CAP")")
        KV="$KV $k"
      done < "$SEGF"
      ;;
    *)
      # 直链：连跑两轮，第一轮含握手/首包预热，第二轮当稳态
      k1=$(kb_of "$(_curlstat "$URL" "$TX_TIME" "$TX_CAP")")
      k2=$(kb_of "$(_curlstat "$URL" "$TX_TIME" "$TX_CAP")")
      KV="$k1 $k2"
      ;;
  esac
  rm -f "$SEGF"

  RES=$(printf '%s' "$KV" | awk -v v="$KV" 'BEGIN{
    n=split(v,a," "); m=0;
    for(i=1;i<=n;i++){ x=a[i]+0; if(x>0){ m++; b[m]=x } }
    if(m==0){ print "0.0 0.0 1.00"; exit }
    mn=b[1]; for(i=2;i<=m;i++){ if(b[i]<mn) mn=b[i] }
    if(m>=3) st=(b[m-2]+b[m-1]+b[m])/3; else st=b[m];
    h=int(m/2); f=0; l=0;
    for(i=1;i<=h;i++) f+=b[i];
    for(i=h+1;i<=m;i++) l+=b[i];
    fc=h; lc=m-h; dr=1.00;
    if(fc>0 && lc>0 && f>0) dr=(l/lc)/(f/fc);
    printf "%.1f %.1f %.2f", st, mn, dr }')
  set -- $RES
  ST="$1"; MN="$2"; DR="$3"

  if [ "$ST" = "0.0" ] || [ -z "$ST" ]; then
    echo "$NAME|FAIL|download"
    return
  fi

  # 顺手回传首页 20 个 vod_id（内容指纹）：构建侧用它识别"同一库的多个入口"，
  # 不同站共用上游库时 id 会一样，靠域名/站名判断会误杀，只有内容能作证。
  IDS=$(echo "$BODY" | tr -d '\r' | grep -o '"vod_id"[[:space:]]*:[[:space:]]*[0-9]*' | head -20 | sed 's/.*:[[:space:]]*//' | sort -n | tr '\n' ',')
  if [ -z "$IDS" ]; then
    IDS=$(echo "$BODY" | tr -d '\r' | sed -n 's:.*<id>\([0-9]*\)</id>.*:\1:p' | head -20 | sort -n | tr '\n' ',')
  fi
  echo "$NAME|$ST|$IDS|$MN|$DR"
}

# 按并发数分片
TOTAL=$(grep -c . "$API_LIST")
PER=$(( (TOTAL + WORKERS - 1) / WORKERS ))
split -l "$PER" "$API_LIST" "$TMPD/chunk_"

echo "总数:$TOTAL 并发:$WORKERS 分片:$(ls "$TMPD" | grep -c chunk_) 口径:稳态(每站${SEGS}片x${SEG_TIME}s)"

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

# 等待全部完成（最多 50 分钟）：分片文件 = chunk_xx，完成标记 = .flag
CHUNKS=$(ls "$TMPD" | grep -c '^chunk_[a-z][a-z]$')
echo "等待 $CHUNKS 个分片完成..."
i=0
while [ $i -lt 300 ]; do
  FLAGS=$(ls "$TMPD" 2>/dev/null | grep -c 'flag$')
  [ "$FLAGS" -ge "$CHUNKS" ] && break
  sleep 10
  i=$((i+1))
done
echo "分片完成数: $FLAGS/$CHUNKS"

# 汇总
: > "$OUT"
echo "家宽稳态测速（单连接持续吞吐，${WORKERS}路并行；稳态=末3片均值，DROP=后半/前半）" >> "$OUT"
echo "时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$OUT"
echo "================================" >> "$OUT"
cat "$TMPD"/chunk_*.out 2>/dev/null >> "$OUT"
OK=$(awk -F'|' 'NF>=2 && $2 != "FAIL"' "$OUT" | wc -l)
echo "================================" >> "$OUT"
echo "完成: 可测速 $OK / $TOTAL" >> "$OUT"
echo "汇总完成 → $OUT"
