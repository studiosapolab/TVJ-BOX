# MX9 4K (RK3229) — Status

**Last updated:** 2026-12-19

**Hardware:** MX9 4K TV box, RK3229, DDR3 RAM, TSOP-48 8 GB (64 Gbit) MLC NAND  
**Host PC:** Windows 11 (NITRO), project dir `D:\projects\MX9 4K (RK3229)`

---

## Done

### Files downloaded & verified (SHA256)
- `multitool.img.xz` (63 MB) — `e4d8efc5a652a8e364a48111e2b6e589975e4419e5216b885e8f9c09c19a1344`
- `multitool.img` (512 MB, decompressed) — MBR verified: 4 partitions (NTFS 377 MB, FAT32 64 MB, ext4 54 MB, empty)
- `Armbian_legacy_buster_minimal_4.4.194.img.xz` (278 MB) — `656270536d1f11550eacd535d94fdc09ed7333192a1907f4d3ad8e29b19566d6`
- `Armbian_legacy_buster_xfce_4.4.194.img.xz` (583 MB) — `3e9b052c99b7096c65e32e9f4a0bc3527144def29805157322378e06d401fc87`
- Mainline Armbian images (trixie/resolute) and LibreELEC also downloaded

### SD card prepared
- 2 GB SD card written with Multitool via DD mode on Windows
- Partitions visible: F: (MULTITOOL, NTFS, 377 MB), G: (BOOTSTRAP, FAT32, 64 MB), ext4 (54 MB, no letter)
- `Armbian_legacy_buster_minimal_4.4.194.img.xz` copied to `F:\images\`
- **Armbian current (trixie) flashed** (26.11.0-trunk.137, kernel 6.18.64) — **VERIFY PASS** (SHA256 match, first 1MB read-back verified)

### Box booted & NAND flashed
- USB Multitool boot worked (SD boot blocked by stock bootloader)
- Backup flash completed to USB
- Erase flash executed
- Burn Armbian image via steP-nand → target `rknand0` → legacy minimal image
- Reboot without media: Armbian 21.05.1 Buster (Linux 4.4.194-rk322x) boots from NAND
- SSH accessible at `192.168.10.101` as root

### Desktop environment — FIXED 2026-12-13
- `fluxbox` + `lightdm` installed via apt (Buster archive repos fixed)
- **Root cause of failure:** Xorg was never installed — `lightdm.log` said `Can't launch X server X, not found in path`, service looped 5× and failed.
- Installed: `xorg xserver-xorg-video-fbdev xinit dbus-x11 x11-utils fluxbox`
- `/etc/X11/xorg.conf.d/20-fbdev.conf` — forces fbdev on `/dev/fb0` (legacy 4.4 kernel)
- `/etc/lightdm/lightdm.conf.d/10-autologin.conf` — `autologin-user=nicola`, `user-session=fluxbox`. NB: autologin as root is blocked by `/etc/pam.d/lightdm-autologin` (`pam_succeed_if user != root`), so the regular user `nicola` (uid 1000, in video/input/audio) is used.
- `/home/nicola/.dmrc` → `Session=fluxbox`; removed empty `~/.Xauthority`
- Default target `graphical.target`, `display-manager.service → lightdm.service`
- **Reboot-tested:** after `reboot`, LightDM + Xorg `:0` + Fluxbox (as nicola) came up automatically, `xdpyinfo` OK. Screen is 1680x1050 (fb0/EDID preferred).

### **Armbian Current 6.18 (Mainline) — SD BOOT COMPLETED 2026-12-17**
- **Jump Start** installed on NAND via Multitool option 6 (minimal bootloader on TSOP-48 to boot mainline Armbian from SD/USB)
- **Armbian 6.18 current booted from SD** — kernel **6.18.64-current-rockchip** verified
- **Lima GPU driver loaded** — Mali-450 (Mali-400 MP) acceleration available
- **V4L2 stateless decoders active** — `/dev/video0-3`, `/dev/media0-1`, `rockchip_vdec`, `v4l2_h264`, `v4l2_vp9` modules loaded
- **Desktop environment installed on mainline**: Xorg, Fluxbox, LightDM, xinit (422 packages via apt)
- **LightDM autologin configured for user nicola** (Fluxbox session)
- **Xorg configured with Lima Mali** (modesetting+glamor) in `/etc/X11/xorg.conf.d/10-lima.conf` and fbdev fallback in `20-fbdev-fallback.conf`
- **VJ files deployed** to `/home/nicola/vj/`: `vj_server.py`, `start_vj.sh`, `vj_settings.json`, `cert.pem`, `key.pem`
- **systemd vj.service created and enabled**
- **VJ pygame running** (web UI :8080 and HTTPS :8443 responding) but 100% CPU on single core
- **GStreamer 1.26.2 + plugins** (bad/good/base/gl) + PyGObject installed and verified
- **kmssink, glimagesink, glupload, v4l2slh264dec, openh264dec** all available
- **12 video samples copied** from `D:\vjvideos\2010` to `/home/nicola/vj/import2010/`
- **All 12 transcoded** to RKVDEC-compatible H.264 (yuv420p, main profile, 640x360) in `/home/nicola/vj/media/2010/`
- **8 GLSL ES 1.0 shaders transferred** to `/home/nicola/vj/glsl/`
- **Hardware decode → kmssink pipeline verified working** (zero-copy, DRM plane output)

---

### GStreamer Pipeline Testing Results (2026-12-17)

| Pipeline | Status | Notes |
|----------|--------|-------|
| `v4l2slh264dec ! kmssink` | ✅ **WORKS** | Zero-copy hardware decode → DRM plane, 0% CPU decode |
| `v4l2slh264dec ! glupload ! glcolorconvert ! glimagesink` (EGL/GLES2/X11) | ✅ **WORKS** | Zero-copy `DMA_DRM (NV12)` → `GLMemory (2D)`, **25.0 fps, 0 dropped, ~69% CPU idle** |
| `v4l2slh264dec ! glupload ! glcolorconvert ! gleffects_heat ! glimagesink` | ✅ **WORKS** | Zero-copy GL effects on Mali-400 (Lima), **25.0 fps, 0 dropped, ~75% CPU idle**, verified on screen |
| `v4l2slh264dec ! glupload ! glcolorconvert ! glshader ! glimagesink` | ✅ **WORKS** | Custom GLSL ES 1.0 fragment shader (`uniform sampler2D tex;`), **~24.7–25.0 fps, 0 dropped, ~72% CPU idle** |
| `v4l2slh264dec ! videoconvert ! kmssink` | ❌ **FAILS** | Driver doesn't support stream — videoconvert breaks DMA_DRM negotiation |
| `xvfb-run + GL pipeline` | ❌ **SIGSEGV** | GBM/EGL context issues in headless/SSH |

**Root causes solved (2026-12-17):**
1. **GLX vs EGL under X11**: GStreamer defaulted to GLX on X11, which cannot import dmabuf. Forcing `GST_GL_PLATFORM=egl GST_GL_API=gles2 GST_GL_WINDOW=x11` (with `DISPLAY=:0`, `XAUTHORITY=/home/nicola/.Xauthority`, `XDG_RUNTIME_DIR=/tmp/runtime-nicola`) enables Lima's `EGL_EXT_image_dma_buf_import` / `EGL_EXT_image_dma_buf_import_modifiers` for zero-copy `DMA_DRM` (`NV12`) import.
2. **qtdemux linking**: Solved using named pad + queue + explicit H.264 capsfilter: `qtdemux name=d d.video_0 ! queue ! h264parse ! "video/x-h264,stream-format=byte-stream,alignment=au" ! v4l2slh264dec`.
3. **4:2:2 H.264 files**: Several files in `/home/nicola/vj/media/2010/` (`COLORS.mp4`, `pussycat...mp4`, `stash61[0].mp4`, `tokyod[0].mp4`) are encoded as H.264 High 4:2:2, which `rkvdec` rejects (`Unsupported pixel format`). H.264 4:2:0 files (`mary[0].mp4`, `loneyVideo...mp4`) decode cleanly in hardware.
4. **Test script**: Saved in `gl_effects_test.sh`.

### Current State

| Component | Status |
|-----------|--------|
| NAND boot (legacy Armbian) | Working (fallback) |
| **Jump Start on NAND (mainline bootloader)** | **Installed — boots Armbian 6.18 from SD** |
| **Armbian 6.18 current (kernel 6.18) from SD** | **BOOTED & VERIFIED** |
| **Lima Mali GPU driver** | **Loaded & working** |
| **V4L2 stateless decoders (rkvdec)** | **Active on /dev/video1, /dev/video3** |
| SSH (root@192.168.10.105 / `rk322x-box.local`, WiFi) | Working |
| Network (WiFi) | Working |
| fluxbox/lightdm/Xorg packages (mainline) | Installed (422 pkgs) |
| **lightdm autologin (nicola→fluxbox)** | **✅ FIXED & REBOOT-VERIFIED** (`exec fluxbox` in `~/.fluxbox/startup`, `nicola` in `autologin` group, toolbar hidden, `background: none` + `xsetroot -solid black` — zero `xmessage` popups) |
| **Screen timeout / DPMS** | **✅ DISABLED & REBOOT-VERIFIED** (`90-noblank.conf`, `20-xserver.conf -s 0 -dpms`, `xset` in startup, `consoleblank=0`) |
| **Xorg Lima config (modesetting+glamor)** | **`/etc/X11/xorg.conf.d/10-lima.conf`** |
| **Xorg fbdev fallback** | **`/etc/X11/xorg.conf.d/20-fbdev-fallback.conf`** |
| RustDesk | Not installed (GitHub downloads failed, pkg.rustdesk.com DNS unreachable) |
| GStreamer 1.26.2 + plugins + PyGObject | Installed & verified |
| **v4l2slh264dec ! kmssink (hardware decode)** | **✅ WORKS — zero-copy** |
| **GL effects path (rkvdec + glupload + gleffects/glshader)** | **✅ WORKS — zero-copy DMA_DRM NV12, 25 fps, ~75% CPU idle, reboot-verified** |
| **qtdemux → h264parse linking** | **✅ FIXED — `qtdemux name=d d.video_0 ! queue ! h264parse ! video/x-h264,stream-format=byte-stream,alignment=au`** |
| **Media files (7/7 MP4 in `media/2010/`)** | **✅ ALL 7/7 PASS `v4l2slh264dec`** (5 re-encoded to `yuv420p`, old backups moved to `/home/nicola/vj/orig422_backup/`) |
| **12 GLSL ES 1.0 shaders (`glsl/*.frag`)** | **✅ ALL 12/12 PASS `glshader`** (8 adapted + 4 new: `mirror`, `kaleido`, `posterize`, `chroma`; originals in `glsl/orig/`) |
| **`vj_gst_renderer.py`** | **✅ 2-DECK GPU CROSSFADE + RANDOM SEEK + LIVE SHADER HOT-SWAP** (`glvideomixer` 2-deck zero-copy, ~22.6–25.0 fps, per-deck EOS probe, `seek_random()` 5%–75%, real sink pad FPS counter) |
| **`vj_server.py` + `vj.service`** | **✅ GPU-ONLY + AUDIO ENGINE + MINIMAL WEB UI** (FFT `bass`/`mid`/`high`/`energy`, beat counter + triggers `4/8/16/32` for clip switch w/ random seek & effect actions, per-effect audio mapping, toggleable `X11FpsOverlay` OSD, `/api/audio` 250ms live preview, **~71–77% system CPU idle**) |
| VJ files deployed to ~/vj/ | Done (`vj_server.py`, `vj_gst_renderer.py`, `glsl/*.frag`, backups `.bak`) |
| systemd vj.service | **✅ ACTIVE & ENABLED** (starts in GPU mode automatically on boot) |
| Boot IP splash (`~/ip_splash.py`) | Pending |
| Phone camera feed (HTTPS :8443) | Pending (not rendered in GPU mode; available in pygame mode) |
| NAND accessible as storage | ❌ **NO** — mainline has no NAND driver (mmc2 init fails) |

---

### Shader‑Lab — Preview GLSL ES 1.00 sulla MX9 4K (RK3229)

**Ultimo aggiornamento:** 2026-12-21

**App:** `shader_lab.py` in esecuzione su box Armbian 6.18 (Trixie), IP attuale `192.168.10.106` (via DHCP, precedentemente `.103`, `.106`, `.107`). SSH accessibile come root con `SSH_ASKPASS`.

**Porta UI:** 8090 (`http://192.168.10.106:8090`), bind `0.0.0.0`. La pagina web (`ui.html`) mostra il contatore FPS in tempo reale e un pannello di controllo per cambiare shader/sorgente.

**Shader totale:** 18 shader (12 originali + 6 nuovi), tutti GLSL ES 1.00 (`#version 100`, `mediump`, nessun `textureLod`, nessun loop dinamico, nessuna bit-op). Single‑pass `glshader`, 1‑4 texture tap.

**Shader originali (12):** passthrough, crt_vhs, tunnel, droste, lens, datamosh, hexpixel, dither, thermal, edge_neon, kaleido_tiles, waves — tutti testati a ~29‑30 fps su canvas 512×288.

**Shader nuovi (6) — versione “light” ottimizzata per Mali‑400:**
- `polygonize` — mosaico di Voronoi con 12 celle (prima 26) e loop 5×5. FPS atteso ~18‑22 (prima 13.6).
- `voronoi_cells` — cells di Voronoi cardinali (4 invece di 8), glow branchless. FPS atteso ~14‑19 (prima 12.6).
- `particles` — 2 layer invece di 3, meno sinusoidi per pixel. FPS atteso ~22‑27 (prima 18.0).
- `halftone` — effetto retino (già veloce, 30 fps).
- `slit_scan` — effetto time‑melt (già veloce, 29 fps).
- `plasma` — field di plasma (già veloce, 31 fps).

**Uniformi speciali fornite dall'app:** `u_time`, `u_pulse` (beat), `u_aspect`, `u_height`, `u_size`, `u_border`, `u_density`, `u_glow`, `u_speed`, `u_amt`. Helper `tri(x)` per mirror-repeat. Sampler `CLAMP_TO_EDGE`.

**Canvas default:** 512×288 pixel. `app_cpu` ~85‑95% è il costo normale del glshader su Mali‑400 a 30 fps.

**Contatore FPS:**
- Visibile nell'UI web (in alto a sinistra, nel pannello di controllo).
- Visibile nel titolo finestra X11 via `wmctrl` (`"Shader Lab | <shader> | XX fps"`).
- API: `GET http://192.168.10.106:8090/api/state` restituisce `stats.fps`, `stats.app_cpu`, `stats.xorg_cpu`, `stats.error`, `stats.last_good`.

**Come modificare uno shader:**
1. Modificare il file `.frag` in `/home/nicola/shader-lab/shaders/`.
2. Se si aggiunge un uniforme, aggiungere l'entrata in `shaders.json`.
3. Ricaricare il manifest: `curl -s http://192.168.10.106:8090/api/cmd -X POST -H "Content-Type: application/json" -d '{"cmd":"reload"}'`.
4. Impostare shader/sorgente via API o UI.

**Aggiungere un nuovo shader:**
1. Creare il file `.frag` nella cartella `shaders/`.
2. Aggiungere l'intestazione ISF header `/*{ … }*/` (ISFVSN, DESCRIPTION, CATEGORIES, INPUTS).
3. Aggiungere un entry in `shaders.json` (id, name, desc, file, uniforms).
4. Ricaricare il manifest (step 3 sopra).

**Shader "pesanti" (FPS ridotti):**
- `polygonize`, `voronoi_cells`, `particles` consumano più GPU. Con le ottimizzazioni "light" i FPS salgono di 5‑10 punti.
- Per fps più alti: ridurre `u_density`/`u_size`/`u_glow` via API o UI, oppure passare a sorgente `pattern smpte` o `image online_test.png`.
- Ultimo rimedio: ridurre la canvas via API `set_canvas w=320 h=240` (fps salgono a ~30 su tutti gli shader).

**Deploy delle ottimizzazioni sulla box:** (vedi sotto)

---

## Blockers

1. **No NAND storage on mainline** — Mainline kernel has no driver for the TSOP-48 NAND. Box **requires SD card** to boot Armbian 6.18.

2. **RustDesk unavailable** — Cannot install (DNS/repo issues). Remote desktop via SSH only.

3. **GPU mode limitations** — In `"renderer": "gstreamer"` mode, image files are skipped and `/api/preview.jpg` web preview is disabled (`None`). Switch back to `"renderer": "pygame"` in `vj_settings.json` + `systemctl restart vj` if needed.

---

## Next Move

### Short-term
1. **Optional cleanup**: move `/home/nicola/vj/media/2010/orig422/` outside `media/` so `scan_media()` does not scan the old 4:2:2 backups (currently skipped harmlessly via `_gst_bad`)
2. **Implement IP splash** `~/ip_splash.py` (boot countdown 180s, exits on first new SSH/HTTP/VJ connection)
3. **Verify phone camera feed** via HTTPS :8443 POST `/api/phoneframe` (pygame mode)

### Future (if NAND driver lands in mainline)
4. Install mainline Armbian on NAND (requires kernel with NAND support)
5. Re-enable RustDesk via alternative install method

---

**Nota:** Tutto integrato e verificato anche dopo reboot (`192.168.10.105` / `rk322x-box.local`): `vj.service` parte automaticamente al boot in modalità GPU zero-copy (`renderer=gstreamer`, Mali-400 EGL + `rkvdec`, 12 shader GLSL ES 1.0, **~28–39% CPU / ~81% CPU idle** vs 100% pygame), autologin `nicola`→Fluxbox attivo, screen blanking/DPMS disabilitati (`consoleblank=0`, `timeout 0`). Backup locali/remoti salvati.

### Ottimizzazione FPS — verificata sulla box 2026-12-18
- `vj_gst_renderer.py` usa ora un solo `glshader` GLES nella pipeline persistente, fondendo geometria e colore (`FX_COMBINED_SHADER`). Effetti e intensità restano modificabili via uniformi; nessun errore shader/GStreamer nei log dopo il deploy.
- Risoluzione di rendering persistente: **512×288** (default aggiornato in `vj_server.py`), scalata a 1280×720. Misura dopo riavvio: 10 letture **15,6–19,9 FPS, media 17,5** con clip H.264 sorgente a 29,97 fps. A 640×360 erano circa **14–15,5 FPS**. Il test a 480×270 non ha dato un vantaggio chiaro rispetto a 512×288.
- A/B renderer vecchio/fuso: circa **14,7 / 15,0 FPS** con clip diversi; effetto limitato, non attribuire il miglioramento principale alla fusione shader.
- Stato live: `vj.service` **active**, canvas **512×288**, Mali-400 **500 MHz**, CPU0 **1,2 GHz**, temperatura ~72 °C. Processo VJ usa circa un core; il carico CPU resta il collo di bottiglia. L’output è leggermente più morbido rispetto a 640×360 per l’upscale.
- Backup box: `vj_gst_renderer.py.bak-codex`, `vj_server.py.bak-codex-fps`, `vj_settings.json.bak-codex-fps`.

---

## Update 2026-12-17 sera — Diagnosi scattosità (prove sulla box, IP ora 192.168.10.107)

Video fluidi come velocità ma **scattosi nonostante fps=25**: cause verificate sperimentalmente:

1. **Contatore fps fuorviante in mix mode**: probe sul sink; uscita `glvideomixer` forzata a `framerate=25/1` + `force-live=true` → buffer **duplicati generati dal mixer**. Misura: COLORS (15 fps) → decoder 15,7 frame/s unici vs sink 25,0/s (~37% duplicati). In smooth il sink riporta il fps nativo (COLORS 15,0; mary 25,0; africa 24,2).
2. **Sorgenti a fps misti ma CFR perfetti** (ffprobe, stdev delta PTS ≈ 0): COLORS 15, africa/tokyod 23,976, stash61 29,97, mary/loney/pussycat 25. Nessun `videorate` nei deck mix → duplicazioni a cadenza irregolare.
3. **Decode regolare**: mix/mary dopo warmup → intervallo medio 38,8 ms, p95 45,4 ms, max 60,8 ms, stdev 5,9 ms, zero gap >100 ms. Il decode rkvdec non è il collo di bottiglia.
4. **Presentazione**: `glimagesink sync=true qos=false` aggancia al GstClock, non al vblank; display 1680x1050@59,88 → 25 fps = pulldown 2/3 refresh (judder intrinseco).

**Mitigazioni applicate e testate:**
- Settings (backup `vj_settings.json.bak-mix-test`): `crossfade_mode=smooth` (single-deck, `glshader` GPU resta in pipeline), `clip_seconds=15`. Live: fps segue il clip (tokyo 23,8; mary/pussycat ~26; stash 29,3), nessun errore.
- Display: testato `xrandr --output HDMI-1 --mode 1920x1080 --rate 50` → OK, nessun errore, servizio attivo; **lasciato attivo 1080p50** (2 refresh esatti per frame 25 fps). Runtime-only: al reboot torna EDID 1680x1050@59,88; revert: `xrandr --output HDMI-1 --mode 1680x1050 --rate 59.88`.
- CPU: ~80% medio processo dall'avvio (mix: 14m38s CPU in ~14 min) — il miglioramento fluidità non ha risolto il carico; da ottimizzare a parte.

**Da confermare visivamente dall'utente** (smooth + 50 Hz): attesi fluidi i clip 25 fps; COLORS resta motion a 15 fps (cadenza però regolare). Se confermato: rendere persistente il 50 Hz, valutare `qos=true`, ritranscodifica CFR-25 dei clip non-25, `videorate` nei deck se si torna al crossfade mix.

### Update transizioni (stessa sera, dopo feedback utente)
- **Difetto smooth**: a ogni cambio clip pipeline distrutta/ricreata → finestra GL chiusa/riaperta → **desktop visibile tra un video e l'altro**. Inaccettabile: il passaggio deve essere immediato senza pause.
- **Fix mixer** (`vj_gst_renderer.py.bak-forcelive`): `glvideomixer force-live=false latency=100ms`, rimossa `framerate=25/1` dalle caps di uscita. Misura: COLORS sink **15,0 fps** (= decoder 15,2, duplicati eliminati), mary 25,1. Pipeline di nuovo **persistente** (finestra mai chiusa).
- **Preroll gate** (`vj_gst_renderer.py.bak-prerollgate` + patch): probe BUFFER sul ghost pad del deck → `first_frame`; crossfade e cut partono **solo quando il nuovo deck ha il primo frame** (timeout 3 s), il vecchio deck resta visibile durante il preroll del nuovo. Niente desktop, niente nero, niente pausa.
- Configurazione attiva: `crossfade_mode=mix`, `crossfade_seconds=0.4`, `clip_seconds=15`, display 1920x1080@50 (runtime). Journal: crossfade regolari ogni 15 s, nessun errore dopo il restart. CPU processo ~101% medio dall'avvio (da ottimizzare separatamente).
- **In attesa di conferma visiva**: niente desktop tra i clip, transizioni senza pause, fluidità a 50 Hz.

### Update feedback utente (grana + overlay fuori schermo)
- **Confronto oggettivo via screenshot X11** (stesso clip mary, 4 config): smooth/mix × 1080p50/1680x1050@59,88 → frame **identici** come qualità nel framebuffer. La "grana strana" vista in TV non è nel segnale X11: è attribuita all'upscale/sharpening del televisore sul segnale 1080p50 (o al contenuto sorgente, es. loneyVideo è molto granuloso di suo).
- **Display riportato alla configurazione iniziale** 1680x1050@59,88 (quella dei test risultati migliori per l'utente); il 50 Hz resta disponibile via xrandr ma non attivo. Trade-off noto: pulldown 2/3 refresh sui 25 fps.
- **Overlay FPS spostato** `(12,12) → (64,48)` in `vj_server.py` (backup `.bak-overlaypos`): dentro l'area sicura anti-overscan TV; verificato da screenshot (finestra 108x26+64+48) e video a pieno schermo dopo restart.
- **Grana risolta** tornando a 1680 (confermato dall'utente); **stuttering risolto** con: `qos=true` sul sink (frame tardivi scartati, backup `vj_gst_renderer.py.bak-qosfalse`) + display **1280x720@50** (EDID; la custom 1680x1050@50 via GTF viene rifiutata dal driver modesetting, `Configure crtc failed`). Conferma utente: «ora mi sembra più fluido». **Permanente**: switch xrandr eseguito + riga `xrandr --output HDMI-1 --mode 1280x720 --rate 50.00` in testa a `~/.fluxbox/startup` (backup `startup.bak-720p50`), verificato attivo con VJ in riproduzione prima dello spegnimento programmato dell'utente.

### Update upload web UI (stessa sera, dopo reboot)
- **Bug**: upload da pagina web → `{"ok": false, "error": "No module named 'cgi'"}` (il modulo stdlib `cgi` è stato rimosso in Python 3.13; il server gira su Trixie py3.13).
- **Fix**: `_upload` riscritto con parser multipart manuale stdlib (niente `cgi`), backup `vj_server.py.bak-uploadcgi`. Verificato: POST con JPG → `{"ok": true, "saved": [...]}`, file in `~/vj/media/`, rescan immediato, risposta in ~0,3 s.
- **Persistenza display 720p50 corretta**: la riga xrandr singola nello startup non agganciava al boot (race con X); sostituita con **retry loop** (10 tentativi) in testa a `~/.fluxbox/startup` (backup `startup.bak-720retry`). Switch immediato riapplicato e verificato (1280x720 corrente); reboot-test di conferma ancora da fare.
- Settings correnti: `crossfade_mode=mix` (persistente, crossfade 0,4 s), `clip_seconds=15`, `show_fps=false`. Nota: dopo il reboot i settings erano tornati a `smooth` (desktop visibile tra i clip) — ripristinato `mix` via `/api/settings`.
- **Upload v2/v3 (file grandi)**: il parser in-memory (limite 512 MB) rifiutava i video reali (molti AVI 500–830 MB in `D:\vjvideos\2010`) e la variante mmap+spool è stata **uccisa dall'OOM killer** (RAM 970 MB, picco 672 MB, file troncato a 64 MiB). Sostituito con **parser multipart streaming a chunk** (memoria costante, limite 2 GB, backup `vj_server.py.bak-uploadmmap`): verificato con file da 600 MB → salvato esatto (629145600 byte), stesso PID, nessun OOM. Disco: 9,8 GB liberi su 15 GB.
- **Camera telefono/webcam/PiP in modalità GPU (implementato)**: prima non funzionava perché (a) il thread camera provava solo `/dev/video0` (nodo `rkvdec`, non una camera → spam continuo nei log) e (b) nel percorso GStreamer camera/PiP non erano mai disegnati. Ora: discovery automatica dei soli dispositivi di cattura (EyeToy = `/dev/video4` via sysfs, backend V4L2 diretto); **deck camera nel mixer** (`appsrc`→videoconvert→`glupload`, zorder 2): modalità **full** (sorgente = camera, a tutto schermo) e **pip** (inset in basso a destra sopra il clip) agganciate/sganciate a caldo, fail-safe con detach se i frame mancano. Il telefono ha priorità quando i suoi frame sono freschi (<10 s). Attivando la camera con pipeline smooth il server forza automaticamente `crossfade_mode=mix`. Nota API PyGObject: niente typelib `GstApp` sulla box → push via segnale `push-buffer`; niente `Gst.MapMode` → buffer con `new_wrapped`; PTS camera = running-time senza offset sul pad. **Verificato con screenshot**: webcam full (frame EyeToy reale), PiP (clip + inset webcam), telefono full (frame JPEG di test), ripristino clip normale. Backup: `vj_server.py.bak-camera`, `vj_gst_renderer.py.bak-camera/.bak-campts/.bak-cammap/.bak-camapp`.
- **EyeToy hard-limit confermato**: il driver gspca-ps2 espone solo JPEG 320×240 e 640×480. Misure V4L2 dirette: **7,5 fps a 640×480, 15 fps a 320×240** (il driver fornisce 320×240 anche quando si chiede 640×360). I controlli `exposure_auto`/`exposure_absolute`/`gain` **non esistono** (`unknown control`) → impossibile abbassare l'esposizione per sbloccare più fps; 15 fps è il massimo fisico. I 2-3 fps visti a schermo erano un bug di **presentazione nel mixer**, non della cattura: il deck camera inviava frame duplicati e con timestamp non allineati al GstClock della pipeline. Patch in corso su `vj_gst_renderer.py`: `push_camera_frame` invia **solo frame nuovi** (contatore `frame_id`), con `PTS = now - base_time` e `duration = 66 ms` (15 fps), nessun DTS. Da testare a schermo con screenshot sequenziali.
- **Freeze dopo upload AVI**: l'upload di `stash64[4].avi` (MJPEG 720×480) entrava nella playlist; il deck GST (solo H.264/MP4: qtdemux→h264parse→rkvdec) restava in attesa senza frame → mixer fermo sul composito (screenshot: nuovo clip in riquadro nel quadrante) finché il watchdog non uccideva il processo. **Fix**: in modalità GST solo `.mp4` (altri formati marcati `_gst_bad` e saltati, backup `vj_server.py.bak-gstmp4only`); AVI spostato in `~/vj/quarantine/` (intatto, da transcodificare per l'uso). Verificato dopo restart: scan 6 item, crossfade regolari, screenshot diversi a 6 s di distanza (video in movimento, pieno schermo normale).
- **Transcodificatore AVI riabilitato** (`transcode_enabled=true`): lavora su `~/vj/import2010` → `media/2010` (640×360, CPU3). `stash64[4].avi` convertito e **verificato in riproduzione** (`stash64[4].mp4`, H.264 Constrained Baseline 640×360, ~30 fps); anche COLORS.avi e bsmnt jaxx.avi convertiti nella stessa sessione. Coda residua in import2010 che si smaltisce in background. **Upload routing**: i file non-MP4 caricati dalla pagina web ora finiscono automaticamente in `import2010` (poi transcodificati), gli MP4 in `media/` (backup `vj_server.py.bak-uploadroute2`, verificato con entrambi i formati).

---

## Update 2026-12-18 — Camera GPU Overlay, UI, Boot Fix, Stabilizzazione Pipeline & Tuning RK3229

**Stato box:** Armbian `6.18.64-current-rockchip` (Debian Trixie, Python 3.13, GStreamer 1.26.2), IP corrente **`192.168.10.109`** (MAC `34:c3:d2:0c:18:08`, Wi-Fi integrato `wlan0` / `rtl8189es`).

### 1. Rete & Boot
- **Eliminato lo stallo al boot di 1m30s**: rimossi i profili Netplan residui del vecchio dongle USB scollegato (`wlxd03745c89af8`, spostati in `/root/netplan-backup/`), rimosso `netplan-wpa-wlxd03745c89af8.service` e applicato `netplan generate && netplan apply`.
- **Fallback hotspot offline**: `mx9-wifi-fallback.service` attivo (`MX9-VJ-Setup` / `mx9vjsetup` su `10.42.0.1`) quando nessuna rete salvata è disponibile.

### 2. Web UI, Upload, Thumbnail & Cancellazione
- **Sezione Camera & Overlay ridisegnata**: modalità mutuamente esclusive (`Off | Overlay | PiP | Schermo intero`), sorgente (`Webcam USB | Telefono`), opacità live, toggle `Audio` reattivo e slider `Soglia` (`u_thresh`).
- **6 modalità GPU overlay camera**: `Alpha`, `Luma Key`, `Threshold`, `XOR` hardware GLES2, `Inverted`, `Subtract` (`reverse-subtract`).
- **Upload atomico & preparazione**: barra di progresso upload (`XMLHttpRequest`), stato transcode live (`#tcbox`), scrittura atomica `.uploading` → `os.replace()` (evita transcode di file troncati).
- **Thumbnail in cache**: `GET /api/thumb?i=...` (`120×68` JPEG in `~/vj/thumbs/`, generate su CPU 3 `nice -n 15`).
- **Fix `_cmd_delete()`** ([vj_server.py](file:///D:/projects/MX9%204K%20(RK3229)/vj_server.py#L1598)): la cancellazione di un `.mp4` da Web UI ora rimuove anche eventuali file sorgente omonimi in `import2010/` e la relativa thumbnail in `thumbs/`, impedendo la ritrascodifica automatica.
- **Effetti selezionabili & durata a beat**: checkbox `enabled_effects` e selettore `effect_duration_beats` (`Sempre | 1 | 2 | 4 | 8` beat), oltre a `effect_beats` (`4/8/16/32`) e `clip_beats` (`4/8/16/32`).
- **Cursore X11 nascosto** via `libXfixes.so.3` (`XFixesHideCursor`).

### 3. Diagnosi Root Cause & Architettura Pipeline Definitiva ([vj_gst_renderer.py](file:///D:/projects/MX9%204K%20(RK3229)/vj_gst_renderer.py))
Problemi reali individuati sperimentalmente sulla box e risolti:

1. **Effetto bloccato su `invert` (GStreamer 1.26 `glshader` + PyGObject)**:
   - Impostare `fragment` + `update-shader=True` non ricompilava lo shader già presente; impostare `shader=None` su una pipeline in `PLAYING` mandava in deadlock il thread GL su Mali-400/Lima.
   - PyGObject `Gst.Structure.set_value(k, float(x))` inviava `G_TYPE_DOUBLE`, ignorato silenziosamente da `glshader` (serve `GObject.Value(GObject.TYPE_FLOAT, float(x))`, helper `_f32()`).
   - **Soluzione**: **2 shader fissi compilati una sola volta** (`fx_geom`: `mirror`, `kaleido`, `pixelate`, `glitch`, `chroma`, `edge`; `fx_color`: `invert`, `posterize`, `saturate`, `hue`, `vignette`) + 1 shader fisso per la camera. Switch effetto istantaneo a 0 ms via uniform `G_TYPE_FLOAT`, zero ricompilazioni, zero deadlock.
2. **Schermo nero intermittente su alcuni effetti (`posterize`, `saturate`, `hue`, `vignette`)**:
   - Bug del compilatore Lima PPIR su catene `if / else if` in `FX_COLOR_SHADER`.
   - **Soluzione**: `FX_COLOR_SHADER` riscritto **100% branchless** (`mix`/`step`, `cos`/`sin` per `hue` precalcolati su CPU). Verificati **12/12 effetti** non-neri su video reale (`v4l2slh264dec → glvideomixer → fx_geom → fx_color`, `max=255`).
3. **Leak massivo di DMA-BUF (`85 → 217+`, `CmaFree: 0 kB`) e stalli `49s → 239s` al cambio clip**:
   - Closure Python sui callback `add_probe` e `connect("pad-added")` creavano cicli di riferimento C↔Python impedendo la finalizzazione dei deck e della finestra `glimagesink`.
   - Inoltre, in GStreamer 1.26 su RK3229, un `v4l2slh264dec` **non può essere riutilizzato** tra clip diverse (`gst_h264_decoder_start_current_picture: subclass does not want to start picture` → `not-negotiated (-4)`) e rimuoverlo dinamicamente da un `glvideomixer` live può trattenere buffer DMA-BUF fino a `NULL` della pipeline.
   - **Soluzione**:
     - Finestra X11 fullscreen nera persistente (`override_redirect=1`, cursore nascosto) agganciata a `glimagesink` via `libgstvideo-1.0.so.0` (`gst_video_overlay_set_window_handle`) → zero finestre orfane congelate.
     - `GstGLDisplay` condiviso (`pipe.set_context(...)`) → `/dev/dri/renderD128` fisso a `2` per sempre.
     - Callback `weakref`/static + dizionari di stato senza riferimenti a `GObject` + rimozione esplicita `remove_probe()` / `disconnect()` + drain del bus prima di `NULL`.
     - In `Fluido` (`smooth`): pipeline fresca ad ogni clip (`dmabuf=0` tra una clip e l'altra, zero `not-negotiated`). In `Crossfade` (`mix`): crossfade GPU 2-deck con guardia automatica CMA (`dmabuf >= 20` → recycle pulito sulla stessa finestra X11).
4. **Ottimizzazione clock hardware RK3229** (`/etc/systemd/system/vj.service.d/perf.conf`):
   - GPU **Mali-400 (`20000000.gpu`)**: da `simple_ondemand` (ferma a `200 MHz`) a **`performance` (`500 MHz`)**.
   - CPU **Cortex-A7 (`cpu0..cpu3`)**: **`performance` (`1.2 GHz`)**.

### 4. Verifica Stress Test Live (2026-12-18)
- `vj.service` stabile (`PID=4439`, attivo >10 min senza restart, **`ZERO_ERRORS`** nei log).
- **`6× Fluido` + `4× Crossfade`**: `fds=56–73`, `dmabuf=10–13` (zero leak), `dri=2` (fisso), `CmaFree=6.0–8.7 MB` su `16 MB` totali, `GPU=500 MHz`, `TEMP=69.2°C`.
- **FPS misurati**: `11.4–18.5 FPS` stabili e fluidi (calo rispetto ai 22–25 precedenti dovuto principalmente al doppio passaggio full-screen `fx_geom` + `fx_color` sempre attivo e a `glvideomixer` sempre presente anche in `Fluido`).

### 5. Problemi Aperti / Miglioramenti Possibili
1. **Effetto non random a schermo (configurazione, non crash)**: verificato live su `/api/state` che **`effect_mode` è attualmente `"fixed"`** (`auto_effect: false`, `effect: "kaleido"`, `effect_beats: 8`, `effect_duration_beats: 4`). In modalità `"fixed"`, `handle_bars()` riattiva sempre `_saved_effect` (`kaleido`) per 4 beat ogni 8 beat invece di chiamare `random_effect()`. Va rimesso **`Auto Beat`** nella Web UI per riattivare la rotazione random; opzionale migliorare la UX in modo che cliccare un effetto in modalità `Random` non disattivi silenziosamente `Auto Beat`.
2. **Breve flash nero al cambio clip in `Fluido`**: nei grab su `DISPLAY=:0` compaiono `mean=0.0` anche con `fx=invert` attivo, dovuti allo sfondo nero della finestra X11 persistente durante il teardown/preroll della nuova pipeline.
3. **Recupero FPS verso 22–25**: fondere `fx_geom` + `fx_color` (o saltare lo shader colore/geometria quando inattivo) e/o usare `1` solo `glshader` pass.
4. **Margine CMA extra (fatto 2026-12-19)**: `cma=128M` applicato in `/boot/armbianEnv.txt` e verificato dopo il riavvio (vedi sezione 9).
5. **Raffreddamento**: `TEMP=69.2°C` sotto carico con GPU a 500 MHz / CPU a 1.2 GHz; una ventolina 5V aiuta nelle sessioni lunghe.

### 6. Nuovo Effetto `gradient` (Nero → Colore Impostabile)
- Integrato in forma **100% branchless** in `FX_COLOR_SHADER` ([vj_gst_renderer.py](file:///D:/projects/MX9%204K%20(RK3229)/vj_gst_renderer.py)) usando uniform `G_TYPE_FLOAT` (`u_grad`, `u_gr`, `u_gg`, `u_gb`), senza passaggi shader aggiuntivi e senza perdita di FPS.
- Integrato in [vj_server.py](file:///D:/projects/MX9%204K%20(RK3229)/vj_server.py) con checkbox nel pool `enabled_effects`, mapping audio default (`energy`, base `0.65`, reattività `0.35`), impostazione persistente `gradient_color` (default `#ff2288`) e selettore colore live con debounce 70 ms nella Web UI.
- Verificati **13/13 effetti** su Mali-400 (pattern SMPTE): `#ff0000 → (126.4, 0.0, 0.0)`, `#00ff00 → (0.0, 126.7, 0.0)`, `#0088ff → (0.0, 67.8, 127.2)`, `#ff2288 → (126.7, 16.9, 67.5)`.

### 7. Deep pass — performance, fit video, beat ed Edge (2026-12-18)
- **Fit video**: default `contain` e selettore UI rinominato `Adatta tutto`; il `glvideomixer` riceve dimensioni di canvas esplicite e mantiene il rapporto d'aspetto. `cover` resta disponibile come `Riempi, ritaglia`. Applicato live alla box a 512×288: nessun crop intenzionale in `contain`; i formati diversi dal canvas mostrano bande.
- **Edge**: kernel GPU ridotto a 3 campioni per pixel (centro + gradienti X/Y), senza radice quadrata e con soglia, guadagno, blend, stile (`classic/tint/neon`) e colore configurabili. La UI spiega ogni controllo; i parametri vengono salvati e aggiornati senza riavviare la pipeline.
- **Parametri effetti**: pannello contestuale per Mirror, Kaleido, Posterize, Pixelate, Edge, Glitch e Chroma; scelta guidata per asse, settori, livelli, blocchi, velocità e shift. Shader combinato riceve questi valori tramite uniform.
- **Beat**: selettori clip/evento/durata estesi fino a 1024; intervalli 0/1/2/4/8/16/32/64/128/256/512/1024. Ottimizzata l'analisi: FFT autocorrelation al posto di `np.correlate`, finestra rolling da 32 blocchi e campionamento PCM a 31,25 Hz.
- **Pool effetti**: il pool vuoto ora rimane davvero vuoto e le azioni random/ciclo lo gestiscono senza cadere su tutti gli effetti.
- **Validazione sulla box**: `vj.service` attivo; endpoint settings ha accettato i tre valori 1024 e il round-trip dei parametri Edge, poi i valori di prova sono stati ripristinati. UI web live mostra i nuovi helper, `contain`, i controlli Edge e 1024 beat. Dieci letture durante il normale cambio di clip/effetti: **17,2–27,1 FPS, media 22,0**; nessun errore renderer/GStreamer negli ultimi 5 minuti.
- **Controlli locali**: parsing JavaScript della pagina OK; deploy ha eseguito `python3 -m py_compile` sui due moduli prima dell'installazione. La media FPS live è variabile con clip/effetto e non è un benchmark controllato A/B.

### 8. Homography di proiezione a 4 punti (2026-12-18)
- Correzione prospettica applicata al quad con il vertex shader GLSL, con punti in ordine per righe: alto-sinistra, alto-destra, basso-sinistra, basso-destra. Le aree esterne al quad restano nere.
- La matrice sorgente→uscita è risolta una sola volta al cambio dei punti con eliminazione gaussiana in Python puro; il renderer non dipende da NumPy.
- Impostazioni persistenti con valori limitati a 0–100%. Verificato sulla pagina live che il cursore applica l'aggiornamento e il reset ripristina il rettangolo; stream e meter restano attivi.
- Coordinate Y UI/OpenGL e UV sorgente sono convertite separatamente: i punti seguono l'ordine mostrato dai controlli e il contenuto resta diritto.
- **Verifica SSH sulla box**: shader e `vj.service` attivi; clip reale acquisita a 1280×720 con griglia di calibrazione deformata in un trapezio, alto stretto e base larga. Impostazioni di prova ripristinate al termine; la calibrazione è stata spenta.
- **Timed/loop**: `clip_seconds` UI/API arriva a 9999; modalità timed/shuffle/ambient mandano in loop il clip alla sua EOS finché scade il timer, poi caricano il prossimo.
- **Salto beat**: nuovo `seek_beats` (Off o intervallo fino a 1024); ai beat selezionati salta a una posizione casuale nel clip corrente, anche quando Beat Auto è in fallback temporizzato.

### 9. Aumento CMA a 128 MiB & Possibili Ottimizzazioni Cache/I/O (2026-12-19)
- **Aumento CMA applicato e verificato dopo il riavvio**:
  - **Backup**: `/boot/armbianEnv.txt.bak-pre-cma-20261219-000150`
  - **Modifica**: `extraargs=coherent_pool=2M consoleblank=0 cma=128M` in `/boot/armbianEnv.txt` (`boot.scr` passa già `${extraargs}` in `bootargs`; il DTB `rk322x-box.dtb` non ha nodo `reserved-memory`).
  - **Prima del reboot** (`192.168.10.109`): `CmaTotal: 16384 kB`, **`CmaFree: 0 kB`** anche con `DMABUF=10` (`MemAvailable: 672508 kB`).
  - **Dopo il reboot** (`192.168.10.107` / `rk322x-box.local`, kernel `6.18.64-current-rockchip`):
    - `dmesg`: `cma: Reserved 128 MiB at 0x98000000` (`131072K cma-reserved, 0K highmem`)
    - `/proc/meminfo`: `MemTotal: 993380 kB`, `MemAvailable: 816700 kB`, **`CmaTotal: 131072 kB`**, **`CmaFree: 126760 kB`** (in fase di avvio)
    - `vj.service`: **`active`**, CPU `performance`, GPU Mali-400 `performance` (`500 MHz`)
  - **Nota IP**: al reboot il box ha preso via DHCP **`192.168.10.107`** (invece di `.109`); raggiungibile anche via `rk322x-box.local`.
- **Snapshot cache/I/O rilevato (pre-reboot)**:
  - `buff/cache`: `674 MiB` (`Cached: 660288 kB`) su `970 MiB` RAM; libreria `/home/nicola/vj/media/2010/`: **`228 MiB`** (14 file; max `78 MiB` e `44 MiB`).
  - `zram0`: `485.2 MiB` (`33.1 MiB` usati con `vm.swappiness = 100`, `vm.vfs_cache_pressure = 50`, `vm.dirty_ratio = 20`, `vm.dirty_background_ratio = 1`, `vm.min_free_kbytes = 3958`, `vm.page-cluster = 0`).
  - `/dev/sda`: `read_ahead_kb = 240`, scheduler `[bfq]`, `rotational = 1`.
- **Possibili ottimizzazioni future (non ancora applicate)**:
  1. **`vm.swappiness` (`100` → `10–20`)**: riduce lo swap verso `zram0` compresso quando ci sono centinaia di MB liberi, evitando cicli CPU inutili di compressione/decompressione su Cortex-A7.
  2. **Pre-warm della page cache all'avvio**: leggere una volta i `228 MiB` di `media/2010/` al boot (finché la libreria resta sotto ~`400 MiB`), così anche il primo switch/seek dopo l'accensione non tocca `/dev/sda`.
  3. **`read_ahead_kb` su `/dev/sda` (`240` → `1024–2048`)**: utile solo per le letture sequenziali a freddo dei clip più grandi (`44–78 MiB`).
  4. **Scheduler I/O di `/dev/sda`**: verificare se `/dev/sda` è flash/USB o disco rotativo; se non rotativo, valutare `none` o `mq-deadline` al posto di `bfq` per ridurre overhead CPU.
  5. **Cosa *non* conviene fare**:
     - Non serve aumentare manualmente la page cache o creare un `tmpfs` (la page cache automatica copre già ~3× la libreria `228 MiB`, e la parte di CMA non allocata resta comunque usabile come page cache).
     - Non aumentare troppo i buffer di frame decodificati in GStreamer (consumano CMA e aumentano latenza di switch/effetti; il collo di bottiglia resta CPU/GPU Mali-400, non I/O).
     - La cache hardware Mali-400 L2 (`64 KB`) e quelle CPU non sono modificabili.

### 10. Modalità di riproduzione ridefinite (2026-12-19)
- **Nuove modalità UI/backend**: `beat` (**Beat Auto**), `timed` (**A tempo**) e `full` (**Video intero**). Rimossi i pulsanti Shuffle e Ambient: Shuffle era di fatto duplicato di Timed; Ambient era sequenziale con pool effetti soft. Per compatibilità, `shuffle` viene migrato a `timed` e `ambient` a `full` in `normalize_mode()` (load + API update + effective mode).
- **Beat Auto combinato**: `clip_beats` cambia a un clip casuale dopo N beat nel clip; `repeat_beats` torna allo **stesso** punto casuale (ancora) ogni M beat; `seek_beats` sceglie un **nuovo** punto casuale ogni P beat, sostituendo l'ancora. I tre contatori (`_beats_in_clip`, `_beats_since_seek`, `_beats_since_repeat`) sono indipendenti e resettati da `open_current()`; priorità a scadenza simultanea: clip > nuovo punto > ripetizione. Il renderer memorizza l'ancora come `_seek_anchor_fraction` (+ path) e la riusa esatta alle ripetizioni (`seek_repeat_random()`), mentre `seek_new_random()` ne sceglie una nuova. Controlli UI: "Torna allo stesso punto ogni" (`repeat_beats`) e "Nuovo punto casuale ogni" (`seek_beats`) nella sezione Trigger beat.
- **A tempo**: ogni `clip_seconds` sceglie un clip casuale; `random_start` decide se il nuovo clip parte dall'inizio o da un punto casuale. Resta anche il fallback temporizzato quando Beat Auto non ha un BPM affidabile.
- **Video intero**: forza `random_start=false` in `open_current()`, non attiva il loop interno del renderer (nemmeno in mix) e all'EOS sceglie il successivo casuale diverso con `random_clip(random_start=False)` invece del successivo sequenziale `next_clip(1)`.
- **Deploy/verifica sulla box**: backup `vj_server.py.bak-playmodes-20261219`; `python3 -m py_compile` OK prima dell'installazione; `vj.service` riavviato e attivo. Verificati via API gli alias `shuffle->timed` e `ambient->full`, la presenza in UI di "A tempo"/"Video intero" e l'assenza dei vecchi pulsanti. **Correzione ripetizione punto (stesso giorno)**: backup `vj_server.py.bak-repeatpoint-20261219` e `vj_gst_renderer.py.bak-repeatpoint-20261219`; verificato dal vivo con demo 120 BPM, `repeat_beats=2`, `seek_beats=8`, `clip_beats=0`: journal con `11.8s` ripetuto più volte, poi nuovo punto `24.4s` ripetuto, poi `19.1s` — tutti `ok=True`. Impostazioni originali ripristinate dopo il test (`mode=beat`, `clip_seconds=999`, `clip_beats=0`, `seek_beats=0`, `repeat_beats=0`, `random_start=false`, `audio_source=auto`, `demo_bpm=120`). Nessun errore rilevante negli ultimi minuti. **Non ancora verificato dal vivo**: l'EOS completo in Video intero fino al passaggio casuale (logica installata e servizio attivo).
- **Crossfade**: resta un problema separato e non è stato risolto in questo passaggio; la ridefinizione delle modalità è ortogonale a Fluido/Crossfade.
- **Incidente freeze 2026-12-19 ~00:48**: il journal si ferma alle 00:48:32 a metà sequenza di `Repeat random point` (modalità smooth, nessun errore, nessuna riga Crossfade); la UI rispondeva con stato stale e lo schermo era nero con solo overlay FPS. Processo in `futex_do_wait` su tutti i thread (deadlock nel loop principale, probabilmente nel percorso seek/pipeline sotto `_lock`), `CmaFree` a 136 kB su 128 MiB. Il test crossfade (mix, 3 s) delle 00:49 è arrivato a freeze già in corso: il comando `next` non ha mai prodotto log `Crossfade`. Recuperato con `systemctl restart vj` (00:53): video tornato, impostazioni utente intatte (`mode=beat`, `crossfade_mode=smooth`, `seek_beats=32`, `repeat_beats=4`). **Non ritestare il crossfade finché non c'è una guardia su CMA libera/dmabuf con fallback a pipeline pulita e/o watchdog sul loop.**
- **Fix crossfade + secondo test (2026-12-19 ~02:07)**: nel renderer aggiunte (1) guardia `CmaFree < 8192 kB` → fallback a taglio pulito in `switch_to` (soglia tarata: a riposo sano la CMA libera è solo ~23 MiB su 128 MiB totali, al freeze era 0,136 MiB); (2) `set_state(PLAYING)` asincrono al posto di `sync_state_with_parent()` per il deck entrante (il sync poteva bloccare il loop principale sotto `_lock`); (3) timeout preroll di 5 s in `poll()` → riavvio pulito del clip entrante; (4) log `Crossfade done`. Test controllato (mix 2,0 s, un `next`): journal `Crossfade (2.0s)` → `Crossfade done` dopo ~3 s, processo vivo; **ma gli screenshot durante/dopo la dissolvenza sono neri dal secondo scatto** (il deck entrante non produce frame visibili nel mixer) e la `CmaFree` è crollata a 564 kB, poi 108 kB anche in smooth. **Il riavvio del servizio non ripristina la CMA libera** (708 kB dopo restart pur con video fluido a 18,8 fps): allocazioni/frammentazione nel pool da 128 MiB persistono oltre la morte del processo VJ (probabilmente GPU/Xorg o driver), recuperabili presumibilmente solo con reboot della box. Esito: crossfade a 2 deck **non vitabile in modo affidabile su questa RK3229** allo stato attuale; la guardia installata fa degradare in taglio pulito senza freeze. Backup renderer: `vj_gst_renderer.py.bak-xfadefix-20261219`.

### 11. Possibile sviluppo futuro: porting su x86 (annotato 2026-12-19, non implementato)
- **Conclusione**: il programma può girare su hardware x86 senza riscritture; server, UI web, logica beat/modalità/camera, shader GLSL ES 1.0 e `glvideomixer` sono generici (Python3 + PyGObject/GStreamer + OpenCV/numpy + ffmpeg). Va adattato solo il renderer in `vj_gst_renderer.py`:
  1. **Decoder**: `v4l2slh264dec` (riga 948 in `_play_single`, riga 1323 in `_make_deck`) è il decoder Rockchip rkvdec, assente su x86. Sostituire con factory rilevata a runtime: VA-API (`vah264dec`/`vaapih264dec`) se disponibile, altrimenti software (`avdec_h264`), sufficiente per 720p su CPU x86 moderna.
  2. **Ambiente GL** (righe 19–26): `GST_GL_PLATFORM=egl`/`gles2` forzati funzionano con Mesa/EGL anche su x86, ma `XAUTHORITY=/home/nicola/.Xauthority` è hardcoded → rendere parametrico (utente/display da ambiente).
  3. **Guardia CMA/dmabuf** (`_dmabuf_count` riga 1171, recycle righe 1876–1881): su x86 non esiste il pool CMA da 128 MiB → disattivare; è la causa probabile dei blocchi crossfade sulla RK3229.
  4. **Canvas**: 512×288 tarato sulla Mali-400 → rendere parametrico, su x86 salire a 1280×720+.
- **Vantaggio atteso su x86**: niente CMA → il crossfade a 2 deck non si blocca per esaurimento buffer; restano driver VA-API/Mesa e buone librerie GStreamer da installare. Il vincolo codec attuale (deck H.264/MP4-only, `qtdemux`) resterebbe a meno di aggiungere `matroskademux` col decoder software.

---

## Update 2026-12-19 sera — GLOW, Mirror simmetrico, Vignette forte, Slider webcam, Persistenza sezioni, Glow calibrato

**Box:** Armbian 6.18 (Trixie, Python 3.13, GStreamer 1.26.2), IP `192.168.10.109` / `rk322x-box.local`, Mali-400 @ 500 MHz, Cortex-A7 @ 1.2 GHz, CMA pool 128 MiB.

### 1. Nuovo effetto **GLOW** (alone luminoso sulle alte luci)
- Registrato in `EFFECTS`, `SOFT_EFFECTS`, `DEFAULT_EFFECT_AUDIO_MAP` (source `energy`, base 0.25, amount 0.75).
- **GPU**: aggiunto uniform `u_glow` in `FX_COMBINED_SHADER` + `FX_COLOR_SHADER` + builder uber-shader.
  - Blur a 4 tap (offset `vec2(0.012, 0.018) * (0.5 + gamt)`) → media → `screen blend` (additivo con `1 - (1 - c) * (1 - gbr)`).
  - Soglia `0.45`, guadagno `2.0 * gamt`, clamp `u_glow` 0–1.2.
- **CPU fallback** (`apply_effect` in `vj_server.py`): `GaussianBlur(2.5 + 8.0*inten)`, sottrazione `(115,115,115)`, `screen blend` con fattore `min(2.0, 0.5 + inten)`.
- **Descrizione** in `FX_INFO`: "Alone luminoso sulle alte luci: sfuma le zone più brillanti e le somma al video, con intensità regolabile."
- **Deploy & test**: backup `vj_gst_renderer.py.bak-glowmirror-20261219`, `vj_server.py.bak-glowmirror-20261219`; calibrazione successiva `vj_gst_renderer.py.bak-finalglow-20261219`, `vj_gst_renderer.py.bak-glowstrong-20261219`. Screenshot finali 1.5–2.1 MB (video visibile con alone, non bruciato né nero).

### 2. **Mirror simmetrico** (entrambi i lati)
- **GPU** (`FX_GEOM_SHADER` + `FX_COMBINED_SHADER`): sostituito il campionamento `abs(uv.x-0.5)+0.5` (un lato solo) con forma simmetrica `0.5 - abs(uv.x-0.5)` + blend `mix(col, (col+flipped)*0.5, u_amt)` per X e Y (quando `u_mirror_y=1`).
- **CPU fallback**: `cv2.addWeighted(frame, 0.5, flipped, 0.5)` + blend lineare con `intensity`.
- **Descrizione** aggiornata: "Specchio simmetrico: fonde ogni metà con la sua immagine riflessa, in modo uniforme su entrambi i lati; l'intensità controlla quanto si applica."

### 3. **Vignette rafforzata**
- Coefficiente alzato da `0.4 + u_vig*0.9` a `0.5 + u_vig*1.35` in entrambi gli shader fusi.
- Clamp `u_vig` esteso da `1.2` a `2.0` (Python `_set_color_uniforms`, `set_effect_uniforms`, `_apply_uniforms`).
- **Descrizione** aggiornata: "Scurisce gradualmente gli angoli per concentrare lo sguardo al centro. Effetto rafforzato."

### 4. **Slider webcam (driver + software)**
- **Driver V4L2** (EyeToy gspca `/dev/video4`): `brightness` 0–255, `saturation` 0–255 (default 127). Lettura confermata da `v4l2-ctl --list-ctrls`.
- **Software** (per controlli assenti nel driver): `contrast` 0–255, `sharpness` 0–255 applicati via `cv2.convertScaleAbs` (alpha) e `cv2.addWeighted` con blur inverso.
- **Plumbing**: `CameraThread.set_controls(dict)` → `_apply_controls_to(cap)` + `_apply_software(fr)` a ogni frame; salvati in `vj_settings.json` (`camera_brightness`, `camera_saturation`, `camera_contrast`, `camera_sharpness`); applicati all'avvio e a ogni cambio via `/api/settings`.
- **UI**: 4 slider nella sezione Camera (visibili solo in `camera_mode != off` e `camera_input = usb`), pulsante "Reset 127", etichetta "(luminosità/saturazione: driver · contrasto/nitidezza: software)".

### 5. **Persistenza stato sezioni UI (localStorage)**
- 9 `<details id="...">` (`card-audio`, `analysissection`, `gainsection`, `card-playback`, `camsection`, `card-trigger`, `card-effects`, `card-library`, `warpsection`) con `localStorage` key `vj-sections`.
- Stato aperto/chiuso sopravvive al reload del browser (per browser/dispositivo).
- Hint nei titoli chiusi aggiornati live (es. `Playback: beat · Fluido · 999s/clip`, `Audio: 120 BPM · 0.84 conf · auto`, `Effetti: fixed · saturate · 12`, ecc.).

### 6. **Crossfade guard attiva** (confermato 2026-12-19 ~02:07)
- `CmaFree < 8192 kB` → fallback a taglio pulito in `switch_to` (soglia tarata: idle sano ~23 MB su 128 MB, freeze 0.136 MB).
- `set_state(PLAYING)` asincrono al posto di `sync_state_with_parent()` per il deck entrante.
- Timeout preroll 5 s in `poll()` → riavvio pulito del clip entrante.
- Log `Crossfade done` aggiunto.
- **Esito test controllato**: nessun freeze, processo vivo, ma deck entrante non produce frame visibili (screenshot neri dal 2° frame) e CMA crolla a ~0,5 MB. Il riavvio del servizio **non** ripristina la CMA libera (708 kB dopo restart con video fluido a 18.8 fps): allocazioni/frammentazione persistono nel pool GPU/Xorg/driver, recuperabili solo con reboot. Crossfade a 2 deck **non vitabile in modo affidabile** su questa RK3229; la guardia degrada in taglio pulito senza freeze.

### 7. **Calibrazione GLOW finale**
- Soglia abbassata a 0.45, guadagno 2.0, offset blur `0.012/0.018` (era 0.006/0.010), CPU blur `2.5+8.0*inten`, sottrazione 115.
- **Screenshot test**: 1.5 MB (glow forte), 2.1 MB (glow calibrato) — video visibile con alone luminoso, non bruciato.
- Backup: `vj_gst_renderer.py.bak-glowstrong-20261219`, `vj_server.py.bak-glowstrong-20261219`, `vj_gst_renderer.py.bak-finalglow-20261219`.

---

**Stato live al 2026-12-19 02:55:**
- `vj.service`: **active**, FPS 17–20 (Mali-400 500 MHz, Cortex-A7 1.2 GHz).
- `CmaFree`: ~3.8–6 MB (guardia attiva, nessun freeze).
- Web UI `:8080` completa: tutte le sezioni collassabili con persistenza, effetti GPU (13/13 verificati incl. glow/mirror/vignette), camera full/PiP/overlay con 6 blend mode + 4 slider, beat engine con trigger/seek/repeat, libreria griglia/lista, calibrazione 4-punti.
- Impostazioni utente ripristinate: `mode=beat`, `crossfade_mode=smooth`, `crossfade_seconds=2.6`, `seek_beats=0`, `repeat_beats=0`, `effect=saturate` (fixed, reactive).

**Prossimi step possibili:**
- Test "Video intero" EOS con clip corta (logica installata, mai verificata end-to-end).
- Reboot box per reset CMA pool completo (se l'utente approva).
- Boot IP splash `~/ip_splash.py` (180 s countdown, exit su prima connessione SSH/HTTP/VJ).
- Test telefono HTTPS `:8443` reale.

---

## Update 2026-12-19 sera — Palette elegante, Header pulito, Card Impostazioni generali, CMA 192M

**Box:** Armbian 6.18 (Trixie), IP **192.168.10.100** / `rk322x-box.local` (nuovo DHCP post-reboot), Mali-400 @ 500 MHz, Cortex-A7 @ 1.2 GHz, **CMA pool 192 MiB** (era 128 MiB).

### 1. Palette elegante e coesa (7 sezioni)
| Sezione | Colore | Hex | Tono |
|---------|--------|-----|------|
| Audio & Beat Engine | cyan-400 | `#22d3ee` | tecnico, freddo |
| Playback | green-400 | `#4ade80` | vivo, riproduzione |
| Trigger beat | amber-400 | `#fbbf24` | caldo, ritmico |
| Effetti GPU | purple-400 | `#c084fc` | creativo, misterioso |
| Libreria Clip | orange-400 | `#fb923c` | contenuto, media |
| Calibrazione proiettore | pink-300 | `#fda4af` | precisione, morbido |
| Impostazioni generali | indigo-400 | `#818cf8` | sistema, configurazione |

Tutte le sezioni hanno peso visivo uniforme (stessa saturazione/luminanza), distinte solo per hue.

### 2. Header pulito
- **Rimosso**: BPM (ridondante, visibile in "Audio & Beat Engine"), counter Beat (inutile)
- **Aggiunto**: Data/ora live (`hdatetime`, aggiornata al secondo), Stato/modalità (`hstatus` = `mode_effective`: beat/timed/full), CMA libera (`hcma` in MB da `/proc/meminfo`)
- **Rimasti**: FPS, OSD FPS toggle

### 3. Nuova card **Impostazioni generali** (in fondo)
- ID `gensettings`, persistenza `localStorage` (`vj-sections`) come le altre 9
- Colore viola `#818cf8`
- Placeholder: "Sezione in costruzione — qui verranno spostati controlli globali (rete, avvio, logging, manutenzione)"
- Griglia vuota `id="gengrid"` pronta per futuri controlli
- Hint chiuso: "costruzione"

### 4. CMA aumentato a 192 MiB
- Modificato `/boot/armbianEnv.txt`: `extraargs=coherent_pool=2M consoleblank=0 cma=192M`
- Reboot eseguito (box ha preso nuovo IP `192.168.10.100`)
- **Da verificare** al prossimo boot: `CmaTotal` ~196608 kB, `CmaFree` al boot ~190+ MB
- **Verificato post-reboot (2026-12-19 06:22, `192.168.10.103`)**: `CmaTotal: 196608 kB`, `CmaFree: 170960 kB` (~167 MiB liberi con `vj.service` attivo, `MemAvailable: 754180 kB`).
- Obiettivo: più headroom prima che scatti la guard (8 MB), meno fallback a taglio pulito

### 5. Thumbnail `stash65[20].mp4` mancante — ✅ RISOLTO (vedi sotto)
- Era causata da frame iniziale nero / cache invalida; risolta con retry multi-timestamp (`mean > 22`, `max > 45`) in `get_or_make_thumb()` e rigenerazione (`1437 byte`, `mean=191`).

---

**Stato live al 2026-12-19 10:17:**
- `vj.service`: **active** (`RestartSec=2`, `TimeoutStopSec=5`), IP box **`192.168.10.103`** (`rk322x-box.local`, MAC `34:c3:d2:0c:18:08`)
- CMA: **`CmaTotal: 196608 kB`** (`CmaFree: 170960 kB` al boot; in esercizio scende a `~0.3–15 MB` perché Linux presta i blocchi CMA inutilizzati alla **page cache** dei video — `Cached ~660–717 MB`, `MemAvailable ~671–721 MB`, `dma_buf` reale solo `~19 MB` / `10–15` oggetti: **non è un leak** e riavviare il box non serve per questo; resta da aggiornare in futuro la guardia `CmaFree < 8192 kB` in `vj_gst_renderer.py` per usare `dmabuf`/`MemAvailable`)
- Web UI `:8080` completa: 10 sezioni collassabili con persistenza, palette elegante, header pulito (**rimosso** il pill fuorviante `#hcma` dalla topbar, backup `vj_server.py.bak-nohcma-20261219`), card Impostazioni generali
- Popup `fbsetbg` all'avvio rimosso (`~/.fluxbox/overlay` → `background: unset`, `~/.fluxbox/init` → `session.styleOverlay: ~/.fluxbox/overlay` + newline su `toolbar.visible: false`).
- Hotspot fallback `/usr/local/bin/mx9_wifi_fallback.py` aggiornato (backup `.bak-20261219`): captive portal stile WLED (`dhcp-option=114` RFC 8910, probe Android/iOS/Windows/Firefox, `ThreadingHTTPServer`), doppia scelta (**Rimani sull'hotspot e apri MX9 VJ** con sblocco captive per client vs **Connetti a un'altra rete Wi-Fi** con **Aggiorna**), auto-reconnect periodico prudente ogni `180s` (solo se AP vuoto e nessun `/stay`) + pulsante **Riprova reti salvate ora** (`POST /retry`). Verificati `py_compile`, `dnsmasq --test` (`2.91`), `has_saved=True`, `IW_OK`; da testare live al prossimo spegnimento del router.
- **Upload, transcodifica, cartelle & libreria (2026-12-19 07:15)**:
  - **Cartelle standardizzate**: `import2010/` → **`incoming/`**, `media/2010/` → **`media/clips/`** (con migrazione chiavi cache thumbnail `THUMBS_RENAMED=19`).
  - **Upload/transcode universali**: controllo `_mp4_needs_transcode()` pre-expose su `.uploading`, estensioni ampliate (`.3gp`, `.wmv`, `.flv`, `.ts`, `.m2ts`, `.mts`, `.ogv`, `.asf`, `.vob`, `.divx`, `.f4v`, ecc.), cap `-r 30` solo se sorgente `> 30.5 fps`, `scale` con `SAR` + `pad=640:360` + `setsar=1` (`w % 64 == 0` elimina la banda verde su RK3229/`rkvdec`+`glvideomixer`, verificato `green_cnt=0` su `1000076817.mp4`).
  - **Thumbnail robuste**: `get_or_make_thumb()` prova `("2", "5", "1", "0.5", "10", "0")` scartando frame neri (`mean ≤ 22` / `max ≤ 45`); `stash65[20].mp4` rigenerata (`1437 byte`, `mean=191`).
  - **Link Wi-Fi in Impostazioni generali**: pulsante `href="/wifi"` (`302` a `http://10.42.0.1/` quando l'hotspot è attivo, oppure stato live `wlan0` e credenziali `MX9-VJ-Setup`).
  - **Libreria**: ordinamento `Nome` / `Data` / `Dimensione` (persistito in `localStorage` `vj-lib-sort`), metadati dimensione/data per clip, e selezione multipla con `delete_many` (elimina anche sorgenti omonimi in `incoming/` e thumbnail). Verificati `py_compile`, `node --check`, `STATE_OK`, `THUMB_CACHE_OK`, `DELETE_MANY_OK`.
- **BeatAgent v2 predittivo (2026-12-19 07:32, backup `.bak-beatv2-20261219`)**:
  - **Pipeline DSP**: STFT `win=512, hop=256` (50% overlap, `62.5 Hz`, `16 ms`) + rimozione DC (EyeToy `Namtai` ha `-0.026` DC) + **SuperFlux multi-banda** (`31–188 Hz` kick `1.45/1.50`, `219–625 Hz` punch `1.25/1.15`, `1–6 kHz` click/hats `0.65/0.55`, broadband `0.25/0.15` — funziona sia su impianti club sia su speaker telefono senza bassi) + autocorrelazione FFT con interpolazione parabolica sub-lag e isteresi anti-jump/anti-octave-flip.
  - **Oscillatore PLL predittivo** (`time.monotonic()`): fase continua, correzione dolce `kp/ki` compensando il ritardo di 1 hop, re-sync solo dopo 3 onset coerenti fuori fase, phase-snap istantaneo al lock e al re-lock, flywheel/coast fino a `4s` durante i breakdown, gate silenzio (`level >= 0.045`).
  - **Verifica live iniziale (`hw:1,0 Namtai`, telefono vicino senza bassi)**: `79.7 → 79.8 → 79.9 → 79.9 BPM` (`±0.1 BPM`), `confidence 0.61 → 0.90`, `beat_locked=true`, `mode_effective="beat"`, `FPS 21.5–23.8`.
- **UI Beat 60 FPS, Gain in dB & Auto-Threshold (2026-12-19 07:45–07:55, backup `.bak-uibeat60-20261219`, `.bak-gaindb-thr-20261219`, `.bak-autothr-20261219`)**:
  - **LED beat predittivo a 60 FPS**: polling `/api/audio` ridotto a `120 ms` (con guardia `audioBusy`) + interpolazione fase in `requestAnimationFrame` (`animateBeat()` con compensazione mezza-RTT), indicatori `LOCK` / `±ms`.
  - **Gain ingresso in dB**: slider **`-18 dB .. +24 dB`** (`step="1"`, default `+12 dB` = `4.0×`, clamp lineare `[0.05, 16.0]`) per attenuare anche segnali molto forti o vicini al clipping.
  - **Soglia onset completamente automatica**: rimossi slider soglia e barra onset dalla UI (richiesta minimale: resta solo il LED beat pulsante nella topbar); `_auto_thr_mul` adattivo in `[1.1, 3.4]` (default `2.0`, passo `-0.12` / `+0.16`) con campi diagnostici in `/api/audio`: `beat_phase`, `beat_locked`, `beat_err_ms`, `onset_flux`, `onset_mean`, `onset_std`, `onset_thr`, `onset_hit_seq`.
- **Filtro a pettine binario & analisi `real_130.raw` (2026-12-19 08:02, backup `.bak-comb2-20261219`)**:
  - **Analisi forense `real_130.raw` (8s prima del cantiere)**: picchi di autocorrelazione rigorosamente ogni `128 ms` (`lag=16/24/32/40/47`, half-bar `lag=63` ≈ `1008 ms` `ac=0.450`, `117.2 BPM`), energia negativa a `130 BPM` (`-0.140`) su tutte le bande e **`0.60%` di clipping (`|x|>=0.99`)** col telefono troppo vicino al microfono. Il vecchio termine `+0.25*ac[3L]` favoriva l'alias `4/3×` (`156–158 BPM`).
  - **Fix applicato e deployato** ([vj_server.py](file:///D:/projects/MX9%204K%20(RK3229)/vj_server.py)): pettine binario `L + 0.85*2L + 0.45*4L` (rimosso `3L`), `tempo_prior = exp(-0.5 * (oct_dist / 0.48)^2) * 0.30 + 0.70`.
  - **Test sintetici (6/6 superati, `ALL_6_COMB_ASSERTS_PASSED`)**: `120_clean` (`120.42 BPM, conf=1.00, err_ms=7.7`), `phone_nobass_128` (`128.54 BPM, conf=1.00, err_ms=10.2`), `132_vibrato_pad` (`132.47 BPM, conf=0.82, err_ms=21.0`), `switch_120_to_140` (`re-lock → 139.52 BPM, err_ms=7.5`), `92_hiphop` (`91.78 BPM, conf=0.98, err_ms=7.8`), `pure_noise` (`conf=0.00, lock=False`).
  - **Stato verifica live iniziale**: poi superato e rifinito dalle iterazioni multi-banda e anti-double-time qui sotto.
- **UI Refresh & Range BPM Elastico (2026-12-19 08:08–08:20, backup `.bak-uirefresh-20261219`, `.bak-elastic-uiref-20261219`)**:
  - **Velocità aggiornamento pagina web** in **Impostazioni generali**: griglia di pulsanti `#uirefseg` (nessun `<select>`) con `120ms · 250ms · 500ms · 1s · 2s · Pausa` (`localStorage` `vj-ui-refresh`) + checkbox auto-rallentamento `1 s / 8 s` mentre la camera telefono trasmette (`#ui_refresh_cam`, `vj-ui-refresh-cam`). Hint live `Wi-Fi · UI ...`. Verificato `HTTP/1.1` keep-alive già attivo su `vj_server.py`.
  - **Range BPM elastico (senza setting dedicato)**: lag autocorrelazione `16–85` (`~44–234 BPM` grezzi, stesso `nfft=2048`), octave fold solo agli estremi **`50–215 BPM`**, rimossi i clamp PLL nascosti `64.0 / 196.0` → **`45.0–225.0 BPM`**.
- **Multi-banda adattiva stabile (2026-12-19 08:26–08:29, backup `.bak-multiband-20261219`, `.bak-mbstable-20261219`)**:
  - 4 inviluppi SuperFlux in parallelo: **`mix`**, **`low`** (`31–188 Hz`), **`mid`** (`219–625 Hz`), **`high`** (`1–6 kHz`). Fast-path a **1 sola FFT** quando `ac_conf >= 0.48`.
  - Quando la confidence scende (`< 0.48`), scansiona le altre bande (`min_peak=0.17` sulle bande singole) e si sposta solo su candidati **stabili**: cooldown `>= 1.5 s`, margine chiaro e **2 valutazioni consecutive** coerenti su banda e BPM entro `±6%`; rientro automatico sul `mix` se tutte le bande restano `< 0.20`.
  - **Fix bug peak-picker PLL**: `_prev_flux` e confronto picco ora usano **`cur_lock`** (prima usavano `onset_lock` sporco) + phase-snap pulito al cambio banda (`err_ms` crollato da `103.9 → 8.3 ms` su `high` e da `70.3 → 7.5 ms` su `mid`). Nuovo campo diagnostico `/api/audio`: **`beat_band`**.
- **Anti-double-time `2×` (2026-12-19 08:43, backup `.bak-antidbl-20261219`)**:
  - **Diagnosi live**: con audio telefonico quasi privo di bassi (`bass: 0.038–0.060`, `high: 0.735–0.907`), il tracker era salito a **`224.2 → 224.7 BPM`** (`2×` di `~112 BPM`) e il filtro `is_octave` simmetrico bloccava il rientro a `0.5×`.
  - **Fix** ([vj_server.py](file:///D:/projects/MX9%204K%20(RK3229)/vj_server.py)): disambiguazione armonica `octave-down` in `_score_env()` sopra `165 BPM` (su audio povero di bassi / banda `high`, o `ac_half >= 1.02 * ac_cur`, o `> 208 BPM`), `tempo_prior = exp(-0.5 * (oct_dist / 0.65)^2) * 0.22 + 0.78`, e sblocco asimmetrico di `is_octave` sopra `170 BPM` (permette `0.5×` dopo 3 letture coerenti).
  - **Test sintetici (13/13 superati, `ALL_ANTIDBL_ASSERTS_PASSED`)**: `phone_112_loud_8th_hats` (`111.96 BPM, conf=0.91`), `phone_120_loud_8th_hats` (`120.45 BPM, conf=0.95`), `club_120_loud_hats` (`120.37 BPM, conf=1.00, err=7.4 ms`), `52_slow` (`52.05`), `92_hiphop` (`91.78`), `switch_120_to_140` (`139.52`), `178_dnb` (`178.20, err=3.2 ms`), `200_gabber` (`199.07, err=5.8 ms`), `mud_low_mid_click_128` (`mix → high, 128.60, err=8.3 ms`), `rumble_hiss_mid_116` (`mix → mid, 116.46, err=7.5 ms`), `pure_noise` (`seed 7/13/99`: sempre `conf=0.00, lock=False`).
  - *(Nota: sui casi da telefono con hi-hat in ottavi più forti della cassa, `err_ms` sale a `57–134 ms` pur con BPM preciso; su audio con cassa resta `~7 ms`.)*
  - **Stato servizio**: poi evoluto nel motore `spec6` + template timbrico e nella tenuta su stacchi/break qui sotto.
- **Periodogramma `spec6` + Template timbrico a 16 bin (2026-12-19 09:14, backup `.bak-spec6tmpl-20261219`)**:
  - **Architettura** ([vj_server.py](file:///D:/projects/MX9%204K%20(RK3229)/vj_server.py), `-27` righe): sostituita la commutazione rigida tra 4 bande con **buffer circolare pre-allocato `(1024, 6)`** float32 su 6 bande logaritmiche (`sub`, `kick`, `lowmid`, `mid`, `pres`, `high`), `rfft` vettorializzata unica pesata per nitidezza ritmica (`clarity_b²`, le bande rumorose si spengono da sole; intervallo `1.0 s` a lock stabile, `0.75 s` in acquisizione).
  - **Template di pattern ciclico (`16×6` float32)**: impara il profilo timbrico lungo il beat (riallinea `bin 0` se la cassa/battere cade stabilmente sul levare) e filtra i picchi in levare (`0.32..0.68`) che assomigliano a `T[8]` più che a `T[0]`. Mantiene la disambiguazione `octave-down` e `phase-snap` al re-lock.
  - **Benchmark A/B Cortex-A7 (`ALL_15_SPEC6_TMPL_ASSERTS_PASSED`)**:
    - `phone_112_loud_8th_hats`: `err` **`134.4 → 4.6 ms`** (**29× meglio**), `c=1.00`, `111.96 BPM`
    - `phone_120_loud_8th_hats`: `err` **`56.9 → 12.7 ms`** (~**4.5× meglio**), `c=1.00`, `120.46 BPM`
    - `offbeat_groove_124`: `err` **`7.8 → 4.7 ms`**, `c=1.00`, `124.50 BPM`
    - `switch_120_to_140`: `139.48 BPM`, `c=0.96`, `err=8.1 ms`
    - `mud_low_mid_click_128` (`band=high`, `128.57`, `err=8.1 ms`), `rumble_hiss_mid_116` (`band=lowmid`, `116.47`, `err=7.7 ms`), `52_slow` (`52.05`), `92_hiphop` (`91.76`), `178_dnb` (`178.19`), `200_gabber` (`199.05`), `pure_noise` (`7/13/99`: sempre `c=0.00, lock=False`).
    - **CPU misurata** (con servizio video attivo): `56.95%` di 1 core (`14.24%` su 4 core totali, `+~3.1%` totali rispetto al baseline `44.34%` su 1 core).
- **Tenuta tollerante su stacchi/break (2026-12-19 09:24, backup `.bak-breakhold-20261219`)**:
  - **Hold/flywheel**: dopo un vero lock, `holding_break = 10 s` (`coasting = 12 s` in silenzio) mantiene `pll_locked=True` e `confidence >= 0.32` (non ricade in caccia continua di BPM né sporca `_tmpl`, congelato quando `_ac_conf < 0.25`).
  - **Cambio BPM adattivo**: dentro la finestra di tenuta richiede **5 letture coerenti** con `ac_conf >= 0.45`; dopo `10 s` senza riaggancio rilassa a **3 letture** con `ac_conf >= 0.28` per cercare un nuovo tempo.
  - **Test sintetici (`ALL_BREAKHOLD_ASSERTS_PASSED`)**: `break_8s_124` (fine stacco 8 s: `124.65/c=0.89/LOCK`, drop: `124.60/c=0.96/LOCK`), `fill_3s_120` (`120.47 → 120.38, c=0.99 → 0.98`), `long_break_14s_to_136` (tiene `120.43` a metà break, poi riaggancia `135.69/c=0.91`), `phone_112_loud_8th_hats` (`111.96/c=1.00/e=4.6 ms`), `switch_120_to_140` (`139.52/c=0.99/e=7.8 ms`), `178_dnb` (`178.19/c=1.00/e=4.2 ms`), `pure_noise_7` (`c=0.00/L=False`).
  - **Stato servizio & riscontro**: `vj.service` `active`, **feedback live positivo dell'utente** (*"mi sembri funzioni bene"*).
- **Anti-freeze GStreamer a 3 livelli + `faulthandler` (2026-12-19 09:34–10:17, backup `.bak-antifreeze-20261219`, `.bak-antifreeze2-20261219`, `/etc/systemd/system/vj.service.bak-antifreeze-20261219`)**:
  - **Incidente `09:33:47`**: deadlock `futex_do_wait` (`fps=0.0`) su `deck_11`/`deck_12` durante `Repeat random point` rapido su `stash61[10].mp4`; il vecchio watchdog girava nel main thread ed è rimasto bloccato anche lui.
  - **Fix v1 (`09:38`)**: serializzazione teardown `_bg_null_thread` in `_detach_deck()`/`_start_clean_pipeline()`, gate `first_frame` + cooldown seek `0.65 s`, thread daemon `_hard_watchdog` indipendente (`os._exit(1)` se loop/0 FPS stallo `> 12 s`, grace `20 s`), `vj.service` `RestartSec=2` / `TimeoutStopSec=5`. Stress test superato (`ANTIFREEZE_STRESS_OK`: 12 `seek_random` + 3 `next`, `NRestarts=0`).
  - **Incidente `10:11:06`**: nuovo stallo al cambio clip pulito verso `stash64[11].mp4` (`effect=pixelate`, `45.8 MB`, GOP `8.34 s`) subito prima del `Random seek`; **`_hard_watchdog` è intervenuto correttamente alle `10:11:19`** (`os._exit(1)`) e `systemd` ha riavviato `vj.service` alle `10:11:22`. Rilevati anche 3 errori `qtdemux` `not-negotiated (-4)` tra `09:46–09:51` durante raffiche di `Repeat random point` (`~1 s`).
  - **Fix v2 (`10:15`)**: (1) spostato `_layout_video_pad()` fuori dal buffer probe del streaming thread (`_on_deck_first_frame`) al main thread in `poll()` per eliminare lock inversion con `seek_simple`/`set_state`; (2) tempo di assestamento `0.30 s` dopo `first_frame_t` prima di inviare `FLUSH | KEY_UNIT` seek (sia in `_try_random_seek_deck()` sia in `_seek_to_fraction()`), cooldown seek `0.80 s`, timeout `first_frame`/durata `2.5 s`, warning se `_wait_bg_null()` scade, passaggio esplicito `FLUSH_START`/`FLUSH_STOP` in `_on_deck_event`; (3) breadcrumb di fase (`_wd_phase`, `gst._phase`) e **`faulthandler.dump_traceback(all_threads=True)`** in `_hard_watchdog()` per avere lo stack trace completo di ogni thread nel journal se dovesse ripresentarsi uno stallo.
  - **Rimosso pill `CMA` dalla topbar** (`#hcma`, backup `.bak-nohcma-20261219`): `cma_free_kb` resta in `/api/state` per diagnostica; la vecchia nota delle `02:07` sul presunto esaurimento CMA persistente è stata corretta sopra (era page cache Linux).
  - **Verifica live post-v2 (`STRESS_V2_DONE`)**: stress test mirato `stash64[4] → stash64[11] → stash61[10]` × 2 (`effect=pixelate`, 6 switch + 20 seek rapidi) → tutti `ok=True`, **zero errori/warning**, `MainPID=20066`, `NRestarts=0`, `19.7–19.8 FPS` (anche con `CmaFree=0` per page cache), impostazioni originali ripristinate.
  - **Shutdown box**: eseguito `sync && shutdown -h now` su richiesta utente al termine della verifica.
- **Pulizia `incoming/` & Fix definitivo deadlock `glvideomixer ! glshader` (`2026-12-19 20:44–21:13`, IP `192.168.10.106`)**:
  - **Auto-cancellazione originali**: [vj_server.py](file:///D:/projects/MX9%204K%20(RK3229)/vj_server.py) (backup `.bak-rmorig-20261219`): `TranscodeThread` ora rimuove il file sorgente da `incoming/` solo dopo `rc == 0`, output non vuoto, `os.replace()` riuscito e verifica `realpath` dentro `incoming/` (`PY_COMPILE_OK`, `RMORIG_LOGIC_OK`).
  - **Pulizia immediata**: rimossi tutti i **19 `.avi` già transcodificati** da `/home/nicola/vj/incoming/` (**`2504.8 MB` liberati**, disco da `5.1G / 15G` → **`2.7G / 15G`**, `12G` liberi, `media/clips/` `281 MB` intatto).
  - **Keyframe futuri transcode**: aggiunto `-g 60 -keyint_min 30` in `TranscodeThread._build_cmd()` (`.bak-pipeseek-20261219`) perché le clip vecchie avevano GOP `8.34–10.0 s` (250 frame).
  - **Causa radice esatta catturata da `faulthandler` & bisezione (`20:44:08 → 21:03`)**:
    1. `faulthandler` al boot (`20:44:08`): `vj_gst_renderer.py:1499` in `_try_random_seek_deck()` (`loneyVideo`, `fx=none`, `dmabuf=10`, `cma_kb=176520`).
    2. Bisezione empirica su RK3229: **qualunque** pipeline `glvideomixer ! glshader` va in deadlock sistematico durante `seek_simple` su GStreamer 1.26.2 + Lima/Mali-400 (anche con shader vuoto, senza vertex warp, senza `queue`, senza `FLUSH` e anche dopo `PAUSED`).
    3. Test topologie alternative (`task-2554`): `nomixer_combined` (`391` frame, `avg 3.5 ms`, `10/10` seek) e **`mixer_sh_upstream`** (`glshader` **a monte** dentro ciascun deck, `364` frame, `avg 6.4 ms`, `max 12.4 ms`, `10/10` seek). Inoltre `force-live=false` su `glvideomixer` dimezza la latenza di seek (`10.0 → 4.7 ms`, `max 78.8 → 8.9 ms`) e `self.pipeline.seek_simple(...)` (single-deck, senza camera) evita il flush asimmetrico (`8/8` salti reali sui PTS).
  - **Fix applicati in [vj_gst_renderer.py](file:///D:/projects/MX9%204K%20(RK3229)/vj_gst_renderer.py)** (backup `.bak-pipeseek-20261219`, `.bak-shupstream-20261219`, `PY_COMPILE_OK`):
    - Spostato `glshader` (`FX_COMBINED_SHADER` + `FX_WARP_VERTEX`) **a monte** di `glvideomixer` dentro `_make_deck()` (stesso pattern già usato dal deck camera); `set_effect_uniforms()` aggiorna gli uniform su active e outgoing deck.
    - Impostato `glvideomixer force-live=false`.
    - Introdotto `_seek_deck_or_pipeline()` (usa `self.pipeline.seek_simple` quando single-deck & senza camera, fallback per-deck solo durante crossfade/camera); `_on_deck_event` riallinea `pad.set_offset()` solo quando `st["per_deck_seek"]` è `True`.
  - **Verifica headless (`HDMI-1` attualmente `disconnected`, sostituito solo il sink con `fakesink sync=false`)**:
    - `loneyVideo` (`task-2594` e `task-2605`): **9/9 seek + cambio effetto live (`pixelate`) OK**, `124–135 FPS`, `dmabuf=10`, `per_deck=False`.
    - `task-2601` (5 clip critiche `stash64[4]`, `stash61[10]`, `stash64[11]`, `stash65[21]`, `loneyVideo`): **`ALL_5_SWITCHES_OK`**, `114–130 FPS`, `dmabuf=10`, `del pipe` `2.1–2.7 ms`.
    - **Nota teardown headless (`lima`)**: nei test `fakesink sync=false` a `135 FPS` senza pacing, distruggere subito `glcontextegl0` dentro `del pipe` ha causato `[drm:lima_sched_timedout_job] pp0/pp1 bus stop timeout` su Mali-400 (`task-2618`, `gst_gl_context_finalize` subito dopo `loop exited`). **Da verificare col monitor HDMI collegato (`glimagesink sync=true` ~25 FPS)** dopo un reboot per resettare la GPU `lima`; valutare anche l'aggiornamento della guardia `CmaFree` per ridurre i teardown `Playing (clean)` e un piccolo drain pre-`del pipe`.

**Prossimi step possibili:**
- Aggiornare la guardia `CmaFree < 8192 kB` in `vj_gst_renderer.py` (riga ~1960) per verificare `dmabuf`/`MemAvailable` al posto di `CmaFree` (ora ogni switch va in `Playing (clean)` quando la page cache riempie la CMA libera)
- Se il traceback di `_hard_watchdog()` dovesse catturare un nuovo stallo su `v4l2slh264dec`, valutare seek non-flushing o ri-codifica GOP corto (`-g 30`–`60`) per clip lunghe come `stash64[11].mp4` (attualmente GOP `8.34 s` / 250 frame)
- Ulteriore verifica live `BeatAgent` su brani vari e a volume alto club (con attenuazione mic / `Gain` negativo in dB)
- Eventuale conversione in pulsanti dei 5 vecchi menu a tendina (`audio_source`, `fitmode`, `ebact`, `mapsrc`, `libsort`)
- Eventuali controlli FPS/qualità per `phoneSnap` (camera telefono via Wi-Fi)
- Eventuali controlli live di sicurezza nella UI beat (`÷2` / `×2`, `TAP tempo`, phase nudge `←/→`)
- Test live router-off del captive portal `mx9-wifi-fallback.py` (popup WLED-style, scelta **Rimani sull'hotspot**, auto-reconnect `180s`)
- Test "Video intero" EOS con clip corta
- Test telefono HTTPS `:8443` reale
- Boot IP splash `~/ip_splash.py`
- Popolare card "Impostazioni generali" con altri controlli rete/avvio/logging/manutenzione
- Valutare le ottimizzazioni cache/I/O annotate in sezione 9 (`vm.swappiness=10–20`, pre-warm page cache, `read_ahead_kb=1024–2048`, verifica `rotational` di `/dev/sda`)

---

## Update 2026-12-20 — Armbian reinstall + desktop Fluxbox con widget, Falkon, RustDesk

**Box:** Armbian community 26.11.0-trunk.137 Trixie (kernel 6.18.64-current-rockchip), IP **`192.168.10.105`** (`rk322x-box.local`, wlan0 `34:c3:d2:0c:18:08`). Reinstallato da zero dopo una sessione in cui la box risultava irraggiungibile (poi emerso: i3 installato per errore, sshd/network non attivi).

### Installato/configurato
- **Desktop**: `xserver-xorg xserver-xorg-core xserver-xorg-video-fbdev xinit x11-xserver-utils x11-utils dbus-x11 lightdm lightdm-gtk-greeter fonts-dejavu-core fonts-liberation` + `fluxbox` (1.3.7). **i3 non è installato** (verificato `dpkg -l`).
- **Autologin LightDM → Fluxbox** per `nicola`: `/etc/lightdm/lightdm.conf.d/10-autologin.conf` (`autologin-user=nicola`, `user-session=fluxbox`), utente aggiunto al gruppo `autologin`, `XSession=fluxbox` in `/var/lib/AccountsService/users/nicola`, `~/.dmrc` `Session=fluxbox`.
- **Fluxbox toolbar con systray** in basso (`~/.fluxbox/init`: `toolbar.visible=true`, `toolbar.height=30`, `placement=BottomCenter`, `widthPercent=100`, `tools=... iconbar, systemtray, ... clock`).
- **Widget in `~/.fluxbox/startup`**: `volumeicon` (ALSA; pacchetto `volumeicon-alsa`), `nm-applet` (Wi-Fi/NetworkManager), `pcmanfm --desktop` (icone desktop + file manager), poi `exec fluxbox`; `xset -dpms`/`xset s off`/`xsetroot -solid black`.
- **Rete → NetworkManager**: netplan `/etc/netplan/30-wifis-dhcp.yaml` e `10-dhcp-all-interfaces.yaml` passati a `renderer: NetworkManager` (backup dei file originali in `/root/*.bak-preNM`); `systemd-networkd` e `wpa_supplicant.service` disabilitati; profilo persistente in `/etc/NetworkManager/system-connections/netplan-wlan0-Ghostbusters.nmconnection`; SSID `Ghostbusters` connesso su `wlan0`. Nota: il kernel espone anche `wlan1` (phy secondaria, `36:c3:d2:0c:1a:08`, txpower -100 dBm) — inutilizzata da NM.
- **Falkon 25.04.1** installato al posto di Chromium (Chromium 156 installato e poi rimosso con purge + autoremove). Verificato avvio con `falkon --version` (`falkon 25.04.1`) e finestra `about:blank` sotto `:0` (`Failed to create Vulkan instance` = fallback software, innocuo).
- **RustDesk 1.5.5** (`rustdesk-1.5.5-armv7-sciter.deb` da GitHub, `pkgs.rustdesk.com` irraggiungibile): servizio `rustdesk.service` **enabled/active**, **ID `1511806529`**, password permanente impostata via `rustdesk --password` (non registrata qui).
- Disco: `4.6G` liberi su `7.1G`; RAM 970 MB.

### Verifica reboot (2026-12-20 05:53)
Dopo `reboot`: SSH su `.105` OK in ~1 min; `lightdm`, `NetworkManager`, `rustdesk` tutti `active`; `Xorg :0` + `fluxbox` + `startfluxbox` + `volumeicon` + `nm-applet` + `pcmanfm --desktop` attivi come `nicola`; `xdpyinfo` 1680x1050; `nmcli`: `wlan0 connected netplan-wlan0-Ghostbusters`, IP `192.168.10.105/24`; `rustdesk --get-id` → `1511806529`, password permanente persistita in `/root/.config/rustdesk/RustDesk.toml` e `/home/nicola/.config/rustdesk/RustDesk.toml`.

- **Messaggio `fbsetbg` all'avvio soppresso** (2026-12-20): causa = style Fluxbox con sfondo `flat` → `fbsetbg` senza wallpaper setter apriva un `xmessage`; aggiunto `background: unset` a `/home/nicola/.fluxbox/overlay` (con `session.styleOverlay: ~/.fluxbox/overlay` in `init`). Verificato dopo `systemctl restart lightdm`: nessun processo `xmessage`/`fbsetbg` residuo, sessione pulita.

- **Start menu pulito + niente workspaces** (2026-12-20): `~/.fluxbox/menu` riscritto a mano (backup `menu.bak-debian`) con voce `MX9 Desktop`: Falkon, File Manager, Terminal, Multimedia (Volume Control), Network (Wi-Fi/Network Settings, Network Applet), System (RustDesk, System Monitor, Reload/Restart Fluxbox, Logout). Rimossi i workspaces da tutti i punti: toolbar tools `iconbar, systemtray, prevWindow, nextWindow, clock` (niente workspacename/prev/nextWorkspace), 1 solo workspace, rimosse da `keys` le bindings `WorkspaceMenu/NextWorkspace/PrevWorkspace/SendTo*Workspace/TakeTo*Workspace/Workspace N` (backup `keys.bak-noworkspaces`, restano solo argomenti innocui `workspace=[current]` su NextWindow) e rimossa voce `[sendto]` da `windowmenu` (backup `.bak-noworkspaces`); menu di sistema Debian non più incluso. Il menu si apre col **tasto destro sul desktop**; non c'è un pulsante "Start" sulla barra (Fluxbox non lo prevede).

- **Barra stile Windows 11 minimale: tint2 + jgmenu (2026-12-20)** — `lxpanel` rimosso (aveva portato via anche `pcmanfm`, reinstallato). Installati `tint2 17.0.1`, `jgmenu 4.5.0`, `papirus-icon-theme`, `arc-theme` (leggeri a runtime: tint2 ~16 MB RSS).
  - `~/.config/tint2/tint2rc`: dock scuro arrotondato centrato in basso (`panel_size = 44% 48`, `rounded 20`, `#1e1f24 97`, `panel_items = LTSC`), solo icone: Start (jgmenu), Falkon, pcmanfm, xterm; taskbar `task_text=0` icone 44px; tray; orologio `%H:%M` + data. `disable_transparency=1` (niente compositor).
  - `~/.config/jgmenu/jgmenurc`: menu Start scuro (`#1e1f24 98`), radius 14, item radius 8, selezione blu `#3b82f6`, icone Papirus-Dark, `stay_alive=1`, `tint2_look=1`, ancorato in basso a sinistra (`menu_margin_x=14`, `menu_margin_y=10`); voci generate automaticamente dai .desktop (Accessories, Internet, Settings, System).
  - Pulsante Start: `~/.local/share/applications/start.desktop` (`Exec=jgmenu_run`, `Icon=start-here-debian`).
  - GTK: `~/.config/gtk-3.0/settings.ini` + `~/.gtkrc-2.0` → Arc-Dark + Papirus-Dark.
  - `~/.fluxbox/startup`: `tint2 &` → `sleep 1` → `pcmanfm --desktop &` → `(sleep 2; volumeicon & nm-applet &) &` → `exec fluxbox`; toolbar Fluxbox nascosta (`toolbar.visible=false`) e **senza systemtray** (`toolbar.tools: iconbar, prevWindow, nextWindow, clock`) così gli applet si agganciano alla tray di tint2.
  - Verifica con screenshot: dock con icone Start/Falkon/pcmanfm/xterm + tray **Wi-Fi (nm-applet, segnale + menu reti)** + **volume** + orologio; click Start apre jgmenu scuro con le categorie; click icona Wi-Fi apre il menu NetworkManager (Ghostbusters connesso).
  - `wlan1` (phy secondaria inutilizzata) nascosta da NM: `nmcli device set wlan1 managed no` + `/etc/NetworkManager/conf.d/99-unmanaged-wlan1.conf` (`unmanaged-devices=interface-name:wlan1`), persistente.

- **btop illeggibile in xterm → LXTerminal + config btop (2026-12-20)**: causa = xterm usava il font bitmap fisso `fixed` (niente braille/box-drawing, glifi strani e refresh sporco nel menu opzioni). Installato `lxterminal 0.4.1` (~29 MB RSS, unico terminale nuovo; `xterm` resta come fallback) e impostato come terminale di sistema (`update-alternatives --set x-terminal-emulator /usr/bin/lxterminal`).
  - `~/.config/lxterminal/lxterminal.conf`: `DejaVu Sans Mono 11`, sfondo `rgb(30,31,36)` = `#1e1f24` come il dock, testo `rgb(242,242,247)`, palette custom stile One Dark, `hidemenubar=true`, `hidescrollbar=true`, geometria 110x32, `boldbright=true`.
  - `~/.config/btop/btop.conf`: `theme_background=False` (usa lo sfondo del terminale, si fonde col dock), `truecolor=True`, `rounded_corners=True`, `graph_symbol=braille`, `update_ms=1500`, `proc_sorting=cpu lazy`, `proc_cpu_graphs=True`, `proc_filter_kernel=True`, `swap_disk=False`, `show_battery=False`, `shown_boxes=cpu mem net proc`. Verificato con screenshot: grafici braille nitidi, riquadri arrotondati, sfondo scuro coerente.
  - Launcher: `~/.local/share/applications/btop.desktop` (`lxterminal -e btop`, icona utilities-system-monitor) e `lxterminal.desktop`; in `tint2rc` sostituito `debian-xterm.desktop` con `lxterminal.desktop` + aggiunto `btop.desktop` nel dock (ora Start, Falkon, File, Terminale, btop). Menu Fluxbox: Terminal → `lxterminal`, System Monitor → `lxterminal -e btop`.

- **Fix btop dischi + icona RustDesk nel dock (2026-12-20)**: il riquadro `disks` era vuoto perché `disks_filter = "auto"` non è valido per btop 1.3.2 → ora `disks_filter = ""` e `swap_disk = True`, lxterminal a 120 colonne; btop mostra root 7.0G (usato/libero in %), swap e tmp. Aggiunto `rustdesk.desktop` come sesto launcher in `tint2rc` (`panel_size = 48% 48`): Start, Falkon, File, Terminale, btop, RustDesk; icona anche nella tray.
- **Pulizia sistema + ripristino RustDesk (2026-12-20)**: da 2.8G a 2.3G usati su 7.1G (4.8G liberi, prima 4.2G), pacchetti 666 → 620 dopo i ripristini, RAM a riposo ~237-266MB/970. `apt-get clean` (~404MB di .deb), 78 dipendenze orfane autoremove, rimossi xterm, rsyslog, cron, apt-utils, btrfs-progs, mtd-utils, pahole, debsums, figlet, toilet, gnome-themes-extra, gtk2-engines-murrine/pixbuf, gstreamer1.0-pipewire; `/usr/share/locale` 134MB → 4MB (tenute en/it/C); puliti cache shader/falkon, backup `.fluxbox/*.bak-*` e `/root/*.bak-preNM`, test in `/tmp`; `apt-daily.timer`/`apt-daily-upgrade.timer` e relativi service disabilitati+mascherati (fallivano per `systemd-networkd-wait-online`, networkd non usato), `systemctl --failed` vuoto; `armbian-config` non reinstallato (tool TUI opzionale).
  - Nota: il purge di `cron`/`gnome-themes-extra`/`gstreamer1.0-pipewire` ha rimosso a cascata anche `rustdesk`, `arc-theme` e `armbian-config`. **Ripristinati** `arc-theme` e `rustdesk 1.5.5` (`.deb` GitHub `rustdesk-1.5.5-armv7-sciter.deb`, scaricato in `/root` e poi cancellato); il deb dipende da `gstreamer1.0-pipewire` (reinstallato con le sue dipendenze). `rustdesk.service` enabled/active, ID `1511806529` invariato, `--server`/`--tray`/GUI riavviati, rendezvous `rs-ny.rustdesk.com:21116` OK (~43ms, NAT simmetrico → funziona via relay), stato UI "Ready"; configurazione/password in `~/.config/rustdesk` intatte. Verificato con screenshot: btop con dischi, dock con icona RustDesk, tray RustDesk e btop 7.7M/riavvio sessione ok.

- **Finestre minimizzate non riapribili (2026-12-20)**: causa = la taskbar di tint2 si azzerava quando lo schermo è passato da 1680x1050 a 1024x768 (hotplug HDMI): con `panel_size = 48%` (491px a 1024) dopo 6 launcher + tray + orologio restavano ~45px, quindi tint2 non disegnava più i pulsanti delle finestre; le finestre iconificate finivano nell'iconbar di Fluxbox (toolbar nascosta). Fix: dock a dimensione fissa **`panel_size = 800 48`** (in px): a 1024 sta a x=112..912, a 1680 centrato come prima. Ripristinate tutte le finestre `Iconic` con `wmctrl -i -a`; verificato che cliccando l'icona del task in tint2 (`mouse_left = toggle_iconify`) la finestra minimizzata torna `Normal`. Installato `wmctrl` (pacchetto minuscolo). Nota: `xrandr`/`xdpyinfo` riportano HDMI-1 1024x768 dopo l'hotplug, ma il monitor supporta 1680x1050 (nessuna forzatura aggiunta allo startup).

- **Xorg al 30-35% in idle: colpa di btop che ridisegnava sempre (2026-12-20)**: misurato con delta `/proc/<pid>/stat` (12s), non con `ps %CPU` (che è la media da avvio): btop visibile → **Xorg 33.5% + lxterminal 9.1%**; btop chiuso → **Xorg 0.0%**. Inizialmente attribuito a Xorg su fbdev; verifica successiva (vedi sotto) ha mostrato che Xorg usa già modesetting+glamor su Mali-400, ma il ridisegno di btop resta comunque a carico CPU (Xorg 21% + lxterminal 6.5% anche con accelerazione attiva). Fix in `~/.config/btop/btop.conf`: `background_update = False` (btop si ferma quando la finestra non è a fuoco/minimizzata) e `update_ms = 2000` (prima 1500). Verifica: btop visibile Xorg 24.6% (lxterminal 7.6%), **btop minimizzato Xorg 0.4%**, chiuso 0.0%. btop lasciato chiuso; si riapre dal dock.
  - Diagnosi separata: il ricevitore **Logitech USB `046d:c51b` su bus 6-1** si disconnette/riconnette in loop (device number 69→89 in pochi minuti, 1101 aggiunte libinput in `Xorg.0.log`, picchi `udev-worker`): problema hardware/porta USB, non software (`power/control=on` già attivo). Da provare: altra porta USB (meglio con hub alimentato), ricentrare il ricevitore/estensione, o sostituire il ricevitore; non ho aggiunto workaround che lascerebbe il mouse morto alle riconnessioni.

- **Mali-400 / lima: accelerazione già attiva e funzionante (verificato 2026-12-20 ~09:55)**:
  - `/dev/dri`: `card0` = `rockchip-drm` (display-subsystem), `card1` + `renderD128` = `lima`, device-tree `/gpu@20000000` `compatible = rockchip,rk3228-mali / arm,mali-400`. Moduli caricati: `lima` (in uso da 4), `gpu_sched`, `rockchip_rga`, `rockchip_vdec`, `hantro_vpu`. Nessun modulo `mali` (proprietario) presente né necessario.
  - Config X esistente `/etc/X11/xorg.conf.d/40-serverflags.conf` (di default Armbian, non creata da noi): `ServerFlags AutoAddGPU off` + `OutputClass "Lima"` → `Driver "modesetting"`, `MatchDriver "rockchip"`, `Option "AccelMethod" "glamor"`, `Option "PrimaryGPU" "true"`. `Xorg.0.log` corrente: `modesetting_drv.so` caricato, `glamor X acceleration enabled on Mali400`, `glamor initialized`, `[DRI2] DRI driver: rockchip`, GLX DRI2 provider attivo, `fbdev` scaricato. Quindi **Xorg non è su fbdev**, la diagnosi precedente era basata su un log vecchio/parziale.
  - Stack Mesa presente: `libgl1-mesa-dri 25.0.7`, `libegl-mesa0`, `libglx-mesa0`, `mesa-libgallium`, `lima_dri.so` e `rockchip_dri.so` in `/usr/lib/arm-linux-gnueabihf/dri/`. Installato `mesa-utils` (piccolo, fornisce `glxinfo`/`eglinfo`/`es2_info`/`glxgears`) per i test; `glmark2`/`glmark2-es2` non sono nei repo armhf configurati.
  - Test: `glxinfo -B` → `OpenGL renderer: Mali400`, `Accelerated: yes`, `direct rendering: Yes`, GL 2.1 / GLES 2.0 (GLSL ES 1.0), Mesa 25.0.7; `eglinfo` GBM e X11 → EGL 1.5, renderer Mali400 (Wayland non disponibile, normale su X11); `xrandr --listproviders` 1 provider `modesetting`.
  - Limiti: Mali-400 è solo GLES 1.1/2.0 (no OpenGL 3+/Vulkan), 2D Xorg via glamor funziona ma non è più veloce del software per ridisegni intensivi di testo: btop aperto a 1680x1050 → Xorg 21% + lxterminal 6.5% (simile ai 24–33% di prima). Xorg a riposo 0%. L'accelerazione serve soprattutto a Falkon/web e alle app EGL/GStreamer (`glimagesink` ecc.), non a rendere leggero btop.
  - Schermo: dopo l'hotplug è tornato a **1680x1050** su HDMI-1 (era 1024x768); il dock da 800 px resta corretto in entrambe le risoluzioni.
  - **Spazio disco**: `/home/nicola/.hermes/` (744 MB, clone `hermes-agent` v1.0.7 di oggi 06:34–07:40 UTC: `.git` 357 MB, `tests` 112 MB, `apps` 129 MB) **rimosso su richiesta** (`rm -rf ~/.hermes`; nessun processo, nessun autostart/systemd/cron, nessun'altra traccia). Root da 3.0G → **2.3G usati / 4.7G liberi** (33%), `/home/nicola` 27 MB; i ~+100–200 MB rispetto ai 2.1G iniziali sono il reinstall di RustDesk + dipendenze GStreamer e `mesa-utils`.

**Note/pendenze**: il reinstall ha azzerato quanto descritto nelle sezioni precedenti (VJ server, GStreamer, config `cma=192M` ecc. non più presenti). Il file `/boot/armbianEnv.txt` attuale non contiene `cma=192M` (cmdline: `coherent_pool=2M` senza `cma=`). Da ripristinare separatamente solo se serve il VJ.
