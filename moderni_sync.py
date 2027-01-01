# -*- coding: utf-8 -*-
"""
Moderni → store sync (src/suppliers/moderni_supplier.py explains the source).

New product: created with the cleaned photo. Existing: price and stock follow the
supplier: a sale printed on the photo lowers the price, and the full price comes
back when the print is gone. A product whose photo left the Drive folder goes out of stock.

    python moderni_sync.py                     # report only
    python moderni_sync.py --apply
    python moderni_sync.py --apply --limit 3   # at most 3 new products
"""
import collections
import io
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", write_through=True)

from dotenv import load_dotenv

load_dotenv()

from src.core.config_loader import load_app_settings, load_shipping_class_mapping
from src.enrichment.openai_client import OpenAIClient
from src.enrichment.product_classifier import ProductClassifier
from src.enrichment.product_content_generator import ProductContentGenerator
from src.models.product import SupplierProduct
from src.suppliers import availability
from src.suppliers import moderni_supplier as mod
from src.woocommerce.category_service import CategoryService
from src.woocommerce.client import WooCommerceClient
from src.woocommerce.missing_products import check_missing
from src.woocommerce.product_service import ProductService

SUPPLIER_NAME = "Moderni"            # meta only, never shown to customers
SKU_PREFIX = "MOD"
PRICE_MULT = float(os.getenv("MODERNI_PRICE_MULT") or 1.8)
MAX_GONE_SHARE = 0.25


def price_for(src) -> int:
    return int(math.ceil(round(src * PRICE_MULT, 4)))


def choose(items):
    """Split into (for sale, held for a person)."""
    return ({i.sku: i for i in items if not i.hold}, {i.sku: i for i in items if i.hold})


def merge_new(catalog_items, new_items, live_ids, reread=()):
    """Checked products whose photo is still in Drive, plus products read from new
    photos. A replaced photo of a known product updates its price and sale, unless
    the printed price moved by more than half: then a person has to look. A known
    product that could not be read again keeps its price in the store (``hold``).
    Returns (items, skus gone)."""
    items = {i.sku: replace(i, hold=i.hold or ("התמונה הוחלפה והמוצר לא נקרא בה" if i.photo in reread else ""))
             for i in catalog_items if i.photo in live_ids}
    known = {i.sku: i for i in catalog_items}
    for n in new_items:
        old = known.get(n.sku)
        if old and not n.hold:
            if not 0.5 <= n.price / old.price <= 1.5:
                n.hold = f"המחיר קפץ מ-{old.price} ל-{n.price}"
            n.name, n.category = old.name, old.category
        items[n.sku] = n
    return list(items.values()), sorted(set(known) - set(items))


def to_product(it) -> SupplierProduct:
    p = SupplierProduct(
        supplier_name=SUPPLIER_NAME, supplier_key="moderni", supplier_product_id=it.sku, supplier_url="",
        sku=f"{SKU_PREFIX}-{it.sku}", name=it.title(),
        original_description=f'מידות: {it.size} ס"מ' if it.size else "",
        price=it.cost(), stock_status="instock", is_available=True, mapped_category=it.category,
        images=[], status="publish")
    p.calculated_price = price_for(it.cost())
    return p


def keep_categories(ids, old):
    """An update replaces the whole category list, so the ones the product already
    has ("New collection", a sale the owner added) go along with the sync's own."""
    return list(dict.fromkeys(list(ids) + [c["id"] for c in old.get("categories") or [] if c.get("id")]))


def fetch(live):
    """Every photo's bytes: a supplier who starts or ends a sale can replace the
    file under the same id, so the content is what tells."""
    def one(pid):
        for wait in (2, 6, 0):
            try:
                return pid, mod.download(pid)
            except Exception:
                time.sleep(wait)
        return pid, None
    with ThreadPoolExecutor(6) as pool:
        yield from pool.map(one, live)


def main():
    apply = "--apply" in sys.argv
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0
    s = load_app_settings()
    c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key, consumer_secret=s.woocommerce_secret,
                          wp_user=s.wp_user, wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl,
                          dry_run=not apply)
    cats = CategoryService(c)
    cats.load()
    ai = OpenAIClient(api_key=s.openai_api_key, model=s.openai_model)
    print(f"=== MODERNI SYNC ({'APPLY' if apply else 'REPORT ONLY'}) x{PRICE_MULT} ===", flush=True)

    catalog = mod.load_catalog()
    live = mod.list_photos()
    photos = dict(catalog.photos)
    fresh, reread = [], {}
    for pid, raw in fetch(live):
        if raw is not None and catalog.unchanged(pid, raw):
            continue
        folder, name = live[pid]
        reread[pid] = name
        try:
            if raw is None:
                raise RuntimeError("ההורדה נכשלה")
            img = mod.decode(raw)
            got, info = mod.read_photo(pid, folder, name, img, ai, known=[i.sku for i in catalog.items])
            photos[pid] = info
            fresh += got
            if not got:
                print(f"   לבדיקה: {name} - לא נקרא בה מוצר", flush=True)
        except Exception as exc:
            print(f"   לבדיקה: {name} - {str(exc)[:80]}", flush=True)
    items, gone = merge_new(catalog.items, fresh, live, reread)

    unnamed = [i for i in items if not i.category and not i.hold]
    if unnamed:
        clf = ProductClassifier(ai, [{"name": n, "parent": ""} for n in cats.category_names], hints=[])
        found = clf.classify([{"sku": i.sku, "name": i.name} for i in unnamed]) if clf.available else {}
        for i in unnamed:
            i.category = getattr(found.get(i.sku), "category", "") or ""
            i.hold = "" if i.category else "לא נמצאה קטגוריה"

    missing = sorted({i.category for i in items if i.category} - set(cats.category_names))
    if missing:
        print(f"🛑 categories missing in the store: {missing}", flush=True)
        sys.exit(1)

    ready, held = choose(items)
    print(f"photos in Drive: {len(live)} | new or replaced photos: {len(reread)} | "
          f"for sale: {len(ready)} (on sale: {sum(1 for i in ready.values() if i.discount)}) | to check: {len(held)} | gone: {len(gone)}")
    for cat, n in collections.Counter(i.category for i in ready.values()).most_common():
        print(f"  {n:4}  {cat}")
    for i in held.values():
        print(f"   לבדיקה: {i.sku} {i.title()} - {i.hold}")
    if not apply:
        for i in list(ready.values())[:15]:
            print(f"   {i.sku:<8} {i.price:>5} → {price_for(i.cost()):>5}  {i.category} | {i.title()}")
        print("(REPORT ONLY - nothing written)")
        return

    svc = ProductService(c)
    svc.preload_managed_products(SUPPLIER_NAME)
    shipping = load_shipping_class_mapping()
    writer = ProductContentGenerator(ai)
    media: dict = {}                 # one photo often shows several sizes
    created = updated = failed = 0
    for it in ready.values():
        p = to_product(it)
        try:
            old = svc.find_by_sku(p.sku)
            ids = cats.resolve_list(it.category)
            ship = shipping.get(it.category, "")
            if old:
                if old.get("status") == "trash":
                    continue         # the owner deleted it
                svc.update(old["id"], p, keep_categories(ids, old), [], shipping_class=ship)
                updated += 1
                continue
            if limit and created >= limit:
                continue
            if it.photo not in media:
                img = mod.clean_photo(mod.decode(mod.download(it.photo)), photos[it.photo])
                for wait in (0, 30, 90):         # a passing server error should not end a long run
                    time.sleep(wait)
                    media[it.photo] = c.upload_media(img, f"home-{it.sku.lower()}.jpg", "image/jpeg")
                    if media[it.photo]:
                        break
            if not media[it.photo]:
                print("🛑 the site refused the photo upload; stopping before products are created without photos.")
                sys.exit(1)
            if writer.available:
                try:
                    writer.enrich(p)
                except Exception as exc:
                    print(f"   description failed [{p.sku}]: {str(exc)[:60]}")
            p.improved_name = it.title()                 # the checked name, with its size
            if it.size and it.size not in (p.full_description or ""):
                p.full_description = (p.full_description or p.name) + f'\n\nמידות: {it.size} ס"מ'
            p.ai_generated = True
            svc.create(p, ids, [{"id": media[it.photo]}], shipping_class=ship)
            created += 1
        except Exception as exc:
            failed += 1
            print(f"   FAIL [{p.sku}] {str(exc)[:90]}", flush=True)

    # the supplier took the photo down
    off = gone
    if len(gone) > MAX_GONE_SHARE * len(catalog.items):
        print(f"🛑 {len(gone)} products disappeared at once; that looks like a Drive problem. Stock left alone.")
        off = []
    stopped = 0
    for sku in off:
        old = svc._sku_cache.get(f"{SKU_PREFIX}-{sku}")
        if old and old.get("stock_status") != "outofstock":
            svc.update_stock_only(old["id"], "outofstock")
            stopped += 1
    print(f"=== APPLIED: created={created} updated={updated} out-of-stock={stopped} failed={failed} ===")

    def in_drive():
        photos_now = mod.list_photos()
        return {f"{SKU_PREFIX}-{i.sku}": True for i in items if i.photo in photos_now}
    check_missing(c, SUPPLIER_NAME, SKU_PREFIX, {f"{SKU_PREFIX}-{i.sku}": True for i in items}, bool(live) and not limit,
                  availability.second_reading(in_drive), apply=apply)

if __name__ == "__main__":
    main()
