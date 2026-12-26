"""Erasing the supplier name from Muriel photos."""
import json

import cv2
import numpy as np
import pytest

import muriel_erase_name as tool
from src.suppliers.muriel_name import _REFS, erase_name, erase_name_bytes, find_name
from src.suppliers.photo_swap import Sheets, swap_main_photo


def photo(name=True, width=600, name_width=240, typeface=0):
    img = np.full((600, 600, 3), 255, np.uint8)
    if name:
        ref = cv2.imread(str(_REFS[typeface]))
        ref = cv2.resize(ref, (name_width, round(ref.shape[0] * name_width / ref.shape[1])))
        x = (600 - name_width) // 2
        img[30:30 + ref.shape[0], x:x + name_width] = ref
    cv2.putText(img, "150", (270, 130), cv2.FONT_HERSHEY_COMPLEX, 0.8, (0, 0, 0), 1)
    cv2.putText(img, "35 x 110", (240, 170), cv2.FONT_HERSHEY_COMPLEX, 0.8, (0, 0, 0), 1)
    cv2.rectangle(img, (120, 220), (480, 590), (40, 60, 90), 12)
    return cv2.resize(img, (width, width))


def jpg(img):
    return cv2.imencode(".jpg", img)[1].tobytes()


@pytest.mark.parametrize("typeface", [0, 1])
@pytest.mark.parametrize("width,name_width", [(300, 240), (600, 240), (1500, 240), (600, 140), (600, 400)])
def test_name_is_erased_and_the_rest_is_untouched(width, name_width, typeface):
    before = photo(width=width, name_width=name_width, typeface=typeface)
    after = erase_name(before)
    k = width / 600
    assert after[:round(80 * k)].min() > 200
    below = round(100 * k)          # 2 = white against almost-white
    assert np.abs(after[below:].astype(int) - before[below:]).max() <= 2
    assert find_name(after)[0] < 0.6


def test_photo_without_the_name_is_left_alone():
    assert erase_name(photo(name=False)) is None
    noise = np.random.default_rng(1).integers(0, 255, (500, 500, 3), np.uint8)
    assert erase_name(noise) is None


class Store:
    def __init__(self, upload=77):
        self.upload, self.puts = upload, []

    def upload_media(self, *a):
        return self.upload

    def put(self, endpoint, data):
        self.puts.append(data)


def product(photo_name="p0172.webp"):
    return {"id": 1, "sku": "MUR-p0172", "name": "מתלה", "meta_data": [],
            "images": [{"id": 5, "src": f"https://store/wp-content/{photo_name}"}, {"id": 6, "src": "x"}]}


def test_main_photo_is_swapped_and_originals_are_remembered():
    store = Store()
    swap_main_photo(store, product(), b"new", "x.jpg", tool.ORIGINALS)
    assert [i["id"] for i in store.puts[0]["images"]] == [77, 6]
    assert json.loads(store.puts[0]["meta_data"][0]["value"]) == [5, 6]


def test_refused_upload_leaves_the_product_as_is():
    store = Store(upload=None)
    with pytest.raises(RuntimeError):
        swap_main_photo(store, product(), b"new", "x.jpg", tool.ORIGINALS)
    assert store.puts == []


@pytest.mark.parametrize("name,expected", [
    ("p0172.webp", True), ("p0172-1.webp", True), ("mur-p0172-clean.jpg", True), ("mur-p0172-clean-1.jpg", True),
    ("IMG_1234.jpg", False), ("p0173.webp", False)])
def test_photos_the_owner_replaced_are_not_touched(name, expected):
    assert tool.is_supplier_photo(product(name)) is expected


def test_preview_sheet(tmp_path):
    raw = jpg(photo())
    sheets = Sheets(tmp_path / "p")
    sheets.add("MUR-p0172", raw, erase_name_bytes(raw))
    sheets.save()
    assert (tmp_path / "p" / "sheet-001.jpg").stat().st_size > 1000
