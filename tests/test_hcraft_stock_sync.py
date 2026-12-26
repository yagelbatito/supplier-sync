"""Home Craft stock sync must not undo a quantity set by the owner."""
from types import SimpleNamespace

import hcraft_stock_sync as sync


def run(monkeypatch, product, member, variable=False, variations=()):
    puts = []

    class FakeWC:
        def __init__(self, **kw):
            pass

        def get(self, endpoint, params=None):
            return [product] if endpoint == "products" else list(variations)

        def put(self, endpoint, data):
            puts.append((endpoint, data))

    monkeypatch.setattr(sync, "APPLY", True)
    monkeypatch.setattr(sync, "WooCommerceClient", FakeWC)
    monkeypatch.setattr(sync, "load_app_settings", lambda: SimpleNamespace(
        woocommerce_url="", woocommerce_key="", woocommerce_secret="", wp_user="",
        wp_app_password="", verify_ssl=True))
    monkeypatch.setattr(sync, "H", SimpleNamespace(
        SKU_PREFIX="HC", TARGETS={"c": ("c", 1)}, get_token=lambda: "t",
        categories=lambda t: {"c": 1}, fetch_category=lambda t, c: [],
        group_products=lambda p: [{"members": [("red", member)], "variable": variable}]))
    sync.main()
    return puts


def test_owner_quantity_is_kept(monkeypatch):
    product = {"id": 1, "stock_status": "outofstock", "manage_stock": True}
    assert run(monkeypatch, product, {"id": 9, "isInStock": True}) == []


def test_unmanaged_product_still_follows_supplier(monkeypatch):
    product = {"id": 1, "stock_status": "instock", "manage_stock": False}
    assert run(monkeypatch, product, {"id": 9, "isInStock": False}) == [
        ("products/1", {"stock_status": "outofstock", "manage_stock": False})]


def test_only_unmanaged_colours_follow_supplier(monkeypatch):
    def colour(vid, managed):
        return {"id": vid, "stock_status": "instock", "manage_stock": managed,
                "attributes": [{"option": "red"}]}

    product = {"id": 1, "stock_status": "instock", "manage_stock": False}
    puts = run(monkeypatch, product, {"id": 9, "isInStock": False}, True,
               [colour(11, True), colour(12, "parent"), colour(13, False)])
    assert puts == [("products/1/variations/13", {"stock_status": "outofstock"})]
