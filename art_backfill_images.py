# -*- coding: utf-8 -*-
"""Backfill images for ART (israel-judaica) products that have none.

Why they are missing: the sync downloaded the image through the logged-in session
and re-uploaded it, which fails from GitHub Actions (the runner's IP is redirected
by the site), and the API's image field sometimes names a .webp that lives under
/webp/ not /big/. But EVERY product has a .jpg under /big/<number>.jpg, reachable
with no auth and no referer — so we just hand WooCommerce that URL and let WP
side-load it.

    python art_backfill_images.py              # DRY-RUN (count)
    python art_backfill_images.py --apply
    python art_backfill_images.py --apply --limit=20
"""
import os
import re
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
from src.woocommerce.client import WooCommerceClient

APPLY = "--apply" in sys.argv
LIMIT = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--limit=")), 0)
ART_BIG = "https://www.israel-judaica.com/big/"   # every product has <number>.jpg here
SLEEP = 0.4
PLACEHOLDER = ("placeholder", "woocommerce-placeholder")


def has_real_image(p):
    for im in (p.get("images") or []):
        src = (im.get("src") or "").lower()
        if src and not any(h in src for h in PLACEHOLDER):
            return True
    return False


def art_num(sku):
    """The image number = the last run of digits in the SKU (ART-ART-UK85934 -> 85934)."""
    m = re.findall(r"\d{3,}", sku or "")
    return m[-1] if m else ""


def main():
    s = load_app_settings()
    c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key,
                          consumer_secret=s.woocommerce_secret, wp_user=s.wp_user,
                          wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=not APPLY)
    chk = requests.Session(); chk.headers["User-Agent"] = "Mozilla/5.0 Chrome/120"
    chk.mount("https://", HTTPAdapter(max_retries=Retry(total=3, backoff_factor=1.0,
              status_forcelist=[429, 500, 502, 503, 504])))

    stats = {"art": 0, "has_img": 0, "no_num": 0, "src_404": 0, "fixed": 0, "failed": 0}
    page = 1
    done = 0
    while True:
        batch = None
        for _ in range(6):
            try:
                batch = c.get("products", params={"per_page": 100, "page": page, "status": "any",
                              "_fields": "id,sku,name,images"})
            except Exception:
                batch = None
            if batch is not None:
                break
            time.sleep(3)
        if not batch:
            break
        for p in batch:
            sku = p.get("sku", "") or ""
            if not sku.startswith("ART-"):
                continue
            stats["art"] += 1
            if has_real_image(p):
                stats["has_img"] += 1
                continue
            num = art_num(sku)
            if not num:
                stats["no_num"] += 1
                continue
            src = f"{ART_BIG}{num}.jpg"
            done += 1
            if not APPLY:
                if done <= 15:
                    print(f"  would fix {sku} -> {src}", flush=True)
                if LIMIT and done >= LIMIT:
                    break
                continue
            # confirm the image exists before handing it to WP
            try:
                h = chk.head(src, timeout=25, allow_redirects=False)
                if h.status_code != 200:
                    stats["src_404"] += 1
                    continue
            except Exception:
                pass
            try:
                c.put(f"products/{p['id']}", {"images": [{"src": src}]})
                stats["fixed"] += 1
                if stats["fixed"] % 50 == 0:
                    print(f"  …fixed {stats['fixed']}", flush=True)
            except Exception as exc:
                stats["failed"] += 1
                print(f"  fail {sku}: {str(exc)[:50]}", flush=True)
                time.sleep(3)
            time.sleep(SLEEP)
            if LIMIT and done >= LIMIT:
                break
        if LIMIT and done >= LIMIT:
            break
        if len(batch) < 100:
            break
        page += 1
    print(f"\n=== {'APPLIED' if APPLY else 'DRY-RUN'} ===\n{stats}", flush=True)


if __name__ == "__main__":
    main()
