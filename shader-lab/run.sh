#!/bin/sh
# Launch Shader Lab on any Linux TV box / SBC with EGL + OpenGL ES 2.0 + X11.
# Example:
#   DISPLAY=:0 ./run.sh

cd "$(dirname "$0")"

export GST_GL_PLATFORM=${GST_GL_PLATFORM:-egl}
export GST_GL_API=${GST_GL_API:-gles2}
export GST_GL_WINDOW=${GST_GL_WINDOW:-x11}
export DISPLAY=${DISPLAY:-:0}
export XAUTHORITY=${XAUTHORITY:-$HOME/.Xauthority}
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/tmp/runtime-$(id -un)}

mkdir -p "$XDG_RUNTIME_DIR"

exec python3 "$(dirname "$0")/shader_lab.py" "$@"
