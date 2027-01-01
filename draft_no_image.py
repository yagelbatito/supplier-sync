"""One-off, read-only: do suppliers show a picture on the product page when the feed has none?"""
import collections, re, time, warnings
warnings.filterwarnings("ignore")
import requests
from src.suppliers import avigifts_supplier as avi, golyan_supplier as jul
h = requests.Session(); h.verify = False; h.headers["User-Agent"] = avi.UA
for name, m in (("avi", avi), ("jul", jul)):
    bare = []
    for page in range(1, 90):
        r = h.get(m.STORE_API, params={"per_page": 100, "page": page}, timeout=40)
        if r.status_code != 200: print(name, "page", page, r.status_code); break
        b = r.json(); bare += [p for p in b if not p.get("images")]
        if len(b) < 100: break
        time.sleep(.3)
    print("BARE", name, len(bare), collections.Counter(p.get("type") for p in bare), "in stock", sum(p["is_in_stock"] for p in bare), flush=True)
    step = max(1, len(bare) // 25)
    for p in bare[::step][:25]:
        r = h.get(p["permalink"], timeout=40); t = r.text
        g = re.search(r'woocommerce-product-gallery.*?</figure>|woocommerce-product-gallery.{0,3000}', t, re.S)
        og = re.findall(r'property="og:image" content="([^"]+)"', t)
        byname = {}
        sku = p["sku"]
        for ext in ("jpg",):
            for im in re.findall(r'https?://[^"\s]+/uploads/[^"\s]+?\.(?:jpe?g|png|webp)', t):
                if sku and sku.lower() in im.lower(): byname[im] = 1
        print("PAGE", name, sku, p["id"], r.status_code, "gallery:", [i.split("/")[-1] for i in re.findall(r'src="([^"]+)"', g[0])][:2] if g else None, "og:", og[:1], "sku-in-url:", list(byname)[:2], flush=True)
        r2 = h.get(m.BASE + "/wp-json/wp/v2/media", params={"search": sku, "per_page": 3}, timeout=40)
        try: print("   media:", r2.status_code, [x.get("source_url") for x in r2.json()] if r2.status_code == 200 else "", flush=True)
        except Exception as e: print("   media err", str(e)[:50])
        time.sleep(.5)
print("=== END", flush=True)
