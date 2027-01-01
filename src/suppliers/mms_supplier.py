# -*- coding: utf-8 -*-
"""
M.M.S supplier — a Dropbox folder of product images.

M.M.S has no data feed: each product is an IMAGE with a dark banner at the
bottom carrying the name, "מק״ט: <sku>/<price>" and dimensions. This module
downloads the shared Dropbox folder (as a zip), and for every image:
  * OCRs the banner (OpenAI vision) → name, sku (before the /), price (after
    the /), dimensions,
  * crops the banner off → a clean product image (bytes),
returning normalized product dicts. Pricing/classification/upload happen in
mms_sync.py. Supplier name "M.M.S" is stored only in meta (next to the SKU),
never shown to customers.
"""
import base64
import io
import json
import re
import time
import zipfile

import numpy as np
import requests
from PIL import Image

from src.core.logger import get_logger

logger = get_logger("supplier.mms")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

_OCR_PROMPT = ('בתמונה יש באנר כהה בתחתית. תעתק ממנו בדיוק: שם המוצר, את המחרוזת המלאה '
               'שמופיעה אחרי "מק״ט:" (בפורמט מספר/מספר), ואת המידות. החזר JSON תקין בלבד: '
               '{"name":"","mkt":"","dimensions":""}')


def _dl_url(share_url: str) -> str:
    """Turn a Dropbox share link into a direct zip download."""
    u = share_url.strip()
    u = re.sub(r"[?&]dl=\d", "", u)
    sep = "&" if "?" in u else "?"
    return f"{u}{sep}dl=1"


def download_zip(share_url: str) -> zipfile.ZipFile:
    r = requests.get(_dl_url(share_url), headers={"User-Agent": UA}, timeout=600, verify=False)
    r.raise_for_status()
    return zipfile.ZipFile(io.BytesIO(r.content))


def crop_banner(im: Image.Image):
    """Remove the dark bottom banner. Picks the bottom-most dark horizontal band
    (robust to dark products / very tall images)."""
    W, H = im.size
    rows = np.asarray(im.convert("L")).mean(axis=1)
    dark = rows < 125
    runs, i = [], 0
    while i < H:
        if dark[i]:
            j = i
            while j < H and dark[j]:
                j += 1
            runs.append((i, j))
            i = j
        else:
            i += 1
    cand = [r for r in runs if r[1] >= H * 0.6]     # band sitting in the lower part
    if not cand:
        return im
    top, _ = max(cand, key=lambda r: r[1])          # bottom-most band = banner
    if (H - top) > H * 0.42:                         # sanity: banner ≈ bottom strip
        top = int(H * 0.72)
    return im.crop((0, 0, W, top))


def _ocr(cli, img_bytes: bytes, model: str) -> dict:
    b64 = base64.b64encode(img_bytes).decode()
    for attempt in range(5):
        try:
            r = cli.chat.completions.create(model=model, temperature=0, max_tokens=200,
                messages=[{"role": "user", "content": [
                    {"type": "text", "text": _OCR_PROMPT},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}}]}])
            txt = r.choices[0].message.content.strip().strip("`")
            txt = re.sub(r"^json", "", txt).strip()
            try:
                return json.loads(txt)
            except Exception:
                return {}
        except Exception as exc:
            msg = str(exc).lower()
            if ("rate" in msg or "429" in msg or "timeout" in msg or "overload" in msg) and attempt < 4:
                time.sleep(5 * (attempt + 1))
                continue
            logger.warning(f"OCR call failed: {str(exc)[:80]}")
            return {}
    return {}


class _Vision:
    """The raw OpenAI client, with the interface mms_image_clean expects."""
    available = True

    def __init__(self, cli, model):
        self._cli, self._model = cli, model

    def chat_messages(self, messages, max_tokens=60, temperature=0, json_mode=True):
        try:
            r = self._cli.chat.completions.create(
                model=self._model, messages=messages, max_tokens=max_tokens, temperature=temperature,
                response_format={"type": "json_object"})
            return r.choices[0].message.content
        except Exception as exc:
            logger.warning(f"M.M.S badge check failed: {str(exc)[:80]}")
            return None


def _sku_from_name(fn: str) -> str:
    m = re.findall(r"\d{5,8}", fn.split("/")[-1])
    return m[-1] if m else ""


def file_numbers(share_url: str) -> set:
    """Every catalog number printed in the folder's file names."""
    names = download_zip(share_url).namelist()
    return {n for name in names if name.lower().endswith((".jpg", ".jpeg", ".png"))
            for n in re.findall(r"\d{4,7}", name.rsplit("/", 1)[-1])}


def fetch_all(share_url: str, ai_client, ocr_model: str = "gpt-4o-mini", max_items: int = 0) -> list:
    """Download the Dropbox folder and OCR+crop every product image."""
    zf = download_zip(share_url)
    imgs = [n for n in zf.namelist() if n.lower().endswith((".jpg", ".jpeg", ".png"))]
    logger.info(f"M.M.S: {len(imgs)} images in the Dropbox folder")
    out = []
    for idx, name in enumerate(imgs):
        if max_items and len(out) >= max_items:
            break
        try:
            raw = zf.open(name).read()
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            d = _ocr(ai_client, raw, ocr_model)
            mkt = str(d.get("mkt", ""))
            sku = mkt.split("/")[0].strip() if "/" in mkt else _sku_from_name(name)
            sku = re.sub(r"\D", "", sku) or _sku_from_name(name)
            price = 0.0
            if "/" in mkt:
                price = float(re.sub(r"\D", "", mkt.split("/")[1]) or 0)
            pname = (d.get("name") or "").strip()
            if not sku or not pname:
                logger.warning(f"M.M.S: skip (no sku/name): {name}")
                continue
            # Remove any promo badge (yellow 'חיסול מלאי', red 'NOVEMBER SALE' /
            # 'מבצע סוף שנה') before cropping the bottom banner, so imports come in
            # clean regardless of the badge style.
            try:
                import cv2
                import numpy as _np

                from src.suppliers import mms_image_clean as _mic
                _arr = cv2.cvtColor(_np.array(im), cv2.COLOR_RGB2BGR)
                _clean_arr, _c = _mic.strip_badge(_arr, ai=_Vision(ai_client, ocr_model))
                if _c:
                    im = Image.fromarray(cv2.cvtColor(_clean_arr, cv2.COLOR_BGR2RGB))
            except Exception as _e:
                logger.warning(f"M.M.S badge clean failed on {name}: {_e}")
            clean = crop_banner(im)
            # Downscale — the source images are huge (up to ~4500px); a >1600px
            # upload makes WP media time out (502) and bloats the site. Product
            # photos don't need more than this.
            if max(clean.size) > 1600:
                clean.thumbnail((1600, 1600), Image.LANCZOS)
            buf = io.BytesIO()
            clean.save(buf, format="JPEG", quality=85)
            out.append({
                "sku": sku,
                "name": pname,
                "price": price,                       # banner price; ×1.7 downstream
                "dimensions": (d.get("dimensions") or "").strip(),
                "source_cat": name.split("/")[0],      # M.M.S folder (hint only)
                "image_bytes": buf.getvalue(),
                "image_filename": f"mms-{sku}.jpg",
            })
            if (idx + 1) % 25 == 0:
                logger.info(f"M.M.S: OCR+crop {idx + 1}/{len(imgs)}")
            time.sleep(0.4)          # smooth the OpenAI request rate
        except Exception as exc:
            logger.warning(f"M.M.S: failed on {name}: {exc}")
    logger.info(f"M.M.S fetch finished: {len(out)} products")
    return out
