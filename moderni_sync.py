# -*- coding: utf-8 -*-
"""One-off: put three sideboards back in "New collection". Not for main."""
from src.core.config_loader import load_app_settings
from src.woocommerce.client import WooCommerceClient
from src.woocommerce.product_service import ProductService

s = load_app_settings()
c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key, consumer_secret=s.woocommerce_secret,
                      wp_user=s.wp_user, wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=False)
new_id = ProductService(c)._new_collection_id()
assert new_id
for pid, sku in ((98088, "MOD-210111"), (98090, "MOD-210123"), (98092, "MOD-210124")):
    p = c.get(f"products/{pid}")
    assert p["sku"] == sku, p["sku"]
    ids = [x["id"] for x in p["categories"]]
    if new_id not in ids:
        p = c.put(f"products/{pid}", {"categories": [{"id": i} for i in ids + [new_id]]})
    print("DONE", sku, [x["name"] for x in p["categories"]], flush=True)
