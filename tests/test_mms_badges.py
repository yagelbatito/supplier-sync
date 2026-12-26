"""Finding and removing M.M.S sale stickers."""
import cv2
import numpy as np
import pytest

import mms_remove_badges as tool
from src.suppliers import mms_image_clean as mic

COLOURS = {"dark": ((30, 30, 30), (60, 50, 200)), "red": ((30, 25, 185), (255, 255, 255)),
           "yellow": ((20, 195, 235), (20, 20, 20))}


def room():
    """A softly lit, textured wall with a round mirror on it."""
    y, x = np.mgrid[0:800, 0:800]
    grain = np.random.default_rng(2).normal(0, 4, (800, 800))
    img = np.clip(np.dstack([150 + x / 16 + grain, 160 + y / 16 + grain, 170 + x / 20 + grain]), 0, 255).astype(np.uint8)
    cv2.circle(img, (250, 420), 150, (200, 205, 205), -1)
    cv2.circle(img, (250, 420), 150, (40, 70, 110), 8)
    return img


def with_sticker(colour, centre=(640, 150), r=100):
    fill, ink = COLOURS[colour]
    img = room()
    cv2.circle(img, centre, r, fill, -1, cv2.LINE_AA)
    for n, (text, size) in enumerate((("NOVEMBER", 0.8), ("SALE", 0.8), ("299", 1.6))):
        cv2.putText(img, text, (centre[0] - (70 if n == 0 else 40), centre[1] - 30 + 38 * n),
                    cv2.FONT_HERSHEY_SIMPLEX, size, ink, 2 if n < 2 else 4, cv2.LINE_AA)
    return img


class AI:
    available = True

    def __init__(self, *answers):
        self.answers = list(answers)

    def chat_messages(self, *a, **k):
        return self.answers.pop(0)


YES, NO = '{"sticker": true}', '{"sticker": false}'


@pytest.mark.parametrize("colour", COLOURS)
@pytest.mark.parametrize("centre", [(640, 150), (150, 130), (640, 640)])
def test_sticker_is_found_and_replaced_with_wall(colour, centre):
    img = with_sticker(colour, centre)
    out, circle = mic.strip_badge(img)
    assert np.hypot(circle[0] - centre[0], circle[1] - centre[1]) < 6 and abs(circle[2] - 100) < 8
    assert np.abs(cv2.blur(out, (15, 15)).astype(int) - cv2.blur(room(), (15, 15))).max() < 25
    far = np.hypot(*(np.mgrid[0:800, 0:800] - np.array(centre[::-1])[:, None, None])) > 140
    assert np.array_equal(out[far], img[far])


def test_round_mirror_is_not_a_sticker():
    out, circle = mic.strip_badge(room())
    assert circle is None and np.array_equal(out, room())


def test_model_can_veto():
    img = with_sticker("dark")
    assert mic.strip_badge(img, AI(NO))[1] is None
    assert mic.strip_badge(img, AI(YES))[1] is not None
    assert mic.strip_badge(img, AI(""))[1] is not None      # no answer: a sure circle is still removed


@pytest.mark.parametrize("sticker,answers,expected", [
    (True, (YES, NO), "removed"),
    (True, (YES, YES), "manual"),       # something is still there
    (False, (NO,), "clean"),
    (False, (YES,), "manual"),          # the model sees a sticker we couldn't locate
    (False, ("",), "manual")])
def test_result_of_each_photo(sticker, answers, expected):
    raw = cv2.imencode(".png", with_sticker("dark") if sticker else room())[1].tobytes()
    assert tool.clean_photo(raw, AI(*answers))[0] == expected
