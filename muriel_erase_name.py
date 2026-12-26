# -*- coding: utf-8 -*-
"""Erase the name 'מוריאל אומנות' from the photos of Muriel products on the store.

Only the name is painted over; the dimensions stay. Each photo is made from the
original in Muriel's catalog, so photos an older script cropped get their
dimensions back too. The replaced photos stay in the media library and are
remembered on the product, so --undo can bring them back.

    python muriel_erase_name.py                  # preview: before/after sheets, no changes
    python muriel_erase_name.py --apply [--limit=20]
    python muriel_erase_name.py --undo
"""
import re
import sys
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
import requests
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

load_dotenv()
from src.core.config_loader import load_app_settings
from src.suppliers.muriel_name import erase_name_bytes
from src.suppliers.photo_swap import SLEEP, Sheets, supplier_products, swap_main_photo, undo
from src.woocommerce.client import WooCommerceClient
from src.woocommerce.owner_lock import meta_value

ORIGINALS = "_mur_original_images"      # image ids before the name was erased
CATALOG = "https://muriel-art-catalog.vercel.app/img/v/{}.webp"
PREVIEW_DIR = Path("muriel_preview")


def is_supplier_photo(product):
    """The main photo came from the catalog (p0172.webp), or is an old crop of it.
    A photo the owner replaced by hand has another name and is never touched."""
    catalog_id = product["sku"].removeprefix("MUR-")
    images = product.get("images") or []
    name = images[0]["src"].rsplit("/", 1)[-1].lower() if images else ""
    return bool(re.fullmatch(rf"(mur-)?{re.escape(catalog_id)}(-clean)?(-\d+)?\.(webp|jpe?g)", name))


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
        undo(client, "MUR-", ORIGINALS)
        return
    web = requests.Session()
    web.headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120"
    web.mount("https://", HTTPAdapter(max_retries=Retry(
        total=4, backoff_factor=1.5, status_forcelist=[429, 500, 502, 503, 504])))

    def download(url):
        r = web.get(url, timeout=40)
        r.raise_for_status()
        return r.content

    stats = {"products": 0, "done_before": 0, "other_photo": 0, "with_name": 0, "changed": 0, "failed": 0}
    sheets = Sheets(PREVIEW_DIR)
    failures_in_a_row = 0
    for p in list(supplier_products(client, "MUR-")):
        stats["products"] += 1
        if meta_value(p, ORIGINALS):
            stats["done_before"] += 1
            continue
        if not is_supplier_photo(p):
            stats["other_photo"] += 1
            continue
        try:
            raw = download(CATALOG.format(p["sku"].removeprefix("MUR-")))
            new = erase_name_bytes(raw)
            if new:
                stats["with_name"] += 1
                print(f"  name found: {p['sku']}", flush=True)
                if apply:
                    swap_main_photo(client, p, new, f"{p['sku'].lower()}-sizes.jpg", ORIGINALS)
                    stats["changed"] += 1
                    time.sleep(SLEEP)
                else:
                    sheets.add(p["sku"], raw, new)
            failures_in_a_row = 0
        except Exception as exc:
            stats["failed"] += 1
            failures_in_a_row += 1
            print(f"  FAIL {p['sku']}: {str(exc)[:90]}", flush=True)
            if failures_in_a_row >= 5:
                print(stats, flush=True)
                sys.exit("Stopped: 5 failures in a row, a site is probably blocking us.")
        if limit and stats["with_name"] >= limit:
            break
    sheets.save()
    print(f"\n=== {'APPLIED' if apply else 'PREVIEW, nothing changed'} ===\n{stats}", flush=True)


if __name__ == "__main__":
    main()
