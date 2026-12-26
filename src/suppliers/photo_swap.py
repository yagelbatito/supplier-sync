# -*- coding: utf-8 -*-
"""Replace a product's main photo in a way that can be undone, and draw
before/after sheets. Used by muriel_erase_name.py and mms_remove_badges.py."""
import json
import time

import cv2
import numpy as np

from src.woocommerce.owner_lock import meta_value

SLEEP = 0.4                             # be gentle on the store


def supplier_products(client, sku_prefix):
    page = 1
    while True:
        batch = client.get("products", params={"per_page": 100, "page": page, "status": "any",
                                               "orderby": "id", "order": "asc",
                                               "_fields": "id,sku,name,images,meta_data"})
        yield from (p for p in batch if (p.get("sku") or "").startswith(sku_prefix))
        if len(batch) < 100:
            return
        page += 1


def swap_main_photo(client, product, new_photo, filename, key):
    """Swap the main photo, keep any others, and remember the old ones under `key`."""
    images = product["images"]
    media_id = client.upload_media(new_photo, filename, "image/jpeg")
    if not media_id:
        # Never touch the product without its new photo.
        raise RuntimeError("the store refused the image upload")
    old_ids = json.dumps([i["id"] for i in images])
    images = [{"id": media_id, "alt": images[0].get("alt") or product.get("name", "")},
              *({"id": i["id"]} for i in images[1:])]
    client.put(f"products/{product['id']}", {"images": images, "meta_data": [{"key": key, "value": old_ids}]})


def undo(client, sku_prefix, key):
    restored = 0
    for p in list(supplier_products(client, sku_prefix)):
        ids = meta_value(p, key)
        if ids:
            client.put(f"products/{p['id']}", {"images": [{"id": i} for i in json.loads(ids)],
                                               "meta_data": [{"key": key, "value": ""}]})
            restored += 1
            time.sleep(SLEEP)
    print(f"=== UNDO: {restored} products restored ===", flush=True)


def _tile(raw, size=300):
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    k = size / max(img.shape[:2])
    img = cv2.resize(img, (max(1, round(img.shape[1] * k)), max(1, round(img.shape[0] * k))),
                     interpolation=cv2.INTER_AREA)
    tile = np.full((size + 34, size + 10, 3), 235, np.uint8)
    tile[5:5 + img.shape[0], 5:5 + img.shape[1]] = img
    return tile


class Sheets:
    """Collects (label, before, after) and writes pictures of 12 pairs each."""

    def __init__(self, folder, per_sheet=12):
        self.folder, self.per_sheet, self.pairs, self.count = folder, per_sheet, [], 0

    def add(self, label, before, after):
        self.pairs.append((label, before, after))
        if len(self.pairs) == self.per_sheet:
            self.save()

    def save(self):
        if not self.pairs:
            return
        cells = []
        for label, before, after in self.pairs:     # before on the left, after on the right
            cell = np.hstack([_tile(before), _tile(after)])
            cv2.putText(cell, label, (8, cell.shape[0] - 9), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 1)
            cells.append(cell)
        if len(cells) % 2:
            cells.append(np.full_like(cells[0], 235))
        self.folder.mkdir(exist_ok=True)
        self.count += 1
        cv2.imwrite(str(self.folder / f"sheet-{self.count:03d}.jpg"),
                    np.vstack([np.hstack(cells[i:i + 2]) for i in range(0, len(cells), 2)]))
        self.pairs = []
