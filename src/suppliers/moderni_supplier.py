"""Moderni: a public Google Drive folder of photos, no data feed.

Every photo carries its products as print: a six-digit SKU with the supplier's
price glued to its end (604762790 is 604762 at 790), the size, the Hebrew name,
and sometimes a sale ("מבצע 50%") that the printed price does not include.
A red date is when more stock arrives; the store sells the product anyway.

``config/moderni_catalog.json`` holds the photos that were read and checked by
eye, with a fingerprint of each file. A new or replaced photo is read here, and its products are used only when
the print, the file name and the vision model all agree.
"""
import base64
import hashlib
import html
import io
import json
import logging
import os
import re
from dataclasses import dataclass, field

import cv2
import numpy as np
import requests
from PIL import Image, ImageOps

from src.suppliers.moderni_image import clean

logger = logging.getLogger(__name__)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CATALOG = os.path.join(ROOT, "config", "moderni_catalog.json")

FOLDERS = {
    1: ("ריהוט משלים", "1C6-2czvH2bmRTQi2qfgI3TqQxVXezYkA"),
    2: ("כיסאות כורסאות הדומים", "1qzuU_618pMfLUpK_j2UV4KTEupGpezRy"),
    3: ("מדפים", "1wb2J8QrIO33zcogrn6bKpD4bsS_l-FXb"),
    5: ("מראות", "1dfSiCBi2TL9GWrX10pDd-LxHlpDrjxCw"),
    10: ("שעונים", "1Q6C-nc7v1zlyjmC2U3VOPWobgDaCA5-0"),
    13: ("מנורות", "1nVmHMb8O8V7o94mf9Lw7RR0Ohux1WUap"),
    15: ("עצים דקורטיביים", "1n8adqlwIZY_iEnFa9ZzABMBZ0mtBeOgm"),
    18: ("כדים ואגרטלים", "18XnBs3mui_OD5IBS3coZxFXbmjrl6DK_"),
    19: ("כדי פולי רצפתיים", "1PYIdCV_jbiQuHwg6gJgqi621gzGNWMch"),
    24: ("כלי הגשה וטרוונטין", "1eIMUNRWNcmgT1IuFQDe8gdC95kNiYJmI"),
}
PRICE_MIN, PRICE_MAX = 20, 2500
MAX_SIDE = 1600


def fingerprint(raw: bytes) -> str:
    return hashlib.md5(raw, usedforsecurity=False).hexdigest()


@dataclass
class Item:
    sku: str
    name: str
    price: int                      # the supplier's price, as printed
    size: str = ""
    category: str = ""
    photo: str = ""                 # Drive file id
    hold: str = ""                  # why a person must look first; empty = fine
    discount: float = 0.0           # a printed sale the price does not include yet: 0.5 = half

    def cost(self) -> float:
        return self.price * (1 - self.discount)

    def title(self) -> str:
        if not self.size or 'ס"מ' in self.name:
            return self.name
        return f'{self.name} {"" if "x" in self.size else "גובה "}{self.size} ס"מ'


@dataclass
class Catalog:
    items: list
    photos: dict                    # Drive id → {"boxes": [...], "mode": ""}
    other: dict = field(default_factory=dict)      # Drive id → fingerprint; nothing to sell in it

    def unchanged(self, photo_id: str, raw: bytes) -> bool:
        seen = self.photos[photo_id].get("md5") if photo_id in self.photos else self.other.get(photo_id)
        return seen == fingerprint(raw)


def load_catalog(path: str = CATALOG) -> Catalog:
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    return Catalog([Item(**p) for p in d["products"]], d["photos"], d["other_photos"])


# ── Drive ────────────────────────────────────────────────────────────────────

def parse_listing(page: str) -> list:
    """[(file id, file name)] from Drive's embedded folder view."""
    out = []
    for e in page.split('class="flip-entry"')[1:]:
        i = re.search(r'id="entry-([\w-]+)"', e)
        t = re.search(r'flip-entry-title">([^<]*)<', e)
        if i and t:
            out.append((i.group(1), html.unescape(t.group(1))))
    return out


def list_photos(session=None) -> dict:
    """Drive id → (folder number, file name). Raises when a folder can't be read:
    a missing folder must never look like products that were taken off sale."""
    s = session or requests.Session()
    out = {}
    for num, (_name, fid) in FOLDERS.items():
        r = s.get("https://drive.google.com/embeddedfolderview", params={"id": fid}, timeout=60)
        r.raise_for_status()
        files = [(i, n) for i, n in parse_listing(r.text) if re.search(r"\.(jpe?g|png|webp)$|^\d{5}", n, re.I)]
        if not files:
            raise RuntimeError(f"Moderni folder {num} came back empty")
        out.update({i: (num, n) for i, n in files})
    return out


def download(photo_id: str, session=None) -> bytes:
    r = (session or requests).get("https://drive.usercontent.google.com/download",
                                  params={"id": photo_id, "export": "download"}, timeout=120)
    r.raise_for_status()
    return r.content


def decode(raw: bytes) -> np.ndarray:
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
    im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    return np.array(im)[:, :, ::-1].copy()


def clean_photo(img: np.ndarray, info: dict) -> bytes:
    H, W = img.shape[:2]
    boxes = [(b[0] * W, b[1] * H, b[2] * W, b[3] * H) for b in info["boxes"]]
    ok, buf = cv2.imencode(".jpg", clean(img, boxes, info.get("mode", "")), [cv2.IMWRITE_JPEG_QUALITY, 88])
    if not ok:
        raise RuntimeError("could not encode the photo")
    return buf.tobytes()


# ── reading a new photo ──────────────────────────────────────────────────────

def file_skus(name: str) -> list:
    """The SKUs a file name lists: "551773.775.774.jpg" → 551773, 551775, 551774."""
    base = re.sub(r"\(\d+\)", "", re.sub(r"\.(jpe?g|png|webp)$", "", name, flags=re.I))
    out, last = [], None
    for m in re.finditer(r"\d+", base):
        d = m.group()
        if len(d) >= 5:
            last = d[:6]
            out.append(last)
        elif last and len(d) <= 3 and base[m.start() - 1] in ".,-_":
            out.append(last[: -len(d)] + d)
    return out


def split_code(code: str, skus) -> tuple | None:
    """"604762790" → ("604762", 790). The SKU is the part the file name confirms."""
    for sku in skus:
        if code.startswith(sku) and 2 <= len(code) - len(sku) <= 4:
            return sku, int(code[len(sku):])
    return None


def sale_percent(texts) -> int:
    """The discount printed on the photo ("מבצע 50%"), 0 when there is none."""
    found = {int(x or y) for t in texts for x, y in re.findall(r"(\d{1,2})\s*%|%\s*(\d{1,2})", t)}
    return found.pop() if len(found) == 1 else -1 if found else 0


_PROMPT = (
    "בתמונה מוצר לבית של ספק, ועליה כיתוב: מק\"ט ארוך של 8-10 ספרות (לעיתים עם אות A/B/W בסופו), מידות, "
    "שם המוצר בעברית, ולפעמים מבצע עם אחוז הנחה. החזר JSON בלבד: "
    '{"name": "שם המוצר בעברית כפי שכתוב, בלי מידות ובלי מק\\"ט", '
    '"products": [{"code": "כל הספרות של המק\\"ט", "letter": "", "size": "60x80"}], "sale_percent": 0}. '
    "אל תנחש: ספרה לא ברורה - השאר code ריק."
)


_engine: list = []


def _ocr_boxes(img):
    from rapidocr_onnxruntime import RapidOCR  # only a new photo needs it
    if not _engine:
        _engine.append(RapidOCR())
    res, _ = _engine[0](img)
    return [(t, [min(p[0] for p in b), min(p[1] for p in b), max(p[0] for p in b), max(p[1] for p in b)])
            for b, t, _s in res or []]


def _is_print(text: str) -> bool:
    return bool(re.search(r"\d{5}|\d\s*[xX×]\s*\d|\d\s*cm|\d/\d|\d\s*%", text))


def read_photo(photo_id: str, folder: int, name: str, img, ai, ocr=_ocr_boxes, known=()) -> tuple:
    """A photo nobody has checked → ([Item], info for clean_photo). Whatever the
    readers disagree on comes back with ``hold`` set. ``known``: SKUs already in the
    catalogue, which file names sometimes leave out."""
    H, W = img.shape[:2]
    skus = file_skus(name) + sorted({re.sub(r"\D", "", k) for k in known})
    read = ocr(img)
    printed = {split_code(m, skus) for t, _b in read for m in re.findall(r"\d{8,10}", t.replace(" ", ""))}
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    raw = ai.chat_messages([{"role": "user", "content": [
        {"type": "text", "text": _PROMPT},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(buf).decode(),
                                            "detail": "high"}}]}], max_tokens=700, temperature=0, json_mode=True)
    try:
        d = json.loads(raw or "{}")
    except ValueError:
        d = {}
    title = re.sub(r"\s+", " ", str(d.get("name") or "")).strip()
    sale = sale_percent([t for t, _b in read])
    told = int(re.sub(r"\D", "", str(d.get("sale_percent") or "")) or 0)
    items = []
    for p in d.get("products") or []:
        code = re.sub(r"\D", "", str(p.get("code") or ""))
        got = split_code(code, skus)
        hold = ""
        if not got:
            hold = "המק\"ט בתמונה לא תואם לשם הקובץ"
            got = (code[:6], int(code[6:] or 0))
        elif got not in printed:
            hold = "המחיר נקרא בשתי דרכים שונות"
        elif not PRICE_MIN <= got[1] <= PRICE_MAX:
            hold = f"מחיר חריג: {got[1]}"
        elif len(re.findall("[א-ת]", title)) < 4:
            hold = "אין שם מוצר בתמונה"
        if not hold and sale != told:
            hold = "אחוז ההנחה לא נקרא בוודאות"
        letter = str(p.get("letter") or "").strip().upper()
        items.append(Item(sku=got[0] + (letter if letter in ("A", "B", "W") else ""), name=title, price=got[1],
                          size=str(p.get("size") or "").replace("×", "x").replace("cm", "").strip(),
                          category="", photo=photo_id, hold=hold,
                          discount=0 if hold else sale / 100))
    marks = [b for t, b in read if _is_print(t)]
    near = [b for t, b in read if b not in marks and any(abs(b[1] - m[1]) < 3 * (m[3] - m[1]) for m in marks)]
    info = {"boxes": [[b[0] / W, b[1] / H, b[2] / W, b[3] / H] for b in marks + near]}
    if items and any(_is_print(t) for t, _b in ocr(cv2.imdecode(np.frombuffer(clean_photo(img, info), np.uint8), 1))):
        for it in items:
            it.hold = it.hold or "נשאר כיתוב של הספק על התמונה"
    return items, info
