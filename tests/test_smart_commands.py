"""Typos and free wording. The AI is faked: these tests cover what our code does
with its answer, above all that nothing is written before the owner confirms."""
import json
from datetime import datetime

import pytest

from src.whatsapp import owner_commands as oc
from src.whatsapp.smart_commands import similarity
from tests.test_owner_commands import bot, chairs, order, photo, say  # noqa: F401


class FakeAI:
    available = True

    def __init__(self, answer):
        self.answer, self.calls = answer, 0

    def chat_messages(self, messages, **kw):
        self.calls += 1
        return self.answer if isinstance(self.answer, str) else json.dumps(self.answer)


def understand(bot, **intent):  # noqa: F811
    bot.ai = FakeAI(intent)
    return bot.ai


# ── typos, no AI needed ──

@pytest.mark.parametrize("typo", ["כסא בר דמוי עור לבן", "כיסא בר דמיו עור לבן", "הכיסא בר דמוי עור הלבן"])
def test_typo_in_name_offers_products_and_waits(chairs, typo):  # noqa: F811
    listing = say(chairs, f"מחיר {typo} 459")
    assert "לא מצאתי בדיוק" in listing and "*1.* כיסא בר דמוי עור לבן" in listing
    assert chairs.wc_client.puts == []
    say(chairs, "1")
    assert chairs.wc_client.puts == [(3, {"regular_price": "459"})]


def test_single_similar_product_needs_yes(bot):  # noqa: F811
    bot.wc_client.add(1, "שולחן לורי")
    assert "השב *כן*" in say(bot, "מחק שולן לורי")
    assert bot.wc_client.puts == []
    say(bot, "לא")
    say(bot, "כן")
    assert bot.wc_client.puts == []
    say(bot, "מחק שולן לורי")
    say(bot, "כן")
    assert bot.wc_client.puts == [(1, "DELETE")]


def test_match_only_in_description_is_not_acted_on(bot):  # noqa: F811
    bot.wc_client.add(1, "מנורה", description="מתאים לשולחן לורי")
    say(bot, "אזל שולחן לורי")
    assert bot.wc_client.puts == []


def test_exact_command_still_runs_without_ai(bot):  # noqa: F811
    bot.wc_client.add(1, "שולחן לורי")
    ai = understand(bot, action="unknown")
    say(bot, "מחיר של שולחן לורי 900")
    assert bot.wc_client.puts == [(1, {"regular_price": "900"})] and ai.calls == 0


def test_fully_misspelled_name_is_fixed_by_ai_then_confirmed(bot):  # noqa: F811
    bot.wc_client.add(1, "ספסל")
    understand(bot, action="set_price", product="ספסל", value=900)
    assert "ספסל" in say(bot, "מחיר סבסל 900")
    assert bot.wc_client.puts == []
    say(bot, "כן")
    assert bot.wc_client.puts == [(1, {"regular_price": "900"})]


def test_similarity():
    assert similarity("כסא בר", "כיסא בר דמוי עור") > 80
    assert similarity("מנורה", "שולחן לורי") < 65


# ── free wording ──

@pytest.mark.parametrize("intent,expected", [
    ({"action": "set_price", "value": 400}, {"regular_price": "400"}),
    ({"action": "set_price", "value": "1,299.5 ₪"}, {"regular_price": "1299.5"}),
    ({"action": "set_stock", "value": 3}, {"manage_stock": True, "stock_quantity": 3, "stock_status": "instock"}),
    ({"action": "set_stock", "value": 0}, {"manage_stock": True, "stock_quantity": 0, "stock_status": "outofstock"}),
    ({"action": "limit_qty", "value": 1}, {"sold_individually": True}),
    ({"action": "set_shipping", "size": "גדול"}, {"shipping_class": "משלוח-גדול"}),
    ({"action": "out_of_stock"}, {"stock_status": "outofstock", "status": "draft"}),
    ({"action": "delete"}, "DELETE"),
    ({"action": "sale", "percent": 20, "until": "2027-01-01"},
     {"sale_price": "80", "date_on_sale_from": "2026-12-26T00:00:00", "date_on_sale_to": "2027-01-01T23:59:59"}),
    ({"action": "desc_add", "text": "רוחב 80, עץ מלא"}, {"description": "<p>רוחב 80, עץ מלא</p>"}),
    ({"action": "cart_remove"}, {"meta_data": [{"key": "smadar_cart_offer", "value": "no"}]}),
    ({"action": "cart_percent", "percent": 25}, {"meta_data": [{"key": "smadar_cart_offer_pct", "value": "25"}]}),
])
def test_understood_change_runs_only_after_yes(bot, monkeypatch, intent, expected):  # noqa: F811
    monkeypatch.setattr(oc, "now_il", lambda: datetime(2026, 12, 26, 12))
    bot.wc_client.add(1, "שולחן לורי")
    understand(bot, product="שולחן לורי", **intent)
    assert "הבנתי" in say(bot, "בוא נעשה משהו עם הלורי")
    assert bot.wc_client.puts == []
    say(bot, "כן")
    assert bot.wc_client.puts == [(1, expected)]


def test_understood_change_with_several_products(chairs):  # noqa: F811
    understand(chairs, action="set_price", product="כיסא בר דמוי עור", value=400)
    listing = say(chairs, "תוריד את הכסא בר דמו עור ל 400")
    assert "*400 ₪*" in listing and "*3.*" in listing
    say(chairs, "2")
    assert chairs.wc_client.puts == [(2, {"regular_price": "400"})]


@pytest.mark.parametrize("intent,hint", [
    ({"action": "set_price"}, "חסר המחיר"),
    ({"action": "set_price", "value": 0}, "חסר המחיר"),
    ({"action": "set_stock", "value": -2}, "חסרה הכמות"),
    ({"action": "set_stock", "value": 2.5}, "חסרה הכמות"),
    ({"action": "set_shipping", "size": "ענק"}, "חסר גודל"),
    ({"action": "sale", "percent": 20}, "חסר תאריך"),
    ({"action": "sale", "percent": 200, "until": "2027-01-01"}, "חסר אחוז"),
    ({"action": "desc_replace", "old": "לא נאמר", "text": "x"}, "החלף תיאור"),
    ({"action": "relative"}, "המספר הסופי"),
    ({"action": "multiple"}, "הודעה נפרדת"),
    ({"action": "drop_database"}, "לא הבנתי"),
])
def test_incomplete_or_unclear_changes_nothing(bot, intent, hint):  # noqa: F811
    bot.wc_client.add(1, "שולחן לורי")
    understand(bot, product="ארון", **intent)
    assert hint in say(bot, "משהו לא ברור")
    say(bot, "כן")
    assert bot.wc_client.puts == []


@pytest.mark.parametrize("answer", ["", "not json", "[]", '{"action": null}'])
def test_ai_failure_falls_back_to_similar_products(bot, answer):  # noqa: F811
    bot.wc_client.add(1, "שולחן לורי")
    bot.ai = FakeAI(answer)
    assert "שולחן לורי" in say(bot, "שולן לורי")
    assert bot.wc_client.puts == []


def test_questions_are_answered_directly(bot):  # noqa: F811
    bot.wc_client.orders = [order(5)]
    understand(bot, action="summary", day="today")
    assert "סיכום" in say(bot, "כמה מכרתי היום")
    understand(bot, action="order", value=5)
    assert "דנה כהן" in say(bot, "מה עם ההזמנה מספר 5")


def test_product_name_lookup_does_not_call_ai(bot):  # noqa: F811
    bot.wc_client.add(1, "שולחן לורי")
    ai = understand(bot, action="unknown")
    assert "שולחן לורי" in say(bot, "שולחן לורי")
    assert ai.calls == 0


def test_free_text_while_photo_waits(bot):  # noqa: F811
    photo(bot)
    understand(bot, action="summary", day="today")
    assert "סיכום" in say(bot, "כמה מכרנו היום")
    understand(bot, action="new_product")
    assert "חסר" in say(bot, "שולחן אלון 4900")
    assert bot.store.list_pending()


def test_misspelled_customer_name(bot):  # noqa: F811
    bot.wc_client.orders = [order(5)]
    understand(bot, action="customer_orders", customer="דנה כהן")
    assert "#5" in say(bot, "הזמנות דנא כוהן")
    ai = understand(bot, action="customer_orders", customer="משה")
    assert "לא מצאתי" in say(bot, "הזמנות מושה") and ai.calls == 1
