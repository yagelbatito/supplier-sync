"""Supplier syncs must keep what the owner decided in the bot."""
from types import SimpleNamespace

import pytest

import run_and_verify as rv
from src.models.product import SupplierProduct
from src.woocommerce.owner_lock import META_HIDDEN_LOCK, META_PRICE_LOCK, lock_meta
from src.woocommerce.product_service import ProductService


class Store:
    def __init__(self, **product):
        self.p = {"id": 1, "sku": "S", "status": "publish", "stock_status": "instock",
                  "regular_price": "990", "images": [{"id": 5}], "meta_data": [], **product}

    def get(self, endpoint, params=None):
        return dict(self.p)

    def put(self, endpoint, data):
        meta = {m["key"]: m for m in self.p["meta_data"] + data.get("meta_data", [])}
        self.p.update({**data, "meta_data": list(meta.values())})
        return dict(self.p)


def supplier_product(price=839, available=True):
    p = SupplierProduct(supplier_name="x", supplier_key="x", supplier_product_id="1", supplier_url="",
                        sku="S", name="שולחן", price=500, is_available=available,
                        stock_status="instock" if available else "outofstock")
    p.calculated_price = price
    return p


def sync(store, monkeypatch, product=None, stale=None):
    monkeypatch.setattr(rv, "fix_existing_fields", lambda *a, **k: [])
    config = SimpleNamespace(sync_images=False, draft_when_out_of_stock=True, allow_republish=True)
    existing = stale or store.get("")
    return rv.update_existing_product(product or supplier_product(), existing, config,
                                      ProductService(store), {"out_of_stock": 0})[1]["changes"]


def meta(store, key):
    return {m["key"]: m["value"] for m in store.p["meta_data"]}.get(key)


def test_unlocked_product_follows_supplier(monkeypatch):
    store = Store(status="draft", stock_status="outofstock")
    sync(store, monkeypatch)
    assert (store.p["regular_price"], store.p["status"], store.p["stock_status"]) == ("839", "publish", "instock")


def test_locked_price_is_kept_and_supplier_price_recorded(monkeypatch):
    store = Store(meta_data=[lock_meta(META_PRICE_LOCK, True)])
    assert "locked by owner" in sync(store, monkeypatch)[0]
    assert store.p["regular_price"] == "990" and meta(store, "calculated_store_price") == "839"


def test_released_lock_follows_supplier(monkeypatch):
    store = Store(meta_data=[lock_meta(META_PRICE_LOCK, False)])
    sync(store, monkeypatch)
    assert store.p["regular_price"] == "839"


def test_hidden_product_is_not_republished(monkeypatch):
    store = Store(status="draft", stock_status="outofstock", regular_price="839",
                  meta_data=[lock_meta(META_HIDDEN_LOCK, True)])
    sync(store, monkeypatch)
    assert (store.p["status"], store.p["stock_status"]) == ("draft", "outofstock")


def test_lock_added_after_the_sync_loaded_its_cache(monkeypatch):
    store = Store()
    stale = store.get("")
    store.put("", {"meta_data": [lock_meta(META_PRICE_LOCK, True)]})
    sync(store, monkeypatch, stale=stale)
    assert store.p["regular_price"] == "990"


def test_locked_price_product_still_goes_out_of_stock(monkeypatch):
    store = Store(meta_data=[lock_meta(META_PRICE_LOCK, True)])
    sync(store, monkeypatch, supplier_product(available=False))
    assert store.p["stock_status"] == "outofstock" and store.p["regular_price"] == "990"


@pytest.mark.parametrize("by_owner,price,status", [(False, "990", "trash"), (True, "839", "publish")])
def test_full_update_used_by_the_other_syncs(by_owner, price, status):
    store = Store(status="trash", meta_data=[lock_meta(META_PRICE_LOCK, True), lock_meta(META_HIDDEN_LOCK, True)])
    ProductService(store).update(1, supplier_product(), [], [], by_owner=by_owner)
    assert (store.p["regular_price"], store.p["status"]) == (price, status)


def test_product_deleted_by_owner_stays_in_trash(monkeypatch):
    store = Store(status="trash", meta_data=[lock_meta(META_HIDDEN_LOCK, True)])
    monkeypatch.setattr(rv, "ProductMatcher", lambda svc: SimpleNamespace(find_existing=lambda p: store.get("")))
    config = SimpleNamespace(key="x", default_category="c", draft_when_out_of_stock=True, sync_images=False)
    cats = SimpleNamespace(resolve_list=lambda *a: [])
    matcher = SimpleNamespace(match=lambda **k: "c")
    status, detail = rv.process_product(supplier_product(), config, ProductService(store), None, cats,
                                        matcher, None, {}, {})
    assert status == "ok_updated" and store.p["status"] == "trash"


def test_unreadable_lock_blocks_the_write():
    class Broken(Store):
        def get(self, endpoint, params=None):
            raise RuntimeError("403")

    store = Broken()
    with pytest.raises(RuntimeError):
        ProductService(store).update_price_only(1, supplier_product())
    assert store.p["regular_price"] == "990"
