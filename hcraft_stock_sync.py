# -*- coding: utf-8 -*-
"""Weekly stock refresh for Home Craft products (scheduled every Monday).

Re-reads Home Craft's live catalog and updates each already-imported product's
stock status on the store: anything that has sold out at Home Craft is set to
out-of-stock here, and anything back in stock is re-enabled. For the colour
variable products it updates each colour variation independently. It never
creates or deletes products and never touches prices or content — stock only.

A product whose quantity is managed on the store (e.g. `מלאי <שם> 5` in the
WhatsApp bot) is left alone: the owner's number wins over the supplier's status.

    python hcraft_stock_sync.py            # DRY-RUN (report changes)
    python hcraft_stock_sync.py --apply
"""
import sys
import warnings

warnings.filterwarnings("ignore")
from dotenv import load_dotenv

load_dotenv()

import hcraft_common as H
from src.core.config_loader import load_app_settings
from src.suppliers import availability
from src.woocommerce.client import WooCommerceClient
from src.woocommerce.missing_products import check_missing
from src.woocommerce.owner_lock import META_HIDDEN_LOCK, is_locked

APPLY = "--apply" in sys.argv


def main():
    s = load_app_settings()
    wc = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key,
                           consumer_secret=s.woocommerce_secret, wp_user=s.wp_user,
                           wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=not APPLY)

    tok = H.get_token()
    cats = H.categories(tok)

    stats = {"checked": 0, "unchanged": 0, "updated": 0, "var_updated": 0, "own_qty": 0, "missing": 0, "failed": 0}
    seen = {}
    for cat_name, (_store_cat, _mult) in H.TARGETS.items():
        prods = H.fetch_category(tok, cats[cat_name])
        seen.update({f"{H.SKU_PREFIX}-{p['id']}": True for p in prods})
        for g in H.group_products(prods):
            rep_color, rep = g["members"][0]
            sku = f"{H.SKU_PREFIX}-{rep['id']}"
            stats["checked"] += 1
            try:
                found = wc.get("products", params={"sku": sku, "_fields": "id,type,stock_status,manage_stock,meta_data"})
            except Exception:
                found = None
            if not found:
                stats["missing"] += 1
                continue
            prod = found[0]
            pid = prod["id"]
            if prod.get("manage_stock") or is_locked(prod, META_HIDDEN_LOCK):
                stats["own_qty"] += 1
                continue

            if g["variable"]:
                # per-colour: match each sibling's live stock to its variation
                want = {}
                for color, m in g["members"]:
                    if color:
                        want[color] = "instock" if m.get("isInStock") else "outofstock"
                try:
                    variations = wc.get(f"products/{pid}/variations",
                                        params={"per_page": 100, "_fields": "id,stock_status,manage_stock,attributes"})
                except Exception:
                    variations = []
                for v in (variations or []):
                    if v.get("manage_stock"):
                        stats["own_qty"] += 1
                        continue
                    opt = (v.get("attributes") or [{}])[0].get("option", "")
                    target = want.get(opt)
                    if target and target != v.get("stock_status"):
                        if APPLY:
                            try:
                                wc.put(f"products/{pid}/variations/{v['id']}", {"stock_status": target})
                            except Exception:
                                stats["failed"] += 1
                                continue
                        stats["var_updated"] += 1
                        print(f"  {sku} [{opt}] -> {target}", flush=True)
                continue

            target = "instock" if rep.get("isInStock") else "outofstock"
            if target == prod.get("stock_status"):
                stats["unchanged"] += 1
                continue
            if APPLY:
                try:
                    wc.put(f"products/{pid}", {"stock_status": target, "manage_stock": False})
                except Exception:
                    stats["failed"] += 1
                    continue
            stats["updated"] += 1
            print(f"  {sku} {prod.get('stock_status')} -> {target}", flush=True)

    print(f"\n=== Home Craft stock sync {'APPLIED' if APPLY else 'DRY-RUN'} ===", flush=True)
    print(stats, flush=True)

    def read_again():
        t = H.get_token()
        ids = H.categories(t)
        return {f"{H.SKU_PREFIX}-{p['id']}": True for name in H.TARGETS for p in H.fetch_category(t, ids[name])}
    check_missing(wc, "Home Craft", H.SKU_PREFIX, seen, True, availability.second_reading(read_again), apply=APPLY)

if __name__ == "__main__":
    main()
