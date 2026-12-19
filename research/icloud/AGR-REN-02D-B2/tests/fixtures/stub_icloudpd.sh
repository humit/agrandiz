#!/usr/bin/env bash
# Offline test double for the standalone icloudpd binary (Path A). Synthetic only.
# STUB_MODE: ok | payload | many | big | auth | fail | sleep | sensitive
[ -n "${STUB_LOG:-}" ] && printf '%s\n' "$*" >>"$STUB_LOG"
dir=""
while [ $# -gt 0 ]; do
  case "$1" in --directory) dir="$2"; shift ;; esac
  shift
done
[ -n "$dir" ] || exit 99
xmp() { printf '<x:xmpmeta><xmp:Rating>%s</xmp:Rating><xmp:CreateDate>2023-11-14T22:13:20+0000</xmp:CreateDate><tiff:Orientation>1</tiff:Orientation></x:xmpmeta>\n' "$2" >"$dir/$1.xmp"; }
n=12
case "${STUB_MODE:-ok}" in
  many) n=25 ;;
esac
for i in $(seq 0 $((n - 1))); do xmp "$(printf 'SYNTH_%04d_abcdef%d' "$i" $((i % 10)))" $((i % 3 == 0 ? 5 : 0)); done
case "${STUB_MODE:-ok}" in
  payload) printf 'synthetic' >"$dir/SYNTH_media.jpg" ;;
  big) head -c 2000000 /dev/zero >"$dir/SYNTH_big.xmp" ;;
  auth) echo "iCloud Password for synthetic@example.invalid:" ;;
  fail) echo "synthetic failure"; exit 1 ;;
  sleep) sleep 60 ;;
  sensitive) echo "SENSITIVE-MARKER-PATH-A synthetic raw icloudpd output"; echo "SENSITIVE-MARKER-PATH-A" >&2 ;;
esac
exit 0
