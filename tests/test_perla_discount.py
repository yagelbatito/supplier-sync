"""Perla: 30% off full prices, 12% off prices Perla already discounted."""

import pytest
from bs4 import BeautifulSoup

from src.core.config_loader import load_suppliers
from src.pricing.price_calculator import calculate_price
from src.suppliers.perlahome_supplier import PerlahomeSupplier

ITEM = """<div class="layout_list_item" id="item_id_1" data-item-code="S-1">
<img src="https://x/system/photos/1/show/a.jpg"><h4 class="title">שולחן</h4><a href="/items/1-a"></a>
<span class="stock_state">in_stock</span>
<p class="price text-left"><span>מחיר</span> {price}</p>
<p class="origin_price line-through"><span>מחיר רגיל:</span> {origin}</p></div>"""


def our_price(price, origin):
    class OnePage(PerlahomeSupplier):
        def scrape(self):
            div = BeautifulSoup(ITEM.format(price=price, origin=origin), "html.parser").div
            return [self._parse_listing_item(div, "שולחנות")]

    return OnePage(load_suppliers()["perlahome"], None).run()[0].calculated_price


@pytest.mark.parametrize("price, origin, expected", [
    ("3,000 ₪", "", 2100),             # full price: 30% off
    ("1,200 ₪", "3,000 ₪", 1056),      # already discounted: 12% off the current price
    ("2,499 ₪", "5,499 ₪", 2199),
    ("1,000 ₪", "1,000 ₪", 700),       # same price is not a discount
    ("1,000 ₪", "0 ₪", 700),
])
def test_perla_price(price, origin, expected):
    assert our_price(price, origin) == expected


def test_other_suppliers_are_not_affected():
    for key, cfg in load_suppliers().items():
        if key != "perlahome":
            assert cfg.discounted_price_multiplier is None
            assert calculate_price(100, cfg, 300) == calculate_price(100, cfg)
