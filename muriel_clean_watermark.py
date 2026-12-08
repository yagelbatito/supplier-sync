# -*- coding: utf-8 -*-
"""Crop the 'מוריאל אומנות' text band off Muriel product images.

Some Muriel furniture photos carry a white header band with 'מוריאל אומנות' +
dimensions above the product. GPT confirms a real supplier text band (not a
small code label like 'CNC 34' on a lifestyle canvas), then we crop to the
product (the longest run of content rows) and re-upload. Read-only unless --apply.

    python muriel_clean_watermark.py            # DRY-RUN
    python muriel_clean_watermark.py --apply
"""
import base64
import json
import os
import sys
import warnings

warnings.filterwarnings("ignore")
import cv2
import numpy as np
import requests
from dotenv import load_dotenv

load_dotenv()
from src.core.config_loader import load_app_settings
from src.enrichment.openai_client import OpenAIClient
from src.woocommerce.client import WooCommerceClient

APPLY = "--apply" in sys.argv
FORCE = "--force" in sys.argv   # skip the GPT gate (for re-cropping a leftover text sliver)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120"
FLAG = "_mur_watermark_cropped"

# the 27 flagged by verify_images.py
SKUS = ["p7209", "p6887", "p6859", "p4915", "p4324", "p3815", "p3109", "p3106",
        "p0398", "p0343", "p0336", "p0335", "p0332", "p0330", "p0328", "p0268",
        "p0267", "p0265", "p0264", "p0263", "p0262", "p0261", "p0260", "p0103",
        "p0102", "p0069", "p0008"]
# the ones already cropped once — re-crop these (force) to shave a leftover sliver
CROPPED = ["p6859", "p0343", "p0336", "p0332", "p0328", "p0268", "p0267", "p0265",
           "p0264", "p0263", "p0262", "p0261", "p0260", "p0008"]
if FORCE:
    SKUS = CROPPED


def gpt_check(img, ai):
    """True if the image has a 'מוריאל אומנות' supplier text band (header/footer)."""
    h, w = img.shape[:2]
    im = cv2.resize(img, (640, int(h * 640 / w)), interpolation=cv2.INTER_AREA) if w > 640 else img
    ok, buf = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 85])
    uri = "data:image/jpeg;base64," + base64.b64encode(buf).decode()
    msg = [{"role": "user", "content": [
        {"type": "text", "text":
         "האם על התמונה יש פס טקסט של הספק עם המילים 'מוריאל אומנות' (לרוב עם מידות), "
         "כפותרת למעלה או למטה — להבדיל מתווית קוד קטנה כמו 'CNC 34' על תמונת קיר? "
         "החזר JSON בלבד: {\"muriel_band\": <true/false>}"},
        {"type": "image_url", "image_url": {"url": uri}}]}]
    raw = ai.chat_messages(msg, max_tokens=60, temperature=0, json_mode=True)
    try:
        return bool(json.loads(raw).get("muriel_band"))
    except Exception:
        return False


def crop_product(img):
    """Crop to the longest run of content rows (the product), dropping thin text
    lines separated by white gaps. Returns the cropped image, or None if unsure."""
    H, W = img.shape[:2]
    cov = (cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) < 225).mean(axis=1)
    runs, i = [], 0
    while i < H:
        if cov[i] > 0.04:
            j = i
            while j < H and cov[j] > 0.04:
                j += 1
            runs.append((i, j, j - i))
            i = j
        else:
            i += 1
    if not runs:
        return None
    runs.sort(key=lambda r: -r[2])
    a, b, ln = runs[0]
    if ln < 0.25 * H:          # product block implausibly small — skip to be safe
        return None
    pad = int(0.03 * H)
    # Do NOT pad upward: the watermark text sits just above the product block, so
    # a top pad reaches back into it and leaves a sliver. Shave a hair INTO the
    # product top instead to kill any antialiased text remnant; pad only downward.
    a = min(H - 1, a + int(0.006 * H))
    b = min(H, b + pad)
    min_trim = 0.015 if FORCE else 0.08   # force = shaving a small leftover sliver
    if (H - (b - a)) < min_trim * H:  # barely trims anything → text wasn't separated, skip
        return None
    return img[a:b]


def main():
    s = load_app_settings()
    c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key,
                          consumer_secret=s.woocommerce_secret, wp_user=s.wp_user,
                          wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=not APPLY)
    ai = OpenAIClient(os.getenv("OPENAI_API_KEY", ""), model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    sess = requests.Session(); sess.headers["User-Agent"] = UA
    stats = {"seen": 0, "not_band": 0, "no_crop": 0, "cropped": 0, "failed": 0}
    for sk in SKUS:
        sku = f"MUR-{sk}"
        stats["seen"] += 1
        r = c.get("products", params={"sku": sku, "_fields": "id,sku,name,images"})
        if not r or not (r[0].get("images") or []):
            stats["failed"] += 1
            continue
        p = r[0]
        try:
            raw = sess.get(p["images"][0]["src"], timeout=40).content
            img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                raise ValueError("decode")
        except Exception:
            stats["failed"] += 1
            continue
        if not FORCE and not gpt_check(img, ai):
            stats["not_band"] += 1
            print(f"  skip (no מוריאל band): {sku} {p.get('name','')[:30]}", flush=True)
            continue
        crop = crop_product(img)
        if crop is None:
            stats["no_crop"] += 1
            print(f"  skip (crop unsure): {sku} {p.get('name','')[:30]}", flush=True)
            continue
        print(f"  {'CROP' if APPLY else 'would crop'}: {sku} {p.get('name','')[:30]} "
              f"{img.shape[0]}->{crop.shape[0]}px", flush=True)
        if not APPLY:
            continue
        try:
            ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 92])
            mid = c.upload_media(buf.tobytes(), f"{sku.lower()}-clean.jpg", "image/jpeg")
            payload = {"meta_data": [{"key": FLAG, "value": "1"}]}
            if mid:
                payload["images"] = [{"id": mid}]
            c.put(f"products/{p['id']}", payload)
            stats["cropped"] += 1
        except Exception as exc:
            stats["failed"] += 1
            print(f"    fail {sku}: {str(exc)[:50]}", flush=True)
    print(f"\n=== {'APPLIED' if APPLY else 'DRY-RUN'} ===\n{stats}", flush=True)


if __name__ == "__main__":
    main()
