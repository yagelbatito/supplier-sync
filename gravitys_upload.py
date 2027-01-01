# -*- coding: utf-8 -*-
"""Upload the approved Gravity's products to WooCommerce.

Source: gravitys_all_raw.json (scraped from gravitys.co.il WC Store API).
Mapping: gravitys_approved.json (owner-approved sku -> cat_id from the review doc).
Price:  Gravity's retail price x 0.85.
SKU:    GRV-<source sku>. Category: the approved cat_id. Image: Gravity's photo.
Resumable: existing GRV- SKUs are skipped.

    python gravitys_upload.py                 # DRY-RUN (report)
    python gravitys_upload.py --apply
    python gravitys_upload.py --apply --limit=20
"""
import html
import json
import os
import sys
import time
import urllib.request
import warnings

warnings.filterwarnings("ignore")
import requests
from dotenv import load_dotenv

load_dotenv()
from src.core.config_loader import load_app_settings
from src.suppliers import availability
from src.woocommerce.client import WooCommerceClient
from src.woocommerce.missing_products import check_missing

APPLY = "--apply" in sys.argv
LIMIT = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--limit=")), 0)
MULT = 0.85
MAP_PATH = os.path.join("config", "gravitys_categories.json")   # owner-approved sku -> cat_id
STORE_API = "https://gravitys.co.il/wp-json/wc/store/v1/products?per_page=100&page={}"
SUPPLIER = "Gravity's"

FULL_SCAN = {"ok": True}


def scrape_gravitys():
    """Pull the whole Gravity's catalogue from its public WC Store API."""
    prods = {}
    page = 1
    while True:
        req = urllib.request.Request(STORE_API.format(page),
                                     headers={"User-Agent": "Mozilla/5.0 Chrome/120"})
        try:
            batch = json.load(urllib.request.urlopen(req, timeout=40))
        except Exception as exc:
            print(f"  scrape stop page {page}: {exc}", flush=True)
            FULL_SCAN["ok"] = False
            break
        if not batch:
            break
        for p in batch:
            prods[str(p.get("sku", ""))] = p
        if len(batch) < 100:
            break
        page += 1
    return list(prods.values())


def price_of(p):
    pr = p.get("prices", {})
    try:
        return int(pr.get("price", "0")) / (10 ** int(pr.get("currency_minor_unit", 2)))
    except Exception:
        return 0.0


def main():
    s = load_app_settings()
    c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key,
                          consumer_secret=s.woocommerce_secret, wp_user=s.wp_user,
                          wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=not APPLY)
    approved = json.load(open(MAP_PATH, encoding="utf-8"))
    raw = scrape_gravitys()
    print(f"scraped {len(raw)} Gravity's products; {len(approved)} approved", flush=True)
    by_sku = {str(p.get("sku", "")): p for p in raw}

    stats = {"approved": len(approved), "missing": 0, "exists": 0,
             "created": 0, "failed": 0, "noprice": 0}
    done = 0
    for row in approved:
        src_sku = str(row["sku"])
        cat_id = int(row["cat_id"])
        src = by_sku.get(src_sku)
        if not src:
            stats["missing"] += 1
            print(f"  missing in source: {src_sku}", flush=True)
            continue
        price = price_of(src)
        if not price:
            stats["noprice"] += 1
            print(f"  no price: {src_sku}", flush=True)
            continue
        store_sku = f"GRV-{src_sku}"
        name = html.unescape(src.get("name", "")).strip()
        img = (src.get("images") or [{}])[0].get("src", "")
        new_price = int(round(price * MULT))

        # skip if already uploaded (resilient: don't crash the run on a hiccup)
        ex = None
        for _try in range(4):
            try:
                ex = c.get("products", params={"sku": store_sku, "_fields": "id"})
                break
            except Exception:
                time.sleep(3 * (_try + 1))
        if ex:
            stats["exists"] += 1
            continue

        done += 1
        if not APPLY:
            print(f"  {store_sku:12} {name[:30]:30} {price:>7.0f} -> {new_price:>6} ₪  cat={cat_id}", flush=True)
            if LIMIT and done >= LIMIT:
                break
            continue

        payload = {
            "name": name, "sku": store_sku, "type": "simple", "status": "publish",
            "regular_price": str(new_price),
            "categories": [{"id": cat_id}],
            "images": [{"src": img}] if img else [],
            "meta_data": [{"key": "supplier_name", "value": SUPPLIER},
                          {"key": "gravitys_src_price", "value": str(int(price))}],
        }
        try:
            c.post("products", payload)
            stats["created"] += 1
            if stats["created"] % 25 == 0:
                print(f"  …created {stats['created']}", flush=True)
            time.sleep(0.3)
        except Exception as exc:
            stats["failed"] += 1
            print(f"  FAIL {store_sku}: {str(exc)[:60]}", flush=True)
            time.sleep(2)
        if LIMIT and done >= LIMIT:
            break

    print(f"\n=== {'APPLIED' if APPLY else 'DRY-RUN'} ===\n{stats}", flush=True)

    seen = {f"GRV-{k}": p.get("is_in_stock", True) for k, p in by_sku.items() if k}
    with requests.Session() as http:
        check_missing(c, SUPPLIER, "GRV", seen, FULL_SCAN["ok"] and not LIMIT,
                      availability.store_api("https://gravitys.co.il", http, sku_of=lambda p: p["sku"][4:]), apply=APPLY)

if __name__ == "__main__":
    main()
