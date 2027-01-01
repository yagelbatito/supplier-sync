"""
Is one product still offered by its supplier? Used by missing_products before a
product is taken off the site. Anything that is not a clear answer is UNKNOWN.
"""
import re
import time
from urllib.parse import urlsplit

from src.core.constants import DEFAULT_USER_AGENT, META_SUPPLIER_PRODUCT_ID, META_SUPPLIER_URL
from src.woocommerce.missing_products import ALIVE, GONE, UNKNOWN
from src.woocommerce.owner_lock import meta_value

PAUSE = 1.0


def perla(http):
    """The product page says schema.org InStock / OutOfStock; a removed one is 404."""
    def lookup(product):
        url = meta_value(product, META_SUPPLIER_URL)
        if not url:
            return UNKNOWN
        r = http._session.get(url, headers={"Referer": "https://www.perlahome.co.il/"}, timeout=30)
        time.sleep(PAUSE)
        if r.status_code in (404, 410):
            return GONE
        if r.status_code != 200:
            return UNKNOWN
        states = set(re.findall(r"schema\.org/(InStock|OutOfStock|SoldOut|Discontinued)", r.text))
        if "InStock" in states:
            return ALIVE
        return GONE if states else UNKNOWN
    return lookup


def shopify(http):
    """Shopify serves /products/<handle>.js; a removed product is 404."""
    def lookup(product):
        url = (meta_value(product, META_SUPPLIER_URL) or "").split("?")[0].rstrip("/")
        if "/products/" not in urlsplit(url).path:
            return UNKNOWN
        r = http._session.get(url + ".js", headers={"Accept": "application/json"}, timeout=30)
        time.sleep(PAUSE)
        if r.status_code in (404, 410):
            return GONE
        if r.status_code != 200:
            return UNKNOWN
        return ALIVE if r.json().get("available") else GONE
    return lookup


def store_api(base, session, sku_of=None):
    """A WooCommerce supplier with the public Store API: ask for the SKU."""
    def lookup(product):
        sku = sku_of(product) if sku_of else meta_value(product, META_SUPPLIER_PRODUCT_ID)
        if not sku:
            return UNKNOWN
        r = session.get(f"{base}/wp-json/wc/store/v1/products", params={"sku": sku}, timeout=40,
                        headers={"Accept": "application/json", "User-Agent": DEFAULT_USER_AGENT})
        time.sleep(PAUSE / 2)
        if r.status_code != 200 or not isinstance(r.json(), list):
            return UNKNOWN
        found = [p for p in r.json() if str(p.get("sku", "")).strip() == str(sku).strip()]
        return ALIVE if any(p.get("is_in_stock", True) for p in found) else GONE
    return lookup


def second_reading(read):
    """A supplier without product pages: read the whole catalog again, once.
    read() → {store sku: is it available}."""
    again = {}

    def lookup(product):
        if not again:
            again.update(read())
        if not again:
            return UNKNOWN
        return ALIVE if again.get(product["sku"]) else GONE
    return lookup
