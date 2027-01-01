"""One-off, read-only: what would the missing-products control do today, per supplier?
Every missing product is treated as if an earlier scan also missed it. Nothing is written."""
import os, sys, warnings, traceback
warnings.filterwarnings("ignore")
import requests
from src.core.config_loader import load_app_settings, load_suppliers
from src.core.constants import META_SUPPLIER_URL
from src.core.utils import stable_sku
from src.scraping.http_client import HttpClient
from src.suppliers import availability as av
from src.woocommerce import missing_products as mp
from src.woocommerce.client import WooCommerceClient
from src.woocommerce.owner_lock import meta_value
s = load_app_settings()
c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key, consumer_secret=s.woocommerce_secret,
                      wp_user=s.wp_user, wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=True)
ALL, page = [], 1
while True:
    b = None
    for _ in range(4):
        try:
            b = c.get("products", params={"per_page": 100, "page": page, "status": "any", "orderby": "id", "order": "asc",
                      "_fields": "id,sku,name,type,status,stock_status,permalink,images,meta_data"}); break
        except Exception as e: print("retry", page, str(e)[:60])
    if b is None: raise SystemExit("store did not answer")
    ALL += b
    if len(b) < 100: break
    page += 1
print("store products", len(ALL), flush=True)
OLD = {"key": mp.META_MISSING_SINCE, "value": "2026-12-31T06:00:00+00:00"}
class Snapshot:
    def get(self, endpoint, params=None):
        return [dict(p, meta_data=p["meta_data"] + [OLD]) for p in ALL] if params["page"] == 1 else []
    def put(self, *a): raise RuntimeError("read-only")
    post = put
mp._store_products = lambda client, prefix: [p for p in Snapshot().get("", {"page": 1}) if (p.get("sku") or "").startswith(prefix + "-")]
CAP = 40
def run(name, prefix, scan):
    try:
        seen, complete, lookup, from_sync = scan()
        n = [0]
        def capped(p):
            n[0] += 1
            return lookup(p) if n[0] <= CAP + 3 else "skipped"
        pub = [p for p in ALL if (p.get("sku") or "").startswith(prefix + "-") and p["status"] == "publish"]
        print(f"#### {name}: seen={len(seen)} published={len(pub)} complete={complete}", flush=True)
        mp.check_missing(Snapshot(), name, prefix, seen, complete, capped, apply=False, from_sync=from_sync)
    except Exception:
        print("#### FAILED", name, traceback.format_exc()[-600:], flush=True)
yes = lambda p: True
key = lambda k, pre: (lambda x: stable_sku(supplier_key=k, product_id=x, product_url="", prefix=pre))
def config_supplier(k):
    from run_and_verify import build_supplier
    cfg = load_suppliers()[k]; sup = build_supplier(k, cfg, HttpClient(verify_ssl=s.verify_ssl, request_delay=1.0)); ps = sup.run()
    return {p.sku: p.is_available for p in ps}, sup.scrape_was_complete, sup.missing_lookup(), (lambda p: bool(meta_value(p, META_SUPPLIER_URL)))
def http():
    h = requests.Session(); h.verify = False; return h
def avi():
    from src.suppliers import avigifts_supplier as m
    return {key("avigifts", "AVI")(p["sku"]): p["in_stock"] for p in m.fetch_all() if p["sku"]}, m.LAST_FETCH["complete"], av.store_api(m.BASE, http()), yes
def jul():
    from src.suppliers import golyan_supplier as m
    return {key("julian", "JUL")(p["sku"]): p["in_stock"] for p in m.fetch_all() if p["sku"]}, m.LAST_FETCH["complete"], av.store_api(m.BASE, http()), yes
def art():
    from src.suppliers import israel_judaica_supplier as m
    ses = m.login(os.getenv("IJ_USER", ""), os.getenv("IJ_PASSWORD", "")); f = lambda: {key("art", "ART")(p["sku"]): True for p in m.fetch_all(ses)}
    return f(), True, av.second_reading(f), yes
def mur():
    import muriel_sync as m
    f = lambda: {"MUR-" + i["id"]: True for i in requests.get(m.DATA_URL, headers={"User-Agent": m.UA}, timeout=90).json()["items"]}
    return f(), True, av.second_reading(f), yes
def grv():
    import gravitys_upload as m
    r = m.scrape_gravitys(); return {f"GRV-{p['sku']}": p.get("is_in_stock", True) for p in r}, m.FULL_SCAN["ok"], av.store_api("https://gravitys.co.il", http(), sku_of=lambda p: p["sku"][4:]), yes
def hc():
    import hcraft_common as H
    def f():
        t = H.get_token(); ids = H.categories(t)
        return {f"HC-{p['id']}": True for n in H.TARGETS for p in H.fetch_category(t, ids[n])}
    return f(), True, av.second_reading(f), yes
def mms():
    from src.suppliers import mms_supplier as m
    f = lambda: {f"MMS-{n}": True for n in m.file_numbers(os.environ["MMS_DROPBOX_URL"])}
    return f(), True, av.second_reading(f), yes
sys.argv = sys.argv[:1]
for a in (("Perla", "PER", lambda: config_supplier("perlahome")), ("Paldinox", "PDX", lambda: config_supplier("paldinox")),
          ("Avi Gifts", "AVI", avi), ("Golyan", "JUL", jul), ("ART", "ART", art), ("Muriel", "MUR", mur),
          ("Gravitys", "GRV", grv), ("Home Craft", "HC", hc), ("M.M.S", "MMS", mms)):
    run(*a)
print("=== END", flush=True)
