#!/usr/bin/env python3
import json
import os
import re
from fractions import Fraction
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

try:
    from PIL import ImageTk
except ImportError:  # on Debian/Ubuntu ImageTk is a separate package
    _r = tk.Tk()
    _r.withdraw()
    messagebox.showerror(
        "Missing package",
        "PIL ImageTk is not installed.\n\nRun:  sudo apt install python3-pil.imagetk\n(or ./install_tools.sh)",
    )
    raise SystemExit(1)

PROJ_W, PROJ_H = 1920, 1080
BOX_H = 600  # Base height in pixels inside the 1920x1080 frame (when not using exact size)
MARGIN = 20  # Room around the canvas box for the alignment border and ticks
CAL_BAR_PX = 1000  # Length of the ruler in the calibration image
CONFIG_PATH = os.path.expanduser("~/.config/artprojector/settings.json")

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

def open_editor_dialog(root, src_img, out_dir=None):
    dialog = tk.Toplevel(root)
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
    exact_var = tk.BooleanVar(value=bool(cfg.get("exact", False)))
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

    ttk.Label(left_panel, text="1. Canvas Size & Orientation", font=("TkDefaultFont", 10, "bold")).grid(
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
    ttk.Label(left_panel, text="2. Shift & Zoom Inside Frame", font=("TkDefaultFont", 10, "bold")).grid(
        row=5, column=0, columnspan=4, sticky="w", pady=(4, 6)
    )

    ttk.Label(left_panel, text="Shift Left / Right:").grid(row=6, column=0, columnspan=4, sticky="w")
    ttk.Scale(left_panel, from_=-1.0, to=1.0, variable=pan_x_var, length=230, command=lambda _v: update_preview()).grid(
        row=7, column=0, columnspan=4, sticky="w", pady=(0, 8)
    )

    ttk.Label(left_panel, text="Shift Up / Down:").grid(row=8, column=0, columnspan=4, sticky="w")
    ttk.Scale(left_panel, from_=-1.0, to=1.0, variable=pan_y_var, length=230, command=lambda _v: update_preview()).grid(
        row=9, column=0, columnspan=4, sticky="w", pady=(0, 8)
    )

    ttk.Label(left_panel, text="Zoom In:").grid(row=10, column=0, columnspan=4, sticky="w")
    ttk.Scale(left_panel, from_=1.0, to=2.0, variable=zoom_var, length=230, command=lambda _v: update_preview()).grid(
        row=11, column=0, columnspan=4, sticky="w", pady=(0, 8)
    )
    def reset_framing():
        pan_x_var.set(0.0)
        pan_y_var.set(0.0)
        zoom_var.set(1.0)
        update_preview()

    ttk.Checkbutton(left_panel, text="Show guides in preview", variable=thirds_var, command=lambda: update_preview()).grid(
        row=12, column=0, columnspan=4, sticky="w", pady=(2, 6)
    )
    ttk.Button(left_panel, text="Reset Center & Zoom", command=reset_framing).grid(
        row=13, column=0, columnspan=4, sticky="w", pady=(2, 10)
    )

    ttk.Separator(left_panel, orient="horizontal").grid(row=14, column=0, columnspan=4, sticky="ew", pady=6)
    ttk.Label(left_panel, text="3. Exact Size (optional)", font=("TkDefaultFont", 10, "bold")).grid(
        row=15, column=0, columnspan=4, sticky="w", pady=(4, 6)
    )
    ttk.Checkbutton(left_panel, text="Project at exact canvas size", variable=exact_var, command=lambda: update_preview()).grid(
        row=16, column=0, columnspan=4, sticky="w"
    )
    ttk.Label(left_panel, text="Measured ruler:").grid(row=17, column=0, columnspan=2, sticky="w", pady=4)
    bar_entry = ttk.Entry(left_panel, textvariable=bar_var, width=7)
    bar_entry.grid(row=17, column=2, sticky="w", pady=4)
    ttk.Label(left_panel, text="in").grid(row=17, column=3, sticky="w", pady=4)
    bar_entry.bind("<KeyRelease>", lambda _e: update_preview())

    def save_calibration():
        path = filedialog.asksaveasfilename(
            parent=dialog, title="Save calibration image", initialdir=out_dir or os.path.expanduser("~"),
            initialfile="00_calibrate_1000px.jpg", defaultextension=".jpg", filetypes=[("JPEG", "*.jpg")],
        )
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
            "3. Enter that number in 'Measured ruler' and tick 'Project at exact canvas size'.\n\n"
            "If you move the projector, measure again.",
            parent=dialog,
        )

    ttk.Button(left_panel, text="Save Calibration Image...", command=save_calibration).grid(
        row=18, column=0, columnspan=4, sticky="w", pady=(2, 4)
    )
    ttk.Label(left_panel, textvariable=info_var, wraplength=260, justify="left").grid(
        row=19, column=0, columnspan=4, sticky="w", pady=(2, 4)
    )

    ttk.Label(right_panel, text="Canvas Crop Preview (Green = Canvas Edge)", font=("TkDefaultFont", 9, "bold")).pack(pady=(0, 6))
    preview_label = tk.Label(right_panel, bg="#1a1a1a", width=420, height=420)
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
        """(ppi, error). ppi is None when exact size is off."""
        if not exact_var.get():
            return None, None
        try:
            bar_in = parse_inches(bar_var.get())
            if bar_in <= 0:
                raise ValueError
        except ValueError:
            return None, "Enter the measured ruler length in inches, e.g. 12 3/16 or 12.19 (use 'Save Calibration Image...' first)."
        return CAL_BAR_PX / bar_in, None

    def update_info(dims):
        ppi, err = get_ppi()
        if not exact_var.get():
            info_var.set("Off: image is sized to fit the frame; set the projector distance by eye.")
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
        dims = parse_dims()
        if not dims:
            return
        update_info(dims)
        rw, rh = dims
        max_prev = 390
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

        backing = Image.new("RGB", (420, 420), (26, 26, 26))
        backing.paste(prev_crop, ((420 - pw) // 2, (420 - ph) // 2))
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
        new_cfg = dict(cfg, exact=exact_var.get())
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
        })
        dialog.destroy()

    btn_row = ttk.Frame(main_frame)
    btn_row.grid(row=1, column=0, columnspan=2, pady=(14, 0))
    ttk.Button(btn_row, text="Create Projector Files", command=on_ok).pack(side="left", padx=8)
    ttk.Button(btn_row, text="Cancel", command=dialog.destroy).pack(side="left", padx=8)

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

    img_path = filedialog.askopenfilename(
        title="Select Reference Photo for Painting",
        filetypes=[("Image Files", "*.jpg *.jpeg *.png *.webp *.bmp *.JPG *.JPEG *.PNG")],
    )
    if not img_path:
        return

    try:
        with Image.open(img_path) as im:
            src = ImageOps.exif_transpose(im).convert("RGB")
    except (OSError, UnidentifiedImageError) as e:
        messagebox.showerror("Cannot open image", f"Could not open {os.path.basename(img_path)}:\n\n{e}")
        return
    out_dir = os.path.dirname(img_path)
    settings = open_editor_dialog(root, src, out_dir)
    if not settings:
        return

    rw, rh = settings["dims"]
    ppi = settings.get("ppi")
    box_w, box_h = box_size(rw, rh, ppi)

    x0 = (PROJ_W - box_w) // 2
    y0 = (PROJ_H - box_h) // 2
    x1 = x0 + box_w
    y1 = y0 + box_h

    fitted = crop_with_shift(src, box_w, box_h, settings["pan_x"], settings["pan_y"], settings["zoom"])

    paint_canvas = Image.new("RGB", (PROJ_W, PROJ_H), (0, 0, 0))
    paint_canvas.paste(fitted, (x0, y0))

    align_canvas = paint_canvas.copy()
    draw = ImageDraw.Draw(align_canvas)
    green = (0, 255, 0)
    draw.rectangle([x0 - 2, y0 - 2, x1 + 1, y1 + 1], outline=green, width=3)

    mx, my = (x0 + x1) // 2, (y0 + y1) // 2
    draw.line([(mx, y0 - 18), (mx, y0)], fill=green, width=3)
    draw.line([(mx, y1), (mx, y1 + 18)], fill=green, width=3)
    draw.line([(x0 - 18, my), (x0, my)], fill=green, width=3)
    draw.line([(x1, my), (x1 + 18, my)], fill=green, width=3)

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

    messagebox.showinfo(
        "Ready for USB!",
        f"Created two files for {size_tag} canvas:\n\n"
        f"• {os.path.basename(align_out)}\n"
        f"• {os.path.basename(paint_out)}\n\n"
        + (f"Exact size at {ppi:.1f} px/in: keep the projector at the distance you calibrated at.\n\n" if ppi else "")
        + "Copy both to your USB drive."
    )

if __name__ == "__main__":
    main()
