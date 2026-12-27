"""
Owner-side WhatsApp commands that sit on top of the basic management bot:

    • numbered choice   — several products match → list them, owner replies "2"
    • תמונה <שם>        — add a photo to an existing product
    • טיוטות / פרסם     — list drafts, publish one
    • הזמנות / הזמנה    — order list and order details
    • מבצע <שם> 20% עד 1.1  — temporary sale (WooCommerce ends it by itself)
    • סיכום             — daily summary (also pushed by a scheduled call)

Mixed into WhatsAppOrchestrator, which provides wa / wc_client / store and the
product helpers (_search_products, _find_by_sku, _upload_local_image, ...).
"""
import hmac
import os
import re
import threading
import time
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Callable, Optional

from src.core.constants import META_CALCULATED_PRICE
from src.core.logger import get_logger
from src.whatsapp.production import ProductionMixin, is_production_command
from src.woocommerce.owner_lock import (
    META_HIDDEN_LOCK,
    META_PRICE_LOCK,
    is_locked,
    lock_meta,
    meta_value,
)

try:
    from zoneinfo import ZoneInfo
    _TZ = ZoneInfo("Asia/Jerusalem")
except Exception:  # pragma: no cover
    _TZ = None

logger = get_logger(__name__)

CHOICE_TTL_SEC = 15 * 60
MAX_CHOICES = 10
_MAX_TEXT = 4000        # WhatsApp rejects text bodies above 4096 characters

_STATUS_HE = {
    "pending": "ממתין לתשלום", "processing": "בטיפול", "on-hold": "בהמתנה",
    "completed": "הושלם", "cancelled": "בוטל", "refunded": "זוכה", "failed": "נכשל",
}
_PAID = {"processing", "completed"}
_HIDDEN_ORDER_STATUSES = {"checkout-draft", "auto-draft", "trash"}

_IMAGE_RE = re.compile(r"^(?:הוסף\s+)?תמונה(?:\s*:\s*|\s+)(.+)$", re.S)
_ORDER_RE = re.compile(r"^הזמנה\s*#?\s*(\d{1,8})$")
# "הזמנה דנה כהן" / "הזמנות של דנה" / "הזמנות 050-1234567" (checked after the two others)
_CUSTOMER_RE = re.compile(r"^(?:כל\s+ה?)?הזמנ(?:ה|ות)\s+(?:של\s+)?(?:ה?לקוח(?:ה)?\s+)?(.+)$")
_ORDERS_RE = re.compile(r"^הזמנות(?:\s+(היום|אתמול))?$")
_SUMMARY_RE = re.compile(r"^סיכום(?:\s+(?:יומי|היום|(אתמול)))?$")
_SALE_RE = re.compile(
    r"^מבצע\s+(.+?)\s+(?:ב)?[-\s]?(\d{1,2})\s*(?:%|אחוז)\s+עד\s+(?:ה[-\s]?)?"
    r"(\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?)$")
_SALE_CANCEL_RE = re.compile(r"^(?:בטל|הסר|סיים)\s+מבצע\s+(.+)$")
_PUBLISH_RE = re.compile(r"^פרסם(\s+בלי\s+תמונה)?\s+(.+)$")
_RELEASE_RE = re.compile(r"^שחרר(?:\s+(?:את\s+)?(?:המחיר|מחיר|נעילה|נעילת\s+מחיר)(?:\s+של)?)?\s+(.+)$")
_DRAFTS_RE = re.compile(r"^(?:טיוטות|טיוטה)$")

# "<verb> <name> <number>"-style commands that must keep working even while an
# uploaded photo is still waiting for its details.
_EDIT_RE = re.compile(
    r"^(?:(?:(?:עדכן|שנה)\s+)?מחיר|(?:עדכן\s+)?מלאי|כמות\s+במלאי|הגבל(?:ה|ת\s+כמות|\s+כמות)?)"
    r"\s+[^\d\s:=].*\s[\d,.]+\s*(?:₪|יחידות)?$"
    r"|^(?:(?:עדכן|שנה)\s+)?משלוח\s+.+\s(?:קטן|בינוני|גדול|חריג)$")
_DETAIL_KEYS_RE = re.compile(r"(?:^|\s)(?:שם|ספק|קטגוריה|מחיר|מלאי|מידות|מקט)(?=[\s:=])")


_YES = {"כן", "אישור", "מאשר", "מאשרת", "אוקיי", "ok"}
_ALL = {"הכל", "הכול", "כולם", "כולן", "את כולם", "את הכל", "את הכול", "כל המוצרים"}


def parse_picks(text: str, count: int) -> Optional[list[int]]:
    """Numbers picked from a list of `count` items: '2', '1 + 2', '1 ו-3',
    'גם 1 וגם 2', '1-3' (a range), 'הכל'. None → not an answer to the list."""
    text = (text or "").strip().rstrip("!. ").lower()
    if text in _ALL or (count == 1 and text in _YES):
        return list(range(1, count + 1))
    text = re.sub(r"(?<!\w)(?:וגם|גם|ואת|את|מספרים|מספר)(?!\w)", " ", text)
    text = re.sub(r"(?<!\w)ו\s*[-–]?\s*(?=\d)", ",", text)     # "1 ו-2", "1 ו2"
    text = re.sub(r"\s*[-–]\s*", "-", text.strip(" ,"))
    if not re.fullmatch(r"\d{1,2}(?:-\d{1,2})?(?:[\s,+&/]+\d{1,2}(?:-\d{1,2})?)*", text):
        return None
    picks: list[int] = []
    for start, end in re.findall(r"(\d+)(?:-(\d+))?", text):
        low, high = sorted((int(start), int(end or start)))
        picks += range(low, high + 1)
    return list(dict.fromkeys(picks))


def now_il() -> datetime:
    return datetime.now(_TZ) if _TZ else datetime.now()


def parse_until(raw: str, today: date) -> Optional[date]:
    """'1.1' / '1/1' / '1.1.27' / '1.1.2027' → date. Without a year, the next
    occurrence. None when the date doesn't exist or is already over."""
    parts = [int(x) for x in re.split(r"[./]", raw)]
    try:
        if len(parts) == 3:
            year = parts[2] + 2000 if parts[2] < 100 else parts[2]
            until = date(year, parts[1], parts[0])
            return until if until >= today else None
        until = date(today.year, parts[1], parts[0])
        return until if until >= today else date(today.year + 1, parts[1], parts[0])
    except ValueError:
        return None


def _num(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _money(value) -> str:
    amount = _num(value)
    return f"{amount:,.0f}" if amount == int(amount) else f"{amount:,.2f}"


def _clip(text: str) -> str:
    return text if len(text) <= _MAX_TEXT else text[:_MAX_TEXT].rstrip() + "\n…"


def owner_numbers() -> list[str]:
    raw = os.getenv("WHATSAPP_OWNER_NUMBERS") or os.getenv("WHATSAPP_ALLOWED_NUMBERS", "")
    return [n.strip() for n in raw.split(",") if n.strip()]


class OwnerCommandsMixin(ProductionMixin):

    def _init_owner_commands(self) -> None:
        # In memory only: a restart simply means the owner re-sends the command.
        self._choices: dict[str, dict] = {}
        self._choices_lock = threading.Lock()
        self._ctx = threading.local()   # messages are handled in parallel threads
        self._init_production()

    # ── Numbered choice ──────────────────────────────────────────

    def _picked_product(self) -> Optional[dict]:
        """The product the owner just chose, while its command is re-run."""
        return getattr(self._ctx, "picked", None)

    def _clear_choice(self, from_number: str) -> None:
        with self._choices_lock:
            self._choices.pop(from_number, None)

    def _ask_which(self, from_number: str, products: list, message_id: str, header: str,
                   resume: Optional[Callable[[dict, str], None]] = None) -> None:
        """List products numbered 1..N and remember what to do with the pick."""
        shown = products[:MAX_CHOICES]
        if resume is None:
            text = getattr(self._ctx, "text", "")

            def resume(product: dict, reply_id: str) -> None:
                self._ctx.picked = product
                try:
                    self._handle_command_or_query(from_number, text, reply_id)
                finally:
                    self._ctx.picked = None

        lines = [header, ""]
        for i, p in enumerate(shown, 1):
            price = p.get("price") or p.get("regular_price")
            bits = [f"{price} ₪" if price else "ללא מחיר"]
            if p.get("stock_status") == "outofstock":
                bits.append("אזל")
            elif p.get("manage_stock") is True and p.get("stock_quantity") is not None:
                bits.append(f"מלאי {p['stock_quantity']}")
            if p.get("status") and p["status"] != "publish":
                bits.append("טיוטה" if p["status"] == "draft" else p["status"])
            if p.get("sku"):
                bits.append(f'מק"ט {p["sku"]}')
            lines.append(f'*{i}.* {p.get("name", "")}\n    {" · ".join(bits)}')
        if len(products) > len(shown):
            lines.append(f"\nמוצגים {len(shown)} הראשונים. אם המוצר לא כאן, כתוב שם מדויק יותר.")
        lines.append("\nהשב *כן* לאישור, או *ביטול*." if len(shown) == 1
                     else "\nהשב עם מספר, או כמה יחד (למשל 1+2 או *הכל*), או *ביטול*.")
        with self._choices_lock:
            self._choices[from_number] = {
                "ids": [p["id"] for p in shown], "resume": resume, "at": time.monotonic()}
        self.wa.send_text(from_number, _clip("\n".join(lines)), reply_to_msg_id=message_id)

    def _handle_choice_reply(self, from_number: str, body: str, message_id: str) -> bool:
        """Consume a reply to an open numbered list. False → not ours."""
        text = (body or "").strip()
        with self._choices_lock:
            choice = self._choices.get(from_number)
            if choice and time.monotonic() - choice["at"] > CHOICE_TTL_SEC:
                self._choices.pop(from_number, None)
                choice = None
            if not choice:
                return False
            picks = parse_picks(text, len(choice["ids"]))
            valid = picks is not None and all(1 <= i <= len(choice["ids"]) for i in picks)
            # Out of range keeps the list open; anything else closes it, so an old
            # list can never swallow a number that was meant for something newer.
            if valid or picks is None:
                self._choices.pop(from_number, None)
        if text in ("ביטול", "בטל", "לא", "cancel"):
            self.wa.send_text(from_number, "בוטל. לא שיניתי כלום.", reply_to_msg_id=message_id)
            return True
        if picks is None:
            return False
        if not valid:
            self.wa.send_text(from_number, f"בחר מספרים בין 1 ל-{len(choice['ids'])}, או *ביטול*. לא שיניתי כלום.",
                              reply_to_msg_id=message_id)
            return True
        for index in picks:     # each product reports its own result
            try:
                # Re-read: price/stock may have changed since the list was sent.
                product = self.wc_client.get(f"products/{choice['ids'][index - 1]}")
            except Exception as exc:
                logger.error(f"[WA] could not load chosen product: {exc}")
                self.wa.send_text(from_number, f"⚠️ לא הצלחתי לטעון את מוצר {index}, והוא לא השתנה. נסה שוב.",
                                  reply_to_msg_id=message_id)
                continue
            choice["resume"](product, message_id)
        return True

    # ── Routing ──────────────────────────────────────────────────

    @staticmethod
    def _is_owner_command(text: str) -> bool:
        """Text that is clearly a command, even if a photo awaits its details."""
        text = (text or "").strip()
        if text in ("תפריט", "עזרה", "פקודות") or is_production_command(text):
            return True
        if any(r.match(text) for r in (_ORDER_RE, _ORDERS_RE, _CUSTOMER_RE, _SUMMARY_RE, _SALE_RE,
                                       _SALE_CANCEL_RE, _PUBLISH_RE, _DRAFTS_RE, _RELEASE_RE)):
            return True
        return bool(_EDIT_RE.match(text)) and len(_DETAIL_KEYS_RE.findall(text)) <= 1

    def _handle_owner_command(self, from_number: str, text: str, message_id: str) -> bool:
        if self._handle_production_command(from_number, text, message_id):
            return True
        if _DRAFTS_RE.match(text):
            self._cmd_drafts(from_number, message_id)
        elif m := _RELEASE_RE.match(text):
            self._cmd_release(from_number, m.group(1).strip(), message_id)
        elif m := _PUBLISH_RE.match(text):
            self._cmd_publish(from_number, m.group(2).strip(), message_id, allow_no_image=bool(m.group(1)))
        elif m := _ORDER_RE.match(text):
            self._cmd_order(from_number, m.group(1), message_id)
        elif m := _ORDERS_RE.match(text):
            self._cmd_orders(from_number, m.group(1) or "", message_id)
        elif m := _CUSTOMER_RE.match(text):
            self._cmd_customer_orders(from_number, m.group(1).strip(), message_id)
        elif m := _SUMMARY_RE.match(text):
            self._cmd_summary(from_number, bool(m.group(1)), message_id)
        elif m := _SALE_CANCEL_RE.match(text):
            self._cmd_sale_cancel(from_number, m.group(1).strip(), message_id)
        elif m := _SALE_RE.match(text):
            self._cmd_sale(from_number, m.group(1).strip(), int(m.group(2)), m.group(3), message_id)
        elif text == "מבצע" or (text.startswith("מבצע ") and not text.startswith("מבצע מייל")):
            if self._handle_free_text(from_number, text, message_id):
                return True
            self._say(from_number, "שימוש: `מבצע <שם מוצר> <אחוז>% עד <תאריך>`\n"
                                   "למשל: `מבצע שולחן לורי 20% עד 1.1`\n"
                                   "לביטול: `בטל מבצע <שם מוצר>`", message_id)
        elif re.match(r"^תמונה(?:\s|:|$)", text):
            self._say(from_number, "שלח את התמונה עצמה, ובכיתוב שלה: `תמונה <שם מוצר>`", message_id)
        elif re.fullmatch(r"\d{1,2}", text):
            self._say(from_number, "אין רשימה פתוחה לבחירה. שלח את הפקודה שוב.", message_id)
        else:
            return False
        return True

    def _say(self, to: str, text: str, message_id: Optional[str] = None) -> Optional[str]:
        return self.wa.send_text(to, _clip(text), reply_to_msg_id=message_id)

    def _may_see_orders(self, from_number: str, message_id: str) -> bool:
        """Orders hold customer details. With no owner configured the webhook
        treats EVERY sender as owner, so check the list explicitly here."""
        if from_number in owner_numbers():
            return True
        self._say(from_number, "הפקודה הזו זמינה רק למספרים שמוגדרים כמנהלים.", message_id)
        return False

    # ── תמונה <שם> ───────────────────────────────────────────────

    @staticmethod
    def _image_target(text: str) -> Optional[str]:
        m = _IMAGE_RE.match((text or "").strip())
        return m.group(1).strip() if m else None

    def _cmd_add_image(self, from_number: str, name: str, local_path: str, mime: str,
                       message_id: str, on_done: Optional[Callable[[], None]] = None) -> None:

        def attach(product: dict, reply_id: str) -> None:
            attachment_id = self._upload_local_image(local_path, mime)
            if not attachment_id:
                self._say(from_number, f'⚠️ התמונה לא עלתה לאתר, ו"{product.get("name", "")}" לא השתנה.\n'
                                       "ייתכן שהאתר חוסם העלאת תמונות מהבוט.", reply_id)
                return
            try:
                current = self.wc_client.get(f"products/{product['id']}")
                images = self._existing_images_payload(current) + [{"id": attachment_id}]
                self.wc_client.put(f"products/{product['id']}", {"images": images})
            except Exception as exc:
                logger.error(f"[WA] add image failed: {exc}")
                self._say(from_number, "⚠️ התמונה עלתה לאתר אבל לא חוברה למוצר. נסה שוב.", reply_id)
                return
            self._purge_site()
            msg = f'📷 התמונה נוספה ל"{current.get("name", "")}" ✅ (סה"כ {len(images)})'
            if current.get("status") == "draft":
                msg += f"\nהמוצר עדיין טיוטה. לפרסום: `פרסם {current.get('sku') or current.get('name', '')}`"
            self._say(from_number, msg, reply_id)
            if on_done:
                on_done()

        product = self._resolve_one(from_number, name, message_id, "להוספת תמונה", resume=attach)
        if product:
            attach(product, message_id)

    # ── טיוטות / פרסם ────────────────────────────────────────────

    def _cmd_drafts(self, from_number: str, message_id: str) -> None:
        picked = self._picked_product()
        if picked:
            self._publish(from_number, picked, message_id, allow_no_image=False)
            return
        try:
            drafts = self.wc_client.get("products", params={
                "status": "draft", "per_page": MAX_CHOICES + 1, "orderby": "date", "order": "desc"})
        except Exception as exc:
            logger.error(f"[WA] drafts failed: {exc}")
            self._say(from_number, "⚠️ לא הצלחתי לקרוא את הטיוטות. נסה שוב.", message_id)
            return
        if not drafts:
            self._say(from_number, "אין טיוטות שמחכות לפרסום ✅", message_id)
            return
        self._ask_which(from_number, drafts, message_id, "📝 *טיוטות* (החדשות קודם). בחירת מספרים *מפרסמת* את המוצרים:")

    def _cmd_publish(self, from_number: str, name: str, message_id: str, allow_no_image: bool) -> None:
        product = self._resolve_one(from_number, name, message_id, "לפרסם")
        if product:
            self._publish(from_number, product, message_id, allow_no_image)

    def _publish(self, from_number: str, p: dict, message_id: str, allow_no_image: bool) -> None:
        name, ref = p.get("name", ""), p.get("sku") or p.get("name", "")
        if p.get("status") == "publish":
            self._say(from_number, f'"{name}" כבר מפורסם ✅', message_id)
            return
        if p.get("type", "simple") == "simple" and not (p.get("price") or p.get("regular_price")):
            self._say(from_number, f'⚠️ ל"{name}" אין מחיר, ולכן לא פרסמתי.\nקודם: `מחיר {ref} <מחיר>`', message_id)
            return
        if not p.get("images") and not allow_no_image:
            self._say(from_number, f'⚠️ ל"{name}" אין תמונה, ולכן לא פרסמתי.\n'
                                   f"אפשר לשלוח תמונה עם הכיתוב `תמונה {ref}`,\n"
                                   f"או לפרסם בכל זאת: `פרסם בלי תמונה {ref}`", message_id)
            return
        try:
            self.wc_client.put(f"products/{p['id']}", {
                "status": "publish", "meta_data": [lock_meta(META_HIDDEN_LOCK, False)]})
        except Exception as exc:
            logger.error(f"[WA] publish failed: {exc}")
            self._say(from_number, "⚠️ הפרסום נכשל. נסה שוב.", message_id)
            return
        self._purge_site()
        msg = f'🌐 "{name}" פורסם באתר ✅'
        if p.get("stock_status") == "outofstock":
            msg += f"\n⚠️ הוא עדיין מסומן כאזל. לעדכון: `מלאי {ref} <כמות>`"
        self._say(from_number, msg, message_id)

    def _cmd_release(self, from_number: str, name: str, message_id: str) -> None:
        """`שחרר <שם>`: let the supplier syncs manage this product again."""
        p = self._resolve_one(from_number, name, message_id, "לשחרר לסנכרון")
        if not p:
            return
        price_locked, hidden = is_locked(p, META_PRICE_LOCK), is_locked(p, META_HIDDEN_LOCK)
        if not price_locked and not hidden:
            self._say(from_number, f'"{p.get("name", "")}" לא נעול. הסנכרון כבר מנהל אותו.', message_id)
            return
        payload: dict = {"meta_data": [lock_meta(META_PRICE_LOCK, False), lock_meta(META_HIDDEN_LOCK, False)]}
        supplier_price = _num(meta_value(p, META_CALCULATED_PRICE)) if price_locked else 0
        if supplier_price:
            payload["regular_price"] = f"{supplier_price:.2f}".removesuffix(".00")
        try:
            self.wc_client.put(f"products/{p['id']}", payload)
        except Exception as exc:
            logger.error(f"[WA] release failed: {exc}")
            self._say(from_number, "⚠️ השחרור נכשל. נסה שוב.", message_id)
            return
        self._purge_site()
        lines = [f'🔓 "{p.get("name", "")}" שוחרר ✅']
        if supplier_price:
            lines.append(f"המחיר חזר למחיר לפי הספק: {_money(supplier_price)} ₪")
        elif price_locked:
            lines.append("המחיר לא השתנה. אם המוצר מסונכרן, הוא יתעדכן בסנכרון הבא.")
        if hidden:
            lines.append("הסנכרון יוכל להחזיר אותו לאתר כשהוא זמין אצל הספק.")
        self._say(from_number, "\n".join(lines), message_id)

    # ── מבצע זמני ────────────────────────────────────────────────

    def _cmd_sale(self, from_number: str, name: str, pct: int, until_raw: str, message_id: str) -> None:
        today = now_il().date()
        until = parse_until(until_raw, today)
        if not until:
            self._say(from_number, f'התאריך "{until_raw}" לא תקין או שכבר עבר.', message_id)
            return
        if not 1 <= pct <= 90:
            self._say(from_number, "האחוז חייב להיות בין 1 ל-90.", message_id)
            return
        p = self._resolve_one(from_number, name, message_id, "למבצע")
        if not p:
            return
        if p.get("type") == "variable":
            self._say(from_number, f'"{p.get("name", "")}" הוא מוצר עם וריאציות. '
                                   "מבצע כזה צריך להגדיר באתר, לכל וריאציה בנפרד.", message_id)
            return
        regular = _num(p.get("regular_price"))
        sale = round(regular * (1 - pct / 100))
        if not 0 < sale < regular:
            self._say(from_number, f'⚠️ אי אפשר לחשב מבצע ל"{p.get("name", "")}" (מחיר רגיל: {_money(regular)} ₪).',
                      message_id)
            return
        try:
            saved = self.wc_client.put(f"products/{p['id']}", {
                "sale_price": str(sale),
                "date_on_sale_from": f"{today.isoformat()}T00:00:00",
                "date_on_sale_to": f"{until.isoformat()}T23:59:59",   # WooCommerce ends the sale itself
            })
        except Exception as exc:
            logger.error(f"[WA] sale failed: {exc}")
            self._say(from_number, "⚠️ הגדרת המבצע נכשלה. נסה שוב.", message_id)
            return
        if not self.wc_client.dry_run and _num(saved.get("sale_price")) != sale:
            self._say(from_number, "⚠️ האתר לא שמר את מחיר המבצע. בדוק את המוצר באתר.", message_id)
            return
        self._purge_site()
        self._say(from_number, f'🏷️ "{p.get("name", "")}" במבצע {pct}% ✅\n'
                               f"{_money(regular)} ₪ ← *{_money(sale)} ₪*\n"
                               f"עד {until.day}.{until.month}.{until.year} (כולל), ואז חוזר לבד למחיר הרגיל.", message_id)

    def _cmd_sale_cancel(self, from_number: str, name: str, message_id: str) -> None:
        p = self._resolve_one(from_number, name, message_id, "לביטול מבצע")
        if not p:
            return
        if not p.get("sale_price"):
            self._say(from_number, f'ל"{p.get("name", "")}" אין מבצע.', message_id)
            return
        try:
            self.wc_client.put(f"products/{p['id']}", {"sale_price": ""})
        except Exception as exc:
            logger.error(f"[WA] sale cancel failed: {exc}")
            self._say(from_number, "⚠️ ביטול המבצע נכשל. נסה שוב.", message_id)
            return
        self._purge_site()
        self._say(from_number, f'🏷️ המבצע על "{p.get("name", "")}" בוטל. '
                               f"המחיר: {_money(p.get('regular_price'))} ₪ ✅", message_id)

    # ── הזמנות ───────────────────────────────────────────────────

    def _orders_between(self, start: date, end: date) -> list:
        """Orders created from start through end (inclusive), in store time."""
        orders = self.wc_client.get_all(
            "orders",
            after=f"{(start - timedelta(days=1)).isoformat()}T23:59:59",
            before=f"{(end + timedelta(days=1)).isoformat()}T00:00:00")
        return [o for o in orders if o.get("status") not in _HIDDEN_ORDER_STATUSES]

    @staticmethod
    def _customer_name(order: dict) -> str:
        b = order.get("billing") or {}
        return f"{b.get('first_name', '')} {b.get('last_name', '')}".strip() or "ללא שם"

    def _cmd_orders(self, from_number: str, when: str, message_id: str) -> None:
        if not self._may_see_orders(from_number, message_id):
            return
        try:
            if when:
                day = now_il().date() - timedelta(days=1 if when == "אתמול" else 0)
                orders = self._orders_between(day, day)
            else:
                orders = [o for o in self.wc_client.get("orders", params={"per_page": 10})
                          if o.get("status") not in _HIDDEN_ORDER_STATUSES]
        except Exception as exc:
            logger.error(f"[WA] orders failed: {exc}")
            self._say(from_number, "⚠️ לא הצלחתי לקרוא את ההזמנות. נסה שוב.", message_id)
            return
        title = f"הזמנות {when}" if when else "ההזמנות האחרונות"
        if not orders:
            self._say(from_number, f"🧾 *{title}*: אין הזמנות.", message_id)
            return
        lines = [f"🧾 *{title}* ({len(orders)})", ""]
        for o in orders[:30]:
            status = _STATUS_HE.get(o.get("status"), o.get("status"))
            lines.append(f"*#{o.get('number') or o.get('id')}* {self._customer_name(o)} · "
                         f"{_money(o.get('total'))} ₪ · {status}")
        if len(orders) > 30:
            lines.append(f"…ועוד {len(orders) - 30}")
        if when:
            paid = sum(_num(o.get("total")) for o in orders if o.get("status") in _PAID)
            lines.append(f'\nסה"כ שולם: *{_money(paid)} ₪*')
        lines.append("\nלפרטים: `הזמנה <מספר>`")
        self._say(from_number, "\n".join(lines), message_id)

    def _search_customer_orders(self, query: str) -> list:
        """Orders whose customer matches a name, phone or email, newest first.

        The store's search also looks at addresses, so results are checked
        against the customer's own details."""
        digits = re.sub(r"\D", "", query)
        by_phone = len(digits) >= 7 and not re.search(r"[^\W\d_]", query)
        words = query.lower().split()

        def matches(order: dict) -> bool:
            b, s = order.get("billing") or {}, order.get("shipping") or {}
            if by_phone:
                return digits[-9:] in re.sub(r"\D", "", b.get("phone") or "")
            who = " ".join(str(x or "") for x in (
                b.get("first_name"), b.get("last_name"), b.get("company"), b.get("email"),
                s.get("first_name"), s.get("last_name"))).lower()
            return all(w in who for w in words)

        # The full name first; then a single word, for "כהן דנה" or a nickname.
        # For phones, the last 7 digits match 052-…, 052… and +97252… alike.
        if by_phone:
            searches = [digits[-7:]]
        else:
            searches = [query] if len(words) < 2 else [query, max(words, key=len)]
        for text in searches:
            found = [o for o in self.wc_client.get("orders", params={"search": text, "per_page": 100})
                     if o.get("status") not in _HIDDEN_ORDER_STATUSES and matches(o)]
            if found:
                return found
        return []

    def _cmd_customer_orders(self, from_number: str, query: str, message_id: str,
                             understood: bool = False) -> None:
        if not self._may_see_orders(from_number, message_id):
            return
        try:
            orders = self._search_customer_orders(query)
        except Exception as exc:
            logger.error(f"[WA] customer orders failed: {exc}")
            self._say(from_number, "⚠️ לא הצלחתי לחפש הזמנות. נסה שוב.", message_id)
            return
        if not orders and self._production_by_maker(from_number, query, message_id):
            return
        if not orders:
            # Maybe a typo, or not a name at all ("הזמנות מאתמול בערב").
            if not understood and self._handle_free_text(from_number, getattr(self._ctx, "text", query), message_id):
                return
            self._say(from_number, f'🔍 לא מצאתי הזמנות של "{query}".\n'
                                   "אפשר לחפש לפי שם, חלק מהשם או טלפון.", message_id)
            return
        # Several people can share a name: list each one separately.
        customers: dict[str, list] = {}
        for o in orders:
            b = o.get("billing") or {}
            phone = re.sub(r"\D", "", b.get("phone") or "")[-9:]
            customers.setdefault(phone or (b.get("email") or "").lower() or self._customer_name(o), []).append(o)
        lines = [f'🧾 *הזמנות של "{query}"* ({len(orders)})']
        if len(customers) > 1:
            lines.append(f"נמצאו {len(customers)} לקוחות מתאימים.")
        for theirs in customers.values():
            phone = (theirs[0].get("billing") or {}).get("phone")
            lines.append(f"\n👤 *{self._customer_name(theirs[0])}*" + (f" · {phone}" if phone else ""))
            for o in theirs[:20]:
                day = "/".join(reversed(str(o.get("date_created") or "")[:10].split("-")))
                lines.append(f"*#{o.get('number') or o.get('id')}* · {day} · {_money(o.get('total'))} ₪ · "
                             f"{_STATUS_HE.get(o.get('status'), o.get('status'))}")
            if len(theirs) > 20:
                lines.append(f"…ועוד {len(theirs) - 20}")
            paid = sum(_num(o.get("total")) for o in theirs if o.get("status") in _PAID)
            lines.append(f'סה"כ שולם: *{_money(paid)} ₪*')
        lines.append("\nלפרטים: `הזמנה <מספר>`")
        self._say(from_number, "\n".join(lines), message_id)

    def _cmd_order(self, from_number: str, number: str, message_id: str) -> None:
        if not self._may_see_orders(from_number, message_id):
            return
        try:
            o = self.wc_client.get(f"orders/{number}")
        except Exception as exc:
            if "-> 404" in str(exc):
                # Production orders are numbered by the end of the customer's phone.
                if self._production_by_number(from_number, number, message_id):
                    return
                self._say(from_number, f"🔍 לא נמצאה הזמנה {number}.", message_id)
            else:
                logger.error(f"[WA] order failed: {exc}")
                self._say(from_number, "⚠️ לא הצלחתי לקרוא את ההזמנה. נסה שוב.", message_id)
            return
        billing, shipping = o.get("billing") or {}, o.get("shipping") or {}
        addr = shipping if shipping.get("address_1") else billing
        address = ", ".join(x for x in (addr.get("address_1"), addr.get("address_2"), addr.get("city")) if x)
        lines = [f"🧾 *הזמנה #{o.get('number') or o.get('id')}*",
                 f"סטטוס: *{_STATUS_HE.get(o.get('status'), o.get('status'))}*",
                 f"תאריך: {str(o.get('date_created') or '')[:16].replace('T', ' ')}",
                 f"לקוח: {self._customer_name(o)}"]
        if billing.get("phone"):
            lines.append(f"טלפון: {billing['phone']}")
        if address:
            lines.append(f"כתובת: {address}")
        lines += ["", "*מוצרים:*"]
        lines += [f"• {i.get('name', '')} × {i.get('quantity', 1)}: {_money(_num(i.get('total')) + _num(i.get('total_tax')))} ₪"
                  for i in o.get("line_items") or []]
        for s in o.get("shipping_lines") or []:
            lines.append(f"🚚 {s.get('method_title', 'משלוח')}: {_money(_num(s.get('total')) + _num(s.get('total_tax')))} ₪")
        lines.append(f'\nסה"כ: *{_money(o.get("total"))} ₪*')
        if o.get("payment_method_title"):
            lines.append(f"תשלום: {o['payment_method_title']}")
        if o.get("customer_note"):
            lines.append(f"הערת לקוח: {o['customer_note']}")
        self._say(from_number, "\n".join(lines), message_id)

    # ── סיכום יומי ───────────────────────────────────────────────

    def _low_stock(self) -> list:
        try:
            default = int(os.getenv("LOW_STOCK_THRESHOLD", "2"))
        except ValueError:
            default = 2
        products = self.wc_client.get_all(
            "products", status="publish", stock_status="instock",
            _fields="id,name,manage_stock,stock_quantity,low_stock_amount")
        low = []
        for p in products:
            if p.get("manage_stock") is not True or p.get("stock_quantity") is None:
                continue
            limit = p.get("low_stock_amount")
            if p["stock_quantity"] <= (default if limit in (None, "") else int(limit)):
                low.append(p)
        return sorted(low, key=lambda p: p["stock_quantity"])

    def build_summary(self, start: date, end: date) -> dict:
        orders = self._orders_between(start, end)
        paid = [o for o in orders if o.get("status") in _PAID]
        waiting = [o for o in orders if o.get("status") in ("on-hold", "pending")]
        revenue = sum(_num(o.get("total")) for o in paid)
        label = f"{end.day}.{end.month}" if start == end else f"{start.day}.{start.month}-{end.day}.{end.month}"
        lines = [f"📊 *סיכום {label}*", "",
                 f"💰 מכירות: *{_money(revenue)} ₪* ({len(paid)} הזמנות ששולמו)",
                 f"⏳ ממתינות לתשלום או לאישור: {len(waiting)}"]
        sold: Counter = Counter()
        for o in paid:
            for item in o.get("line_items") or []:
                sold[item.get("name", "")] += int(item.get("quantity") or 0)
        if sold:
            lines += ["", "*נמכרו:*"] + [f"• {name} × {qty}" for name, qty in sold.most_common(5)]
        try:
            low = self._low_stock()
            low_count = str(len(low))
            if low:
                lines += ["", f"📉 *עומדים להיגמר* ({len(low)}):"]
                lines += [f"• {p.get('name', '')}: נשארו {p['stock_quantity']}" for p in low[:10]]
                if len(low) > 10:
                    lines.append(f"…ועוד {len(low) - 10}")
            else:
                lines += ["", "📉 אין מוצרים שעומדים להיגמר."]
        except Exception as exc:
            logger.error(f"[WA] low-stock check failed: {exc}")
            low_count = "?"
            lines += ["", "⚠️ לא הצלחתי לבדוק את המלאי."]
        return {"text": "\n".join(lines), "label": label, "orders": str(len(paid)),
                "revenue": _money(revenue), "low": low_count}

    def _cmd_summary(self, from_number: str, yesterday: bool, message_id: str) -> None:
        if not self._may_see_orders(from_number, message_id):
            return
        day = now_il().date() - timedelta(days=1 if yesterday else 0)
        try:
            text = self.build_summary(day, day)["text"]
        except Exception as exc:
            logger.error(f"[WA] summary failed: {exc}")
            text = "⚠️ לא הצלחתי להכין סיכום. נסה שוב."
        self._say(from_number, text, message_id)

    def send_daily_summary(self) -> bool:
        """Push yesterday's summary to the first owner; Sunday covers the weekend.

        WhatsApp delivers free text only within 24h of the owner's last message.
        With DAILY_SUMMARY_TEMPLATE set (an approved template with 4 body
        parameters: date, orders, revenue, low-stock count) it always arrives."""
        owners = owner_numbers()
        if not owners:
            return False
        today = now_il().date()
        end = today - timedelta(days=1)
        start = today - timedelta(days=2) if today.weekday() == 6 else end
        s = self.build_summary(start, end)
        template = os.getenv("DAILY_SUMMARY_TEMPLATE", "").strip()
        if template:
            sent = self.wa.send_template(owners[0], template, "he", [s["label"], s["orders"], s["revenue"], s["low"]])
        else:
            sent = self._say(owners[0], s["text"])
        return bool(sent)


def register_daily_summary(app, orchestrator) -> None:
    from fastapi import Header
    from fastapi.responses import JSONResponse

    @app.post("/webhooks/smadar-daily-summary")
    def smadar_daily_summary(x_smadar_secret: str = Header(None)):
        return push(x_smadar_secret, orchestrator.send_daily_summary)

    @app.post("/webhooks/smadar-production")
    def smadar_production(x_smadar_secret: str = Header(None)):
        return push(x_smadar_secret, orchestrator.send_production_morning)

    def push(x_smadar_secret, send):
        secret = os.getenv("SMADAR_REC_SECRET", "").strip()
        if not secret:      # never fall back to a value that is in the code
            return JSONResponse(status_code=503, content={"ok": False, "error": "SMADAR_REC_SECRET not set"})
        if not hmac.compare_digest((x_smadar_secret or "").strip().encode(), secret.encode()):
            return JSONResponse(status_code=401, content={"ok": False})
        try:
            ok = send()
        except Exception as exc:
            logger.error(f"[summary] failed: {exc}")
            ok = False
        return JSONResponse(status_code=200 if ok else 500, content={"ok": ok})
