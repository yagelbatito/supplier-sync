"""Custom-production tracking: conversations against an in-memory table."""
import re
from datetime import date

import pytest

from src.core.exceptions import WooCommerceError
from src.whatsapp import production as pr
from tests.test_owner_commands import OWNER, bot, photo, say  # noqa: F401

NOTE = "הזמנה מספר 7733\nנועה\n3 כיסאות בר\nבד dream3\nרגל זהב\nגובה מושב 65 ס״מ מתאים לאי 90 ס״מ\nגובה גב עד הסוף 91 ס״מ"
TABLE = "הזמנה מספר 7733\nנועה\n1 שולחן סלון\nעץ אלון\nאצל עמיד\nיגל"


class Table:
    def __init__(self):
        self.rows, self.people, self.error = [], [], None

    def find(self, status="", order_no="", q="", **_):
        if self.error:
            raise WooCommerceError(self.error)
        live = {r["grp"] for r in self.rows if r["status"] in ("work", "here")}
        ok = (lambda r: r["grp"] in live and r["status"] != "cancelled") if status == "open" \
            else (lambda r: not status or r["status"] in status.split(","))
        return [dict(r) for r in reversed(self.rows) if ok(r) and order_no in ("", r["order_no"])
                and all(w in " ".join((r["order_no"], r["customer"], r["product"], r["maker"])) for w in q.split())]

    def add(self, item):
        for r in self.rows:
            if r["uid"] == item["uid"]:
                return dict(r)
        empty = dict.fromkeys("customer phone city qty kind maker material material_qty leg notes due sent_at arrived_at "
                              "delivered_at changed_at ordered_by photo_url fabric_photo_url".split(), "")
        self.rows.append({**empty, "id": len(self.rows) + 1, "status": "work", "created_at": "2026-12-27 10:00:00",
                          "order_date": "2026-12-27", **item})
        return dict(self.rows[-1])

    def update(self, item_id, **data):
        self.rows[item_id - 1].update(data)
        return dict(self.rows[item_id - 1])

    def customers(self, order_no):
        return self.people


@pytest.fixture
def shop(bot):  # noqa: F811
    bot.production = Table()
    bot.wc_client.upload_media = lambda data, name, mime: 55
    return bot


_n = iter(range(10 ** 6))


def tell(shop, text):
    shop.handle_incoming_text(f"m{next(_n)}", OWNER, text)
    return shop.wa.last


def both(shop):
    for text in (NOTE, "1", "2", TABLE):
        tell(shop, text)


def test_note_is_read():
    got = pr.parse_note(NOTE)
    assert got == {"order_no": "7733", "customer": "נועה", "qty": "3", "product": "כיסאות בר", "material": "dream3",
                   "kind": "ריפוד", "leg": "זהב", "notes": "גובה מושב 65 ס״מ מתאים לאי 90 ס״מ\nגובה גב עד הסוף 91 ס״מ"}
    table = pr.parse_note(TABLE)
    assert (table["maker"], table["kind"], table["material"], table["ordered_by"]) == ("עמיד", "נגרות", "עץ אלון", "יגל")


def test_note_dates_and_seller(monkeypatch):
    from datetime import datetime
    monkeypatch.setattr("src.whatsapp.owner_commands.now_il", lambda: datetime(2027, 1, 5))
    got = pr.parse_note("הזמנה 7733\nנועה\nספסל\nתאריך 20/12\nעד 1.2\nביצעה: סמדר")
    assert (got["order_date"], got["due"], got["ordered_by"]) == ("2026-12-20", "2027-02-01", "סמדר")
    assert "notes" not in got


def test_customer_named_like_a_seller():
    assert pr.parse_note("הזמנה 7733\nסמדר\nספסל")["customer"] == "סמדר"


def test_new_item_conversation(shop):
    shop.production.people = [{"customer": "נועה לוי", "city": "חיפה", "phone": "0521117733"}]
    assert "אצל מי" in tell(shop, NOTE)
    assert "מי ביצע" in tell(shop, "1")
    assert "יגל" in tell(shop, "2")
    assert "תמונת המוצר נשמרה" in photo(shop, "", "a")
    assert "תמונת הבד נשמרה" in photo(shop, "", "b")
    row = shop.production.rows[0]
    assert (row["maker"], row["kind"], row["ordered_by"], row["city"], row["customer"]) == ("גלל", "ריפוד", "יגל", "חיפה", "נועה")
    assert row["photo_id"] == row["fabric_photo_id"] == 55


def test_same_message_twice_is_saved_once(shop):
    for _ in range(2):
        shop.handle_incoming_text("same", OWNER, NOTE)
    assert len(shop.production.rows) == 1


def test_same_number_other_customer_is_another_order(shop):
    both(shop)
    tell(shop, NOTE.replace("נועה", "דן"))
    groups = [r["grp"] for r in shop.production.rows]
    assert groups[0] == groups[1] != groups[2]


def test_arrival_and_delivery(shop):
    both(shop)
    assert "מה הגיע?" in tell(shop, "הגיע 7733")
    assert "1" in shop.wa.last
    reply = tell(shop, "2")
    assert "במחסן: 3 כיסאות בר" in reply and "עוד חסר בהזמנה: שולחן סלון (עמיד)" in reply
    assert "חסר: שולחן סלון (עמיד)" in tell(shop, "מחסן")
    assert "כל הפריטים בהזמנה הגיעו" in tell(shop, "הגיע 7733")
    tell(shop, "סופק 7733")
    tell(shop, "הכל")
    assert {r["status"] for r in shop.production.rows} == {"done"}
    assert "סופק" in tell(shop, "ייצור 7733")
    tell(shop, "לא סופק 7733 שולחן")
    assert [r["status"] for r in shop.production.rows] == ["done", "here"]


def test_delivery_of_item_that_never_arrived_needs_a_yes(shop):
    tell(shop, TABLE)
    assert "עוד לא הגיע" in tell(shop, "סופק 7733")
    assert shop.production.rows[0]["status"] == "work"
    tell(shop, "כן")
    assert shop.production.rows[0]["status"] == "done"


def test_cancel_asks_first(shop):
    tell(shop, TABLE)
    tell(shop, "בטל ייצור 7733")
    assert "לא שיניתי" in tell(shop, "ביטול")
    assert shop.production.rows[0]["status"] == "work"


def test_lists_by_maker(shop):
    both(shop)
    text = tell(shop, "בעבודה")
    assert "*גלל* (1)" in text and "*עמיד* (1)" in text
    assert "כיסאות" not in tell(shop, "בעבודה עמיד")


def test_long_list_is_sent_whole(shop):
    for n in range(120):
        shop.production.add({"uid": str(n), "grp": str(n), "order_no": str(1000 + n), "product": "ספה תלת מושבית גדולה", "maker": "גלל"})
    before = len(shop.wa.sent)
    tell(shop, "בעבודה")
    parts = [t for _, t in shop.wa.sent[before:]]
    assert len(parts) > 1 and all(len(p) < 4000 for p in parts)
    assert len(set(re.findall(r"· (\d{4})", "\n".join(parts)))) == 120


def test_late_item():
    item = {"status": "work", "maker": "גלל", "qty": "1", "product": "ספה", "order_no": "7733", "due": "2026-12-20"}
    assert "באיחור מ-20/12" in pr.work_text([item], date(2026, 12, 27))


def test_photo_by_caption(shop):
    both(shop)
    tell(shop, "סיום")
    assert "כמה פריטים" in photo(shop, "ייצור 7733")
    photo(shop, "ייצור 7733 שולחן")
    photo(shop, "ייצור 7733 כיסאות בד")
    assert shop.production.rows[1]["photo_id"] == 55 and shop.production.rows[0]["fabric_photo_id"] == 55
    shop.wc_client.upload_media = lambda *a: None
    assert "לא נשמרה" in photo(shop, "ייצור 7733 שולחן")


def test_ordinary_product_photo_is_untouched(shop):
    both(shop)
    assert "קיבלתי את התמונה" in photo(shop, "") or shop.production.rows[1].get("photo_id") == 55
    tell(shop, "סיום")
    assert "קיבלתי את התמונה" in photo(shop, "", "z")


def test_product_commands_still_work_during_a_question(shop):
    shop.wc_client.add(1, "שולחן לורי")
    tell(shop, NOTE)
    tell(shop, "מחיר שולחן לורי 900")
    assert any(p for p in shop.wc_client.puts) and shop.production.rows[0]["maker"] == ""


def test_blocked_or_missing_plugin(shop):
    shop.production.error = "GET production -> 403: x"
    assert "חסם" in tell(shop, "בעבודה")
    shop.production.error = 'GET production -> 404: {"code":"rest_no_route"}'
    assert "לא מותקן" in tell(shop, "מחסן")


def test_only_owners(shop, monkeypatch):
    tell(shop, TABLE)
    assert "מנהלים" in say(shop, "בעבודה", sender="972599999999")


def test_order_number_falls_back_to_production(shop):
    tell(shop, TABLE)
    tell(shop, "סיום")
    assert "שולחן סלון" in tell(shop, "הזמנה 7733")


def test_morning_message(shop, monkeypatch):
    assert shop.send_production_morning() and not shop.wa.sent
    both(shop)
    assert shop.send_production_morning() and "*גלל* (1)" in shop.wa.last
    monkeypatch.setenv("PRODUCTION_TEMPLATE", "prod")
    shop.send_production_morning()
    assert shop.wa.templates[-1][2] == ["עמיד 1, גלל 1", "0", "0"]


@pytest.mark.parametrize("text", ["הזמנות גלל", "סיכום גלל", "סיכום הזמנות גלל", "סיכום של הזמנות גלל", "הזמנות של גלל",
                                  "כל ההזמנות של גלל"])
def test_summary_of_one_maker(shop, text):
    both(shop)
    tell(shop, "הגיע 7733 כיסאות")
    reply = tell(shop, text)
    assert "הגיע: 3 כיסאות בר" in reply and "חסר: שולחן סלון (עמיד)" in reply and "*עמיד*" not in reply


@pytest.mark.parametrize("text", ["הזמנות פתוחות", "כל ההזמנות הפתוחות", "סיכום הזמנות פתוחות", "סיכום ייצור"])
def test_all_open_orders(shop, text):
    both(shop)
    tell(shop, "הגיע 7733 כיסאות")
    reply = tell(shop, text)
    assert "*עמיד* (1)" in reply and "הגיע: 3 כיסאות בר" in reply


@pytest.mark.parametrize("text", ["מחסן", "הגיע ולא סופק", "הגיע ועדיין לא סופק", "מה הגיע ועוד לא סופק",
                                  "כל ההזמנות שהגיעו ועדיין לא סופקו ללקוח", "הזמנות שלא סופקו", "הזמנות שהגיעו"])
def test_arrived_and_not_delivered(shop, text):
    both(shop)
    tell(shop, "הגיע 7733 כיסאות")
    reply = tell(shop, text)
    assert reply.startswith("📦") and "כיסאות" in reply


def test_customer_and_store_orders_are_still_found(shop):
    both(shop)
    tell(shop, "סיום")
    shop.wc_client.orders = [{"id": 5, "status": "processing", "total": "10", "date_created": "2026-12-01T10:00:00",
                              "billing": {"first_name": "אסי", "last_name": "כהן", "phone": "0521112222"}}]
    assert "#5" in tell(shop, "הזמנות לקוח אסי") and "#5" in tell(shop, "הזמנות אסי כהן")
    assert "הזמנות אסי" in tell(shop, "הזמנות אסי") and "#5" not in shop.wa.last
    assert "#5" in tell(shop, "הזמנות")


def test_summary_of_a_maker_added_later(shop):
    tell(shop, NOTE)
    tell(shop, "רוני")
    tell(shop, "2")
    tell(shop, "סיום")
    assert "*רוני* (1)" in tell(shop, "הזמנות רוני")


def test_cost_and_maker_only_notes_stay_out_of_the_customer_notes(shop):
    got = pr.parse_note(NOTE + "\nעלות: 1,350 ₪\nליצרן: דחוף\nהערה ליצרן: לחזק את הרגל")
    assert got["cost"] == "1350" and got["maker_notes"] == "דחוף\nלחזק את הרגל"
    assert got["notes"] == pr.parse_note(NOTE)["notes"]
    reply = pr.card_text({**got, "status": "work"})
    assert "עלות ליחידה: 1350 ₪" in reply and "ליצרן בלבד: דחוף" in reply


def test_several_material_photos(shop):
    both(shop)
    tell(shop, "סיום")
    sent = []
    keep = shop.production.update
    shop.production.update = lambda item_id, **data: sent.append((item_id, data)) or keep(item_id, **data)
    assert "תמונת הרגל נשמרה" in photo(shop, "ייצור 7733 שולחן רגל")
    assert "תמונת הפלטה נשמרה" in photo(shop, "ייצור 7733 שולחן פלטה")
    assert sent == [(2, {"fabric_photo_id": 55, "swatch_label": "רגל"}), (2, {"fabric_photo_id": 55, "swatch_label": "פלטה"})]


def test_details_send_every_photo(shop):
    tell(shop, TABLE)
    tell(shop, "סיום")
    shop.production.rows[0].update(photo_url="http://x/p", swatches=[{"url": "http://x/a", "label": "פלטה"}, {"url": "http://x/b", "label": "רגל"}])
    sent = []
    shop.wa.send_image = lambda to, url, caption="": sent.append((url, caption))
    tell(shop, "ייצור 7733")
    assert sent == [("http://x/p", "שולחן סלון"), ("http://x/a", "פלטה: שולחן סלון"), ("http://x/b", "רגל: שולחן סלון")]
