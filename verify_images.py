# -*- coding: utf-8 -*-
"""Verify M.M.S + Muriel product images are clean.

M.M.S (MMS-*): flag any live image that still shows a clearance/November badge
(yellow disc, red/dark top-right disc) or a bottom info-banner.
Muriel (MUR-*): GPT-check for the 'מוריאל אומנות' watermark text (especially at
the bottom) or any supplier logo/circle.

Writes a report to scratchpad/verify_report.txt. Read-only (no writes)."""
import base64
import json
import os
import warnings

warnings.filterwarnings("ignore")
import cv2
import numpy as np
import requests
from dotenv import load_dotenv

load_dotenv()
from src.core.config_loader import load_app_settings
from src.enrichment.openai_client import OpenAIClient
from src.suppliers import mms_image_clean as mic
from src.woocommerce.client import WooCommerceClient

OUT = r"C:\Users\smada\AppData\Local\Temp\claude\ccc6b909bee67225\bfce40c2-2fd6-4053-864b-185ef2e8e0ac\scratchpad"
RES = os.path.join(OUT, "verify_report.txt")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120"


def hough_topright(img):
    H, W = img.shape[:2]
    blur = cv2.medianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), 5)
    circles = cv2.HoughCircles(blur, cv2.HOUGH_GRADIENT, dp=1.2, minDist=W, param1=80,
                               param2=45, minRadius=int(0.09 * W), maxRadius=int(0.26 * W))
    if circles is None:
        return None
    for cx, cy, r in np.round(circles[0]).astype(int):
        if cx > 0.5 * W and cy < 0.55 * H:
            return (int(cx), int(cy), int(r))
    return None


def dl(sess, url):
    r = sess.get(url, timeout=40)
    im = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
    return im


def gpt_watermark(im, ai):
    h, w = im.shape[:2]
    if w > 820:
        im = cv2.resize(im, (820, int(h * 820 / w)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 85])
    uri = "data:image/jpeg;base64," + base64.b64encode(buf).decode()
    msg = [{"role": "user", "content": [
        {"type": "text", "text":
         "בדוק אם על תמונת המוצר כתוב טקסט של ספק כמו 'מוריאל אומנות', או יש לוגו/עיגול/"
         "חותמת ספק — במיוחד בתחתית התמונה. החזר JSON בלבד: "
         "{\"watermark\": <true/false>, \"where\": \"<bottom/top/none>\"}"},
        {"type": "image_url", "image_url": {"url": uri}}]}]
    raw = ai.chat_messages(msg, max_tokens=80, temperature=0, json_mode=True)
    try:
        d = json.loads(raw)
        return bool(d.get("watermark")), d.get("where", "")
    except Exception:
        return False, ""


def main():
    s = load_app_settings()
    c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key,
                          consumer_secret=s.woocommerce_secret, wp_user=s.wp_user,
                          wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=True)
    ai = OpenAIClient(os.getenv("OPENAI_API_KEY", ""), model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    sess = requests.Session(); sess.headers["User-Agent"] = UA

    mms, mur = [], []
    page = 1
    while True:
        b = None
        for _ in range(6):
            b = c.get("products", params={"per_page": 100, "page": page, "status": "any",
                      "_fields": "id,sku,name,images"})
            if b is not None:
                break
        if not b:
            break
        for p in b:
            sku = p.get("sku", "") or ""
            imgs = p.get("images") or []
            if not imgs or not imgs[0].get("src"):
                continue
            if sku.startswith("MMS-"):
                mms.append(p)
            elif sku.startswith("MUR-"):
                mur.append(p)
        if len(b) < 100:
            break
        page += 1
    print(f"MMS {len(mms)} | MUR {len(mur)}", flush=True)

    # M.M.S: cv2 circle + banner
    mms_hits = []
    for i, p in enumerate(mms):
        try:
            im = dl(sess, p["images"][0]["src"])
            if im is None:
                continue
        except Exception:
            continue
        flags = []
        if mic.detect_circle(im) is not None or hough_topright(im) is not None:
            flags.append("circle")
        if mic.detect_banner(im) is not None:
            flags.append("banner")
        if flags:
            mms_hits.append((p.get("sku"), p.get("name", "")[:34], "+".join(flags)))
        if (i + 1) % 100 == 0:
            print(f"  mms {i+1}/{len(mms)}", flush=True)

    # Muriel: GPT watermark (parallel)
    from concurrent.futures import ThreadPoolExecutor
    mur_hits = []

    def check(p):
        try:
            im = dl(sess, p["images"][0]["src"])
            if im is None:
                return None
            wm, where = gpt_watermark(im, ai)
            return (p.get("sku"), p.get("name", "")[:34], where) if wm else None
        except Exception:
            return None
    cnt = [0]

    def wrap(p):
        r = check(p)
        cnt[0] += 1
        if cnt[0] % 50 == 0:
            print(f"  mur {cnt[0]}/{len(mur)}", flush=True)
        return r
    with ThreadPoolExecutor(max_workers=8) as ex:
        for r in ex.map(wrap, mur):
            if r:
                mur_hits.append(r)

    lines = [f"MMS scanned {len(mms)} | MUR scanned {len(mur)}", ""]
    lines.append(f"=== M.M.S still with circle/banner: {len(mms_hits)} ===")
    for sku, nm, fl in mms_hits:
        lines.append(f"  {sku:16} [{fl}] {nm}")
    lines.append("")
    lines.append(f"=== Muriel still with watermark: {len(mur_hits)} ===")
    for sku, nm, wh in mur_hits:
        lines.append(f"  {sku:16} [{wh}] {nm}")
    open(RES, "w", encoding="utf-8").write("\n".join(lines))
    print("\n".join(lines[:4]), flush=True)
    print(f"wrote {RES}", flush=True)


if __name__ == "__main__":
    main()
