"""
Products the supplier no longer offers.

A sync only updates what it finds at the supplier, so a product that vanished
there used to stay for sale here forever. At the end of a full scan each sync
calls check_missing(), which takes a product off the site (draft + out of stock,
never deleted) only when ALL of these hold:

  1. it was missing from two full scans in a row, at least MIN_GAP_HOURS apart;
  2. we then looked for that product itself at the supplier, and it is not there
     or is marked out of stock;
  3. that look-up is proven to work in this run: it must find products that the
     scan did find.

A scan that failed, was partial or lost a large share of the catalog counts for
nothing. When in doubt the product stays. A product that returns to the supplier
returns to the site. The owner's decisions in the bot always win.
"""
import time
from datetime import datetime, timedelta, timezone

from src.woocommerce.owner_lock import META_HIDDEN_LOCK, is_locked, meta_value

META_MISSING_SINCE = "smadar_missing_since"   # first full scan that did not find it
META_RETIRED = "smadar_retired"               # when this module took it off the site

GONE, ALIVE, UNKNOWN = "gone", "alive", "unknown"
MIN_GAP_HOURS = 12
MAX_MISSING_SHARE = 0.40
PROBES = 3
MAX_UNKNOWN_IN_A_ROW = 5
BOT_UPLOAD = "-WA-"                           # uploaded by the owner, not by a sync


def _store_products(client, prefix):
    page = 1
    while True:
        for attempt in range(4):
            try:
                batch = client.get("products", params={
                    "per_page": 100, "page": page, "status": "any", "orderby": "id", "order": "asc",
                    "_fields": "id,sku,name,type,status,stock_status,permalink,images,meta_data"})
                break
            except Exception:
                if attempt == 3:
                    raise
                time.sleep(3 * (attempt + 1))
        yield from (p for p in batch if (p.get("sku") or "").startswith(prefix + "-"))
        if len(batch) < 100:
            return
        page += 1


def _meta(key, value):
    return {"key": key, "value": value}


def _ask(lookup, product):
    try:
        answer = lookup(product)
    except Exception as exc:
        print(f"   look-up failed [{product['sku']}]: {str(exc)[:80]}", flush=True)
        return UNKNOWN
    return answer if answer in (GONE, ALIVE) else UNKNOWN


def check_missing(client, supplier, prefix, seen, complete, lookup, *, apply,
                  from_sync=lambda p: True, now=None):
    """
    seen       {store sku: is it available} for everything the scan found
    complete   False when the scan failed or was partial
    lookup     product → GONE / ALIVE / UNKNOWN, asked at the supplier itself
    from_sync  False for products with this prefix that the sync did not create
    Returns counters. With apply=False nothing is written.
    """
    stats = dict.fromkeys(("missing", "first_time", "waiting", "retired", "returned",
                           "still_there", "unknown"), 0)
    print(f"\n── missing products: {supplier} ({'APPLY' if apply else 'REPORT'}) ──", flush=True)
    if not complete or not seen:
        print("   scan was not complete: nothing is counted as missing", flush=True)
        return stats

    now = now or datetime.now(timezone.utc)
    products = [p for p in _store_products(client, prefix)
                if BOT_UPLOAD not in p["sku"] and from_sync(p)]

    # ── found again ──
    clear = []
    for p in products:
        if p["sku"] not in seen:
            continue
        if meta_value(p, META_RETIRED) and p["status"] == "draft":
            if not seen[p["sku"]] or is_locked(p, META_HIDDEN_LOCK) or not p.get("images"):
                continue
            stats["returned"] += 1
            print(f"   BACK [{p['sku']}] {p['name'][:50]}", flush=True)
            if apply:
                change = {"status": "publish", "meta_data": [_meta(META_RETIRED, ""), _meta(META_MISSING_SINCE, "")]}
                if p.get("type") != "variable":
                    change["stock_status"] = "instock"
                client.put(f"products/{p['id']}", change)
        elif meta_value(p, META_MISSING_SINCE) or meta_value(p, META_RETIRED):
            clear.append({"id": p["id"], "meta_data": [_meta(META_MISSING_SINCE, ""), _meta(META_RETIRED, "")]})

    # ── not found ──
    # a retired product that is published again was brought back by the owner
    published = [p for p in products if p["status"] == "publish" and not
                 (meta_value(p, META_RETIRED) and p["sku"] not in seen)]
    missing = [p for p in published if p["sku"] not in seen]
    stats["missing"] = len(missing)
    if len(missing) > MAX_MISSING_SHARE * len(published):
        print(f"   🛑 {len(missing)} of {len(published)} are missing; that looks like a bad scan. "
              f"Nothing is counted.", flush=True)
        return stats

    mark, due = [], []
    for p in missing:
        since = meta_value(p, META_MISSING_SINCE)
        try:
            first = datetime.fromisoformat(since) if since else None
        except (TypeError, ValueError):
            first = None
        if first is None:
            stats["first_time"] += 1
            mark.append({"id": p["id"], "meta_data": [_meta(META_MISSING_SINCE, now.isoformat())]})
        elif now - first < timedelta(hours=MIN_GAP_HOURS):
            stats["waiting"] += 1
        else:
            due.append(p)

    if due:
        probes = [p for p in published if seen.get(p["sku"])][:PROBES]
        answers = [_ask(lookup, p) for p in probes]
        if not probes or any(a != ALIVE for a in answers):
            print(f"   🛑 the look-up at the supplier is not reliable now ({answers}); "
                  f"{len(due)} products wait for the next scan.", flush=True)
            stats["unknown"] += len(due)
            due = []

    in_a_row = 0
    for n, p in enumerate(due):
        answer = _ask(lookup, p)
        if answer == UNKNOWN:
            stats["unknown"] += 1
            in_a_row += 1
            if in_a_row >= MAX_UNKNOWN_IN_A_ROW:
                stats["unknown"] += len(due) - n - 1
                print("   🛑 the supplier stopped answering; the rest wait for the next scan.", flush=True)
                break
            continue
        in_a_row = 0
        if answer == ALIVE:
            stats["still_there"] += 1
            clear.append({"id": p["id"], "meta_data": [_meta(META_MISSING_SINCE, "")]})
            continue
        stats["retired"] += 1
        print(f"   OFF [{p['sku']}] {p['name'][:50]} {p.get('permalink', '')}", flush=True)
        if apply:
            client.put(f"products/{p['id']}", {
                "status": "draft", "stock_status": "outofstock",
                "meta_data": [_meta(META_RETIRED, now.isoformat()), _meta(META_MISSING_SINCE, "")]})

    if apply:
        changes = mark + clear
        for i in range(0, len(changes), 50):
            client.post("products/batch", {"update": changes[i:i + 50]})
    print(f"   {stats}", flush=True)
    return stats
