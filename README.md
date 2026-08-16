# Kindle Monitor

Turn a **jailbroken Kindle** into an extra macOS display. You get a real additional desktop you can drag windows onto — not a mirror of your main screen. The Mac captures **that** display, dithers it for e-ink, and paints it on the Kindle over USB or Wi-Fi.

This repo was built and tested on a **Kindle 11th Generation (2022)** — the basic 6″ USB-C model (**not** a Paperwhite), firmware **5.19.2.0.1**, panel **1072 × 1448** at **300 ppi**. Other Kindles work by setting the panel size and DPI (see [Configuration](#configuration)).

| Development device | |
|---|---|
| Device | Kindle 11th Generation (2022), model C2V2L3 / KT5 |
| Panel | 6″ E Ink, 300 ppi, front light (no warm light), USB-C |
| Native resolution | **1072 × 1448** portrait (framebuffer) |
| Extra display (landscape, default) | **1448 × 1072** native, or **1086 × 804** easy-read (75%) |
| Extra display (portrait) | **1072 × 1448** native, or **804 × 1086** easy-read (75%) |

Easy-read keeps the **same physical panel size** but gives macOS fewer pixels (~225 ppi instead of ~300). Chrome and text render larger, then the capture is nearest-neighbor scaled up to the real framebuffer.

## Architecture

```
Mac                              USB-C or Wi-Fi                 Kindle
┌─────────────────────────┐      SSH (start/stop/bright)     ┌──────────────────────┐
│ kindle-vdisplay         │      TCP :9100 (PNG frames)      │ KUAL extension       │
│  extra virtual display  │  or SSH drop of frame.png        │  loop.sh / viewer.sh │
│                         │ ───────────────────────────────► │  FBInk → e-ink FB    │
│ kindle_display.py       │                                  │  lipc flIntensity    │
│  capture → dither → PNG │                                  │  stop → lab126 Home  │
└─────────────────────────┘                                  └──────────────────────┘
```

- **Mac** creates a private `CGVirtualDisplay` (same family of API BetterDisplay uses). That is a second desktop, placed to the right of your main screen.
- **Capture** uses Quartz (`CGDisplayCreateImage`). The hardware cursor is missing from that API, so a high-contrast pointer is composited onto every frame.
- **Kindle** is a KUAL menu. It does **not** `stop lab126_gui` (that caused Critical E3 / blank Home when USB dropped). It freezes Amazon chrome after the first frame, blits with **FBInk**, and can restore Home without a reboot.
- **USB** prefers TCP port **9100**. **Wi-Fi** usually cannot bind that port usefully, so the Mac drops `frame.png` over SSH into `/mnt/us/extensions/kindlemonitor/run/` and `loop.sh` polls it.

USB mass-storage frame hacks are gone. Frames travel over the network after **USBNetwork** (usbnetlite) is installed.

## Prerequisites

### Mac

- macOS with Python 3.11+
- Xcode Command Line Tools (`xcode-select --install`) — needed to compile `mac/vdisplay.m`
- Screen Recording permission for Terminal (or iTerm, or whatever launches Python)
- Optional: `sshpass` (`brew install sshpass`) if you log in with the usbnetlite password instead of a key
- Optional: [BetterDisplay](https://github.com/waydabber/BetterDisplay) if `CGVirtualDisplay` fails on your macOS version

### Kindle

This project does **not** jailbreak the device. You need, already working:

1. A jailbreak that survives your firmware (community paths include WinterBreak / LanguageBreak / Véra — use the MobileRead guide that matches **your** firmware).
2. **KUAL** (Kindle Unified Application Launcher).
3. **MRInstaller / MRPI** so `.bin` packages in `mrpackages/` can be installed.
4. **FBInk** — on the development unit this was already at `/mnt/us/libkh/bin/fbink` (KindleHelper / libkh). KOReader’s copy works too. `eips -g` is a last-resort fallback.

Community packages live on [MobileRead](https://www.mobileread.com/forums/forumdisplay.php?f=150). This repo does **not** bundle jailbreak or USBNetwork `.bin` files.

## 1. USBNetwork (required)

The Mac talks to the Kindle over SSH. Until USBNetwork is installed, the extra-display client cannot push frames or set brightness.

On **hardfloat / 11th-gen** Kindles running firmware **5.16.3+**, use **usbnetlite**. Do not install a vintage “K4/K5 softfloat” USBNetwork bin.

### Install usbnetlite

1. Download the **11th gen plus** installer from [usbnetlite releases](https://github.com/notmarek/kindle-usbnetlite/releases).  
   Typical name: `Update_usbnetlite_1.0.P_install_khf_11thgenplus.bin`  
   (There is also `Update_usbnetlite_1.0.M_install_khf.bin`. Prefer **11thgenplus** on this class of device.)

2. With USBNetwork **off** the Kindle still mounts as a USB drive. Copy the `.bin` **as-is** (do not unzip it) into `mrpackages/`:

   ```bash
   cp Update_usbnetlite_*_11thgenplus.bin /Volumes/Kindle/mrpackages/
   ```

3. Eject the Kindle. On the device, either:
   - KUAL → **Helper** → **Install MR Packages**, or
   - Search bar: `;log mrpi` then tap the search/keyboard go key.

4. After MRPI finishes, open KUAL. You should see **usbnetlite** (or USBNetwork). Enable USB networking, and if you want Wi-Fi SSH, enable “SSH over Wi-Fi” as well.

NiLuJe’s full USBNetwork snapshot is an alternative ([MobileRead snapshots thread](https://www.mobileread.com/forums/showthread.php?t=225030), HF packages). usbnetlite is the smaller, current path for 5.16.3+ 11th-gen devices.

### SSH over USB-C

When USBNetwork is on, the Kindle **stops** appearing as a USB drive and shows up as a USB ethernet gadget (RNDIS / CDC-ECM).

| | |
|---|---|
| Kindle address | **192.168.15.244** |
| Mac address you assign | **192.168.15.201** (any 192.168.15.x except .244) |
| Mask | 255.255.255.0 |
| User | `root` |
| usbnetlite password | `kindle` |

On the Mac:

```bash
# After plugging in with USBNetwork enabled, a new enX usually appears:
networksetup -listallhardwareports
# or:
sudo ./mac/setup_usb_if.sh

ping -c 1 192.168.15.244
ssh root@192.168.15.244
# password: kindle
```

System Settings → Network: select the new Ethernet / RNDIS interface → Configure IPv4 Manually → 192.168.15.201 / 255.255.255.0.

If the Kindle still mounts as `/Volumes/Kindle`, USBNetwork is not active yet (KUAL toggle, or `;un` in the search bar on some packages).

**Routing gotcha:** if your Mac Wi-Fi is already on `192.168.15.0/24` (same subnet as the USB gadget), USB SSH will fight with Wi-Fi. This project’s client **refuses to reconfigure `en0`**. Either move Wi-Fi off that subnet, or use Wi-Fi SSH and leave USB networking off.

### SSH over Wi-Fi

1. Enable “SSH over Wi-Fi” (wording varies) in the usbnetlite KUAL menu, or set the equivalent flag in `/mnt/us/usbnet/etc/config`.
2. On the Kindle search bar, type `;711` to see the Wi-Fi IP.
3. Point this project at that IP:

   ```toml
   # config.toml
   [kindle]
   host = "192.168.1.50"   # whatever ;711 showed
   extra_hosts = ["192.168.15.244"]
   ```

USB-C and Wi-Fi both use the same SSH user. Over Wi-Fi, frames are copied as PNG files over SSH rather than TCP :9100.

### SSH keys (recommended)

Password `kindle` works for a first login. Prefer a key:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/id_kindle -N ""
ssh root@192.168.15.244 'mkdir -p /mnt/us/usbnet/etc /mnt/us/usbnet/etc/dropbear ~/.ssh'
cat ~/.ssh/id_kindle.pub | ssh root@192.168.15.244 \
  'cat >> /mnt/us/usbnet/etc/authorized_keys; cat >> ~/.ssh/authorized_keys'
```

Then in `config.toml`:

```toml
[kindle]
ssh_key = "/Users/you/.ssh/id_kindle"
```

Dropbear’s exact authorized-keys path can differ by package; if key auth fails, stay on the password for a moment and check `/mnt/us/usbnet/etc/` on the device.

## 2. Install the KUAL extension

With the Kindle mounted as a USB drive (USBNetwork **off**):

```bash
./install-kindle.sh /Volumes/Kindle
```

That copies `kindle/extensions/kindlemonitor` to `/Volumes/Kindle/extensions/kindlemonitor` and deletes leftover files from older kindleMonitor attempts (`SLOT.BIN` storage hack, old scripts, probe logs). It does **not** touch your books, dictionaries, MRInstaller, or `libkh`.

If your panel is not 1072×1448, edit `extensions/kindlemonitor/config` on the device (or before copying) and set `WIDTH` / `HEIGHT` to the portrait framebuffer. FBInk blits the PNG as-is; those values are used for status text and logging.

Eject, then KUAL → **Kindle Monitor**:

| Menu | What it does |
|---|---|
| Start extra display | Freeze Amazon chrome (not `stop lab126_gui`), listen on TCP 9100 / poll `run/frame.png` |
| Stop / return to Home | Stop the viewer, unfreeze UI, open Home |
| Emergency restore Home | Same restore, even if display mode looks stuck |
| Brightness + / − | Front light via `lipc-set-prop com.lab126.powerd flIntensity` (0–24) |
| Status / Show log | Panel text |

You usually **do not** need to tap Start yourself. The Mac client starts `loop.sh` over SSH. Leave the Kindle on Home; do not open Kindle Monitor if the Mac is about to connect.

FBInk is auto-detected (`/mnt/us/libkh/bin/fbink`, KOReader, then `eips`).

## 3. Mac client

```bash
cd /path/to/kindleMonitor
python3 -m venv .venv
source .venv/bin/activate
pip install -r mac/requirements.txt
cp config.example.toml config.toml   # edit host / ssh_key / model

# Build the virtual-display helper (also auto-built on first run):
make -C mac

# Kindle reachable?
python3 mac/kindle_display.py discover

# Default: landscape extra display at native panel pixels
python3 mac/kindle_display.py
```

Grant **Screen Recording** if capture fails. The helper creates a display named like `Kindle landscape native` to the right of your main screen. Drag windows onto it; they are what the Kindle shows.

`mac/launch_kindle_display.sh` is the same entry point if you wrap it in an Automator .app for Finder.

### Orientation and easy-read

These are first-class options (CLI, config, and live keys). Sizes below are the **Kindle 11th gen defaults**; they scale with `panel_width` / `panel_height`.

| Mode | Virtual display (what macOS renders) | Sent to Kindle after scale/rotate |
|---|---|---|
| Landscape native (default) | 1448 × 1072 | rotated → 1072 × 1448 |
| Landscape easy-read (75%) | 1086 × 804 | ×(4/3) nearest, then rotated → 1072 × 1448 |
| Portrait native | 1072 × 1448 | 1072 × 1448 |
| Portrait easy-read (75%) | 804 × 1086 | ×(4/3) nearest → 1072 × 1448 |

```bash
python3 mac/kindle_display.py                          # landscape, native
python3 mac/kindle_display.py --easy-read              # landscape, larger UI
python3 mac/kindle_display.py --portrait               # portrait, native
python3 mac/kindle_display.py --portrait --easy-read
python3 mac/kindle_display.py --model pw5              # Paperwhite 5 preset
```

`config.toml`:

```toml
[display]
orientation = "landscape"   # or "portrait"
scale = "native"            # or "easy"
landscape_rotate = 90       # 270 if the image is sideways
```

While streaming, type a key and Enter (or use the floating control window):

| Key | Action |
|---|---|
| `q` | Quit extra-display mode, Kindle goes to Home, Mac exits |
| `o` | Toggle landscape / portrait (rebuilds the virtual display) |
| `d` / `1` / `2` | Toggle or set native / easy-read (rebuilds the virtual display) |
| `+` / `-` | Brightness up / down |
| `b 16` | Set brightness 0–24 |
| `h` | Help |

If landscape content is rotated the wrong way, set `landscape_rotate = 270`.

### Brightness and Home from the Mac (no stream)

```bash
python3 mac/kindle_display.py brightness           # get
python3 mac/kindle_display.py brightness 16        # set 0-24
python3 mac/kindle_display.py brightness --up
python3 mac/kindle_display.py quit                 # stop viewer, Kindle Home
```

Over SSH you can call the same scripts the KUAL menu uses:

```bash
ssh root@192.168.15.244 /mnt/us/extensions/kindlemonitor/bin/brightness.sh set 16
ssh root@192.168.15.244 /mnt/us/extensions/kindlemonitor/bin/display.sh stop
```

Brightness command on this hardware:

```text
lipc-set-prop com.lab126.powerd flIntensity <0-24>
```

(`brightness.sh` tries that first, then `lipc-set-prop -i`, then `/sys/class/backlight/*/brightness`.)

Return to Home: `display.sh stop` kills the viewer, `SIGCONT`s UI processes, and asks appmgr for Home. An on-device watchdog restores Home if the cable is unplugged for ~12s after frames have started. It does **not** reboot. Do not `fbink -c` on the way out (that was wiping the panel before Home painted).

### Using an existing dummy display

If `CGVirtualDisplay` fails on your macOS version, create a dummy in [BetterDisplay](https://github.com/waydabber/BetterDisplay) at your virtual size (for 11th gen landscape native: 1448×1072) and:

```bash
python3 mac/kindle_display.py list-displays
python3 mac/kindle_display.py --display-id <id>
```

## Configuration

Copy `config.example.toml` to `config.toml` (gitignored) or `~/.config/kindlemonitor/config.toml`. CLI flags override the file.

### Panel size and DPI

macOS needs both **pixels** and **physical size** to pick a UI scale. This project takes:

- `panel_width` / `panel_height` — portrait framebuffer in pixels
- `dpi` — panel ppi (default **300**, matching the 11th gen 6″ 1072×1448 unit)

Physical millimetres are `pixels / dpi × 25.4`. Native mode asks for that many pixels on that many millimetres (~300 ppi). Easy-read asks for 75% of the pixels on the **same** millimetres (~225 ppi).

You can set `diagonal_inches` instead of `dpi`; ppi is then `hypot(width, height) / diagonal`.

```toml
[kindle]
model = "kindle-11"       # optional preset
panel_width = 1072
panel_height = 1448
dpi = 300
```

CLI:

```bash
python3 mac/kindle_display.py --dpi 300
python3 mac/kindle_display.py --panel-width 1236 --panel-height 1648 --dpi 300
python3 mac/kindle_display.py --model pw5
python3 mac/kindle_display.py models    # list presets
```

Match the Kindle-side `WIDTH` / `HEIGHT` in `kindle/extensions/kindlemonitor/config` after you change the Mac panel size, then re-run `./install-kindle.sh`.

### Common Kindle models

Typical portrait framebuffer, diagonal, and ppi. Treat these as starting points — confirm with `fbink -e` or a screenshot dump on your unit if the image is cropped or stretched.

| Preset (`--model`) | Device | Panel (portrait) | in | ppi |
|---|---|---|---|---|
| `kindle-11` (default) | Kindle 11th gen (2022) basic | 1072 × 1448 | 6.0 | 300 |
| `kindle-12` | Kindle 12th gen (2024) basic | 1072 × 1448 | 6.0 | 300 |
| `kindle-10` | Kindle 10th gen (2019) | 600 × 800 | 6.0 | 167 |
| `pw4` | Paperwhite 4 (2018) | 1072 × 1448 | 6.0 | 300 |
| `pw5` | Paperwhite 5 (2021) | 1236 × 1648 | 6.8 | 300 |
| `pw12` | Paperwhite (2024) | 1264 × 1680 | 7.0 | 300 |
| `oasis-3` | Oasis 3 (2019) | 1264 × 1680 | 7.0 | 300 |
| `scribe` | Scribe (2022/2024) | 1860 × 2480 | 10.2 | 300 |
| `colorsoft` | Colorsoft (2024) | 1264 × 1680 | 7.0 | 300 |

Jailbreak, USBNetwork, and brightness ranges still differ by firmware. A Scribe or Colorsoft may need extra work beyond DPI. The 11th gen basic Kindle is the supported baseline.

### Other keys

| Key | Meaning |
|---|---|
| `[kindle].host` | SSH IP (`192.168.15.244` USB, or Wi-Fi from `;711`) |
| `[kindle].extra_hosts` | Fallback IPs |
| `[kindle].ssh_key` / `password` | Auth. Prefer a key. |
| `[kindle].frame_port` | TCP port for USB frames (default 9100) |
| `[display].orientation` | `landscape` or `portrait` |
| `[display].scale` | `native` or `easy` |
| `[display].easy_scale` | Easy-read fraction (default 0.75) |
| `[display].landscape_rotate` | `90` or `270` |
| `[stream].fps` | Keep low (default 1.2). E-ink is slow. |
| `[stream].dither` | `floyd` (default), `atkinson`, `ordered`, `none` |
| `[brightness].default` | Front light 0–24 on the 2022 basic Kindle |

## Troubleshooting

| Symptom | What to check |
|---|---|
| `discover` fails | USBNetwork enabled? Mac on 192.168.15.201? Kindle still mounted as a disk? (gadget is ethernet, not storage) |
| SSH password rejected | usbnetlite default is `kindle`. Classic USBNetwork sometimes used empty / `mario`. |
| TCP frames fail, SSH works | Normal on Wi-Fi: the client falls back to SSH PNG drop. On USB, start the viewer (Mac script does this) and check port **9100**. |
| Blank Kindle after Stop | Hold power 15s only if Home never returns. Otherwise run `display.sh stop` again over SSH. |
| Capture nil / black | Screen Recording permission for the terminal app. |
| Tiny text | `--easy-read` or press `2` / `d`. |
| Wrong rotation | `landscape_rotate = 270` in config. |
| Cropped / stretched image | Panel width/height/dpi do not match this Kindle. `python3 mac/kindle_display.py models` and set `model` or the three panel keys. |
| Ghosting | Lower `fps` (default 1.2). `FLASH_EVERY` in the Kindle `config` does a GC16 flash every N frames. |
| No FBInk | Confirm `/mnt/us/libkh/bin/fbink` exists, or install KOReader / an FBInk MR package. |
| USB SSH dead, Wi-Fi was on 192.168.15.x | Do not let `setup_usb_if.sh` touch `en0`. Use Wi-Fi SSH (`host` = `;711` IP) or move Wi-Fi off that subnet. |
| Critical E3 / blank Home | Do not `stop lab126_gui`. Use this repo’s `display.sh stop` / Emergency restore Home. |

## Repo layout

```
install-kindle.sh                      copy KUAL extension onto a mounted Kindle
config.example.toml                    template (copy to config.toml)
kindle/extensions/kindlemonitor/       KUAL extension (copy to /mnt/us/extensions/)
mac/kindle_display.py                  Mac client
mac/vdisplay.m                         Virtual extra display helper
mac/setup_usb_if.sh                    Assign 192.168.15.201 to the USB NIC (never en0)
mac/launch_kindle_display.sh           Finder / .app entry
mac/requirements.txt                   Pillow + pyobjc
```

`config.toml`, `.venv/`, `mac/bin/`, and SSH private keys are gitignored.
