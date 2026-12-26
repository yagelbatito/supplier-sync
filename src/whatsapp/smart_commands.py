"""
Free-text understanding for the owner bot.

Exact commands keep running directly. This module handles everything else:

    • product names with typos / missing words → closest products, numbered
    • free wording ("תוריד את הכיסא בר ל-400") → an AI call that only FILLS IN A
      FORM (action + fields). Our own code checks the fields, finds the product
      and builds the command.

Rule: nothing guessed is ever written to the store without the owner's reply.
An AI-understood change, or a product found by similarity, is always shown first.
"""
import json
import re
from typing import Optional

from thefuzz import fuzz

from src.core.logger import get_logger

logger = get_logger(__name__)

_FILLER = {"של", "את", "על", "עם", "זה", "הזה", "הזאת", "המוצר", "מוצר", "בבקשה", "לי"}
_PREFIXES = "הלבמשכו"
_MIN_SCORE = 65
# Enough for the numbered list; the picked product is re-read in full.
_LIST_FIELDS = "id,name,sku,price,regular_price,status,stock_status,manage_stock,stock_quantity"
_SIZES = {"קטן", "בינוני", "גדול", "חריג"}

_SYSTEM = """אתה מפענח הודעות וואטסאפ של בעל חנות רהיטים ומחזיר JSON בלבד. אינך מבצע דבר ואינך משיב לשאלות.
ההודעה עשויה לכלול שגיאות כתיב, אותיות חסרות וסלנג.

שדות: action, product, customer, value, percent, until, size, text, old, day
action הוא אחד מאלה:
set_price - קביעת מחיר סופי (value)
set_stock - קביעת כמות במלאי (value)
limit_qty - מקסימום יחידות ללקוח בהזמנה אחת (value)
set_shipping - גודל משלוח (size: קטן/בינוני/גדול/חריג)
out_of_stock - המוצר אזל, להוריד מהאתר
delete - מחיקת מוצר
publish - פרסום טיוטה
sale - מבצע זמני (percent, until בתבנית YYYY-MM-DD)
cancel_sale - ביטול מבצע
desc_add - הוספת טקסט לתיאור (text)
desc_replace - החלפת טקסט בתיאור (old, text)
cart_add - הוספה להצעות העגלה (percent לא חובה)
cart_remove - הסרה מהצעות העגלה
cart_percent - שינוי ההנחה בהצעות העגלה (percent)
cart_list - אילו מוצרים בהצעות העגלה
release - להחזיר מוצר למחיר של הספק, לשחרר נעילה
refresh - ניקוי מטמון של מוצר
lookup - שאלה על מוצר: מחיר, מלאי, קישור
sku - שאלה על מק"ט
drafts - רשימת טיוטות
orders - רשימת הזמנות (day: today/yesterday/recent)
customer_orders - הזמנות של לקוח מסוים (customer = שם או טלפון, בלי "של" ובלי אות יחס, אחרי תיקון שגיאות כתיב)
order - פרטי הזמנה אחת (value = מספר ההזמנה)
summary - כמה מכרנו, סיכום (day: today/yesterday)
menu - בקשת עזרה או תפריט
new_product - פרטים של מוצר חדש להעלאה
relative - שינוי יחסי בלי ערך סופי, כמו "תוריד 50 שקל" או "תוסיף 3 למלאי"
multiple - יותר משינוי אחד בהודעה
unknown - כל דבר אחר, או כשלא ברור

כללים:
- product: שם המוצר בלבד, אחרי תיקון שגיאות כתיב, בלי מילות פקודה ובלי אותיות יחס בהתחלה. אל תוסיף מילים שלא נאמרו.
- אל תמציא ערכים. שדה שלא נאמר הוא null.
- text ו-old: בדיוק כפי שנכתבו.
- אם לא ברור מה לשנות, החזר unknown. אל תנחש פעולה שמשנה מוצר.

דוגמאות:
"תוריד את הכסא בר דמו עור ל 400" -> {"action":"set_price","product":"כיסא בר דמוי עור","value":400}
"נשארו רק 3 שולחן לורי" -> {"action":"set_stock","product":"שולחן לורי","value":3}
"מחר שולן לורי 900" -> {"action":"set_price","product":"שולחן לורי","value":900}
"כמה מכרנו אתמול" -> {"action":"summary","day":"yesterday"}"""


def _words(text: str) -> list[str]:
    words = re.findall(r"[^\s,.;:!?()\[\]\-–\"'״׳*`]+", text or "")
    return [w for w in words if w not in _FILLER]


def _contains_all(name: str, words: list[str]) -> bool:
    return bool(words) and all(w in name for w in words)


def similarity(query: str, name: str) -> int:
    """0-100: how well each word of the query is represented in the name."""
    query_words, name_words = _words(query), _words(name)
    if not query_words or not name_words:
        return 0

    def best(word: str) -> int:
        forms = [word] + ([word[1:]] if len(word) > 3 and word[0] in _PREFIXES else [])
        return max(100 if f == n else fuzz.ratio(f, n) for f in forms for n in name_words)

    return round(sum(best(w) for w in query_words) / len(query_words))


def _number(value) -> Optional[float]:
    try:
        number = float(str(value).replace(",", "").replace("₪", "").replace("%", "").strip())
    except ValueError:
        return None
    return number if 0 <= number < 1_000_000 else None


class SmartCommandsMixin:
    ai = None   # OpenAIClient, attached at startup; without it only typo search works

    # ── Finding products ─────────────────────────────────────────

    def _find_products(self, query: str, limit: int) -> tuple[list, bool]:
        """(products, exact). exact=False → only similar; the owner must confirm."""
        words = _words(query)
        found = self._search_products(" ".join(words) or query, limit=limit)
        # The store also searches descriptions, so check the name itself.
        named = [p for p in found if _contains_all(p.get("name", ""), words)]
        if named:
            return named, True
        similar = self._similar_products(query, words, limit)
        seen = {p["id"] for p in similar}
        return (similar + [p for p in found if p["id"] not in seen])[:limit], False

    def _similar_products(self, query: str, words: list[str], limit: int) -> list:
        words = words[:5]
        pool: dict = {}

        def collect(searches: list[str]) -> None:
            for text in dict.fromkeys(searches):
                for p in self._search_products(text, limit=100, fields=_LIST_FIELDS):
                    pool[p["id"]] = p

        if len(words) > 1:      # one bad word → the others still match together
            collect([" ".join(words[:i] + words[i + 1:]) for i in range(len(words))])
        if not pool:
            collect([w for w in words if len(w) > 2])
        if not pool:            # "הכיסא" → "כיסא", "כיסאות" → "כיסא"
            collect([w[1:] for w in words if len(w) > 3 and w[0] in _PREFIXES]
                    + [w[:-2] for w in words if len(w) > 5])
        scored = [(similarity(query, p.get("name", "")), p) for p in pool.values()]
        scored = sorted((s for s in scored if s[0] >= _MIN_SCORE), key=lambda s: -s[0])
        return [p for _, p in scored[:limit]]

    # ── Understanding free text ──────────────────────────────────

    def _interpret(self, text: str) -> Optional[dict]:
        """Ask the AI to fill in the form. None when unavailable or malformed."""
        if self.ai is None or not self.ai.available or len(text) > 1500:
            return None
        from src.whatsapp.owner_commands import now_il
        raw = self.ai.chat_messages(
            [{"role": "system", "content": _SYSTEM},
             {"role": "user", "content": f"היום {now_il():%Y-%m-%d (%A)}.\nההודעה:\n{text}"}],
            max_tokens=400, temperature=0, json_mode=True)
        try:
            intent = json.loads(raw)
        except (TypeError, ValueError):
            return None
        if not isinstance(intent, dict) or not isinstance(intent.get("action"), str):
            return None
        logger.info(f"[WA] understood as: {intent['action']}")
        return intent

    @staticmethod
    def _build_change(intent: dict, source: str) -> Optional[tuple[str, str]]:
        """(command, description) for an action that changes a product.

        The command holds a stand-in word for the product, which is picked
        separately. ("", hint) → a detail is missing; None → not a change."""
        from src.whatsapp.owner_commands import now_il, parse_until
        action = intent["action"]
        value, percent = _number(intent.get("value")), _number(intent.get("percent"))
        whole = int(value) if value is not None and value == int(value) else None
        pct = int(percent) if percent is not None and percent == int(percent) and 1 <= percent <= 90 else None
        text = str(intent.get("text") or "").replace("|", "/").strip()
        old = str(intent.get("old") or "").strip()

        if action == "set_price":
            if not value:
                return "", "חסר המחיר החדש."
            shown = f"{value:g}" if whole is None else str(whole)
            return f"מחיר מוצר {shown}", f"לעדכן מחיר ל-*{shown} ₪*"
        if action == "set_stock":
            if whole is None:
                return "", "חסרה הכמות."
            return f"מלאי מוצר {whole}", f"לעדכן מלאי ל-*{whole}* יחידות"
        if action == "limit_qty":
            if not whole:
                return "", "חסרה הכמות המקסימלית להזמנה."
            return f"הגבל מוצר {whole}", f"להגביל ל-*{whole}* יחידות בהזמנה"
        if action == "set_shipping":
            size = str(intent.get("size") or "").strip()
            if size not in _SIZES:
                return "", "חסר גודל המשלוח: קטן, בינוני, גדול או חריג."
            return f"משלוח מוצר {size}", f"לעדכן למשלוח *{size}*"
        if action == "sale":
            if not pct:
                return "", "חסר אחוז ההנחה (1 עד 90)."
            m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", str(intent.get("until") or ""))
            raw = f"{int(m[3])}.{int(m[2])}.{m[1]}" if m else ""
            if not raw or not parse_until(raw, now_il().date()):
                return "", "חסר תאריך סיום למבצע, למשל: עד 1.1"
            return f"מבצע מוצר {pct}% עד {raw}", f"מבצע *{pct}%* עד *{raw}*"
        if action == "desc_add":
            if not text:
                return "", "חסר הטקסט להוספה לתיאור."
            return f"הוסף תיאור מוצר | {text}", f'להוסיף לתיאור: "{text}"'
        if action == "desc_replace":
            if not text or not old or old not in source or "|" in old:
                return "", "כתוב כך: `החלף תיאור <שם>, <טקסט ישן>, <טקסט חדש>`"
            return f"החלף תיאור מוצר | {old} | {text}", f'להחליף בתיאור: "{old}" ← "{text}"'
        if action == "cart_add":
            tail = f" ב-{pct}%" if pct else ""
            return f"הוסף להצעות העגלה מוצר{tail}", f"להוסיף להצעות העגלה{tail}"
        if action == "cart_percent":
            if not pct:
                return "", "חסר אחוז ההנחה (1 עד 90)."
            return f"שנה הנחה ל-מוצר ל-{pct}", f"לשנות את ההנחה בהצעות העגלה ל-*{pct}%*"
        return {
            "out_of_stock": ("אזל מוצר", "לסמן כ*אזל* ולהוריד מהאתר"),
            "delete": ("מחק מוצר", "*למחוק* (להעביר לפח)"),
            "publish": ("פרסם מוצר", "*לפרסם* באתר"),
            "cancel_sale": ("בטל מבצע מוצר", "לבטל את המבצע"),
            "cart_remove": ("הסר מהצעות העגלה מוצר", "להסיר מהצעות העגלה"),
            "release": ("שחרר מוצר", "לשחרר את הנעילה ולחזור למחיר הספק"),
            "refresh": ("נקה מטמון מוצר", "לרענן את המוצר באתר"),
        }.get(action)

    def _handle_free_text(self, from_number: str, text: str, message_id: str) -> bool:
        """Understand a message that is not an exact command. False → not understood."""
        if self._picked_product():
            return False
        intent = self._interpret(text)
        if not intent:
            return False
        action = intent["action"]
        product = str(intent.get("product") or "").strip()
        day = {"today": "היום", "yesterday": "אתמול"}.get(intent.get("day"), "")

        change = self._build_change(intent, text)
        if change:
            command, description = change
            if not command:
                self._say(from_number, f"כמעט הבנתי 🙂 {description}\nכתוב שוב את כל המשפט.", message_id)
            elif not product:
                self._say(from_number, f"הבנתי: {description}. לאיזה מוצר? כתוב שוב את המשפט עם שם המוצר.", message_id)
            else:
                self._confirm_change(from_number, command, description, product, message_id)
            return True

        if action == "lookup" and product:
            self._query_products(from_number, product, message_id, understood=True)
        elif action == "sku" and product:
            self._ctx.text = "מקט מוצר"
            self._cmd_sku(from_number, product, message_id)
        elif action == "drafts":
            self._ctx.text = "טיוטות"
            self._cmd_drafts(from_number, message_id)
        elif action == "orders":
            self._cmd_orders(from_number, day, message_id)
        elif action == "customer_orders" and str(intent.get("customer") or "").strip():
            self._cmd_customer_orders(from_number, str(intent["customer"]).strip(), message_id, understood=True)
        elif action == "order" and _number(intent.get("value")):
            self._cmd_order(from_number, str(int(_number(intent["value"]))), message_id)
        elif action == "summary":
            self._cmd_summary(from_number, day == "אתמול", message_id)
        elif action == "cart_list":
            self._cmd_cart_offers_list(from_number, message_id)
        elif action == "menu":
            self._send_menu(from_number, message_id)
        elif action == "relative":
            self._say(from_number, "כדי לא לטעות, כתוב את המספר הסופי ולא את ההפרש.\n"
                                   "למשל: `מחיר שולחן לורי 850` או `מלאי שולחן לורי 7`", message_id)
        elif action == "multiple":
            self._say(from_number, "יש כאן כמה שינויים. שלח כל שינוי בהודעה נפרדת, כדי שלא אתבלבל.", message_id)
        else:
            return False
        return True

    def _confirm_change(self, from_number: str, command: str, description: str,
                        product: str, message_id: str) -> None:
        by_sku = self._find_by_sku(product)
        products = [by_sku] if by_sku else self._find_products(product, limit=11)[0]
        if not products:
            self._say(from_number, f'הבנתי: {description}, אבל לא מצאתי מוצר שדומה ל"{product}".', message_id)
            return
        self._ctx.text = command    # runs on the product the owner picks
        question = "זה המוצר?" if len(products) == 1 else "באיזה מוצר?"
        self._ask_which(from_number, products, message_id, f"🤖 הבנתי: {description}.\n{question}")
