"""Conversations with the owner bot, against an in-memory store."""
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from src.core.exceptions import WooCommerceError
from src.whatsapp import orchestrator as orch_mod
from src.whatsapp import owner_commands as oc
from src.whatsapp.pending_store import PendingStore

OWNER = "972500000001"


class FakeWA:
    def __init__(self):
        self.sent, self.templates = [], []

    def send_text(self, to, body, reply_to_msg_id=None):
        self.sent.append((to, body))
        return "id"

    def send_image(self, to, url, caption=""):
        return self.send_text(to, caption)

    def send_template(self, to, name, lang, params):
        self.templates.append((to, name, params))
        return "id"

    def download_media(self, media_id):
        return b"img", "image/jpeg"

    @property
    def last(self):
        return self.sent[-1][1]


class FakeWC:
    dry_run = False

    def __init__(self):
        self.products, self.orders, self.puts = {}, [], []
        self.searches, self.locks = [], {}
        self.media_id = 900
        self.order_query = None

    def add(self, pid, name, **kw):
        self.products[pid] = {
            "id": pid, "name": name, "sku": f"SKU{pid}", "type": "simple", "status": "publish",
            "regular_price": "100", "price": "100", "sale_price": "", "stock_status": "instock",
            "manage_stock": False, "stock_quantity": None, "images": [{"id": pid * 10}], **kw}

    def get(self, endpoint, params=None):
        params = params or {}
        kind, _, key = endpoint.partition("/")
        if key:
            items = self.products.values() if kind == "products" else self.orders
            for item in items:
                if item["id"] == int(key):
                    return dict(item)
            raise WooCommerceError(f"GET {endpoint} -> 404: x")
        if kind == "orders":
            text = params.get("search", "")
            return [o for o in self.orders if text in " ".join(
                str(v) for v in o["billing"].values())][:params["per_page"]]
        found = list(self.products.values())
        if "sku" in params:
            found = [p for p in found if p["sku"] == params["sku"]]
        if "search" in params:
            self.searches.append(params["search"])
            found = [p for p in found if all(
                w in p["name"] + p.get("description", "") for w in params["search"].split())]
        if params.get("status") not in (None, "any"):
            found = [p for p in found if p["status"] == params["status"]]
        return [dict(p) for p in found[:params.get("per_page", 10)]]

    def get_all(self, endpoint, **params):
        if endpoint == "orders":
            self.order_query = params
            return self.orders
        return [p for p in self.products.values() if p["status"] == "publish" and p["stock_status"] == "instock"]

    def put(self, endpoint, data):
        pid = int(endpoint.split("/")[1])
        meta = [m for m in data.get("meta_data", []) if m["key"].endswith("_lock")]
        self.locks.setdefault(pid, {}).update({m["key"]: m["value"] for m in meta})
        shown = {k: v for k, v in data.items() if k != "meta_data"}
        other = [m for m in data.get("meta_data", []) if m not in meta]
        if other:
            shown["meta_data"] = other
        if shown:
            self.puts.append((pid, shown))
        stored = {m["key"]: m for m in self.products[pid].get("meta_data", []) + data.get("meta_data", [])}
        self.products[pid].update({**data, "meta_data": list(stored.values())})
        return dict(self.products[pid])

    def delete(self, endpoint, params=None):
        self.puts.append((int(endpoint.split("/")[1]), "DELETE"))

    def upload_media(self, content, filename, mime):
        return self.media_id


@pytest.fixture
def bot(tmp_path, monkeypatch):
    monkeypatch.setenv("WHATSAPP_OWNER_NUMBERS", OWNER)
    monkeypatch.setattr(orch_mod, "IMAGE_DIR", str(tmp_path / "img"))
    ocr = SimpleNamespace(extract=lambda *a, **k: SimpleNamespace(is_usable=lambda: False, raw_json={}))
    o = orch_mod.WhatsAppOrchestrator(
        FakeWA(), ocr, PendingStore(str(tmp_path / "p.json")), FakeWC(),
        None, None, None, None, None, {})
    monkeypatch.setattr(o, "_purge_site", lambda: True)
    return o


def say(bot, text, sender=OWNER, reply_to=None):
    bot.handle_incoming_text("m", sender, text, reply_to)
    return bot.wa.last


def photo(bot, caption="", mid="img1"):
    bot.handle_incoming_image(mid, OWNER, "media", caption)
    return bot.wa.last


@pytest.fixture
def chairs(bot):
    bot.wc_client.add(1, "כיסא בר דמוי עור שחור")
    bot.wc_client.add(2, "כיסא בר דמוי עור")
    bot.wc_client.add(3, "כיסא בר דמוי עור לבן", status="draft")
    return bot


# ── numbered choice ──

def test_price_update_asks_which_then_updates_only_the_pick(chairs):
    listing = say(chairs, "מחיר כיסא בר דמוי עור 459")
    assert "*1.* כיסא בר דמוי עור\n" in listing      # exact name first, still asks
    assert "*3.*" in listing and "לאיזה מוצר התכוונת" in listing
    assert chairs.wc_client.puts == []
    say(chairs, "2")
    assert chairs.wc_client.puts == [(1, {"regular_price": "459"})]
    assert "459" in chairs.wa.last


@pytest.mark.parametrize("command,expected", [
    ("משלוח כיסא בר דמוי עור גדול", {"shipping_class": "משלוח-גדול"}),
    ("מלאי כיסא בר דמוי עור 5", {"manage_stock": True, "stock_quantity": 5, "stock_status": "instock"}),
    ("הגבל כיסא בר דמוי עור 1", {"sold_individually": True}),
    ("מחק כיסא בר דמוי עור", "DELETE"),
    ("אזל כיסא בר דמוי עור", {"stock_status": "outofstock", "status": "draft"}),
])
def test_choice_works_for_every_command(chairs, command, expected):
    say(chairs, command)
    say(chairs, "1")
    assert chairs.wc_client.puts == [(2, expected)]


def test_out_of_range_keeps_list_open_and_cancel_closes_it(chairs):
    say(chairs, "מחיר כיסא בר 50")
    assert "בין 1 ל-3" in say(chairs, "7")
    assert "בוטל" in say(chairs, "ביטול")
    assert "אין רשימה פתוחה" in say(chairs, "1")
    assert chairs.wc_client.puts == []


@pytest.mark.parametrize("reply,expected", [
    ("2", [2]), ("2.", [2]), ("מספר 2", [2]), ("1 + 2", [1, 2]), ("1+2", [1, 2]), ("1,2", [1, 2]),
    ("1 2", [1, 2]), ("1 ו 2", [1, 2]), ("1 ו-3", [1, 3]), ("1 ו2", [1, 2]), ("גם 1 וגם 2", [1, 2]),
    ("גם את 1 וגם את 2", [1, 2]), ("את 1 ואת 3", [1, 3]), ("1-3", [1, 2, 3]), ("1, 2 ו-3", [1, 2, 3]),
    ("2 2", [2]), ("הכל", [1, 2, 3]), ("כולם", [1, 2, 3]),
    ("כן", None), ("מחיר שולחן 50", None), ("1 שולחן", None), ("459", None), ("+", None), ("", None),
])
def test_parse_picks(reply, expected):
    assert oc.parse_picks(reply, 3) == expected


def test_several_products_at_once(chairs):
    say(chairs, "מחיר כיסא בר דמוי עור 990")
    say(chairs, "1 + 2")
    assert chairs.wc_client.puts == [(2, {"regular_price": "990"}), (1, {"regular_price": "990"})]
    assert len([b for _, b in chairs.wa.sent if "990 ₪ ✅" in b]) == 2


def test_one_bad_number_changes_nothing(chairs):
    say(chairs, "מחיר כיסא בר דמוי עור 990")
    assert "לא שיניתי" in say(chairs, "1 + 9")
    assert chairs.wc_client.puts == []


def test_one_missing_product_does_not_stop_the_rest(chairs):
    say(chairs, "מחיר כיסא בר דמוי עור 990")
    del chairs.wc_client.products[2]
    say(chairs, "הכל")
    assert [pid for pid, _ in chairs.wc_client.puts] == [1, 3]


def test_other_message_closes_list_and_pick_is_used_once(chairs):
    say(chairs, "מחיר כיסא בר 50")
    say(chairs, "תפריט")
    say(chairs, "1")
    assert chairs.wc_client.puts == []
    say(chairs, "מחיר כיסא בר 50")
    say(chairs, "1")
    say(chairs, "1")
    assert len(chairs.wc_client.puts) == 1


def test_list_expires(chairs, monkeypatch):
    say(chairs, "מחיר כיסא בר 50")
    chairs._choices[OWNER]["at"] -= oc.CHOICE_TTL_SEC + 1
    say(chairs, "1")
    assert chairs.wc_client.puts == []


def test_lists_are_per_sender(chairs):
    say(chairs, "מחיר כיסא בר 50")
    say(chairs, "1", sender="972500000002")
    assert chairs.wc_client.puts == []


def test_long_list_is_capped(bot):
    for i in range(1, 15):
        bot.wc_client.add(i, f"שולחן {i}")
    listing = say(bot, "מחיר שולחן 50")
    assert "*10.*" in listing and "*11.*" not in listing and "10 הראשונים" in listing


# ── waiting photo vs commands ──

def test_commands_work_while_a_photo_waits(chairs):
    photo(chairs)
    say(chairs, "מלאי כיסא בר דמוי עור 5")
    say(chairs, "1")
    assert chairs.wc_client.puts[0][0] == 2
    assert chairs.store.list_pending()


@pytest.mark.parametrize("text", ["מחיר:4900", "מחיר : 4900", "מחיר 4900", "מלאי 5 מחיר 100",
                                  "שם:שולחן מחיר:100 קטגוריה:שולחנות", "מחיר כיסא מלאי 5"])
def test_photo_details_are_not_mistaken_for_commands(text):
    assert not oc.OwnerCommandsMixin._is_owner_command(text)


def test_new_photo_closes_list(chairs):
    say(chairs, "מחיר כיסא בר 50")
    photo(chairs)
    say(chairs, "1")
    assert chairs.wc_client.puts == []


# ── image for an existing product ──

def test_add_image_keeps_existing_images(bot):
    bot.wc_client.add(1, "שולחן לורי")
    assert "נוספה" in photo(bot, "תמונה שולחן לורי")
    assert bot.wc_client.puts == [(1, {"images": [{"id": 10}, {"id": 900}]})]


def test_add_image_with_choice_and_after_photo(chairs):
    photo(chairs)
    say(chairs, "תמונה כיסא בר דמוי עור")
    out = say(chairs, "3")
    assert chairs.wc_client.puts == [(3, {"images": [{"id": 30}, {"id": 900}]})]
    assert "פרסם SKU3" in out
    assert not chairs.store.list_pending()


def test_blocked_upload_changes_nothing(bot):
    bot.wc_client.add(1, "שולחן לורי")
    bot.wc_client.media_id = None
    assert "לא עלתה" in photo(bot, "תמונה שולחן לורי")
    assert bot.wc_client.puts == []


# ── drafts ──

def test_drafts_list_then_publish(chairs):
    assert "כיסא בר דמוי עור לבן" in say(chairs, "טיוטות")
    assert "פורסם" in say(chairs, "1")
    assert chairs.wc_client.puts == [(3, {"status": "publish"})]


def test_publish_guards(bot):
    bot.wc_client.add(1, "ספה", status="draft", images=[])
    bot.wc_client.add(2, "מראה", status="draft", price="", regular_price="")
    assert "אין תמונה" in say(bot, "פרסם ספה")
    assert "אין מחיר" in say(bot, "פרסם מראה")
    assert bot.wc_client.puts == []
    assert "פורסם" in say(bot, "פרסם בלי תמונה ספה")


def test_restocking_a_draft_says_it_is_hidden(bot):
    bot.wc_client.add(1, "ספה", status="draft")
    assert "פרסם SKU1" in say(bot, "מלאי ספה 4")


# ── sale ──

@pytest.mark.parametrize("raw,expected", [
    ("1.1", date(2027, 1, 1)), ("31/12", date(2026, 12, 31)), ("26.12", date(2026, 12, 26)),
    ("1.1.27", date(2027, 1, 1)), ("1.1.2026", None), ("31.2", None)])
def test_parse_until(raw, expected):
    assert oc.parse_until(raw, date(2026, 12, 26)) == expected


def test_sale_and_cancel(bot, monkeypatch):
    monkeypatch.setattr(oc, "now_il", lambda: datetime(2026, 12, 26, 12))
    bot.wc_client.add(1, "שולחן לורי", regular_price="399")
    out = say(bot, "מבצע שולחן לורי 20% עד 1.1")
    assert bot.wc_client.puts == [(1, {"sale_price": "319", "date_on_sale_from": "2026-12-26T00:00:00",
                                       "date_on_sale_to": "2027-01-01T23:59:59"})]
    assert "319" in out
    say(bot, "בטל מבצע שולחן לורי")
    assert bot.wc_client.puts[-1] == (1, {"sale_price": ""})


def test_sale_refuses_variable_and_bad_syntax(bot):
    bot.wc_client.add(1, "ספה", type="variable")
    assert "וריאציות" in say(bot, "מבצע ספה 20% עד 1.1")
    assert "שימוש" in say(bot, "מבצע ספה 20%")
    assert bot.wc_client.puts == []


# ── orders + summary ──

def order(oid, status="processing", total="100.00", **kw):
    return {"id": oid, "number": str(oid), "status": status, "total": total,
            "date_created": "2026-12-26T10:00:00",
            "billing": {"first_name": "דנה", "last_name": "כהן", "phone": "050", "city": "חיפה"},
            "line_items": [{"name": "ספה", "quantity": 2, "total": "100"}], **kw}


def test_orders_today(bot, monkeypatch):
    monkeypatch.setattr(oc, "now_il", lambda: datetime(2026, 12, 26, 12))
    bot.wc_client.orders = [order(5), order(6, "cancelled"), order(7, "checkout-draft")]
    out = say(bot, "הזמנות היום")
    assert "(2)" in out and "#7" not in out and "*100 ₪*" in out
    assert bot.wc_client.order_query == {"after": "2026-12-25T23:59:59", "before": "2026-12-27T00:00:00"}


def test_order_details_and_missing(bot):
    bot.wc_client.orders = [order(5)]
    assert "דנה כהן" in say(bot, "הזמנה 5") and "ספה × 2" in bot.wa.last
    assert "לא נמצאה" in say(bot, "הזמנה 99")


def test_order_data_needs_a_configured_owner(bot, monkeypatch):
    monkeypatch.delenv("WHATSAPP_OWNER_NUMBERS")
    monkeypatch.delenv("WHATSAPP_ALLOWED_NUMBERS", raising=False)
    bot.wc_client.orders = [order(5)]
    for text in ("הזמנה 5", "הזמנות", "סיכום"):
        assert "מנהלים" in say(bot, text)


def test_summary_counts_paid_only_and_low_stock(bot):
    bot.wc_client.orders = [order(5), order(6, "on-hold"), order(7, "cancelled")]
    bot.wc_client.add(1, "מנורה", manage_stock=True, stock_quantity=1)
    bot.wc_client.add(2, "שטיח", manage_stock=True, stock_quantity=9)
    out = say(bot, "סיכום")
    assert "*100 ₪* (1 " in out and "מנורה: נשארו 1" in out and "שטיח" not in out


def test_daily_endpoint(bot, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    oc.register_daily_summary(app, bot)
    client, url = TestClient(app), "/webhooks/smadar-daily-summary"
    monkeypatch.setattr(oc, "now_il", lambda: datetime(2026, 12, 27, 8))    # Sunday
    monkeypatch.delenv("SMADAR_REC_SECRET", raising=False)
    assert client.post(url, headers={"X-Smadar-Secret": "x"}).status_code == 503
    monkeypatch.setenv("SMADAR_REC_SECRET", "s3")
    assert client.post(url).status_code == 401
    assert bot.wa.sent == []
    assert client.post(url, headers={"X-Smadar-Secret": "s3"}).status_code == 200
    assert bot.wa.sent[0][0] == OWNER and "25.12-26.12" in bot.wa.last
    monkeypatch.setenv("DAILY_SUMMARY_TEMPLATE", "daily")
    client.post(url, headers={"X-Smadar-Secret": "s3"})
    assert bot.wa.templates[0][2] == ["25.12-26.12", "0", "0", "0"]


def test_menu_lists_new_commands(bot):
    menu = say(bot, "תפריט")
    assert all(w in menu for w in ("טיוטות", "הזמנות היום", "סיכום", "מבצע זמני", "תמונה למוצר קיים"))
    assert len(menu) < 4096


# ── owner locks ──

def test_commands_lock_and_unlock(bot):
    bot.wc_client.add(1, "ספה")
    locks = bot.wc_client.locks
    assert "🔒" in say(bot, "מחיר ספה 990")
    assert locks[1] == {"smadar_price_lock": "yes"}
    assert "נעול" in say(bot, "ספה")
    say(bot, "אזל ספה")
    assert locks[1]["smadar_hidden_lock"] == "yes"
    say(bot, "פרסם ספה")
    assert locks[1]["smadar_hidden_lock"] == "no"
    say(bot, "מלאי ספה 0")
    assert locks[1]["smadar_hidden_lock"] == "yes"
    say(bot, "מלאי ספה 4")
    assert locks[1] == {"smadar_price_lock": "yes", "smadar_hidden_lock": "no"}
    say(bot, "מחק ספה")
    assert locks[1]["smadar_hidden_lock"] == "yes"


def test_release_restores_supplier_price(bot):
    bot.wc_client.add(1, "ספה", meta_data=[{"key": "calculated_store_price", "value": "839"}])
    assert "לא נעול" in say(bot, "שחרר ספה")
    say(bot, "מחיר ספה 990")
    assert "839" in say(bot, "שחרר את המחיר של ספה")
    assert bot.wc_client.puts[-1] == (1, {"regular_price": "839"})
    assert bot.wc_client.locks[1] == {"smadar_price_lock": "no", "smadar_hidden_lock": "no"}


# ── orders of one customer ──

def person(first, last, phone, city="חיפה"):
    return {"first_name": first, "last_name": last, "phone": phone, "city": city}


@pytest.fixture
def customers(bot):
    bot.wc_client.orders = [
        order(9, billing=person("דנה", "כהן", "050-1111111")),
        order(8, "cancelled", billing=person("דנה", "כהן", "0501111111")),
        order(7, billing=person("דנה", "לוי", "052-2222222")),
        order(6, billing=person("רון", "אבני", "053-3333333", city="רחוב דנה כהן")),
    ]
    return bot


@pytest.mark.parametrize("text", ["הזמנה דנה כהן", "הזמנות של דנה כהן", "הזמנות כהן דנה", "כל ההזמנות של דנה כהן"])
def test_customer_orders_by_name(customers, text):
    out = say(customers, text)
    assert "#9" in out and "#8" in out and "#7" not in out and "#6" not in out
    assert "שולם: *100 ₪*" in out and "26/12/2026" in out


def test_same_first_name_is_split_by_customer(customers):
    out = say(customers, "הזמנות דנה")
    assert "2 לקוחות" in out and out.count("👤") == 2 and "#6" not in out


@pytest.mark.parametrize("phone", ["052-2222222", "0522222222", "+972522222222"])
def test_customer_orders_by_phone(customers, phone):
    assert "#7" in say(customers, f"הזמנות {phone}") and "#9" not in customers.wa.last


def test_customer_orders_not_found_and_not_for_strangers(customers, monkeypatch):
    assert "לא מצאתי" in say(customers, "הזמנה משה")
    assert "מנהלים" in say(customers, "הזמנה דנה כהן", sender="972500000009")


def test_existing_order_commands_unchanged(customers):
    assert "הזמנה #9" in say(customers, "הזמנה 9")
    assert "האחרונות" in say(customers, "הזמנות")
    assert "הזמנות היום" in say(customers, "הזמנות היום")
