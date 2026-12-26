"""Erasing the supplier name from Muriel photos."""
import json

import cv2
import numpy as np
import pytest

import muriel_erase_name as tool
from src.suppliers.muriel_name import _REF, erase_name, erase_name_bytes, find_name


def photo(name=True, width=600, name_width=240):
    img = np.full((600, 600, 3), 255, np.uint8)
    if name:
        ref = cv2.imread(str(_REF))
        ref = cv2.resize(ref, (name_width, round(ref.shape[0] * name_width / ref.shape[1])))
        x = (600 - name_width) // 2
        img[30:30 + ref.shape[0], x:x + name_width] = ref
    cv2.putText(img, "150", (270, 130), cv2.FONT_HERSHEY_COMPLEX, 0.8, (0, 0, 0), 1)
    cv2.putText(img, "35 x 110", (240, 170), cv2.FONT_HERSHEY_COMPLEX, 0.8, (0, 0, 0), 1)
    cv2.rectangle(img, (120, 220), (480, 590), (40, 60, 90), 12)
    return cv2.resize(img, (width, width))


def jpg(img):
    return cv2.imencode(".jpg", img)[1].tobytes()


@pytest.mark.parametrize("width,name_width", [(300, 240), (600, 240), (1500, 240), (600, 140), (600, 400)])
def test_name_is_erased_and_the_rest_is_untouched(width, name_width):
    before = photo(width=width, name_width=name_width)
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


PRODUCT = {"id": 1, "sku": "MUR-p1", "name": "מתלה", "meta_data": [],
           "images": [{"id": 5, "src": "named"}, {"id": 6, "src": "plain"}]}


def cleaned():
    files = {"named": jpg(photo()), "plain": jpg(photo(name=False))}
    return tool.clean_images(PRODUCT, files.get)


def test_only_the_named_photo_is_swapped_and_originals_are_remembered():
    store = Store()
    tool.apply_to_product(store, PRODUCT, cleaned())
    assert [i["id"] for i in store.puts[0]["images"]] == [77, 6]
    assert json.loads(store.puts[0]["meta_data"][0]["value"]) == [5, 6]


def test_refused_upload_leaves_the_product_as_is():
    store = Store(upload=None)
    with pytest.raises(RuntimeError):
        tool.apply_to_product(store, PRODUCT, cleaned())
    assert store.puts == []


def test_preview_sheet(tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "PREVIEW_DIR", tmp_path / "p")
    raw = jpg(photo())
    tool.save_sheet([("MUR-p1", raw, erase_name_bytes(raw))], 1)
    assert (tmp_path / "p" / "sheet-001.jpg").stat().st_size > 1000
