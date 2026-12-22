# MX9 4K (RK3229) — Linux Installation Kit

This folder contains everything needed to replace Android on your MX9 4K (RK3229) TV box with Linux.

## Contents

| File | Size | Description |
|------|------|-------------|
| `multitool.img.xz` | 63 MB | **Bootable rescue/flasher** — write to microSD first. Backs up stock firmware, flashes Linux to internal eMMC/NAND. |
| `Armbian_rk322x_trixie_minimal.img.xz` | 314 MB | **Armbian (Debian Trixie 13, kernel 6.18)** — headless/minimal, mainline kernel. **eMMC/eMCP only.** |
| `Armbian_rk322x_resolute_xfce.img.xz` | 641 MB | **Armbian (Ubuntu Resolute 24.04, kernel 6.18)** — XFCE desktop, mainline kernel. **eMMC/eMCP only.** |
| `Armbian_legacy_buster_minimal_4.4.194.img.xz` | 278 MB | **Armbian Legacy (Debian Buster, kernel 4.4.194)** — headless/minimal, **NAND compatible** via steP-nand. |
| `Armbian_legacy_buster_xfce_4.4.194.img.xz` | 583 MB | **Armbian Legacy (Debian Buster, kernel 4.4.194)** — XFCE desktop, **NAND compatible** via steP-nand. |
| `LibreELEC_rk322x.img.gz` | 177 MB | **LibreELEC 12 (Kodi Omega)** — media-center appliance, boots from SD only. |

> **Source:** Armbian community nightly 26.11.0-trunk.137 (2026-11-20) for mainline; legacy images from Armbian archive (2021-05/2021-08), Multitool from Harleythetech rebuild, LibreELEC nightly 2026-03-11.

---

## ⚠ Before You Start

1. **Identify your flash type** — open the box and check the chip on the PCB:
   - **eMMC / eMCP** → mainline kernel works; can install to internal storage using "Burn image to flash".
   - **NAND** (your case: TSOP-48, 8 GB MLC) → mainline kernel **cannot** access NAND. You **must** use **legacy kernel 4.4** images + Multitool's **"Burn Armbian image via steP-nand"** option.
2. **Backup first** — Multitool can backup your stock Android firmware (option "Backup flash"). Do this before overwriting anything.
3. **Power** — use a good 5V/2A+ supply. Undervoltage causes random reboots.
4. **HDMI quirks** — some RK3229 boards (R329Q V2.0, R29, H20 variants) need the `led-conf7` overlay enabled via `rk322x-config` after first boot, otherwise HDMI stays black.

---

## Your Path: Raw NAND (TSOP-48, 8 GB) — Legacy 4.4 + steP-nand

### 1. Prepare microSD (≥ 8 GB, Class 10 / A1)

**Windows:** Use **BalenaEtcher** → Flash `multitool.img.xz` directly (Etcher handles .xz).

**Linux/macOS:**
```bash
xzcat multitool.img.xz | sudo dd of=/dev/sdX bs=4M status=progress conv=fsync
# replace /dev/sdX with your SD card device
```

### 2. First boot — Multitool expands its partition
- Insert SD, power on box.
- Wait for blue LED to blink, Multitool menu appears (HDMI or SSH `root@multitool` / no password).
- **Optional but recommended:** Choose "Backup flash" → saves stock firmware to SD's `backup/` folder.
- Choose "Shutdown", remove power, remove SD.

### 3. Copy legacy Armbian image to SD
- Insert SD into PC.
- Open the **MULTITOOL** partition (FAT32, ~200 MB visible on Windows).
- Copy **`Armbian_legacy_buster_minimal_4.4.194.img.xz`** (or the XFCE one) into the `images/` folder on that partition.
- Eject SD safely.

### 4. Flash Armbian to NAND via steP-nand
- Insert SD, power on box.
- Multitool menu → **"Burn Armbian image via steP-nand"**
- Destination: `rknand0` (your raw NAND)
- Select the legacy Armbian image you copied.
- Wait for completion (several minutes — writes rootfs at offset 0x8000, installs legacy u-boot + trustos, creates GPT partition).
- Choose "Shutdown", remove power, **remove SD card**.

### 5. First Armbian boot (from NAND)
- Power on (no SD).
- First boot resizes filesystem → takes 2–5 minutes on NAND.
- Login prompt: create root password + regular user.
- Run `sudo rk322x-config` and select:
  - Board: `rk3229` (or `rk3228a` if your SoC is actually RK3228A)
  - RAM: DDR3 (default)
  - WiFi: try `sv6051p` or `sv6256p` or `esp8089` — check your board label
  - LED: `R329Q` if your PCB says "R329Q V2.0" (enables HDMI on many MX9)
- Reboot → HDMI should work.
- Run `sudo armbian-config` → timezone, locales, networking, etc.

> **Note:** Legacy kernel 4.4 is deprecated/unmaintained. No security updates. Docker images limited to `arm/v7` (32-bit). Consider running mainline Armbian from SD card instead if you need modern userspace.

---

## Recommended for TVJ-BOX: Boot Mainline Armbian from USB (Mali GPU / Lima)

The legacy 4.4 kernel (used for raw NAND installs) only exposes `fbdev` — it does **not** include the mainline **Lima** (Mali-400/450) GPU driver or stateless **V4L2 `rkvdec`** video decoding.

Because mainline Linux (kernel 6.18) currently has **no raw NAND driver** (`mmc2 init` fails), raw-NAND RK3229 boxes like the MX9 4K must boot mainline Armbian from **USB (or SD)** to get hardware-accelerated Mali GPU rendering and zero-copy H.264 decoding.

### 1. Prepare Multitool on a USB drive (or microSD)
If your box's stock bootloader ignores SD cards (common on MX9 4K), flash `multitool.img.xz` to a **USB flash drive** instead:
- **Windows:** BalenaEtcher → flash `multitool.img.xz` directly (handles `.xz`).
- **Linux/macOS:**
  ```bash
  xzcat multitool.img.xz | sudo dd of=/dev/sdX bs=4M status=progress conv=fsync
  ```
- Insert the drive, power on the box, and wait for the Multitool menu.
- **Recommended:** Run **"Backup flash"** first to save the stock Android firmware.

### 2. Install Jump Start bootloader (raw NAND boxes)
In the Multitool menu, select **"Jump Start"** (option 6).
- This installs a minimal mainline bootloader onto the internal TSOP-48 NAND so the box can boot mainline Armbian from **USB or SD**.
- Shut down, unplug power, and remove the Multitool drive.

> **Note:** After Jump Start, the internal NAND only holds the bootloader — the box will not boot without a mainline Armbian USB/SD drive attached.

### 3. Flash Mainline Armbian to USB
Flash `Armbian_rk322x_trixie_minimal.img.xz` (Debian Trixie 13, kernel 6.18) — or the XFCE image — directly to your target USB flash drive (≥ 8 GB recommended, skip Multitool):
- **Windows:** BalenaEtcher → flash `.img.xz` directly.
- **Linux/macOS:**
  ```bash
  xzcat Armbian_rk322x_trixie_minimal.img.xz | sudo dd of=/dev/sdX bs=4M status=progress conv=fsync
  ```

### 4. First boot & verify Mali GPU (Lima) + V4L2 decoder
- Plug the Armbian USB drive into the box and power on. First boot resizes the root filesystem (wait 2–5 minutes).
- Log in (HDMI or SSH) and create your root password and regular user.
- Run `sudo rk322x-config` if needed (board: `rk3229` / `rk3228a`, LED: `R329Q` or `led-conf7` if HDMI stays blank).
- Verify kernel drivers and device nodes:
  ```bash
  uname -r                                  # expect 6.x-current-rockchip
  lsmod | grep -E 'lima|rockchip_vdec'      # Mali GPU + stateless V4L2 decoder
  ls -l /dev/dri/renderD* /dev/video*       # expect renderD128 + video-dec nodes
  ```

### 5. Install Xorg, Desktop & GStreamer GL Stack
For minimal/headless images, install Xorg, a lightweight window manager, and GStreamer with GLES2/EGL plugins:
```bash
sudo apt update
sudo apt install -y xorg xinit dbus-x11 x11-utils fluxbox lightdm \
  gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
  gstreamer1.0-plugins-bad gstreamer1.0-gl python3-gi
```

Configure Xorg to use Lima (`modesetting` + `glamor`) in `/etc/X11/xorg.conf.d/10-lima.conf` (and verify with `glxinfo | grep -i mali` inside an X session).

### 6. Increase CMA & Force EGL/GLES2 (Zero-Copy DMA-BUF)
- **Reserve 128 MiB CMA** (the default 16 MiB pool quickly exhausts during Mali + `rkvdec` DMA-BUF playback). Edit `/boot/armbianEnv.txt`:
  ```text
  extraargs=coherent_pool=2M consoleblank=0 cma=128M
  ```
  Reboot and verify with `grep Cma /proc/meminfo`.
- **Use EGL/GLES2 under X11:** GStreamer defaults to GLX on X11, which cannot import DMA-BUFs. TVJ-BOX sets these automatically, or export them manually when testing:
  ```bash
  export GST_GL_PLATFORM=egl GST_GL_API=gles2 GST_GL_WINDOW=x11
  export DISPLAY=:0
  ```
- **Test hardware decode → Mali GL path:**
  ```bash
  gst-launch-1.0 filesrc location=test.mp4 ! qtdemux name=d d.video_0 ! queue \
    ! h264parse ! "video/x-h264,stream-format=byte-stream,alignment=au" \
    ! v4l2slh264dec ! glupload ! glcolorconvert ! glimagesink
  ```

> **Note:** On RK3229, setting the Mali-400 GPU and Cortex-A7 CPU governors to `performance` (500 MHz GPU / 1.2 GHz CPU) prevents clock-throttling stutter during live shader rendering.

---

## Alternative: Boot mainline Armbian from SD only (keeps NAND untouched)

If your box's stock bootloader allows direct SD boot (or you already installed Jump Start) and you prefer microSD over USB:

1. Flash `Armbian_rk322x_trixie_minimal.img.xz` (or XFCE) directly to SD with BalenaEtcher / `dd` (skip Multitool).
2. Boot → works immediately. NAND is ignored; internal storage not used.
3. Follow steps 4–6 above to verify Lima, install GStreamer GL, and increase CMA to 128 MiB.
4. To use NAND as data partition later: not supported on mainline.

---

## Alternative: LibreELEC (Kodi media center)

- Flash `LibreELEC_rk322x.img.gz` directly to SD (Etcher handles .gz).
- Boots to Kodi. **Runs from SD only** — internal install not recommended/supported.
- First boot uses generic DTB. Switch to your board:
  ```bash
  rk322x-dtb-switch.sh list
  rk322x-dtb-switch.sh switch rk322x-box-mxq4kpro   # example for MXQ 4K Pro
  reboot
  ```
- Supported DTBs: `rk322x-box-mxq4kpro`, `rk322x-box-mxq4kpro_r329q`, `rk322x-box-v88mars`, `rk322x-box-generic`, etc.

---

## Post-Install Tips

| Task | Command |
|------|---------|
| Enable hardware video decode (mainline) | `sudo apt install ffmpeg gstreamer1.0-rockchip1` (Armbian) |
| GPU acceleration (Lima) | Works out of the box on mainline; `glxinfo \| grep -i mali` |
| WiFi not working? | Check `dmesg \| grep -i sdio`; try different WiFi module in `rk322x-config` |
| HDMI no signal? | Run `rk322x-config` → LED → `R329Q` or `led-conf7`; reboot |
| Update system (legacy) | `sudo apt update && sudo apt upgrade` (Buster repos archived; may need `deb.debian.org/debian-archive`) |
| Install Docker (legacy) | Limited to `arm/v7` images; `curl -fsSL https://get.docker.com \| sh` |

---

## Unbrick / Recovery (NAND)

Rockchip SoCs **cannot be hard-bricked**. If internal bootloader is corrupted:

1. Short the **NAND CLE/ALE pins** (or use Maskrom button if present) while powering on → forces **Maskrom mode**.
2. On PC (Linux): `lsusb` shows `2207:320b`.
3. Use `rkdeveloptool` to flash a known-good `idbloader` + `u-boot-main.img` (legacy) from the Multitool `bsp/` folder.
4. Or: boot Multitool from SD (it always boots from SD first) and re-flash NAND via steP-nand.

---

## Links & References

- Armbian RK322x thread: https://forum.armbian.com/topic/34923-csc-armbian-for-rk322x-tv-box-boards/
- Armbian nightly builds (mainline): https://github.com/armbian/community/releases
- Legacy images archive: https://armbian.tnahosting.net/archive/rk322x-box/archive/
- Multitool source (Harleythetech): https://github.com/Harleythetech/RK322x-multitool
- LibreELEC RK322x builds: https://ilmich.libreelec.tv/libreelec-12/
- rk322x-config docs: https://github.com/armbian/rk322x-config

---

## File Integrity (SHA256)

```
797d90c83d363ee55b12b96f5bd51de959f740602bce05831411f7654d065bc7  Armbian_rk322x_resolute_xfce.img.xz
20e40a14cbfff4cea1f40638d966eb5224b6115b5546e0b6fed327796c9d74e9  Armbian_rk322x_trixie_minimal.img.xz
656270536d1f11550eacd535d94fdc09ed7333192a1907f4d3ad8e29b19566d6  Armbian_legacy_buster_minimal_4.4.194.img.xz
3e9b052c99b7096c65e32e9f4a0bc3527144def29805157322378e06d401fc87  Armbian_legacy_buster_xfce_4.4.194.img.xz
e4d8efc5a652a8e364a48111e2b6e589975e4419e5216b885e8f9c09c19a1344  multitool.img.xz
6d0a24f734387f409cfc0c5df44193f2af791a8bf740d4f978bd6e29602f2d29  LibreELEC_rk322x.img.gz
```