"""One-off: pictures for store products that have none. Preview prints a contact sheet; --apply adds the pictures."""
import base64, io, json, os, sys, time, warnings
warnings.filterwarnings("ignore")
import requests
from concurrent.futures import ThreadPoolExecutor
from PIL import Image, ImageDraw
from src.core.config_loader import load_app_settings
from src.core.utils import stable_sku
from src.woocommerce.client import WooCommerceClient
from src.suppliers import avigifts_supplier as avi, golyan_supplier as jul, israel_judaica_supplier as ij
APPLY = "--apply" in sys.argv
SKIP = set(json.load(open("skip_pictures.json"))) if os.path.exists("skip_pictures.json") else set()
s = load_app_settings()
c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key, consumer_secret=s.woocommerce_secret,
                      wp_user=s.wp_user, wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=not APPLY)
def page(n):
    for _ in range(4):
        try: return c.get("products", params={"per_page": 100, "page": n, "status": "publish", "_fields": "id,sku,name,images"})
        except Exception: time.sleep(3)
    raise SystemExit(f"page {n} failed")
P = []
with ThreadPoolExecutor(3) as ex:
    for b in ex.map(page, range(1, 226)): P += [p for p in b if not p["images"]]
P = list({p["id"]: p for p in P}.values())
K = lambda k, pre, x: stable_sku(supplier_key=k, product_id=x, product_url="", prefix=pre)
A = {p["sku"]: p for p in avi.fetch_all() if p["sku"]}
F = {K("avigifts", "AVI", k): (k, p) for k, p in A.items()}
F |= {K("julian", "JUL", p["sku"]): (p["sku"], p) for p in jul.fetch_all() if p["sku"]}
F |= {K("art", "ART", p["sku"]): (p["sku"], p) for p in ij.fetch_all(ij.login(os.getenv("IJ_USER", ""), os.getenv("IJ_PASSWORD", "")))}
T = []
for p in P:
    k, f = F.get(p["sku"], (None, None))
    if not f: print("NOFEED", p["sku"], p["name"]); continue
    im = f["images"]
    if not im and p["sku"].startswith("AVI-"): im = avi.find_picture(k, A); time.sleep(.3)
    if im: T.append((p, f["name"], im[:5]))
print(f"NOPIC {len(P)} published without a picture; pictures found for {len(T)}", flush=True)
def get(u):
    try:
        r = requests.get(u, timeout=30, verify=False, headers={"User-Agent": "Mozilla/5.0"}); return Image.open(io.BytesIO(r.content)).convert("RGB")
    except Exception as e: return None
if not APPLY:
    W, tiles = 190, []
    for i, (p, n, im) in enumerate(T):
        print("ITEM " + json.dumps([i, p["id"], p["sku"], p["name"], n, im], ensure_ascii=False), flush=True)
        g = get(im[0]); t = Image.new("RGB", (W, W + 14), "white")
        if g: g.thumbnail((W, W)); t.paste(g, (0, 14))
        ImageDraw.Draw(t).text((2, 1), f"{i} {'' if g else 'NO FILE'}", fill="red"); tiles.append(t)
    for q in range(0, len(tiles), 35):
        part = tiles[q:q + 35]; sh = Image.new("RGB", (7 * W, -(-len(part) // 7) * (W + 14)), "white")
        for j, t in enumerate(part): sh.paste(t, (j % 7 * W, j // 7 * (W + 14)))
        o = io.BytesIO(); sh.save(o, "JPEG", quality=70); b = base64.b64encode(o.getvalue()).decode()
        for z in range(0, len(b), 4000): print(f"SHEET{q // 35} {b[z:z + 4000]}", flush=True)
else:
    ok = bad = 0
    for p, n, im in T:
        if p["sku"] in SKIP: print("SKIP", p["sku"]); continue
        try: c.put(f"products/{p['id']}", {"images": [{"src": u} for u in im]}); ok += 1; print("PIC", p["sku"], len(im), flush=True)
        except Exception as e: bad += 1; print("FAILPIC", p["sku"], str(e)[:160], flush=True)
    print(f"ADDED {ok} failed {bad}")
print("=== END", flush=True)
