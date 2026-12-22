#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MX9 4K Wi-Fi Fallback Hotspot & Captive Portal Setup
- Runs at boot after network-online.target.
- Waits up to 30s for a saved Wi-Fi/Ethernet connection with Internet access.
- If online: exits 0 cleanly without touching wlan0.
- If offline: scans nearby SSIDs, starts an AP on wlan0 (MX9-VJ-Setup / mx9vjsetup)
  with dnsmasq DHCP+DNS captive portal (incl. RFC 8910 option 114) and a threaded
  HTTP portal on http://10.42.0.1/ that pops up automatically on phones/PCs
  (WLED-style), letting the user choose between:
    1) Connecting to another Wi-Fi network (saves into /etc/netplan/45-wlan0-custom.yaml)
    2) Staying on the hotspot and opening the MX9 VJ web UI (http://10.42.0.1:8080/)
       while releasing OS captive-portal probes so the device stays connected.
    3) Retrying saved networks automatically every 180s ONLY when no client is
       connected to the AP and nobody confirmed staying on the hotspot (plus a
       manual "Riprova reti salvate" button).
"""

import html
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

IFACE = "wlan0"
AP_SSID = "MX9-VJ-Setup"
AP_PASS = "mx9vjsetup"
AP_IP = "10.42.0.1"
VJ_HTTP_URL = f"http://{AP_IP}:8080/"
VJ_HTTPS_URL = f"https://{AP_IP}:8443/"
PORTAL_URL = f"http://{AP_IP}/"
CAPPORT_URL = f"http://{AP_IP}/api/capport"
WAIT_SECONDS = 30
AUTO_RETRY_SECONDS = 180
AUTO_RETRY_WAIT = 25
SAVED_JSON = "/etc/mx9_wifi_saved.json"
NETPLAN_DIR = "/etc/netplan"
NETPLAN_OUT = "/etc/netplan/45-wlan0-custom.yaml"
HOSTAPD_CONF = "/tmp/mx9_hostapd.conf"
DNSMASQ_CONF = "/tmp/mx9_dnsmasq.conf"

# Common OS connectivity / captive-portal probe paths
ANDROID_PROBES = {
    "/generate_204",
    "/gen_204",
    "/connectivitycheck",
    "/check_network_status.txt",
    "/mobile/status.php",
}
APPLE_PROBES = {
    "/hotspot-detect.html",
    "/library/test/success.html",
    "/success.html",
}
WINDOWS_PROBES = {
    "/connecttest.txt",
    "/ncsi.txt",
    "/redirect",
}
FIREFOX_NM_PROBES = {
    "/canonical.html",
    "/success.txt",
    "/nm-check.txt",
}
CAPPORT_PATHS = {
    "/api/capport",
    "/.well-known/captive-portal",
}


def log(*a):
    print("[mx9-wifi %s]" % time.strftime("%H:%M:%S"), *a, flush=True)


def run(cmd, timeout=15):
    try:
        return subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout
        )
    except Exception as exc:
        log("cmd failed:", cmd, exc)
        return None


def has_ipv4(iface):
    r = run(["ip", "-4", "-br", "addr", "show", iface], timeout=5)
    if not r or r.returncode != 0:
        return None
    m = re.search(r"(\d+\.\d+\.\d+\.\d+)/\d+", r.stdout)
    return m.group(1) if m else None


def has_internet():
    for target in ("1.1.1.1", "8.8.8.8"):
        r = run(["ping", "-c", "1", "-W", "2", target], timeout=5)
        if r and r.returncode == 0:
            return True
    return False


def is_online():
    for iface in ("end0", IFACE):
        ip = has_ipv4(iface)
        if ip and not ip.startswith("10.42.0."):
            if has_internet():
                log(f"ONLINE via {iface} ({ip})")
                return True
    return False


def has_saved_networks():
    try:
        with open(SAVED_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and any(str(k).strip() for k in data.keys()):
            return True
    except Exception:
        pass
    try:
        for name in os.listdir(NETPLAN_DIR):
            if not name.endswith((".yaml", ".yml")):
                continue
            path = os.path.join(NETPLAN_DIR, name)
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                txt = f.read()
            if "wifis:" in txt and "access-points:" in txt:
                return True
    except Exception:
        pass
    return False


def has_ap_clients():
    # Fail-safe: if we cannot confirm the AP is empty, treat it as occupied.
    r = run(["iw", "dev", IFACE, "station", "dump"], timeout=5)
    if not r or r.returncode != 0:
        return True
    return bool(re.search(r"(?m)^Station\s+", r.stdout))


def wait_for_online(seconds):
    t0 = time.time()
    while time.time() - t0 < seconds:
        if is_online():
            return True
        time.sleep(2.0)
    return False


def scan_ssids(ap_active=False):
    if not ap_active:
        run(["ip", "link", "set", IFACE, "up"], timeout=5)
        cmd = ["iw", "dev", IFACE, "scan"]
    else:
        cmd = ["iw", "dev", IFACE, "scan", "ap-force"]
    r = run(cmd, timeout=12)
    if not r or r.returncode != 0:
        return None
    found = {}
    cur_sig = -100.0
    for line in r.stdout.splitlines():
        ms = re.search(r"signal:\s*(-?\d+(?:\.\d+)?)", line)
        if ms:
            cur_sig = float(ms.group(1))
        mn = re.match(r"^\s*SSID:\s*(.+)$", line)
        if mn:
            ssid = mn.group(1).strip()
            if ssid and ssid != AP_SSID and not ssid.startswith("\\x00"):
                if ssid not in found or cur_sig > found[ssid]:
                    found[ssid] = cur_sig
    return [k for k, _ in sorted(found.items(), key=lambda kv: kv[1], reverse=True)][:25]


def save_netplan_wifi(ssid, password):
    saved = {}
    try:
        with open(SAVED_JSON, "r", encoding="utf-8") as f:
            saved = json.load(f)
        if not isinstance(saved, dict):
            saved = {}
    except Exception:
        saved = {}

    saved[ssid] = password
    with open(SAVED_JSON, "w", encoding="utf-8") as f:
        json.dump(saved, f, indent=2)
    os.chmod(SAVED_JSON, 0o600)

    lines = [
        "network:",
        "  version: 2",
        "  renderer: networkd",
        "  wifis:",
        f"    {IFACE}:",
        "      optional: true",
        "      dhcp4: true",
        "      dhcp6: true",
        "      access-points:",
    ]
    for s, p in saved.items():
        s_esc = s.replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'        "{s_esc}":')
        if p:
            p_esc = p.replace("\\", "\\\\").replace('"', '\\"')
            lines.append("          auth:")
            lines.append('            key-management: "psk"')
            lines.append(f'            password: "{p_esc}"')
    with open(NETPLAN_OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(NETPLAN_OUT, 0o600)
    log(f"Saved Wi-Fi profile '{ssid}' to {NETPLAN_OUT}")


class HotspotManager:
    def __init__(self):
        self.lock = threading.Lock()
        self.hostapd = None
        self.dnsmasq = None
        self.ssids = []
        self.released_clients = set()
        self.done_event = threading.Event()
        self.stop_requested = False
        self.retry_requested = False
        self.saved_ssid = None
        self.ap_started_at = 0.0

    def reset_session(self):
        with self.lock:
            self.released_clients.clear()
            self.retry_requested = False
            self.saved_ssid = None
        self.done_event.clear()

    def is_released(self, client_ip):
        with self.lock:
            return client_ip in self.released_clients

    def any_released(self):
        with self.lock:
            return bool(self.released_clients)

    def release_client(self, client_ip):
        with self.lock:
            self.released_clients.add(client_ip)
        log(f"Client {client_ip} chose to stay on hotspot (captive checks released)")

    def unrelease_client(self, client_ip):
        with self.lock:
            self.released_clients.discard(client_ip)

    def request_retry(self, reason="manual"):
        with self.lock:
            self.retry_requested = True
        log(f"Retrying saved Wi-Fi networks ({reason})...")
        self.done_event.set()

    def request_stop(self):
        with self.lock:
            self.stop_requested = True
        self.done_event.set()

    def get_ssids(self):
        with self.lock:
            return list(self.ssids)

    def rescan_ssids(self):
        found = scan_ssids(ap_active=True)
        if found is None:
            log("Live AP rescan unsupported or failed; keeping cached SSID list")
            return False, self.get_ssids()
        with self.lock:
            self.ssids = found
        log(f"Live rescan found {len(found)} SSIDs: {found[:6]}")
        return True, list(found)

    def start_ap(self):
        log("Scanning nearby networks before starting AP...")
        self.ssids = scan_ssids(ap_active=False) or []
        log(f"Found {len(self.ssids)} SSIDs: {self.ssids[:6]}")

        # Stop any wpa_supplicant on wlan0
        run(["systemctl", "stop", f"netplan-wpa-{IFACE}.service"], timeout=5)
        run(["pkill", "-f", f"wpa_supplicant.*{IFACE}"], timeout=5)
        time.sleep(0.5)

        run(["ip", "addr", "flush", "dev", IFACE], timeout=5)
        run(["ip", "addr", "add", f"{AP_IP}/24", "dev", IFACE], timeout=5)
        run(["ip", "link", "set", IFACE, "up"], timeout=5)

        with open(HOSTAPD_CONF, "w", encoding="utf-8") as f:
            f.write(
                f"interface={IFACE}\n"
                f"driver=nl80211\n"
                f"ssid={AP_SSID}\n"
                f"hw_mode=g\n"
                f"channel=6\n"
                f"wmm_enabled=0\n"
                f"macaddr_acl=0\n"
                f"auth_algs=1\n"
                f"ignore_broadcast_ssid=0\n"
                f"wpa=2\n"
                f"wpa_passphrase={AP_PASS}\n"
                f"wpa_key_mgmt=WPA-PSK\n"
                f"rsn_pairwise=CCMP\n"
            )

        with open(DNSMASQ_CONF, "w", encoding="utf-8") as f:
            f.write(
                f"interface={IFACE}\n"
                f"listen-address={AP_IP}\n"
                f"bind-interfaces\n"
                f"dhcp-range=10.42.0.10,10.42.0.50,255.255.255.0,12h\n"
                f"dhcp-option=3,{AP_IP}\n"
                f"dhcp-option=6,{AP_IP}\n"
                f"dhcp-option=114,{CAPPORT_URL}\n"
                f"address=/#/{AP_IP}\n"
                f"no-resolv\n"
                f"log-facility=/tmp/mx9_dnsmasq.log\n"
            )

        log(f"Starting hostapd ({AP_SSID}) + dnsmasq (captive portal + RFC 8910) on {IFACE} ({AP_IP})...")
        self.hostapd = subprocess.Popen(
            ["hostapd", HOSTAPD_CONF], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        time.sleep(1.5)
        self.dnsmasq = subprocess.Popen(
            ["dnsmasq", "-k", "-C", DNSMASQ_CONF], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        self.ap_started_at = time.time()

    def stop_ap(self):
        for proc in (self.dnsmasq, self.hostapd):
            if proc:
                try:
                    proc.terminate()
                    proc.wait(timeout=4)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        self.dnsmasq = None
        self.hostapd = None
        run(["ip", "addr", "flush", "dev", IFACE], timeout=5)

    def _page_shell(self, inner_html, title="MX9 VJ — Hotspot & Wi-Fi"):
        return f"""<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<style>
*{{box-sizing:border-box}}
body{{background:#0b0c10;color:#eef1f6;font:15px/1.45 system-ui,-apple-system,sans-serif;margin:0;padding:16px;display:flex;justify-content:center}}
.wrap{{width:100%;max-width:440px;display:flex;flex-direction:column;gap:14px}}
.card{{background:#14161d;border:1px solid #262a36;border-radius:14px;padding:18px}}
.card.primary{{border-color:#00e5a055;background:linear-gradient(180deg,#12221d 0%,#14161d 100%)}}
h1{{margin:0 0 6px;font-size:21px;color:#00e5a0;letter-spacing:.2px}}
h2{{margin:0 0 6px;font-size:16px;color:#eef1f6}}
p{{margin:0 0 12px;color:#98a1b5;font-size:13px}}
.badge{{display:inline-block;background:#152b22;border:1px solid #00e5a0;color:#9fffde;font-size:11px;font-weight:700;padding:2px 8px;border-radius:999px;margin-bottom:8px}}
label{{display:block;margin:10px 0 4px;font-size:13px;color:#aab2c5}}
select,input{{width:100%;background:#0e1015;color:#eef1f6;border:1px solid #2e3444;border-radius:9px;padding:11px;font:inherit}}
.pwrow{{display:flex;gap:8px;align-items:center}}
.pwrow input{{flex:1}}
.btn,button{{display:block;width:100%;text-align:center;text-decoration:none;border:0;border-radius:9px;padding:12px 14px;font:inherit;font-weight:700;cursor:pointer;margin-top:12px}}
.btn-main{{background:#00e5a0;color:#05140d}}
.btn-wifi{{background:#22d3ee;color:#06171b}}
.btn-sec{{background:#1f2431;color:#eef1f6;border:1px solid #303748;font-weight:600}}
.btn-sm{{width:auto;margin-top:0;padding:10px 12px;font-size:13px;white-space:nowrap}}
.row{{display:flex;justify-content:space-between;align-items:center;gap:8px}}
.msg{{background:#152b22;border:1px solid #00e5a0;color:#b8ffe6;padding:10px 12px;border-radius:9px;margin-bottom:10px;font-size:13px}}
.msg.err{{background:#2b1519;border-color:#f87171;color:#fecaca}}
.hint{{font-size:12px;color:#7e879c;margin-top:10px;line-height:1.45}}
code{{background:#0e1015;border:1px solid #262a36;padding:1px 5px;border-radius:5px;color:#cbd5e1;font-size:12px}}
.urlbox{{background:#0e1015;border:1px solid #2e3444;border-radius:9px;padding:10px 12px;font-family:ui-monospace,monospace;font-size:14px;color:#00e5a0;text-align:center;margin:10px 0;word-break:break-all}}
</style></head><body><div class="wrap">{inner_html}</div></body></html>"""

    def render_page(self, msg="", is_error=False, released=False):
        ssids = self.get_ssids()
        opts = ""
        for s in ssids:
            es = html.escape(s)
            opts += f'<option value="{es}">{es}</option>'
        msg_cls = "msg err" if is_error else "msg"
        msg_html = f'<div class="{msg_cls}">{html.escape(msg)}</div>' if msg else ""
        status_badge = (
            '<div class="badge">Hotspot confermato — connessione mantenuta</div>'
            if released
            else f'<div class="badge">Hotspot attivo: {html.escape(AP_SSID)}</div>'
        )
        inner = f"""
<div class="card primary">
  {status_badge}
  <h1>MX9 VJ — Configurazione rete</h1>
  <p>Nessuna rete Wi-Fi salvata con internet trovata. Scegli se usare la box subito con l'hotspot oppure collegarla a una rete Wi-Fi.</p>
  {msg_html}
  <form method="POST" action="/stay">
    <button class="btn-main" type="submit">Rimani sull'hotspot e apri MX9 VJ</button>
  </form>
  <a class="btn btn-sec" href="{VJ_HTTP_URL}">Apri direttamente Interfaccia VJ (:8080)</a>
  <form method="POST" action="/retry">
    <button class="btn-sec" type="submit">Riprova reti salvate ora</button>
  </form>
  <div class="hint">
    Modalità offline: nessuna connessione internet necessaria. Dopo la conferma il telefono resterà connesso a <code>{html.escape(AP_SSID)}</code>. Se nessun dispositivo è connesso, la box ritenta automaticamente le reti salvate ogni {AUTO_RETRY_SECONDS // 60} min.
  </div>
</div>

<div class="card">
  <div class="row">
    <h2>Connetti a un'altra rete Wi-Fi</h2>
    <form method="POST" action="/rescan" style="margin:0">
      <button class="btn-sec btn-sm" type="submit">Aggiorna</button>
    </form>
  </div>
  <p>La rete verrà salvata come preferita. L'hotspot si chiuderà per collegarsi.</p>
  <form method="POST" action="/connect">
    <label>Reti rilevate ({len(ssids)})</label>
    <select onchange="if(this.value)document.getElementById('ssid').value=this.value">
      <option value="">-- seleziona una rete --</option>
      {opts}
    </select>
    <label>Nome rete (SSID)</label>
    <input id="ssid" name="ssid" required placeholder="Nome Wi-Fi">
    <label>Password Wi-Fi</label>
    <div class="pwrow">
      <input id="pw" name="password" type="password" placeholder="Lascia vuoto se aperta">
      <button type="button" class="btn-sec btn-sm" onclick="var i=document.getElementById('pw');i.type=i.type==='password'?'text':'password'">Mostra</button>
    </div>
    <button class="btn-wifi" type="submit">Salva e Connetti al Wi-Fi</button>
  </form>
</div>
"""
        return self._page_shell(inner)

    def render_stay_page(self):
        inner = f"""
<div class="card primary">
  <div class="badge">Hotspot confermato</div>
  <h1>Pronto per MX9 VJ offline</h1>
  <p>Il controllo rete del dispositivo è stato sbloccato: ora resterà connesso a <code>{html.escape(AP_SSID)}</code> senza richiedere di nuovo l'accesso.</p>
  <a class="btn btn-main" href="{VJ_HTTP_URL}">Apri Interfaccia VJ</a>
  <div class="urlbox">{html.escape(VJ_HTTP_URL)}</div>
  <a class="btn btn-sec" href="{VJ_HTTPS_URL}">Apri HTTPS (:8443 per camera telefono)</a>
  <a class="btn btn-sec" href="/">← Torna alla scelta Wi-Fi</a>
  <div class="hint">
    Se ti trovi nel popup automatico del telefono e il pulsante non apre la porta <code>8080</code>, premi <b>Fine / Usa questa rete</b> e apri <code>{html.escape(VJ_HTTP_URL)}</code> nel browser (Chrome/Safari). Per cambiare Wi-Fi in seguito visita <code>{html.escape(PORTAL_URL)}</code>.
  </div>
</div>
"""
        return self._page_shell(inner, title="MX9 VJ — Hotspot confermato")

    def render_retry_page(self):
        inner = f"""
<div class="card primary">
  <div class="badge">Tentativo di riconnessione</div>
  <h1>Riprovo le reti salvate</h1>
  <p>Sto chiudendo temporaneamente l'hotspot <code>{html.escape(AP_SSID)}</code> per verificare se una rete Wi-Fi salvata è tornata disponibile.</p>
  <p>Se la box si connette, collega anche il telefono/PC alla stessa rete e apri:</p>
  <div class="urlbox">http://rk322x-box.local:8080/</div>
  <div class="hint">
    Se nessuna rete salvata risponde entro {AUTO_RETRY_WAIT} secondi, l'hotspot <code>{html.escape(AP_SSID)}</code> si riaccenderà automaticamente.
  </div>
</div>
"""
        return self._page_shell(inner, title="MX9 VJ — Riconnessione Wi-Fi")

    def render_connecting_page(self, ssid):
        es = html.escape(ssid)
        inner = f"""
<div class="card primary">
  <div class="badge">Connessione in corso</div>
  <h1>Rete «{es}» salvata</h1>
  <p>Sto chiudendo l'hotspot <code>{html.escape(AP_SSID)}</code> per collegare la box a <b>{es}</b>.</p>
  <p>Collega anche il telefono/PC a <b>{es}</b> e apri:</p>
  <div class="urlbox">http://rk322x-box.local:8080/</div>
  <div class="hint">
    Nota: l'indirizzo IP della box potrebbe cambiare via DHCP sulla nuova rete. Se non si connette (es. password errata), al prossimo riavvio tornerà l'hotspot <code>{html.escape(AP_SSID)}</code>.
  </div>
</div>
"""
        return self._page_shell(inner, title="MX9 VJ — Connessione Wi-Fi")


def run_portal(mgr):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _client_ip(self):
            return self.client_address[0] if self.client_address else ""

        def _host_only(self):
            host = (self.headers.get("Host") or "").strip().lower()
            if host.startswith("["):
                return host
            return host.split(":", 1)[0]

        def _send(self, code, content_type=None, body=b"", extra_headers=None, is_head=False):
            try:
                self.send_response(code)
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
                self.send_header("Pragma", "no-cache")
                self.send_header("Connection", "close")
                if extra_headers:
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                if content_type:
                    self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if not is_head and body:
                    self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        def _html(self, code, body, is_head=False):
            self._send(code, "text/html; charset=utf-8", body.encode("utf-8"), is_head=is_head)

        def _redirect(self, location, is_head=False):
            self._send(302, extra_headers={"Location": location}, is_head=is_head)

        def _handle_get(self, is_head=False):
            parsed = urllib.parse.urlparse(self.path)
            p = parsed.path
            pl = p.lower()
            cip = self._client_ip()
            released = mgr.is_released(cip)
            host = self._host_only()
            ua = (self.headers.get("User-Agent") or "").lower()

            # RFC 8910 Captive Portal API (iOS 14+, macOS, Android 11+)
            if pl in CAPPORT_PATHS:
                payload = (
                    {"captive": False}
                    if released
                    else {
                        "captive": True,
                        "user-portal-url": PORTAL_URL,
                        "can-extend-session": False,
                    }
                )
                self._send(
                    200,
                    "application/captive+json",
                    json.dumps(payload).encode("utf-8"),
                    is_head=is_head,
                )
                return

            # OS connectivity probes: hijack until user chooses "stay on hotspot",
            # then answer "online" so the device keeps the Wi-Fi connection.
            if pl in ANDROID_PROBES or pl.startswith("/generate_204"):
                if released:
                    self._send(204, is_head=is_head)
                else:
                    self._redirect(PORTAL_URL, is_head=is_head)
                return

            if pl in APPLE_PROBES or "captivenetworksupport" in ua:
                if released:
                    self._html(
                        200,
                        "<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>",
                        is_head=is_head,
                    )
                else:
                    self._redirect(PORTAL_URL, is_head=is_head)
                return

            if pl in WINDOWS_PROBES:
                if released:
                    if pl == "/connecttest.txt":
                        self._send(200, "text/plain; charset=utf-8", b"Microsoft Connect Test", is_head=is_head)
                    elif pl == "/ncsi.txt":
                        self._send(200, "text/plain; charset=utf-8", b"Microsoft NCSI", is_head=is_head)
                    else:
                        self._send(204, is_head=is_head)
                else:
                    self._redirect(PORTAL_URL, is_head=is_head)
                return

            if pl in FIREFOX_NM_PROBES:
                if released:
                    if pl == "/success.txt":
                        self._send(200, "text/plain; charset=utf-8", b"success\n", is_head=is_head)
                    elif pl == "/nm-check.txt":
                        self._send(
                            200, "text/plain; charset=utf-8", b"NetworkManager is online\n", is_head=is_head
                        )
                    else:
                        self._html(
                            200,
                            '<meta http-equiv="refresh" content="0;url=https://support.mozilla.org/kb/captive-portal"/>',
                            is_head=is_head,
                        )
                else:
                    self._redirect(PORTAL_URL, is_head=is_head)
                return

            if pl == "/favicon.ico":
                self._send(204, is_head=is_head)
                return

            # Ensure the browser lands on http://10.42.0.1/ rather than e.g. http://google.com/
            if host and host != AP_IP:
                self._redirect(PORTAL_URL, is_head=is_head)
                return

            if pl == "/stay":
                mgr.release_client(cip)
                self._html(200, mgr.render_stay_page(), is_head=is_head)
                return

            if pl == "/vj":
                mgr.release_client(cip)
                self._redirect(VJ_HTTP_URL, is_head=is_head)
                return

            if pl in ("/", "/index.html"):
                self._html(200, mgr.render_page(released=released), is_head=is_head)
                return

            self._redirect(PORTAL_URL, is_head=is_head)

        def do_GET(self):
            self._handle_get(is_head=False)

        def do_HEAD(self):
            self._handle_get(is_head=True)

        def do_POST(self):
            p = urllib.parse.urlparse(self.path).path.lower()
            cip = self._client_ip()
            try:
                n = min(max(int(self.headers.get("Content-Length") or 0), 0), 65536)
            except ValueError:
                n = 0
            raw = self.rfile.read(n).decode("utf-8", "ignore") if n else ""

            if p == "/stay":
                mgr.release_client(cip)
                self._html(200, mgr.render_stay_page())
                return

            if p == "/retry":
                self._html(200, mgr.render_retry_page())
                threading.Timer(1.2, mgr.request_retry, args=("manual",)).start()
                return

            if p == "/rescan":
                ok, ssids = mgr.rescan_ssids()
                if ok:
                    msg = f"Scansione completata: {len(ssids)} reti rilevate."
                    self._html(200, mgr.render_page(msg=msg, released=mgr.is_released(cip)))
                else:
                    msg = "Impossibile aggiornare la lista mentre l'hotspot è attivo (driver Wi-Fi). Puoi inserire l'SSID manualmente."
                    self._html(200, mgr.render_page(msg=msg, is_error=True, released=mgr.is_released(cip)))
                return

            if p != "/connect":
                self._redirect(PORTAL_URL)
                return

            form = urllib.parse.parse_qs(raw)
            ssid = (form.get("ssid") or [""])[0].strip()
            pw = (form.get("password") or [""])[0]
            if not ssid:
                self._html(
                    400,
                    mgr.render_page(
                        msg="Inserisci un nome rete (SSID) valido.",
                        is_error=True,
                        released=mgr.is_released(cip),
                    ),
                )
                return
            save_netplan_wifi(ssid, pw)
            mgr.saved_ssid = ssid
            self._html(200, mgr.render_connecting_page(ssid))
            threading.Timer(1.5, mgr.done_event.set).start()

    class ReusableThreadingHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = ReusableThreadingHTTPServer(("0.0.0.0", 80), Handler)
    srv.timeout = 0.5
    log(f"Captive portal listening on {PORTAL_URL} (RFC 8910: {CAPPORT_URL})")
    last_check = time.time()
    try:
        while not mgr.done_event.is_set():
            srv.handle_request()
            now = time.time()
            if (
                AUTO_RETRY_SECONDS > 0
                and now - last_check >= AUTO_RETRY_SECONDS
            ):
                last_check = now
                if mgr.any_released():
                    log("Auto-retry skipped: user confirmed staying on hotspot.")
                elif not has_saved_networks():
                    log("Auto-retry skipped: no saved Wi-Fi networks found.")
                elif has_ap_clients():
                    log("Auto-retry skipped: client(s) currently connected to AP.")
                else:
                    mgr.request_retry(reason="periodic idle check")
    finally:
        srv.server_close()


def main():
    check_only = "--check-only" in sys.argv
    if check_only:
        ok = is_online()
        log("CHECK_ONLY result:", "ONLINE" if ok else "OFFLINE")
        sys.exit(0 if ok else 1)

    log(f"Waiting up to {WAIT_SECONDS}s for saved network with internet...")
    if wait_for_online(WAIT_SECONDS):
        log("Network ready — hotspot not needed.")
        return

    log("No internet after timeout — starting fallback AP hotspot!")
    mgr = HotspotManager()

    def _sig(_s, _f):
        mgr.request_stop()

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)

    while not mgr.stop_requested:
        mgr.reset_session()
        try:
            mgr.start_ap()
            run_portal(mgr)
        finally:
            mgr.stop_ap()

        if mgr.stop_requested:
            break

        if mgr.saved_ssid:
            log(f"Applying netplan for '{mgr.saved_ssid}'...")
            run(["netplan", "apply"], timeout=20)
            log("Netplan applied. Done!")
            return

        if mgr.retry_requested:
            log(f"Applying netplan and waiting up to {AUTO_RETRY_WAIT}s for internet...")
            run(["netplan", "apply"], timeout=20)
            if wait_for_online(AUTO_RETRY_WAIT):
                log("Reconnected to saved network — exiting hotspot mode!")
                return
            log("Saved networks still unavailable — restarting fallback AP hotspot.")
            continue

        break


if __name__ == "__main__":
    main()
