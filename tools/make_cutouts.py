#!/usr/bin/env python3
"""Cut every product photo out of its white background and write transparent WebP files to web/media/cutouts/.

The cut-outs are used on the public front page (floating products with soft shadows). Run it again after adding or
replacing a photo in web/media/products/:   python tools/make_cutouts.py
Needs Pillow and numpy (build-time only; the server itself has no dependencies).
"""
import sys
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
SRC, DST = ROOT / "web/media/products", ROOT / "web/media/cutouts"
WHITE = 244          # a pixel counts as background when every channel is at least this bright and it touches the border region
MAXDIM = 560


def components(mask):
    """Label 4-connected components; returns (labels, sizes)."""
    h, w = mask.shape
    lab = np.zeros((h, w), np.int32)
    sizes = [0]
    n = 0
    for sy, sx in zip(*np.nonzero(mask)):
        if lab[sy, sx]:
            continue
        n += 1
        q = deque([(sy, sx)])
        lab[sy, sx] = n
        c = 0
        while q:
            y, x = q.popleft()
            c += 1
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not lab[ny, nx]:
                    lab[ny, nx] = n
                    q.append((ny, nx))
        sizes.append(c)
    return lab, sizes


def cut(path):
    im = Image.open(path).convert("RGB")
    k = MAXDIM / max(im.size)
    if k < 1:
        im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
    a = np.asarray(im)
    white = (a >= WHITE).all(axis=2)
    h, w = white.shape
    # background = white pixels connected to the border
    lab, sizes = components(white)
    border = set(lab[0, :]) | set(lab[-1, :]) | set(lab[:, 0]) | set(lab[:, -1])
    border.discard(0)
    bg = np.isin(lab, list(border)) if border else np.zeros_like(white)
    fg = ~bg
    # keep the real parts only (drops specks and loose strings), fill pin-holes inside
    lab, sizes = components(fg)
    big = max(sizes)
    keep = np.zeros_like(fg)
    for i, s in enumerate(sizes):
        if i and s >= big * 0.06:
            keep |= lab == i
    holes, hs = components(~keep)
    outside = set(holes[0, :]) | set(holes[-1, :]) | set(holes[:, 0]) | set(holes[:, -1])
    for i, s in enumerate(hs):
        if i and i not in outside and s < h * w * 0.02:
            keep |= holes == i
    # soft edge: shave the pale anti-aliased rim by one pixel, then feather
    m = Image.fromarray((keep * 255).astype(np.uint8))
    m = m.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(0.9))
    out = im.convert("RGBA")
    out.putalpha(m)
    box = out.getchannel("A").point(lambda v: 255 if v > 24 else 0).getbbox()
    if box:
        pad = 6
        box = (max(0, box[0] - pad), max(0, box[1] - pad), min(out.width, box[2] + pad), min(out.height, box[3] + pad))
        out = out.crop(box)
    return out


def main():
    DST.mkdir(parents=True, exist_ok=True)
    files = sorted(SRC.glob("*.webp")) + sorted(SRC.glob("*.png")) + sorted(SRC.glob("*.jpg"))
    only = set(sys.argv[1:])
    n = 0
    for f in files:
        if only and f.stem not in only:
            continue
        cut(f).save(DST / (f.stem + ".webp"), "WEBP", quality=88, method=5)
        n += 1
    print(f"{n} cut-outs written to {DST}")


if __name__ == "__main__":
    main()
