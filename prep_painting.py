#!/usr/bin/env python3
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from fractions import Fraction
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, filedialog, messagebox

IS_WINDOWS = sys.platform == "win32"
ALT_MASK = 0x20000 if IS_WINDOWS else 0x8  # Tk event.state bit for Alt (on Windows 0x8 is Num Lock)
# Fine (1/4 px) steps: Ctrl, or Alt. Windows doesn't pass Alt+key to Tk 9 at all (it is the menu key there).
FINE_MASK = ALT_MASK | 0x4
# Tk 9 on Windows reports some keysyms as the character ('+') instead of the name ('plus')
_KEY_NAMES = {"+": "plus", "=": "equal", "-": "minus", "_": "underscore", ".": "period"}

def keyname(e):
    """e.keysym, with Tk 9's character keysyms ('+', '-') mapped to the usual names ('plus', 'minus')."""
    return _KEY_NAMES.get(e.keysym, e.keysym)

if IS_WINDOWS:
    # Without this, Windows stretches the window on 125%/150% displays: blurry, and screen pixels
    # no longer match projector pixels. Per-monitor aware (2), else system aware (older Windows).
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()
    except (ImportError, AttributeError, OSError):
        pass

def _missing_package(what):
    fix = ("Run:  py -m pip install --upgrade pillow\n(or double-click run_windows.bat)" if IS_WINDOWS
           else "Run:  sudo apt install python3-pil python3-pil.imagetk\n(or ./install_tools.sh)")
    _r = tk.Tk()
    _r.withdraw()
    messagebox.showerror("Missing package", f"{what} is not installed.\n\n{fix}")
    raise SystemExit(1)

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError
except ImportError:
    _missing_package("Pillow (PIL)")
try:
    from PIL import ImageTk
except ImportError:  # on Debian/Ubuntu ImageTk is a separate package
    _missing_package("PIL ImageTk")

PROJ_W, PROJ_H = 1920, 1080
BOX_H = 600  # Base height in pixels inside the 1920x1080 frame (when not using exact size)
MARGIN = 20  # Room around the canvas box for the alignment border and ticks
CAL_BAR_PX = 1000  # Length of the ruler in the calibration image
_CONFIG_DIR = (os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "artprojector") if IS_WINDOWS
               else os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "artprojector"))
CONFIG_PATH = os.path.join(_CONFIG_DIR, "settings.json")

PRESETS = {
    "11 x 14 in": (11.0, 14.0),
    "18 x 24 in": (18.0, 24.0),
    "8 x 10 in": (8.0, 10.0),
    "9 x 12 in": (9.0, 12.0),
    "12 x 16 in": (12.0, 16.0),
    "16 x 20 in": (16.0, 20.0),
    "24 x 36 in": (24.0, 36.0),
    "Custom size...": None,
}

ZOOM_MIN, ZOOM_MAX = 0.25, 2.0

def fit_zoom(src_size, target_w, target_h):
    """The zoom (below 1) at which the whole photo fits inside the canvas."""
    sw, sh = src_size
    r = target_w / target_h
    return max(ZOOM_MIN, min(sw / r / sh, sh * r / sw))

def crop_size(src_size, target_w, target_h, zoom=1.0):
    """(cw, ch): the part of the photo, in photo pixels, that covers the canvas at this zoom."""
    sw, sh = src_size
    r = target_w / target_h
    base_cw, base_ch = (sh * r, sh) if sw / sh > r else (sw, sw / r)
    return base_cw / zoom, base_ch / zoom

def crop_with_shift(src_img, target_w, target_h, pan_x=0.0, pan_y=0.0, zoom=1.0, off_x=0.0, off_y=0.0):
    """The photo framed for a target_w x target_h canvas.

    zoom 1 fills the canvas (cropping what sticks out), above 1 zooms in. Below 1 the photo is smaller than
    the canvas and the rest is black (transparent for an RGBA photo): pan then moves the photo on the canvas.
    off_x, off_y: an extra move of the photo (fractions of the canvas, + = right / down) beyond what pan
    allows, e.g. past the canvas edge, leaving bare canvas on the other side.
    """
    sw, sh = src_img.size
    target_ratio = target_w / target_h
    src_ratio = sw / sh

    if src_ratio > target_ratio:
        base_ch = sh
        base_cw = sh * target_ratio
    else:
        base_cw = sw
        base_ch = sw / target_ratio

    cw = base_cw / zoom
    ch = base_ch / zoom
    slack_x = sw - cw  # negative: the canvas is wider than the photo (zoomed out)
    slack_y = sh - ch

    left = (slack_x / 2.0) * (1.0 + pan_x) - off_x * cw
    top = (slack_y / 2.0) * (1.0 + pan_y) - off_y * ch
    eps = 1e-6
    if left >= -eps and top >= -eps and left + cw <= sw + eps and top + ch <= sh + eps:
        # Inside the photo: resize straight from the fractional box, so sub-pixel moves (1/4 px nudges) show
        box = (max(left, 0.0), max(top, 0.0), min(left + cw, float(sw)), min(top + ch, float(sh)))
        return src_img.resize((target_w, target_h), Image.Resampling.LANCZOS, box=box)
    cropped = src_img.crop((left, top, left + cw, top + ch))  # beyond the photo: black / transparent
    return cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)

def parse_inches(text):
    """Inches as typed on a tape measure: 12, 12.5, 3/16, 12 3/16, 12-3/16 (optional trailing " or in)."""
    t = re.sub(r'\s*(in|inch|inches|")\s*$', "", text.strip().lower())
    m = re.fullmatch(r"(?:(\d+(?:\.\d*)?)(?:\s+|\s*-\s*)(?=\d+/))?(\d+(?:\.\d*)?|\.\d+)(?:/(\d+))?", t)
    if not m:
        raise ValueError(f"not a length: {text!r}")
    whole, num, den = m.groups()
    if den is None:
        value = Fraction(num)
    elif "." in num or int(den) == 0:
        raise ValueError(f"not a length: {text!r}")
    else:
        value = Fraction(int(num), int(den))
    return float(value + Fraction(whole or 0))

def load_config():
    try:
        with open(CONFIG_PATH) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

def save_config(cfg):
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg, f, indent=2)
    except OSError:
        pass  # remembering the setting is a convenience only

def box_size(rw, rh, ppi=None):
    """Canvas box in projector pixels: exact (ppi given) or fitted to BOX_H."""
    if ppi:
        return int(round(rw * ppi)), int(round(rh * ppi))
    box_h = BOX_H
    box_w = int(round(box_h * (rw / rh)))
    if box_w > PROJ_W - 200:
        box_w = PROJ_W - 200
        box_h = int(round(box_w * (rh / rw)))
    return box_w, box_h

def box_fits(box_w, box_h):
    return box_w <= PROJ_W - 2 * MARGIN and box_h <= PROJ_H - 2 * MARGIN

def make_calibration_image():
    """Black 1920x1080 frame with a 1000 px ruler to measure on the wall/canvas."""
    img = Image.new("RGB", (PROJ_W, PROJ_H), (0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, PROJ_W - 1, PROJ_H - 1], outline=(90, 90, 90), width=4)  # projected frame edge
    font = ImageFont.load_default(size=36)
    x0 = (PROJ_W - CAL_BAR_PX) // 2
    x1 = x0 + CAL_BAR_PX
    y = PROJ_H // 2
    d.line([(x0, y), (x1, y)], fill=(255, 255, 255), width=5)
    for i in range(11):
        x = x0 + i * CAL_BAR_PX // 10  # first tick at x0, last at x0 + 1000: centres exactly 1000 px apart
        tick = 60 if i in (0, 10) else (40 if i == 5 else 22)
        d.line([(x, y - tick), (x, y + tick)], fill=(255, 255, 255), width=3)
    d.text((PROJ_W // 2, y - 140), "Measure from the first to the last tick", fill=(255, 255, 255), font=font, anchor="mm")
    d.text((PROJ_W // 2, y + 130), "Enter that length (inches) as 'Measured ruler' in the app.", fill=(200, 200, 200), font=font, anchor="mm")
    d.text((PROJ_W // 2, y + 185), "Keep the projector at this distance when painting.", fill=(200, 200, 200), font=font, anchor="mm")
    return img

def solve_linear(a, b):
    """Solve a x = b (small dense system) by Gauss-Jordan elimination with partial pivoting."""
    n = len(b)
    m = [list(row) + [bv] for row, bv in zip(a, b)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        if abs(m[p][c]) < 1e-12:
            raise ValueError("degenerate corners")
        m[c], m[p] = m[p], m[c]
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                m[r] = [rv - f * cv for rv, cv in zip(m[r], m[c])]
    return [m[r][n] / m[r][r] for r in range(n)]

def perspective_coeffs(out_pts, in_pts):
    """PIL PERSPECTIVE data: maps each output pixel (x, y) to an input pixel, given 4 point pairs."""
    rows, rhs = [], []
    for (x, y), (u, v) in zip(out_pts, in_pts):
        rows.append([x, y, 1, 0, 0, 0, -x * u, -y * u])
        rhs.append(u)
        rows.append([0, 0, 0, x, y, 1, -x * v, -y * v])
        rhs.append(v)
    return solve_linear(rows, rhs)

def quad_is_valid(pts):
    """True if the 4 points (top-left, top-right, bottom-right, bottom-left) form a convex, clockwise quad."""
    for i in range(4):
        (ax, ay), (bx, by), (cx, cy) = pts[i], pts[(i + 1) % 4], pts[(i + 2) % 4]
        if (bx - ax) * (cy - by) - (by - ay) * (cx - bx) <= 0:
            return False
    return True

def same_dims(a, b):
    """Same canvas (width, height) in inches, orientation included."""
    return bool(a and b) and abs(a[0] - b[0]) < 1e-6 and abs(a[1] - b[1]) < 1e-6

def default_corners(rw, rh):
    """Starting corners: the fitted (non-exact) box, centred."""
    bw, bh = box_size(rw, rh)
    x0, y0 = (PROJ_W - bw) / 2, (PROJ_H - bh) / 2
    return [[x0, y0], [x0 + bw, y0], [x0 + bw, y0 + bh], [x0, y0 + bh]]

def _draw_marks(draw, pts, mids=None):
    """Green outline along the canvas edges plus outward ticks where the canvas centre lines meet each edge.

    mids: those 4 points (top, right, bottom, left); defaults to the edges' plain midpoints.
    """
    green = (0, 255, 0)
    ring = [tuple(p) for p in pts] + [tuple(pts[0])]
    draw.line(ring, fill=green, width=3, joint="curve")
    cx = sum(p[0] for p in pts) / 4
    cy = sum(p[1] for p in pts) / 4
    for i in range(4):
        (ax, ay), (bx, by) = pts[i], pts[(i + 1) % 4]
        mx, my = mids[i] if mids else ((ax + bx) / 2, (ay + by) / 2)
        nx, ny = by - ay, ax - bx  # perpendicular to the edge
        length = (nx * nx + ny * ny) ** 0.5 or 1.0
        if nx * (mx - cx) + ny * (my - cy) < 0:  # point it away from the centre
            nx, ny = -nx, -ny
        draw.line([(mx, my), (mx + 18 * nx / length, my + 18 * ny / length)], fill=green, width=3)

def render_outputs(src, dims, pan_x=0.0, pan_y=0.0, zoom=1.0, ppi=None, corners=None, off_x=0.0, off_y=0.0):
    """(align, paint) 1920x1080 images.

    corners (4 projector-pixel points, TL TR BR BL): the image is perspective-warped onto them (keystone).
    Otherwise the canvas box is centred, exact size if ppi is given.
    """
    rw, rh = dims
    if corners:
        top = ((corners[1][0] - corners[0][0]) ** 2 + (corners[1][1] - corners[0][1]) ** 2) ** 0.5
        bottom = ((corners[2][0] - corners[3][0]) ** 2 + (corners[2][1] - corners[3][1]) ** 2) ** 0.5
        left = ((corners[3][0] - corners[0][0]) ** 2 + (corners[3][1] - corners[0][1]) ** 2) ** 0.5
        right = ((corners[2][0] - corners[1][0]) ** 2 + (corners[2][1] - corners[1][1]) ** 2) ** 0.5
        s = max(max(top, bottom) / rw, max(left, right) / rh)  # source as detailed as the widest projected edge
        tw, th = max(1, round(rw * s)), max(1, round(rh * s))
        fitted = crop_with_shift(src, tw, th, pan_x, pan_y, zoom, off_x, off_y)
        coeffs = perspective_coeffs(corners, [(0, 0), (tw, 0), (tw, th), (0, th)])
        paint = fitted.transform((PROJ_W, PROJ_H), Image.Transform.PERSPECTIVE, coeffs,
                                 Image.Resampling.BICUBIC, fillcolor=(0, 0, 0))
        # Canvas centre lines meet the edges at the warped midpoints of the source edges, not the plain midpoints
        a, b, c, d, e, f, g, h = perspective_coeffs([(0, 0), (tw, 0), (tw, th), (0, th)], corners)
        warp = lambda u, v: ((a * u + b * v + c) / (g * u + h * v + 1), (d * u + e * v + f) / (g * u + h * v + 1))
        mids = [warp(tw / 2, 0), warp(tw, th / 2), warp(tw / 2, th), warp(0, th / 2)]
        align = paint.copy()
        _draw_marks(ImageDraw.Draw(align), corners, mids)
        return align, paint

    box_w, box_h = box_size(rw, rh, ppi)
    x0 = (PROJ_W - box_w) // 2
    y0 = (PROJ_H - box_h) // 2
    x1 = x0 + box_w
    y1 = y0 + box_h

    paint = Image.new("RGB", (PROJ_W, PROJ_H), (0, 0, 0))
    paint.paste(crop_with_shift(src, box_w, box_h, pan_x, pan_y, zoom, off_x, off_y), (x0, y0))

    align = paint.copy()
    draw = ImageDraw.Draw(align)
    green = (0, 255, 0)
    draw.rectangle([x0 - 2, y0 - 2, x1 + 1, y1 + 1], outline=green, width=3)
    mx, my = (x0 + x1) // 2, (y0 + y1) // 2
    draw.line([(mx, y0 - 18), (mx, y0)], fill=green, width=3)
    draw.line([(mx, y1), (mx, y1 + 18)], fill=green, width=3)
    draw.line([(x0 - 18, my), (x0, my)], fill=green, width=3)
    draw.line([(x1, my), (x1 + 18, my)], fill=green, width=3)
    return align, paint

CORNER_NAMES = ("Top-left", "Top-right", "Bottom-right", "Bottom-left")

def main_display(widget):
    """(x, y, width, height) of the main display, where the dialogs belong (not the projector).

    Windows reports the main display as "the screen". On Linux with two displays the screen is the whole
    extended desktop, so ask xrandr for the primary display (else the one under the mouse).
    """
    whole = (0, 0, widget.winfo_screenwidth(), widget.winfo_screenheight())
    if IS_WINDOWS or not shutil.which("xrandr"):
        return whole
    try:
        out = subprocess.run(["xrandr", "--listmonitors"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return whole
    mons = []  # lines like " 0: +*eDP-1 2880/290x1920/190+400+2160  eDP-1"
    for m in re.finditer(r"^\s*\d+:\s+\+?(\*?)\S+\s+(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)", out, re.M):
        primary, w, h, x, y = m.groups()
        mons.append((bool(primary), (int(x), int(y), int(w), int(h))))
    if len(mons) < 2:
        return whole
    for primary, geo in mons:
        if primary:
            return geo
    px, py = widget.winfo_pointerxy()
    for _p, (x, y, w, h) in mons:
        if x <= px < x + w and y <= py < y + h:
            return (x, y, w, h)
    return mons[0][1]

def projector_window_size(win):
    """Windowed size (16:9) before pressing F: 960x540 at 96 DPI, scaled up on high-DPI screens."""
    w = min(int(960 * ui_scale(win)), int(main_display(win)[2] * 0.8))
    return f"{w}x{w * 9 // 16}"

def calibrate_corners(parent, corners, image=None, framing=None):
    """Window for dragging 4 handles onto the canvas corners, shown full screen on the projector.

    Works in projector pixels (1920x1080). On a 16:9 screen the frame fills the window; on any other
    screen (e.g. a monitor used for a dry run) it is shown 1:1, centred. Returns the 4 points or None.
    image: the framed photo (canvas aspect). It is warped live onto the corners, so they can also be lined
    up with what is already painted (after a bump); Space hides/shows it.
    framing: optional {"move": f(dx, dy), "zoom": f(factor), "image": f() -> framed photo}, so the photo can be
    moved (drag away from the handles; dx, dy as fractions of the canvas) and zoomed (wheel, +/-) on the canvas.
    With framing, the photo is a 5th thing to select (5, P or Tab): arrows then move it instead of a handle.
    """
    PHOTO = 4  # st["sel"] value meaning "the photo" rather than a corner
    if not _base_font_sizes:  # normally done at startup by main()
        apply_text_size(parent, saved_text_size())
    win = tk.Toplevel(parent)
    win.title("Corner calibration: drag this window to the projector, then press F")
    win.configure(bg="black")
    win.geometry(projector_window_size(win))
    cv = tk.Canvas(win, bg="black", highlightthickness=0, cursor="crosshair")
    cv.pack(fill="both", expand=True)
    pts = [list(map(float, p)) for p in corners]
    st = {"sel": 0, "drag": False, "help": True, "result": None, "full": False,
          "show_img": image is not None, "img_key": None, "tk_img": None, "image": image, "move": None}

    def view():
        w, h = max(cv.winfo_width(), 1), max(cv.winfo_height(), 1)
        s = min(w / PROJ_W, h / PROJ_H)
        if abs(w / h - PROJ_W / PROJ_H) > 0.01:
            s = min(s, 1.0)
        return s, (w - PROJ_W * s) / 2, (h - PROJ_H * s) / 2

    def to_screen(p):
        s, ox, oy = view()
        return ox + p[0] * s, oy + p[1] * s

    def to_proj(x, y):
        s, ox, oy = view()
        return [min(max((x - ox) / s, 0.0), PROJ_W - 1.0), min(max((y - oy) / s, 0.0), PROJ_H - 1.0)]

    def warped_image(scr, ok):
        """The photo warped onto the handles, in window pixels (cached while nothing changes)."""
        w, h = max(cv.winfo_width(), 1), max(cv.winfo_height(), 1)
        key = (tuple(map(tuple, pts)), w, h, id(st["image"]))
        if key != st["img_key"]:
            st["img_key"], st["tk_img"] = key, None
            if ok:
                iw, ih = st["image"].size
                coeffs = perspective_coeffs(scr, [(0, 0), (iw, 0), (iw, ih), (0, ih)])
                st["tk_img"] = ImageTk.PhotoImage(st["image"].transform(
                    (w, h), Image.Transform.PERSPECTIVE, coeffs, Image.Resampling.BILINEAR, fillcolor=(0, 0, 0)))
        return st["tk_img"]

    def redraw(_e=None):
        cv.delete("all")
        a = to_screen((0, 0))
        b = to_screen((PROJ_W, PROJ_H))
        cv.create_rectangle(*a, *b, outline="#555555")
        scr = [to_screen(p) for p in pts]
        ok = quad_is_valid(pts)
        photo = warped_image(scr, ok) if st["show_img"] else None
        if photo:
            cv.create_image(0, 0, image=photo, anchor="nw")
        photo_sel = st["sel"] == PHOTO
        cv.create_polygon(*[c for p in scr for c in p], fill="" if photo else "#1c1c1c",
                          outline="#ff3030" if not ok else "#ffd000" if photo_sel else "#ffffff",
                          width=2 if photo_sel else 1)
        for i in range(4 if not photo else 0):  # lines joining opposite edge midpoints: a quick check of the perspective
            p, q = scr[i], scr[(i + 1) % 4]
            r, t = scr[(i + 2) % 4], scr[(i + 3) % 4]
            if i < 2:
                cv.create_line((p[0] + q[0]) / 2, (p[1] + q[1]) / 2, (r[0] + t[0]) / 2, (r[1] + t[1]) / 2, fill="#404040")
        cx = sum(p[0] for p in scr) / 4
        cy = sum(p[1] for p in scr) / 4
        for i, (x, y) in enumerate(scr):
            col = "#ffd000" if i == st["sel"] else "#ffffff"
            cv.create_oval(x - 14, y - 14, x + 14, y + 14, outline=col, width=2 if i == st["sel"] else 1)
            cv.create_line(x - 30, y, x + 31, y, fill=col)
            cv.create_line(x, y - 30, x, y + 31, fill=col)
            dx, dy = (x - cx), (y - cy)
            n = (dx * dx + dy * dy) ** 0.5 or 1.0
            cv.create_text(x + 56 * dx / n, y + 56 * dy / n, text=str(i + 1), fill=col, font="HandleFont")
        if st["help"]:
            if photo_sel:
                status = "Photo selected (yellow outline): arrows move it, = and - zoom it"
                if "state" in framing:
                    fs = framing["state"]()
                    status += f"    zoom {fs['zoom']:.3f}"
                    if any(abs(o) > 1e-9 for o in fs.get("off", ())):
                        status += "    (moved past the canvas edge)"
            else:
                p = pts[st["sel"]]
                status = f"{CORNER_NAMES[st['sel']]}: {p[0]:g}, {p[1]:g}"
            lines = [
                "Drag this window onto the projector, then press F for full screen.",
                "Drag each numbered handle onto the matching canvas corner (1 = top-left, clockwise).",
                "Arrow keys nudge the yellow one 1 px (Shift: 10 px, Ctrl: 1/4 px). "
                + ("Tab, 1-4 or 5/P (photo) picks one." if framing else "Tab or 1-4 picks a handle."),
                *(["Space = photo on/off: line it up with what is already painted."] if image is not None else []),
                *(["Move the photo: drag away from the handles (it can go past the canvas edge).",
                   "Zoom it: mouse wheel (5%), or = and - by 1 px at the edges (Shift: 10 px, Ctrl: 1/4 px)."]
                  if framing else []),
                "Enter = save    Esc = cancel    H = hide this text",
                status + ("" if ok else "    (corners are crossed or out of order)"),
            ]
            cv.create_text(cx, cy, text="\n".join(lines), fill="#bbbbbb", justify="center", font="OverlayFont",
                           width=max(200, cv.winfo_width() - 40))  # wrap to the window

    def nearest(x, y):
        d = [((sx - x) ** 2 + (sy - y) ** 2) for sx, sy in (to_screen(p) for p in pts)]
        i = min(range(4), key=d.__getitem__)
        return i, d[i] ** 0.5

    def new_framing():
        st["image"] = framing["image"]()
        st["show_img"] = True
        redraw()

    def on_press(e):
        i, dist = nearest(e.x, e.y)
        st["drag"] = dist < 80
        st["move"] = (e.x, e.y) if not st["drag"] and framing and quad_is_valid(pts) else None
        st["sel"] = PHOTO if st["move"] else i
        redraw()

    def canvas_size_proj():
        """The canvas width and height in projector pixels (mean of opposite edges of the corner quad)."""
        d = lambda a, b: ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
        return (d(pts[0], pts[1]) + d(pts[3], pts[2])) / 2, (d(pts[0], pts[3]) + d(pts[1], pts[2])) / 2

    def on_motion(e):
        if st["drag"]:
            pts[st["sel"]] = [round(v * 4) / 4 for v in to_proj(e.x, e.y)]  # 1/4 px, like Ctrl+arrow
            redraw()
        elif st["move"]:
            scr = [to_screen(p) for p in pts]
            cw = ((scr[1][0] - scr[0][0]) + (scr[2][0] - scr[3][0])) / 2  # canvas size on screen
            ch = ((scr[3][1] - scr[0][1]) + (scr[2][1] - scr[1][1])) / 2
            x, y = st["move"]
            if cw > 1 and ch > 1 and (abs(e.x - x) >= 2 or abs(e.y - y) >= 2):
                framing["move"]((e.x - x) / cw, (e.y - y) / ch)
                st["move"] = (e.x, e.y)
                new_framing()

    def on_release(_e):
        st["drag"], st["move"] = False, None

    def on_wheel(e):
        if framing:
            framing["zoom"](1.05 if (e.num == 4 or getattr(e, "delta", 0) > 0) else 1 / 1.05)
            new_framing()

    def on_key(e):
        k = keyname(e)
        step = 0.25 if e.state & FINE_MASK else 10 if e.state & 0x1 else 1
        moves = {"Left": (-step, 0), "Right": (step, 0), "Up": (0, -step), "Down": (0, step)}
        if k in moves and st["sel"] == PHOTO:
            cw, ch = canvas_size_proj()
            if cw > 1 and ch > 1 and quad_is_valid(pts):
                dx, dy = moves[k]
                framing["move"](dx / cw, dy / ch)  # projector px -> fractions of the canvas
                new_framing()
            return "break"
        elif k in moves:
            p = pts[st["sel"]]
            dx, dy = moves[k]
            pts[st["sel"]] = [round(min(max(p[0] + dx, 0.0), PROJ_W - 1.0), 2),
                              round(min(max(p[1] + dy, 0.0), PROJ_H - 1.0), 2)]
        elif k in ("Tab", "ISO_Left_Tab"):  # Shift+Tab: ISO_Left_Tab on Linux, Tab + Shift on Windows
            back = k == "ISO_Left_Tab" or e.state & 0x1
            st["sel"] = (st["sel"] + (-1 if back else 1)) % (5 if framing else 4)
        elif k in ("1", "2", "3", "4"):
            st["sel"] = int(k) - 1
        elif framing and (k in ("5", "KP_5") or k.lower() == "p"):
            st["sel"] = PHOTO
        elif k.lower() == "f" or k == "F11":
            st["full"] = not st["full"]
            win.attributes("-fullscreen", st["full"])
        elif k.lower() == "h":
            st["help"] = not st["help"]
        elif k == "space" and image is not None:
            st["show_img"] = not st["show_img"]
        elif k in ("plus", "equal", "KP_Add", "minus", "underscore", "KP_Subtract") and framing:
            # Like the arrows: the photo grows / shrinks by `step` projector px at the canvas's left and right
            # edges (1 px, Shift 10, Ctrl 1/4). On a US keyboard + is Shift+=, so = is 1 px and + is 10 px.
            cw, _ch = canvas_size_proj()
            f = 1 + 2 * step / cw if cw > 1 and quad_is_valid(pts) else 1.01
            framing["zoom"](1 / f if k in ("minus", "underscore", "KP_Subtract") else f)
            new_framing()
            return "break"
        elif k in ("Return", "KP_Enter"):
            if not quad_is_valid(pts):
                messagebox.showerror("Corners", "The corners are crossed or out of order.\n\n"
                                     "1 = top-left, 2 = top-right, 3 = bottom-right, 4 = bottom-left.", parent=win)
                return "break"
            st["result"] = [[round(x, 2), round(y, 2)] for x, y in pts]  # 2 places keeps 1/4 px nudges
            win.destroy()
            return "break"
        elif k == "Escape":
            win.destroy()
            return "break"
        else:
            return None
        redraw()
        return "break"  # keep Tab from moving keyboard focus

    cv.bind("<Configure>", redraw)
    cv.bind("<ButtonPress-1>", on_press)
    cv.bind("<B1-Motion>", on_motion)
    cv.bind("<ButtonRelease-1>", on_release)
    for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        cv.bind(ev, on_wheel)
    win.bind("<KeyPress>", on_key)
    win.wait_visibility()
    win.grab_set()
    win.focus_force()
    parent.wait_window(win)
    return st["result"]

def show_on_projector(parent, images, start="paint"):
    """Full-screen viewer for the projector computer. images: {"align": img, "paint": img}, 1920x1080.

    Press F on the projector for full screen: the frame is then shown 1:1 (16:9 screen) with nothing else
    on it. A / P switch between the alignment and painting images. Space blanks the projection (black) and
    brings it back, to check the painting without the projected light; B and "." do the same (the blank
    button on presentation remotes). Esc leaves full screen, then closes.
    """
    win = tk.Toplevel(parent)
    win.title("Projector view: drag this window to the projector, then press F")
    win.configure(bg="black")
    win.geometry(projector_window_size(win))
    cv = tk.Canvas(win, bg="black", highlightthickness=0)
    cv.pack(fill="both", expand=True)
    st = {"which": start if start in images else next(iter(images)), "full": False, "cache": {}, "blank": False}

    def redraw(_e=None):
        w, h = max(cv.winfo_width(), 1), max(cv.winfo_height(), 1)
        s = min(w / PROJ_W, h / PROJ_H)
        if abs(w / h - PROJ_W / PROJ_H) > 0.01:
            s = min(s, 1.0)  # not a 16:9 screen (e.g. a monitor for a dry run): 1:1, centred
        dw, dh = max(1, round(PROJ_W * s)), max(1, round(PROJ_H * s))
        key = (st["which"], dw, dh)
        if key not in st["cache"]:
            img = images[st["which"]]
            if img.size != (dw, dh):
                img = img.resize((dw, dh), Image.Resampling.LANCZOS)
            st["cache"] = {key: ImageTk.PhotoImage(img)}  # keep only the current one
        cv.delete("all")
        if not st["blank"]:
            cv.create_image(w // 2, h // 2, image=st["cache"][key])
        if not st["full"]:  # never draw help text on the canvas being painted
            names = {"align": "ALIGN (green border)", "paint": "PAINT"}
            keys = "   ".join(f"{k[0].upper()} = {names[k].split()[0].lower()}" for k in images)
            cv.create_text(w // 2, 18, fill="#bbbbbb", font="TkDefaultFont",
                           text=("Image OFF (Space to show).   " if st["blank"] else f"Showing {names[st['which']]}.   ")
                                + f"Drag to the projector, press F for full screen.   {keys}   Space = off/on   Esc = close")
        cv.configure(cursor="none" if st["full"] else "")

    def on_key(e):
        k = keyname(e).lower()
        if k in ("space", "b", "period"):
            st["blank"] = not st["blank"]
        elif k == "a" and "align" in images:
            st["which"], st["blank"] = "align", False
        elif k == "p" and "paint" in images:
            st["which"], st["blank"] = "paint", False
        elif k in ("f", "f11"):
            st["full"] = not st["full"]
            win.attributes("-fullscreen", st["full"])
        elif k == "escape":
            if st["full"]:
                st["full"] = False
                win.attributes("-fullscreen", False)
            else:
                win.destroy()
                return
        else:
            return
        redraw()

    cv.bind("<Configure>", redraw)
    win.bind("<KeyPress>", on_key)
    win.bind("<Double-Button-1>", lambda _e: on_key(type("E", (), {"keysym": "f"})()))
    win.wait_visibility()
    win.focus_force()
    parent.wait_window(win)

class _CameraReader:
    """Reads frames on a background thread, so the window never waits for the camera."""

    def __init__(self, cv2, index):
        api = cv2.CAP_DSHOW if IS_WINDOWS else cv2.CAP_V4L2 if sys.platform.startswith("linux") else cv2.CAP_ANY
        cap = cv2.VideoCapture(index, api)
        if not cap.isOpened():
            cap.release()
            raise OSError(f"camera {index} not found")
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))  # HD at full frame rate over USB
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        frame = None
        for _ in range(20):  # some cameras need a moment before the first frame
            ok, frame = cap.read()
            if ok:
                break
            time.sleep(0.1)
        else:
            cap.release()
            raise OSError(f"camera {index} gives no picture")
        self.cap, self.frame, self.count, self.running = cap, frame, 1, True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while self.running:
            ok, frame = self.cap.read()
            if ok:
                self.frame, self.count = frame, self.count + 1
            else:
                time.sleep(0.05)

    def close(self):
        self.running = False
        self.thread.join(timeout=1.0)
        self.cap.release()

MAX_CAMERAS = 6  # camera numbers probed where the system can't list them (Windows, macOS)

def list_cameras(cv2):
    """[(opencv index, name)] of the cameras to offer, names made unique.

    Linux lists each camera's capture device with its name (skipping the extra metadata devices);
    elsewhere the numbers that open are offered as "Camera 1", "Camera 2", ...
    """
    cams = []
    sysfs = "/sys/class/video4linux"
    if sys.platform.startswith("linux") and os.path.isdir(sysfs):
        for d in os.listdir(sysfs):
            m = re.fullmatch(r"video(\d+)", d)
            try:
                with open(os.path.join(sysfs, d, "index")) as f:
                    first_node = int(f.read()) == 0
                with open(os.path.join(sysfs, d, "name")) as f:
                    name = f.read().strip()
            except (OSError, ValueError):
                continue
            # Names are cut at 31 characters, often as "<product>: <product again>": keep the readable part
            head, sep, tail = name.partition(":")
            if sep and (not tail.strip() or head.startswith(tail.strip())):
                name = head
            if m and first_node:
                cams.append((int(m.group(1)), name.strip() or d))
        cams.sort()
    else:
        api = cv2.CAP_DSHOW if IS_WINDOWS else cv2.CAP_ANY
        for i in range(MAX_CAMERAS):
            cap = cv2.VideoCapture(i, api)
            if cap.isOpened():
                cams.append((i, f"Camera {i + 1}"))
            cap.release()
    seen = {}
    for k, (i, name) in enumerate(cams):
        seen[name] = seen.get(name, 0) + 1
        if seen[name] > 1:
            cams[k] = (i, f"{name} ({seen[name]})")
    return cams

def trace_with_camera(parent, image, dims=None):
    """Projector-free tracing: live camera view of the canvas with the photo laid over it.

    The camera (a webcam or a phone used as a webcam) looks down at the canvas. Handles 1-4 go on the canvas
    corners as the camera sees them; the photo is warped onto them and blended in, so the screen shows the
    pencil and hand on top of the photo. image: the framed photo (canvas aspect). dims: canvas (width, height);
    each camera's corners are kept with the canvas they were set for, and start afresh for another one.
    """
    os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")  # no warnings for every camera number tried
    try:
        import cv2
        import numpy as np
    except ImportError:
        fix = ("Run:  py -m pip install opencv-python-headless" if IS_WINDOWS
               else "Run:  sudo apt install python3-opencv")
        messagebox.showerror("Trace with camera", "Camera tracing needs OpenCV, which is not installed.\n\n" + fix,
                             parent=parent)
        return
    if not _base_font_sizes:
        apply_text_size(parent, saved_text_size())
    saved = load_config().get("trace") or {}
    per_cam = saved.get("cams") if isinstance(saved.get("cams"), dict) else {}
    parent.configure(cursor="watch")
    parent.update_idletasks()
    cams = list_cameras(cv2)
    names = [n for _i, n in cams]

    def open_camera(start):
        """Open cams[start], or the next one that works. Returns (reader, position) or (None, None)."""
        for k in range(len(cams)):
            pos = (start + k) % len(cams)
            try:
                return _CameraReader(cv2, cams[pos][0]), pos
            except OSError:
                continue
        return None, None

    reader, cam = open_camera(names.index(saved["camera"]) if saved.get("camera") in names else 0)
    parent.configure(cursor="")
    if reader is None:
        messagebox.showerror("Trace with camera", "No camera found.\n\nPlug in a webcam, or connect a phone by USB "
                             "and choose its webcam mode (Android: USB options > Webcam).", parent=parent)
        return

    photo = np.asarray(image.convert("RGBA"))  # transparent where a zoomed-out photo leaves the canvas bare

    def quarter_turns(v):
        """Saved view turn as quarter turns clockwise, 0-3 (older settings saved True for 180 degrees)."""
        return 2 if v is True else v % 4 if isinstance(v, int) and not isinstance(v, bool) else 0

    def camera_setup(pos):
        """This camera's saved corners, frame size and view turn: (pts or None, fsize or None, rotate)."""
        c = per_cam.get(names[pos])
        if not isinstance(c, dict):
            return None, None, False
        if dims and not same_dims(c.get("dims"), dims):  # another canvas (or turned): set the corners again
            return None, None, quarter_turns(c.get("rotate"))
        try:
            p = [[float(x), float(y)] for x, y in c["corners"]]
            fs = tuple(int(v) for v in c["frame_size"])
            if len(p) == 4 and len(fs) == 2:
                return p, fs, quarter_turns(c.get("rotate"))
        except (KeyError, TypeError, ValueError):
            pass
        return None, None, quarter_turns(c.get("rotate"))

    pts, fsize, rotate = camera_setup(cam) if cams else (None, None, 0)
    st = {"cam": cam, "rotate": rotate, "show": True, "edit": pts is None, "help": True,
          "sel": 0, "drag": False, "full": False, "fsize": fsize, "shown": -1, "dirty": True, "warp_key": None,
          "warped": None, "mask": None, "tk_img": None, "img_item": None, "view": (1.0, 0.0, 0.0), "alive": True,
          # view: fit = zoomed to the paper while tracing; zoom/center = mouse-wheel zoom and drag (frame pixels)
          "fit": saved.get("fit", True) is not False, "zoom": 1.0, "center": None, "pan": None}
    opacity = tk.DoubleVar(value=min(max(float(saved.get("opacity", 0.5)), 0.0), 1.0))

    win = tk.Toplevel(parent)
    win.title("Trace with camera")
    win.configure(bg="black")
    S = ui_scale(win)
    win.geometry(f"{int(1100 * S)}x{int(700 * S)}")
    cv = tk.Canvas(win, bg="black", highlightthickness=0, cursor="crosshair")
    bar = ttk.Frame(win, padding=6)
    bar.pack(side="bottom", fill="x")
    cv.pack(fill="both", expand=True)

    def default_corners(fw, fh):
        """A rectangle with the photo's shape, filling 70% of the camera view."""
        ih, iw = photo.shape[:2]
        s = 0.7 * min(fw / iw, fh / ih)
        x0, y0 = (fw - iw * s) / 2, (fh - ih * s) / 2
        return [[x0, y0], [x0 + iw * s, y0], [x0 + iw * s, y0 + ih * s], [x0, y0 + ih * s]]

    def to_screen(p):
        s, ox, oy = st["view"]
        return ox + p[0] * s, oy + p[1] * s

    def to_frame(x, y):
        s, ox, oy = st["view"]
        fw, fh = st["fsize"]
        return [min(max((x - ox) / s, 0.0), fw - 1.0), min(max((y - oy) / s, 0.0), fh - 1.0)]

    def compose(frame):
        f = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        if st["rotate"]:
            f = cv2.rotate(f, (cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180, cv2.ROTATE_90_COUNTERCLOCKWISE)[st["rotate"] - 1])
        fh, fw = f.shape[:2]
        nonlocal pts
        if st["fsize"] != (fw, fh):  # new camera or resolution: keep the corners in the same place
            if pts is None or st["fsize"] is None:
                pts = default_corners(fw, fh)
            else:
                ow, oh = st["fsize"]
                pts = [[x * fw / ow, y * fh / oh] for x, y in pts]
            st["fsize"] = (fw, fh)
        a = opacity.get()
        if st["show"] and a > 0 and quad_is_valid(pts):
            key = (tuple(map(tuple, pts)), fw, fh)
            if key != st["warp_key"]:  # the photo only needs warping again when a corner moves
                ih, iw = photo.shape[:2]
                m = cv2.getPerspectiveTransform(np.float32([[0, 0], [iw, 0], [iw, ih], [0, ih]]), np.float32(pts))
                warped = cv2.warpPerspective(photo, m, (fw, fh), flags=cv2.INTER_LINEAR,
                                             borderMode=cv2.BORDER_REPLICATE)  # no dark seam at the edge
                inside = cv2.warpPerspective(np.full((ih, iw), 255, np.uint8), m, (fw, fh), flags=cv2.INTER_NEAREST)
                st["warped"] = np.ascontiguousarray(warped[..., :3])
                st["mask"] = ((inside > 0) & (warped[..., 3] > 127))[..., None]
                st["warp_key"] = key
            np.copyto(f, cv2.addWeighted(f, 1.0 - a, st["warped"], a, 0.0), where=st["mask"])
        return f

    def draw_overlay():
        cv.delete("ov")
        scr = [to_screen(p) for p in pts]
        if st["edit"]:
            ok = quad_is_valid(pts)
            cv.create_polygon(*[c for p in scr for c in p], fill="", outline="#ffffff" if ok else "#ff3030", tags="ov")
            cx, cy = sum(p[0] for p in scr) / 4, sum(p[1] for p in scr) / 4
            for i, (x, y) in enumerate(scr):
                col = "#ffd000" if i == st["sel"] else "#ffffff"
                cv.create_oval(x - 12, y - 12, x + 12, y + 12, outline=col, width=2, tags="ov")
                cv.create_line(x - 24, y, x + 25, y, fill=col, tags="ov")
                cv.create_line(x, y - 24, x, y + 25, fill=col, tags="ov")
                dx, dy = x - cx, y - cy
                n = (dx * dx + dy * dy) ** 0.5 or 1.0
                cv.create_text(x + 44 * dx / n, y + 44 * dy / n, text=str(i + 1), fill=col, font="HandleFont", tags="ov")
        if st["help"]:
            if st["edit"]:
                text = ("Point the camera at the canvas. Drag handles 1-4 onto the canvas corners "
                        "(1 = top-left, clockwise). Arrows nudge the yellow one (Shift: 10x), Tab or 1-4 picks one. "
                        "Mouse wheel zooms, right-drag moves.\n"
                        "Canvas sideways or upside down? R turns the view 90\u00b0.    C = done    H = hide this text")
            else:
                text = ("Mouse wheel = zoom, drag = move    Z = paper / whole view    Space = photo on/off    "
                        "+/- = see-through    C = corners    R = turn view    N = next camera    F = full screen    "
                        "H = hide this text    Esc = close")
            t = cv.create_text(cv.winfo_width() // 2, 12, text=text, fill="#ffffff", font="OverlayFont",
                               anchor="n", justify="center", width=max(200, cv.winfo_width() - 40), tags="ov")
            box = cv.bbox(t)
            r = cv.create_rectangle(box[0] - 8, box[1] - 4, box[2] + 8, box[3] + 4, fill="#000000",
                                    stipple="gray50" if not IS_WINDOWS else "", outline="", tags="ov")
            cv.tag_lower(r, t)

    def base_region(fw, fh):
        """The part of the camera picture to fit in the window before any wheel zoom: (x0, y0, x1, y1).

        While tracing, the paper (the corners plus a small margin); otherwise the whole picture.
        """
        if st["fit"] and not st["edit"] and pts and quad_is_valid(pts):
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            mx, my = 0.04 * (max(xs) - min(xs)), 0.04 * (max(ys) - min(ys))
            return (max(0.0, min(xs) - mx), max(0.0, min(ys) - my), min(fw, max(xs) + mx), min(fh, max(ys) + my))
        return (0.0, 0.0, fw, fh)

    def view_center(fw, fh):
        x0, y0, x1, y1 = base_region(fw, fh)
        return st["center"] or ((x0 + x1) / 2, (y0 + y1) / 2)

    def render():
        f = compose(reader.frame)
        fh, fw = f.shape[:2]
        w, h = max(cv.winfo_width(), 1), max(cv.winfo_height(), 1)
        x0, y0, x1, y1 = base_region(fw, fh)
        cx, cy = view_center(fw, fh)
        s = min(w / max(x1 - x0, 1.0), h / max(y1 - y0, 1.0)) * st["zoom"]
        ox, oy = w / 2 - cx * s, h / 2 - cy * s
        st["view"] = (s, ox, oy)
        # The part of the picture that lands in the window, scaled to screen pixels
        vx0, vy0 = max(0, int(-ox / s)), max(0, int(-oy / s))
        vx1, vy1 = min(fw, int((w - ox) / s) + 1), min(fh, int((h - oy) / s) + 1)
        if vx1 <= vx0 or vy1 <= vy0:
            cv.delete("img")
            st["tk_img"] = None
            draw_overlay()
            return
        f = f[vy0:vy1, vx0:vx1]
        dw, dh = max(1, round((vx1 - vx0) * s)), max(1, round((vy1 - vy0) * s))
        if (dw, dh) != (vx1 - vx0, vy1 - vy0):
            f = cv2.resize(f, (dw, dh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
        img = Image.fromarray(np.ascontiguousarray(f))
        if st["tk_img"] is not None and (st["tk_img"].width(), st["tk_img"].height()) == (dw, dh):
            st["tk_img"].paste(img)
        else:
            st["tk_img"] = ImageTk.PhotoImage(img)
            cv.delete("img")
            cv.create_image(0, 0, image=st["tk_img"], anchor="nw", tags="img")
            cv.tag_lower("img")
        cv.coords("img", round(ox + vx0 * s), round(oy + vy0 * s))
        draw_overlay()

    def reset_view():
        st["zoom"], st["center"] = 1.0, None
        st["dirty"] = True

    def zoom_at(x, y, factor):
        """Wheel zoom (1x-8x of the fitted view) keeping the point under the mouse in place."""
        if not st["fsize"]:
            return
        fw, fh = st["fsize"]
        z = min(max(st["zoom"] * factor, 1.0), 8.0)
        if z == st["zoom"]:
            return
        s, ox, oy = st["view"]
        px, py = (x - ox) / s, (y - oy) / s
        cx, cy = view_center(fw, fh)
        k = st["zoom"] / z
        st["zoom"] = z
        st["center"] = None if z == 1.0 else (min(max(px + (cx - px) * k, 0.0), fw), min(max(py + (cy - py) * k, 0.0), fh))
        st["dirty"] = True

    def start_pan(e):
        if st["fsize"]:
            st["pan"] = (e.x, e.y, view_center(*st["fsize"]))

    def do_pan(e):
        if st["pan"] and st["fsize"]:
            x, y, (cx, cy) = st["pan"]
            s = st["view"][0]
            fw, fh = st["fsize"]
            st["center"] = (min(max(cx - (e.x - x) / s, 0.0), fw), min(max(cy - (e.y - y) / s, 0.0), fh))
            st["dirty"] = True

    def tick():
        if not st["alive"]:
            return
        if reader.count != st["shown"] or st["dirty"]:
            st["shown"], st["dirty"] = reader.count, False
            render()
        win.after(15, tick)

    def refresh(_e=None):
        st["dirty"] = True

    def remember_camera():
        per_cam[names[st["cam"]]] = {
            "rotate": st["rotate"], "frame_size": list(st["fsize"]) if st["fsize"] else None,
            "dims": list(dims) if dims else None,
            "corners": [[round(x, 1), round(y, 1)] for x, y in pts] if pts and quad_is_valid(pts) else None}

    def switch_camera(pos=None):
        """Go to cams[pos], or the next camera if pos is None."""
        nonlocal reader, pts
        if pos is None:
            pos = (st["cam"] + 1) % len(cams)
        if pos == st["cam"] and pos is not None and reader.running:
            return
        remember_camera()
        reader.close()
        win.configure(cursor="watch")
        win.update_idletasks()
        new, got = open_camera(pos)
        win.configure(cursor="")
        if new is None:
            messagebox.showerror("Trace with camera", "No camera is working any more.", parent=win)
            reader.running = False
            close()
            return
        if got != pos:
            messagebox.showwarning("Trace with camera", f"{names[pos]} gives no picture; showing {names[got]}.",
                                   parent=win)
        reader, st["cam"], st["shown"] = new, got, -1
        pts, st["fsize"], st["rotate"] = camera_setup(got)
        st["edit"] = pts is None
        reset_view()
        camera_var.set(names[got])
        win.focus_force()

    def turn_view():
        """Turn the view 90 degrees clockwise (e.g. a phone mounted upright for a tall canvas).

        The handles follow the canvas, and handle 1 is the top-left one on the screen again.
        """
        st["rotate"] = (st["rotate"] + 1) % 4
        reset_view()
        if st["fsize"]:
            fw, fh = st["fsize"]
            # (x, y) -> (fh-1-y, x); what was bottom-left on the screen is now top-left
            pts[:] = [[fh - 1 - pts[(i + 3) % 4][1], pts[(i + 3) % 4][0]] for i in range(4)]
            st["fsize"] = (fh, fw)

    def set_opacity(v):
        opacity.set(round(min(max(v, 0.0), 1.0), 2))
        st["dirty"] = True

    def toggle(name):
        if name == "edit" and st["edit"] and not quad_is_valid(pts):
            messagebox.showerror("Corners", "The corners are crossed or out of order.\n\n"
                                 "1 = top-left, 2 = top-right, 3 = bottom-right, 4 = bottom-left.", parent=win)
            return
        st[name] = not st[name]
        if name in ("edit", "fit"):
            reset_view()
        if name == "full":
            win.attributes("-fullscreen", st["full"])
        st["dirty"] = True

    def close():
        if not st["alive"]:
            return
        st["alive"] = False
        if reader.running:
            reader.close()
        remember_camera()
        save_config(dict(load_config(), trace={"camera": names[st["cam"]], "opacity": round(opacity.get(), 2), "fit": st["fit"],
                                                 "cams": per_cam}))
        win.destroy()

    def nearest(x, y):
        d = [((sx - x) ** 2 + (sy - y) ** 2) for sx, sy in (to_screen(p) for p in pts)]
        i = min(range(4), key=d.__getitem__)
        return i, d[i] ** 0.5

    def on_press(e):
        if st["edit"] and pts:
            i, dist = nearest(e.x, e.y)
            st["sel"], st["drag"] = i, dist < 80
            st["dirty"] = True
        else:  # tracing: dragging moves the view
            start_pan(e)

    def on_motion(e):
        if st["drag"]:
            pts[st["sel"]] = to_frame(e.x, e.y)
            st["dirty"] = True
        else:
            do_pan(e)

    def on_release(_e):
        st["drag"], st["pan"] = False, None

    def on_wheel(e):
        up = e.num == 4 or getattr(e, "delta", 0) > 0
        zoom_at(e.x, e.y, 1.25 if up else 1 / 1.25)

    def on_key(e):
        k = keyname(e)
        moves = {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}
        if k in moves and st["edit"] and pts:
            step = 10 if e.state & 0x1 else 1
            fw, fh = st["fsize"]
            p = pts[st["sel"]]
            pts[st["sel"]] = [min(max(p[0] + moves[k][0] * step, 0.0), fw - 1.0),
                              min(max(p[1] + moves[k][1] * step, 0.0), fh - 1.0)]
        elif k in ("Up", "Down"):
            set_opacity(opacity.get() + (0.1 if k == "Up" else -0.1))
        elif k in ("plus", "equal", "KP_Add", "minus", "KP_Subtract"):
            set_opacity(opacity.get() + (-0.1 if k in ("minus", "KP_Subtract") else 0.1))
        elif k in ("Tab", "ISO_Left_Tab") and st["edit"]:
            st["sel"] = (st["sel"] + (-1 if k == "ISO_Left_Tab" or e.state & 0x1 else 1)) % 4
        elif k in ("1", "2", "3", "4") and st["edit"]:
            st["sel"] = int(k) - 1
        elif k == "space":
            toggle("show")
        elif k.lower() == "c" or (k in ("Return", "KP_Enter") and st["edit"]):
            toggle("edit")
        elif k.lower() == "r":
            turn_view()
        elif k.lower() == "z":
            toggle("fit")
        elif k.lower() == "n":
            switch_camera()
        elif k.lower() == "h":
            toggle("help")
        elif k.lower() == "f" or k == "F11":
            toggle("full")
        elif k == "Escape":
            if st["full"]:
                toggle("full")
            else:
                close()
        else:
            return None
        st["dirty"] = True
        return "break"

    camera_var = tk.StringVar(value=names[cam])
    ttk.Label(bar, text="Camera:").pack(side="left", padx=(4, 6))
    cam_box = ttk.Combobox(bar, textvariable=camera_var, values=names, state="readonly",
                           width=max(12, min(32, max(len(n) for n in names))))
    cam_box.pack(side="left", padx=(0, 12))
    cam_box.bind("<<ComboboxSelected>>", lambda _e: switch_camera(names.index(camera_var.get())))
    ttk.Label(bar, text="See-through:").pack(side="left", padx=(4, 6))
    make_slider(bar, 0.0, 1.0, opacity, int(200 * S), lambda _v: refresh()).pack(side="left", padx=(0, 12))
    for text, cmd in (("Photo on/off (Space)", lambda: toggle("show")), ("Corners (C)", lambda: toggle("edit")),
                      ("Turn view (R)", lambda: (turn_view(), refresh())), ("Paper / whole (Z)", lambda: toggle("fit")),
                      ("Full screen (F)", lambda: toggle("full"))):
        b = make_button(bar, text, cmd, S)
        b.configure(takefocus=0)
        b.pack(side="left", padx=3)
    make_button(bar, "Close", close, S).pack(side="right", padx=3)

    cv.bind("<Configure>", refresh)
    cv.bind("<ButtonPress-1>", on_press)
    cv.bind("<B1-Motion>", on_motion)
    cv.bind("<ButtonRelease-1>", on_release)
    cv.bind("<ButtonPress-3>", start_pan)  # right-drag moves the view, also while setting corners
    cv.bind("<B3-Motion>", do_pan)
    cv.bind("<ButtonRelease-3>", on_release)
    cv.bind("<MouseWheel>", on_wheel)
    cv.bind("<Button-4>", on_wheel)
    cv.bind("<Button-5>", on_wheel)
    win.bind("<KeyPress>", on_key)
    win.protocol("WM_DELETE_WINDOW", close)
    win.wait_visibility()
    win.grab_set()
    win.focus_force()
    tick()
    parent.wait_window(win)

_OUTPUT_NAME = re.compile(r"^0[12]_(align|paint)_(.+)$")

def load_projector_pair(path):
    """If path is a 01_align_* / 02_paint_* file made by this tool, return ({"align": img, "paint": img}, which)."""
    folder, name = os.path.split(path)
    m = _OUTPUT_NAME.match(name)
    if not m:
        return None
    which, rest = m.groups()
    images = {}
    for kind, prefix in (("align", "01_align_"), ("paint", "02_paint_")):
        p = os.path.join(folder, prefix + rest)
        try:
            with Image.open(p) as im:
                if im.size == (PROJ_W, PROJ_H):
                    images[kind] = im.convert("RGB")
        except (OSError, UnidentifiedImageError):
            pass
    return (images, which) if which in images else None

IMAGE_PATTERNS = "*.jpg *.jpeg *.png *.webp *.bmp *.JPG *.JPEG *.PNG"

def _zenity(args):
    """Linux: the desktop's own file picker (follows system scaling, has recent files and bookmarks).
    Returns the chosen path, "" if cancelled, or None to fall back to Tk's picker."""
    if IS_WINDOWS or not shutil.which("zenity"):
        return None
    try:
        r = subprocess.run(["zenity", "--file-selection", *args], capture_output=True, text=True)
    except OSError:
        return None
    if r.returncode == 0:
        return r.stdout.strip()
    return "" if r.returncode == 1 else None  # 1 = cancelled

def ask_open_image(title):
    path = _zenity([f"--title={title}", f"--file-filter=Images | {IMAGE_PATTERNS}", "--file-filter=All files | *"])
    if path is None:
        path = filedialog.askopenfilename(title=title, filetypes=[("Image Files", IMAGE_PATTERNS)])
    return path

def ask_save_jpg(parent, title, initialdir, initialfile):
    path = _zenity(["--save", f"--title={title}", f"--filename={os.path.join(initialdir, initialfile)}",
                    "--file-filter=JPEG | *.jpg *.jpeg"])
    if path is None:
        return filedialog.asksaveasfilename(parent=parent, title=title, initialdir=initialdir, initialfile=initialfile,
                                            defaultextension=".jpg", filetypes=[("JPEG", "*.jpg")])
    if path and not path.lower().endswith((".jpg", ".jpeg")):
        path += ".jpg"
    return path

TEXT_SIZES = (1.0, 1.15, 1.3, 1.5, 1.75, 2.0)  # A- / A+ steps, saved as "text_size"
_TK_FONTS = ("TkDefaultFont", "TkTextFont", "TkHeadingFont", "TkMenuFont", "TkFixedFont",
             "TkCaptionFont", "TkSmallCaptionFont", "TkIconFont", "TkTooltipFont")
_base_font_sizes = {}
_own_fonts = []  # keep references: Tk deletes a named font when its Python object is garbage-collected

def saved_text_size():
    size = load_config().get("text_size")
    return size if isinstance(size, (int, float)) and TEXT_SIZES[0] <= size <= TEXT_SIZES[-1] else 1.0

def apply_text_size(root, factor):
    """Resize the app's text (Tk ignores the desktop's font settings). Updates open windows live."""
    if not _base_font_sizes:
        family = tkfont.nametofont("TkDefaultFont").actual("family")
        for name, size, weight in (("SectionFont", 10, "bold"), ("CaptionFont", 9, "bold"),
                                   # corner window: read on the canvas from a distance, so larger
                                   ("OverlayFont", 16, "normal"), ("HandleFont", 20, "bold")):
            _own_fonts.append(tkfont.Font(root=root, name=name, family=family, size=size, weight=weight))
        for name in _TK_FONTS + ("SectionFont", "CaptionFont", "OverlayFont", "HandleFont"):
            try:
                _base_font_sizes[name] = tkfont.nametofont(name).cget("size")
            except tk.TclError:
                pass
    for name, base in _base_font_sizes.items():
        size = round(abs(base) * factor)
        tkfont.nametofont(name).configure(size=size if base > 0 else -size)  # negative = pixels
    # Linux message boxes are drawn by Tk and wrap at a fixed 3 inches: tall and narrow with larger text.
    # Wrap at ~60 characters instead (Windows uses native boxes and ignores this).
    root.option_add("*Dialog.msg.wrapLength", tkfont.nametofont("TkDefaultFont").measure("0") * 60, "userDefault")
    style_sliders(root, factor)

SLIDER_STYLE = "Big.Horizontal.TScale"

def style_sliders(root, factor):
    """Sliders with a large handle that is easy to grab, growing with the text size.

    Built from the "clam" theme's parts so the size can be set everywhere (Windows' own slider is fixed).
    """
    style = ttk.Style(root)
    if "Big.Scale.slider" not in style.element_names():
        style.element_create("Big.Scale.trough", "from", "clam")
        style.element_create("Big.Scale.slider", "from", "clam")
        style.layout(SLIDER_STYLE, [("Big.Scale.trough", {"sticky": "nswe", "children": [
            ("Big.Scale.slider", {"side": "left", "sticky": ""})]})])
    size = round(18 * ui_scale(root) * factor)
    style.configure(SLIDER_STYLE, arrowsize=size, sliderlength=round(size * 1.4), troughcolor="#d4d4d4",
                    background="#2f6fd6", lightcolor="#5b8fe8", darkcolor="#1f4fa8", bordercolor="#7a7a7a")
    style.map(SLIDER_STYLE, background=[("active", "#4a84e4")])

def make_slider(parent, from_, to, variable, length, command=None):
    """A slider that jumps to where it is clicked (not one step towards it) and follows the drag."""
    sc = ttk.Scale(parent, from_=from_, to=to, variable=variable, length=length, orient="horizontal",
                   style=SLIDER_STYLE, command=command)

    def follow(e):
        if str(sc.cget("state")) != "disabled":
            sc.set(sc.get(e.x, e.y))  # sets the variable and calls command
        return "break"

    sc.bind("<ButtonPress-1>", follow)
    sc.bind("<B1-Motion>", follow)
    return sc

def ui_scale(widget):
    """Screen scale vs a standard 96 DPI display: 1 on Linux and at Windows 100%, 2 at Windows 200%.
    Fonts scale by themselves; sizes given in pixels must be multiplied by this."""
    return max(1.0, widget.winfo_fpixels("1i") / 96.0)

def make_button(parent, text, command, scale=1.0, primary=False):
    """A button with a visible fill. Windows draws ttk buttons flat white, so they look like text boxes."""
    bg, fg, active = ("#2f6fd6", "white", "#2559ad") if primary else ("#dcdcdc", "black", "#c4c4c4")
    return tk.Button(parent, text=text, command=command, bg=bg, fg=fg, activebackground=active,
                     activeforeground=fg, relief="raised", bd=1, highlightthickness=0,
                     padx=int(10 * scale), pady=int(3 * scale), cursor="hand2")

MAX_FRAMINGS = 30  # photos whose framing is remembered

def open_editor_dialog(root, src_img, out_dir=None, photo_key=None):
    dialog = tk.Toplevel(root)
    S = ui_scale(dialog)
    PREV = int(420 * S)  # preview box size in screen pixels
    text_size = {"f": saved_text_size()}
    if not _base_font_sizes:  # normally done at startup by main()
        apply_text_size(root, text_size["f"])
    T = lambda px: int(px * S * text_size["f"])  # pixel sizes that should grow with the text
    scales = []
    dialog.title("Canvas Size & Composition Framing")
    dialog.resizable(False, False)

    # Small copy for the live preview; pan/zoom are relative, so framing matches the full-size output
    preview_src = src_img.copy()
    preview_src.thumbnail((1200, 1200), Image.Resampling.LANCZOS)

    preset_var = tk.StringVar(value="11 x 14 in")
    width_var = tk.StringVar(value="11")
    height_var = tk.StringVar(value="14")
    orient_var = tk.StringVar(value="portrait")
    pan_x_var = tk.DoubleVar(value=0.0)
    pan_y_var = tk.DoubleVar(value=0.0)
    zoom_var = tk.DoubleVar(value=1.0)
    off_x_var = tk.DoubleVar(value=0.0)  # extra move past the pan limits (set in the corner window)
    off_y_var = tk.DoubleVar(value=0.0)
    thirds_var = tk.BooleanVar(value=True)
    cfg = load_config()
    # Same photo again (e.g. re-aligning after the projector was bumped): restore its size and framing,
    # so the live photo in the corner window matches what is already painted.
    saved = (cfg.get("framings") or {}).get(photo_key) if photo_key else None
    if isinstance(saved, dict):
        try:
            for var, k in ((width_var, "width"), (height_var, "height"), (preset_var, "preset"), (orient_var, "orient")):
                var.set(str(saved[k]))
            for var, k in ((pan_x_var, "pan_x"), (pan_y_var, "pan_y"), (zoom_var, "zoom")):
                var.set(float(saved[k]))
            off_x_var.set(float(saved.get("off_x", 0.0)))  # older framings have none
            off_y_var.set(float(saved.get("off_y", 0.0)))
        except (KeyError, TypeError, ValueError):
            pass
    # Last used mode; new setups start in Corners (best with a laptop on HDMI). Old configs: exact -> ruler.
    mode_var = tk.StringVar(value=cfg.get("mode") or ("ruler" if cfg.get("exact") else "corners"))
    corners_ref = {"pts": cfg.get("corners"), "dims": cfg.get("corners_dims")}
    bar_var = tk.StringVar(value=f"{cfg['bar_in']:g}" if isinstance(cfg.get("bar_in"), (int, float)) else "")
    info_var = tk.StringVar()

    result = {"confirmed": False}
    preview_ref = {"tk_img": None}

    main_frame = ttk.Frame(dialog, padding=16)
    main_frame.pack(fill="both", expand=True)

    left_panel = ttk.Frame(main_frame)
    left_panel.grid(row=0, column=0, sticky="ns", padx=(0, 18))

    right_panel = ttk.Frame(main_frame)
    right_panel.grid(row=0, column=1, sticky="nsew")

    ttk.Label(left_panel, text="1. Canvas Size & Orientation", font="SectionFont").grid(
        row=0, column=0, columnspan=4, sticky="w", pady=(0, 6)
    )
    ttk.Label(left_panel, text="Preset:").grid(row=1, column=0, sticky="w", pady=3)
    preset_box = ttk.Combobox(left_panel, textvariable=preset_var, values=list(PRESETS.keys()), state="readonly", width=18)
    preset_box.grid(row=1, column=1, columnspan=3, sticky="w", padx=(6, 0), pady=3)

    ttk.Label(left_panel, text="Width:").grid(row=2, column=0, sticky="w", pady=4)
    w_entry = ttk.Entry(left_panel, textvariable=width_var, width=7)
    w_entry.grid(row=2, column=1, sticky="w", padx=(6, 10), pady=4)

    ttk.Label(left_panel, text="Height:").grid(row=2, column=2, sticky="w", pady=4)
    h_entry = ttk.Entry(left_panel, textvariable=height_var, width=7)
    h_entry.grid(row=2, column=3, sticky="w", padx=(6, 0), pady=4)

    ttk.Radiobutton(left_panel, text="Portrait", variable=orient_var, value="portrait", command=lambda: on_orient_change()).grid(
        row=3, column=0, columnspan=2, sticky="w", pady=(4, 8)
    )
    ttk.Radiobutton(left_panel, text="Landscape", variable=orient_var, value="landscape", command=lambda: on_orient_change()).grid(
        row=3, column=2, columnspan=2, sticky="w", pady=(4, 8)
    )

    ttk.Separator(left_panel, orient="horizontal").grid(row=4, column=0, columnspan=4, sticky="ew", pady=6)
    ttk.Label(left_panel, text="2. Shift & Zoom Inside Frame", font="SectionFont").grid(
        row=5, column=0, columnspan=4, sticky="w", pady=(4, 6)
    )

    ttk.Label(left_panel, text="Shift Left / Right:").grid(row=6, column=0, columnspan=4, sticky="w")
    scales.append(make_slider(left_panel, -1.0, 1.0, pan_x_var, T(230), lambda _v: update_preview()))
    scales[-1].grid(row=7, column=0, columnspan=4, sticky="w", pady=(0, 8))

    ttk.Label(left_panel, text="Shift Up / Down:").grid(row=8, column=0, columnspan=4, sticky="w")
    scales.append(make_slider(left_panel, -1.0, 1.0, pan_y_var, T(230), lambda _v: update_preview()))
    scales[-1].grid(row=9, column=0, columnspan=4, sticky="w", pady=(0, 8))

    ttk.Label(left_panel, text="Zoom Out / In:").grid(row=10, column=0, columnspan=4, sticky="w")
    scales.append(make_slider(left_panel, ZOOM_MIN, ZOOM_MAX, zoom_var, T(230), lambda _v: update_preview()))
    scales[-1].grid(row=11, column=0, columnspan=4, sticky="w", pady=(0, 8))
    def reset_framing():
        pan_x_var.set(0.0)
        pan_y_var.set(0.0)
        off_x_var.set(0.0)
        off_y_var.set(0.0)
        zoom_var.set(1.0)
        update_preview()

    def fit_whole_photo():
        dims = parse_dims()
        if dims:
            pan_x_var.set(0.0)
            pan_y_var.set(0.0)
            off_x_var.set(0.0)
            off_y_var.set(0.0)
            zoom_var.set(fit_zoom(preview_src.size, *dims))
            update_preview()

    ttk.Checkbutton(left_panel, text="Show guides in preview", variable=thirds_var, command=lambda: update_preview()).grid(
        row=12, column=0, columnspan=4, sticky="w", pady=(2, 6)
    )
    framing_btns = ttk.Frame(left_panel)
    framing_btns.grid(row=13, column=0, columnspan=4, sticky="w", pady=(2, 10))
    make_button(framing_btns, "Reset Center & Zoom", reset_framing, S).pack(side="left", padx=(0, 6))
    make_button(framing_btns, "Fit Whole Photo", fit_whole_photo, S).pack(side="left")

    ttk.Separator(left_panel, orient="horizontal").grid(row=14, column=0, columnspan=4, sticky="ew", pady=6)
    ttk.Label(left_panel, text="3. Fit to Canvas", font="SectionFont").grid(
        row=15, column=0, columnspan=4, sticky="w", pady=(4, 6)
    )
    mode_row = ttk.Frame(left_panel)
    mode_row.grid(row=16, column=0, columnspan=4, sticky="w")
    for text, value in (("By eye", "fit"), ("Exact (ruler)", "ruler"), ("Corners (keystone)", "corners")):
        ttk.Radiobutton(mode_row, text=text, variable=mode_var, value=value, command=lambda: update_preview()).pack(
            side="left", padx=(0, 8)
        )
    bar_label = ttk.Label(left_panel, text="Measured ruler:")
    bar_label.grid(row=17, column=0, columnspan=2, sticky="w", pady=4)
    bar_entry = ttk.Entry(left_panel, textvariable=bar_var, width=7)
    bar_entry.grid(row=17, column=2, sticky="w", pady=4)
    bar_unit = ttk.Label(left_panel, text="in")
    bar_unit.grid(row=17, column=3, sticky="w", pady=4)
    bar_entry.bind("<KeyRelease>", lambda _e: update_preview())

    def save_calibration():
        path = ask_save_jpg(dialog, "Save calibration image", out_dir or os.path.expanduser("~"), "00_calibrate_1000px.jpg")
        if not path:
            return
        try:
            make_calibration_image().save(path, quality=95)
        except OSError as e:
            messagebox.showerror("Cannot save", f"Could not write {path}:\n\n{e}", parent=dialog)
            return
        messagebox.showinfo(
            "Calibration image saved",
            f"{os.path.basename(path)}\n\n"
            "1. Put the projector where you will paint (closest position for small canvases) and focus it.\n"
            "2. Project this image and measure the ruler from the first to the last tick, in inches.\n"
            "3. Enter that number in 'Measured ruler'.\n\n"
            "If you move the projector, measure again.",
            parent=dialog,
        )

    def framed_photo(dims, transparent=False):
        """The photo as framed in this dialog, at the canvas aspect (1200 px on the long side).

        transparent: RGBA, with the canvas outside a zoomed-out photo see-through (for the camera view).
        """
        rw, rh = dims
        tw, th = (1200, max(1, round(1200 * rh / rw))) if rw >= rh else (max(1, round(1200 * rw / rh)), 1200)
        return crop_with_shift(preview_src.convert("RGBA") if transparent else preview_src, tw, th,
                               pan_x_var.get(), pan_y_var.get(), zoom_var.get(), off_x_var.get(), off_y_var.get())

    def save_framing(cfg):
        """Remember this photo's size and framing (returns the updated config)."""
        if photo_key:
            framings = {k: v for k, v in (cfg.get("framings") or {}).items() if k != photo_key}
            framings[photo_key] = {"width": width_var.get(), "height": height_var.get(), "preset": preset_var.get(),
                                   "orient": orient_var.get(), "pan_x": pan_x_var.get(), "pan_y": pan_y_var.get(),
                                   "zoom": zoom_var.get(), "off_x": off_x_var.get(), "off_y": off_y_var.get()}
            cfg["framings"] = dict(list(framings.items())[-MAX_FRAMINGS:])  # newest last
        return cfg

    def trace():
        dims = parse_dims()
        if not dims:
            messagebox.showerror("Invalid Size", "Enter the canvas size first.", parent=dialog)
            return
        save_config(save_framing(load_config()))
        trace_with_camera(dialog, framed_photo(dims, transparent=True), dims)
        dialog.grab_set()  # the camera window took the grab

    def move_photo(dims, dx, dy):
        """Move the photo: dx, dy are fractions of the canvas width / height (+ = right / down).

        Uses pan while it can; past its limits (or when the photo has the canvas shape, so pan
        can't move it) the rest goes into the offset, so the photo can move past the canvas edge.
        A move back first undoes the offset, so pan stays as it was.
        """
        rw, rh = dims
        cw, ch = crop_size(preview_src.size, rw, rh, zoom_var.get())
        sw, sh = preview_src.size
        for pan_var, off_var, d, c, slack in ((pan_x_var, off_x_var, dx, cw, sw - cw),
                                              (pan_y_var, off_y_var, dy, ch, sh - ch)):
            off = off_var.get()
            if off * d < 0:  # moving back towards no offset
                t = max(d, -off) if d < 0 else min(d, -off)
                off, d = off + t, d - t
            if d and abs(slack) > 1e-6:  # the crop moves the other way, by slack/2 per unit of pan
                pan = pan_var.get()
                new_pan = min(max(pan - d * c / (slack / 2), -1.0), 1.0)
                d -= (pan - new_pan) * (slack / 2) / c  # the part pan took
                pan_var.set(new_pan)
            if abs(d) > 1e-12:
                off += d
            off_var.set(min(max(off, -1.0), 1.0))  # at most a whole canvas off
        update_preview()

    def zoom_photo(factor):
        zoom_var.set(min(max(zoom_var.get() * factor, ZOOM_MIN), ZOOM_MAX))
        update_preview()

    def set_corners():
        dims = parse_dims()
        if not dims:
            messagebox.showerror("Invalid Size", "Enter the canvas size first.", parent=dialog)
            return
        start = corners_ref["pts"] if corners_ref["pts"] and same_dims(corners_ref["dims"], dims) else default_corners(*dims)
        framing_vars = (pan_x_var, pan_y_var, zoom_var, off_x_var, off_y_var)
        before = tuple(v.get() for v in framing_vars)
        pts = calibrate_corners(dialog, start, framed_photo(dims),
                                {"move": lambda dx, dy: move_photo(dims, dx, dy), "zoom": zoom_photo,
                                 "image": lambda: framed_photo(dims),
                                 "state": lambda: {"zoom": zoom_var.get(), "off": (off_x_var.get(), off_y_var.get())}})
        dialog.grab_set()  # the corner window took the grab
        if not pts:  # cancelled: the framing goes back too
            for var, v in zip(framing_vars, before):
                var.set(v)
        if pts:
            corners_ref.update(pts=pts, dims=list(dims))
            mode_var.set("corners")
            save_config(dict(load_config(), corners=pts, corners_dims=list(dims)))
        update_preview()

    btns = ttk.Frame(left_panel)
    btns.grid(row=18, column=0, columnspan=4, sticky="w", pady=(2, 4))
    calib_btn = make_button(btns, "Save Calibration Image...", save_calibration, S)
    corners_btn = make_button(btns, "Set Corners on Projector...", set_corners, S)
    corners_btn.pack(side="left")

    def show_mode_controls():
        """The ruler row and calibration image only matter in Exact (ruler) mode."""
        ruler = mode_var.get() == "ruler"
        for w in (bar_label, bar_entry, bar_unit):
            w.grid() if ruler else w.grid_remove()
        if ruler and not calib_btn.winfo_manager():
            calib_btn.pack(side="left", padx=(0, 6), before=corners_btn)
        elif not ruler:
            calib_btn.pack_forget()
    info_label = ttk.Label(left_panel, textvariable=info_var, wraplength=T(300), justify="left")
    info_label.grid(row=19, column=0, columnspan=4, sticky="w", pady=(2, 4))

    ttk.Label(right_panel, text="Canvas Crop Preview (Green = Canvas Edge)", font="CaptionFont").pack(pady=(0, 6))
    preview_label = tk.Label(right_panel, bg="#1a1a1a", width=PREV, height=PREV, cursor="fleur")
    preview_label.pack()
    ttk.Label(right_panel, text="Drag the photo to move it (also past the edge); mouse wheel zooms.",
              font="CaptionFont").pack(pady=(4, 0))

    def preview_press(e):
        preview_ref["drag"] = (e.x, e.y)

    def preview_drag(e):
        """Move the photo with the mouse in the preview, as in the corner window."""
        start, size, dims = preview_ref.get("drag"), preview_ref.get("canvas_px"), parse_dims()
        if not (start and size and dims):
            return
        x, y = start
        if abs(e.x - x) >= 1 or abs(e.y - y) >= 1:
            move_photo(dims, (e.x - x) / size[0], (e.y - y) / size[1])
            preview_ref["drag"] = (e.x, e.y)

    def preview_wheel(e):
        zoom_photo(1.05 if (e.num == 4 or getattr(e, "delta", 0) > 0) else 1 / 1.05)

    preview_label.bind("<ButtonPress-1>", preview_press)
    preview_label.bind("<B1-Motion>", preview_drag)
    preview_label.bind("<ButtonRelease-1>", lambda _e: preview_ref.update(drag=None))
    for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        preview_label.bind(ev, preview_wheel)

    def parse_dims():
        try:
            w = parse_inches(width_var.get())
            h = parse_inches(height_var.get())
            if w <= 0 or h <= 0:
                return None
        except ValueError:
            return None
        short_s, long_s = min(w, h), max(w, h)
        return (short_s, long_s) if orient_var.get() == "portrait" else (long_s, short_s)

    def get_ppi():
        """(ppi, error). ppi is None unless the ruler mode is on."""
        if mode_var.get() != "ruler":
            return None, None
        try:
            bar_in = parse_inches(bar_var.get())
            if bar_in <= 0:
                raise ValueError
        except ValueError:
            return None, "Enter the measured ruler length in inches, e.g. 12 3/16 or 12.19 (use 'Save Calibration Image...' first)."
        return CAL_BAR_PX / bar_in, None

    def corners_problem(dims):
        """Why the saved corners can't be used for this canvas, or None."""
        pts, cdims = corners_ref["pts"], corners_ref["dims"]
        if not pts:
            return "Click 'Set Corners on Projector...' (laptop connected to the projector by HDMI)."
        if not same_dims(cdims, dims):
            return (f"The corners were set for a {cdims[0]:g} x {cdims[1]:g} in canvas. "
                    "Set them again for this canvas size and orientation.")
        if not quad_is_valid(pts):
            return "The saved corners are crossed or out of order. Set them again."
        return None

    def update_info(dims):
        ppi, err = get_ppi()
        if mode_var.get() == "corners":
            info_var.set(corners_problem(dims) or
                         "Corners set: the image is warped onto them, so tilt (keystone) is corrected. "
                         "Set them again if the projector or canvas moves.")
        elif mode_var.get() == "fit":
            info_var.set("Image is sized to fit the frame; set the projector distance by eye.")
        elif err:
            info_var.set(err)
        else:
            bw, bh = box_size(*dims, ppi)
            max_w, max_h = (PROJ_W - 2 * MARGIN) / ppi, (PROJ_H - 2 * MARGIN) / ppi
            if box_fits(bw, bh):
                info_var.set(f"{ppi:.1f} px/in: canvas is {bw} x {bh} px.\n"
                             f"Largest canvas at this distance: {max_w:.1f} x {max_h:.1f} in.")
            else:
                info_var.set(f"Too big: needs {bw} x {bh} px, frame is {PROJ_W} x {PROJ_H}.\n"
                             f"Largest canvas at this distance: {max_w:.1f} x {max_h:.1f} in. "
                             "Move the projector farther away and measure again.")

    def update_preview():
        show_mode_controls()
        dims = parse_dims()
        if not dims:
            return
        update_info(dims)
        rw, rh = dims
        max_prev = PREV - int(30 * S)
        if rw >= rh:
            pw, ph = max_prev, max(40, int(round(max_prev * (rh / rw))))
        else:
            ph, pw = max_prev, max(40, int(round(max_prev * (rw / rh))))

        prev_crop = crop_with_shift(preview_src, pw, ph, pan_x_var.get(), pan_y_var.get(), zoom_var.get(),
                                    off_x_var.get(), off_y_var.get())
        draw = ImageDraw.Draw(prev_crop)
        if thirds_var.get():
            for frac in (1 / 3, 2 / 3):
                draw.line([(int(pw * frac), 0), (int(pw * frac), ph)], fill=(255, 255, 255), width=1)
                draw.line([(0, int(ph * frac)), (pw, int(ph * frac))], fill=(255, 255, 255), width=1)
        draw.rectangle([0, 0, pw - 1, ph - 1], outline=(0, 255, 0), width=3)

        backing = Image.new("RGB", (PREV, PREV), (26, 26, 26))
        backing.paste(prev_crop, ((PREV - pw) // 2, (PREV - ph) // 2))
        tk_img = ImageTk.PhotoImage(backing)
        preview_ref["tk_img"] = tk_img
        preview_label.configure(image=tk_img)
        preview_ref["canvas_px"] = (pw, ph)

    def typed_sizes():
        """(width, height) as typed, or None if either is not a positive size yet."""
        try:
            w, h = parse_inches(width_var.get()), parse_inches(height_var.get())
        except ValueError:
            return None
        return (w, h) if w > 0 and h > 0 else None

    def match_fields_to_orientation():
        """Show the longer side as Width in landscape and as Height in portrait (as typed: 11 1/2 stays)."""
        typed = typed_sizes()
        if typed and (typed[0] > typed[1]) != (orient_var.get() == "landscape") and typed[0] != typed[1]:
            w_text, h_text = width_var.get(), height_var.get()
            width_var.set(h_text)
            height_var.set(w_text)

    def on_orient_change():
        match_fields_to_orientation()
        update_preview()

    def on_preset_change(_event=None):
        dims = PRESETS.get(preset_var.get())
        if dims:
            width_var.set(f"{dims[0]:g}")
            height_var.set(f"{dims[1]:g}")
            match_fields_to_orientation()
            update_preview()

    def on_manual_edit(_event=None):
        preset_var.set("Custom size...")
        typed = typed_sizes()
        if typed and typed[0] != typed[1]:  # typed wider than tall: that's landscape (and the reverse)
            orient_var.set("landscape" if typed[0] > typed[1] else "portrait")
        update_preview()

    preset_box.bind("<<ComboboxSelected>>", on_preset_change)
    w_entry.bind("<KeyRelease>", on_manual_edit)
    h_entry.bind("<KeyRelease>", on_manual_edit)

    def on_ok():
        dims = parse_dims()
        if not dims:
            messagebox.showerror("Invalid Size", "Please enter positive sizes for Width and Height, e.g. 11, 11.5 or 11 1/2.", parent=dialog)
            return
        ppi, err = get_ppi()
        if err:
            messagebox.showerror("Exact size", err, parent=dialog)
            return
        if ppi and not box_fits(*box_size(*dims, ppi)):
            messagebox.showerror("Exact size", info_var.get(), parent=dialog)
            return
        corners = None
        if mode_var.get() == "corners":
            problem = corners_problem(dims)
            if problem:
                messagebox.showerror("Corners", problem, parent=dialog)
                return
            corners = corners_ref["pts"]
        new_cfg = save_framing(dict(load_config(), mode=mode_var.get()))
        new_cfg.pop("exact", None)
        if ppi:
            new_cfg["bar_in"] = CAL_BAR_PX / ppi
        save_config(new_cfg)
        result.update({
            "confirmed": True,
            "dims": dims,
            "pan_x": pan_x_var.get(),
            "pan_y": pan_y_var.get(),
            "zoom": zoom_var.get(),
            "off_x": off_x_var.get(),
            "off_y": off_y_var.get(),
            "ppi": ppi,
            "corners": corners,
        })
        dialog.destroy()

    def change_text_size(step):
        i = min(range(len(TEXT_SIZES)), key=lambda k: abs(TEXT_SIZES[k] - text_size["f"]))
        i = 0 if step == 0 else max(0, min(len(TEXT_SIZES) - 1, i + step))
        text_size["f"] = TEXT_SIZES[i]
        apply_text_size(root, text_size["f"])
        for sc in scales:
            sc.configure(length=T(230))
        info_label.configure(wraplength=T(300))
        save_config(dict(load_config(), text_size=text_size["f"]))

    size_row = ttk.Frame(main_frame)
    size_row.grid(row=1, column=0, sticky="w", pady=(14, 0))
    ttk.Label(size_row, text="Text size:").pack(side="left", padx=(0, 6))
    make_button(size_row, "A\u2212", lambda: change_text_size(-1), S).pack(side="left", padx=(0, 4))
    make_button(size_row, "A+", lambda: change_text_size(+1), S).pack(side="left")
    def text_size_key(e):
        """Ctrl +/- (or =) and Ctrl 0. Checked by name, as Tk 9 on Windows reports '+' for plus."""
        step = {"plus": 1, "equal": 1, "KP_Add": 1, "minus": -1, "KP_Subtract": -1, "0": 0}.get(keyname(e))
        if step is None:
            return None
        change_text_size(step)
        return "break"

    dialog.bind("<Control-KeyPress>", text_size_key)

    btn_row = ttk.Frame(main_frame)
    btn_row.grid(row=1, column=1, sticky="e", pady=(14, 0))
    make_button(btn_row, "Trace with Camera...", trace, S).pack(side="left", padx=8)
    make_button(btn_row, "Create Projector Files", on_ok, S, primary=True).pack(side="left", padx=8)
    make_button(btn_row, "Cancel", dialog.destroy, S).pack(side="left", padx=8)

    match_fields_to_orientation()  # framings saved by older versions kept portrait order in landscape
    update_preview()
    dialog.update_idletasks()
    mx, my, mw, mh = main_display(dialog)  # centred on the laptop's screen, not across two displays
    x = mx + max(0, (mw - dialog.winfo_width()) // 2)
    y = my + max(0, (mh - dialog.winfo_height()) // 2)
    dialog.geometry(f"+{x}+{y}")
    dialog.wait_visibility()  # grab_set fails on some Linux WMs if the window isn't mapped yet
    dialog.grab_set()

    root.wait_window(dialog)
    return result if result["confirmed"] else None

def main():
    root = tk.Tk()
    root.withdraw()
    apply_text_size(root, saved_text_size())

    img_path = ask_open_image("Select Reference Photo (or a 01_align / 02_paint file to show it again)")
    if not img_path:
        return

    pair = load_projector_pair(img_path)
    if pair:  # a file this tool made: just show it
        show_on_projector(root, *pair)
        return

    try:
        with Image.open(img_path) as im:
            src = ImageOps.exif_transpose(im).convert("RGB")
    except (OSError, UnidentifiedImageError) as e:
        messagebox.showerror("Cannot open image", f"Could not open {os.path.basename(img_path)}:\n\n{e}")
        return
    out_dir = os.path.dirname(img_path)
    settings = open_editor_dialog(root, src, out_dir, os.path.normcase(os.path.abspath(img_path)))
    if not settings:
        return

    rw, rh = settings["dims"]
    ppi = settings.get("ppi")
    corners = settings.get("corners")
    align_canvas, paint_canvas = render_outputs(
        src, (rw, rh), settings["pan_x"], settings["pan_y"], settings["zoom"], ppi, corners,
        settings.get("off_x", 0.0), settings.get("off_y", 0.0)
    )

    base_name = os.path.splitext(os.path.basename(img_path))[0]
    size_tag = f"{rw:g}x{rh:g}"
    align_out = os.path.join(out_dir, f"01_align_{base_name}_{size_tag}.jpg")
    paint_out = os.path.join(out_dir, f"02_paint_{base_name}_{size_tag}.jpg")

    existing = [os.path.basename(p) for p in (align_out, paint_out) if os.path.exists(p)]
    if existing and not messagebox.askyesno(
        "Overwrite?", "These files already exist:\n\n" + "\n".join(existing) + "\n\nReplace them?"
    ):
        return

    try:
        align_canvas.save(align_out, quality=95)
        paint_canvas.save(paint_out, quality=95)
    except OSError as e:
        messagebox.showerror("Cannot save", f"Could not write the files to {out_dir}:\n\n{e}")
        return

    if messagebox.askyesno(
        "Files created",
        f"Created two files for {size_tag} canvas:\n\n"
        f"• {os.path.basename(align_out)}\n"
        f"• {os.path.basename(paint_out)}\n\n"
        + (f"Exact size at {ppi:.1f} px/in: keep the projector at the distance you calibrated at.\n\n" if ppi else "")
        + ("Warped onto your corners: keep the projector and canvas where they were when you set them.\n\n" if corners else "")
        + "Copy both to a USB drive for the projector, or show them now from this computer "
          "(projector connected by HDMI). To show them again later, pick either file when the app starts.\n\n"
          "Show on the projector now?"
    ):
        show_on_projector(root, {"align": align_canvas, "paint": paint_canvas}, start="align")

if __name__ == "__main__":
    main()
