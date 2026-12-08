# -*- coding: utf-8 -*-
"""Clean the two M.M.S promo folders (November Sale + clearance) off the store.

Each image in these Dropbox folders carries a round SALE badge (red "NOVEMBER
SALE" or yellow "חיסול מלאי") with the real sale price, plus the usual bottom
banner. We:
  * GPT-read the SALE price from the badge + the SKU from the banner,
  * locate the badge (clearance disc detector / Hough top-right) and soft-remove
    it (inpaint + feathered blur so a complex background becomes a soft area),
  * crop the bottom banner,
  * set the store price = sale_price * 1.8 and pin it in mms_price_overrides.json,
  * re-upload the clean image.

    python mms_promo_clean.py              # DRY-RUN (report only)
    python mms_promo_clean.py --apply
    python mms_promo_clean.py --apply --limit=3
"""
import base64
import json
import os
import re
import sys
import warnings
import zipfile

warnings.filterwarnings("ignore")
import cv2
import numpy as np
from dotenv import load_dotenv
from PIL import Image

load_dotenv()
from src.core.config_loader import load_app_settings
from src.enrichment.openai_client import OpenAIClient
from src.suppliers import mms_image_clean as mic
from src.suppliers.mms_supplier import crop_banner
from src.woocommerce.client import WooCommerceClient

SCRATCH = r"C:\Users\smada\AppData\Local\Temp\claude\ccc6b909bee67225\bfce40c2-2fd6-4053-864b-185ef2e8e0ac\scratchpad"
ZIP = os.path.join(SCRATCH, "mms.zip")
OVERRIDES_PATH = os.path.join("config", "mms_price_overrides.json")
TARGET_PREFIXES = ("000.", "100.")   # נובמבר סייל, מבצעי חיסול
MULT = 1.8
FLAG = "_mms_promo_cleaned"
APPLY = "--apply" in sys.argv
LIMIT = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--limit=")), 0)


def hough_topright(img):
    H, W = img.shape[:2]
    blur = cv2.medianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), 5)
    circles = cv2.HoughCircles(blur, cv2.HOUGH_GRADIENT, dp=1.2, minDist=W,
                               param1=80, param2=45,
                               minRadius=int(0.09 * W), maxRadius=int(0.26 * W))
    if circles is None:
        return None
    best = None
    for cx, cy, r in np.round(circles[0]).astype(int):
        if cx > 0.5 * W and cy < 0.55 * H and (best is None or r > best[2]):
            best = (int(cx), int(cy), int(r))
    return best


def detect_circle_any(img):
    """Clearance yellow disc (mic) -> Hough top-right (November) -> None."""
    c = mic.detect_circle(img)
    if c:
        return c
    return hough_topright(img)


def soft_remove(img, circle):
    """Remove the badge disc with a full-res inpaint. The mask is widened to
    r*1.45 because Hough/контур under-estimate the radius by ~20%; too tight a
    mask leaves a ring of the badge colour that inpaint then propagates inward
    (a solid coloured blob). A generous mask lands the inpaint boundary on the
    background, so the disc fills with the surrounding wall/scene."""
    H, W = img.shape[:2]
    cx, cy, r = circle
    R = int(r * 1.45)
    mask = np.zeros((H, W), np.uint8)
    cv2.circle(mask, (cx, cy), R, 255, -1)
    return cv2.inpaint(img, mask, 12, cv2.INPAINT_TELEA)


def gpt_read(img, ai):
    # downscale so the vision call is fast (full-res 1800px images are ~25s each)
    h, w = img.shape[:2]
    if w > 820:
        img = cv2.resize(img, (820, int(h * 820 / w)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    uri = "data:image/jpeg;base64," + base64.b64encode(buf).decode()
    msg = [{"role": "user", "content": [
        {"type": "text", "text":
         "זו תמונת מוצר של ספק. ייתכן ויש עליה עיגול מבצע (אדום 'NOVEMBER SALE' או "
         "צהוב 'חיסול מלאי') עם מחיר מבצע, ובאנר תחתון עם 'מק\"ט: <מספר>/<מספר>'. "
         "החזר JSON בלבד: {\"has_circle\": <true/false>, "
         "\"sale_price\": <מחיר המבצע הגדול שבעיגול, מספר שלם, או null>, "
         "\"sku\": \"<המספר שלפני הסימן / בבאנר, כולל אפסים מובילים>\"}"},
        {"type": "image_url", "image_url": {"url": uri}}]}]
    raw = ai.chat_messages(msg, max_tokens=180, temperature=0, json_mode=True)
    try:
        d = json.loads(raw)
        sp = d.get("sale_price")
        sp = int(sp) if sp not in (None, "", 0) else None
        return bool(d.get("has_circle")), sp, re.sub(r"\D", "", str(d.get("sku", "")))
    except Exception:
        return False, None, ""


def load_overrides():
    try:
        with open(OVERRIDES_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def skus_from_filename(path):
    """The SKU(s) are the >=5-digit groups in the filename (first = primary).
    A leading sort-prefix like '0000.' is <5 digits so it's skipped."""
    base = path.split("/")[-1]
    return re.findall(r"\d{5,8}", base)


def find_product(c, groups):
    """Match any filename SKU group to a store product; tolerate zero-pad."""
    seen = []
    for g in groups:
        for v in (g, g.lstrip("0"), g.zfill(6), g.zfill(7)):
            if v and v not in seen:
                seen.append(v)
    for v in seen:
        r = c.get("products", params={"sku": f"MMS-{v}", "_fields": "id,sku,name,regular_price,status"})
        if r:
            return r[0]
    return None


def main():
    s = load_app_settings()
    c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key,
                          consumer_secret=s.woocommerce_secret, wp_user=s.wp_user,
                          wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=not APPLY)
    ai = OpenAIClient(os.getenv("OPENAI_API_KEY", ""), model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    overrides = load_overrides()

    zf = zipfile.ZipFile(ZIP)
    imgs = [n for n in zf.namelist()
            if n.lower().endswith((".jpg", ".jpeg", ".png"))
            and "/" in n and n.split("/")[0].startswith(TARGET_PREFIXES)]
    print(f"promo images in target folders: {len(imgs)}", flush=True)

    stats = {"seen": 0, "no_circle": 0, "no_price": 0, "no_match": 0,
             "located": 0, "not_located": 0, "updated": 0, "failed": 0}
    rows = []
    done = 0

    # Phase 1: read every image once, run GPT in parallel (the API call is the
    # bottleneck at ~20s each, so 61 serial = ~20min; 8-wide pool ~= 3min).
    from concurrent.futures import ThreadPoolExecutor
    raw_imgs = {}
    for n in imgs:
        data = zf.open(n).read()
        im = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if im is not None:
            raw_imgs[n] = im
    gpt = {}
    _cnt = [0]

    def _do(n):
        r = gpt_read(raw_imgs[n], ai)
        _cnt[0] += 1
        if _cnt[0] % 10 == 0:
            print(f"  …gpt {_cnt[0]}/{len(raw_imgs)}", flush=True)
        return n, r
    with ThreadPoolExecutor(max_workers=8) as ex:
        for n, r in ex.map(_do, list(raw_imgs.keys())):
            gpt[n] = r
    print(f"  gpt done ({len(gpt)})", flush=True)

    # Phase 2: match + (apply) clean/upload, sequential.
    for n in imgs:
        stats["seen"] += 1
        im = raw_imgs.get(n)
        if im is None:
            stats["failed"] += 1
            continue
        has_circle, sale, _ = gpt.get(n, (False, None, ""))
        if not has_circle:
            stats["no_circle"] += 1
            continue
        if not sale:
            stats["no_price"] += 1
            continue
        groups = skus_from_filename(n)
        prod = find_product(c, groups) if groups else None
        if not prod:
            stats["no_match"] += 1
            rows.append(("/".join(groups) or "?", "NO MATCH", sale, int(round(sale * MULT)), "-", os.path.basename(n)))
            continue
        circle = detect_circle_any(im)
        stats["located" if circle else "not_located"] += 1
        new_price = int(round(sale * MULT))
        rows.append((prod["sku"], prod.get("name", "")[:24], sale, new_price,
                     prod.get("regular_price"), "cut" if circle else "NO-CUT"))
        done += 1
        if not APPLY:
            if LIMIT and done >= LIMIT:
                break
            continue
        try:
            out = soft_remove(im, circle) if circle else im
            pil = crop_banner(Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB)))
            clean = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
            ok, buf = cv2.imencode(".jpg", clean, [cv2.IMWRITE_JPEG_QUALITY, 92])
            media_id = c.upload_media(buf.tobytes(), f"{prod['sku'].lower()}-promo.jpg", "image/jpeg")
            payload = {"regular_price": str(new_price),
                       "meta_data": [{"key": FLAG, "value": "1"},
                                     {"key": "original_supplier_price", "value": str(sale)},
                                     {"key": "calculated_store_price", "value": str(new_price)}]}
            if media_id:
                payload["images"] = [{"id": media_id}]
            c.put(f"products/{prod['id']}", payload)
            overrides[prod["sku"]] = new_price
            stats["updated"] += 1
            if stats["updated"] % 10 == 0:
                print(f"  …updated {stats['updated']}", flush=True)
        except Exception as exc:
            stats["failed"] += 1
            print(f"  fail {prod['sku']}: {str(exc)[:60]}", flush=True)
        if LIMIT and done >= LIMIT:
            break

    if APPLY:
        with open(OVERRIDES_PATH, "w", encoding="utf-8") as f:
            json.dump(overrides, f, ensure_ascii=False, indent=2)

    print(f"\n=== {'APPLIED' if APPLY else 'DRY-RUN'} ===", flush=True)
    print("SKU | name | sale | new(x1.8) | old | img", flush=True)
    for sku, name, sale, newp, old, cut in rows:
        print(f"  {sku:16} | {name:24} | {sale:>6} | {newp:>6} | {str(old):>6} | {cut}", flush=True)
    print(stats, flush=True)


if __name__ == "__main__":
    main()
