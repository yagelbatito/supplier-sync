# -*- coding: utf-8 -*-
"""Remove leftover sale stickers from the photos of M.M.S products on the store.

The first clean-up only knew stickers with yellow text, and marked everything
else as done. This one checks every M.M.S photo again, whatever the sticker's
colour. The vision model confirms each sticker before it is removed and looks at
the photo again afterwards. Photos it isn't happy with are listed for manual
work and left as they are. Prices are not touched.

    python mms_remove_badges.py                  # preview: before/after sheets, no changes
    python mms_remove_badges.py --apply [--limit=20]
    python mms_remove_badges.py --undo
"""
import os
import sys
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
import cv2
import numpy as np
import requests
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

load_dotenv()
from src.core.config_loader import load_app_settings
from src.enrichment.openai_client import OpenAIClient
from src.suppliers.mms_image_clean import has_sticker, strip_badge
from src.suppliers.photo_swap import SLEEP, Sheets, supplier_products, swap_main_photo, undo
from src.woocommerce.client import WooCommerceClient, site_access_headers
from src.woocommerce.owner_lock import meta_value

ORIGINALS = "_mms_original_images"      # image ids before the sticker was removed
PREVIEW_DIR = Path("mms_preview")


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
    web = requests.Session()
    web.mount("https://", HTTPAdapter(max_retries=Retry(
        total=4, backoff_factor=1.5, status_forcelist=[429, 500, 502, 503, 504])))
    store = s.woocommerce_url.split("//")[-1].split("/")[0]

    def download(url):
        own = url.split("//")[-1].split("/")[0] == store
        r = web.get(url, timeout=40, allow_redirects=False, headers=site_access_headers() if own else {})
        r.raise_for_status()
        return r.content

    stats = {"products": 0, "clean": 0, "removed": 0, "manual": 0, "done_before": 0, "failed": 0}
    sheets, manual = Sheets(PREVIEW_DIR), []
    failures_in_a_row = 0
    for p in list(supplier_products(client, "MMS-")):
        if not p.get("images"):
            continue
        stats["products"] += 1
        if meta_value(p, ORIGINALS):
            stats["done_before"] += 1
            continue
        try:
            raw = download(p["images"][0]["src"])
            result, new = clean_photo(raw, ai)
            if result == "removed" and apply:
                swap_main_photo(client, p, new, f"{p['sku'].lower()}-photo.jpg", ORIGINALS)
                time.sleep(SLEEP)
            elif new:
                sheets.add(p["sku"] + (" MANUAL" if result == "manual" else ""), raw, new)
            stats[result] += 1
            if result == "manual":
                manual.append(f"{p['sku']}  {p.get('name', '')}")
            failures_in_a_row = 0
        except Exception as exc:
            stats["failed"] += 1
            failures_in_a_row += 1
            print(f"  FAIL {p['sku']}: {str(exc)[:90]}", flush=True)
            if failures_in_a_row >= 5:
                print(stats, flush=True)
                sys.exit("Stopped: 5 failures in a row, a site is probably blocking us.")
        if limit and stats["removed"] >= limit:
            break
    sheets.save()
    if manual:
        print("\nNeed manual work (left as they are):\n  " + "\n  ".join(manual), flush=True)
    print(f"\n=== {'APPLIED' if apply else 'PREVIEW, nothing changed'} ===\n{stats}", flush=True)


if __name__ == "__main__":
    main()
