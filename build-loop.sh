#!/usr/bin/env bash
# Prepare one or more long videos for seamless, stream-copy playback by fireplace.py.
#
#   build-loop.sh OUT_DIR INPUT1 [INPUT2 ...]
#
# 1. Re-encodes each input to OUT_DIR/part<N>.mp4: same size and frame rate, a keyframe every 2 s, AAC 48 kHz stereo.
#    Regular keyframes give steady HLS segments; uneven ones made live players stall and reload.
# 2. Makes a crossfade clip OUT_DIR/xfade<N>.mp4 from the end of each part into the start of the next (the last one
#    back into the first, so a single video also loops without a jump).
# 3. Writes OUT_DIR/playlist.txt, an ffmpeg concat list with keyframe-aligned in/out points:
#    part1 -> xfade1 -> part2 -> xfade2 -> ... -> back to part1. Point PLAYLIST at it.
#
# Env (defaults in brackets):
#   ENCODER     libx264 | h264_nvenc | h264_qsv       [libx264]
#               h264_nvenc needs an NVIDIA GPU passed to the container (--gpus all) and an ffmpeg built with NVENC;
#               h264_qsv needs an Intel GPU (--device /dev/dri) and an ffmpeg built with QSV (FFMPEG/FFPROBE below).
#   RESOLUTION  output size, letterboxed if the aspect differs   [1920x1080]
#   FPS         output frame rate                                 [30]
#   BITRATE     video bitrate                                     [6M]
#   XFADE       crossfade length in seconds (even number)         [8]
#   TRIM_HEAD   seconds dropped from the start of every input     [0]   (e.g. a fade-in from black)
#   TRIM_TAIL   seconds dropped from the end of every input       [0]   (e.g. an end card)
#   FFMPEG / FFPROBE  binaries to use                            [ffmpeg / ffprobe]
#
# Every input needs a video and an audio track.
# Crossfades are always encoded with libx264 (short clips; hardware upload of blended frames is fragile).
# Only use footage you have the rights to.
set -euo pipefail
[ $# -ge 2 ] || { sed -n '/^set -euo/q; 2,$p' "$0"; exit 2; }   # the whole header comment above
OUT=$1; shift
ENCODER=${ENCODER:-libx264}; RES=${RESOLUTION:-1920x1080}; FPS=${FPS:-30}; BITRATE=${BITRATE:-6M}
XF=${XFADE:-8}; HEAD=${TRIM_HEAD:-0}; TAIL=${TRIM_TAIL:-0}; FF=${FFMPEG:-ffmpeg}; FP=${FFPROBE:-ffprobe}
KI=2                                   # keyframe interval, seconds
(( XF % KI == 0 && XF > 0 )) || { echo "XFADE must be a positive even number" >&2; exit 2; }
W=${RES%x*}; H=${RES#*x}; G=$((FPS * KI))
mkdir -p "$OUT"

SCALE="scale=$W:$H:force_original_aspect_ratio=decrease,pad=$W:$H:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=$FPS"
GOP=(-g "$G" -keyint_min "$G" -force_key_frames "expr:gte(t,n_forced*$KI)")
AUD=(-c:a aac -b:a 128k -ar 48000 -ac 2)
X264=(-c:v libx264 -preset medium -profile:v high -level:v 4.2 -pix_fmt yuv420p -b:v "$BITRATE" -maxrate "$BITRATE"
      -bufsize 12M -sc_threshold 0)
case $ENCODER in
  libx264)    HW=(); VF=$SCALE,format=yuv420p; VENC=("${X264[@]}") ;;
  h264_nvenc) HW=(); VF=$SCALE,format=yuv420p
              VENC=(-c:v h264_nvenc -preset p5 -profile:v high -rc cbr -b:v "$BITRATE" -bufsize 12M -no-scenecut 1
                    -forced-idr 1) ;;
  h264_qsv)   HW=(-init_hw_device qsv=hw -filter_hw_device hw); VF=$SCALE,format=nv12,hwupload=extra_hw_frames=64
              VENC=(-c:v h264_qsv -preset slow -profile:v high -b:v "$BITRATE" -maxrate "$BITRATE" -bufsize 12M
                    -forced_idr 1) ;;
  *) echo "unknown ENCODER $ENCODER" >&2; exit 2 ;;
esac

dur() { "$FP" -v error -show_entries format=duration -of csv=p=0 "$1"; }
even_floor() { awk -v d="$1" -v k=$KI 'BEGIN{print int(d/k)*k}'; }

n=0; PARTS=()
for in in "$@"; do
  n=$((n + 1)); part="$OUT/part$n.mp4"; PARTS+=("$part")
  [ -s "$part" ] && { echo "part$n.mp4 exists, keeping it"; continue; }
  L=$(dur "$in"); END=$(awk -v l="$L" -v t="$TAIL" 'BEGIN{printf "%.3f", l - t}')
  echo "encoding $in -> part$n.mp4 ($ENCODER, ${W}x$H@$FPS)"
  "$FF" -nostdin -v error -stats "${HW[@]}" -ss "$HEAD" -to "$END" -i "$in" -map 0:v:0 -map 0:a:0 -vf "$VF" \
    "${VENC[@]}" "${GOP[@]}" "${AUD[@]}" -movflags +faststart -y "$part.tmp.mp4"
  mv "$part.tmp.mp4" "$part"
done

# Each part plays from XF (its first XF s are inside the incoming crossfade) to X = last keyframe - XF.
declare -a X
for i in "${!PARTS[@]}"; do
  E=$(even_floor "$(awk -v d="$(dur "${PARTS[$i]}")" 'BEGIN{print d - 1}')")
  X[$i]=$((E - XF))
  (( X[i] > XF )) || { echo "${PARTS[$i]} is too short for a ${XF} s crossfade" >&2; exit 1; }
done

: > "$OUT/playlist.txt.tmp"
for i in "${!PARTS[@]}"; do
  j=$(( (i + 1) % ${#PARTS[@]} )); a=${PARTS[$i]}; b=${PARTS[$j]}; x="$OUT/xfade$((i + 1)).mp4"
  echo "crossfade part$((i + 1)) -> part$((j + 1))"
  "$FF" -nostdin -v error -ss "${X[$i]}" -t "$XF" -i "$a" -ss 0 -t "$XF" -i "$b" -filter_complex \
    "[0:v]fps=$FPS,format=yuv420p,settb=AVTB[a];[1:v]fps=$FPS,format=yuv420p,settb=AVTB[b];[a][b]xfade=transition=fade:duration=$XF:offset=0[v];[0:a]aresample=48000[x];[1:a]aresample=48000[y];[x][y]acrossfade=d=$XF[au]" \
    -map "[v]" -map "[au]" "${X264[@]}" "${GOP[@]}" -r "$FPS" "${AUD[@]}" -y "$x"
  printf "file '%s'\ninpoint %s\noutpoint %s\nfile '%s'\n" "$(basename "$a")" "$XF" "${X[$i]}" "$(basename "$x")" \
    >> "$OUT/playlist.txt.tmp"
done
mv "$OUT/playlist.txt.tmp" "$OUT/playlist.txt"
echo "wrote $OUT/playlist.txt:"; cat "$OUT/playlist.txt"
