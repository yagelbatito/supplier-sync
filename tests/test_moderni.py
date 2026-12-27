import json

import cv2
import numpy as np
import pytest

import moderni_sync as sync
from src.suppliers import moderni_supplier as mod
from src.suppliers.moderni_image import clean


@pytest.mark.parametrize("name,skus", [
    ("604764.jpeg", ["604764"]),
    ("551773.775.774.jpg", ["551773", "551775", "551774"]),
    ("604060.61.62 (2).jpg", ["604060", "604061", "604062"]),
    ("604709.712A.jpg", ["604709", "604712"]),
])
def test_file_name_lists_the_skus(name, skus):
    assert mod.file_skus(name) == skus


@pytest.mark.parametrize("code,want", [
    ("6047641190", ("604764", 1190)),        # large furniture: four digits
    ("604762790", ("604762", 790)),
    ("6047140690", ("604714", 690)),         # printed as 0690
    ("551655039", ("551655", 39)),
    ("999999039", None),                     # not the product of this file
])
def test_price_is_what_follows_the_sku(code, want):
    assert mod.split_code(code, ["604764", "604762", "604714", "551655"]) == want


@pytest.mark.parametrize("texts,want", [
    (["902452099", "50%"], 50), (["%30 מבצע"], 30), (["604093090"], 0), (["50%", "30%"], -1)])
def test_printed_sale(texts, want):
    assert mod.sale_percent(texts) == want


def test_catalogue_is_sound():
    cat = mod.load_catalog()
    skus = [i.sku for i in cat.items]
    assert len(skus) == len(set(skus)) > 600
    for i in cat.items:
        assert i.photo in cat.photos and i.category and i.name
        assert i.hold or mod.PRICE_MIN <= i.price <= mod.PRICE_MAX
        assert "מודרני" not in i.name
        for word in (i.sku, str(i.price) + "₪"):
            assert word not in i.title()
    assert all(len(b) == 4 and max(b) <= 1.05 for p in cat.photos.values() for b in p["boxes"])


def test_held_products_are_not_uploaded():
    ready, held = sync.choose([mod.Item("1", "א", 50), mod.Item("4", "ד", 49, hold="חשוד")])
    assert (list(ready), list(held)) == (["1"], ["4"])


def test_sale_starts_and_ends_with_the_photo():
    full, half = mod.Item("1", "מראה", 100, photo="a"), mod.Item("2", "מראה", 100, photo="b", discount=0.5)
    items, gone = sync.merge_new([full, half], [mod.Item("1", "x", 100, photo="a", discount=0.5),
                                                mod.Item("2", "x", 100, photo="b")], {"a", "b"}, {"a", "b"})
    assert [(i.sku, sync.price_for(i.cost()), i.hold) for i in items] == [("1", 90, ""), ("2", 180, "")] and not gone


def test_replaced_photo_that_cannot_be_read_leaves_the_store_alone():
    items, gone = sync.merge_new([mod.Item("1", "מראה", 100, photo="a")], [], {"a"}, {"a"})
    assert items[0].hold and not gone


def test_new_photo_of_a_known_product():
    old = [mod.Item("1", "כד", 100, category="אגרטלים וואזות", photo="a"), mod.Item("2", "ב", 100, photo="b"),
           mod.Item("3", "ג", 100, photo="c")]
    items, gone = sync.merge_new(old, [mod.Item("1", "x", 120, photo="n"), mod.Item("2", "x", 300, photo="m")], {"b"})
    got = {i.sku: i for i in items}
    assert (got["1"].price, got["1"].name, got["1"].category, got["1"].hold) == (120, "כד", "אגרטלים וואזות", "")
    assert got["2"].hold                     # tripled: a person has to look
    assert gone == ["3"]


def test_store_price():
    assert sync.price_for(790) == 1422 and sync.price_for(49) == 89 and sync.price_for(100) == 180


def test_a_folder_that_fails_is_an_error_not_an_empty_shop():
    class S:
        def get(self, *a, **k):
            return type("R", (), {"text": "<html></html>", "raise_for_status": lambda s: None})()
    with pytest.raises(RuntimeError):
        mod.list_photos(S())


def _photo(caption=True):
    rng = np.random.default_rng(1)
    im = rng.integers(60, 190, (600, 500, 3), np.uint8)
    if caption:
        im[540:] = 255
        cv2.putText(im, "604762790  120x40x45cm", (10, 580), 0, 0.8, (0, 0, 0), 2)
    return im


def test_caption_is_cut_and_photo_kept():
    out = clean(_photo(), [(10, 560, 330, 582)])
    assert 530 <= out.shape[0] <= 540 and (out == _photo()[: out.shape[0]]).all()


def test_print_beside_a_product_is_painted():
    im = np.full((600, 500, 3), 255, np.uint8)
    cv2.rectangle(im, (60, 80), (300, 560), (30, 60, 90), -1)
    want = im.copy()
    cv2.putText(im, "560113099", (340, 520), 0, 0.7, (0, 0, 0), 2)
    out = clean(im, [(340, 502, 470, 522)])
    assert out.shape == im.shape and (out == want).all()


class _AI:
    def __init__(self, reply):
        self.reply = reply

    def chat_messages(self, *_a, **_k):
        return json.dumps(self.reply)


def _read(code_ai, code_ocr, after=()):
    seen = [[(code_ocr, [10, 560, 200, 582]), ("120x40x45cm", [220, 560, 330, 582])], list(after)]
    reply = {"name": "ספסל נפתח עץ", "products": [{"code": code_ai, "letter": "", "size": "120x40x45"}]}
    items, _ = mod.read_photo("id", 1, "604762.jpg", _photo(), _AI(reply), ocr=lambda _i: seen.pop(0))
    return items[0]


def test_new_photo_is_used_only_when_all_readers_agree():
    ok = _read("604762790", "604762790")
    assert (ok.sku, ok.price, ok.size, ok.hold) == ("604762", 790, "120x40x45", "")
    assert _read("604762790", "604762190").hold
    assert _read("604999790", "604999790").hold
    assert _read("604762790", "604762790", after=[("604762790", [1, 1, 9, 9])]).hold


def test_half_price_mirrors():
    got = {i.size: sync.to_product(i).calculated_price for i in mod.load_catalog().items if i.discount}
    assert got == {"50x50": 90, "60x60": 117, "70x70": 153, "80x80": 180}
    assert sum(1 for i in mod.load_catalog().items if i.discount) == 7


@pytest.mark.parametrize("told,discount,held", [(50, 0.5, False), (0, 0, True), (30, 0, True)])
def test_new_photo_with_a_sale(told, discount, held):
    seen = [[("604762790", [10, 560, 200, 582]), ("50%", [220, 560, 260, 582])], []]
    reply = {"name": "ספסל נפתח עץ", "products": [{"code": "604762790", "size": "120x40x45"}], "sale_percent": told}
    items, _ = mod.read_photo("id", 1, "604762.jpg", _photo(), _AI(reply), ocr=lambda _i: seen.pop(0))
    assert (items[0].discount, bool(items[0].hold)) == (discount, held)


def test_known_product_is_read_even_when_the_file_name_omits_it():
    seen = [[("902452099", [10, 560, 200, 582]), ("50%", [220, 560, 260, 582])], []]
    reply = {"name": "מראת מתכת", "products": [{"code": "902452099", "size": "50x50"}], "sale_percent": 50}
    items, _ = mod.read_photo("id", 5, "902462.jpg", _photo(), _AI(reply), ocr=lambda _i: seen.pop(0), known=["902452"])
    assert (items[0].sku, items[0].price, items[0].discount, items[0].hold) == ("902452", 99, 0.5, "")


def test_update_keeps_the_categories_the_product_already_has():
    old = {"categories": [{"id": 48, "name": "מזנונים"}, {"id": 33, "name": "New collection"}]}
    assert sync.keep_categories([48], old) == [48, 33]
    assert sync.keep_categories([48], {}) == [48]
