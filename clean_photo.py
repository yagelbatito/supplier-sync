"""Turn an M.M.S original into a store photo: no sale sticker, no price tags, no info
strip and no small inset picture. The holes are filled by the LaMa model."""
import cv2
import numpy as np
import torch

import threading

_model, _lock = None, threading.Lock()


def strip_top(img):
    """(first row, colour) of the supplier's info strip: flat, dark, down to the bottom edge."""
    H, W = img.shape[:2]
    a = img.astype(int)
    low = a[int(H * .97):].reshape(-1, 3)
    low = low[low.max(1) < 75]
    if len(low) < .3 * W * H * .03:
        return None, None
    colour = np.median(low, 0)
    same = (np.abs(a - colour).max(2) < 14).mean(1)
    y, top, miss = H - 1, H, 0
    while y > H * .45 and miss <= H * .012:
        if same[y] > .4:
            top, miss = y, 0
        else:
            miss += 1
        y -= 1
    return (top, colour) if H - top > .04 * H else (None, None)


def inset_mask(img, top, colour):
    """Mask of the small round or square picture that sits on the strip's left end, or None."""
    H, W = img.shape[:2]
    band = (np.abs(img[top:, :int(W * .42)].astype(int) - colour).max(2) > 25).astype(np.uint8)
    band = cv2.morphologyEx(band, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(band)
    mask = np.zeros((H, W), np.uint8)
    for x, y, w, h, area in stats[1:n]:
        if y > .02 * H or not .1 * W < w < .4 * W or h < .02 * H or area < .5 * w * h:
            continue
        part = band[y:y + h, x:x + w]
        width_low = part[int(h * .93):].any(0).sum()
        pad = round(.008 * W)
        if width_low < .8 * w:                              # round: fit a circle to its edge
            pts = np.array([(c, r) for r in range(2, h) for c in (part[r].argmax(), w - 1 - part[r][::-1].argmax())], float)
            A = np.c_[2 * pts, np.ones(len(pts))]
            cx, cy, k = np.linalg.lstsq(A, (pts ** 2).sum(1), rcond=None)[0]
            r = (k + cx * cx + cy * cy) ** .5
            if not .05 * W < r < .22 * W:
                continue
            cv2.circle(mask, (round(x + cx), round(top + y + cy)), round(r + 1.5 * pad), 255, -1)
        else:                                               # square: its top is the strongest edge above the strip
            grey = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(float)[:, x + 4:x + w - 4]
            lo, hi = max(1, top - int(1.3 * w)), top - 3
            step = np.median(np.abs(grey[lo + 1:hi + 1] - grey[lo - 1:hi - 1]), axis=1)
            y0 = lo + int(step.argmax())
            cv2.rectangle(mask, (max(0, x - pad), y0 - 2 * pad), (x + w + pad, H), 255, -1)
    return mask if mask.any() else None


def fill(img, mask):
    global _model
    with _lock:
      if _model is None:
          _model = torch.jit.load("big-lama.pt", map_location="cpu").eval()
    H, W = img.shape[:2]
    out = img.copy()
    n, label = cv2.connectedComponents(mask)
    for i in range(1, n):
        m = ((label == i) * 255).astype(np.uint8)
        ys, xs = np.where(m > 0)
        pad = int(max(np.ptp(ys), np.ptp(xs)) * 1.3)
        y0, y1, x0, x1 = max(0, ys.min() - pad), min(H, ys.max() + pad), max(0, xs.min() - pad), min(W, xs.max() + pad)
        c, m, all_m = out[y0:y1, x0:x1], m[y0:y1, x0:x1], mask[y0:y1, x0:x1]
        k = min(1, 768 / max(c.shape[:2]))
        s = cv2.resize(c, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        sm = (cv2.resize(all_m, (s.shape[1], s.shape[0])) > 0).astype(np.float32)
        h, w = s.shape[:2]
        edge = (0, -h % 8, 0, -w % 8, cv2.BORDER_REFLECT)
        a = cv2.copyMakeBorder(s, *edge)[..., ::-1].astype(np.float32) / 255
        b = cv2.copyMakeBorder(sm, *edge)
        with torch.inference_mode():
            o = _model(torch.from_numpy(a.copy()).permute(2, 0, 1)[None], torch.from_numpy(b)[None, None])[0]
        o = np.clip(o.permute(1, 2, 0).numpy()[:h, :w, ::-1], 0, 1) * 255
        o = cv2.resize(o, (c.shape[1], c.shape[0]), interpolation=cv2.INTER_CUBIC)
        f = np.clip(cv2.GaussianBlur((m > 0).astype(np.float32), (0, 0), max(1, .004 * W)) * 2, 0, 1)[..., None]
        out[y0:y1, x0:x1] = np.clip(f * o + (1 - f) * c, 0, 255).astype(np.uint8)
    return out


def clean(img, circle=None, boxes=(), tight=False):
    """circle and boxes are measured on the picture with its longer side at 1000."""
    k = min(1, 1900 / max(img.shape[:2]))
    img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else img
    q = max(img.shape[:2]) / 1000
    mask = np.zeros(img.shape[:2], np.uint8)
    if circle:
        x, y, r = (v * q for v in circle)
        cv2.circle(mask, (round(x), round(y)), round(r * (1.03 if tight else 1.15)), 255, -1)
        if not tight:
            cv2.circle(mask, (round(x + .06 * r), round(y + .08 * r)), round(r * 1.12), 255, -1)
    for x0, y0, x1, y1 in boxes:
        cv2.rectangle(mask, (int(x0 * q), int(y0 * q)), (int(x1 * q), int(y1 * q)), 255, -1)
    top, colour = strip_top(img)
    if top:
        inset = inset_mask(img, top, colour)
        cut = top - max(2, round(.004 * img.shape[0]))
        img, mask = img[:cut], mask[:cut]
        if inset is not None:
            mask |= inset[:cut]
    out = fill(img, mask) if mask.any() else img
    k = min(1, 1600 / max(out.shape[:2]))
    return cv2.resize(out, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else out
