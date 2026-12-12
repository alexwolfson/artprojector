#!/usr/bin/env python3
import json
import os
import re
import shutil
import subprocess
import sys
from fractions import Fraction
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, filedialog, messagebox

IS_WINDOWS = sys.platform == "win32"
ALT_MASK = 0x20000 if IS_WINDOWS else 0x8  # Tk event.state bit for Alt (on Windows 0x8 is Num Lock)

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

def crop_with_shift(src_img, target_w, target_h, pan_x=0.0, pan_y=0.0, zoom=1.0):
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
    slack_x = max(0.0, sw - cw)
    slack_y = max(0.0, sh - ch)

    left = (slack_x / 2.0) * (1.0 + pan_x)
    top = (slack_y / 2.0) * (1.0 + pan_y)
    cropped = src_img.crop((left, top, left + cw, top + ch))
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

def render_outputs(src, dims, pan_x=0.0, pan_y=0.0, zoom=1.0, ppi=None, corners=None):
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
        fitted = crop_with_shift(src, tw, th, pan_x, pan_y, zoom)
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
    paint.paste(crop_with_shift(src, box_w, box_h, pan_x, pan_y, zoom), (x0, y0))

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

def projector_window_size(win):
    """Windowed size (16:9) before pressing F: 960x540 at 96 DPI, scaled up on high-DPI screens."""
    w = min(int(960 * ui_scale(win)), int(win.winfo_screenwidth() * 0.8))
    return f"{w}x{w * 9 // 16}"

def calibrate_corners(parent, corners, image=None):
    """Window for dragging 4 handles onto the canvas corners, shown full screen on the projector.

    Works in projector pixels (1920x1080). On a 16:9 screen the frame fills the window; on any other
    screen (e.g. a monitor used for a dry run) it is shown 1:1, centred. Returns the 4 points or None.
    image: the framed photo (canvas aspect). It is warped live onto the corners, so they can also be lined
    up with what is already painted (after a bump); Space hides/shows it.
    """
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
          "show_img": image is not None, "img_key": None, "tk_img": None}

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
        key = (tuple(map(tuple, pts)), w, h)
        if key != st["img_key"]:
            st["img_key"], st["tk_img"] = key, None
            if ok:
                iw, ih = image.size
                coeffs = perspective_coeffs(scr, [(0, 0), (iw, 0), (iw, ih), (0, ih)])
                st["tk_img"] = ImageTk.PhotoImage(image.transform(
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
        cv.create_polygon(*[c for p in scr for c in p], fill="" if photo else "#1c1c1c",
                          outline="#ffffff" if ok else "#ff3030", width=1)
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
            p = pts[st["sel"]]
            lines = [
                "Drag this window onto the projector, then press F for full screen.",
                "Drag each numbered handle onto the matching canvas corner (1 = top-left, clockwise).",
                "Arrow keys nudge the yellow handle 1 px (Shift: 10 px, Alt: 1/4 px). Tab or 1-4 picks a handle.",
                *(["Space = photo on/off: line it up with what is already painted."] if image is not None else []),
                "Enter = save    Esc = cancel    H = hide this text",
                f"{CORNER_NAMES[st['sel']]}: {p[0]:g}, {p[1]:g}" + ("" if ok else "    (corners are crossed or out of order)"),
            ]
            cv.create_text(cx, cy, text="\n".join(lines), fill="#bbbbbb", justify="center", font="OverlayFont",
                           width=max(200, cv.winfo_width() - 40))  # wrap to the window

    def nearest(x, y):
        d = [((sx - x) ** 2 + (sy - y) ** 2) for sx, sy in (to_screen(p) for p in pts)]
        i = min(range(4), key=d.__getitem__)
        return i, d[i] ** 0.5

    def on_press(e):
        i, dist = nearest(e.x, e.y)
        st["sel"] = i
        st["drag"] = dist < 80
        redraw()

    def on_motion(e):
        if st["drag"]:
            pts[st["sel"]] = [round(v * 4) / 4 for v in to_proj(e.x, e.y)]  # 1/4 px, like Alt+arrow
            redraw()

    def on_release(_e):
        st["drag"] = False

    def on_key(e):
        k = e.keysym
        step = 0.25 if e.state & ALT_MASK else 10 if e.state & 0x1 else 1
        moves = {"Left": (-step, 0), "Right": (step, 0), "Up": (0, -step), "Down": (0, step)}
        if k in moves:
            p = pts[st["sel"]]
            dx, dy = moves[k]
            pts[st["sel"]] = [round(min(max(p[0] + dx, 0.0), PROJ_W - 1.0), 2),
                              round(min(max(p[1] + dy, 0.0), PROJ_H - 1.0), 2)]
        elif k in ("Tab", "ISO_Left_Tab"):  # Shift+Tab: ISO_Left_Tab on Linux, Tab + Shift on Windows
            back = k == "ISO_Left_Tab" or e.state & 0x1
            st["sel"] = (st["sel"] + (-1 if back else 1)) % 4
        elif k in ("1", "2", "3", "4"):
            st["sel"] = int(k) - 1
        elif k.lower() == "f" or k == "F11":
            st["full"] = not st["full"]
            win.attributes("-fullscreen", st["full"])
        elif k.lower() == "h":
            st["help"] = not st["help"]
        elif k == "space" and image is not None:
            st["show_img"] = not st["show_img"]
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
        k = e.keysym.lower()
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

    ttk.Radiobutton(left_panel, text="Portrait", variable=orient_var, value="portrait", command=lambda: update_preview()).grid(
        row=3, column=0, columnspan=2, sticky="w", pady=(4, 8)
    )
    ttk.Radiobutton(left_panel, text="Landscape", variable=orient_var, value="landscape", command=lambda: update_preview()).grid(
        row=3, column=2, columnspan=2, sticky="w", pady=(4, 8)
    )

    ttk.Separator(left_panel, orient="horizontal").grid(row=4, column=0, columnspan=4, sticky="ew", pady=6)
    ttk.Label(left_panel, text="2. Shift & Zoom Inside Frame", font="SectionFont").grid(
        row=5, column=0, columnspan=4, sticky="w", pady=(4, 6)
    )

    ttk.Label(left_panel, text="Shift Left / Right:").grid(row=6, column=0, columnspan=4, sticky="w")
    scales.append(ttk.Scale(left_panel, from_=-1.0, to=1.0, variable=pan_x_var, length=T(230), command=lambda _v: update_preview()))
    scales[-1].grid(row=7, column=0, columnspan=4, sticky="w", pady=(0, 8))

    ttk.Label(left_panel, text="Shift Up / Down:").grid(row=8, column=0, columnspan=4, sticky="w")
    scales.append(ttk.Scale(left_panel, from_=-1.0, to=1.0, variable=pan_y_var, length=T(230), command=lambda _v: update_preview()))
    scales[-1].grid(row=9, column=0, columnspan=4, sticky="w", pady=(0, 8))

    ttk.Label(left_panel, text="Zoom In:").grid(row=10, column=0, columnspan=4, sticky="w")
    scales.append(ttk.Scale(left_panel, from_=1.0, to=2.0, variable=zoom_var, length=T(230), command=lambda _v: update_preview()))
    scales[-1].grid(row=11, column=0, columnspan=4, sticky="w", pady=(0, 8))
    def reset_framing():
        pan_x_var.set(0.0)
        pan_y_var.set(0.0)
        zoom_var.set(1.0)
        update_preview()

    ttk.Checkbutton(left_panel, text="Show guides in preview", variable=thirds_var, command=lambda: update_preview()).grid(
        row=12, column=0, columnspan=4, sticky="w", pady=(2, 6)
    )
    make_button(left_panel, "Reset Center & Zoom", reset_framing, S).grid(
        row=13, column=0, columnspan=4, sticky="w", pady=(2, 10)
    )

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

    def set_corners():
        dims = parse_dims()
        if not dims:
            messagebox.showerror("Invalid Size", "Enter the canvas size first.", parent=dialog)
            return
        start = corners_ref["pts"] if corners_ref["pts"] and same_dims(corners_ref["dims"], dims) else default_corners(*dims)
        rw, rh = dims  # the photo as framed in this dialog, at the canvas aspect, for the live overlay
        tw, th = (1200, max(1, round(1200 * rh / rw))) if rw >= rh else (max(1, round(1200 * rw / rh)), 1200)
        framed = crop_with_shift(preview_src, tw, th, pan_x_var.get(), pan_y_var.get(), zoom_var.get())
        pts = calibrate_corners(dialog, start, framed)
        dialog.grab_set()  # the corner window took the grab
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
    preview_label = tk.Label(right_panel, bg="#1a1a1a", width=PREV, height=PREV)
    preview_label.pack()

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

        prev_crop = crop_with_shift(preview_src, pw, ph, pan_x_var.get(), pan_y_var.get(), zoom_var.get())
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

    def on_preset_change(_event=None):
        dims = PRESETS.get(preset_var.get())
        if dims:
            width_var.set(f"{dims[0]:g}")
            height_var.set(f"{dims[1]:g}")
            update_preview()

    def on_manual_edit(_event=None):
        preset_var.set("Custom size...")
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
        new_cfg = dict(load_config(), mode=mode_var.get())
        if photo_key:
            framings = {k: v for k, v in (new_cfg.get("framings") or {}).items() if k != photo_key}
            framings[photo_key] = {"width": width_var.get(), "height": height_var.get(), "preset": preset_var.get(),
                                   "orient": orient_var.get(), "pan_x": pan_x_var.get(), "pan_y": pan_y_var.get(),
                                   "zoom": zoom_var.get()}
            new_cfg["framings"] = dict(list(framings.items())[-MAX_FRAMINGS:])  # newest last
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
    for keys, step in ((("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"), +1),
                       (("<Control-minus>", "<Control-KP_Subtract>"), -1), (("<Control-0>",), 0)):
        for key in keys:
            dialog.bind(key, lambda _e, st=step: change_text_size(st))

    btn_row = ttk.Frame(main_frame)
    btn_row.grid(row=1, column=1, sticky="e", pady=(14, 0))
    make_button(btn_row, "Create Projector Files", on_ok, S, primary=True).pack(side="left", padx=8)
    make_button(btn_row, "Cancel", dialog.destroy, S).pack(side="left", padx=8)

    update_preview()
    dialog.update_idletasks()
    x = (dialog.winfo_screenwidth() - dialog.winfo_width()) // 2
    y = (dialog.winfo_screenheight() - dialog.winfo_height()) // 2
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
        src, (rw, rh), settings["pan_x"], settings["pan_y"], settings["zoom"], ppi, corners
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
