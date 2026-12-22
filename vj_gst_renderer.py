#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
VJ GStreamer Renderer - Mali-400 (Lima) Zero-Copy GPU Acceleration
Uses persistent glvideomixer (2-deck GPU crossfade) + glshader (GLSL ES 1.0) + glimagesink.
Each deck decodes H.264 4:2:0 via v4l2slh264dec (rkvdec HW decode, DMA_DRM NV12) zero-copy into GLMemory.
"""

import ctypes
import gc
import math
import os
import random
import sys
import threading
import time
import weakref

# Mandatory EGL/GLES2 environment for zero-copy DMA_DRM import on Lima (Mali-400) under X11.
# Must be set before Gst.init().
os.environ.setdefault("GST_GL_PLATFORM", "egl")
os.environ.setdefault("GST_GL_API", "gles2")
os.environ.setdefault("GST_GL_WINDOW", "x11")
os.environ.setdefault("DISPLAY", ":0")
os.environ.setdefault("XAUTHORITY", os.path.expanduser("~/.Xauthority"))
_xdg_runtime = os.environ.setdefault("XDG_RUNTIME_DIR", f"/tmp/runtime-{os.environ.get('USER', 'tvj')}")
try:
    os.makedirs(_xdg_runtime, mode=0o700, exist_ok=True)
except OSError:
    pass

import gi
gi.require_version("Gst", "1.0")
from gi.repository import Gst, GObject

Gst.init(None)


def _select_h264_decoder():
    """Pick the best available GStreamer H.264 decoder plugin.

    Honors TVJ_H264_DECODER env override, otherwise probes in order:
      v4l2slh264dec (Rockchip/Allwinner stateless V4L2, zero-copy DMA_DRM)
      -> v4l2h264dec (stateful V4L2 on Raspberry Pi / Amlogic / others)
      -> avdec_h264  (software fallback via FFmpeg/libav)
    """
    override = os.environ.get("TVJ_H264_DECODER", "").strip()
    candidates = [override] if override else []
    candidates += ["v4l2slh264dec", "v4l2h264dec", "avdec_h264"]
    for name in candidates:
        if name and Gst.ElementFactory.find(name) is not None:
            return name
    return candidates[0]


H264_DECODER = _select_h264_decoder()


def _f32(v):
    """Wrap Python float as G_TYPE_FLOAT (gfloat) for GStreamer glshader uniforms."""
    return GObject.Value(GObject.TYPE_FLOAT, float(v))


def _parse_hex_rgb(val, default=(1.0, 0.133, 0.533)):
    """Converte '#rrggbb' in tupla (r, g, b) normalizzata 0.0..1.0."""
    try:
        s = str(val or "").strip().lstrip("#")
        if len(s) == 3:
            s = "".join(ch * 2 for ch in s)
        if len(s) != 6:
            return default
        r = int(s[0:2], 16) / 255.0
        g = int(s[2:4], 16) / 255.0
        b = int(s[4:6], 16) / 255.0
        return (r, g, b)
    except Exception:
        return default
try:
    gi.require_version('GstApp', '1.0')
    from gi.repository import GstApp  # noqa: F401
except Exception:
    pass

# Mapping effect name -> shader file
EFFECT_SHADERS = {
    "none":      "passthrough.frag",
    "hue":       "hue.frag",
    "edge":      "edge.frag",
    "invert":    "invert.frag",
    "saturate":  "saturate.frag",
    "glitch":    "glitch.frag",
    "pixelate":  "pixelate.frag",
    "vignette":  "vignette.frag",
    "mirror":    "mirror.frag",
    "kaleido":   "kaleido.frag",
    "posterize": "posterize.frag",
    "chroma":    "chroma.frag",
    "glow":      "passthrough.frag",
    "gradient":  "passthrough.frag",
}

GLSL_DIR = os.environ.get(
    "TVJ_GLSL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "glsl"),
)

UBER_EFFECT_KEYS = (
    "mirror", "kaleido", "pixelate", "glitch",
    "chroma", "edge", "hue", "saturate",
    "posterize", "invert", "vignette", "glow",
)

# Dynamic branchless Mali-400 (Lima) GLSL ES 1.0 Uber-Shader builder:
# Compiles ONLY the active effects into 1 compact GPU pass (stays well inside Mali-400 PP register limits).
def build_uber_shader(active_keys):
    keys = [k for k in UBER_EFFECT_KEYS if k in active_keys]
    if not keys:
        return (
            "#version 100\n"
            "precision mediump float;\n"
            "varying mediump vec2 v_texcoord;\n"
            "uniform sampler2D tex;\n"
            "void main() {\n"
            "    gl_FragColor = texture2D(tex, v_texcoord);\n"
            "}\n"
        )
    lines = [
        "#version 100",
        "precision mediump float;",
        "varying mediump vec2 v_texcoord;",
        "uniform sampler2D tex;",
    ]
    if "glitch" in keys or "hue" in keys:
        lines.append("uniform mediump float u_time;")
    for k in keys:
        lines.append(f"uniform mediump float u_{k};")
    lines.append("void main() {")
    lines.append("    mediump vec2 uv = v_texcoord;")

    # 1. UV geometry & distortion (mirror is post-sample symmetric blend)
    if "kaleido" in keys:
        lines.append("    mediump vec2 kp = abs(uv - vec2(0.5, 0.5));")
        lines.append("    mediump float ksw = step(kp.x, kp.y);")
        lines.append("    kp = mix(kp, kp.yx, ksw);")
        lines.append("    uv = clamp(kp / (1.0 + 0.35 * u_kaleido) + vec2(0.5, 0.5), 0.0, 1.0);")
    if "pixelate" in keys:
        lines.append("    mediump float pblk = mix(140.0, 22.0, clamp(u_pixelate, 0.0, 1.0));")
        lines.append("    mediump vec2 pgrid = vec2(pblk, pblk * 0.5625);")
        lines.append("    uv = (floor(uv * pgrid) + vec2(0.5, 0.5)) / pgrid;")
    if "glitch" in keys:
        lines.append("    mediump float gband = floor(uv.y * 26.0);")
        lines.append("    mediump float grnd = sin(gband * 12.9898 + floor(u_time * 12.0) * 78.233);")
        lines.append("    mediump float gmask = step(1.0 - 0.45 * clamp(u_glitch, 0.0, 1.0), abs(grnd));")
        lines.append("    uv.x = fract(uv.x + grnd * 0.14 * u_glitch * gmask);")

    # 2. Texture sampling
    lines.append("    mediump vec3 col = texture2D(tex, uv).rgb;")
    if "chroma" in keys:
        lines.append("    mediump float coff = 0.025 * u_chroma;")
        lines.append("    col.r = texture2D(tex, vec2(clamp(uv.x + coff, 0.0, 1.0), uv.y)).r;")
        lines.append("    col.b = texture2D(tex, vec2(clamp(uv.x - coff, 0.0, 1.0), uv.y)).b;")
    if "edge" in keys:
        lines.append("    mediump vec2 ets = vec2(1.0 / 320.0, 1.0 / 180.0);")
        lines.append("    mediump float el0 = dot(col, vec3(0.299, 0.587, 0.114));")
        lines.append("    mediump float elx = dot(texture2D(tex, clamp(uv + vec2(ets.x, 0.0), 0.0, 1.0)).rgb, vec3(0.299, 0.587, 0.114));")
        lines.append("    mediump float ely = dot(texture2D(tex, clamp(uv + vec2(0.0, ets.y), 0.0, 1.0)).rgb, vec3(0.299, 0.587, 0.114));")
        lines.append("    mediump float emag = clamp((abs(elx - el0) + abs(ely - el0)) * 5.0, 0.0, 1.0);")
        lines.append("    col = mix(col, vec3(emag), clamp(u_edge, 0.0, 1.0));")
    if "mirror" in keys:
        lines.append("    mediump vec2 mfuv = vec2(1.0 - uv.x, mix(uv.y, 1.0 - uv.y, step(0.6, u_mirror)));")
        lines.append("    mediump vec3 mflip = texture2D(tex, clamp(mfuv, 0.0, 1.0)).rgb;")
        lines.append("    col = mix(col, (col + mflip) * 0.5, clamp(u_mirror, 0.0, 1.0));")
    if "glow" in keys:
        lines.append("    mediump float gamt = clamp(u_glow, 0.0, 1.2);")
        lines.append("    mediump vec2 goff = vec2(0.012, 0.018) * (0.5 + gamt);")
        lines.append("    mediump vec3 gblur = (texture2D(tex, clamp(uv + vec2(goff.x, 0.0), 0.0, 1.0)).rgb + texture2D(tex, clamp(uv - vec2(goff.x, 0.0), 0.0, 1.0)).rgb + texture2D(tex, clamp(uv + vec2(0.0, goff.y), 0.0, 1.0)).rgb + texture2D(tex, clamp(uv - vec2(0.0, goff.y), 0.0, 1.0)).rgb) * 0.25;")
        lines.append("    mediump vec3 gbr = clamp(max(gblur - vec3(0.45), vec3(0.0)) * 2.0 * gamt, 0.0, 1.0);")
        lines.append("    col = 1.0 - (1.0 - col) * (1.0 - gbr);")

    # 3. Color & post-processing (pure ALU, 0 extra texture fetches)
    if "hue" in keys:
        lines.append("    mediump float hang = (u_hue * 6.28318) + u_time * 0.6;")
        lines.append("    mediump float hcs = cos(hang);")
        lines.append("    mediump float hsn = sin(hang);")
        lines.append("    mediump vec3 hk = vec3(0.57735, 0.57735, 0.57735);")
        lines.append("    col = clamp(col * hcs + cross(hk, col) * hsn + hk * dot(hk, col) * (1.0 - hcs), 0.0, 1.0);")
    if "saturate" in keys:
        lines.append("    mediump float sluma = dot(col, vec3(0.299, 0.587, 0.114));")
        lines.append("    col = clamp(mix(vec3(sluma), col, 1.0 + u_saturate * 2.2), 0.0, 1.0);")
    if "posterize" in keys:
        lines.append("    mediump float plv = mix(14.0, 3.0, clamp(u_posterize, 0.0, 1.0));")
        lines.append("    col = floor(col * plv + 0.5) / plv;")
    if "invert" in keys:
        lines.append("    col = mix(col, vec3(1.0) - col, clamp(u_invert, 0.0, 1.0));")
    if "vignette" in keys:
        lines.append("    mediump float vd = length((v_texcoord - vec2(0.5, 0.5)) * vec2(1.2, 1.0));")
        lines.append("    mediump float vig = clamp(1.0 - smoothstep(0.28, 0.78, vd) * clamp(u_vignette, 0.0, 2.0) * 0.9, 0.0, 1.0);")
        lines.append("    col *= vig;")

    lines.append("    gl_FragColor = vec4(col, 1.0);")
    lines.append("}")
    return "\n".join(lines) + "\n"

# Inline GLSL ES 1.0 (#version 100) fragment shaders for the 224x126 GPU camera deck (Mali-400 / Lima)
CAMERA_OVERLAY_SHADERS = {
    "alpha": (
        "#version 100\n"
        "precision mediump float;\n"
        "varying mediump vec2 v_texcoord;\n"
        "uniform sampler2D tex;\n"
        "void main() {\n"
        "    gl_FragColor = texture2D(tex, v_texcoord);\n"
        "}\n"
    ),
    "luma": (
        "#version 100\n"
        "precision mediump float;\n"
        "varying mediump vec2 v_texcoord;\n"
        "uniform sampler2D tex;\n"
        "uniform mediump float u_thresh;\n"
        "void main() {\n"
        "    mediump vec4 c = texture2D(tex, v_texcoord);\n"
        "    mediump float luma = dot(c.rgb, vec3(0.299, 0.587, 0.114));\n"
        "    mediump float a = smoothstep(u_thresh - 0.08, u_thresh + 0.08, luma);\n"
        "    gl_FragColor = vec4(c.rgb, a);\n"
        "}\n"
    ),
    "thresh": (
        "#version 100\n"
        "precision mediump float;\n"
        "varying mediump vec2 v_texcoord;\n"
        "uniform sampler2D tex;\n"
        "uniform mediump float u_thresh;\n"
        "void main() {\n"
        "    mediump vec4 c = texture2D(tex, v_texcoord);\n"
        "    mediump float luma = dot(c.rgb, vec3(0.299, 0.587, 0.114));\n"
        "    mediump float m = step(u_thresh, luma);\n"
        "    gl_FragColor = vec4(vec3(m), m);\n"
        "}\n"
    ),
    "xor": (
        "#version 100\n"
        "precision mediump float;\n"
        "varying mediump vec2 v_texcoord;\n"
        "uniform sampler2D tex;\n"
        "uniform mediump float u_thresh;\n"
        "void main() {\n"
        "    mediump vec4 c = texture2D(tex, v_texcoord);\n"
        "    mediump float luma = dot(c.rgb, vec3(0.299, 0.587, 0.114));\n"
        "    mediump float m = smoothstep(u_thresh - 0.12, u_thresh + 0.12, luma);\n"
        "    gl_FragColor = vec4(c.rgb * m, 1.0);\n"
        "}\n"
    ),
    "invert": (
        "#version 100\n"
        "precision mediump float;\n"
        "varying mediump vec2 v_texcoord;\n"
        "uniform sampler2D tex;\n"
        "uniform mediump float u_thresh;\n"
        "void main() {\n"
        "    mediump vec4 c = texture2D(tex, v_texcoord);\n"
        "    mediump float luma = dot(c.rgb, vec3(0.299, 0.587, 0.114));\n"
        "    mediump float a = smoothstep(u_thresh - 0.10, u_thresh + 0.10, luma);\n"
        "    gl_FragColor = vec4(vec3(1.0) - c.rgb, a);\n"
        "}\n"
    ),
    "diff": (
        "#version 100\n"
        "precision mediump float;\n"
        "varying mediump vec2 v_texcoord;\n"
        "uniform sampler2D tex;\n"
        "uniform mediump float u_thresh;\n"
        "void main() {\n"
        "    mediump vec4 c = texture2D(tex, v_texcoord);\n"
        "    mediump float luma = dot(c.rgb, vec3(0.299, 0.587, 0.114));\n"
        "    mediump float a = smoothstep(u_thresh - 0.10, u_thresh + 0.10, luma);\n"
        "    gl_FragColor = vec4(c.rgb, a);\n"
        "}\n"
    ),
}


CAMERA_BLEND_MODES = {
    "alpha": 0,
    "luma": 1,
    "thresh": 2,
    "xor": 3,
    "invert": 4,
    "diff": 5,
}

CAMERA_OVERLAY_UNIFORM_SHADER = """#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform float u_mode;
uniform float u_thresh;
void main() {
    vec4 c = texture2D(tex, v_texcoord);
    float luma = dot(c.rgb, vec3(0.299, 0.587, 0.114));
    if (u_mode < 0.5) {
        gl_FragColor = vec4(c.rgb, 1.0);
    } else if (u_mode < 1.5) {
        float a = smoothstep(u_thresh - 0.12, u_thresh + 0.12, luma);
        gl_FragColor = vec4(c.rgb, a);
    } else if (u_mode < 2.5) {
        float m = step(u_thresh, luma);
        gl_FragColor = vec4(vec3(m), m);
    } else if (u_mode < 3.5) {
        float m = smoothstep(u_thresh - 0.12, u_thresh + 0.12, luma);
        gl_FragColor = vec4(c.rgb * m, 1.0);
    } else if (u_mode < 4.5) {
        float a = smoothstep(u_thresh - 0.10, u_thresh + 0.10, luma);
        gl_FragColor = vec4(vec3(1.0) - c.rgb, a);
    } else {
        float a = smoothstep(u_thresh - 0.10, u_thresh + 0.10, luma);
        gl_FragColor = vec4(c.rgb, a);
    }
}
"""

GEOM_EFFECT_MODES = {
    "mirror": 1,
    "kaleido": 2,
    "pixelate": 3,
    "glitch": 4,
    "chroma": 5,
    "edge": 6,
}

COLOR_EFFECT_MODES = {
    "invert": 1,
    "posterize": 2,
    "saturate": 3,
    "hue": 4,
    "vignette": 5,
    "gradient": 6,
    "glow": 7,
}

FX_GEOM_SHADER = """#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform float u_mode;
uniform float u_amt;
uniform float u_time;
float _h(float x) {
    float p = fract(x * 0.1731);
    return fract(p * (p + 7.13) * 11.37);
}
void main() {
    vec2 uv = v_texcoord;
    float gmask = 0.0;
    float grgb = 0.0;
    float gflash = 0.0;
    float gscan = 0.0;
    if (u_mode > 0.5 && u_mode < 1.5) {
        uv.x = 0.5 - abs(uv.x - 0.5);
    } else if (u_mode > 1.5 && u_mode < 2.5) {
        vec2 p = uv - 0.5;
        float r = length(p);
        float a = mod(atan(p.y, p.x), 1.0472);
        a = abs(a - 0.5236);
        uv = clamp(vec2(cos(a), sin(a)) * r + 0.5, 0.0, 1.0);
    } else if (u_mode > 2.5 && u_mode < 3.5) {
        float b = mix(80.0, 14.0, clamp(u_amt, 0.0, 1.0));
        uv = floor(uv * b) / b;
    } else if (u_mode > 3.5 && u_mode < 4.5) {
        float a = clamp(u_amt, 0.0, 1.2);
        float t = u_time;
        float row = floor(uv.y * 12.0);
        float fine = floor(uv.y * 38.0);
        float cell = floor(uv.x * 6.0) + floor(uv.y * 8.0) * 7.0;
        float rb = _h(row * 1.91 + t * 17.3);
        float rf = _h(fine * 2.37 + t * 29.1);
        float rc = _h(cell * 3.11 + t * 13.7);
        float thr = mix(0.86, 0.28, clamp(a, 0.0, 1.0));
        gmask = step(thr, rb);
        float fmask = step(thr + 0.08, rf);
        float bmask = step(thr + 0.22, rc);
        float shift = ((rb - 0.5) * 0.52 * gmask + (rf - 0.5) * 0.24 * fmask + (rc - 0.5) * 0.18 * bmask) * a;
        float vslip = (rf - 0.5) * 0.08 * gmask * step(0.68, rb) * a;
        uv.x = fract(uv.x + shift);
        uv.y = clamp(uv.y + vslip, 0.0, 1.0);
        grgb = (0.012 + 0.045 * max(gmask, fmask)) * a;
        gflash = step(0.92, rb) * clamp(a, 0.0, 1.0);
        gscan = step(0.5, fract(v_texcoord.y * 90.0)) * 0.22 * a;
    }
    vec4 col = texture2D(tex, uv);
    if (u_mode > 3.5 && u_mode < 4.5) {
        col.r = texture2D(tex, vec2(fract(uv.x + grgb), uv.y)).r;
        col.b = texture2D(tex, vec2(fract(uv.x - grgb), uv.y)).b;
        col.rgb = mix(col.rgb, vec3(1.0) - col.rgb, gflash * 0.85);
        col.rgb *= (1.0 - gscan);
    } else if (u_mode > 4.5 && u_mode < 5.5) {
        float o = 0.015 * u_amt;
        col.r = texture2D(tex, clamp(uv + vec2(o, 0.0), 0.0, 1.0)).r;
        col.b = texture2D(tex, clamp(uv - vec2(o, 0.0), 0.0, 1.0)).b;
    } else if (u_mode > 5.5) {
        vec3 dx = abs(col.rgb - texture2D(tex, clamp(uv + vec2(0.004, 0.0), 0.0, 1.0)).rgb);
        vec3 dy = abs(col.rgb - texture2D(tex, clamp(uv + vec2(0.0, 0.006), 0.0, 1.0)).rgb);
        float e = clamp((dx.r + dx.g + dx.b + dy.r + dy.g + dy.b) * (1.2 + u_amt * 2.5), 0.0, 1.0);
        col.rgb = mix(col.rgb, vec3(e), clamp(u_amt, 0.0, 1.0));
    }
    gl_FragColor = col;
}
"""

FX_COLOR_SHADER = """#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform float u_inv;
uniform float u_post;
uniform float u_sat;
uniform float u_hue;
uniform float u_hcos;
uniform float u_hsin;
uniform float u_vig;
uniform float u_glow;
uniform float u_grad;
uniform float u_gr;
uniform float u_gg;
uniform float u_gb;
void main() {
    vec4 col = texture2D(tex, v_texcoord);
    vec3 c = col.rgb;
    c = mix(c, vec3(1.0) - c, clamp(u_inv, 0.0, 1.0));
    float lv = mix(12.0, 3.0, clamp(u_post, 0.0, 1.0));
    c = mix(c, floor(c * lv + 0.5) / lv, step(0.01, u_post));
    float g = dot(c, vec3(0.299, 0.587, 0.114));
    c = clamp(mix(vec3(g), c, 1.0 + clamp(u_sat, 0.0, 1.2) * 2.0), 0.0, 1.0);
    vec3 k = vec3(0.57735);
    vec3 hr = clamp(c * u_hcos + cross(k, c) * u_hsin + k * dot(k, c) * (1.0 - u_hcos), 0.0, 1.0);
    c = mix(c, hr, step(0.01, u_hue));
    float lg = dot(c, vec3(0.299, 0.587, 0.114));
    c = mix(c, vec3(u_gr, u_gg, u_gb) * lg, clamp(u_grad, 0.0, 1.0));
    if (u_glow > 0.01) {
        float ga = clamp(u_glow, 0.0, 1.2);
        vec2 goff = vec2(0.010, 0.016) * (0.5 + ga);
        vec3 gblur = (texture2D(tex, clamp(v_texcoord + vec2(goff.x, 0.0), 0.0, 1.0)).rgb + texture2D(tex, clamp(v_texcoord - vec2(goff.x, 0.0), 0.0, 1.0)).rgb + texture2D(tex, clamp(v_texcoord + vec2(0.0, goff.y), 0.0, 1.0)).rgb + texture2D(tex, clamp(v_texcoord - vec2(0.0, goff.y), 0.0, 1.0)).rgb) * 0.25;
        vec3 gbr = clamp(max(gblur - vec3(0.55), vec3(0.0)) * 1.0 * ga, 0.0, 1.0);
        c = 1.0 - (1.0 - c) * (1.0 - gbr);
    }
    float d = length(v_texcoord - 0.5) * 1.414;
    float vf = clamp(1.0 - d * d * (0.5 + clamp(u_vig, 0.0, 2.0) * 1.35), 0.0, 1.0);
    c = mix(c, c * vf, step(0.01, u_vig));
    gl_FragColor = vec4(c, col.a);
}
"""

# Fused version of FX_GEOM_SHADER + FX_COLOR_SHADER.  The 640x360 frame is
# large enough that an additional full-screen GL pass costs a measurable
# amount on Mali-400; keeping both stages in one shader halves those passes.
# Geometry effects keep their existing branch-based implementation (verified
# on Lima); color effects remain branchless to avoid the PPIR compiler issue.
FX_WARP_VERTEX = """#version 100
precision mediump float;
attribute vec4 a_position;
attribute vec2 a_texcoord;
varying mediump vec2 v_texcoord;
uniform float u_warp;
uniform float u_h0; uniform float u_h1; uniform float u_h2;
uniform float u_h3; uniform float u_h4; uniform float u_h5;
uniform float u_h6; uniform float u_h7;
void main() {
    if (u_warp > 0.5) {
        // GL vertex coordinates are bottom-up; convert to the UI's top-down Y.
        vec2 sourceUv = vec2(a_texcoord.x, 1.0 - a_texcoord.y);
        // Keep the source image upright while the quad is projectively moved.
        v_texcoord = sourceUv;
        float den = u_h6 * sourceUv.x + u_h7 * sourceUv.y + 1.0;
        vec2 dstUv = vec2((u_h0 * sourceUv.x + u_h1 * sourceUv.y + u_h2) / den,
                          (u_h3 * sourceUv.x + u_h4 * sourceUv.y + u_h5) / den);
        vec2 dstNdc = vec2(dstUv.x * 2.0 - 1.0, dstUv.y * 2.0 - 1.0);
        gl_Position = vec4(dstNdc * den, a_position.z, den);
    } else {
        v_texcoord = a_texcoord;
        gl_Position = a_position;
    }
}
"""

FX_COMBINED_SHADER = """#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform float u_mode;
uniform float u_amt;
uniform float u_time;
uniform float u_inv;
uniform float u_post;
uniform float u_sat;
uniform float u_hue;
uniform float u_hcos;
uniform float u_hsin;
uniform float u_vig;
uniform float u_glow;
uniform float u_grad;
uniform float u_gr;
uniform float u_gg;
uniform float u_gb;
uniform float u_mirror_y;
uniform float u_kaleido_sectors;
uniform float u_pixelate_blocks;
uniform float u_glitch_speed;
uniform float u_chroma_shift;
uniform float u_post_levels;
uniform float u_edge_threshold;
uniform float u_edge_gain;
uniform float u_edge_blend;
uniform float u_edge_style;
uniform float u_edge_cr;
uniform float u_edge_cg;
uniform float u_edge_cb;
uniform float u_calibration;
uniform float u_p0x; uniform float u_p0y; uniform float u_p1x; uniform float u_p1y;
uniform float u_p2x; uniform float u_p2y; uniform float u_p3x; uniform float u_p3y;
float _h(float x) {
    float p = fract(x * 0.1731);
    return fract(p * (p + 7.13) * 11.37);
}
void main() {
    vec2 uv = v_texcoord;
    float gmask = 0.0;
    float grgb = 0.0;
    float gflash = 0.0;
    float gscan = 0.0;
    if (u_mode > 1.5 && u_mode < 2.5) {
        vec2 p = uv - 0.5;
        float r = length(p);
        float wedge = 6.28318 / clamp(u_kaleido_sectors, 3.0, 12.0);
        float a = mod(atan(p.y, p.x), wedge);
        a = abs(a - wedge * 0.5);
        r *= mix(1.0, 1.22, clamp(u_amt, 0.0, 1.0));
        uv = clamp(vec2(cos(a), sin(a)) * r + 0.5, 0.0, 1.0);
    } else if (u_mode > 2.5 && u_mode < 3.5) {
        float b = mix(clamp(u_pixelate_blocks, 8.0, 100.0), 6.0, clamp(u_amt, 0.0, 1.0));
        uv = floor(uv * b) / b;
    } else if (u_mode > 3.5 && u_mode < 4.5) {
        float a = clamp(u_amt, 0.0, 1.2);
        float t = u_time * clamp(u_glitch_speed, 0.25, 3.0); // fused glitch
        float row = floor(uv.y * 12.0);
        float fine = floor(uv.y * 38.0);
        float cell = floor(uv.x * 6.0) + floor(uv.y * 8.0) * 7.0;
        float rb = _h(row * 1.91 + t * 17.3);
        float rf = _h(fine * 2.37 + t * 29.1);
        float rc = _h(cell * 3.11 + t * 13.7);
        float thr = mix(0.86, 0.28, clamp(a, 0.0, 1.0));
        gmask = step(thr, rb);
        float fmask = step(thr + 0.08, rf);
        float bmask = step(thr + 0.22, rc);
        float shift = ((rb - 0.5) * 0.52 * gmask + (rf - 0.5) * 0.24 * fmask + (rc - 0.5) * 0.18 * bmask) * a;
        float vslip = (rf - 0.5) * 0.08 * gmask * step(0.68, rb) * a;
        uv.x = fract(uv.x + shift);
        uv.y = clamp(uv.y + vslip, 0.0, 1.0);
        grgb = (0.012 + 0.045 * max(gmask, fmask)) * a;
        gflash = step(0.92, rb) * clamp(a, 0.0, 1.0);
        gscan = step(0.5, fract(v_texcoord.y * 90.0)) * 0.22 * a;
    }
    vec4 col = texture2D(tex, uv);
    if (u_mode > 0.5 && u_mode < 1.5) {
        vec2 fuv = vec2(1.0 - uv.x, mix(uv.y, 1.0 - uv.y, u_mirror_y));
        vec3 flipped = texture2D(tex, clamp(fuv, 0.0, 1.0)).rgb;
        col.rgb = mix(col.rgb, (col.rgb + flipped) * 0.5, clamp(u_amt, 0.0, 1.0));
    } else if (u_mode > 3.5 && u_mode < 4.5) {
        col.r = texture2D(tex, vec2(fract(uv.x + grgb), uv.y)).r;
        col.b = texture2D(tex, vec2(fract(uv.x - grgb), uv.y)).b;
        col.rgb = mix(col.rgb, vec3(1.0) - col.rgb, gflash * 0.85);
        col.rgb *= (1.0 - gscan);
    } else if (u_mode > 4.5 && u_mode < 5.5) {
        float o = 0.015 * u_amt * clamp(u_chroma_shift, 0.1, 2.0);
        col.r = texture2D(tex, clamp(uv + vec2(o, 0.0), 0.0, 1.0)).r;
        col.b = texture2D(tex, clamp(uv - vec2(o, 0.0), 0.0, 1.0)).b;
    } else if (u_mode > 5.5) {
        float l0 = dot(col.rgb, vec3(0.299, 0.587, 0.114));
        float lx = dot(texture2D(tex, clamp(uv + vec2(0.004, 0.0), 0.0, 1.0)).rgb, vec3(0.299, 0.587, 0.114));
        float ly = dot(texture2D(tex, clamp(uv + vec2(0.0, 0.006), 0.0, 1.0)).rgb, vec3(0.299, 0.587, 0.114));
        float em = abs(lx - l0) + abs(ly - l0);
        float e = clamp((em - clamp(u_edge_threshold, 0.0, 0.8)) * clamp(u_edge_gain, 1.0, 20.0), 0.0, 1.0);
        float tint = step(0.5, u_edge_style);
        float neon = step(1.5, u_edge_style);
        vec3 line = mix(vec3(1.0), vec3(u_edge_cr, u_edge_cg, u_edge_cb), tint);
        vec3 base = mix(col.rgb, vec3(0.0), neon);
        float blend = clamp(u_amt * u_edge_blend, 0.0, 1.0);
        col.rgb = mix(base, line * e, blend);
    }
    vec3 c = col.rgb;
    c = mix(c, vec3(1.0) - c, clamp(u_inv, 0.0, 1.0));
    float lv = clamp(u_post_levels, 2.0, 16.0);
    c = mix(c, floor(c * lv + 0.5) / lv, step(0.01, u_post));
    float g = dot(c, vec3(0.299, 0.587, 0.114));
    c = clamp(mix(vec3(g), c, 1.0 + clamp(u_sat, 0.0, 1.2) * 2.0), 0.0, 1.0);
    vec3 k = vec3(0.57735);
    vec3 hr = clamp(c * u_hcos + cross(k, c) * u_hsin + k * dot(k, c) * (1.0 - u_hcos), 0.0, 1.0);
    c = mix(c, hr, step(0.01, u_hue));
    float lg = dot(c, vec3(0.299, 0.587, 0.114));
    c = mix(c, vec3(u_gr, u_gg, u_gb) * lg, clamp(u_grad, 0.0, 1.0));
    if (u_glow > 0.01) {
        float ga = clamp(u_glow, 0.0, 1.2);
        vec2 goff = vec2(0.012, 0.018) * (0.5 + ga);
        vec3 gblur = (texture2D(tex, clamp(uv + vec2(goff.x, 0.0), 0.0, 1.0)).rgb + texture2D(tex, clamp(uv - vec2(goff.x, 0.0), 0.0, 1.0)).rgb + texture2D(tex, clamp(uv + vec2(0.0, goff.y), 0.0, 1.0)).rgb + texture2D(tex, clamp(uv - vec2(0.0, goff.y), 0.0, 1.0)).rgb) * 0.25;
        vec3 gbr = clamp(max(gblur - vec3(0.45), vec3(0.0)) * 2.0 * ga, 0.0, 1.0);
        c = 1.0 - (1.0 - c) * (1.0 - gbr);
    }
    float d = length(v_texcoord - 0.5) * 1.414;
    float vf = clamp(1.0 - d * d * (0.5 + clamp(u_vig, 0.0, 2.0) * 1.35), 0.0, 1.0);
    c = mix(c, c * vf, step(0.01, u_vig));
    vec2 gridPos = v_texcoord * 10.0;
    vec2 gridDist = abs(fract(gridPos) - 0.5);
    float gridLine = 1.0 - step(0.018, min(gridDist.x, gridDist.y));
    float border = step(v_texcoord.x, 0.004) + step(0.996, v_texcoord.x) + step(v_texcoord.y, 0.008) + step(0.992, v_texcoord.y);
    float guide = clamp(max(gridLine * 0.45, border), 0.0, 0.85) * u_calibration;
    vec3 outColor = mix(c, vec3(0.2, 1.0, 0.55), guide);
    gl_FragColor = vec4(outColor, max(col.a, guide));
}
"""


class GStreamerRenderer:
    """Renderer video accelerato via GStreamer + rkvdec + Mali-400 (Lima EGL zero-copy) con crossfade 2-deck."""

    def __init__(self, settings, on_frame_end=None, on_error=None):
        self.settings = settings or {}
        self.on_frame_end = on_frame_end
        self.on_error = on_error

        self.pipeline = None
        self.mixer = None
        self.glshader = None
        self.glshader_color = None
        self._fused_shader = False
        self.sink = None
        self._gl_display_ctx = None
        self._probes = []
        self._x11_dpy = None
        self._x11_xid = 0
        self._libx11 = None
        self._libgstvideo = None

        self._slots = []
        self._active_slot = 0
        self._active_deck = None
        self._outgoing_deck = None
        self._deck_seq = 0
        self._pipe_switches = 0
        self._xfade_start = 0.0
        self._xfade_dur = 0.0
        self._xfade_waiting_seek = False
        self._xfade_waiting_preroll = False
        self._xfade_pending_cut = False
        self._xfade_preroll_warned = False
        self._xfade_preroll_warned = False
        self._single_pending_seek = False
        self._single_started_at = 0.0
        self._seek_anchor_fraction = None
        self._seek_anchor_path = None
        self._last_seek_t = 0.0
        self._bg_null_thread = None
        self._camera_bin = None
        self._camera_src = None
        self._camera_shader = None
        self._camera_gpad = None
        self._camera_mpad = None
        self._camera_mode = None
        self._camera_blend = "alpha"
        self._camera_thresh = 0.35
        self._cam_pipe_clock = None
        self._cam_base_time = Gst.CLOCK_TIME_NONE
        self._cam_last_frame_id = -1
        self._mixer_last_pts = Gst.CLOCK_TIME_NONE
        self.current_file = None
        self.current_effect = "none"
        self.effect_intensity = 0.7
        self._grad_hex = str(self.settings.get("gradient_color", "#ff2288") or "#ff2288")
        self._grad_rgb = _parse_hex_rgb(self._grad_hex)
        self._last_applied_intensity = None
        self._last_uber_vals = None
        self._last_uber_keys = ()
        self._render_w = 640
        self._render_h = 360
        self._projection_points = self.settings.get("projection_points") or [[0, 0], [1, 0], [0, 1], [1, 1]]
        self._projection_uniforms = self._solve_projection(self._projection_points)
        self._projection_dirty = False
        self._calibration_mode = bool(self.settings.get("projection_calibration", False))
        self.playing = False
        self.paused = False
        self.loop = False  # vj_server controls clip changes by default

        # Real FPS measurement from sink pad buffer probe (zero CPU copy)
        self._fps_lock = threading.Lock()
        self._fps_count = 0
        self._fps_t0 = time.time()
        self._fps_last_buf = 0.0
        self._measured_fps = 0.0
        self._phase = "init"

        self._lock = threading.RLock()

    # ------------------------------------------------------------------ #
    # Shaders & uniforms
    # ------------------------------------------------------------------ #
    @staticmethod
    def _solve_projection(points):
        """Return the source-to-output projective transform for the vertex shader.

        The UI points are output positions for the four source corners, ordered
        top-left, top-right, bottom-left, bottom-right. The vertex shader moves
        each source corner directly to its requested output location.
        """
        try:
            src = ((0., 0.), (1., 0.), (0., 1.), (1., 1.))
            if not isinstance(points, (list, tuple)) or len(points) != 4:
                raise ValueError("four finite projection points required")
            dst = []
            for point in points:
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    raise ValueError("four finite projection points required")
                x, y = float(point[0]), float(point[1])
                if not math.isfinite(x) or not math.isfinite(y):
                    raise ValueError("four finite projection points required")
                dst.append((x, y))

            # Solve source->destination. This makes the UI semantics explicit:
            # moving an image corner inward moves that same corner inward on screen.
            equations = []
            for (u, v), (x, y) in zip(src, dst):
                equations.append([u, v, 1., 0., 0., 0., -x*u, -x*v, x])
                equations.append([0., 0., 0., u, v, 1., -y*u, -y*v, y])
            # Partial-pivot Gauss-Jordan elimination for the 8 unknowns. This
            # runs only when points change and keeps the embedded box dependency-free.
            for col in range(8):
                pivot = max(range(col, 8), key=lambda row: abs(equations[row][col]))
                if abs(equations[pivot][col]) < 1e-10:
                    raise ValueError("degenerate projection transform")
                equations[col], equations[pivot] = equations[pivot], equations[col]
                scale = equations[col][col]
                equations[col] = [value / scale for value in equations[col]]
                for row in range(8):
                    if row == col:
                        continue
                    factor = equations[row][col]
                    if factor:
                        equations[row] = [value - factor * base for value, base in zip(equations[row], equations[col])]
            h = [equations[row][8] for row in range(8)]

            # Validate the perimeter order (TL, TR, BR, BL) used to draw the quad.
            perimeter = (dst[0], dst[1], dst[3], dst[2])
            # Reject crossed/degenerate quads instead of silently turning the
            # projection off or producing a mirrored, apparently reversed warp.
            for i in range(4):
                p0, p1, p2 = perimeter[i], perimeter[(i + 1) % 4], perimeter[(i + 2) % 4]
                e1, e2 = (p1[0] - p0[0], p1[1] - p0[1]), (p2[0] - p1[0], p2[1] - p1[1])
                cross = e1[0] * e2[1] - e1[1] * e2[0]
                if abs(cross) < 1e-6:
                    raise ValueError("projection points must form a convex quad")
                if i and cross * first_cross <= 0:
                    raise ValueError("projection points must keep their corner order")
                if i == 0:
                    first_cross = cross

            # Check the transform at all corners before passing float uniforms to GLSL.
            for (u, v), (x, y) in zip(src, dst):
                den = h[6] * u + h[7] * v + 1.0
                if abs(den) < 1e-8:
                    raise ValueError("projection transform failed corner validation")
                projected = ((h[0] * u + h[1] * v + h[2]) / den,
                             (h[3] * u + h[4] * v + h[5]) / den)
                if max(abs(projected[0] - x), abs(projected[1] - y)) > 1e-5:
                    raise ValueError("projection transform failed corner validation")
            return [float(value) for value in h]
        except Exception as exc:
            print("[GStreamer] Projection homography rejected:", exc, flush=True)
            return [1., 0., 0., 0., 1., 0., 0., 0.]

    def set_projection_points(self, points):
        with self._lock:
            self._projection_points = points
            self._projection_uniforms = self._solve_projection(points)
            # Uniform property changes must be applied on the renderer/poll thread;
            # the web API runs in a separate HTTP worker thread.
            self._projection_dirty = True

    def set_calibration_mode(self, enabled):
        with self._lock:
            self._calibration_mode = bool(enabled)
            self._projection_dirty = True

    def _load_shader_source(self, effect):
        shader_file = EFFECT_SHADERS.get(effect, "passthrough.frag")
        shader_path = os.path.join(GLSL_DIR, shader_file)
        if not os.path.exists(shader_path):
            raise FileNotFoundError(f"Shader non trovato: {shader_path}")
        with open(shader_path, "r", encoding="utf-8") as f:
            return f.read()

    def set_gradient_color(self, hex_color):
        """Aggiorna il colore target del gradient da nero a colore (#rrggbb) in tempo reale."""
        hc = str(hex_color or "#ff2288").strip().lower()
        if not (hc.startswith("#") and len(hc) == 7):
            return
        with self._lock:
            if hc == self._grad_hex:
                return
            self._grad_hex = hc
            self._grad_rgb = _parse_hex_rgb(hc)
            self._apply_uniforms()

    def set_fit_mode(self, mode):
        """Apply contain/cover geometry to the active decks without restarting playback."""
        with self._lock:
            self.settings["fit"] = mode if mode in ("contain", "cover") else "contain"
            for deck in (self._active_deck, self._outgoing_deck):
                if deck and deck.get("mpad") and deck.get("gpad"):
                    try:
                        self._layout_video_pad(deck["mpad"], deck["gpad"].get_current_caps())
                    except Exception as exc:
                        print(f"[GStreamer] Fit update warning: {exc}", flush=True)

    def set_effect_params(self, params):
        """Apply effect-specific controls at runtime without rebuilding the GL pipeline."""
        with self._lock:
            self.settings["effect_params"] = params if isinstance(params, dict) else {}
            self._apply_uniforms()

    def _set_color_uniforms(self, inv=0.0, post=0.0, sat=0.0, hue=0.0, vig=0.0, grad=0.0, glow=0.0):
        if self.glshader_color is None:
            return
        st_c = Gst.Structure.new_empty("uniforms")
        st_c.set_value("u_inv", _f32(inv))
        st_c.set_value("u_post", _f32(post))
        st_c.set_value("u_sat", _f32(sat))
        st_c.set_value("u_hue", _f32(hue))
        ang = float(hue) * 6.2831853
        st_c.set_value("u_hcos", _f32(math.cos(ang)))
        st_c.set_value("u_hsin", _f32(math.sin(ang)))
        st_c.set_value("u_vig", _f32(vig))
        st_c.set_value("u_glow", _f32(glow))
        st_c.set_value("u_grad", _f32(grad))
        gr, gg, gb = self._grad_rgb
        st_c.set_value("u_gr", _f32(gr))
        st_c.set_value("u_gg", _f32(gg))
        st_c.set_value("u_gb", _f32(gb))
        self.glshader_color.set_property("uniforms", st_c)

    def set_effect_uniforms(self, fx_values, t_sec=0.0):
        """Aggiorna gli uniform GPU a caldo, senza ricompilare gli shader."""
        if self.glshader is None and self.glshader_color is None:
            return
        g_mode = 0
        g_amt = 0.0
        for k, m in GEOM_EFFECT_MODES.items():
            v = float(fx_values.get(k, 0.0) or 0.0)
            if v > 0.01 and v >= g_amt:
                g_mode = m
                g_amt = min(1.2, max(0.0, v))
        try:
            if self._fused_shader:
                st = Gst.Structure.new_empty("uniforms")
                st.set_value("u_mode", _f32(g_mode))
                st.set_value("u_amt", _f32(g_amt))
                st.set_value("u_time", _f32(t_sec % 3600.0))
                vals = {
                    "u_inv": min(1.0, max(0.0, float(fx_values.get("invert", 0.0) or 0.0))),
                    "u_post": min(1.0, max(0.0, float(fx_values.get("posterize", 0.0) or 0.0))),
                    "u_sat": min(1.2, max(0.0, float(fx_values.get("saturate", 0.0) or 0.0))),
                    "u_hue": min(1.2, max(0.0, float(fx_values.get("hue", 0.0) or 0.0))),
                    "u_vig": min(2.0, max(0.0, float(fx_values.get("vignette", 0.0) or 0.0))),
                    "u_glow": min(1.2, max(0.0, float(fx_values.get("glow", 0.0) or 0.0))),
                    "u_grad": min(1.0, max(0.0, float(fx_values.get("gradient", 0.0) or 0.0))),
                }
                for key, value in vals.items():
                    st.set_value(key, _f32(value))
                ang = vals["u_hue"] * 6.2831853
                st.set_value("u_hcos", _f32(math.cos(ang)))
                st.set_value("u_hsin", _f32(math.sin(ang)))
                gr, gg, gb = self._grad_rgb
                st.set_value("u_gr", _f32(gr))
                st.set_value("u_gg", _f32(gg))
                st.set_value("u_gb", _f32(gb))
                params = self.settings.get("effect_params") or {}
                mirror = params.get("mirror", {})
                kaleido = params.get("kaleido", {})
                pixelate = params.get("pixelate", {})
                glitch = params.get("glitch", {})
                chroma = params.get("chroma", {})
                posterize = params.get("posterize", {})
                edge = params.get("edge", {})
                edge_color = _parse_hex_rgb(edge.get("color", "#39eaff"), default=(0.224, 0.918, 1.0))
                edge_styles = {"classic": 0.0, "tint": 1.0, "neon": 2.0}
                st.set_value("u_mirror_y", _f32(1.0 if mirror.get("axis") == "xy" else 0.0))
                st.set_value("u_kaleido_sectors", _f32(float(kaleido.get("sectors", 6) or 6)))
                st.set_value("u_pixelate_blocks", _f32(float(pixelate.get("blocks", 36) or 36)))
                st.set_value("u_glitch_speed", _f32(float(glitch.get("speed", 1.0) or 1.0)))
                st.set_value("u_chroma_shift", _f32(float(chroma.get("shift", 1.0) or 1.0)))
                st.set_value("u_post_levels", _f32(float(posterize.get("levels", 6) or 6)))
                st.set_value("u_edge_threshold", _f32(float(edge.get("threshold", 18) or 0) / 100.0 * 0.5))
                st.set_value("u_edge_gain", _f32(float(edge.get("gain", 8) or 8)))
                st.set_value("u_edge_blend", _f32(float(edge.get("blend", 85) or 0) / 100.0))
                st.set_value("u_edge_style", _f32(edge_styles.get(edge.get("style", "classic"), 0.0)))
                st.set_value("u_edge_cr", _f32(edge_color[0]))
                st.set_value("u_edge_cg", _f32(edge_color[1]))
                st.set_value("u_edge_cb", _f32(edge_color[2]))
                corners = self._projection_points or [[0, 0], [1, 0], [0, 1], [1, 1]]
                active = any(abs(float(p[i]) - base) > 0.0001 for p, q in zip(corners, ((0,0),(1,0),(0,1),(1,1))) for i, base in enumerate(q))
                st.set_value("u_warp", _f32(1.0 if active else 0.0))
                st.set_value("u_calibration", _f32(1.0 if self._calibration_mode else 0.0))
                for i, p in enumerate(corners):
                    st.set_value("u_p%dx" % i, _f32(float(p[0])))
                    st.set_value("u_p%dy" % i, _f32(float(p[1])))
                for i, value in enumerate(self._projection_uniforms): st.set_value("u_h%d" % i, _f32(value))
                _seen = set()
                for _sh in (self.glshader,
                            self._active_deck.get("shader") if self._active_deck else None,
                            self._outgoing_deck.get("shader") if self._outgoing_deck else None):
                    if _sh is not None and id(_sh) not in _seen:
                        _seen.add(id(_sh))
                        _sh.set_property("uniforms", st)
                return
            if self.glshader is not None:
                st_g = Gst.Structure.new_empty("uniforms")
                st_g.set_value("u_mode", _f32(g_mode))
                st_g.set_value("u_amt", _f32(g_amt))
                st_g.set_value("u_time", _f32(t_sec % 3600.0))
                self.glshader.set_property("uniforms", st_g)
            self._set_color_uniforms(
                inv=min(1.0, max(0.0, float(fx_values.get("invert", 0.0) or 0.0))),
                post=min(1.0, max(0.0, float(fx_values.get("posterize", 0.0) or 0.0))),
                sat=min(1.2, max(0.0, float(fx_values.get("saturate", 0.0) or 0.0))),
                hue=min(1.2, max(0.0, float(fx_values.get("hue", 0.0) or 0.0))),
                vig=min(2.0, max(0.0, float(fx_values.get("vignette", 0.0) or 0.0))),
                glow=min(1.2, max(0.0, float(fx_values.get("glow", 0.0) or 0.0))),
                grad=min(1.0, max(0.0, float(fx_values.get("gradient", 0.0) or 0.0))),
            )
        except Exception as e:
            print(f"[GStreamer] Warning setting uber uniforms: {e}", flush=True)

    def _apply_uniforms(self):
        """Imposta gli uniform con G_TYPE_FLOAT senza ricompilare gli shader."""
        if self._fused_shader:
            inten = float(self.effect_intensity)
            self.set_effect_uniforms({self.current_effect: inten},
                                     t_sec=(int(time.monotonic() * 12.5) * 0.6180339887) % 1.0)
            self._last_applied_intensity = inten
            return
        inten = float(self.effect_intensity)
        fx = self.current_effect
        g_mode = GEOM_EFFECT_MODES.get(fx, 0)
        t_sec = (int(time.monotonic() * 12.5) * 0.6180339887) % 1.0
        try:
            if self.glshader is not None:
                st_g = Gst.Structure.new_empty("uniforms")
                st_g.set_value("u_mode", _f32(g_mode))
                st_g.set_value("u_amt", _f32(inten))
                st_g.set_value("u_time", _f32(t_sec))
                self.glshader.set_property("uniforms", st_g)
            self._set_color_uniforms(
                inv=inten if fx == "invert" else 0.0,
                post=inten if fx == "posterize" else 0.0,
                sat=inten if fx == "saturate" else 0.0,
                hue=inten if fx == "hue" else 0.0,
                vig=inten if fx == "vignette" else 0.0,
                glow=inten if fx == "glow" else 0.0,
                grad=inten if fx == "gradient" else 0.0,
            )
            self._last_applied_intensity = inten
        except Exception as e:
            print(f"[GStreamer] Warning setting uniforms: {e}", flush=True)

    # ------------------------------------------------------------------ #
    # Pipeline & deck helpers
    # ------------------------------------------------------------------ #
    def _on_sink_buffer(self, _pad, _info):
        now = time.time()
        with self._fps_lock:
            self._fps_count += 1
            self._fps_last_buf = now
            dt = now - self._fps_t0
            if dt >= 0.5:
                self._measured_fps = self._fps_count / dt
                self._fps_count = 0
                self._fps_t0 = now
        return Gst.PadProbeReturn.OK

    def get_fps(self):
        """Ritorna gli FPS reali misurati sul sink pad senza alcuna copia CPU."""
        if not self.playing or self.paused:
            return 0.0
        now = time.time()
        with self._fps_lock:
            if self._fps_last_buf > 0 and (now - self._fps_last_buf) > 1.5:
                return 0.0
            return round(float(self._measured_fps), 1)

    def _is_mix_mode(self):
        return str(self.settings.get("crossfade_mode", "smooth") or "smooth") == "mix"

    def _play_single(self, video_path, random_start=False):
        """Avvia la pipeline diretta single-deck zero-copy (massima fluidità nativa su Mali-400)."""
        self.stop()
        escaped_path = video_path.replace("\\", "\\\\").replace('"', '\\"')
        desc = (
            f'filesrc location="{escaped_path}" '
            f"! qtdemux name=d d.video_0 "
            f"! queue max-size-buffers=30 max-size-time=0 "
            f"! h264parse "
            f"! video/x-h264,stream-format=byte-stream,alignment=au "
            f"! {H264_DECODER} "
            f"! glupload "
            f"! glcolorconvert "
            f"! glshader name=fx "
            f"! glimagesink name=sink force-aspect-ratio=true sync=true qos=true"
        )
        try:
            pipe = Gst.parse_launch(desc)
            self.pipeline = pipe
            self.mixer = None
            self.glshader = pipe.get_by_name("fx")
            self.glshader_color = None
            self._fused_shader = True
            self.sink = pipe.get_by_name("sink")
            if self.glshader:
                # The single-deck path also uses the fused shader. This avoids
                # effect-specific full-frame shader variants and keeps its GPU
                # work bounded to one pass with a compact edge kernel.
                self.glshader.set_property("vertex", FX_WARP_VERTEX)
                self.glshader.set_property("fragment", FX_COMBINED_SHADER)
                self._apply_uniforms()
            if self.sink:
                sp = self.sink.get_static_pad("sink")
                if sp:
                    sp.add_probe(Gst.PadProbeType.BUFFER, self._on_sink_buffer)
            with self._fps_lock:
                self._fps_count = 0
                self._fps_t0 = time.time()
                self._fps_last_buf = 0.0
                self._measured_fps = 0.0
            self._phase = f"smooth:playing:{os.path.basename(video_path)}"
            ret = self.pipeline.set_state(Gst.State.PLAYING)
            if ret == Gst.StateChangeReturn.FAILURE:
                print("[GStreamer] Impossibile avviare pipeline single-deck", flush=True)
                self.stop()
                return False
            self.playing = True
            self.paused = False
            self._single_pending_seek = bool(random_start)
            self._single_started_at = time.time()
            print(
                f"[GStreamer] Playing (smooth): {os.path.basename(video_path)} effect={self.current_effect} rand={random_start}",
                flush=True,
            )
            return True
        except Exception as e:
            print(f"[GStreamer] Errore build pipeline single-deck: {e}", flush=True)
            self.stop()
            if self.on_error:
                self.on_error(e, "")
            return False

    # ------------------------------------------------------------------ #
    # Persistent X11 fullscreen window + GstVideoOverlay (zero flicker, zero orphan windows)
    # ------------------------------------------------------------------ #
    def _init_persistent_window(self):
        """Crea UNA sola finestra X11 fullscreen nera persistente per tutta la durata di vj.service."""
        if self._x11_xid:
            return True
        try:
            libx11 = ctypes.CDLL("libX11.so.6")
            libx11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            libx11.XOpenDisplay.restype = ctypes.c_void_p
            libx11.XDefaultScreen.argtypes = [ctypes.c_void_p]
            libx11.XRootWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            libx11.XRootWindow.restype = ctypes.c_ulong
            libx11.XDisplayWidth.argtypes = [ctypes.c_void_p, ctypes.c_int]
            libx11.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
            libx11.XBlackPixel.argtypes = [ctypes.c_void_p, ctypes.c_int]
            libx11.XBlackPixel.restype = ctypes.c_ulong
            libx11.XCreateSimpleWindow.argtypes = [
                ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_ulong, ctypes.c_ulong,
            ]
            libx11.XCreateSimpleWindow.restype = ctypes.c_ulong
            libx11.XMapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            libx11.XFlush.argtypes = [ctypes.c_void_p]
            libx11.XDestroyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            libx11.XCloseDisplay.argtypes = [ctypes.c_void_p]

            class _XSetWindowAttributes(ctypes.Structure):
                _fields_ = [
                    ("background_pixmap", ctypes.c_ulong),
                    ("background_pixel", ctypes.c_ulong),
                    ("border_pixmap", ctypes.c_ulong),
                    ("border_pixel", ctypes.c_ulong),
                    ("bit_gravity", ctypes.c_int),
                    ("win_gravity", ctypes.c_int),
                    ("backing_store", ctypes.c_int),
                    ("backing_planes", ctypes.c_ulong),
                    ("backing_pixel", ctypes.c_ulong),
                    ("save_under", ctypes.c_int),
                    ("event_mask", ctypes.c_long),
                    ("do_not_propagate_mask", ctypes.c_long),
                    ("override_redirect", ctypes.c_int),
                    ("colormap", ctypes.c_ulong),
                    ("cursor", ctypes.c_ulong),
                ]

            libx11.XChangeWindowAttributes.argtypes = [
                ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.POINTER(_XSetWindowAttributes)
            ]

            disp_name = os.environ.get("DISPLAY", ":0").encode("ascii", "ignore")
            dpy = libx11.XOpenDisplay(disp_name)
            if not dpy:
                return False
            scr = libx11.XDefaultScreen(dpy)
            root = libx11.XRootWindow(dpy, scr)
            sw = libx11.XDisplayWidth(dpy, scr)
            sh = libx11.XDisplayHeight(dpy, scr)
            blk = libx11.XBlackPixel(dpy, scr)
            xid = libx11.XCreateSimpleWindow(dpy, root, 0, 0, sw, sh, 0, blk, blk)
            if not xid:
                libx11.XCloseDisplay(dpy)
                return False
            # override_redirect=1 copre anche la barra/pannello WM senza mai interferire con X11FpsOverlay
            attrs = _XSetWindowAttributes()
            attrs.override_redirect = 1
            attrs.background_pixel = blk
            CWBackPixel = 1 << 1
            CWOverrideRedirect = 1 << 9
            libx11.XChangeWindowAttributes(dpy, xid, CWBackPixel | CWOverrideRedirect, ctypes.byref(attrs))
            try:
                libxfixes = ctypes.CDLL("libXfixes.so.3")
                libxfixes.XFixesHideCursor.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
                libxfixes.XFixesHideCursor(dpy, xid)
            except Exception:
                pass
            libx11.XMapWindow(dpy, xid)
            libx11.XFlush(dpy)

            libgstvideo = ctypes.CDLL("libgstvideo-1.0.so.0")
            libgstvideo.gst_video_overlay_set_window_handle.argtypes = [ctypes.c_void_p, ctypes.c_void_p]

            self._libx11 = libx11
            self._libgstvideo = libgstvideo
            self._x11_dpy = dpy
            self._x11_xid = xid
            print(f"[GStreamer] Persistent X11 VideoOverlay window 0x{xid:x} ({sw}x{sh})", flush=True)
            return True
        except Exception as e:
            print(f"[GStreamer] Persistent X11 window init warning: {e}", flush=True)
            return False

    def _bind_video_overlay(self, sink):
        if sink is None or not self._x11_xid or self._libgstvideo is None:
            return
        try:
            self._libgstvideo.gst_video_overlay_set_window_handle(
                ctypes.c_void_p(hash(sink)), ctypes.c_void_p(self._x11_xid)
            )
        except Exception as e:
            print(f"[GStreamer] set_window_handle warning: {e}", flush=True)

    @staticmethod
    def _on_mixer_buf_static(_pad, info, weak_self):
        self = weak_self()
        if self is not None:
            b = info.get_buffer()
            if b is not None and b.pts != Gst.CLOCK_TIME_NONE:
                self._mixer_last_pts = b.pts
        return Gst.PadProbeReturn.OK

    @staticmethod
    def _on_sink_buffer_static(_pad, _info, weak_self):
        self = weak_self()
        if self is not None:
            return self._on_sink_buffer(_pad, _info)
        return Gst.PadProbeReturn.OK

    def _create_persistent_pipeline(self):
        """Crea la pipeline glvideomixer -> queue -> glimagesink sulla finestra X11 persistente.
        Il glshader fuso sta a monte del mixer dentro ogni deck (evita il deadlock
        glvideomixer ! glshader su GStreamer 1.26 / Mali-400 durante i seek)."""
        self._init_persistent_window()
        w = int(self.settings.get("canvas_w", 640) or 640)
        h = int(self.settings.get("canvas_h", 360) or 360)
        # Keep 16:9 640x360 cap for smooth 25fps on Mali-400
        if w > 640:
            w = 640
        if h > 480:
            h = 360
        self._render_w, self._render_h = max(2, w), max(2, h)
        desc = (
            f"glvideomixer name=mixer background=black force-live=false latency=100000000 "
            f"! video/x-raw(memory:GLMemory),width={w},height={h} "
            f"! queue max-size-buffers=4 max-size-time=0 max-size-bytes=0 "
            f"! glimagesink name=sink force-aspect-ratio=true sync=true qos=false max-lateness=-1"
        )
        pipe = Gst.parse_launch(desc)
        if self._gl_display_ctx is not None:
            pipe.set_context(self._gl_display_ctx)
        self.pipeline = pipe
        self.mixer = pipe.get_by_name("mixer")
        self.glshader = None
        self.glshader_color = None
        self._fused_shader = True
        self.sink = pipe.get_by_name("sink")
        self._bind_video_overlay(self.sink)

        weak_self = weakref.ref(self)
        if self.mixer:
            mp = self.mixer.get_static_pad("src")
            if mp:
                pid = mp.add_probe(Gst.PadProbeType.BUFFER, self._on_mixer_buf_static, weak_self)
                self._probes.append((mp, pid))

        if self.sink:
            sp = self.sink.get_static_pad("sink")
            if sp:
                pid = sp.add_probe(Gst.PadProbeType.BUFFER, self._on_sink_buffer_static, weak_self)
                self._probes.append((sp, pid))

        with self._fps_lock:
            self._fps_count = 0
            self._fps_t0 = time.time()
            self._fps_last_buf = 0.0
            self._measured_fps = 0.0

    def _dmabuf_count(self):
        """Conta i file descriptor /dmabuf aperti dal processo corrente (monitoraggio anti-exhaustion CMA)."""
        try:
            pid = os.getpid()
            fd_dir = f"/proc/{pid}/fd"
            n = 0
            for f in os.listdir(fd_dir):
                try:
                    if "dmabuf" in os.readlink(f"{fd_dir}/{f}"):
                        n += 1
                except OSError:
                    pass
            return n
        except Exception:
            return 0

    @staticmethod
    def _cma_free_kb():
        """CMA libera (kB) da /proc/meminfo; None se non leggibile."""
        try:
            with open("/proc/meminfo", encoding="ascii") as fh:
                for line in fh:
                    if line.startswith("CmaFree:"):
                        return int(line.split()[1])
        except Exception:
            pass
        return None

    @staticmethod
    def _on_deck_pad_added(demux, pad):
        if pad.get_name().startswith("video"):
            parent = demux.get_parent()
            if parent is not None:
                q_name = demux.get_name().replace("_demux", "_q")
                q = parent.get_by_name(q_name)
                if q is not None:
                    sp = q.get_static_pad("sink")
                    if sp and not sp.is_linked():
                        pad.link(sp)

    @staticmethod
    def _on_deck_event(pad, info, ctx):
        st, weak_self = ctx
        ev = info.get_event()
        if ev:
            if ev.type in (Gst.EventType.FLUSH_START, Gst.EventType.FLUSH_STOP):
                return Gst.PadProbeReturn.OK
            if ev.type == Gst.EventType.EOS:
                if st["active"]:
                    st["eos"] = True
                return Gst.PadProbeReturn.DROP
            if ev.type == Gst.EventType.SEGMENT and st["active"] and st.get("per_deck_seek"):
                self = weak_self()
                if self is not None and self.pipeline is not None:
                    try:
                        seg = ev.parse_segment()
                        if seg.format == Gst.Format.TIME:
                            clock = self.pipeline.get_clock()
                            bt = self.pipeline.get_base_time()
                            if clock and bt != Gst.CLOCK_TIME_NONE:
                                rt = clock.get_time() - bt
                                if rt >= 0:
                                    pad.set_offset(rt + 30 * Gst.MSECOND)
                    except Exception:
                        pass
        return Gst.PadProbeReturn.OK

    @staticmethod
    def _on_deck_first_frame(_pad, _info, ctx):
        st, _weak_self = ctx
        if st["active"] and not st["first_frame"]:
            # Avoid GObject/mixer pad set_property inside the streaming-thread probe
            # (prevents lock inversion with seek_simple / set_state on the main thread).
            st["first_frame"] = True
            st["first_frame_t"] = time.time()
            st["need_layout"] = True
        return Gst.PadProbeReturn.OK

    def _layout_video_pad(self, pad, caps=None):
        """Scala il deck nel canvas preservando l'aspect ratio: contain o cover."""
        if pad is None:
            return
        for prop, value in (("xpos", 0), ("ypos", 0),
                            ("width", int(self._render_w)),
                            ("height", int(self._render_h))):
            try:
                pad.set_property(prop, value)
            except Exception:
                pass
        fit = str(self.settings.get("fit", "cover") or "cover")
        try:
            pad.set_property("sizing-policy", "keep-aspect-ratio" if fit == "contain" else "none")
        except Exception:
            try:
                pad.set_property("sizing-policy", 1 if fit == "contain" else 0)
            except Exception:
                pass
        crop = {"crop-left": 0, "crop-right": 0, "crop-top": 0, "crop-bottom": 0}
        if fit == "cover" and caps is not None and not caps.is_empty():
            try:
                st = caps.get_structure(0)
                iw, ih = int(st.get_value("width")), int(st.get_value("height"))
                if iw > 0 and ih > 0:
                    src_ar = float(iw) / ih
                    dst_ar = float(self._render_w) / max(1, self._render_h)
                    if src_ar > dst_ar:
                        keep_w = int(round(ih * dst_ar))
                        left = max(0, (iw - keep_w) // 2)
                        crop["crop-left"] = left
                        crop["crop-right"] = max(0, iw - keep_w - left)
                    elif src_ar < dst_ar:
                        keep_h = int(round(iw / dst_ar))
                        top = max(0, (ih - keep_h) // 2)
                        crop["crop-top"] = top
                        crop["crop-bottom"] = max(0, ih - keep_h - top)
            except Exception:
                pass
        for prop, value in crop.items():
            try:
                pad.set_property(prop, int(value))
            except Exception:
                pass

    def _cleanup_deck_callbacks(self, deck):
        """Rimuove esplicitamente tutti i probe e signal handler del deck per evitare cicli C/Python."""
        if not deck:
            return
        st = deck.get("st")
        if st is not None:
            st["active"] = False
        for pad, pid in deck.get("probes", ()):
            try:
                pad.remove_probe(pid)
            except Exception:
                pass
        deck["probes"] = []
        for el, hid in deck.get("signals", ()):
            try:
                el.disconnect(hid)
            except Exception:
                pass
        deck["signals"] = []

    def _make_deck(self, video_path, random_start=False):
        """Crea un bin decoder hardware rkvdec fresco con callback weakref/senza cicli di riferimento."""
        self._deck_seq += 1
        name = f"deck_{self._deck_seq}"
        b = Gst.Bin.new(name)

        src = Gst.ElementFactory.make("filesrc", f"{name}_src")
        src.set_property("location", video_path)
        demux = Gst.ElementFactory.make("qtdemux", f"{name}_demux")
        q = Gst.ElementFactory.make("queue", f"{name}_q")
        q.set_property("max-size-buffers", 30)
        q.set_property("max-size-time", 0)
        parse = Gst.ElementFactory.make("h264parse", f"{name}_parse")
        caps = Gst.ElementFactory.make("capsfilter", f"{name}_caps")
        caps.set_property(
            "caps",
            Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"),
        )
        dec = Gst.ElementFactory.make(H264_DECODER, f"{name}_dec")
        up = Gst.ElementFactory.make("glupload", f"{name}_up")
        cc = Gst.ElementFactory.make("glcolorconvert", f"{name}_cc")
        sh = Gst.ElementFactory.make("glshader", f"{name}_fx")
        sh.set_property("vertex", FX_WARP_VERTEX)
        sh.set_property("fragment", FX_COMBINED_SHADER)

        for el in (src, demux, q, parse, caps, dec, up, cc, sh):
            b.add(el)

        src.link(demux)
        q.link(parse)
        parse.link(caps)
        caps.link(dec)
        dec.link(up)
        up.link(cc)
        cc.link(sh)

        hid = demux.connect("pad-added", self._on_deck_pad_added)
        gpad = Gst.GhostPad.new("src", sh.get_static_pad("src"))
        b.add_pad(gpad)

        # Plain state dict (nessun riferimento a GObject!) per evitare cicli C<->Python nei probe
        st = {
            "active": True,
            "eos": False,
            "first_frame": False,
            "first_frame_t": 0.0,
            "need_layout": False,
            "per_deck_seek": False,
        }
        p_ev = gpad.add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, self._on_deck_event, (st, weakref.ref(self)))
        p_ff = gpad.add_probe(Gst.PadProbeType.BUFFER, self._on_deck_first_frame, (st, weakref.ref(self)))

        deck = {
            "name": name,
            "bin": b,
            "src": src,
            "dec": dec,
            "shader": sh,
            "gpad": gpad,
            "mpad": None,
            "path": video_path,
            "st": st,
            "pending_random_seek": bool(random_start),
            "attached_at": time.time(),
            "probes": [(gpad, p_ev), (gpad, p_ff)],
            "signals": [(demux, hid)],
        }
        return deck

    def _wait_bg_null(self, timeout=2.0):
        t = self._bg_null_thread
        if t is not None and t.is_alive():
            try:
                t.join(timeout=timeout)
            except Exception:
                pass
            if t.is_alive():
                print(f"[GStreamer] Warning: previous deck NULL teardown still running after {timeout:.1f}s", flush=True)
        if t is not None and not t.is_alive():
            self._bg_null_thread = None

    def _detach_deck(self, deck):
        """Scollega un deck dal mixer rimuovendo prima probe/signal per evitare leak e errori not-linked."""
        if not deck:
            return
        self._wait_bg_null(1.5)
        self._cleanup_deck_callbacks(deck)
        b = deck.get("bin")
        gpad = deck.get("gpad")
        mpad = deck.get("mpad")
        try:
            if b is not None:
                b.send_event(Gst.Event.new_flush_start())
                b.set_locked_state(True)
                if self.pipeline is not None:
                    self.pipeline.remove(b)
        except Exception as e:
            print(f"[GStreamer] Warning remove bin: {e}", flush=True)
        try:
            if gpad is not None and mpad is not None and gpad.is_linked():
                gpad.unlink(mpad)
        except Exception as e:
            print(f"[GStreamer] Warning deck unlink: {e}", flush=True)
        try:
            if mpad is not None and self.mixer is not None:
                self.mixer.release_request_pad(mpad)
        except Exception as e:
            print(f"[GStreamer] Warning release pad: {e}", flush=True)
        if b is not None:
            def _bg_null(bin_ref):
                try:
                    bin_ref.set_state(Gst.State.NULL)
                except Exception:
                    pass
            t = threading.Thread(target=_bg_null, args=(b,), daemon=True)
            self._bg_null_thread = t
            t.start()
        deck["mpad"] = None

    def _align_deck_offset(self, deck):
        """Riallinea il pad offset del deck al running time corrente del mixer (evita schermo nero dopo seek)."""
        if not deck or not self.pipeline:
            return
        gpad = deck.get("gpad")
        if not gpad:
            return
        clock = self.pipeline.get_clock()
        if clock and self.pipeline.get_base_time() != Gst.CLOCK_TIME_NONE:
            rt = clock.get_time() - self.pipeline.get_base_time()
            gpad.set_offset(rt + 50 * Gst.MSECOND)

    def _seek_deck_or_pipeline(self, deck, target_ns):
        """Seek atomically on the full pipeline when single-deck and no camera
        (avoids asymmetric glvideomixer/rkvdec flush deadlocks and keeps PTS aligned);
        fall back to per-deck seek only during crossfade or camera overlay."""
        b = deck.get("bin") if deck else None
        gpad = deck.get("gpad") if deck else None
        st = deck.get("st") if deck else None
        flags = Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT
        if (self.pipeline is not None
                and self._outgoing_deck is None
                and self._camera_mode is None):
            if st is not None:
                st["per_deck_seek"] = False
            if gpad is not None:
                gpad.set_offset(0)
            return bool(self.pipeline.seek_simple(Gst.Format.TIME, flags, target_ns))
        if b is None:
            return False
        if st is not None:
            st["per_deck_seek"] = True
        self._align_deck_offset(deck)
        return bool(b.seek_simple(Gst.Format.TIME, flags, target_ns))

    def _try_random_seek_deck(self, deck):
        """Prova a fare random seek su un deck appena prerollato. Ritorna True se completato o non applicabile."""
        if not deck or not deck.get("pending_random_seek"):
            return True
        b = deck.get("bin")
        if not b:
            deck["pending_random_seek"] = False
            return True
        # Wait for first decoded frame + brief settle time before flushing rkvdec
        # (avoids mid-startup FLUSH/seek deadlock on stateless v4l2slh264dec).
        st = deck.get("st", {})
        if not st.get("first_frame"):
            if time.time() - deck.get("attached_at", 0.0) > 2.5:
                deck["pending_random_seek"] = False
                return True
            return False
        if time.time() - st.get("first_frame_t", 0.0) < 0.30:
            return False
        self._phase = f"poll:random_seek_dur:{os.path.basename(deck['path'])}"
        ok_dur, dur = b.query_duration(Gst.Format.TIME)
        if ok_dur and dur > 0:
            deck["pending_random_seek"] = False
            if dur > 4 * Gst.SECOND:
                frac = random.uniform(0.05, 0.75)
                target = int(dur * frac)
                if "st" in deck:
                    deck["st"]["first_frame"] = False
                    deck["st"]["first_frame_t"] = 0.0
                self._last_seek_t = time.time()
                self._phase = f"poll:random_seek:{os.path.basename(deck['path'])}:{target/1e9:.1f}s"
                ok = self._seek_deck_or_pipeline(deck, target)
                if ok:
                    self._seek_anchor_fraction = frac
                    self._seek_anchor_path = deck.get("path")
                print(
                    f"[GStreamer] Random seek {os.path.basename(deck['path'])} -> {target/1e9:.1f}s/{dur/1e9:.1f}s (ok={ok})",
                    flush=True,
                )
            self._phase = "poll"
            return True
        # Give up after 2.5s if duration never becomes available
        if time.time() - deck.get("attached_at", 0.0) > 2.5:
            deck["pending_random_seek"] = False
            self._phase = "poll"
            return True
        self._phase = "poll"
        return False

    def _finish_crossfade(self):
        """Completa il crossfade rimuovendo il deck uscente."""
        if self._outgoing_deck is not None:
            self._detach_deck(self._outgoing_deck)
            self._outgoing_deck = None
        if self._active_deck and self._active_deck.get("mpad"):
            self._active_deck["mpad"].set_property("zorder", 0)
            self._active_deck["mpad"].set_property("alpha", 1.0)
        self._xfade_dur = 0.0
        self._xfade_waiting_seek = False
        self._xfade_waiting_preroll = False
        self._xfade_pending_cut = False

    def _restart_active_deck(self):
        """Riavvia il deck corrente dall'inizio (per loop)."""
        with self._lock:
            if self._active_deck and self._active_deck.get("bin"):
                if "st" in self._active_deck:
                    self._active_deck["st"]["eos"] = False
                self._seek_deck_or_pipeline(self._active_deck, 0)

    # ------------------------------------------------------------------ #
    # Non-blocking bus & crossfade polling
    # ------------------------------------------------------------------ #
    def poll(self):
        """Avanza crossfade, gestisce random seek e controlla bus senza bloccare. Ritorna 'eos', 'error' o None."""
        with self._lock:
            if not self.pipeline:
                return None
            self._phase = "poll:enter"
            if self._projection_dirty and self.glshader is not None:
                self._projection_dirty = False
                self._apply_uniforms()

            # 0. Apply deferred video pad layout on main thread (safe vs streaming-thread probes)
            for _dk in (self._active_deck, self._outgoing_deck):
                if _dk and _dk.get("st", {}).get("need_layout"):
                    _dk["st"]["need_layout"] = False
                    _mp = _dk.get("mpad")
                    _gp = _dk.get("gpad")
                    if _mp is not None and _gp is not None:
                        try:
                            self._phase = "poll:layout"
                            self._layout_video_pad(_mp, _gp.get_current_caps())
                        except Exception as _le:
                            print(f"[GStreamer] Video pad layout warning: {_le}", flush=True)

            # 0b. Cattura una sola volta il GstGLDisplay condiviso per zero leak di /dev/dri/renderD128
            if self._gl_display_ctx is None and self.sink is not None:
                try:
                    ctx = self.sink.get_context("gst.gl.GLDisplay")
                    if ctx is not None:
                        self._gl_display_ctx = ctx
                except Exception:
                    pass

            # 1. Handle pending random seek (single-deck or mixer active deck)
            if self.mixer is None and self._single_pending_seek:
                ok_dur, dur = self.pipeline.query_duration(Gst.Format.TIME)
                if ok_dur and dur > 0:
                    self._single_pending_seek = False
                    if dur > 4 * Gst.SECOND:
                        frac = random.uniform(0.05, 0.75)
                        target = int(dur * frac)
                        ok = self.pipeline.seek_simple(
                            Gst.Format.TIME,
                            Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
                            target,
                        )
                        if ok:
                            self._seek_anchor_fraction = frac
                            self._seek_anchor_path = self.current_file
                        print(
                            f"[GStreamer] Random seek (smooth) -> {target/1e9:.1f}s/{dur/1e9:.1f}s (ok={ok})",
                            flush=True,
                        )
                elif time.time() - self._single_started_at > 1.2:
                    self._single_pending_seek = False

            if self._active_deck and self._active_deck.get("pending_random_seek"):
                done = self._try_random_seek_deck(self._active_deck)
                if done and self._xfade_waiting_seek:
                    self._xfade_waiting_seek = False
                    self._xfade_start = time.time()

            # 1b. Preroll gate: non iniziare crossfade/cut finche' il nuovo deck non ha un frame pronto (dopo eventuale random seek)
            if getattr(self, "_xfade_waiting_preroll", False) and self._active_deck is not None:
                _seek_done = not self._active_deck.get("pending_random_seek")
                _ff = bool(self._active_deck.get("st", {}).get("first_frame"))
                _ready = _seek_done and _ff
                # Never fade away the only deck with a decoded frame. A timeout
                # used to open the fade even when the incoming decoder had not
                # produced its first buffer, exposing black until decode caught up.
                if _ready:
                    self._xfade_waiting_preroll = False
                    self._xfade_start = time.time()
                    if getattr(self, "_xfade_pending_cut", False):
                        self._xfade_pending_cut = False
                        mpad = self._active_deck.get("mpad")
                        if mpad is not None:
                            mpad.set_property("alpha", 1.0)
                        self._finish_crossfade()
                        print("[GStreamer] Cut applicato (preroll pronto)", flush=True)
                elif time.time() - self._xfade_start > 2.5 and not getattr(self, "_xfade_preroll_warned", False):
                    self._xfade_preroll_warned = True
                    print("[GStreamer] Incoming deck still prerolling; keeping outgoing frame visible", flush=True)
                # Timeout duro: se il primo frame non arriva entro 5s dal
                # collegamento, il fade non deve restare appeso per sempre
                # (nuovo clip invisibile / schermo nero): riavvio pulito.
                if (not _ready and self._outgoing_deck is not None
                        and time.time() - self._active_deck.get("attached_at", 0.0) > 5.0):
                    target = self._active_deck.get("path") or self.current_file
                    print(f"[GStreamer] Preroll timeout (>5s): clean restart di {os.path.basename(target) if target else '?'}", flush=True)
                    self._start_clean_pipeline(target, random_start=False)
                    return None

            # 2. Advance active crossfade alpha ramp
            if self._outgoing_deck is not None and self._active_deck is not None:
                if not self._xfade_waiting_seek and not getattr(self, "_xfade_waiting_preroll", False):
                    now = time.time()
                    dur = max(0.05, float(self._xfade_dur))
                    prog = min(1.0, max(0.0, (now - self._xfade_start) / dur))
                    mpad = self._active_deck.get("mpad")
                    if mpad is not None:
                        mpad.set_property("alpha", float(prog))
                    if prog >= 1.0:
                        print(f"[GStreamer] Crossfade done -> {os.path.basename(self._active_deck.get('path') or '')}", flush=True)
                        self._finish_crossfade()

            # 3. Poll GStreamer bus messages
            self._phase = "poll:bus"
            bus = self.pipeline.get_bus()
            result = None
            if bus:
                mask = Gst.MessageType.ERROR | Gst.MessageType.EOS | Gst.MessageType.WARNING
                while True:
                    msg = bus.pop_filtered(mask)
                    if msg is None:
                        break
                    t = msg.type
                    if t == Gst.MessageType.ERROR:
                        err, debug = msg.parse_error()
                        print(f"[GStreamer] ERROR: {err} (debug: {debug})", flush=True)
                        # Reset pipeline on fatal error so next clip starts clean
                        self.stop()
                        if self.on_error:
                            self.on_error(err, debug)
                        return "error"
                    elif t == Gst.MessageType.EOS:
                        if self.loop:
                            if self.mixer is None:
                                self.pipeline.seek_simple(
                                    Gst.Format.TIME,
                                    Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
                                    0,
                                )
                            else:
                                self._restart_active_deck()
                        else:
                            if self.on_frame_end:
                                self.on_frame_end()
                            if result != "error":
                                result = "eos"
                    elif t == Gst.MessageType.WARNING:
                        err, debug = msg.parse_warning()
                        # Ignore noisy QoS dropped-buffer warnings during transitions
                        if "being dropped" not in str(err):
                            print(f"[GStreamer] WARNING: {err}", flush=True)

            # 4. Check per-deck EOS on active deck
            if self._active_deck and self._active_deck.get("st", {}).get("eos"):
                self._active_deck["st"]["eos"] = False
                if self.loop:
                    self._restart_active_deck()
                else:
                    if self.on_frame_end:
                        self.on_frame_end()
                    if result != "error":
                        result = "eos"

            self._phase = "idle"
            return result

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    # ------------------------------------------------------------------ #
    # Camera deck (webcam / telefono) nel mixer: "full" o "pip"
    # ------------------------------------------------------------------ #
    def _make_camera_bin(self):
        b = Gst.Bin.new("camera_bin")
        src_el = Gst.ElementFactory.make("appsrc", "cam_src")
        src_el.set_property("format", Gst.Format.TIME)
        src_el.set_property("is-live", True)
        src_el.set_property("block", False)
        src_el.set_property("blocksize", 224 * 126 * 4)
        src_el.set_property("max-bytes", 0)
        try:
            src_el.set_property("min-latency", 0)
            src_el.set_property("max-latency", 0)
            src_el.set_property("max-buffers", 2)
            src_el.set_property("leaky-type", 2)  # downstream
        except Exception:
            pass
        caps = Gst.ElementFactory.make("capsfilter", None)
        caps.set_property("caps", Gst.Caps.from_string(
            "video/x-raw,format=RGBA,width=224,height=126,framerate=0/1"))
        up = Gst.ElementFactory.make("glupload", None)
        sh = Gst.ElementFactory.make("glshader", "cam_fx")
        sh.set_property("fragment", CAMERA_OVERLAY_UNIFORM_SHADER)
        for el in (src_el, caps, up, sh):
            b.add(el)
        src_el.link(caps)
        caps.link(up)
        up.link(sh)
        gpad = Gst.GhostPad.new("src", sh.get_static_pad("src"))
        b.add_pad(gpad)
        return {"bin": b, "src": src_el, "shader": sh, "gpad": gpad}

    def _detach_camera(self):
        b, gpad, mpad = self._camera_bin, self._camera_gpad, self._camera_mpad
        try:
            if b is not None:
                b.set_locked_state(True)
                b.set_state(Gst.State.NULL)
        except Exception:
            pass
        try:
            if gpad is not None and mpad is not None and gpad.is_linked():
                gpad.unlink(mpad)
        except Exception:
            pass
        try:
            if mpad is not None and self.mixer is not None:
                self.mixer.release_request_pad(mpad)
        except Exception:
            pass
        try:
            if b is not None and self.pipeline is not None:
                self.pipeline.remove(b)
        except Exception:
            pass
        self._camera_bin = None
        self._camera_src = None
        self._camera_shader = None
        self._camera_gpad = None
        self._camera_mpad = None
        self._camera_mode = None

    def _apply_camera_uniforms(self):
        if self._camera_shader is None:
            return
        try:
            st = Gst.Structure.new_empty("uniforms")
            st.set_value("u_mode", _f32(CAMERA_BLEND_MODES.get(self._camera_blend, 0)))
            st.set_value("u_thresh", _f32(self._camera_thresh))
            self._camera_shader.set_property("uniforms", st)
        except Exception as e:
            print(f"[GStreamer] Camera uniforms warning: {e}", flush=True)

    def set_camera_threshold(self, thresh):
        """Aggiorna in tempo reale la soglia (0.0..1.0) per Luma Key / Threshold / XOR / Invert / Subtract."""
        t = max(0.0, min(1.0, float(thresh)))
        with self._lock:
            self._camera_thresh = t
            self._apply_camera_uniforms()

    def set_camera_blend(self, blend):
        """Cambio istantaneo (via uniform, zero ricompilazione) dello stile GPU overlay camera."""
        if blend not in CAMERA_BLEND_MODES:
            blend = "alpha"
        with self._lock:
            self._camera_blend = blend
            self._apply_camera_uniforms()
            if self._camera_mpad is not None:
                try:
                    if blend == "xor":
                        # True hardware continuous XOR: src*(1-dst) + dst*(1-src)
                        self._camera_mpad.set_property("blend-equation-rgb", "add")
                        self._camera_mpad.set_property("blend-function-src-rgb", "one-minus-dst-color")
                        self._camera_mpad.set_property("blend-function-dst-rgb", "one-minus-src-color")
                    elif blend == "diff":
                        # Hardware reverse-subtract: dst - src*alpha
                        self._camera_mpad.set_property("blend-equation-rgb", "reverse-subtract")
                        self._camera_mpad.set_property("blend-function-src-rgb", "src-alpha")
                        self._camera_mpad.set_property("blend-function-dst-rgb", "one")
                    else:
                        self._camera_mpad.set_property("blend-equation-rgb", "add")
                        self._camera_mpad.set_property("blend-function-src-rgb", "src-alpha")
                        self._camera_mpad.set_property("blend-function-dst-rgb", "one-minus-src-alpha")
                except Exception as e:
                    print(f"[GStreamer] Camera blend pad warning: {e}", flush=True)

    def set_camera_alpha(self, alpha):
        """Aggiorna in tempo reale la trasparenza (0.0..1.0) del deck camera su glvideomixer."""
        with self._lock:
            if self._camera_mpad is None:
                return
            try:
                a = max(0.0, min(1.0, float(alpha)))
                self._camera_mpad.set_property("alpha", a)
            except Exception:
                pass

    def set_camera_mode(self, mode, alpha=1.0, blend=None, thresh=None):
        """mode: None | "full" | "overlay" | "pip" - collega/scollega il deck camera al mixer."""
        if mode not in ("full", "overlay", "pip", None):
            mode = None
        if blend in CAMERA_OVERLAY_SHADERS:
            self._camera_blend = blend
        if thresh is not None:
            self._camera_thresh = max(0.0, min(1.0, float(thresh)))
        if mode == self._camera_mode:
            if mode in ("overlay", "full", "pip"):
                self.set_camera_alpha(1.0 if mode != "overlay" else alpha)
                if blend is not None:
                    self.set_camera_blend(self._camera_blend)
                if thresh is not None:
                    self.set_camera_threshold(self._camera_thresh)
            return True
        with self._lock:
            if mode is None:
                self._detach_camera()
                return True
            if self.mixer is None or self.pipeline is None:
                return False
            if self.get_fps() <= 0.5:
                return False  # wait for active video deck preroll/negotiation first
            try:
                if self._camera_bin is None:
                    cam = self._make_camera_bin()
                    self._camera_bin = cam["bin"]
                    self._camera_src = cam["src"]
                    self._camera_shader = cam["shader"]
                    self._camera_gpad = cam["gpad"]
                    self.pipeline.add(self._camera_bin)
                if self._camera_mpad is not None and self._camera_gpad.is_linked():
                    # gia' collegato: cambia solo geometria/zorder
                    mpad = self._camera_mpad
                else:
                    mpad = self.mixer.request_pad_simple("sink_%u")
                    self._camera_mpad = mpad
                    if self._camera_gpad.link(mpad) != Gst.PadLinkReturn.OK:
                        raise RuntimeError("camera pad link failed")
                    self._camera_bin.sync_state_with_parent()
                mpad.set_property("zorder", 2)
                mpad.set_property("alpha", max(0.0, min(1.0, float(alpha))) if mode == "overlay" else 1.0)
                if mode in ("full", "overlay"):
                    geom = (("xpos", 0), ("ypos", 0),
                            ("width", self._render_w), ("height", self._render_h))
                else:
                    pip_w = max(112, (int(self._render_w * 0.35) // 2) * 2)
                    pip_h = max(64, (int(pip_w * 9 / 16) // 2) * 2)
                    margin = max(6, int(self._render_w * 0.02))
                    geom = (("xpos", max(0, self._render_w - pip_w - margin)),
                            ("ypos", max(0, self._render_h - pip_h - margin)),
                            ("width", pip_w), ("height", pip_h))
                try:
                    mpad.set_property("sizing-policy", "keep-aspect-ratio")
                except Exception:
                    pass
                for prop, val in geom:
                    try:
                        mpad.set_property(prop, val)
                    except Exception:
                        pass
                self._camera_mode = mode
                self.set_camera_blend(self._camera_blend)
                print(f"[GStreamer] Camera mode: {mode} (alpha={alpha:.2f}, blend={self._camera_blend})", flush=True)
                return True
            except Exception as e:
                print(f"[GStreamer] Camera attach failed: {e}", flush=True)
                self._detach_camera()
                return False

    def push_camera_frame(self, frame_rgba, frame_id=None):
        """ Push a 320x180 RGBA frame (bytes or ndarray) into the camera appsrc.
            frame_id: optional monotonic counter; if provided, only pushes when > last pushed.
        """
        if self._camera_src is None or self._camera_mode is None:
            return False
        if frame_id is not None and frame_id <= self._cam_last_frame_id:
            return True  # frame gia' inviato
        try:
            if isinstance(frame_rgba, (bytes, bytearray, memoryview)):
                data = bytes(frame_rgba)
            else:
                data = frame_rgba.tobytes()
            buf = Gst.Buffer.new_wrapped(data)
            # PTS allineato esattamente al prossimo frame di glvideomixer (evita scarto buffer per queue downstream).
            mpts = self._mixer_last_pts
            if mpts != Gst.CLOCK_TIME_NONE:
                buf.pts = mpts + 40 * Gst.MSECOND
            else:
                clock = self.pipeline.get_clock() if self.pipeline else None
                base = self.pipeline.get_base_time() if self.pipeline else Gst.CLOCK_TIME_NONE
                if clock is not None and base != Gst.CLOCK_TIME_NONE:
                    buf.pts = max(0, clock.get_time() - base) + 200 * Gst.MSECOND
                else:
                    buf.pts = Gst.CLOCK_TIME_NONE
            buf.duration = 50 * Gst.MSECOND
            if hasattr(self._camera_src, "push_buffer"):
                ret = self._camera_src.push_buffer(buf)
            else:
                ret = self._camera_src.emit("push-buffer", buf)
            okret = str(ret) in ("OK", "1") or ret == Gst.FlowReturn.OK
            if okret and frame_id is not None:
                self._cam_last_frame_id = frame_id
            if not okret:
                self._cam_push_fail = getattr(self, "_cam_push_fail", 0) + 1
                if self._cam_push_fail <= 5 or self._cam_push_fail % 100 == 0:
                    print(f"[GStreamer] push camera frame failed: {ret} (#{self._cam_push_fail})", flush=True)
            return okret
        except Exception as e:
            self._cam_push_fail = getattr(self, "_cam_push_fail", 0) + 1
            if self._cam_push_fail <= 5 or self._cam_push_fail % 100 == 0:
                print(f"[GStreamer] push camera frame failed: {e} (#{self._cam_push_fail})", flush=True)
            return False


    def load(self, video_path, effect="none", intensity=0.7):
        """Prepara il prossimo video (compatibilità con API precedente)."""
        with self._lock:
            self.current_file = video_path
            self.current_effect = effect
            self.effect_intensity = float(intensity)
            self._last_applied_intensity = None
            self._last_uber_vals = None
            self._last_uber_keys = ()

    def switch_to(self, video_path, effect=None, intensity=None, crossfade_seconds=None, random_start=False):
        """Passa a un nuovo video:
        - In 'smooth' (senza camera): ricrea la pipeline (dmabuf=0 ad ogni clip, zero leak CMA, zero not-negotiated).
        - In 'mix' (o con camera): crossfade 2-deck su glvideomixer, con auto-recycle anti-exhaustion CMA quando dmabuf >= 24.
        """
        with self._lock:
            if effect is not None:
                self.current_effect = effect
            if intensity is not None:
                self.effect_intensity = float(intensity)
            self.current_file = video_path
            self._seek_anchor_fraction = None
            self._seek_anchor_path = None

            if not self.pipeline or not self.playing or self._active_deck is None or self.mixer is None:
                return self.play(random_start=random_start)

            use_mix = self._is_mix_mode()
            cam_on = (self._camera_mode is not None)
            if not use_mix and not cam_on:
                return self._start_clean_pipeline(video_path, random_start=random_start)

            # Protezione anti-exhaustion CMA (RK3229):
            # se il contatore dmabuf supera la soglia, ricicla la pipeline sulla stessa finestra X11 persistente.
            dm = self._dmabuf_count()
            if dm >= 20 and not cam_on:
                print(f"[GStreamer] CMA guard: dmabuf={dm} >= 20 -> pipeline recycle", flush=True)
                return self._start_clean_pipeline(video_path, random_start=random_start)

            # Guardia CMA libera: un secondo decoder con <8 MiB liberi rischia
            # di restare bloccato in allocazione (freeze del loop, schermo nero).
            # In quel caso si taglia con la pipeline pulita invece di fondere.
            cma_free = self._cma_free_kb()
            if cma_free is not None and cma_free < 8192 and not cam_on:
                print(f"[GStreamer] CMA guard: CmaFree={cma_free}kB < 8192kB -> cut pulito (niente crossfade)", flush=True)
                return self._start_clean_pipeline(video_path, random_start=random_start)

            # Garantisce sempre al massimo 2 decoder rkvdec attivi contemporaneamente
            if self._outgoing_deck is not None:
                self._finish_crossfade()

            if not use_mix:
                xfade = 0.0
            elif crossfade_seconds is None:
                xfade = float(self.settings.get("crossfade_seconds", 1.2) or 0.0)
            else:
                xfade = float(crossfade_seconds or 0.0)

            try:
                new_deck = self._make_deck(video_path, random_start=random_start)
                self.pipeline.add(new_deck["bin"])
                mpad = self.mixer.request_pad_simple("sink_%u")
                new_deck["mpad"] = mpad
                mpad.set_property("zorder", 1)
                mpad.set_property("alpha", 0.0)
                self._layout_video_pad(mpad)

                clock = self.pipeline.get_clock()
                if clock and self.pipeline.get_base_time() != Gst.CLOCK_TIME_NONE:
                    rt = clock.get_time() - self.pipeline.get_base_time()
                    if rt >= 0:
                        new_deck["gpad"].set_offset(rt + 30 * Gst.MSECOND)

                if new_deck["gpad"].link(mpad) != Gst.PadLinkReturn.OK:
                    raise RuntimeError("Pad link failed on glvideomixer")

                # NON sincrono: sync_state_with_parent() puo' restare bloccato
                # in attesa del preroll del nuovo decoder (loop principale
                # fermo sotto _lock). set_state(PLAYING) ritorna subito in
                # ASYNC; il gate di preroll in poll() aspetta il primo frame.
                new_deck["bin"].set_state(Gst.State.PLAYING)
            except Exception as e:
                print(f"[GStreamer] Crossfade switch failed, clean restart: {e}", flush=True)
                return self._start_clean_pipeline(video_path, random_start=random_start)

            old_deck = self._active_deck
            self._active_deck = new_deck
            self.glshader = new_deck.get("shader")
            self._pipe_switches += 1

            # Update shader uniforms (zero recompilation, zero deadlock)
            self._apply_uniforms()

            if xfade > 0.05:
                self._outgoing_deck = old_deck
                self._xfade_dur = xfade
                self._xfade_waiting_seek = bool(random_start)
                self._xfade_waiting_preroll = True
                self._xfade_pending_cut = False
                self._xfade_preroll_warned = False
                self._xfade_start = time.time()
                print(
                    f"[GStreamer] Crossfade ({xfade:.1f}s) -> {os.path.basename(video_path)} fx={self.current_effect} dm={dm}",
                    flush=True,
                )
            else:
                self._outgoing_deck = old_deck
                self._xfade_dur = 0.0
                self._xfade_waiting_seek = False
                self._xfade_waiting_preroll = True
                self._xfade_pending_cut = True
                self._xfade_start = time.time()
                print(
                    f"[GStreamer] Cut -> {os.path.basename(video_path)} fx={self.current_effect} dm={dm}",
                    flush=True,
                )
            return True

    def _start_clean_pipeline(self, video_path, random_start=False):
        """Riavvia pulitamente la pipeline GStreamer liberando il 100% dei DMA-BUF (dmabuf=0)."""
        self._phase = f"clean:wait_bg:{os.path.basename(video_path)}"
        self._wait_bg_null(2.0)
        self.current_file = video_path
        self._last_seek_t = time.time()
        self._phase = f"clean:stop:{os.path.basename(video_path)}"
        self.stop()
        try:
            self._phase = f"clean:build:{os.path.basename(video_path)}"
            self._create_persistent_pipeline()
            deck = self._make_deck(video_path, random_start=random_start)
            self.pipeline.add(deck["bin"])
            mpad = self.mixer.request_pad_simple("sink_%u")
            deck["mpad"] = mpad
            mpad.set_property("zorder", 0)
            mpad.set_property("alpha", 1.0)
            self._layout_video_pad(mpad)
            if deck["gpad"].link(mpad) != Gst.PadLinkReturn.OK:
                raise RuntimeError("Initial deck link failed")
            self._active_deck = deck
            self.glshader = deck.get("shader")
            self._outgoing_deck = None
            self._pipe_switches = 0
            self._apply_uniforms()
        except Exception as e:
            print(f"[GStreamer] Errore build pipeline: {e}", flush=True)
            self.stop()
            if self.on_error:
                self.on_error(e, "")
            return False

        self._phase = f"clean:playing:{os.path.basename(video_path)}"
        ret = self.pipeline.set_state(Gst.State.PLAYING)
        if ret == Gst.StateChangeReturn.FAILURE:
            print("[GStreamer] Impossibile avviare pipeline", flush=True)
            self.stop()
            return False

        self.playing = True
        self.paused = False
        print(
            f"[GStreamer] Playing (clean): {os.path.basename(video_path)} effect={self.current_effect} rand={random_start}",
            flush=True,
        )
        self._phase = "idle"
        return True

    def play(self, random_start=False):
        """Avvia la riproduzione sulla pipeline glvideomixer (zero leak DMA-BUF)."""
        if not self.current_file:
            return False

        with self._lock:
            if (self.pipeline and self.playing
                    and self._active_deck is not None and self.mixer is not None):
                return self.switch_to(
                    self.current_file,
                    effect=self.current_effect,
                    intensity=self.effect_intensity,
                    random_start=random_start,
                )
            return self._start_clean_pipeline(self.current_file, random_start=random_start)

    def stop(self):
        """Ferma la riproduzione rimuovendo prima tutti i probe/signal (zero cicli C<->Python, dmabuf=0, fds piatti)."""
        with self._lock:
            # 1. Salva GstGLDisplay condiviso se non ancora catturato
            if self._gl_display_ctx is None and self.sink is not None:
                try:
                    ctx = self.sink.get_context("gst.gl.GLDisplay")
                    if ctx is not None:
                        self._gl_display_ctx = ctx
                except Exception:
                    pass
            # 2. Rimuove TUTTI i pad probe e signal handler PRIMA di NULL (spezza ogni ciclo C<->Python!)
            for pad, pid in self._probes:
                try:
                    pad.remove_probe(pid)
                except Exception:
                    pass
            self._probes = []
            self._cleanup_deck_callbacks(self._active_deck)
            self._cleanup_deck_callbacks(self._outgoing_deck)
            # 3. Ferma la pipeline e drena il bus
            pipe = self.pipeline
            if pipe is not None:
                self._phase = "stop:set_null"
                try:
                    pipe.set_state(Gst.State.NULL)
                except Exception:
                    pass
                try:
                    bus = pipe.get_bus()
                    if bus is not None:
                        while bus.pop() is not None:
                            pass
                except Exception:
                    pass
                self.pipeline = None
                self._seek_anchor_fraction = None
                self._seek_anchor_path = None
                self.mixer = None
                self.glshader = None
                self.glshader_color = None
                self._fused_shader = False
                self.sink = None
            self._slots = []
            self._active_slot = 0
            self._active_deck = None
            self._outgoing_deck = None
            self._pipe_switches = 0
            self._camera_bin = None
            self._camera_src = None
            self._camera_shader = None
            self._camera_gpad = None
            self._camera_mpad = None
            self._camera_mode = None
            self._mixer_last_pts = Gst.CLOCK_TIME_NONE
            self._xfade_dur = 0.0
            self._xfade_waiting_seek = False
            self._xfade_waiting_preroll = False
            self._xfade_pending_cut = False
            self.playing = False
            self.paused = False
            self._last_applied_intensity = None
            self._last_uber_vals = None
            self._last_uber_keys = ()
            with self._fps_lock:
                self._measured_fps = 0.0
            del pipe
            gc.collect()
            self._phase = "stopped"

    def pause(self, pause=True):
        """Mette in pausa / riprende."""
        if not self.pipeline:
            return
        with self._lock:
            if pause:
                self.pipeline.set_state(Gst.State.PAUSED)
                self.paused = True
            else:
                self.pipeline.set_state(Gst.State.PLAYING)
                self.paused = False

    def set_intensity(self, v):
        """Aggiorna gli uniform se delta > 0.03, o sempre per glitch cosi' il seed resta animato."""
        v = float(v)
        self.effect_intensity = v
        if self.glshader is None:
            return
        if (self.current_effect == "glitch"
                or self._last_applied_intensity is None
                or abs(v - self._last_applied_intensity) > 0.03):
            self._apply_uniforms()

    def set_effect(self, effect, intensity=None):
        """Cambia effetto in tempo reale via uniform (zero ricompilazione, zero deadlock)."""
        with self._lock:
            if intensity is not None:
                self.effect_intensity = float(intensity)
            if effect != self.current_effect:
                self.current_effect = effect
                self._last_applied_intensity = None
                self._apply_uniforms()
                print(f"[GStreamer] Effect uniform-swap -> {effect}", flush=True)
            elif (self.glshader or self.glshader_color) and intensity is not None:
                self.set_intensity(intensity)

    def seek(self, seconds):
        """Salta a un tempo (secondi) nel video corrente."""
        with self._lock:
            if not self.pipeline or not self.playing:
                return False
            nanoseconds = int(max(0.0, float(seconds)) * Gst.SECOND)
            if self.mixer is None:
                return bool(
                    self.pipeline.seek_simple(
                        Gst.Format.TIME,
                        Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
                        nanoseconds,
                    )
                )
            if not self._active_deck or not self._active_deck.get("bin"):
                return False
            if self._outgoing_deck is not None:
                self._finish_crossfade()
            return self._seek_deck_or_pipeline(self._active_deck, nanoseconds)

    def _seek_to_fraction(self, fraction, label):
        """Seek the active deck to ``fraction`` of its duration (lock held by caller)."""
        now = time.time()
        if now - self._last_seek_t < 0.80:
            return False
        if self.mixer is None:
            ok_dur, dur = self.pipeline.query_duration(Gst.Format.TIME)
            if not (ok_dur and dur > 4 * Gst.SECOND):
                return False
            frac = random.uniform(0.05, 0.75) if fraction is None else float(fraction)
            target = int(dur * frac)
            self._last_seek_t = now
            ok = self.pipeline.seek_simple(
                Gst.Format.TIME,
                Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
                target,
            )
            if ok:
                self._seek_anchor_fraction = frac
                self._seek_anchor_path = self.current_file
            print(f"[GStreamer] {label} (smooth) -> {target/1e9:.1f}s/{dur/1e9:.1f}s (ok={ok})", flush=True)
            return bool(ok)

        if not self._active_deck or not self._active_deck.get("bin"):
            return False
        _st = self._active_deck.get("st", {})
        if (self._active_deck.get("pending_random_seek")
                or not _st.get("first_frame")
                or time.time() - _st.get("first_frame_t", 0.0) < 0.30):
            return False
        if self._outgoing_deck is not None:
            self._finish_crossfade()
        b = self._active_deck["bin"]
        self._phase = f"seek:dur:{os.path.basename(self._active_deck.get('path') or '')}"
        ok_dur, dur = b.query_duration(Gst.Format.TIME)
        if not (ok_dur and dur > 4 * Gst.SECOND):
            self._phase = "idle"
            return False
        frac = random.uniform(0.05, 0.75) if fraction is None else float(fraction)
        target = int(dur * frac)
        self._last_seek_t = now
        self._phase = f"seek:simple:{label}:{os.path.basename(self._active_deck.get('path') or '')}:{target/1e9:.1f}s"
        ok = self._seek_deck_or_pipeline(self._active_deck, target)
        if ok:
            self._seek_anchor_fraction = frac
            self._seek_anchor_path = self._active_deck.get("path")
        print(f"[GStreamer] {label} -> {target/1e9:.1f}s/{dur/1e9:.1f}s (ok={ok})", flush=True)
        self._phase = "idle"
        return bool(ok)

    def seek_new_random(self):
        """Choose and seek to a new random anchor point (5%..75%)."""
        with self._lock:
            if not self.pipeline or not self.playing:
                return False
            return self._seek_to_fraction(None, "New random point")

    def seek_repeat_random(self):
        """Seek back to the exact anchor fraction chosen most recently."""
        with self._lock:
            if not self.pipeline or not self.playing:
                return False
            frac = self._seek_anchor_fraction
            cur_path = self.current_file
            if self.mixer is not None and self._active_deck:
                cur_path = self._active_deck.get("path")
            if frac is None or (self._seek_anchor_path and cur_path
                                and self._seek_anchor_path != cur_path):
                return self._seek_to_fraction(None, "New random point")
            return self._seek_to_fraction(frac, "Repeat random point")

    def seek_random(self):
        """Legacy/manual seek: always choose a new random anchor point."""
        return self.seek_new_random()

    def get_state(self):
        """Ritorna lo stato attuale."""
        if not self.pipeline:
            return "null"
        _, state, _ = self.pipeline.get_state(Gst.SECOND)
        if state == Gst.State.PLAYING:
            return "playing"
        if state == Gst.State.PAUSED:
            return "paused"
        if state == Gst.State.READY:
            return "ready"
        if state == Gst.State.NULL:
            return "null"
        return "unknown"

    def cleanup(self):
        """Rilascia tutte le risorse."""
        self.stop()


if __name__ == "__main__":
    video = sys.argv[1] if len(sys.argv) > 1 else "/home/nicola/vj/media/2010/mary[0].mp4"
    effect = sys.argv[2] if len(sys.argv) > 2 else "invert"
    duration = float(sys.argv[3]) if len(sys.argv) > 3 else 6.0

    errors = []
    renderer = GStreamerRenderer(
        {"renderer": "gstreamer", "crossfade_seconds": 1.2},
        on_error=lambda e, d: errors.append((str(e), str(d))),
    )
    renderer.loop = True

    if not os.path.exists(video):
        print(f"Video non trovato: {video}", flush=True)
        sys.exit(1)

    renderer.load(video, effect=effect, intensity=0.7)
    if not renderer.play():
        sys.exit(1)

    t0 = time.time()
    while time.time() - t0 < duration:
        ev = renderer.poll()
        if ev == "error":
            break
        time.sleep(0.05)

    print("Measured FPS:", renderer.get_fps(), flush=True)
    renderer.stop()
    sys.exit(1 if errors else 0)
