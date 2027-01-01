"""A product without a picture is never published; it gets the supplier's picture once there is one."""
import pytest

from src.models.product import SupplierProduct
from src.suppliers import avigifts_supplier as avi
from src.woocommerce.product_service import ProductService


class Client:
    def __init__(self, images=(), refuse_images=False):
        self.state = {"id": 1, "meta_data": [], "images": list(images)}
        self.refuse, self.puts = refuse_images, []

    def get(self, endpoint, params=None):
        return self.state

    def put(self, endpoint, data):
        if self.refuse and data.get("images"):
            raise RuntimeError("image could not be fetched")
        self.puts.append(data)
        return {"id": 1}


def update(client, images):
    p = SupplierProduct(supplier_name="Golyan", supplier_key="julian", supplier_product_id="1", supplier_url="",
                        sku="JUL-1", name="x", original_description="", price=10, stock_status="instock",
                        is_available=True, images=images, status="publish")
    p.calculated_price = 10
    ProductService(client).update(1, p, [], [])
    return client.puts[-1]


def test_without_a_picture_it_is_not_republished():
    assert update(Client(), [])["status"] == "draft"


def test_the_supplier_picture_is_added_and_it_goes_live():
    sent = update(Client(), ["https://s.co.il/1.jpg"])
    assert sent["images"] == [{"src": "https://s.co.il/1.jpg"}] and sent["status"] == "publish"


def test_a_picture_that_cannot_be_fetched_leaves_it_a_draft():
    sent = update(Client(refuse_images=True), ["https://s.co.il/1.jpg"])
    assert sent["status"] == "draft" and "images" not in sent


def test_a_logo_is_not_a_picture():
    assert update(Client(), ["https://s.co.il/logo.png"])["status"] == "draft"


def test_existing_pictures_are_left_alone():
    sent = update(Client(images=[{"id": 5}]), ["https://s.co.il/1.jpg"])
    assert sent["status"] == "publish" and "images" not in sent


def test_set_publish_needs_a_picture():
    c = Client()
    ProductService(c).set_publish(1)
    assert c.puts == []


@pytest.mark.parametrize("file, ok", [("c5-scaled.jpg", True), ("c5.jpg", True), ("c5-1-scaled.jpg", True),
                                      ("c5-2.jpg", False), ("c5-20.jpg", False), ("xc5.jpg", False), ("c5g-1.jpg", False)])
def test_library_picture_must_carry_the_exact_sku(file, ok):
    class Session:
        def get(self, *a, **k):
            return type("R", (), {"status_code": 200, "json": lambda s: [{"source_url": "https://a/" + file}]})()
    assert bool(avi.find_picture("C5", ["c5", "c5-2"], Session())) == ok
