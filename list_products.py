"""One-off, read-only: print the supplier links of Perla and Floralis products."""
import json, warnings
warnings.filterwarnings("ignore")
from src.core.config_loader import load_app_settings
from src.woocommerce.client import WooCommerceClient
s = load_app_settings()
c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key, consumer_secret=s.woocommerce_secret,
                      wp_user=s.wp_user, wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=True)
KEYS = ("supplier_url", "sync_managed", "smadar_hidden_lock", "last_supplier_sync_date", "supplier_name")
page = 1
while True:
    for _ in range(4):
        try:
            b = c.get("products", params={"per_page": 100, "page": page, "status": "any", "_fields": "id,sku,name,status,stock_status,permalink,date_created,meta_data"}); break
        except Exception as e: err = e
    else: raise err
    for p in b:
        pre = (p.get("sku") or "").split("-")[0]
        m = {x["key"]: x["value"] for x in p["meta_data"] if x["key"] in KEYS}
        print("ITEM " + json.dumps([p["id"], p["sku"], p["name"][:60], p["status"], p["stock_status"], p["permalink"] if pre in ("PER", "FLO") else "", p["date_created"][:10], m.get("supplier_url", ""), m.get("sync_managed", ""), m.get("smadar_hidden_lock", ""), str(m.get("last_supplier_sync_date", ""))[:10], m.get("supplier_name", "")], ensure_ascii=False), flush=True)
    if len(b) < 100: break
    page += 1
print("=== END", page, flush=True)
