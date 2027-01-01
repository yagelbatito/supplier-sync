"""Floralis: 15% off from 1,000 ILS, 12% off below. The price on her site decides, sale or not."""

import pytest

from src.core.config_loader import load_suppliers
from src.pricing.price_calculator import calculate_price


@pytest.mark.parametrize("price, regular, expected", [
    (1485, 0, 1262),
    (1001, 0, 851),
    (1000, 0, 850),
    (999, 0, 879),
    (100, 0, 88),
    (900, 2000, 792),       # on sale at the supplier: only the current price counts
    (1500, 3000, 1275),
    (0, 0, 0),
])
def test_floralis_price(price, regular, expected):
    assert calculate_price(price, load_suppliers()["floralis"], regular) == expected


def test_only_floralis_has_price_tiers():
    assert [k for k, c in load_suppliers().items() if c.low_price_below is not None] == ["floralis"]
