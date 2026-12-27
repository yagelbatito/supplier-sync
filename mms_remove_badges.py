# -*- coding: utf-8 -*-
"""Read-only check of access to the store's photos. Not for main."""
import re
from datetime import datetime, timezone

import requests

from src.core.config_loader import load_app_settings
from src.woocommerce.client import WooCommerceClient, site_access_headers

s = load_app_settings()
base = s.woocommerce_url.rstrip("/")
c = WooCommerceClient(url=s.woocommerce_url, consumer_key=s.woocommerce_key, consumer_secret=s.woocommerce_secret,
                      wp_user=s.wp_user, wp_app_password=s.wp_app_password, verify_ssl=s.verify_ssl, dry_run=True)
p = c.get("products", params={"per_page": 1, "_fields": "id,images"})[0]
src = p["images"][0]["src"]
print("CHECK token set:", bool(site_access_headers()), "| photo on the store host:", src.startswith(base))
for label, url in (("api", base + "/wp-json/wc/store/v1/products?per_page=1"), ("photo", src)):
    r = requests.get(url, headers=site_access_headers(), timeout=30, allow_redirects=False)
    title = re.search(r"<title>(.*?)</title>", r.text[:5000], re.S) if "html" in r.headers.get("content-type", "") else None
    code = re.search(r"error code:?\s*(\d+)", r.text[:20000], re.I) if title else None
    print("CHECK", label, url.removeprefix(base), r.status_code, "ray", r.headers.get("cf-ray"), "mitigated",
          r.headers.get("cf-mitigated"), "server", r.headers.get("server"), "cache", r.headers.get("cf-cache-status"),
          "title", title and title.group(1).strip(), "code", code and code.group(1),
          datetime.now(timezone.utc).strftime("%d/%m %H:%M:%S UTC"), flush=True)
