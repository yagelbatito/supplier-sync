# -*- coding: utf-8 -*-
"""One-off: crop the 'מוריאל אומנות' text band off every existing Muriel product.

Scans all MUR-* products, crops the light text band (src/suppliers/muriel_image),
and re-uploads the cleaned photo. Pure geometry (no GPT) so it is fast and cheap;
the band gate leaves lifestyle/clean images untouched. Resumable: a product marked
`_mur_cropped=1` is skipped, and anything with no band is just skipped.

    python muriel_crop_all.py              # DRY-RUN (count only)
    python muriel_crop_all.py --apply
    python muriel_crop_all.py --apply --limit=50
"""
import os
import sys
import time
import warnings

warnings.filterwarnings("ignore")
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from dotenv import load_dotenv

load_dotenv()
from src.core.config_loader import load_app_settings
from src.suppliers.muriel_image import crop_bytes
from src.woocommerce.client import WooCommerceClient

APPLY = "--apply" in sys.argv
LIMIT = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--limit=")), 0)
FLAG = "_mur_cropped"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120"
SLEEP = 0.4   # be gentle on the store so it doesn't start refusing connections


def meta_get(p, k):
    for m in p.get("meta_data", []):
        if m.get("key") == k:
            return m.get("value")
    return None


def main():
    s = load_app_settings()
    c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key,
                          consumer_secret=s.woocommerce_secret, wp_user=s.wp_user,
                          wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=not APPLY)
    sess = requests.Session(); sess.headers["User-Agent"] = UA
    sess.mount("https://", HTTPAdapter(max_retries=Retry(
        total=4, backoff_factor=1.5, status_forcelist=[429, 500, 502, 503, 504])))
    stats = {"mur": 0, "done_already": 0, "no_band": 0, "cropped": 0, "failed": 0}
    page = 1
    processed = 0
    while True:
        batch = None
        for _ in range(6):
            try:
                batch = c.get("products", params={"per_page": 100, "page": page, "status": "any",
                              "_fields": "id,sku,name,images,meta_data"})
            except Exception:
                batch = None
            if batch is not None:
                break
            time.sleep(3)
        if not batch:
            break
        for p in batch:
            sku = p.get("sku", "") or ""
            if not sku.startswith("MUR-"):
                continue
            stats["mur"] += 1
            if meta_get(p, FLAG) == "1":
                stats["done_already"] += 1
                continue
            imgs = p.get("images") or []
            if not imgs or not imgs[0].get("src"):
                continue
            try:
                raw = sess.get(imgs[0]["src"], timeout=40).content
                cleaned = crop_bytes(raw)
                consec_fail = 0
            except Exception as exc:
                stats["failed"] += 1
                consec_fail = locals().get("consec_fail", 0) + 1
                print(f"  dl fail {sku}: {str(exc)[:40]}", flush=True)
                time.sleep(min(30, 3 * consec_fail))   # back off while the store recovers
                continue
            if cleaned is None:
                stats["no_band"] += 1
                continue
            processed += 1
            if not APPLY:
                if LIMIT and processed >= LIMIT:
                    break
                continue
            try:
                mid = c.upload_media(cleaned, f"{sku.lower()}-clean.jpg", "image/jpeg")
                payload = {"meta_data": [{"key": FLAG, "value": "1"}]}
                if mid:
                    payload["images"] = [{"id": mid}]
                c.put(f"products/{p['id']}", payload)
                stats["cropped"] += 1
                if stats["cropped"] % 50 == 0:
                    print(f"  …cropped {stats['cropped']}", flush=True)
            except Exception as exc:
                stats["failed"] += 1
                print(f"  fail {sku}: {str(exc)[:50]}", flush=True)
                time.sleep(3)
            time.sleep(SLEEP)   # throttle so the store keeps answering
            if LIMIT and processed >= LIMIT:
                break
        if LIMIT and processed >= LIMIT:
            break
        if len(batch) < 100:
            break
        page += 1
    print(f"\n=== {'APPLIED' if APPLY else 'DRY-RUN'} ===\n{stats}", flush=True)


if __name__ == "__main__":
    main()
