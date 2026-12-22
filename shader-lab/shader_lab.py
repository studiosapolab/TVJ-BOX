#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Shader Lab - banco di prova shader GLSL ES 1.00 su Mali-400 (lima) + GStreamer.

Pipeline: sorgente (video test / immagine / video) -> glupload -> glcolorconvert
          -> glshader (frammento da shaders/*.frag) -> glimagesink (finestra su :0).
Interfaccia web locale (default http://0.0.0.0:8090): scelta shader, sorgente,
canvas, slider degli uniform, tempo/BPM, auto-cycle, FPS e CPU live.
"""

import gc
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SHADERS_DIR = os.path.join(BASE_DIR, "shaders")
MEDIA_DIR = os.path.join(BASE_DIR, "media")
MANIFEST_PATH = os.path.join(BASE_DIR, "shaders.json")
UI_PATH = os.path.join(BASE_DIR, "ui.html")
PORT = int(os.environ.get("SHADER_LAB_PORT", "8090"))
IMAGE_EXT = (".png", ".jpg", ".jpeg")
VIDEO_EXT = (".ogv", ".mp4", ".webm", ".mkv", ".avi", ".mov", ".m4v", ".ts")

# Ambiente EGL/GLES2/X11 per Lima (Mali-400) - deve precedere Gst.init().
os.environ.setdefault("GST_GL_PLATFORM", "egl")
os.environ.setdefault("GST_GL_API", "gles2")
os.environ.setdefault("GST_GL_WINDOW", "x11")
os.environ.setdefault("DISPLAY", ":0")
os.environ.setdefault("XAUTHORITY", os.path.expanduser("~/.Xauthority"))
_xdg = os.environ.setdefault("XDG_RUNTIME_DIR", f"/tmp/runtime-{os.environ.get('USER', 'tvj')}")
try:
    os.makedirs(_xdg, mode=0o700, exist_ok=True)
except OSError:
    pass

import gi  # noqa: E402
gi.require_version("Gst", "1.0")
from gi.repository import Gst, GLib, GObject  # noqa: E402

Gst.init(None)
GLib.set_prgname("shader-lab")

PATTERNS = [
    ("ball", "Palla rimbalzante (moto)"),
    ("smpte", "Barre SMPTE"),
    ("smpte-rp-219", "Barre SMPTE RP-219"),
    ("pinwheel", "Pinwheel (moto)"),
    ("snow", "Neve / rumore (moto)"),
    ("checkers-4", "Scacchiera 4 (moto)"),
    ("checkers-8", "Scacchiera 8 (moto)"),
    ("circular", "Circolare (moto)"),
    ("zone-plate", "Zone plate"),
    ("gradient", "Gradiente"),
    ("blink", "Blink"),
    ("bar", "Barra (moto)"),
]
CANVASES = [
    [512, 288, "512×288 (canvas VJ)"],
    [640, 360, "640×360"],
    [854, 480, "854×480"],
    [1024, 576, "1024×576"],
    [1280, 720, "1280×720"],
]
CLK_TCK = os.sysconf("SC_CLK_TCK")


def f32(v):
    return GObject.Value(GObject.TYPE_FLOAT, float(v))


def read_jiffies(pid):
    try:
        with open("/proc/%d/stat" % pid, "r") as f:
            rest = f.read().rsplit(")", 1)[1].split()
        return int(rest[11]) + int(rest[12])
    except Exception:
        return None


def find_pid(name):
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open("/proc/%s/comm" % entry, "r") as f:
                if f.read().strip() == name:
                    return int(entry)
        except Exception:
            continue
    return None


def gl_renderer_info():
    try:
        out = subprocess.run(["glxinfo", "-B"], capture_output=True, text=True, timeout=6).stdout
        for line in out.splitlines():
            if "OpenGL renderer string" in line:
                return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return "Mali400 (lima)"


def display_size():
    try:
        out = subprocess.run(["xrandr", "--current"], capture_output=True, text=True, timeout=5).stdout
        for tok in out.split():
            if tok == "current":
                pass
        parts = out.split("current", 1)[1].split()
        return int(parts[0]), int(parts[2])
    except Exception:
        return 1680, 1050


class ShaderLab:
    def __init__(self):
        self.lock = threading.RLock()
        self.cmds = queue.Queue()
        self.loop = GLib.MainLoop()
        self.pipeline = None
        self.shader_el = None
        self.watch_id = 0
        self.probes = []
        self.frames = 0
        self.frame_mark = 0
        self.fps = 0.0
        self.app_cpu = 0.0
        self.xorg_cpu = 0.0
        self.err = ""
        self.info = ""
        self.build_mono = 0.0
        self.build_frames = 0
        self.last_good = "passthrough"
        self.eos_rebuilds = 0
        self.running = False
        self.xorg_pid = find_pid("Xorg")
        self.self_pid = os.getpid()
        self.gl_info = gl_renderer_info()
        self.screen = display_size()
        self.t = 0.0
        self.tick_mono = time.monotonic()
        self.stat_mono = time.monotonic()
        self.stat_jiffies = (read_jiffies(self.self_pid), read_jiffies(self.xorg_pid) if self.xorg_pid else None)
        self.cycle_t = 0.0
        self.pulse = 0.0
        self.win_id = None
        self.title_mono = 0.0

        self.shaders = []
        self.shader_map = {}
        self.reload_manifest(quiet=True)
        first = self.shaders[0]["id"] if self.shaders else "passthrough"
        self.settings = {
            "shader": first,
            "source": {"kind": "pattern", "value": "ball"},
            "canvas": [512, 288],
            "uniforms": self.default_uniforms(first),
            "time_speed": 1.0,
            "paused": False,
            "bpm": 120.0,
            "pulse_amount": 0.8,
            "cycle": {"enabled": False, "seconds": 8.0},
        }

    # ------------------------------------------------------------ manifest
    def reload_manifest(self, quiet=False):
        shaders = []
        try:
            with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            for item in data.get("shaders", []):
                path = os.path.join(SHADERS_DIR, item.get("file", ""))
                if os.path.isfile(path):
                    entry = dict(item)
                    entry["uniforms"] = [
                        {
                            "name": str(u["name"]),
                            "label": str(u.get("label", u["name"])),
                            "min": float(u.get("min", 0.0)),
                            "max": float(u.get("max", 1.0)),
                            "default": float(u.get("default", 0.0)),
                        }
                        for u in item.get("uniforms", [])
                    ]
                    shaders.append(entry)
        except Exception as exc:
            if not quiet:
                print("[shader-lab] manifest non valido: %s" % exc, flush=True)
            for fn in sorted(os.listdir(SHADERS_DIR)):
                if fn.endswith(".frag"):
                    sid = fn[:-5]
                    if sid == "passthrough":
                        continue
                    shaders.append({"id": sid, "name": sid, "desc": "", "file": fn,
                                    "uniforms": [{"name": "u_amt", "label": "Intensità", "min": 0.0, "max": 1.5, "default": 1.0}]})
        self.shaders = shaders
        self.shader_map = {s["id"]: s for s in shaders}

    def default_uniforms(self, sid):
        sh = self.shader_map.get(sid)
        if not sh:
            return {}
        return {u["name"]: u["default"] for u in sh.get("uniforms", [])}

    def media_files(self):
        try:
            files = sorted(os.listdir(MEDIA_DIR))
        except OSError:
            return {"images": [], "videos": []}
        return {
            "images": [f for f in files if f.lower().endswith(IMAGE_EXT)],
            "videos": [f for f in files if f.lower().endswith(VIDEO_EXT)],
        }

    def snapshot(self):
        with self.lock:
            return {
                "settings": json.loads(json.dumps(self.settings)),
                "shaders": self.shaders,
                "patterns": [{"id": p, "label": l} for p, l in PATTERNS],
                "canvases": CANVASES,
                "media": self.media_files(),
                "stats": {
                    "fps": round(self.fps, 1),
                    "app_cpu": round(self.app_cpu, 1),
                    "xorg_cpu": round(self.xorg_cpu, 1),
                    "error": self.err,
                    "info": self.info,
                    "running": self.running,
                    "time": round(self.t, 2),
                    "pulse": round(self.pulse, 3),
                    "gl": self.gl_info,
                    "last_good": self.last_good,
                },
            }

    # ------------------------------------------------------------ commands
    def submit(self, cmd):
        self.cmds.put(cmd)

    def _drain(self):
        while True:
            try:
                cmd = self.cmds.get_nowait()
            except queue.Empty:
                break
            try:
                self._handle_cmd(cmd)
            except Exception as exc:
                print("[shader-lab] cmd error: %s" % exc, flush=True)
                self.err = "Errore comando: %s" % exc

    def _handle_cmd(self, cmd):
        action = cmd.get("cmd")
        with self.lock:
            if action == "set_shader":
                self._apply_shader(str(cmd.get("id", "")), rebuild=True)
            elif action == "set_source":
                kind = cmd.get("kind")
                value = str(cmd.get("value", ""))
                if kind == "pattern" and any(p == value for p, _ in PATTERNS):
                    self.settings["source"] = {"kind": "pattern", "value": value}
                    self._rebuild("sorgente")
                elif kind in ("image", "video"):
                    path = value if os.path.isabs(value) else os.path.join(MEDIA_DIR, value)
                    if os.path.isfile(path):
                        self.settings["source"] = {"kind": kind, "value": value}
                        self._rebuild("sorgente")
                    else:
                        self.err = "File non trovato: %s" % value
                else:
                    self.err = "Sorgente non valida"
            elif action == "set_canvas":
                try:
                    w, h = int(cmd.get("w", 512)), int(cmd.get("h", 288))
                    if 160 <= w <= 1920 and 90 <= h <= 1080:
                        self.settings["canvas"] = [w, h]
                        self._rebuild("canvas")
                except Exception:
                    pass
            elif action == "set_uniform":
                name = str(cmd.get("name", ""))
                cur = self.settings["uniforms"]
                if name in cur:
                    sh = self.shader_map.get(self.settings["shader"], {})
                    spec = next((u for u in sh.get("uniforms", []) if u["name"] == name), None)
                    val = float(cmd.get("value", cur[name]))
                    if spec:
                        val = min(spec["max"], max(spec["min"], val))
                    cur[name] = val
                    self._apply_uniforms()
            elif action == "set_time":
                if "speed" in cmd:
                    self.settings["time_speed"] = min(5.0, max(0.0, float(cmd["speed"])))
                if "paused" in cmd:
                    self.settings["paused"] = bool(cmd["paused"])
            elif action == "set_bpm":
                if "bpm" in cmd:
                    self.settings["bpm"] = min(240.0, max(30.0, float(cmd["bpm"])))
                if "pulse_amount" in cmd:
                    self.settings["pulse_amount"] = min(2.0, max(0.0, float(cmd["pulse_amount"])))
            elif action == "set_cycle":
                if "enabled" in cmd:
                    self.settings["cycle"]["enabled"] = bool(cmd["enabled"])
                    self.cycle_t = 0.0
                if "seconds" in cmd:
                    self.settings["cycle"]["seconds"] = min(120.0, max(1.0, float(cmd["seconds"])))
            elif action == "cycle_next":
                self._cycle_next()
            elif action == "uniforms_reset":
                sid = self.settings["shader"]
                self.settings["uniforms"] = self.default_uniforms(sid)
                self._apply_uniforms()
            elif action == "reload":
                self.reload_manifest()
                if self.settings["shader"] not in self.shader_map and self.shaders:
                    self.settings["shader"] = self.shaders[0]["id"]
                self.settings["uniforms"] = self.default_uniforms(self.settings["shader"])
                self._rebuild("ricarica")
            elif action == "quit":
                self.loop.quit()
            elif action == "ping":
                self.info = "pong"

    def _apply_shader(self, sid, rebuild=True):
        if sid not in self.shader_map:
            self.err = "Shader sconosciuto: %s" % sid
            return
        self.settings["shader"] = sid
        self.settings["uniforms"] = self.default_uniforms(sid)
        self.cycle_t = 0.0
        if rebuild:
            self._rebuild("shader")

    def _cycle_next(self):
        if not self.shaders:
            return
        ids = [s["id"] for s in self.shaders]
        cur = self.settings["shader"]
        nxt = ids[(ids.index(cur) + 1) % len(ids)] if cur in ids else ids[0]
        self._apply_shader(nxt, rebuild=True)

    # ------------------------------------------------------------ pipeline
    def _teardown(self):
        if self.watch_id:
            try:
                GLib.source_remove(self.watch_id)
            except Exception:
                pass
            self.watch_id = 0
        for pad, pid in self.probes:
            try:
                pad.remove_probe(pid)
            except Exception:
                pass
        self.probes = []
        pipe = self.pipeline
        self.pipeline = None
        self.shader_el = None
        self.win_id = None
        self.running = False
        if pipe is not None:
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
            del pipe
            gc.collect()

    def _desc_for(self, W, H):
        src = self.settings["source"]
        tail = " ! glupload ! glcolorconvert ! glshader name=shader ! glimagesink name=sink sync=true"
        if src["kind"] == "pattern":
            return ("videotestsrc name=src ! video/x-raw,width=%d,height=%d,framerate=30/1 ! videoconvert" % (W, H)) + tail
        if src["kind"] == "image":
            ext = os.path.splitext(src["value"])[1].lower()
            dec = "jpegdec" if ext in (".jpg", ".jpeg") else "pngdec"
            return ("filesrc name=src ! %s ! videoconvert ! imagefreeze ! videorate ! videoscale add-borders=true "
                    "! video/x-raw,width=%d,height=%d,framerate=30/1,pixel-aspect-ratio=1/1" % (dec, W, H)) + tail
        return ("uridecodebin name=src ! videoconvert ! videorate ! videoscale add-borders=true "
                "! video/x-raw,width=%d,height=%d,framerate=30/1,pixel-aspect-ratio=1/1" % (W, H)) + tail

    def _rebuild(self, reason):
        self._teardown()
        self.err = ""
        sid = self.settings["shader"]
        sh = self.shader_map.get(sid)
        if not sh:
            self.err = "Nessuno shader valido"
            return False
        W, H = self.settings["canvas"]
        src = self.settings["source"]
        desc = self._desc_for(W, H)
        try:
            pipe = Gst.parse_launch(desc)
            el_src = pipe.get_by_name("src")
            if src["kind"] == "pattern":
                el_src.set_property("pattern", src["value"])
            else:
                path = src["value"] if os.path.isabs(src["value"]) else os.path.join(MEDIA_DIR, src["value"])
                if src["kind"] == "image":
                    el_src.set_property("location", path)
                else:
                    el_src.set_property("uri", Gst.filename_to_uri(path))
            shader_el = pipe.get_by_name("shader")
            with open(os.path.join(SHADERS_DIR, sh["file"]), "r", encoding="utf-8") as f:
                frag = f.read()
            shader_el.set_property("fragment", frag)
            self.pipeline = pipe
            self.shader_el = shader_el
            self._apply_uniforms()
            self.frames = 0
            self.frame_mark = 0
            self.build_frames = 0
            self.build_mono = time.monotonic()
            pad = shader_el.get_static_pad("src")
            if pad is not None:
                self.probes.append((pad, pad.add_probe(Gst.PadProbeType.BUFFER, self._on_frame)))
            bus = pipe.get_bus()
            self.watch_id = bus.add_watch(GLib.PRIORITY_DEFAULT, self._on_bus)
            ret = pipe.set_state(Gst.State.PLAYING)
            if ret == Gst.StateChangeReturn.FAILURE:
                self.err = "Avvio pipeline fallito (%s)" % desc
                self._teardown()
                return False
            self.running = True
            GLib.timeout_add(700, self._position_window)
            return True
        except Exception as exc:
            self.err = "Errore pipeline: %s" % exc
            self._teardown()
            return False

    def _on_frame(self, pad, info):
        self.frames += 1
        return Gst.PadProbeReturn.OK

    def _on_bus(self, bus, msg):
        mtype = msg.type
        if mtype == Gst.MessageType.ERROR:
            err, debug = msg.parse_error()
            text = str(err.message)
            if debug:
                text += " | " + str(debug)
            text = text.replace("\n", " ")[:700]
            src = msg.src.get_name() if msg.src is not None else "?"
            self._handle_error("[%s] %s" % (src, text))
        elif mtype == Gst.MessageType.EOS:
            GLib.idle_add(self._on_eos)
        return True

    def _handle_error(self, text):
        self.err = text
        print("[shader-lab] ERRORE: %s" % text, flush=True)
        sid = self.settings["shader"]
        if sid != self.last_good and self.last_good in self.shader_map:
            self.err = "%s  ->  rollback a '%s'" % (text, self.last_good)
            GLib.idle_add(self._rollback)

    def _rollback(self):
        with self.lock:
            self.settings["shader"] = self.last_good
            self.settings["uniforms"] = self.default_uniforms(self.last_good)
            self._rebuild("rollback")
        return False

    def _on_eos(self):
        with self.lock:
            self.eos_rebuilds += 1
            self._rebuild("loop")
        return False

    def _apply_uniforms(self):
        el = self.shader_el
        if el is None:
            return
        try:
            st = Gst.Structure.new_empty("uniforms")
            st.set_value("u_time", f32(self.t % 3600.0))
            st.set_value("u_pulse", f32(self.pulse))
            W, H = self.settings["canvas"]
            st.set_value("u_aspect", f32(float(W) / float(H)))
            st.set_value("u_height", f32(float(H)))
            for name, value in self.settings["uniforms"].items():
                st.set_value(name, f32(value))
            el.set_property("uniforms", st)
        except Exception as exc:
            print("[shader-lab] uniform warning: %s" % exc, flush=True)

    def _position_window(self):
        if not self.running:
            return False
        W, H = self.settings["canvas"]
        sw, sh = self.screen
        x = max(0, (sw - W) // 2)
        y = max(0, (sh - H - 48) // 2)
        env = dict(os.environ)
        try:
            out = subprocess.run(["wmctrl", "-l"], capture_output=True, text=True, timeout=5, env=env).stdout
            target = None
            for line in out.splitlines():
                low = line.lower()
                if ("shader lab" in low or "glimagesink" in low or "gstreamer" in low
                        or "opengl renderer" in low):
                    target = line.split()[0]
                    self.win_id = target
                    if "shader lab" not in low:
                        subprocess.run(["wmctrl", "-i", "-r", target, "-N", "Shader Lab"], capture_output=True, timeout=5, env=env)
                    break
            if target:
                subprocess.run(["wmctrl", "-i", "-r", target, "-e", "0,%d,%d,-1,-1" % (x, y)], capture_output=True, timeout=5, env=env)
        except Exception:
            pass
        return False

    # ------------------------------------------------------------ main tick
    def _update_stats(self, now):
        dt = now - self.stat_mono
        if dt < 1.0:
            return
        with self.lock:
            self.fps = (self.frames - self.frame_mark) / dt
            self.frame_mark = self.frames
            cur = (read_jiffies(self.self_pid), read_jiffies(self.xorg_pid) if self.xorg_pid else None)
            prev = self.stat_jiffies
            if cur[0] is not None and prev[0] is not None:
                self.app_cpu = 100.0 * (cur[0] - prev[0]) / CLK_TCK / dt
            if cur[1] is not None and prev[1] is not None:
                self.xorg_cpu = 100.0 * (cur[1] - prev[1]) / CLK_TCK / dt
            self.stat_jiffies = cur
            self.stat_mono = now
            if self.win_id:
                title = "Shader Lab | %s | %.0f fps" % (self.settings["shader"], self.fps)
                try:
                    subprocess.Popen(["wmctrl", "-i", "-r", self.win_id, "-N", title],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except Exception:
                    pass
            if (self.running and not self.err and self.last_good != self.settings["shader"]
                    and self.frames > self.build_frames + 3 and now - self.build_mono > 1.2):
                self.last_good = self.settings["shader"]

    def _tick(self):
        now = time.monotonic()
        dt = min(0.25, now - self.tick_mono)
        self.tick_mono = now
        self._drain()
        with self.lock:
            if not self.settings["paused"]:
                self.t += dt * float(self.settings["time_speed"])
            phase = (now * float(self.settings["bpm"]) / 60.0) % 1.0
            self.pulse = 2.7182818 ** (-phase * 5.0) * float(self.settings["pulse_amount"])
            cyc = self.settings["cycle"]
            if cyc.get("enabled") and self.running and not self.err:
                self.cycle_t += dt
                if self.cycle_t >= float(cyc.get("seconds", 8.0)):
                    self.cycle_t = 0.0
                    self._cycle_next()
            self._apply_uniforms()
        self._update_stats(now)
        return True

    def run(self):
        self._rebuild("avvio")
        GLib.timeout_add(33, self._tick)
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._quit_signal)
            except Exception:
                pass
        self.loop.run()
        self._teardown()

    def _quit_signal(self):
        self.loop.quit()
        return False


class Handler(BaseHTTPRequestHandler):
    lab = None

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            try:
                with open(UI_PATH, "r", encoding="utf-8") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            except Exception as exc:
                self._send(500, "ui.html mancante: %s" % exc, "text/plain; charset=utf-8")
        elif path == "/api/state":
            self._send(200, json.dumps(self.lab.snapshot()))
        elif path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
        else:
            self._send(404, json.dumps({"ok": False, "error": "not found"}))

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path != "/api/cmd":
            self._send(404, json.dumps({"ok": False, "error": "not found"}))
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(min(length, 65536)).decode("utf-8")
            cmd = json.loads(raw or "{}")
            if not isinstance(cmd, dict):
                raise ValueError("json object expected")
        except Exception as exc:
            self._send(400, json.dumps({"ok": False, "error": str(exc)}))
            return
        self.lab.submit(cmd)
        self._send(200, json.dumps({"ok": True}))


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    global PORT
    args = sys.argv[1:]
    if "--port" in args:
        i = args.index("--port")
        if i + 1 < len(args):
            PORT = int(args[i + 1])
    lab = ShaderLab()
    Handler.lab = lab
    srv = Server(("0.0.0.0", PORT), Handler)
    th = threading.Thread(target=srv.serve_forever, name="http", daemon=True)
    th.start()
    print("[shader-lab] UI su http://0.0.0.0:%d  (GL: %s, schermo %dx%d)" % (PORT, lab.gl_info, lab.screen[0], lab.screen[1]), flush=True)
    try:
        lab.run()
    finally:
        try:
            srv.shutdown()
        except Exception:
            pass
        print("[shader-lab] terminato", flush=True)


if __name__ == "__main__":
    main()
