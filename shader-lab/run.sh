#!/bin/sh
# Avvia Shader Lab sulla box (MX9 4K RK3229, Mali-400/lima).
# Eseguire come utente nicolla con DISPLAY=:0.
# Es: sudo -u nicola env DISPLAY=:0 XAUTHORITY=/home/nicola/.Xauthority \
#        nohup ./run.sh >/tmp/shader-lab.log 2>&1 &

cd "$(dirname "$0")"

export GST_GL_PLATFORM=${GST_GL_PLATFORM:-egl}
export GST_GL_API=${GST_GL_API:-gles2}
export GST_GL_WINDOW=${GST_GL_WINDOW:-x11}
export DISPLAY=${DISPLAY:-:0}
export XAUTHORITY=${XAUTHORITY:-/home/nicola/.Xauthority}
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/tmp/runtime-nicola}

mkdir -p "$XDG_RUNTIME_DIR"

exec python3 "$(dirname "$0")/shader_lab.py" "$@"
