"""One-off: replace M.M.S store photos with clean ones made from the supplier's originals,
by the reviewed plan in mms_photo_plan.json. Preview by default; --apply; --undo."""
import base64, io, json, os, sys, time, warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
warnings.filterwarnings("ignore")
import cv2, numpy as np
from src.core.config_loader import load_app_settings
from src.suppliers.mms_supplier import download_zip
from src.suppliers.photo_swap import SLEEP, Sheets, supplier_products, swap_main_photo, undo
from src.woocommerce.client import WooCommerceClient
from src.woocommerce.owner_lock import meta_value
import clean_photo
KEY = "_mms_original_images"
apply = "--apply" in sys.argv
limit = next((int(a.split("=")[1] or 0) for a in sys.argv if a.startswith("--limit=")), 0)
s = load_app_settings()
c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key, consumer_secret=s.woocommerce_secret,
                      wp_user=s.wp_user, wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=False)
if "--undo" in sys.argv:
    undo(c, "MMS-", KEY); sys.exit()
plan = json.load(open("mms_photo_plan.json"))
only = os.getenv("ONLY", "")
if only: plan = {k: v for k, v in plan.items() if k in only.split(",")}
skip = set(filter(None, os.getenv("SKIP", "").split(",")))
z = download_zip(os.environ["MMS_DROPBOX_URL"]); names = set(z.namelist())
todo = [p for p in supplier_products(c, "MMS-") if p.get("images") and p["sku"][4:] in plan and p["sku"][4:] not in skip and not meta_value(p, KEY)]
todo.sort(key=lambda p: not plan[p["sku"][4:]]["circle"])        # sticker photos first
print("to do", len(todo), "of", len(plan), flush=True)
if limit: todo = todo[:limit]
def make(p):
    try:
        d = plan[p["sku"][4:]]
        if d["file"] not in names: return "gone", None, None
        with lock: raw = z.read(d["file"])
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if list(img.shape[:2]) != d["size"]: return "changed", None, None
        out = clean_photo.clean(img, d["circle"], d["boxes"], d.get("tight", False))
        return "ok", raw, cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()
    except Exception as e: return "error " + str(e)[:80], None, None
import threading; lock = threading.Lock()
sheets, done, bad = Sheets(Path("mms_preview")), 0, 0
with ThreadPoolExecutor(3) as pool:
    for p, (state, raw, new) in zip(todo, pool.map(make, todo)):
        if state == "ok" and apply:
            try: swap_main_photo(c, p, new, f"{p['sku'].lower()}-photo.jpg", KEY); time.sleep(SLEEP)
            except Exception as e: state = "error " + str(e)[:80]
        elif state == "ok": sheets.add(p["sku"] + (" *" if plan[p["sku"][4:]]["circle"] else ""), raw, new)
        if state == "ok": done += 1; print("DONE" if apply else "OK", p["sku"], flush=True)
        else:
            bad += 1; print("FAIL", p["sku"], state, flush=True)
            if bad >= 15: print("stopped"); pool.shutdown(wait=False, cancel_futures=True); break
sheets.save()
print(f"=== {'APPLIED' if apply else 'PREVIEW'} done={done} failed={bad} ===", flush=True)
if not apply:
    for f in sorted(Path("mms_preview").glob("*.jpg")):
        t = base64.b64encode(cv2.imencode(".jpg", cv2.imread(str(f)), [cv2.IMWRITE_JPEG_QUALITY, 75])[1]).decode()
        for i in range(0, len(t), 8000): print("SHEET", f.name, t[i:i + 8000], flush=True)
