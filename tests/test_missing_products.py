"""A product leaves the site only after two full scans and a look-up at the supplier."""
from datetime import datetime, timedelta, timezone

import pytest

from src.woocommerce.missing_products import ALIVE, GONE, META_MISSING_SINCE, META_RETIRED, UNKNOWN, check_missing
from src.woocommerce.owner_lock import META_HIDDEN_LOCK, meta_value

T0 = datetime(2027, 1, 1, tzinfo=timezone.utc)
DAY2 = T0 + timedelta(days=2)


class Store:
    def __init__(self, n=10):
        self.p = {i: {"id": i, "sku": f"PER-{i}", "name": f"p{i}", "type": "simple", "status": "publish",
                      "stock_status": "instock", "images": [{"id": 1}], "meta_data": []} for i in range(1, n + 1)}
        self.writes = 0

    def get(self, endpoint, params=None):
        return [dict(p) for p in self.p.values()] if params["page"] == 1 else []

    def put(self, endpoint, data):
        self.writes += 1
        p = self.p[int(endpoint.split("/")[1])]
        for m in data.get("meta_data", []):
            p["meta_data"] = [x for x in p["meta_data"] if x["key"] != m["key"]] + [m]
        p.update({k: v for k, v in data.items() if k not in ("meta_data", "id")})

    def post(self, endpoint, data):
        for u in data["update"]:
            self.put(f"products/{u['id']}", u)

    def all_but(self, *ids):
        return {p["sku"]: True for i, p in self.p.items() if i not in ids}


def lookup(**answers):
    return lambda p: answers.get(p["sku"].replace("-", ""), ALIVE)


def scan(store, seen, when, look=None, complete=True, apply=True, **kw):
    return check_missing(store, "Perla", "PER", seen, complete, look or lookup(PER1=GONE),
                         apply=apply, now=when, **kw)


def test_off_only_after_the_second_scan_and_back_when_it_returns():
    s = Store()
    assert scan(s, s.all_but(1), T0)["first_time"] == 1
    assert s.p[1]["status"] == "publish"
    assert scan(s, s.all_but(1), DAY2)["retired"] == 1
    assert (s.p[1]["status"], s.p[1]["stock_status"]) == ("draft", "outofstock")
    assert scan(s, s.all_but(), DAY2 + timedelta(days=2))["returned"] == 1
    assert (s.p[1]["status"], s.p[1]["stock_status"]) == ("publish", "instock")
    assert not meta_value(s.p[1], META_RETIRED)


def test_two_scans_close_together_count_once():
    s = Store()
    scan(s, s.all_but(1), T0)
    assert scan(s, s.all_but(1), T0 + timedelta(hours=1))["waiting"] == 1
    assert s.p[1]["status"] == "publish"


def test_found_in_between_starts_over():
    s = Store()
    scan(s, s.all_but(1), T0)
    scan(s, s.all_but(), DAY2)
    assert not meta_value(s.p[1], META_MISSING_SINCE)
    assert scan(s, s.all_but(1), DAY2 + timedelta(days=2))["first_time"] == 1
    assert s.p[1]["status"] == "publish"


@pytest.mark.parametrize("answer", [ALIVE, UNKNOWN, None])
def test_stays_when_the_supplier_still_has_it_or_gives_no_answer(answer):
    s = Store()
    scan(s, s.all_but(1), T0)
    assert scan(s, s.all_but(1), DAY2, lookup(PER1=answer))["retired"] == 0
    assert s.p[1]["status"] == "publish"


def test_stays_when_the_lookup_raises():
    s = Store()
    scan(s, s.all_but(1), T0)

    def broken(p):
        raise TimeoutError
    assert scan(s, s.all_but(1), DAY2, broken)["unknown"] == 1
    assert s.p[1]["status"] == "publish"


def test_a_lookup_that_cannot_find_live_products_is_not_trusted():
    s = Store()
    scan(s, s.all_but(1), T0)
    assert scan(s, s.all_but(1), DAY2, lambda p: GONE)["retired"] == 0
    assert all(p["status"] == "publish" for p in s.p.values())


@pytest.mark.parametrize("seen, complete", [({}, True), ({"PER-2": True}, False), ({"PER-2": True}, True)])
def test_bad_scan_counts_for_nothing(seen, complete):
    s = Store()
    scan(s, seen, T0, complete=complete)
    assert s.writes == 0


def test_owner_decisions_win():
    s = Store()
    scan(s, s.all_but(1, 2), T0)
    scan(s, s.all_but(1, 2), DAY2, lookup(PER1=GONE, PER2=GONE))
    s.p[1]["status"] = "publish"                                   # the owner brought it back
    s.p[2]["meta_data"].append({"key": META_HIDDEN_LOCK, "value": "yes"})
    later = DAY2 + timedelta(days=2)
    scan(s, s.all_but(1), later)
    assert s.p[1]["status"] == "publish"
    assert s.p[2]["status"] == "draft"                             # hidden in the bot: stays hidden


def test_back_at_the_supplier_but_sold_out_stays_off():
    s = Store()
    scan(s, s.all_but(1), T0)
    scan(s, s.all_but(1), DAY2)
    scan(s, {**s.all_but(), "PER-1": False}, DAY2 + timedelta(days=2))
    assert s.p[1]["status"] == "draft"


def test_products_the_sync_did_not_create_are_ignored():
    s = Store()
    s.p[1]["sku"] = "PER-PERLAHOME-WA-abc"
    seen = s.all_but(1, 2)
    for when in (T0, DAY2):
        r = scan(s, seen, when, lambda p: GONE if p["id"] in (1, 2) else ALIVE, from_sync=lambda p: p["id"] != 2)
        assert r["missing"] == 0
    assert s.writes == 0


def test_report_writes_nothing():
    s = Store()
    scan(s, s.all_but(1), T0, apply=False)
    assert s.writes == 0
