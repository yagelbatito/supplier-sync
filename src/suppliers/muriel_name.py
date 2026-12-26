# -*- coding: utf-8 -*-
"""Erase the supplier name 'מוריאל אומנות' from Muriel photos, keeping the sizes.

Muriel prints its name above the dimensions (גובה / גודל) on a white background.
The name is found by its shape (reference pictures of the printed words, one per
typeface Muriel uses, tried at many sizes), so only those words are painted over: the dimensions, the product
and photos without the name are left alone.
"""
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

_REFS = [Path(__file__).parent / "assets" / f"muriel_name_{n}.png" for n in (1, 2)]
_MIN_SCORE = 0.72          # how closely the shape must match the reference
_MIN_COARSE = 0.55         # same, for the first quick pass on a small copy
_NAME_WIDTHS = np.arange(0.15, 0.80, 0.012)   # name width / picture width
_MIN_BACKGROUND = 225      # the name must sit on a light, plain background


@lru_cache(maxsize=1)
def _references():
    refs = [cv2.imread(str(p), cv2.IMREAD_GRAYSCALE) for p in _REFS]
    if any(r is None for r in refs):
        raise FileNotFoundError(f"missing reference picture: {_REFS}")
    return refs


def _search(bgr, work_width, candidates):
    """Best (score, box, (ref, name width)) at each candidate size, best first."""
    H, W = bgr.shape[:2]
    k = work_width / W
    gray = cv2.resize(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), (work_width, max(1, round(H * k))),
                      interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
    found = []
    for n, frac in candidates:
        ref = _references()[n]
        w = round(frac * work_width)
        h = round(ref.shape[0] * w / ref.shape[1])
        if h < 6 or h >= gray.shape[0] or w >= work_width:
            continue
        t = cv2.resize(ref, (w, h), interpolation=cv2.INTER_AREA if w < ref.shape[1] else cv2.INTER_CUBIC)
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(gray, t, cv2.TM_CCOEFF_NORMED))
        found.append((float(score), tuple(round(v / k) for v in (x, y, w, h)), (n, frac)))
    return sorted(found, key=lambda f: -f[0])


def find_name(bgr):
    """Return (score, (x, y, w, h)) of the best match for the printed name."""
    coarse = _search(bgr, 300, [(n, f) for n in range(len(_REFS)) for f in _NAME_WIDTHS])
    if not coarse:
        return 0.0, None
    if coarse[0][0] < _MIN_COARSE:          # clearly not here: skip the slow, exact pass
        return coarse[0][0], coarse[0][1]
    near = [(n, f + d) for _, _, (n, f) in coarse[:2] for d in (-0.008, -0.004, 0, 0.004, 0.008)]
    score, box, _ = _search(bgr, 700, near)[0]
    return score, box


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
        area = img[y0:y1, x0:x1]
        background = np.median(area.reshape(-1, 3), axis=0)
        if background.min() < _MIN_BACKGROUND:
            break
        if out is None:
            out = bgr.copy()
        spread = max(5, h // 8)     # also covers the faint compression halo
        # Fill only the letters, from the background around them, so shading and
        # off-white walls don't end up with a visible rectangle.
        ink = (np.abs(area.astype(int) - background).max(axis=2) > 3).astype(np.uint8)
        mask = np.zeros((H, W), np.uint8)
        mask[y0:y1, x0:x1] = cv2.dilate(ink, np.ones((spread, spread), np.uint8))
        out = cv2.inpaint(out, mask, 5, cv2.INPAINT_TELEA)
    return out


def erase_name_bytes(raw):
    """Image bytes in, cleaned JPEG bytes out. None = no name found, keep the original."""
    out = erase_name(cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR))
    if out is None:
        return None
    ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return buf.tobytes() if ok else None
