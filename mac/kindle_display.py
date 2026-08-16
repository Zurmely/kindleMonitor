#!/usr/bin/env python3
"""Mac client: extra virtual display → Kindle 11th gen (2022) e-ink panel.

Creates a dedicated macOS virtual display (not a mirror of the built-in screen),
captures that display, converts to dithered grayscale, and pushes frames to the
Kindle over USBNetwork/Wi-Fi SSH + TCP.

Device defaults (Kindle 11th Generation 2022, not Paperwhite):
  6\" 300 ppi, 1072×1448 portrait panel.
  Other Kindles: set panel_width / panel_height / dpi in config.toml
  (or --model). Native vs 75% easy-read still scales from those values.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import select
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

# Defaults: Kindle 11th Generation (2022) basic 6" — not Paperwhite.
PANEL_W = 1072
PANEL_H = 1448
DEFAULT_DPI = 300.0
DEFAULT_DIAGONAL_INCHES = 6.0
# Virtual pixels as a fraction of the panel. Same physical size → lower ppi.
EASY_SCALE = 0.75

# Typical portrait framebuffer + ppi. Keys work with --model / [kindle].model.
KINDLE_MODELS: dict[str, dict] = {
    "kindle-11": {
        "name": "Kindle 11th Generation (2022)",
        "panel_width": 1072,
        "panel_height": 1448,
        "dpi": 300,
        "diagonal_inches": 6.0,
    },
    "kindle-12": {
        "name": "Kindle 12th Generation (2024)",
        "panel_width": 1072,
        "panel_height": 1448,
        "dpi": 300,
        "diagonal_inches": 6.0,
    },
    "kindle-10": {
        "name": "Kindle 10th Generation (2019)",
        "panel_width": 600,
        "panel_height": 800,
        "dpi": 167,
        "diagonal_inches": 6.0,
    },
    "pw4": {
        "name": "Kindle Paperwhite 4 (10th gen, 2018)",
        "panel_width": 1072,
        "panel_height": 1448,
        "dpi": 300,
        "diagonal_inches": 6.0,
    },
    "pw5": {
        "name": "Kindle Paperwhite 5 (11th gen, 2021)",
        "panel_width": 1236,
        "panel_height": 1648,
        "dpi": 300,
        "diagonal_inches": 6.8,
    },
    "pw12": {
        "name": "Kindle Paperwhite (12th gen, 2024)",
        "panel_width": 1264,
        "panel_height": 1680,
        "dpi": 300,
        "diagonal_inches": 7.0,
    },
    "oasis-3": {
        "name": "Kindle Oasis 3 (2019)",
        "panel_width": 1264,
        "panel_height": 1680,
        "dpi": 300,
        "diagonal_inches": 7.0,
    },
    "scribe": {
        "name": "Kindle Scribe (2022/2024)",
        "panel_width": 1860,
        "panel_height": 2480,
        "dpi": 300,
        "diagonal_inches": 10.2,
    },
    "colorsoft": {
        "name": "Kindle Colorsoft (2024)",
        "panel_width": 1264,
        "panel_height": 1680,
        "dpi": 300,
        "diagonal_inches": 7.0,
    },
}

MODEL_ALIASES = {
    "kindle11": "kindle-11",
    "kindle-11th": "kindle-11",
    "kt5": "kindle-11",
    "c2v2l3": "kindle-11",
    "basic": "kindle-11",
    "basic-2022": "kindle-11",
    "kindle12": "kindle-12",
    "kindle-10th": "kindle-10",
    "kt4": "kindle-10",
    "paperwhite-4": "pw4",
    "paperwhite4": "pw4",
    "pw-4": "pw4",
    "paperwhite-5": "pw5",
    "paperwhite5": "pw5",
    "pw-5": "pw5",
    "paperwhite": "pw5",
    "paperwhite-12": "pw12",
    "paperwhite-2024": "pw12",
    "pw-12": "pw12",
    "oasis": "oasis-3",
    "oasis3": "oasis-3",
    "kindle-scribe": "scribe",
}


def _even(n: float) -> int:
    v = max(2, int(round(n)))
    return v if v % 2 == 0 else v - 1


def resolve_model_key(name: str) -> Optional[str]:
    raw = (name or "").strip()
    if not raw:
        return None
    key = raw.lower().replace("_", "-").replace(" ", "-")
    if key in KINDLE_MODELS:
        return key
    if key in MODEL_ALIASES:
        return MODEL_ALIASES[key]
    lowered = raw.lower()
    for k, spec in KINDLE_MODELS.items():
        if spec["name"].lower() == lowered:
            return k
    return None


def apply_kindle_model(cfg: "Config", name: str) -> "Config":
    key = resolve_model_key(name)
    if not key:
        if name:
            cfg.model = name
        return cfg
    spec = KINDLE_MODELS[key]
    cfg.model = key
    cfg.panel_width = int(spec["panel_width"])
    cfg.panel_height = int(spec["panel_height"])
    cfg.dpi = float(spec["dpi"])
    cfg.diagonal_inches = float(spec["diagonal_inches"])
    return cfg


HERE = Path(__file__).resolve().parent
REPO = HERE.parent
KINDLE_IP = "192.168.15.244"
USB_HOST_IP = "192.168.15.201"
USB_NETMASK = "255.255.255.0"
# This Mac's Wi-Fi. setup_usb_if.sh will hijack it (same 192.168.15.x). Never.
WIFI_IFACE = "en0"
DEFAULT_HOSTS = (KINDLE_IP,)


def normalize_scale(value: str) -> str:
    v = (value or "native").strip().lower().replace("_", "-")
    if v in ("easy", "easy-read", "easyread", "75", "75%", "dpi75", "dpi-75"):
        return "easy"
    # Old name; sizes are 75% now, not 50%.
    if v in ("half", "half-dpi", "halfdpi"):
        return "easy"
    return "native"


def is_easy(scale: str) -> bool:
    return normalize_scale(scale) == "easy"


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

@dataclass
class Config:
    host: str = "192.168.15.244"
    extra_hosts: tuple[str, ...] = ()
    user: str = "root"
    port: int = 22
    ssh_key: str = ""
    password: str = ""
    frame_port: int = 9100
    panel_width: int = PANEL_W
    panel_height: int = PANEL_H
    dpi: float = DEFAULT_DPI
    diagonal_inches: float = DEFAULT_DIAGONAL_INCHES
    easy_scale: float = EASY_SCALE
    model: str = "kindle-11"
    orientation: str = "landscape"
    scale: str = "native"
    landscape_rotate: int = 90
    fps: float = 1.2
    flash_every: int = 20
    waveform: str = "A2"
    dither: str = "floyd"
    full_waveform: str = "GC16"
    brightness: int = 12
    brightness_min: int = 0
    brightness_max: int = 24
    display_id: Optional[int] = None

    def native_size(self) -> tuple[int, int]:
        w, h = int(self.panel_width), int(self.panel_height)
        if self.orientation == "landscape":
            return (h, w)
        return (w, h)

    def virtual_size(self) -> tuple[int, int]:
        nw, nh = self.native_size()
        if is_easy(self.scale):
            s = self.easy_scale if self.easy_scale > 0 else EASY_SCALE
            return (_even(nw * s), _even(nh * s))
        return (nw, nh)

    def effective_dpi(self) -> float:
        if self.dpi and self.dpi > 0:
            return float(self.dpi)
        diag = self.diagonal_inches or DEFAULT_DIAGONAL_INCHES
        return math.hypot(self.panel_width, self.panel_height) / diag

    def physical_mm(self) -> tuple[float, float]:
        # Real panel millimetres so easy-read is the same size at lower ppi.
        dpi = self.effective_dpi()
        mm_w = self.panel_width / dpi * 25.4
        mm_h = self.panel_height / dpi * 25.4
        if self.orientation == "landscape":
            return (mm_h, mm_w)
        return (mm_w, mm_h)


def _load_toml(path: Path) -> dict:
    try:
        import tomllib
    except ImportError:
        try:
            import tomli as tomllib  # type: ignore
        except ImportError:
            return {}
    with path.open("rb") as fh:
        return tomllib.load(fh)


def load_config(path: Optional[Path] = None) -> Config:
    cfg = Config()
    candidates = []
    if path:
        candidates.append(path)
    candidates.extend(
        [
            REPO / "config.toml",
            Path.home() / ".config" / "kindlemonitor" / "config.toml",
        ]
    )
    data: dict = {}
    for p in candidates:
        if p.is_file():
            data = _load_toml(p)
            break
    k = data.get("kindle", {})
    d = data.get("display", {})
    s = data.get("stream", {})
    b = data.get("brightness", {})
    cfg.host = str(k.get("host", cfg.host))
    extras = k.get("extra_hosts", k.get("hosts", []))
    if isinstance(extras, str):
        extras = [extras]
    cfg.extra_hosts = tuple(str(h) for h in extras if str(h).strip())
    cfg.user = str(k.get("user", cfg.user))
    cfg.port = int(k.get("port", cfg.port))
    cfg.ssh_key = str(k.get("ssh_key", cfg.ssh_key) or "")
    if cfg.ssh_key and not Path(cfg.ssh_key).is_absolute():
        cfg.ssh_key = str((REPO / cfg.ssh_key).resolve())
    cfg.password = str(k.get("password", cfg.password) or "")
    cfg.frame_port = int(k.get("frame_port", cfg.frame_port))
    model = str(k.get("model", k.get("preset", cfg.model)) or "")
    apply_kindle_model(cfg, model)
    if "panel_width" in k:
        cfg.panel_width = int(k["panel_width"])
    if "panel_height" in k:
        cfg.panel_height = int(k["panel_height"])
    if "dpi" in k or "ppi" in k:
        cfg.dpi = float(k.get("dpi", k.get("ppi")))
    if "diagonal_inches" in k:
        cfg.diagonal_inches = float(k["diagonal_inches"])
        if "dpi" not in k and "ppi" not in k:
            cfg.dpi = math.hypot(cfg.panel_width, cfg.panel_height) / cfg.diagonal_inches
    elif cfg.dpi and cfg.dpi > 0:
        cfg.diagonal_inches = math.hypot(cfg.panel_width, cfg.panel_height) / cfg.dpi
    cfg.orientation = str(d.get("orientation", cfg.orientation))
    cfg.scale = str(d.get("scale", cfg.scale))
    if "easy_scale" in d:
        cfg.easy_scale = float(d["easy_scale"])
    cfg.landscape_rotate = int(d.get("landscape_rotate", cfg.landscape_rotate))
    cfg.fps = float(s.get("fps", cfg.fps))
    cfg.flash_every = int(s.get("flash_every", cfg.flash_every))
    cfg.waveform = str(s.get("waveform", cfg.waveform))
    cfg.dither = str(s.get("dither", cfg.dither))
    cfg.full_waveform = str(s.get("full_waveform", cfg.full_waveform))
    cfg.brightness = int(b.get("default", cfg.brightness))
    cfg.brightness_min = int(b.get("min", cfg.brightness_min))
    cfg.brightness_max = int(b.get("max", cfg.brightness_max))
    if cfg.orientation not in ("landscape", "portrait"):
        cfg.orientation = "landscape"
    cfg.scale = normalize_scale(cfg.scale)
    if cfg.landscape_rotate not in (90, 270, -90):
        cfg.landscape_rotate = 90
    return cfg


# ---------------------------------------------------------------------------
# Image: capture, scale, rotate, dither
# ---------------------------------------------------------------------------

def _require_pillow():
    try:
        from PIL import Image
    except ImportError as exc:
        raise SystemExit(
            "Pillow is required.  python3 -m pip install -r mac/requirements.txt"
        ) from exc
    return Image


def ordered_dither(img):
    """4×4 Bayer dither to 1-bit."""
    Image = img.__class__.__module__  # noqa: unused, keep PIL image
    bayer = [
        [0, 8, 2, 10],
        [12, 4, 14, 6],
        [3, 11, 1, 9],
        [15, 7, 13, 5],
    ]
    px = img.load()
    w, h = img.size
    for y in range(h):
        for x in range(w):
            t = (bayer[y & 3][x & 3] + 0.5) * (255 / 16)
            px[x, y] = 255 if px[x, y] > t else 0
    return img.convert("1")


def atkinson_dither(img):
    """Atkinson dither to 1-bit (good for e-ink text, slower than Floyd)."""
    px = img.load()
    w, h = img.size
    # Work on a plain list of ints for fewer bound checks.
    row = [0] * (w * h)
    i = 0
    for y in range(h):
        for x in range(w):
            row[i] = px[x, y]
            i += 1
    for y in range(h):
        for x in range(w):
            i = y * w + x
            old = row[i]
            new = 0 if old < 128 else 255
            row[i] = new
            err = (old - new) // 8
            for dx, dy in ((1, 0), (2, 0), (-1, 1), (0, 1), (1, 1), (0, 2)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < w and 0 <= ny < h:
                    j = ny * w + nx
                    v = row[j] + err
                    row[j] = 0 if v < 0 else 255 if v > 255 else v
    i = 0
    for y in range(h):
        for x in range(w):
            px[x, y] = row[i]
            i += 1
    return img.convert("1")


def dither_image(img, method: str):
    Image = _require_pillow()
    gray = img.convert("L")
    method = (method or "floyd").lower()
    if method in ("none", "off"):
        return gray
    if method == "ordered":
        return ordered_dither(gray)
    if method == "atkinson":
        return atkinson_dither(gray)
    # Default: C-speed Floyd–Steinberg
    return gray.convert("1", dither=Image.FLOYDSTEINBERG)


def prepare_frame(img, cfg: Config):
    """Scale easy-read up to native, rotate landscape into the portrait FB."""
    Image = _require_pillow()
    nw, nh = cfg.native_size()
    if is_easy(cfg.scale):
        # Nearest-neighbor keeps large chrome/text sharp on e-ink.
        if img.size != (nw, nh):
            img = img.resize((nw, nh), Image.NEAREST)
    elif img.size != (nw, nh):
        img = img.resize((nw, nh), Image.BILINEAR)
    if cfg.orientation == "landscape":
        # Virtual display is landscape; Kindle FB is portrait panel_width×height.
        rot = cfg.landscape_rotate
        if rot == 270 or rot == -90:
            img = img.transpose(Image.ROTATE_90)  # CCW
        else:
            img = img.transpose(Image.ROTATE_270)  # CW 90 → ROTATE_270
    pw, ph = cfg.panel_width, cfg.panel_height
    if img.size != (pw, ph):
        img = img.resize((pw, ph), Image.NEAREST)
    return dither_image(img, cfg.dither)


def png_bytes(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def capture_display(display_id: int):
    """Grab a CGDisplay as a PIL image. Requires Screen Recording permission.

    Screen capture does not include the hardware cursor. Call
    ``composite_cursor`` on the result before dithering.
    """
    Image = _require_pillow()
    try:
        import Quartz
        from Cocoa import NSBitmapImageRep, NSBitmapImageFileTypePNG
    except ImportError as exc:
        raise SystemExit(
            "pyobjc is required.  python3 -m pip install -r mac/requirements.txt"
        ) from exc
    cg = Quartz.CGDisplayCreateImage(display_id)
    if cg is None:
        raise RuntimeError(
            f"CGDisplayCreateImage({display_id}) returned nil. "
            "Grant Screen Recording to Terminal/Python in "
            "System Settings → Privacy & Security → Screen Recording."
        )
    rep = NSBitmapImageRep.alloc().initWithCGImage_(cg)
    data = rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, None)
    return Image.open(io.BytesIO(bytes(data))).convert("RGB")


def list_displays() -> list[dict]:
    try:
        import Quartz
    except ImportError:
        return []
    err, ids, count = Quartz.CGGetOnlineDisplayList(32, None, None)
    if err != 0:
        return []
    main = Quartz.CGMainDisplayID()
    out = []
    for did in ids:
        b = Quartz.CGDisplayBounds(did)
        out.append(
            {
                "id": int(did),
                "x": int(b.origin.x),
                "y": int(b.origin.y),
                "width": int(b.size.width),
                "height": int(b.size.height),
                "main": int(did) == int(main),
            }
        )
    return out


# ---------------------------------------------------------------------------
# Cursor overlay (capture APIs omit the hardware pointer)
# ---------------------------------------------------------------------------

_POINTER_CACHE: dict[int, tuple] = {}


def _make_pointer_rgba(height: int):
    """High-contrast e-ink pointer: black arrow, thick white outline."""
    Image = _require_pillow()
    from PIL import ImageDraw

    height = max(28, int(height))
    width = max(18, int(height * 0.72))
    pad = max(4, height // 10)
    img = Image.new("RGBA", (width + pad * 2, height + pad * 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    h, w = float(height), float(width)
    black = [
        (pad, pad),
        (pad, pad + int(h * 0.84)),
        (pad + int(w * 0.34), pad + int(h * 0.62)),
        (pad + int(w * 0.50), pad + int(h)),
        (pad + int(w * 0.70), pad + int(h * 0.94)),
        (pad + int(w * 0.44), pad + int(h * 0.56)),
        (pad + int(w), pad + int(h * 0.56)),
    ]
    cx = sum(p[0] for p in black) / len(black)
    cy = sum(p[1] for p in black) / len(black)
    grow = float(max(4, pad))
    white = []
    for x, y in black:
        dx, dy = x - cx, y - cy
        n = math.hypot(dx, dy) or 1.0
        white.append((x + dx / n * grow, y + dy / n * grow))
    draw.polygon(white, fill=(255, 255, 255, 255))
    draw.polygon(black, fill=(0, 0, 0, 255))
    return img, (pad, pad)


def _pointer_for_image(img_h: int, scale: str):
    """Size the glyph so it survives 1-bit dither (and easy-read upscale)."""
    if is_easy(scale):
        height = max(32, min(44, img_h // 18))
    else:
        height = max(36, min(52, img_h // 22))
    cached = _POINTER_CACHE.get(height)
    if cached is None:
        cached = _make_pointer_rgba(height)
        _POINTER_CACHE[height] = cached
    return cached


def _point_in_rect(x: float, y: float, ox: float, oy: float, w: float, h: float) -> bool:
    return ox <= x < ox + w and oy <= y < oy + h


def cursor_position_in_image(display_id: int, img_size: tuple[int, int]):
    """Mouse location in captured-image pixels, or None if not on this display.

    Virtual displays often omit the hardware cursor from the framebuffer and
    may not expose a display-local cursor API. Use Quartz global coordinates,
    then NSEvent.mouseLocation mapped into this display's bounds.
    """
    try:
        import Quartz
        from AppKit import NSEvent, NSScreen
        from Foundation import NSPointInRect
    except ImportError:
        return None

    img_w, img_h = img_size
    bounds = Quartz.CGDisplayBounds(display_id)
    bx, by = float(bounds.origin.x), float(bounds.origin.y)
    bw, bh = float(bounds.size.width), float(bounds.size.height)
    if bw <= 0 or bh <= 0:
        return None

    def to_image(lx: float, ly: float, src_w: float, src_h: float):
        if src_w <= 0 or src_h <= 0:
            return None
        x = lx * (img_w / src_w)
        y = ly * (img_h / src_h)
        if x < -2 or y < -2 or x > img_w + 2 or y > img_h + 2:
            return None
        return (x, y)

    # 1) Quartz / CGEvent — same space as CGDisplayBounds (top-left, Y down).
    try:
        ev = Quartz.CGEventCreate(None)
        if ev is not None:
            loc = Quartz.CGEventGetLocation(ev)
            if _point_in_rect(loc.x, loc.y, bx, by, bw, bh):
                return to_image(loc.x - bx, loc.y - by, bw, bh)
    except Exception:
        pass

    # 2) NSEvent.mouseLocation vs the NSScreen that is this CGDisplay.
    try:
        pt = NSEvent.mouseLocation()
        screens = NSScreen.screens() or []
        for screen in screens:
            desc = screen.deviceDescription() or {}
            num = desc.objectForKey_("NSScreenNumber") if hasattr(desc, "objectForKey_") else desc.get("NSScreenNumber")
            if num is None or int(num) != int(display_id):
                continue
            frame = screen.frame()
            if NSPointInRect(pt, frame):
                local_x = pt.x - frame.origin.x
                local_y = (frame.origin.y + frame.size.height) - pt.y
                return to_image(local_x, local_y, frame.size.width, frame.size.height)
            return None
    except Exception:
        pt = None

    # 3) Cocoa (Y-up from bottom of main) → Quartz, then this display's bounds.
    if pt is None:
        try:
            pt = NSEvent.mouseLocation()
        except Exception:
            return None
    try:
        main = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
        qx = float(pt.x)
        qy = float(main.size.height) - float(pt.y)
        if _point_in_rect(qx, qy, bx, by, bw, bh):
            return to_image(qx - bx, qy - by, bw, bh)
        # Last resort: X already on this display (side-by-side extra screen)
        # but Y conversion missed. Map Cocoa Y into this display's frame.
        if bx <= qx < bx + bw:
            local_x = qx - bx
            # Cocoa Y is from the bottom of the primary; display bottom in cocoa:
            disp_bottom = float(main.size.height) - (by + bh)
            local_cocoa_y = float(pt.y) - disp_bottom
            local_y = bh - local_cocoa_y
            if 0 <= local_y < bh:
                return to_image(local_x, local_y, bw, bh)
    except Exception:
        return None
    return None


def composite_cursor(img, display_id: int, scale: str = "native"):
    """Draw a readable pointer onto a captured frame. Returns (img, drawn)."""
    pos = cursor_position_in_image(display_id, img.size)
    if pos is None:
        return img, False
    pointer, (hx, hy) = _pointer_for_image(img.size[1], scale)
    x = int(round(pos[0] - hx))
    y = int(round(pos[1] - hy))
    img = img.copy()
    img.paste(pointer, (x, y), pointer)
    return img, True


def display_bounds_size(display_id: int) -> Optional[tuple[int, int]]:
    try:
        import Quartz
    except ImportError:
        return None
    b = Quartz.CGDisplayBounds(display_id)
    w, h = int(b.size.width), int(b.size.height)
    if w <= 0 or h <= 0:
        return None
    return (w, h)


def display_pixel_size(display_id: int) -> Optional[tuple[int, int]]:
    try:
        import Quartz
    except ImportError:
        return None
    w = int(Quartz.CGDisplayPixelsWide(display_id))
    h = int(Quartz.CGDisplayPixelsHigh(display_id))
    if w <= 0 or h <= 0:
        return None
    return (w, h)


# ---------------------------------------------------------------------------
# Virtual display helper
# ---------------------------------------------------------------------------

def vdisplay_bin() -> Path:
    return HERE / "bin" / "kindle-vdisplay"


def ensure_vdisplay_built() -> Path:
    path = vdisplay_bin()
    src = HERE / "vdisplay.m"
    if path.is_file() and src.is_file() and path.stat().st_mtime >= src.stat().st_mtime:
        return path
    if path.is_file() and not src.is_file():
        return path
    print("Building kindle-vdisplay (clang)…", file=sys.stderr)
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "clang",
        "-fobjc-arc",
        "-O2",
        "-framework",
        "Foundation",
        "-framework",
        "CoreGraphics",
        "-framework",
        "AppKit",
        "-o",
        str(path),
        str(src),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(
            "Failed to build the virtual-display helper.\n"
            f"{r.stderr}\nInstall Xcode Command Line Tools: xcode-select --install"
        )
    return path


class VirtualDisplay:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.proc: Optional[subprocess.Popen] = None
        self.display_id: Optional[int] = cfg.display_id
        self.width = 0
        self.height = 0

    def start(self) -> int:
        if self.cfg.display_id is not None:
            self.display_id = self.cfg.display_id
            w, h = self.cfg.virtual_size()
            actual = display_bounds_size(self.display_id) or (w, h)
            self.width, self.height = actual
            print(f"Using existing display id={self.display_id} ({self.width}x{self.height})")
            return self.display_id
        bin_path = ensure_vdisplay_built()
        w, h = self.cfg.virtual_size()
        mm_w, mm_h = self.cfg.physical_mm()
        name = f"Kindle {self.cfg.orientation} {self.cfg.scale}"
        cmd = [
            str(bin_path),
            "--width",
            str(w),
            "--height",
            str(h),
            "--name",
            name,
            "--mm-width",
            f"{mm_w:.2f}",
            "--mm-height",
            f"{mm_h:.2f}",
        ]
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if self.proc.stderr:
            threading.Thread(
                target=_drain_pipe,
                args=(self.proc.stderr,),
                daemon=True,
            ).start()
        line = self.proc.stdout.readline() if self.proc.stdout else b""
        if not line:
            raise SystemExit(
                "Virtual display helper produced no output.\n"
                "Fallback: create a dummy display in BetterDisplay at this size "
                f"({w}x{h}) and pass --display-id."
            )
        info = json.loads(line.decode("utf-8"))
        if not info.get("ok"):
            raise SystemExit(f"Virtual display failed: {info}")
        self.display_id = int(info["display_id"])
        self.width = w
        self.height = h
        points = None
        pixels = None
        for _ in range(25):
            if self.display_id:
                points = display_bounds_size(self.display_id)
                pixels = display_pixel_size(self.display_id)
                if points:
                    break
            time.sleep(0.1)
            if not self.display_id:
                for d in list_displays():
                    if not d["main"] and (
                        (d["width"], d["height"]) == (w, h)
                        or (d["width"], d["height"]) == (w // 2, h // 2)
                    ):
                        self.display_id = d["id"]
                        points = (d["width"], d["height"])
                        break
        if points:
            self.width, self.height = points
        json_px = (
            int(info.get("pixels_wide") or 0),
            int(info.get("pixels_high") or 0),
        )
        if pixels is None and json_px[0]:
            pixels = json_px
        ppi = (w / (mm_w / 25.4)) if mm_w else 0
        px_note = f"  framebuffer {pixels[0]}x{pixels[1]}" if pixels else ""
        print(
            f"Virtual display id={self.display_id} {self.width}x{self.height} "
            f"({self.cfg.orientation}, {self.cfg.scale}) — drag windows onto it."
        )
        print(
            f"  requested {w}x{h} points  physical {mm_w:.1f}×{mm_h:.1f} mm  "
            f"(~{ppi:.0f} ppi, {math.hypot(mm_w, mm_h) / 25.4:.1f}″ panel){px_note}"
        )
        if (self.width, self.height) != (w, h):
            print(
                f"WARNING: macOS point size is {self.width}x{self.height}, "
                f"expected {w}x{h} for {self.cfg.scale} mode.",
                file=sys.stderr,
            )
        else:
            print(
                f"  OK: layout size is {w}x{h} "
                + ("(75% easy-read)" if is_easy(self.cfg.scale) else "(native)")
            )
        return self.display_id

    def stop(self) -> None:
        proc = self.proc
        self.proc = None
        self.display_id = None
        if proc is None:
            time.sleep(0.2)
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=1)
            except Exception:
                pass
        # Let WindowServer drop the old display before we create another.
        time.sleep(0.45)


def _drain_pipe(stream) -> None:
    try:
        while True:
            line = stream.readline()
            if not line:
                return
            if isinstance(line, bytes):
                sys.stderr.write(line.decode("utf-8", "replace"))
            else:
                sys.stderr.write(line)
    except Exception:
        return


# ---------------------------------------------------------------------------
# Kindle SSH + TCP
# ---------------------------------------------------------------------------

REMOTE_EXT = "/mnt/us/extensions/kindlemonitor"


class Kindle:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._master = Path(f"/tmp/kindlemonitor-ssh-{os.getpid()}")
        self._tcp_ok = True

    def ssh_base(self, extra: Optional[list[str]] = None) -> list[str]:
        cmd = [
            "ssh",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "ConnectTimeout=8",
            "-o",
            "ControlMaster=no",
            "-p",
            str(self.cfg.port),
        ]
        if self.cfg.ssh_key:
            cmd.extend(
                [
                    "-i",
                    self.cfg.ssh_key,
                    "-o",
                    "IdentitiesOnly=yes",
                    "-o",
                    "PreferredAuthentications=publickey",
                ]
            )
        # Only bind to the USB gadget when talking to the USB Kindle IP.
        # Binding for Wi-Fi hosts (192.168.0.108) makes SSH "No route to host".
        if _is_usb_kindle_host(self.cfg.host):
            bind = usb_bind_ip()
            if bind:
                cmd.extend(["-o", f"BindAddress={bind}"])
        if extra:
            cmd.extend(extra)
        cmd.append(f"{self.cfg.user}@{self.cfg.host}")
        return cmd

    def ssh(self, remote: str, timeout: int = 20) -> subprocess.CompletedProcess:
        return subprocess.run(
            self._ssh_cmd_with_password(self.ssh_base() + [remote]),
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def _ssh_cmd_with_password(self, cmd: list[str]) -> list[str]:
        if self.cfg.ssh_key:
            return cmd
        if self.cfg.password:
            sshpass = shutil_which("sshpass")
            if sshpass:
                return [sshpass, "-p", self.cfg.password] + cmd
            print(
                "sshpass not found; SSH password login will fail from Finder.\n"
                "Install: brew install sshpass  (or add /opt/homebrew/bin to PATH)",
                file=sys.stderr,
            )
        return cmd

    def ping_tcp(self) -> bool:
        try:
            with _connect_kindle(self.cfg.host, self.cfg.frame_port, 2.0) as s:
                s.sendall(b"KM PING\n")
            return True
        except OSError:
            return False

    def send_tcp(self, payload: bytes, timeout: float = 4.0) -> bool:
        try:
            with _connect_kindle(self.cfg.host, self.cfg.frame_port, timeout) as s:
                s.sendall(payload)
            return True
        except OSError:
            return False

    def host_reachable(self, timeout: float = 1.5) -> bool:
        try:
            with _connect_kindle(self.cfg.host, self.cfg.port, timeout):
                return True
        except OSError:
            return False

    def ssh_auth_ok(self) -> tuple[bool, str]:
        """Actually log in. TCP open is not enough (wrong password looks 'up')."""
        try:
            r = self.ssh("echo kindlemonitor-auth", timeout=12)
        except Exception as exc:
            return False, str(exc)
        out = ((r.stdout or "") + (r.stderr or "")).strip()
        if r.returncode == 0 and "kindlemonitor-auth" in (r.stdout or ""):
            return True, ""
        return False, out or f"ssh exit {r.returncode}"

    def reset_mux(self) -> None:
        try:
            subprocess.run(
                self.ssh_base(["-O", "exit"]) + [":"],
                capture_output=True,
                timeout=3,
            )
        except Exception:
            pass
        try:
            self._master.unlink(missing_ok=True)
        except Exception:
            pass

    def send_frame(self, png: bytes) -> bool:
        # Wi-Fi: SSH file drop is reliable. TCP :9100 often binds IPv6-only on the Kindle.
        if not _is_usb_kindle_host(self.cfg.host):
            if self._send_frame_ssh(png):
                self._tcp_ok = False
                return True
            return False
        header = f"KM FRAME {len(png)}\n".encode("ascii")
        if self._tcp_ok and self.send_tcp(header + png, timeout=1.0):
            return True
        self._tcp_ok = False
        if not self.host_reachable():
            return False
        return self._send_frame_ssh(png)

    def _send_frame_ssh(self, png: bytes) -> bool:
        remote = (
            f"mkdir -p {REMOTE_EXT}/run && "
            f"cat > {REMOTE_EXT}/run/frame.png.tmp && "
            f"mv {REMOTE_EXT}/run/frame.png.tmp {REMOTE_EXT}/run/frame.png"
        )
        p = subprocess.Popen(
            self._ssh_cmd_with_password(self.ssh_base() + [remote]),
            stdin=subprocess.PIPE,
        )
        assert p.stdin
        try:
            p.stdin.write(png)
            p.stdin.close()
            return p.wait(timeout=8) == 0
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
            return False

    def brightness(self, value: int) -> None:
        value = max(self.cfg.brightness_min, min(self.cfg.brightness_max, value))
        if self._tcp_ok and self.send_tcp(f"KM BRIGHT {value}\n".encode("ascii")):
            return
        r = self.ssh(f"{REMOTE_EXT}/bin/brightness.sh set {value}")
        if r.returncode != 0:
            self.ssh(
                f"lipc-set-prop com.lab126.powerd flIntensity {value}"
            )

    def quit_home(self) -> None:
        self.ssh(
            f"rm -f /var/tmp/kindlemonitor.run; "
            f"killall loop.sh viewer.sh nc watchdog.sh 2>/dev/null; "
            f"{REMOTE_EXT}/bin/display.sh stop",
            timeout=40,
        )

    def start_display(self) -> bool:
        remote = (
            f"killall nc viewer.sh watchdog.sh loop.sh 2>/dev/null; "
            f"rm -f /var/tmp/kindlemonitor.run; "
            f"mkdir -p {REMOTE_EXT}/run; "
            f"touch /var/tmp/kindlemonitor.run; "
            f"setsid /bin/sh {REMOTE_EXT}/bin/loop.sh </dev/null >/dev/null 2>&1 & "
            f"echo LOOP_OK"
        )
        r = self.ssh(remote, timeout=15)
        out = ((r.stdout or "") + (r.stderr or "")).strip()
        if r.returncode != 0 or "LOOP_OK" not in (r.stdout or ""):
            print(
                "Could not start Kindle frame loop over SSH.\n"
                f"{out}",
                file=sys.stderr,
            )
            return False
        print("Kindle frame loop started (SSH PNG drop, no TCP).")
        self._tcp_ok = False
        return True

    def close(self) -> None:
        return


def shutil_which(name: str) -> Optional[str]:
    from shutil import which

    found = which(name)
    if found:
        return found
    for p in (
        f"/opt/homebrew/bin/{name}",
        f"/usr/local/bin/{name}",
        str(Path.home() / f".local/bin/{name}"),
    ):
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def candidate_hosts(cfg: Optional[Config] = None) -> list[str]:
    out: list[str] = []
    if cfg is not None:
        for h in (cfg.host, *cfg.extra_hosts):
            if h and h not in out:
                out.append(h)
    for h in DEFAULT_HOSTS:
        if h not in out:
            out.append(h)
    return out


def ssh_port_open(host: str, port: int = 22, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def pick_kindle_host(cfg: Config) -> Optional[str]:
    gadget = find_usb_gadget_iface()
    for host in candidate_hosts(cfg):
        if _is_usb_kindle_host(host) and not gadget:
            continue
        print(f"Trying SSH {host}:{cfg.port}…")
        if ssh_port_open(host, cfg.port):
            return host
    return None


def discover(hosts: tuple[str, ...] = DEFAULT_HOSTS) -> Optional[str]:
    for host in hosts:
        if ssh_port_open(host, 22):
            return host
    return None


# ---------------------------------------------------------------------------
# USB gadget reconnect (NEVER touch Wi-Fi en0)
# ---------------------------------------------------------------------------

_USB_HINTS = ("usb", "rndis", "cdc", "gadget", "ncm", "eem", "kindle", "android")
_WIFI_HINTS = ("wi-fi", "wifi", "airport", "wlan")
_PRIV_HINT_PRINTED = {"flag": False}


def _never_touch_iface(ifc: str) -> bool:
    if not ifc:
        return True
    if ifc == WIFI_IFACE:
        return True
    prefixes = ("lo", "awdl", "llw", "utun", "bridge", "gif", "stf", "anpi", "ap")
    return ifc.startswith(prefixes)


def _is_wifi_port(port_name: str, device: str) -> bool:
    if device == WIFI_IFACE:
        return True
    n = (port_name or "").lower()
    return any(h in n for h in _WIFI_HINTS)


def _run_priv(argv: list[str], timeout: int = 8) -> subprocess.CompletedProcess:
    """Try passwordless sudo, then the command as-is."""
    try:
        r = subprocess.run(
            ["sudo", "-n", *argv],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if r.returncode == 0:
            return r
    except Exception:
        pass
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)


def _parse_hardware_ports() -> list[dict]:
    try:
        out = subprocess.check_output(
            ["networksetup", "-listallhardwareports"],
            text=True,
            timeout=5,
        )
    except Exception:
        return []
    ports: list[dict] = []
    cur: dict = {}
    for line in out.splitlines():
        if line.startswith("Hardware Port:"):
            if cur:
                ports.append(cur)
            cur = {"port": line.split(":", 1)[1].strip()}
        elif line.startswith("Device:") and cur is not None:
            cur["device"] = line.split(":", 1)[1].strip()
    if cur:
        ports.append(cur)
    return ports


def _iface_info(ifc: str) -> tuple[str, list[str]]:
    """Return (status, ipv4 addrs)."""
    try:
        out = subprocess.check_output(["ifconfig", ifc], text=True, timeout=3)
    except Exception:
        return ("gone", [])
    status = "inactive"
    addrs = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("status:"):
            status = line.split()[-1]
        elif line.startswith("inet "):
            addrs.append(line.split()[1])
    return (status, addrs)


def find_usb_gadget_iface() -> Optional[str]:
    """Find the Kindle USB RNDIS/CDC iface. Never returns en0."""
    ports = {p.get("device"): p for p in _parse_hardware_ports() if p.get("device")}
    scored: list[tuple[int, str]] = []
    seen = set()

    def consider(dev: str, port_name: str) -> None:
        if not dev or dev in seen or _never_touch_iface(dev) or _is_wifi_port(port_name, dev):
            return
        seen.add(dev)
        status, addrs = _iface_info(dev)
        if status == "gone":
            return
        score = 0
        lname = (port_name or "").lower()
        if any(h in lname for h in _USB_HINTS):
            score += 60
        if USB_HOST_IP in addrs:
            score += 50
        if any(a.startswith("192.168.15.") for a in addrs):
            score += 15
        if status == "active":
            score += 10
        if status == "active" and not addrs:
            score += 30
        if score:
            scored.append((score, dev))

    for dev, p in ports.items():
        consider(dev, p.get("port") or "")

    try:
        names = subprocess.check_output(["ifconfig", "-l"], text=True, timeout=3).split()
    except Exception:
        names = []
    for dev in names:
        if dev.startswith("en") and dev not in seen:
            consider(dev, ports.get(dev, {}).get("port") or "")

    if not scored:
        return None
    scored.sort(reverse=True)
    return scored[0][1]


def _ensure_usb_ip(ifc: str) -> bool:
    if _never_touch_iface(ifc):
        print(f"REFUSING to configure {ifc} (Wi-Fi / protected).", file=sys.stderr)
        return False
    status, addrs = _iface_info(ifc)
    if USB_HOST_IP in addrs:
        return True
    r = _run_priv(["ifconfig", ifc, USB_HOST_IP, "netmask", USB_NETMASK])
    if r.returncode != 0:
        if not _PRIV_HINT_PRINTED["flag"]:
            _PRIV_HINT_PRINTED["flag"] = True
            err = (r.stderr or r.stdout or "").strip()
            print(
                f"Need admin to assign {USB_HOST_IP} on USB iface {ifc} (not {WIFI_IFACE}).\n"
                f"  sudo ifconfig {ifc} {USB_HOST_IP} netmask {USB_NETMASK}\n"
                f"  sudo route -n add -host {KINDLE_IP} -interface {ifc}\n"
                f"{err}",
                file=sys.stderr,
            )
        return False
    print(f"USB gadget {ifc} → {USB_HOST_IP}/{USB_NETMASK} (Wi-Fi {WIFI_IFACE} untouched)")
    return True


def _route_iface_for_host(host: str) -> Optional[str]:
    try:
        out = subprocess.check_output(
            ["route", "-n", "get", host], text=True, timeout=3
        )
    except Exception:
        return None
    for line in out.splitlines():
        if "interface:" in line:
            return line.split()[-1]
    return None


def _ensure_kindle_host_route(ifc: str) -> None:
    if _never_touch_iface(ifc):
        return
    current = _route_iface_for_host(KINDLE_IP)
    if current == ifc:
        return
    _run_priv(["route", "-n", "delete", "-host", KINDLE_IP])
    r = _run_priv(["route", "-n", "add", "-host", KINDLE_IP, "-interface", ifc])
    if r.returncode == 0:
        print(f"Route {KINDLE_IP} → USB {ifc} (was {current or 'none'})")
    elif not _PRIV_HINT_PRINTED["flag"]:
        _PRIV_HINT_PRINTED["flag"] = True
        print(
            f"Need admin for host route via USB {ifc}:\n"
            f"  sudo route -n add -host {KINDLE_IP} -interface {ifc}",
            file=sys.stderr,
        )


def usb_bind_ip() -> Optional[str]:
    """Local IPv4 on the USB gadget iface, if present. Never en0."""
    ifc = find_usb_gadget_iface()
    if not ifc or _never_touch_iface(ifc):
        return None
    _status, addrs = _iface_info(ifc)
    if USB_HOST_IP in addrs:
        return USB_HOST_IP
    return addrs[0] if addrs else None


def _is_usb_kindle_host(host: str) -> bool:
    return host == KINDLE_IP or host.startswith("192.168.15.")


def _connect_kindle(host: str, port: int, timeout: float):
    """TCP connect. Bind USB source only for the USB Kindle address."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    if _is_usb_kindle_host(host):
        src = usb_bind_ip()
        if src:
            try:
                sock.bind((src, 0))
            except OSError:
                pass
    try:
        sock.connect((host, port))
        return sock
    except Exception:
        sock.close()
        raise


def _start_or_ping(cfg: Config, kindle: "Kindle", *, announce: bool) -> bool:
    kindle.cfg = cfg
    kindle.reset_mux()
    ok, err = kindle.ssh_auth_ok()
    if not ok:
        if announce and err:
            low = err.lower()
            if "permission denied" in low:
                print(
                    f"SSH reached {cfg.user}@{cfg.host} but the password/key was rejected.\n"
                    f"{err}",
                    file=sys.stderr,
                )
            else:
                print(f"SSH {cfg.user}@{cfg.host} failed: {err}", file=sys.stderr)
        return False
    if announce:
        print(f"SSH {cfg.user}@{cfg.host} is up; starting extra-display…")
    if not kindle.start_display():
        return False
    if kindle.ping_tcp():
        kindle._tcp_ok = True
    return True


def recover_kindle_link(cfg: Config, kindle: "Kindle", *, announce: bool = True) -> bool:
    """Find Kindle over Wi-Fi or USB, then start the viewer. Never touches en0."""
    found = pick_kindle_host(cfg)
    if found:
        if found != cfg.host and announce:
            print(f"Kindle SSH at {found}")
        cfg.host = found
        if _start_or_ping(cfg, kindle, announce=announce):
            return True

    ifc = find_usb_gadget_iface()
    if not ifc:
        if announce:
            print(
                "Waiting for Kindle SSH (Wi-Fi or USB RNDIS, will not touch en0)…",
                file=sys.stderr,
            )
        return False
    if not _ensure_usb_ip(ifc):
        return False
    _ensure_kindle_host_route(ifc)
    if not ssh_port_open(KINDLE_IP, cfg.port, timeout=1.5):
        if announce:
            print(
                f"USB {ifc} is up, but the Kindle is not answering SSH at {KINDLE_IP}.\n"
                f"USBNetLite often kills Wi-Fi SSH in this mode. On the Kindle:\n"
                f"  KUAL → USBNetLite → turn USB networking OFF (keep Wi-Fi SSH on),\n"
                f"  unplug USB-C, then reopen Kindle Display.",
                file=sys.stderr,
            )
        return False
    cfg.host = KINDLE_IP
    return _start_or_ping(cfg, kindle, announce=announce)


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

HELP = """
Keys (this window, then type a command + Enter):
  1          NATIVE panel pixels (sharp 1:1)
  2          easy-read (75% pixels, larger macOS UI — same physical size)
  d          toggle native ↔ easy-read (rebuilds the virtual display)
  o          toggle landscape / portrait (rebuilds the virtual display)
  q          quit extra-display mode, return Kindle to Home, exit
  +  -       brightness up / down
  b N        set brightness 0-24
  f          force next frame as a full GC16 flash (via Kindle FLASH_EVERY)
  h          help
  Ctrl-C     same as q
"""

FIFO_CMD = Path("/tmp/kindlemonitor.cmd")


def print_dpi_menu(cfg: Config) -> None:
    nw, nh = replace(cfg, scale="native").virtual_size()
    ew, eh = replace(cfg, scale="easy").virtual_size()
    panel_dpi = cfg.effective_dpi()
    easy_frac = cfg.easy_scale if cfg.easy_scale > 0 else EASY_SCALE
    easy_dpi = panel_dpi * easy_frac
    cur_n = "  <<< CURRENT" if cfg.scale == "native" else ""
    cur_e = "  <<< CURRENT" if is_easy(cfg.scale) else ""
    print()
    print("################################################################")
    print("#                                                              #")
    print("#   KINDLE EXTRA DISPLAY — CHOOSE PIXEL DENSITY                #")
    print("#                                                              #")
    print(f"#   panel {cfg.panel_width}×{cfg.panel_height}  {panel_dpi:.0f} ppi  {cfg.diagonal_inches:.1f}″")
    print(f"#   [ 1 ]  Native     {nw:>4}×{nh:<4}  ~{panel_dpi:.0f} ppi{cur_n:<12}#")
    print(f"#   [ 2 ]  Easy-read  {ew:>4}×{eh:<4}  ~{easy_dpi:.0f} ppi{cur_e:<12}#")
    print("#                                                              #")
    print("#   Type 1 or 2 and Enter anytime — switches without a full    #")
    print("#   restart.  CLI:  --easy-read  /  --native                   #")
    print("#   Other Kindles: --model pw5  or  panel_width/dpi in config  #")
    print("#                                                              #")
    print("################################################################")
    print()
    if FIFO_CMD.exists() and not sys.stdin.isatty():
        print(f"  From another terminal:  echo 2 > {FIFO_CMD}   (75% easy-read)")
        print(f"                          echo 1 > {FIFO_CMD}   (native)")
        print()


def mode_status_line(cfg: Config, vdisp: Optional["VirtualDisplay"] = None) -> str:
    w, h = cfg.virtual_size()
    actual = ""
    if vdisp is not None and vdisp.width and vdisp.height:
        actual = f"  live {vdisp.width}×{vdisp.height}"
        if (vdisp.width, vdisp.height) != (w, h):
            actual += "  (MISMATCH)"
    label = "75% easy-read" if is_easy(cfg.scale) else "native"
    return f"{cfg.orientation}  {label}  virtual {w}×{h}{actual}"


def try_run_control_window(
    *,
    status_fn,
    bright_fn,
    on_command,
    should_stop,
) -> bool:
    """Floating Native / 75% easy-read panel. Returns False if AppKit cannot run."""
    try:
        import objc  # noqa: F401  — required so NSObject subclasses register
        from AppKit import (
            NSApplication,
            NSApplicationActivationPolicyRegular,
            NSBackingStoreBuffered,
            NSButton,
            NSFloatingWindowLevel,
            NSFont,
            NSTextField,
            NSWindow,
            NSWindowStyleMaskClosable,
            NSWindowStyleMaskMiniaturizable,
            NSWindowStyleMaskTitled,
        )
        from Foundation import NSMakeRect, NSObject, NSTimer
    except ImportError as exc:
        print(f"Control window skipped ({exc}). Use keys 1 / 2 in this terminal.")
        return False

    class KMPanelController(NSObject):
        def native_(self, _sender):
            self._on_command("1")

        def easy_(self, _sender):
            self._on_command("2")

        def orient_(self, _sender):
            self._on_command("o")

        def brighter_(self, _sender):
            self._on_command("+")

        def dimmer_(self, _sender):
            self._on_command("-")

        def quit_(self, _sender):
            self._on_command("q")

        def poll_(self, _timer):
            try:
                self._status.setStringValue_(self._status_fn())
                self._bright.setStringValue_(f"brightness {self._bright_fn()}")
            except Exception:
                pass
            if self._should_stop():
                NSApplication.sharedApplication().stop_(None)

        def windowWillClose_(self, _notification):
            self._on_command("q")

    try:
        app = NSApplication.sharedApplication()
        app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
        controller = KMPanelController.alloc().init()
        controller._on_command = on_command
        controller._status_fn = status_fn
        controller._bright_fn = bright_fn
        controller._should_stop = should_stop

        style = (
            NSWindowStyleMaskTitled
            | NSWindowStyleMaskClosable
            | NSWindowStyleMaskMiniaturizable
        )
        window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(80, 80, 520, 250),
            style,
            NSBackingStoreBuffered,
            False,
        )
        window.setTitle_("Kindle Monitor — extra display")
        window.setLevel_(NSFloatingWindowLevel)
        window.setReleasedWhenClosed_(False)

        def label(rect, text, size=13, bold=False):
            lab = NSTextField.alloc().initWithFrame_(rect)
            lab.setBezeled_(False)
            lab.setDrawsBackground_(False)
            lab.setEditable_(False)
            lab.setSelectable_(False)
            lab.setStringValue_(text)
            font = (
                NSFont.boldSystemFontOfSize_(size)
                if bold
                else NSFont.systemFontOfSize_(size)
            )
            lab.setFont_(font)
            window.contentView().addSubview_(lab)
            return lab

        def button(rect, title, action):
            btn = NSButton.alloc().initWithFrame_(rect)
            btn.setTitle_(title)
            btn.setBezelStyle_(1)
            btn.setTarget_(controller)
            btn.setAction_(action)
            window.contentView().addSubview_(btn)
            return btn

        label(NSMakeRect(20, 208, 480, 22), "Pixel density (easy-read = larger Mac text)", 13, True)
        controller._status = label(NSMakeRect(20, 180, 480, 22), status_fn(), 12)
        button(NSMakeRect(20, 124, 230, 44), "1  Native (panel pixels)", "native:")
        button(NSMakeRect(270, 124, 230, 44), "2  Easy-read (larger UI)", "easy:")
        button(NSMakeRect(20, 74, 230, 36), "Landscape / Portrait", "orient:")
        button(NSMakeRect(270, 74, 70, 36), "−", "dimmer:")
        controller._bright = label(NSMakeRect(348, 80, 80, 24), f"brightness {bright_fn()}", 11)
        button(NSMakeRect(430, 74, 70, 36), "+", "brighter:")
        button(NSMakeRect(20, 20, 480, 36), "Quit extra display (Kindle Home)", "quit:")

        window.setDelegate_(controller)
        window.makeKeyAndOrderFront_(None)
        app.activateIgnoringOtherApps_(True)
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            0.25, controller, "poll:", None, True
        )
        print("Control window: Native / 75% easy-read buttons (also keys 1 and 2).")
        app.run()
        return True
    except Exception as exc:
        print(f"Control window skipped ({exc}). Use keys 1 / 2 in this terminal.")
        return False


def run_stream(cfg: Config) -> int:
    kindle = Kindle(cfg)
    vdisp = VirtualDisplay(cfg)
    stop = {"flag": False}
    bright = {"n": cfg.brightness}
    pending_rebuild = {"flag": False}
    gui_up = {"flag": False}
    size_warned = {"flag": False}
    lock = threading.Lock()

    def shutdown(*_a):
        stop["flag"] = True
        try:
            from AppKit import NSApplication

            NSApplication.sharedApplication().stop_(None)
        except Exception:
            pass

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    print(
        f"{cfg.model or 'Kindle'}  panel {cfg.panel_width}x{cfg.panel_height}  "
        f"{cfg.effective_dpi():.0f} ppi  host {cfg.user}@{cfg.host}"
    )
    print_dpi_menu(cfg)
    print(
        f"Starting extra-display mode: {mode_status_line(cfg)}"
    )
    print("Creating virtual display (stays up across USB unplug)…")
    vdisp.start()
    print("Cursor: composited onto every frame (high-contrast pointer).")
    print(f"Starting Kindle loop over SSH as {cfg.user}@{cfg.host}…")
    if not kindle.start_display():
        print(
            "SSH worked from the launcher, but starting the Kindle loop failed.\n"
            "Keep USB unplugged. Do not use KUAL Start extra display.",
            file=sys.stderr,
        )
        vdisp.stop()
        return 1
    kindle.brightness(bright["n"])
    print(HELP)
    print("Drag windows onto the “Kindle …” display, then wait for the first frame.")

    def apply_command(cmd: str) -> None:
        cmd = (cmd or "").strip()
        if not cmd:
            return
        if cmd in ("q", "quit", "exit"):
            stop["flag"] = True
            shutdown()
            return
        if cmd in ("h", "help", "?"):
            print_dpi_menu(cfg)
            print(HELP)
            return
        if cmd in ("o", "orientation"):
            with lock:
                cfg.orientation = (
                    "portrait" if cfg.orientation == "landscape" else "landscape"
                )
                pending_rebuild["flag"] = True
            print(f"orientation → {cfg.orientation} (rebuilding virtual display)")
            print_dpi_menu(cfg)
            return
        if cmd in ("1", "native"):
            with lock:
                if cfg.scale == "native":
                    print(f"already native {cfg.virtual_size()[0]}×{cfg.virtual_size()[1]}")
                    return
                cfg.scale = "native"
                pending_rebuild["flag"] = True
            print(f"scale → native {cfg.virtual_size()[0]}×{cfg.virtual_size()[1]} (rebuilding)")
            print_dpi_menu(cfg)
            return
        if cmd in ("2", "easy", "easy-read", "75", "75%", "half", "half-dpi", "halfdpi"):
            with lock:
                if is_easy(cfg.scale):
                    print(f"already 75% easy-read {cfg.virtual_size()[0]}×{cfg.virtual_size()[1]}")
                    return
                cfg.scale = "easy"
                pending_rebuild["flag"] = True
            print(f"scale → 75% easy-read {cfg.virtual_size()[0]}×{cfg.virtual_size()[1]} (rebuilding)")
            print_dpi_menu(cfg)
            return
        if cmd in ("d", "dpi", "scale"):
            with lock:
                cfg.scale = "native" if is_easy(cfg.scale) else "easy"
                pending_rebuild["flag"] = True
            print(f"scale → {cfg.scale} {cfg.virtual_size()[0]}×{cfg.virtual_size()[1]} (rebuilding)")
            print_dpi_menu(cfg)
            return
        if cmd in ("+", "="):
            bright["n"] = min(cfg.brightness_max, bright["n"] + 2)
            kindle.brightness(bright["n"])
            print(f"brightness {bright['n']}")
            return
        if cmd == "-":
            bright["n"] = max(cfg.brightness_min, bright["n"] - 2)
            kindle.brightness(bright["n"])
            print(f"brightness {bright['n']}")
            return
        if cmd.startswith("b ") or cmd.startswith("brightness "):
            try:
                bright["n"] = int(cmd.split()[-1])
                kindle.brightness(bright["n"])
                print(f"brightness {bright['n']}")
            except ValueError:
                print("usage: b 0-24")
            return
        if cmd == "f":
            print("next frames continue; Kindle flashes every FLASH_EVERY")
            return
        print(f"unknown command {cmd!r}  (h for help)")

    def stdin_loop():
        while not stop["flag"]:
            r, _, _ = select.select([sys.stdin], [], [], 0.25)
            if not r:
                continue
            line = sys.stdin.readline()
            if line == "":
                if gui_up["flag"]:
                    return
                stop["flag"] = True
                return
            apply_command(line.strip())

    threading.Thread(target=stdin_loop, daemon=True).start()

    def capture_loop():
        interval = 1.0 / max(cfg.fps, 0.2)
        n = 0
        send_fails = 0
        capture_fails = 0
        last_recover_print = 0.0
        while not stop["flag"]:
            if pending_rebuild["flag"]:
                with lock:
                    pending_rebuild["flag"] = False
                print(f"Rebuilding virtual display ({mode_status_line(cfg)})…")
                vdisp.stop()
                vdisp.cfg = cfg
                try:
                    vdisp.start()
                    size_warned["flag"] = False
                    want = cfg.virtual_size()
                    got = (vdisp.width, vdisp.height)
                    if got != want:
                        print(
                            f"ERROR: virtual display is {got[0]}x{got[1]}, "
                            f"wanted {want[0]}x{want[1]} for {cfg.scale}.",
                            file=sys.stderr,
                        )
                    else:
                        print(
                            f"Virtual display ready: {got[0]}x{got[1]}  {cfg.scale}"
                        )
                except Exception as exc:
                    print(f"rebuild failed: {exc}", file=sys.stderr)
            t0 = time.time()
            try:
                if vdisp.display_id is None:
                    time.sleep(0.2)
                    continue
                img = capture_display(vdisp.display_id)
                capture_fails = 0
                want = cfg.virtual_size()
                if img.size != want and not size_warned["flag"]:
                    size_warned["flag"] = True
                    print(
                        f"WARNING: captured {img.size[0]}x{img.size[1]}, "
                        f"expected virtual {want[0]}x{want[1]} ({cfg.scale})",
                        file=sys.stderr,
                    )
                img, cursor_on = composite_cursor(img, vdisp.display_id, cfg.scale)
                frame = prepare_frame(img, cfg)
                blob = png_bytes(frame)
                ok = kindle.send_frame(blob)
                if not ok:
                    send_fails += 1
                    now = time.time()
                    if now - last_recover_print > 3:
                        print(
                            "Kindle link dropped — recovering USB gadget "
                            f"(not {WIFI_IFACE})…",
                            file=sys.stderr,
                        )
                        last_recover_print = now
                    recover_kindle_link(cfg, kindle, announce=send_fails <= 2)
                    time.sleep(min(2.0, 0.4 * send_fails))
                    continue
                send_fails = 0
                n += 1
                if n == 1 or n % 10 == 0:
                    print(
                        f"frame {n}  {len(blob)} bytes  "
                        f"{'tcp' if kindle._tcp_ok else 'ssh'}  "
                        f"{'ok' if ok else 'FAIL'}  "
                        f"cursor={'yes' if cursor_on else 'off-display'}  "
                        f"{cfg.scale} {img.size[0]}x{img.size[1]}"
                    )
            except Exception as exc:
                print(f"frame error: {exc}", file=sys.stderr)
                capture_fails += 1
                if capture_fails >= 3:
                    print("Recreating virtual display after capture failures…")
                    try:
                        vdisp.stop()
                        vdisp.cfg = cfg
                        vdisp.start()
                        size_warned["flag"] = False
                    except Exception as exc2:
                        print(f"vdisplay recreate: {exc2}", file=sys.stderr)
                    capture_fails = 0
                recover_kindle_link(cfg, kindle, announce=False)
            dt = time.time() - t0
            time.sleep(max(0.0, interval - dt))

    stream_thread = threading.Thread(target=capture_loop, daemon=True)
    stream_thread.start()
    try:
        gui_up["flag"] = True
        ran_gui = try_run_control_window(
            status_fn=lambda: mode_status_line(cfg, vdisp),
            bright_fn=lambda: bright["n"],
            on_command=apply_command,
            should_stop=lambda: stop["flag"],
        )
        gui_up["flag"] = False
        if not ran_gui:
            while not stop["flag"]:
                stream_thread.join(timeout=0.5)
    finally:
        stop["flag"] = True
        print("Returning Kindle to Home…")
        try:
            kindle.quit_home()
        except Exception as exc:
            print(f"quit_home: {exc}", file=sys.stderr)
        vdisp.stop()
        kindle.close()
        stream_thread.join(timeout=3)
    return 0


def cmd_brightness(cfg: Config, value: Optional[int], delta: Optional[int]) -> int:
    k = Kindle(cfg)
    if value is not None:
        k.brightness(value)
        print(value)
        return 0
    if delta:
        # Read current if possible, else use config default.
        r = k.ssh(f"{REMOTE_EXT}/bin/brightness.sh get")
        try:
            cur = int((r.stdout or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            cur = cfg.brightness
        k.brightness(cur + delta)
        print(cur + delta)
        return 0
    r = k.ssh(f"{REMOTE_EXT}/bin/brightness.sh get")
    sys.stdout.write(r.stdout)
    return r.returncode


def cmd_quit(cfg: Config) -> int:
    k = Kindle(cfg)
    k.quit_home()
    print("Kindle returning to Home.")
    return 0


def cmd_list_displays() -> int:
    rows = list_displays()
    if not rows:
        print("No displays (install pyobjc, or grant Screen Recording).")
        return 1
    for d in rows:
        tag = " main" if d["main"] else ""
        print(f"{d['id']:10d}  {d['width']}x{d['height']}  +{d['x']}+{d['y']}{tag}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=(
            "Use a jailbroken Kindle as an extra macOS display. "
            "Default panel is Kindle 11th gen (2022) 1072×1448 at 300 ppi; "
            "override with --model or panel_width / dpi in config.toml."
        )
    )
    p.add_argument("--config", type=Path, help="Path to config.toml")
    p.add_argument("--host", help="Kindle IP (USB default 192.168.15.244)")
    p.add_argument("--user", help="SSH user (default root)")
    p.add_argument("--ssh-key", help="SSH private key path")
    p.add_argument(
        "--model",
        help="Kindle preset (kindle-11, pw5, pw12, oasis-3, scribe, …). See: models",
    )
    p.add_argument("--panel-width", type=int, help="Portrait framebuffer width in pixels")
    p.add_argument("--panel-height", type=int, help="Portrait framebuffer height in pixels")
    p.add_argument(
        "--dpi",
        type=float,
        help="Kindle panel ppi (default 300). Sets the virtual display's physical size",
    )
    p.add_argument(
        "--diagonal",
        type=float,
        dest="diagonal_inches",
        help="Panel diagonal in inches (alternative to --dpi)",
    )
    p.add_argument(
        "--orientation",
        choices=("landscape", "portrait"),
        help="Extra-display orientation (default landscape)",
    )
    p.add_argument(
        "--scale",
        choices=("native", "easy", "75", "half"),
        help="native = sharp 1:1; easy/75 = 75%% easy-read (larger macOS UI)",
    )
    p.add_argument(
        "--easy-read",
        action="store_true",
        dest="easy_read",
        help="Easy-read: virtual display at 75%% of panel pixels, scaled up to the panel",
    )
    p.add_argument(
        "--half-dpi",
        action="store_true",
        dest="easy_read",
        help="Deprecated alias for --easy-read (75%% of panel pixels, not 50%%)",
    )
    p.add_argument(
        "--native",
        action="store_true",
        help="Force native 1:1 Kindle pixels (overrides config scale=easy)",
    )
    p.add_argument("--portrait", action="store_true", help="Shortcut for --orientation portrait")
    p.add_argument("--display-id", type=int, help="Use an existing display instead of creating one")
    p.add_argument("--fps", type=float, help="Target frames per second (e-ink, keep low)")
    p.add_argument(
        "--dither",
        choices=("floyd", "atkinson", "ordered", "none"),
        help="Dither method",
    )
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("run", help="Create extra display and stream (default)")
    b = sub.add_parser("brightness", help="Get or set Kindle front-light (0-24)")
    b.add_argument("value", nargs="?", type=int)
    b.add_argument("--up", action="store_true")
    b.add_argument("--down", action="store_true")
    sub.add_parser("quit", help="Stop extra-display mode and return to Kindle Home")
    sub.add_parser("discover", help="Probe configured hosts for SSH")
    sub.add_parser("list-displays", help="List macOS displays")
    sub.add_parser("models", help="List known Kindle panel presets")
    return p


def apply_flags(cfg: Config, args: argparse.Namespace) -> Config:
    cfg = replace(cfg)
    if args.host:
        cfg.host = args.host
    if args.user:
        cfg.user = args.user
    if args.ssh_key:
        cfg.ssh_key = args.ssh_key
    if getattr(args, "model", None):
        if not resolve_model_key(args.model):
            print(
                f"Unknown model {args.model!r}; keeping panel "
                f"{cfg.panel_width}x{cfg.panel_height}. See: models",
                file=sys.stderr,
            )
        apply_kindle_model(cfg, args.model)
    if getattr(args, "panel_width", None):
        cfg.panel_width = int(args.panel_width)
    if getattr(args, "panel_height", None):
        cfg.panel_height = int(args.panel_height)
    if getattr(args, "dpi", None):
        cfg.dpi = float(args.dpi)
        cfg.diagonal_inches = math.hypot(cfg.panel_width, cfg.panel_height) / cfg.dpi
    if getattr(args, "diagonal_inches", None):
        cfg.diagonal_inches = float(args.diagonal_inches)
        if not getattr(args, "dpi", None):
            cfg.dpi = math.hypot(cfg.panel_width, cfg.panel_height) / cfg.diagonal_inches
    if args.orientation:
        cfg.orientation = args.orientation
    if args.portrait:
        cfg.orientation = "portrait"
    if args.scale:
        cfg.scale = normalize_scale(args.scale)
    if getattr(args, "native", False):
        cfg.scale = "native"
    if getattr(args, "easy_read", False):
        cfg.scale = "easy"
    if args.display_id is not None:
        cfg.display_id = args.display_id
    if args.fps:
        cfg.fps = args.fps
    if args.dither:
        cfg.dither = args.dither
    return cfg


def cmd_models() -> int:
    print(f"{'key':<14} {'panel':<14} {'ppi':>4}  {'in':>4}  name")
    for key, spec in KINDLE_MODELS.items():
        print(
            f"{key:<14} {spec['panel_width']}×{spec['panel_height']:<9} "
            f"{spec['dpi']:>4}  {spec['diagonal_inches']:>4.1f}  {spec['name']}"
        )
    print()
    print("Example:  python3 mac/kindle_display.py --model pw5")
    print("Or in config.toml:  model = \"pw5\"")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    cfg = apply_flags(cfg, args)
    cmd = args.cmd or "run"
    if cmd == "run":
        return run_stream(cfg)
    if cmd == "brightness":
        delta = 2 if args.up else (-2 if args.down else None)
        return cmd_brightness(cfg, args.value, delta)
    if cmd == "quit":
        return cmd_quit(cfg)
    if cmd == "discover":
        host = pick_kindle_host(cfg) or discover(tuple(candidate_hosts(cfg)))
        if host:
            print(host)
            return 0
        print(
            "No Kindle SSH on configured hosts "
            f"({', '.join(candidate_hosts(cfg))}). Enable USBNetLite / Wi-Fi SSH."
        )
        return 1
    if cmd == "list-displays":
        return cmd_list_displays()
    if cmd == "models":
        return cmd_models()
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
