"""One-off, read-only: store products without a picture, and what their supplier has for them today."""
import collections, json, os, warnings
warnings.filterwarnings("ignore")
import requests
from concurrent.futures import ThreadPoolExecutor
from src.core.config_loader import load_app_settings
from src.core.utils import stable_sku
from src.woocommerce.client import WooCommerceClient
s = load_app_settings()
c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key, consumer_secret=s.woocommerce_secret,
                      wp_user=s.wp_user, wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=True)
P, page = [], 1
while True:
    b = None
    for _ in range(4):
        try: b = c.get("products", params={"per_page": 100, "page": page, "status": "any", "orderby": "id", "order": "asc", "_fields": "id,sku,name,status,stock_status,images,meta_data,date_created"}); break
        except Exception as e: print("retry", page, str(e)[:60])
    P += [p for p in b if not p["images"]]
    if len(b) < 100: break
    page += 1
print("NOIMG", len(P), collections.Counter(((p["sku"] or "?").split("-")[0], p["status"]) for p in P), flush=True)
from src.suppliers import avigifts_supplier as avi, golyan_supplier as jul
K = lambda k, pre, x: stable_sku(supplier_key=k, product_id=x, product_url="", prefix=pre)
F = {K("avigifts", "AVI", p["sku"]): p for p in avi.fetch_all() if p["sku"]}; print("avi", len(F), "without image in feed", sum(not p["images"] for p in F.values()))
G = {K("julian", "JUL", p["sku"]): p for p in jul.fetch_all() if p["sku"]}; print("jul", len(G), "without image in feed", sum(not p["images"] for p in G.values())); F |= G
try:
    from src.suppliers import israel_judaica_supplier as ij
    A = {K("art", "ART", p["sku"]): p for p in ij.fetch_all(ij.login(os.getenv("IJ_USER", ""), os.getenv("IJ_PASSWORD", "")))}; print("art", len(A)); F |= A
except Exception as e: print("art failed", str(e)[:80])
def probe(u):
    try:
        r = requests.get(u, timeout=30, verify=False, headers={"User-Agent": "Mozilla/5.0"}); return r.status_code, r.headers.get("content-type", "")[:20], len(r.content)
    except Exception as e: return "ERR", str(e)[:40], 0
rows = []
for p in P:
    f = F.get(p["sku"]); rows.append((p, f))
with ThreadPoolExecutor(4) as ex: pr = list(ex.map(lambda x: probe(x[1]["images"][0]) if x[1] and x[1]["images"] else None, rows))
for (p, f), q in zip(rows, pr):
    print("ROW " + json.dumps([p["id"], p["sku"], p["name"][:50], p["status"], p["stock_status"], p["date_created"][:10] if p["date_created"] else "", bool(f), f["images"] if f else [], q, f["in_stock"] if f else None], ensure_ascii=False), flush=True)
print("=== END", flush=True)
