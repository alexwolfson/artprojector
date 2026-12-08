# artprojector

Prepares a reference photo for painting with a projector.

`prep_painting.py` asks for a photo, then opens a dialog to pick the canvas
size and orientation and to shift/zoom the photo inside it (live preview with
rule-of-thirds guides). It writes two 1920x1080 JPGs next to the photo:

- `01_align_<name>_<WxH>.jpg`: the image with a green border and centre ticks,
  for lining the projector up with the physical canvas
- `02_paint_<name>_<WxH>.jpg`: the same image without marks, in the same
  position, for painting

Copy both to a USB drive for the projector.

## Exact size (small canvases)

By default the image is drawn 600 px tall and you set the projector distance by
eye. For an exact fit, especially on small canvases:

1. Put the projector where you'll paint (as close as it will focus for small
   canvases).
2. In the dialog, click **Save Calibration Image...**, project it, and measure
   the ruler from the first to the last tick (1000 px) in inches. Fractions
   are fine: `12 3/16`, `12-3/16`, `12.1875` (same for canvas width/height).
3. Enter that as **Measured ruler** and tick **Project at exact canvas size**.
   The box is then drawn at the canvas's real size in pixels; the dialog shows
   the largest canvas that fits at that distance.

The measurement is remembered in `~/.config/artprojector/settings.json`. Measure
again whenever the projector moves.

## Setup

```bash
./install_tools.sh      # python3-tk, python3-pil, python3-pil.imagetk (needs sudo)
./prep_painting.py
```
