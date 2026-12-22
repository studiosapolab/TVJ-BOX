#!/bin/bash
# Hardware-accelerated H.264 (rkvdec) -> zero-copy DMA_DRM -> Lima Mali-400 GL effects test
# Usage:
#   ./gl_effects_test.sh [video_path] [effect_element] [duration_sec]
# Examples:
#   ./gl_effects_test.sh
#   ./gl_effects_test.sh /home/nicola/vj/media/2010/mary[0].mp4 gleffects_heat 15
#   ./gl_effects_test.sh /home/nicola/vj/media/2010/mary[0].mp4 gleffects_xray 15
#   ./gl_effects_test.sh /home/nicola/vj/media/2010/mary[0].mp4 invert_shader 15
#   ./gl_effects_test.sh /home/nicola/vj/media/2010/mary[0].mp4 none 15
#
# NOTE on video format:
#   rkvdec (v4l2slh264dec) only supports H.264 4:2:0 (yuv420p).
#   Files encoded as H.264 High 4:2:2 (e.g. COLORS.mp4, pussycat..., stash61..., tokyod...)
#   fail with "Unsupported pixel format" and must be re-encoded with:
#     ffmpeg -i in.mp4 -c:v libx264 -pix_fmt yuv420p -profile:v high -c:a copy out.mp4

set -euo pipefail

VIDEO="${1:-/home/nicola/vj/media/2010/mary[0].mp4}"
EFFECT="${2:-gleffects_heat}"
DURATION="${3:-15}"

# Required environment for zero-copy DMA_DRM import on Lima (Mali-400) under X11.
# GStreamer defaults to GLX on X11, which cannot import dmabuf; EGL + GLES2 is mandatory.
export DISPLAY="${DISPLAY:-:0}"
export XAUTHORITY="${XAUTHORITY:-/home/nicola/.Xauthority}"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/tmp/runtime-nicola}"
mkdir -p "$XDG_RUNTIME_DIR"
chmod 700 "$XDG_RUNTIME_DIR" 2>/dev/null || true

export GST_GL_PLATFORM=egl
export GST_GL_API=gles2
export GST_GL_WINDOW=x11

if [ "$EFFECT" = "invert_shader" ]; then
  FRAG='#version 100
precision mediump float;
varying vec2 v_texcoord;
uniform sampler2D tex;
void main() {
    vec4 c = texture2D(tex, v_texcoord);
    gl_FragColor = vec4(1.0 - c.rgb, c.a);
}'
  timeout "$DURATION" gst-launch-1.0 -v \
    filesrc location="$VIDEO" ! qtdemux name=d d.video_0 ! queue ! h264parse ! \
    "video/x-h264,stream-format=byte-stream,alignment=au" ! \
    v4l2slh264dec ! glupload ! glcolorconvert ! \
    glshader fragment="\"$FRAG\"" ! \
    fpsdisplaysink video-sink=glimagesink text-overlay=false sync=true
elif [ "$EFFECT" = "none" ]; then
  timeout "$DURATION" gst-launch-1.0 -v \
    filesrc location="$VIDEO" ! qtdemux name=d d.video_0 ! queue ! h264parse ! \
    "video/x-h264,stream-format=byte-stream,alignment=au" ! \
    v4l2slh264dec ! glupload ! glcolorconvert ! \
    fpsdisplaysink video-sink=glimagesink text-overlay=false sync=true
else
  timeout "$DURATION" gst-launch-1.0 -v \
    filesrc location="$VIDEO" ! qtdemux name=d d.video_0 ! queue ! h264parse ! \
    "video/x-h264,stream-format=byte-stream,alignment=au" ! \
    v4l2slh264dec ! glupload ! glcolorconvert ! "$EFFECT" ! \
    fpsdisplaysink video-sink=glimagesink text-overlay=false sync=true
fi
