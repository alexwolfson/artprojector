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

## Setup

```bash
./install_tools.sh      # python3-tk, python3-pil, python3-pil.imagetk (needs sudo)
./prep_painting.py
```
