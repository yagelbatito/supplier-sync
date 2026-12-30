# one-off, read-only: which original belongs to which product, and the originals that carry a sticker
import base64, io, json, os, re, sys, warnings
from concurrent.futures import ThreadPoolExecutor
warnings.filterwarnings("ignore")
import cv2, numpy as np
from openai import OpenAI
from PIL import Image
from src.core.config_loader import load_app_settings
from src.enrichment.openai_client import OpenAIClient
from src.suppliers.mms_image_clean import find_badge, has_sticker
from src.suppliers.mms_supplier import _ocr, download_zip
from src.suppliers.photo_swap import supplier_products
from src.woocommerce.client import WooCommerceClient
s = load_app_settings()
c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key, consumer_secret=s.woocommerce_secret,
                      wp_user=s.wp_user, wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=True)
ai = OpenAIClient(os.environ["OPENAI_API_KEY"], model="gpt-4o-mini"); raw_ai = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
prods = {p["sku"].split("-", 1)[1]: p for p in supplier_products(c, "MMS-") if p.get("images")}
for k, p in prods.items():
    print("PROD " + json.dumps([k, p["images"][0]["date_created_gmt"], p["images"][0]["src"].split("/")[-1]]), flush=True)
z = download_zip(os.environ["MMS_DROPBOX_URL"])
files = [i for i in z.infolist() if re.search(r"\.(jpe?g|png)$", i.filename, re.I)]
data = [(i, z.read(i)) for i in files]
def one(a):
    i, raw = a
    try:
        nums = [n for n in re.findall(r"\d{4,10}", i.filename.split("/")[-1]) if n in prods]
        mkt = str(_ocr(raw_ai, raw, "gpt-4o-mini").get("mkt", ""))
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        k = min(1, 1000 / max(img.shape[:2])); small = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        circle, sure = find_badge(img)
        full = has_sticker(img, ai)
        crop = None
        if circle:
            x, y, r = circle; crop = has_sticker(img[max(0, int(y-1.2*r)):int(y+1.2*r), max(0, int(x-1.2*r)):int(x+1.2*r)], ai)
        b = base64.b64encode(cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 82])[1]).decode() if (full or crop or sure) else ""
        return dict(f=i.filename, t=i.date_time, nums=nums, mkt=mkt, circle=[v*k for v in circle] if circle else None, sure=sure, full=full, crop=crop, size=img.shape[:2]), b
    except Exception as e:
        return dict(f=i.filename, err=str(e)[:80]), ""
with ThreadPoolExecutor(6) as pool:
    for n, (d, b) in enumerate(pool.map(one, data)):
        print(f"FILE {n} " + json.dumps(d, ensure_ascii=False), flush=True)
        for k in range(0, len(b), 8000): print(f"IMG {n} {b[k:k+8000]}", flush=True)
