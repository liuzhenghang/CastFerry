#!/bin/sh
# Run from the compose directory on the NAS, while nobody is casting.
set -eu
cd "$(dirname "$0")"
docker compose exec -T castferry ffmpeg -nostdin -v error -y -vaapi_device /dev/dri/renderD128 \
  -f lavfi -i 'color=c=0x123344:size=3840x1608:rate=24,drawgrid=width=160:height=160:thickness=4:color=0x368090,drawbox=x=800:y=600:w=600:h=340:color=0x53edce:t=fill,scroll=horizontal=0.002' \
  -f lavfi -i anullsrc -t 20 -vf format=nv12,hwupload -c:v hevc_vaapi -b:v 5M -c:a aac -movflags +faststart /tmp/demo.mp4
docker compose exec -T castferry ffmpeg -nostdin -v error -y -vaapi_device /dev/dri/renderD128 \
  -f lavfi -i testsrc2=size=1280x720:rate=30 -f lavfi -i anullsrc -t 18 -vf format=nv12,hwupload \
  -c:v h264_vaapi -g 60 -b:v 3M -c:a aac -f hls -hls_time 2 -hls_list_size 0 /tmp/demo.m3u8
docker compose exec -T castferry python test_cast.py demo
