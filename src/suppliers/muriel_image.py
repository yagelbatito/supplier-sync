# -*- coding: utf-8 -*-
"""Muriel image cleaning: crop the 'מוריאל אומנות' text band off a product photo.

Muriel furniture photos put the supplier name + dimensions on a light band above
(sometimes below) the product. crop_bands() finds the product — the longest run
of content rows — and crops to it, dropping the light text band(s). It is gated
so it only fires on a real light header/footer: lifestyle room scenes and photos
with no band are returned unchanged (None).

Shared by muriel_sync.py (import time, so new products come in clean) and
muriel_crop_all.py (one-off cleanup of products already on the store).
"""
import cv2
import numpy as np

_INK = 0.04          # a row counts as "content" if >4% of its pixels are non-white
_MIN_PRODUCT = 0.15  # the product block must be at least this fraction of height
                     # (wide/landscape Muriel photos put the product in the lower ~22%)
_MIN_TRIM = 0.05     # crop only if it removes at least this fraction of height
_LIGHT = 170         # a band this bright (0-255) counts as a white text header/footer


def crop_bands(bgr):
    """Return the product cropped free of the light text band(s), or None when
    there is no band to crop (already clean, or a dark/lifestyle scene)."""
    if bgr is None or bgr.ndim != 3:
        return None
    H, W = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    cov = (gray < 225).mean(axis=1)
    runs, i = [], 0
    while i < H:
        if cov[i] > _INK:
            j = i
            while j < H and cov[j] > _INK:
                j += 1
            runs.append((i, j, j - i))
            i = j
        else:
            i += 1
    if not runs:
        return None
    runs.sort(key=lambda r: -r[2])
    a, b, ln = runs[0]
    if ln < _MIN_PRODUCT * H:
        return None
    # Muriel puts the 'מוריאל אומנות' name + dimensions on a light band ABOVE the
    # product. Crop that top band and keep everything below it (thin legs that fall
    # under the per-row ink threshold are kept, because we crop to the image bottom,
    # not to the content block). The band above the product must be light (a real
    # white header, not a dark scene) and thick enough to be worth trimming.
    if a < _MIN_TRIM * H:            # product starts near the top → no header
        return None
    if gray[:a].mean() < _LIGHT:     # region above product isn't a white header
        return None
    a2 = min(H - 1, a + int(0.006 * H))   # shave a hair in to kill a text sliver
    return bgr[a2:H]


def crop_bytes(raw):
    """Decode image bytes, crop bands, return cleaned JPEG bytes or None (no change)."""
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    out = crop_bands(img)
    if out is None:
        return None
    ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 90])
    return buf.tobytes() if ok else None
