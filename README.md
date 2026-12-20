# artprojector

Prepares a reference photo for painting with a projector.

`prep_painting.py` asks for a photo, then opens a dialog to pick the canvas
size and orientation and to shift/zoom the photo inside it (live preview with
rule-of-thirds guides). It writes two 1920x1080 JPGs next to the photo:

- `01_align_<name>_<WxH>.jpg`: the image with a green border and centre ticks,
  for lining the projector up with the physical canvas
- `02_paint_<name>_<WxH>.jpg`: the same image without marks, in the same
  position, for painting

Copy both to a USB drive for the projector, or show them straight from the
computer (see **Projector computer** below).

Zoom 1 fills the canvas, cropping what doesn't fit. Zoom out (below 1) to make
the photo smaller than the canvas: **Fit Whole Photo** shows all of it, and the
shift sliders then move it around, e.g. to paint it on part of the canvas. The
rest is black, so the projector leaves it dark (in camera tracing it is clear).

You can also **drag the photo in the preview** (the mouse wheel there zooms).
Dragging goes past the sliders' limits: the photo can be pushed partly off the
canvas, e.g. to leave one side bare for something painted without the photo.
**Reset Center & Zoom** or **Fit Whole Photo** brings it back. The framing,
including such a move, is remembered for that photo.

Text too small? Use **A−** / **A+** at the bottom of the dialog (or Ctrl +/−,
Ctrl 0 to reset); the size is remembered. On Linux the file pickers are the
desktop's own (via `zenity`, if installed).

## Exact size (small canvases)

By default the image is drawn 600 px tall and you set the projector distance by
eye. For an exact fit, especially on small canvases:

1. Put the projector where you'll paint (as close as it will focus for small
   canvases).
2. In the dialog, choose **Exact (ruler)** (this shows the ruler controls),
   click **Save Calibration Image...**, project it, and measure
   the ruler from the first to the last tick (1000 px) in inches. Fractions
   are fine: `12 3/16`, `12-3/16`, `12.1875` (same for canvas width/height).
3. Enter that as **Measured ruler**.
   The box is then drawn at the canvas's real size in pixels; the dialog shows
   the largest canvas that fits at that distance.

The measurement is remembered in `~/.config/artprojector/settings.json`
(Windows: `%APPDATA%\artprojector\settings.json`). Measure
again whenever the projector moves.

## Corners (keystone: projector tilted or off to one side)

If the projector isn't square to the canvas (e.g. low on a table, aimed up at an
easel), the image lands as a trapezoid. Corner mode pre-warps the files so they
land as a rectangle exactly on the canvas. It replaces the ruler calibration.

1. Set the projector's own keystone correction to 0 and digital zoom off.
2. Connect the laptop by HDMI and extend the desktop to it (Windows: Win+P,
   **Extend**). Set that display to 1920x1080, scale 100%.
3. In the dialog, set the canvas size and orientation, then click
   **Set Corners on Projector...**. Drag the window onto the projector and press
   **F** for full screen.
4. Drag handles 1-4 onto the canvas corners (1 = top-left, clockwise). Arrow keys
   nudge 1 px, Shift+arrows 10 px, Ctrl+arrows 1/4 px (Alt also works on Linux) (the edge softens slightly
   rather than jumping), Tab or 1-4 picks a handle, H hides the help.
   The photo is shown warped onto the handles as you move them; **Space** hides
   or shows it. To adjust the framing right on the canvas, drag the photo
   (away from the handles) to move it, and use the mouse wheel (5% steps) or
   **=** and **-** to zoom it: the photo grows or shrinks by 1 px at the
   canvas's left and right edges (**Shift**: 10 px, so **+** on a US keyboard;
   **Ctrl**: 1/4 px). The dialog's sliders follow.
   For fine moves, press **5** or **P** (or Tab past handle 4) to select the
   photo (yellow outline): the arrow keys then move the photo instead of a
   handle, by the same steps (1 px, Shift 10 px, Ctrl 1/4 px). **1-4** goes back
   to the handles. The photo can be moved past the canvas edge (bare canvas
   shows on the other side); **Reset Center & Zoom** or **Fit Whole Photo** in the
   dialog undoes that. **Enter** saves, **Esc** cancels (and puts the framing back too).
5. **Create Projector Files** writes the warped `01_align` and `02_paint` images.

**Check once:** play `01_align` from the USB drive (not HDMI) and confirm the
green outline still sits on the canvas edges. Some projectors' media players
scale or pad files differently from the HDMI input; if it's off, tell us.

The corners are remembered with the canvas size they were set for. Set them
again if the projector, the easel, or the canvas size changes. Tip: tape around
the projector's feet so you can put it back after a bump.

**After a bump, mid-painting:** open the same photo again. Its canvas size,
shift and zoom are remembered, so the framing comes back exactly. Click
**Set Corners on Projector...**: it starts from the saved corners, with the
photo warped live onto them. Nudge the corners until the projected lines sit
on what is already painted (an eye, a collar edge); Space blinks the photo to
compare. If the whole picture is just a little off (shifted or slightly too
big or small), it can be quicker to press **5** and nudge or zoom the photo
itself with the arrows and =/-. Then **Create Projector Files** again. Tip: during the first setup,
make small pencil marks on the canvas sides where the green centre ticks land;
they are easier to match precisely than rounded canvas corners.

Keep the tilt moderate (under ~20°): the warp fixes the shape, but focus can't
be sharp at both the near and far edges of a steeply tilted canvas.

## Trace with camera (no projector)

Instead of projecting, a camera looks down at the canvas and the screen shows
the photo laid over the live picture, so you see your pencil and hand on top of
the photo. Any webcam works, or a phone used as a webcam (Android 14+: plug in
by USB, then USB options > **Webcam**).

1. Fix the camera above the canvas (a tripod or a phone holder), so the whole
   canvas is in view. Straight overhead is best; a moderate angle is fine.
2. In the dialog, set the canvas size and framing, then click
   **Trace with Camera...**.
3. Drag handles 1-4 onto the canvas corners as the camera sees them (1 = top-left,
   clockwise); arrows nudge. If the canvas looks sideways or upside down, press
   **R** first (it turns the view 90° each time). For a tall canvas, mount the
   phone upright and turn the view: the canvas then fills the picture and shows
   more detail.
   Press **C** when done.
4. Trace. The view zooms to the paper, cutting off the table around it
   (**Z** switches between the paper and the whole camera view). The mouse
   wheel zooms in further and dragging moves the view. **Space** turns the photo
   on and off, **+/-** or the slider set how see-through it is, **C** adjusts
   the corners again (the wheel zooms there too, right-drag moves), **F** is
   full screen, **Esc** closes.

Pick the camera in the **Camera** list at the bottom (or press **N** for the
next one). Each camera keeps its own corners and view turn, and the last camera
and see-through setting are remembered. If the camera or the canvas moves,
press **C** and put the corners back.

Needs OpenCV: on Linux `sudo apt install python3-opencv`; on Windows
`py -m pip install opencv-python-headless`. The rest of the app works without it.

## Setup

```bash
./install_tools.sh      # python3-tk, python3-pil, python3-pil.imagetk (needs sudo)
./prep_painting.py
```

### Windows

1. Install Python from https://www.python.org/downloads/ (keep **tcl/tk** ticked
   in the installer; it is by default).
2. Download this repo (GitHub: **Code → Download ZIP**) and unzip it to your
   user folder, so it ends up as `C:\Users\<name>\artprojector` (type
   `%USERPROFILE%` in File Explorer's address bar to get there; rename
   `artprojector-main` to `artprojector`). Avoid Documents and Desktop: OneDrive
   often redirects them, which makes the folder hard to find and can sync or
   lock files. To update later, download and unzip again over the same folder;
   settings live in `%APPDATA%\artprojector` and are kept.
3. Double-click `run_windows.bat`. The first run installs Pillow, then the app
   starts. Or from a terminal: `py -m pip install pillow` then `py prep_painting.py`.
   Tip: right-click `run_windows.bat` → Send to → Desktop (create shortcut).

## Projector computer

A laptop left connected to the projector by HDMI replaces the USB drive:

1. Connect by HDMI and extend the desktop to the projector (Windows: Win+P →
   **Extend**). Set the projector display to **1920x1080, scale 100%**.
2. On the projector: keystone 0, digital zoom off.
3. Stop the screen going dark mid-painting: set screen off and sleep to
   **Never** when plugged in (Windows: Settings → System → Power). Turning off
   notifications keeps pop-ups off the canvas.
4. After **Create Projector Files**, answer **Yes** to *Show on the projector
   now?* To show a painting again later, pick its `01_align_…` or `02_paint_…`
   file when the app starts: it opens straight in the projector view.

In the projector view: drag the window to the projector and press **F** (or
double-click) for full screen, which shows only the image, 1:1, with no mouse
pointer. **A** = align image, **P** = paint image. **Space** switches the
projection off and on, to check the painting without the projected light (no
need to cover the lens); **B** or **.** do the same, so the "blank screen"
button on a presentation remote works too. **Esc** leaves full screen; Esc
again closes.
