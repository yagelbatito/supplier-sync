# -*- coding: utf-8 -*-
"""Erase the supplier name 'מוריאל אומנות' from Muriel photos, keeping the sizes.

Muriel prints its name above the dimensions (גובה / גודל) on a white background.
The name is found by its shape (a reference picture of the printed words, tried
at many sizes), so only those words are painted over: the dimensions, the product
and photos without the name are left alone.
"""
from pathlib import Path

import cv2
import numpy as np

_REF = Path(__file__).parent / "assets" / "muriel_name.png"
_MIN_SCORE = 0.72          # how closely the shape must match the reference
_WORK_WIDTH = 700          # search is done on a copy of this width
_NAME_WIDTHS = np.arange(0.12, 0.80, 0.012)   # name width / picture width
_MIN_BACKGROUND = 225      # the name must sit on a light, plain background


def find_name(bgr):
    """Return (score, (x, y, w, h)) of the best match for the printed name."""
    H, W = bgr.shape[:2]
    ref = cv2.imread(str(_REF), cv2.IMREAD_GRAYSCALE)
    if ref is None:
        raise FileNotFoundError(_REF)
    k = _WORK_WIDTH / W
    gray = cv2.resize(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), (_WORK_WIDTH, max(1, round(H * k))),
                      interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
    best = (0.0, None)
    for frac in _NAME_WIDTHS:
        w = round(frac * _WORK_WIDTH)
        h = round(ref.shape[0] * w / ref.shape[1])
        if h < 8 or h >= gray.shape[0]:
            continue
        t = cv2.resize(ref, (w, h), interpolation=cv2.INTER_AREA if w < ref.shape[1] else cv2.INTER_CUBIC)
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(gray, t, cv2.TM_CCOEFF_NORMED))
        if score > best[0]:
            best = (float(score), tuple(round(v / k) for v in (x, y, w, h)))
    return best


def erase_name(bgr):
    """Return a copy without the supplier name, or None when it isn't there."""
    if bgr is None or bgr.ndim != 3:
        return None
    out = None
    for _ in range(3):                      # the name may be printed more than once
        img = bgr if out is None else out
        score, box = find_name(img)
        if score < _MIN_SCORE:
            break
        H, W = img.shape[:2]
        x, y, w, h = box
        px, py = round(w * 0.05), round(h * 0.12)
        x0, x1 = max(0, x - px), min(W, x + w + px)
        y0, y1 = max(0, y - py), min(H, y + h + py)
        area = img[y0:y1, x0:x1].reshape(-1, 3)
        background = np.median(area, axis=0)
        if background.min() < _MIN_BACKGROUND:
            break
        if out is None:
            out = bgr.copy()
        out[y0:y1, x0:x1] = background
    return out


def erase_name_bytes(raw):
    """Image bytes in, cleaned JPEG bytes out. None = no name found, keep the original."""
    out = erase_name(cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR))
    if out is None:
        return None
    ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return buf.tobytes() if ok else None
