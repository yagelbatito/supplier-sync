# -*- coding: utf-8 -*-
"""Erase the name 'מוריאל אומנות' from the photos of Muriel products on the store.

Only the name is painted over; the dimensions stay. The original photos stay in
the media library and are remembered on the product, so --undo can bring them back.

    python muriel_erase_name.py                  # preview: before/after sheets, no changes
    python muriel_erase_name.py --apply [--limit=20]
    python muriel_erase_name.py --undo
"""
import json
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
from src.suppliers.muriel_name import erase_name_bytes
from src.woocommerce.client import WooCommerceClient
from src.woocommerce.owner_lock import meta_value

ORIGINALS = "_mur_original_images"      # image ids before the name was erased
PREVIEW_DIR = Path("muriel_preview")
PER_SHEET = 12
SLEEP = 0.4                             # be gentle on the store


def muriel_products(client):
    page = 1
    while True:
        batch = client.get("products", params={"per_page": 100, "page": page, "status": "any",
                                               "orderby": "id", "order": "asc",
                                               "_fields": "id,sku,name,images,meta_data"})
        yield from (p for p in batch if (p.get("sku") or "").startswith("MUR-"))
        if len(batch) < 100:
            return
        page += 1


def clean_images(product, download):
    """[(image, original bytes, cleaned bytes or None)] for every photo of a product."""
    result = []
    for image in product.get("images") or []:
        raw = download(image["src"])
        result.append((image, raw, erase_name_bytes(raw)))
    return result


def apply_to_product(client, product, cleaned):
    """Swap the photos that had the name; keep the rest and their order."""
    images = []
    for n, (image, _, new) in enumerate(cleaned):
        if new is None:
            images.append({"id": image["id"]})
            continue
        media_id = client.upload_media(new, f"{product['sku'].lower()}-{n + 1}.jpg", "image/jpeg")
        if not media_id:
            # Never touch the product without its new photo.
            raise RuntimeError("the store refused the image upload")
        images.append({"id": media_id, "alt": image.get("alt") or product.get("name", "")})
    first_ids = meta_value(product, ORIGINALS) or json.dumps([i["id"] for i, _, _ in cleaned])
    client.put(f"products/{product['id']}",
               {"images": images, "meta_data": [{"key": ORIGINALS, "value": first_ids}]})


def undo(client):
    restored = 0
    for p in list(muriel_products(client)):
        ids = meta_value(p, ORIGINALS)
        if ids:
            client.put(f"products/{p['id']}", {"images": [{"id": i} for i in json.loads(ids)],
                                               "meta_data": [{"key": ORIGINALS, "value": ""}]})
            restored += 1
            time.sleep(SLEEP)
    print(f"=== UNDO: {restored} products restored ===", flush=True)


def _tile(raw, size=300):
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    k = size / max(img.shape[:2])
    img = cv2.resize(img, (max(1, round(img.shape[1] * k)), max(1, round(img.shape[0] * k))),
                     interpolation=cv2.INTER_AREA)
    tile = np.full((size + 34, size + 10, 3), 235, np.uint8)
    tile[5:5 + img.shape[0], 5:5 + img.shape[1]] = img
    return tile


def save_sheet(pairs, number):
    """Each cell: before on the left, after on the right."""
    cells = []
    for label, before, after in pairs:
        cell = np.hstack([_tile(before), _tile(after)])
        cv2.putText(cell, label, (8, cell.shape[0] - 9), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 1)
        cells.append(cell)
    while len(cells) % 2:
        cells.append(np.full_like(cells[0], 235))
    PREVIEW_DIR.mkdir(exist_ok=True)
    rows = [np.hstack(cells[i:i + 2]) for i in range(0, len(cells), 2)]
    cv2.imwrite(str(PREVIEW_DIR / f"sheet-{number:03d}.jpg"), np.vstack(rows))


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
        undo(client)
        return
    web = requests.Session()
    web.headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120"
    web.mount("https://", HTTPAdapter(max_retries=Retry(
        total=4, backoff_factor=1.5, status_forcelist=[429, 500, 502, 503, 504])))

    def download(url):
        r = web.get(url, timeout=40)
        r.raise_for_status()
        return r.content

    stats = {"products": 0, "with_name": 0, "changed": 0, "failed": 0}
    pairs, sheets = [], 0
    failures_in_a_row = 0
    for p in list(muriel_products(client)):
        stats["products"] += 1
        try:
            cleaned = clean_images(p, download)
            found = [(raw, new) for _, raw, new in cleaned if new is not None]
            if found:
                stats["with_name"] += 1
                print(f"  name found: {p['sku']}", flush=True)
                if apply:
                    apply_to_product(client, p, cleaned)
                    stats["changed"] += 1
                    time.sleep(SLEEP)
                else:
                    pairs += [(p["sku"], raw, new) for raw, new in found]
            failures_in_a_row = 0
        except Exception as exc:
            stats["failed"] += 1
            failures_in_a_row += 1
            print(f"  FAIL {p['sku']}: {str(exc)[:90]}", flush=True)
            if failures_in_a_row >= 5:
                print(stats, flush=True)
                sys.exit("Stopped: 5 failures in a row, the store is probably blocking us.")
        while len(pairs) >= PER_SHEET:
            sheets += 1
            save_sheet(pairs[:PER_SHEET], sheets)
            pairs = pairs[PER_SHEET:]
        if limit and stats["with_name"] >= limit:
            break
    if pairs:
        save_sheet(pairs, sheets + 1)
    print(f"\n=== {'APPLIED' if apply else 'PREVIEW, nothing changed'} ===\n{stats}", flush=True)


if __name__ == "__main__":
    main()
