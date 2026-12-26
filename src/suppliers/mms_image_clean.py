# -*- coding: utf-8 -*-
"""Clean M.M.S product images: remove the supplier's promo overlays.

Two overlays appear on M.M.S source images:
  1. a round black "חיסול מלאי" clearance BADGE in the top-right (with yellow
     text + a wholesale price; other sales use red text or other colours), and
  2. a dark INFO BANNER across the bottom (name / model / dimensions + thumbnails).

`clean()` removes both: the badge is found by its shape (a solid disc with print on
it, any colour, anywhere in the photo) and replaced with matching background; the bottom banner (a dark,
low-saturation band spanning the width) is cropped off. It also OCRs the price
printed inside the badge (via GPT vision) — that is the wholesale/clearance price,
which the owner doubles for the store price.
"""
import base64
import json

import cv2
import numpy as np


def _disc(shape, cx, cy, r):
    m = np.zeros(shape[:2], np.uint8)
    cv2.circle(m, (round(cx), round(cy)), round(r), 255, -1)
    return m


def _fills(hsv):
    """The colours M.M.S stickers come in, as masks."""
    h, s, v = cv2.split(hsv)
    return (v < 85,
            ((h < 9) | (h > 170)) & (s > 130) & (v > 90),
            (h > 18) & (h < 36) & (s > 130) & (v > 140))


def _badge_score(img, fills, circle):
    """(score, edge) of a circle as a sticker: one solid colour up to a clean rim,
    print in the middle, and a visible edge all round. (0, 0) when it isn't one."""
    H, W = img.shape[:2]
    cx, cy, r = circle
    if min(cx - r, cy - r, W - cx - r, H - cy - r) < -0.15 * r:
        return 0, 0
    inside = _disc(img.shape, cx, cy, r * 0.93) > 0
    fill = max(fills, key=lambda f: f[inside].mean())
    share = fill[inside].mean()
    rim = inside & (_disc(img.shape, cx, cy, r * 0.82) == 0)
    middle = _disc(img.shape, cx, cy, r * 0.6) > 0
    if not 0.55 <= share <= 0.97 or fill[rim].mean() < 0.86 or fill[middle].mean() > 0.93:
        return 0, 0
    t = np.linspace(0, 2 * np.pi, 72, endpoint=False)

    def ring(q):
        x = np.clip((cx + q * r * np.cos(t)).astype(int), 0, W - 1)
        y = np.clip((cy + q * r * np.sin(t)).astype(int), 0, H - 1)
        return img[y, x].astype(int)
    edge = (np.abs(ring(0.9) - ring(1.12)).max(axis=1) > 28).mean()
    return (share + edge, edge) if edge > 0.55 else (0, 0)


def find_badge(img):
    """((cx, cy, r), sure) of the round sale sticker, or (None, False).

    Works for any sticker colour and any text colour. When `sure` is False the
    circle only looks like a sticker and must be confirmed before removing it."""
    k = 500 / max(img.shape[:2])
    im = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
    hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
    fills = _fills(hsv)
    side = min(im.shape[:2])
    r_min, r_max = int(0.07 * side), int(0.27 * side)
    best, best_edge, best_circle = 0, 0, None

    def consider(circles):
        nonlocal best, best_edge, best_circle
        for circle in circles:
            score, edge = _badge_score(im, fills, circle)
            if score > best:
                best, best_edge, best_circle = score, edge, circle

    for fill in fills:              # stickers that stand apart from the scene
        mask = cv2.morphologyEx(fill.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        found = [cv2.minEnclosingCircle(c)
                 for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]]
        consider((x, y, r) for (x, y), r in found if r_min <= r <= r_max)
    channels = [cv2.medianBlur(c, 5) for c in (cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), hsv[..., 1], hsv[..., 2])]
    for votes in (40, 28, 20, 14):  # stickers that touch something of the same colour
        for channel in channels:
            circles = cv2.HoughCircles(channel, cv2.HOUGH_GRADIENT, dp=1.2, minDist=8, param1=80,
                                       param2=votes, minRadius=r_min, maxRadius=r_max)
            if circles is not None:
                consider(circles[0][:80])
        if best_circle is not None:
            break
    if best_circle is None:
        return None, False
    return tuple(float(v) / k for v in best_circle), bool(best > 1.6 and best_edge > 0.7)


def detect_circle(img):
    """(cx, cy, r) of a sale sticker we are sure about, or None."""
    circle, sure = find_badge(img)
    return tuple(round(v) for v in circle) if sure else None


def detect_banner(img):
    """Top y of the bottom info banner (dark, greyish, full-width), or None."""
    H, W = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    dark = (gray < 95) & (hsv[:, :, 1] < 60)
    frac = dark.mean(axis=1)
    top = None
    for y in range(H - 1, int(0.5 * H), -1):
        if frac[y] > 0.6:
            top = y
        elif top is not None:
            break
    if top is None or (H - top) < 0.08 * H:
        return None
    return top


def _membrane(diff, hole):
    """Spread the values around the hole smoothly into it."""
    h, w = hole.shape
    k = min(1, 96 / max(h, w))
    size = (max(4, int(w * k)), max(4, int(h * k)))
    m = cv2.dilate(cv2.resize(hole.astype(np.uint8), size, interpolation=cv2.INTER_NEAREST),
                   np.ones((3, 3), np.uint8)) > 0
    d = cv2.resize(cv2.GaussianBlur(diff, (0, 0), 2), size, interpolation=cv2.INTER_AREA)
    if m.all():
        return np.zeros_like(diff)
    d[m] = d[~m].mean(axis=0)
    for _ in range(3000):
        d[m] = cv2.blur(d, (3, 3), borderType=cv2.BORDER_REPLICATE)[m]
    return cv2.resize(d, (w, h), interpolation=cv2.INTER_CUBIC)


def remove_circle(img, circle):
    """Replace the sticker (and its soft shadow) with matching background.

    The best-matching piece of the same photo is copied in and its brightness is
    blended to the surroundings, so textured walls stay textured. The hole is kept
    tight: a wide one used to eat into the product next to the sticker."""
    cx, cy, r = circle
    H, W = img.shape[:2]
    hole = cv2.bitwise_or(_disc(img.shape, cx, cy, r * 1.05),
                          _disc(img.shape, cx + 0.07 * r, cy + 0.08 * r, r * 1.07))
    reach = int(r * 1.32)
    x0, y0 = max(0, int(cx) - reach), max(0, int(cy) - reach)
    x1, y1 = min(W, int(cx) + reach), min(H, int(cy) + reach)
    q = min(1, 60 / r)              # look for the matching piece on a small copy
    small = cv2.resize(img, None, fx=q, fy=q, interpolation=cv2.INTER_AREA).astype(np.float32)
    small_hole = cv2.resize(hole, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_NEAREST)
    sx0, sx1, sy0, sy1 = (round(v * q) for v in (x0, x1, y0, y1))
    around = (small_hole[sy0:sy1, sx0:sx1] == 0).astype(np.float32)
    distance = cv2.matchTemplate(small, small[sy0:sy1, sx0:sx1], cv2.TM_SQDIFF, mask=cv2.merge([around] * 3))
    overlap = cv2.matchTemplate((small_hole > 0).astype(np.float32), 1 - around, cv2.TM_CCORR)
    distance[(overlap > 0.5) | ~np.isfinite(distance)] = np.inf
    if not np.isfinite(distance).any():
        return cv2.inpaint(img, hole, 7, cv2.INPAINT_TELEA)
    sy, sx = np.unravel_index(np.argmin(distance), distance.shape)
    h, w = y1 - y0, x1 - x0
    sx, sy = min(round(sx / q), W - w), min(round(sy / q), H - h)
    here, piece = (a.astype(np.float32) for a in (img[y0:y1, x0:x1], img[sy:sy + h, sx:sx + w]))
    local = hole[y0:y1, x0:x1] > 0
    filled = piece + _membrane(here - piece, local)
    soft = np.clip(cv2.GaussianBlur(local.astype(np.float32), (0, 0), max(1.0, 0.012 * w)) * 2, 0, 1)[..., None]
    out = img.copy()
    out[y0:y1, x0:x1] = np.clip(soft * filled + (1 - soft) * here, 0, 255).astype(np.uint8)
    return out


_STICKER_PROMPT = ('Is there a sale sticker or promotional badge placed on top of this product photo by the seller '
                   '(for example "NOVEMBER SALE", "מבצע", "חיסול מלאי", or a price in ₪)? Text that is part of '
                   'the product itself (a clock face, a printed picture, a book) does not count. '
                   'Answer with JSON only: {"sticker": true} or {"sticker": false}')


def has_sticker(img, ai):
    """Ask the vision model. True / False, or None when there is no clear answer."""
    k = min(1, 800 / max(img.shape[:2]))
    ok, buf = cv2.imencode(".jpg", cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA))
    uri = "data:image/jpeg;base64," + base64.b64encode(buf).decode()
    raw = ai.chat_messages([{"role": "user", "content": [
        {"type": "text", "text": _STICKER_PROMPT}, {"type": "image_url", "image_url": {"url": uri}}]}],
        max_tokens=30, temperature=0, json_mode=True)
    try:
        answer = json.loads(raw).get("sticker")
    except Exception:
        return None
    return answer if isinstance(answer, bool) else None


def strip_badge(img, ai=None):
    """Remove the sale sticker. Returns (clean_img, circle_or_None).
    With `ai`, a circle is removed only if the model agrees it is a sticker;
    without it, only circles we are sure about are removed."""
    circle, sure = find_badge(img)
    if circle is None:
        return img, None
    if ai is not None and getattr(ai, "available", False):
        cx, cy, r = circle
        crop = img[max(0, int(cy - 1.2 * r)):int(cy + 1.2 * r), max(0, int(cx - 1.2 * r)):int(cx + 1.2 * r)]
        answer = has_sticker(crop, ai)
        sure = sure if answer is None else answer
    return (remove_circle(img, circle), circle) if sure else (img, None)


def read_circle_price(img, circle, ai):
    """Price (int ₪) printed inside the badge via GPT vision, or None."""
    if ai is None or not getattr(ai, "available", False):
        return None
    cx, cy, r = circle
    crop = img[max(0, cy - r):cy + r, max(0, cx - r):cx + r]
    ok, buf = cv2.imencode(".jpg", crop)
    if not ok:
        return None
    uri = "data:image/jpeg;base64," + base64.b64encode(buf).decode()
    msg = [{"role": "user", "content": [
        {"type": "text", "text": "בתמונה עיגול פרסום של ספק. קרא את הטקסט. אם מופיע "
         "מחיר בשקלים (₪) החזר את המספר. החזר JSON בלבד: "
         "{\"price\": <מספר שלם או null>}"},
        {"type": "image_url", "image_url": {"url": uri}}]}]
    raw = ai.chat_messages(msg, max_tokens=120, temperature=0, json_mode=True)
    try:
        v = json.loads(raw).get("price")
        return int(v) if v not in (None, "", 0) else None
    except Exception:
        return None


def clean(img, ai=None):
    """Remove badge + banner. Returns (clean_img, info) where info has keys
    circle, banner (bool/coords) and circle_price (int or None)."""
    info = {"circle": None, "banner": None, "circle_price": None}
    out = img
    c = detect_circle(out)
    if c:
        info["circle"] = c
        info["circle_price"] = read_circle_price(out, c, ai)
        out = remove_circle(out, c)
    b = detect_banner(out)
    if b is not None:
        info["banner"] = b
        out = out[:b]
    return out, info
