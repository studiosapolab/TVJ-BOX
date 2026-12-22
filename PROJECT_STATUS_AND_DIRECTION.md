# MX9 4K (RK3229) — Status & Direzione del Progetto

**Ultimo aggiornamento:** 16/12/2026  
**Hardware:** MX9 4K TV box, Rockchip RK3229 (Cortex-A7 ×4), DDR3, NAND TSOP-48 8 GB (solo bootloader), USB sda (14,4 GB) come `/`  
**Host PC:** Windows 11, cartella progetto `D:\projects\MX9 4K (RK3229)`  
**Box IP:** `192.168.10.109` (SSH root, password `<REDACTED>` — stored locally)  
**Nota:** questa conversazione è un **fork** di un'altra sessione. File, repo e servizi esterni sono condivisi; prima di toccare lavori in corso dell'originale, verificarne lo stato.

---

## 1. Stato attuale della box (Armbian 6.18 mainline da SD)

La box è avviata da **SD card con Armbian current 6.18.64-current-rockchip** (kernel 6.18, Debian Trixie, armv7l). La NAND contiene solo il bootloader (Jump Start / Multitool opzione 6); senza SD inserita la box non parte.

### Cosa funziona (verificato)

| Componente | Stato | Note |
|------------|-------|------|
| Boot da SD (Armbian 6.18) | ✅ | Jump Start su NAND, SD richiesta |
| Kernel 6.18.64 rockchip | ✅ | `lima`, `gpu_sched`, `rockchip_vdec`, `v4l2_h264`, `v4l2_vp9`, `v4l2_mem2mem`, `rockchip_rga`, `hantro_vpu` caricati |
| GPU Lima Mali-450 | ✅ | Driver `lima` e `gpu_sched` in kernel; Mesa con driver lima disponibile |
| Decoder V4L2 stateless (rkvdec) | ✅ | `/dev/video1` (video-dec1), `/dev/video3` (video-dec3); `/dev/rkvdec` **non esiste** su mainline |
| Nodi media | ✅ | `/dev/media0`, `/dev/media1` |
| SSH | ✅ | root / `<REDACTED>` su 192.168.10.109 |
| Desktop (Xorg + Fluxbox + LightDM) | ✅ | Autologin `nicola` → Fluxbox su :0 |
| LightDM | ✅ | Attivo, `/etc/lightdm/lightdm.conf.d/10-autologin.conf` |
| Python3, numpy, opencv, pygame, ffmpeg, v4l-utils | ✅ | Installati via apt (Phase 1) |

### Cosa non funziona / è bloccato

| Elemento | Stato | Motivo |
|----------|-------|--------|
| RustDesk | ❌ | Download da GitHub bloccato, `pkg.rustdesk.com` DNS irrisolvibile |
| Zero-copy con pygame | ❌ | pygame/SDL2 non importa DMABUF/EGL external image; serve codice C/EGL/DRM custom |
| NAND come storage | ❌ | `mmc2 init` failed su mainline 6.18; NAND non accessibile come blocco |
| /dev/rkvdec | ❌ | Non esiste su mainline; si usa V4L2 stateless (`/dev/video1`, `/dev/video3`) |

---

## 2. Cosa è stato completato (fasi 1-2)

- **Phase 1:** Xorg, Fluxbox, LightDM, python3, numpy, opencv, pygame, ffmpeg, v4l-utils installati via apt.
- **Phase 2:** LightDM autologin `nicola` → Fluxbox configurato in `/etc/lightdm/lightdm.conf.d/10-autologin.conf`; LightDM attivo.

---

## 3. In corso / prossimo déploiement (VJ Server + Lima Mali)

### Obiettivo
Distribuire il VJ Server (`vj_server.py`, `start_vj.sh`) da `C:\Users\Nicola\AppData\Local\Temp\opencode\` a `/home/nicola/vj/` sulla box, configurarlo per il rendering GPU via **Lima Mali (OpenGL ES 2.0)**, creare impostazioni, certificato self-signed HTTPS e servizio systemd per l'autostart.

### File da creare/modificare sulla box

| Percorso | Contenuto |
|----------|-----------|
| `/home/nicola/vj/vj_server.py` | Sorgente VJ (da trasferire + patch Lima) |
| `/home/nicola/vj/start_vj.sh` | Launcher (da trasferire) |
| `/home/nicola/vj/vj_settings.json` | Impostazioni VJ |
| `/home/nicola/vj/cert.pem` | Certificato self-signed (CN/SAN = IP box) |
| `/home/nicola/vj/key.pem` | Chiave privata |
| `/etc/systemd/system/vj.service` | Servizio systemd (User=nicola, taskset 0-2, Restart=on-failure, attesa X :0) |

### Patch mirate per Lima Mali su `vj_server.py` (da applicare dopo il deploy)

1. **`SDL_VIDEODRIVER`** → `x11` (o `kmsdrm`) invece di fbdev puro.
2. **`pygame.OPENGL | pygame.DOUBLEBUF`** → attiva rendering GPU via Lima.
3. **Variabili d'ambiente Mesa:** `MESA_LOADER_DRIVER_OVERRIDE=lima`, disabilitare fallback software (llvmpipe).
4. Importanti: queste sono variabili d'ambiente, non modifiche strutturali al codice pygame (zero-copy con pygame non è praticabile — vedere sezione 4).

---

## 4. Direzione tecnica: rendering video e zero-copy

Questa è la decisione architetturale più importante del progetto.

### Il problema
```
rkvdec (DMABUF, memoria GPU)  →  pygame/SDL2 legge frame in RAM CPU  →  texture OpenGL
                                ↑ copia CPU→GPU (NON zero-copy)
```

pygame non espone l'API per importare direttamente DMABUF/EGL external image. Zero-copy con pygame richiederebbe codice C/EGL/DRM su misura — non è un toggle attivabile.

### Le tre opzioni

| Opzione | Video | UI/Controllo | Effetti | Zero-copy | Prestazioni (stima) |
|---------|-------|--------------|---------|-----------|---------------------|
| **A: GStreamer + kmssink** (consigliata) | `v4l2slh264dec` + `kmssink driver-name=rockchip` | Python web UI :8080 + Telegram | Limitat (kmssink non fa overlay pygame facilmente) | ✅ Sì | 1080p60 a ~2-3% CPU su Cortex-A7 |
| **B: Pygame + Lima via X11/OpenGL ES** | Decode software o V4L2 → RAM | Pygame + web UI + Telegram | Completi (overlay pygame) | ❌ No (copia CPU→GPU) | Meglio di software puro, ma non zero-copy |
| **C: Pygame software (legacy 4.4)** | Software | Pygame | Completi | ❌ No | ~3-11 fps |

### Raccomandazione
**Adottare l'Opzione A come pipeline video principale** per lo streaming/riproduzione hardware-accelerata e zero-copy su HDMI, tenendo l'Opzione B (pygame+Lima) per l'interfaccia utente e gli effetti sovrapposti, oppure eseguirle come processi separati che si scambiano comandi (file di coda o socket).

Se l'utente sceglie l'Opzione A, da configurare:
1. GStreamer con `v4l2slh264dec` + `kmssink driver-name=rockchip sync=false`
2. Player separato controllabile via comando/coda
3. Web UI e Telegram che inviano comandi al player

---

## 5. Roadmap / Next Move (in ordine di priorità)

1. **Deploy VJ su box:** scp di `vj_server.py` e `start_vj.sh` in `/home/nicola/vj/`.
2. **Creare file di supporto:** `vj_settings.json`, `cert.pem`, `key.pem` (self-signed, CN/SAN = 192.168.10.109).
3. **Patch `vj_server.py` per Lima Mali:** `SDL_VIDEODRIVER=x11`, `pygame.OPENGL`, `MESA_LOADER_DRIVER_OVERRIDE=lima`.
4. **Creare e abilitare `vj.service`:** autostart, attesa X :0 e boot splash.
5. **Testare VJ su display :0 via HDMI.**
6. **Installare RustDesk** (metodo alternativo o retry download).
7. **Verificare web UI :8080 e HTTPS :8443** (phone camera feed senza app, self-signed cert).
8. **Decisione zero-copy:** scegliere tra Opzione A (GStreamer+kmssink) e Opzione B (pygame+Lima); se A, configurare pipeline GStreamer separata.

---

## 6. Riferimenti e percorsi chiave

### Sulla box (Armbian 6.18, IP 192.168.10.109)
- `/home/nicola/vj/` — target directory VJ (vuota, da popolare)
- `/etc/lightdm/lightdm.conf.d/10-autologin.conf` — LightDM autologin
- `/etc/systemd/system/vj.service` — systemd VJ (da creare)
- `/home/nicola/ip_splash.py` — boot splash (da legacy 4.4)
- `/dev/video1`, `/dev/video3` — decoder V4L2 stateless (rkvdec)
- `/dev/media0`, `/dev/media1` — nodi media

### Sul PC host (Windows 11)
- `C:\Users\Nicola\AppData\Local\Temp\opencode\vj_server.py` — sorgente VJ
- `C:\Users\Nicola\AppData\Local\Temp\opencode\start_vj.sh` — launcher VJ
- `C:\Users\Nicola\AppData\Local\Temp\opencode\askpass.cmd` — temp SSH password (da cancellare dopo sessione)
- `<local-password-file>` — password SSH root (non committare)

### Documenti di progetto (questa cartella)
- `README.md` — kit di installazione Linux (immagini, flashing, recovery)
- `STATUS.md` — stato storico (legacy 4.4 su NAND, ora superato da Armbian 6.18 da SD)
- `PROJECT_STATUS_AND_DIRECTION.md` — questo documento

---

## 7. Vincoli e assunti

- Box è **armhf/armv7l 32-bit**, Debian Trixie: solo build armhf/Trixie-compatibili.
- Programmi pushati via SSH: scp da host PC, download da URL, o `apt install`.
- HDMI AV jack è **OUTPUT only** (composite); microfono/camera via USB (EyeToy/UVC).
- Phone camera feed deve funzionare su Android e iOS senza app → certificato self-signed sulla box.
- NAND **non accessibile come storage** su Armbian 6.18 mainline.
- Dopo Jump Start, la box **non parte senza SD** con Armbian 6.18 inserita.
