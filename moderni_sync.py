# -*- coding: utf-8 -*-
"""One-off: replace the phone number in the product descriptions. Not for main.

Raw descriptions are read (context=edit) right before writing, and only the
number itself changes. Safe to run again: finished products no longer match."""
import sys
import time
import warnings

warnings.filterwarnings("ignore")
from src.core.config_loader import load_app_settings
from src.woocommerce.client import WooCommerceClient

OLD, NEW = "050-5766659", "053-3221955"
FIELDS = ("description", "short_description")
apply = "--apply" in sys.argv
limit = next((int(a.split("=")[1] or 0) for a in sys.argv if a.startswith("--limit=")), 0)
s = load_app_settings()
c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key, consumer_secret=s.woocommerce_secret,
                      wp_user=s.wp_user, wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=not apply)


def tries(call):
    for wait in (5, 20, 60, None):
        try:
            return call()
        except Exception as exc:
            print("  retry:", str(exc).split("?")[0][:120], flush=True)
            if wait is None:
                raise
            time.sleep(wait)


seen = found = changed = failed = other = page = 0
while True:
    page += 1
    batch = tries(lambda: c.get("products", params={"per_page": 50, "page": page, "status": "any", "orderby": "id",
                                                    "order": "desc", "context": "edit",
                                                    "_fields": "id,sku,description,short_description"}))
    todo = []
    for p in batch:
        seen += 1
        new = {f: p[f].replace(OLD, NEW) for f in FIELDS if OLD in (p.get(f) or "")}
        if new:
            todo.append({"id": p["id"], **new})
        elif any("5766659" in (p.get(f) or "") for f in FIELDS):
            other += 1
            print("  OTHER FORM", p["id"], p["sku"], flush=True)
    if limit:
        todo = todo[:max(0, limit - found)]
    found += len(todo)
    if todo and apply:
        want = {t["id"]: t for t in todo}
        for r in tries(lambda: c.post("products/batch", {"update": todo}))["update"]:
            if r.get("error") or NEW not in r.get("description", "") + r.get("short_description", ""):
                failed += 1
                print("  FAIL", r.get("id"), str(r.get("error"))[:120], flush=True)
            else:
                changed += 1
        if limit:
            for i, t in want.items():
                back = c.get(f"products/{i}", params={"context": "edit", "_fields": "id,sku,description,short_description"})
                print("  SAMPLE", i, back["sku"], "exact:", all(back[f] == t[f] for f in FIELDS if f in t), flush=True)
    if page % 20 == 0:
        print(f"  page {page}: seen={seen} found={found} changed={changed} failed={failed}", flush=True)
    if len(batch) < 50 or (limit and found >= limit):
        break
print(f"=== {'APPLIED' if apply else 'PREVIEW'} seen={seen} found={found} changed={changed} failed={failed} other={other} ===")
sys.exit(1 if failed else 0)
