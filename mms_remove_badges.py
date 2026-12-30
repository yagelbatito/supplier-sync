# -*- coding: utf-8 -*-
"""Remove leftover sale stickers from the photos of M.M.S products on the store.

The first clean-up only knew stickers with yellow text, and marked everything
else as done. This one checks every M.M.S photo again, whatever the sticker's
colour. The vision model confirms each sticker before it is removed and looks at
the photo again afterwards. Photos it isn't happy with are listed for manual
work and left as they are. Prices are not touched.

The originals come from the supplier's Dropbox folder (MMS_DROPBOX_URL), the same
place the sync reads: the store's host doesn't let a server read its photo files.
A photo is replaced when the original carries a sticker, or when the supplier
changed the original after it was uploaded (the store may show the older picture,
sticker included).

    python mms_remove_badges.py                  # preview: before/after sheets, no changes
    python mms_remove_badges.py --apply [--limit=20]
    python mms_remove_badges.py --undo
"""
import base64
import io
import os
import re
import sys
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

warnings.filterwarnings("ignore")
import cv2
import numpy as np
from dotenv import load_dotenv
from PIL import Image

load_dotenv()
from src.core.config_loader import load_app_settings
from src.enrichment.openai_client import OpenAIClient
from src.suppliers.mms_image_clean import has_sticker, strip_badge
from src.suppliers.mms_supplier import _sku_from_name, crop_banner, download_zip
from src.suppliers.photo_swap import SLEEP, Sheets, supplier_products, swap_main_photo, undo
from src.woocommerce.client import WooCommerceClient
from src.woocommerce.owner_lock import meta_value

ORIGINALS = "_mms_original_images"      # image ids before the sticker was removed
PREVIEW_DIR = Path("mms_preview")
CLEAN_IMPORTS_SINCE = datetime(2026, 12, 26, 21)     # from here on the sync itself removed every sticker


def clean_photo(raw, ai):
    """("clean", None), ("removed", new bytes) or ("manual", new bytes or None)."""
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("not a readable picture")
    out, circle = strip_badge(img, ai)
    left = has_sticker(out, ai)
    if circle is None:
        # None = the model didn't answer; don't call the photo clean on a guess.
        return ("clean", None) if left is False else ("manual", None)
    ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return ("removed" if left is False else "manual"), buf.tobytes()


def originals(archive):
    """{sku: zip entry} by the number in the file's name; the newest when there are several."""
    found = {}
    for info in archive.infolist():
        sku = _sku_from_name(info.filename)
        if sku and re.search(r"\.(jpe?g|png)$", info.filename, re.I) \
                and (sku not in found or info.date_time > found[sku].date_time):
            found[sku] = info
    return found


def finish(raw):
    """Crop the supplier's banner and shrink, exactly like the sync does."""
    im = crop_banner(Image.open(io.BytesIO(raw)).convert("RGB"))
    im.thumbnail((1600, 1600), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def print_sheets():
    """The sheets as text in the log, for a reader who can't download the attachment."""
    for path in sorted(PREVIEW_DIR.glob("*.jpg")):
        ok, buf = cv2.imencode(".jpg", cv2.imread(str(path)), [cv2.IMWRITE_JPEG_QUALITY, 72])
        text = base64.b64encode(buf).decode()
        for i in range(0, len(text), 8000):
            print(f"SHEET {path.name} {text[i:i + 8000]}", flush=True)


def main():
    apply, limit = "--apply" in sys.argv, 0
    for a in sys.argv:
        if a.startswith("--limit="):
            limit = int(a.split("=")[1] or 0)
    s = load_app_settings()
    client = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key,
                               consumer_secret=s.woocommerce_secret, wp_user=s.wp_user,
                               wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=False)
    if "--undo" in sys.argv:
        undo(client, "MMS-", ORIGINALS)
        return
    ai = OpenAIClient(os.getenv("OPENAI_API_KEY", ""), model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    if not ai.available:
        sys.exit("OPENAI_API_KEY is needed to confirm the stickers.")
    archive = download_zip(os.environ["MMS_DROPBOX_URL"])
    files = originals(archive)
    originals_bytes = {sku: (archive.read(info), datetime(*info.date_time)) for sku, info in files.items()}
    products = [p for p in supplier_products(client, "MMS-") if p.get("images")]
    print(f"{len(products)} products with a photo, {len(files)} originals", flush=True)

    stats = dict.fromkeys(("clean", "removed", "newer_original", "manual", "done_before", "no_original", "failed"), 0)
    sheets, notes = Sheets(PREVIEW_DIR), {"manual": [], "no_original": [], "failed": []}

    def check(p):
        """(result, before, after) for one product. Nothing is written here."""
        sku = p["sku"].split("-", 1)[1]
        uploaded = datetime.fromisoformat(p["images"][0]["date_created_gmt"])
        if meta_value(p, ORIGINALS) or uploaded >= CLEAN_IMPORTS_SINCE:
            return "done_before", None, None
        if sku not in originals_bytes:
            return "no_original", None, None
        raw, changed = originals_bytes[sku]
        result, new = clean_photo(raw, ai)
        if result == "clean" and changed > uploaded:
            result, new = "newer_original", raw
        return result, raw, finish(new) if new else None

    def safe(p):
        try:
            return check(p)
        except Exception as exc:
            return "failed", str(exc)[:90], None

    with ThreadPoolExecutor(4) as pool:
        for p, (result, before, after) in zip(products, pool.map(safe, products)):
            line = f"{p['sku']}  {p.get('name', '')}"
            if result in ("removed", "newer_original") and apply:
                if limit and stats["removed"] + stats["newer_original"] >= limit:
                    pool.shutdown(wait=False, cancel_futures=True)
                    break
                try:
                    swap_main_photo(client, p, after, f"{p['sku'].lower()}-photo.jpg", ORIGINALS)
                    time.sleep(SLEEP)
                except Exception as exc:
                    result, before = "failed", str(exc)[:90]
            elif after:
                sheets.add(p["sku"] + {"manual": " MANUAL", "newer_original": " NEWER"}.get(result, ""), before, after)
            stats[result] += 1
            if result in notes:
                notes[result].append(line + (f"  {before}" if result == "failed" else ""))
            if apply and stats["failed"] >= 10:
                print("Stopped after 10 failures.", flush=True)
                pool.shutdown(wait=False, cancel_futures=True)
                break
    sheets.save()
    for name, lines in notes.items():
        if lines:
            print(f"\n{name} (left as they are):\n  " + "\n  ".join(lines), flush=True)
    print(f"\n=== {'APPLIED' if apply else 'PREVIEW, nothing changed'} ===\n{stats}", flush=True)
    if not apply:
        print_sheets()


if __name__ == "__main__":
    main()
