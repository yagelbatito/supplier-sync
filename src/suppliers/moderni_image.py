"""Remove the supplier's print (SKU, price, name, arrival date) from a Moderni photo.

The print sits in one of three places: a caption strip at the bottom (or top),
over the last rows of the photo itself, or beside a product on a plain backdrop.
A caption is cropped away; print beside a product is painted with the backdrop.
"""
import cv2
import numpy as np

EDGE = 0.76          # print starting below this share of the height is a caption


def _pad(box, H, W, k=0.45):
    x0, y0, x1, y1 = box
    p = int(k * min(y1 - y0, 0.05 * H)) + 3
    return max(0, int(x0) - p), max(0, int(y0) - p), min(W, int(x1) + p), min(H, int(y1) + p)


def _line(boxes) -> float:
    return float(np.median([b[3] - b[1] for b in boxes]))


def _backdrop(img):
    """The colour of a studio backdrop, or None when it is not a studio photo."""
    H, W = img.shape[:2]
    h, w = max(2, H // 60), max(2, W // 60)
    rim = np.vstack([img[:h].reshape(-1, 3), img[:, :w].reshape(-1, 3), img[:, -w:].reshape(-1, 3)]).astype(int)
    mid = np.median(rim, 0)
    return mid if mid.min() > 205 and (np.abs(rim - mid).max(1) < 16).mean() > 0.9 else None


def _more_print(img, boxes, back):
    """Print on a plain backdrop that the reader missed (mostly the Hebrew name):
    small dark marks on the same lines as the print it did read."""
    H, W = img.shape[:2]
    line = _line(boxes)
    y0 = max(0, int(min(b[1] for b in boxes) - 1.8 * line))
    y1 = min(H, int(max(b[3] for b in boxes) + 1.8 * line))
    ink = (np.abs(img[y0:y1].astype(int) - back).max(2) > 28).astype(np.uint8)
    n, _, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(ink, np.ones((3, 3), np.uint8)))
    out = []
    for x, y, w, h, _a in st[1:n]:
        near = any(b[1] - 1.8 * line <= y0 + y + h / 2 <= b[3] + 1.8 * line for b in boxes)
        if near and h < 1.7 * line and w < 8 * line and y > 0 and (y + h < y1 - y0 or y1 == H):
            out.append((x, y0 + y, x + w, y0 + y + h))
    return out


def _caption_top(img, y, line, step):
    """Walk from the print towards the photo until the light caption strip ends.
    Lines of print the reader missed are walked over: they are no taller than a
    line and have clean strip on both sides."""
    H = img.shape[0]
    y = min(max(y, 0), H - 1)
    strip = np.median(img[y], 0)
    if strip.min() < 200:
        return None

    def flat(r):
        return (np.abs(img[r].astype(int) - strip).max(1) < 14).mean() > 0.985

    run, passed, k, lim = 0, y, 0, int(0.25 * H)
    r = y
    while 0 < r < H - 1 and k < lim:
        if flat(r):
            if run:
                passed = r
            run = 0
        else:
            run += 1
            if run > 2.0 * line:
                return r - step * run
        r += step
        k += 1
    return passed


def _paint(img, box, back=None):
    H, W = img.shape[:2]
    x0, y0, x1, y1 = _pad(box, H, W)
    if back is not None:
        img[y0:y1, x0:x1] = back
        return img
    m = 6
    ring = np.vstack([img[max(0, y0 - m):y0, x0:x1].reshape(-1, 3), img[y1:y1 + m, x0:x1].reshape(-1, 3),
                      img[y0:y1, max(0, x0 - m):x0].reshape(-1, 3), img[y0:y1, x1:x1 + m].reshape(-1, 3)])
    mid = np.median(ring, 0)
    if (np.abs(ring.astype(int) - mid).max(1) < 10).mean() > 0.95:
        img[y0:y1, x0:x1] = mid
        return img
    mask = np.zeros((H, W), np.uint8)
    mask[y0:y1, x0:x1] = 255
    return cv2.inpaint(img, mask, 7, cv2.INPAINT_TELEA)


def _product_beside(img, low) -> bool:
    """Does the product reach down into the lines of the caption?"""
    H, W = img.shape[:2]
    y = min(_pad(b, H, W)[1] for b in low)
    line = _line(low)
    part = img[y:]
    strip = np.median(part.reshape(-1, 3), 0)
    ink = (np.abs(part.astype(int) - strip).max(2) > 45).astype(np.uint8)
    n, _, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(ink, np.ones((3, 3), np.uint8)))
    return any((t == 0 and h > 0.5 * line) or h > 2 * line for _x, t, _w, h, _a in st[1:n])


def _cut_caption(img, low, back):
    H, W = img.shape[:2]
    y = min(_pad(b, H, W)[1] for b in low)
    strip = np.median(img[y], 0)
    if np.abs(strip - back).max() > 3:           # a strip of its own: cut all of it
        y = min(y, _caption_top(img, y, _line(low), -1) or y) - max(2, H // 250)
    return img[:y]


def clean(img, boxes, mode: str = ""):
    """``boxes``: the print, as (x0, y0, x1, y1) in pixels. ``mode``: "paint" never
    crops, "crop" always does, "" decides from the photo."""
    img = img.copy()
    H, W = img.shape[:2]
    if not boxes:
        return img
    back = None if mode == "crop" else _backdrop(img)
    if back is not None:
        low = [b for b in boxes if b[1] >= EDGE * H]
        if low and mode != "paint" and len(low) == len(boxes) and not _product_beside(img, low):
            return _cut_caption(img, low, back)
        for b in list(boxes) + _more_print(img, boxes, back):
            img = _paint(img, b, back)
        return img
    if mode == "paint":
        for b in boxes:
            img = _paint(img, b)
        return img
    line = _line(boxes)
    low = [b for b in boxes if b[1] >= EDGE * H]
    high = [b for b in boxes if b[3] <= 0.2 * H]
    if high and max(b[2] for b in high) - min(b[0] for b in high) <= 0.21 * W:
        high = []                      # one small word in a corner: paint it, keep the photo
    for b in boxes:
        if b not in low and b not in high:
            img = _paint(img, b)
    top, bottom, gap = 0, H, max(2, H // 250)
    if low:
        y = min(_pad(b, H, W)[1] for b in low)
        bottom = min(y, _caption_top(img, y, line, -1) or y) - gap
    if high:
        y = max(_pad(b, H, W)[3] for b in high)
        top = max(y, _caption_top(img, y, line, 1) or y) + gap
    return img[top:bottom] if bottom - top > 0.5 * H else img[: min(_pad(b, H, W)[1] for b in low)] if low else img
