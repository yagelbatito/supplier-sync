"""
Custom-production tracking in the owner bot.

The data lives on the store's own site (wp-plugins/smadar-production) and is
shared with the page there, where orders are entered and sent to the makers.
Here the owner follows them up:

    • בעבודה [יצרן]          — what is at the makers, by maker
    • הזמנות גלל / סיכום גלל  — everything open with one maker
    • הזמנות פתוחות          — everything open, by maker, then what waits here
    • מחסן                   — arrived but not delivered, and what each order lacks
    • הגיע / סופק <מספר>     — move an item (לא הגיע / לא סופק to undo)
    • ייצור <מספר או שם>     — full details, delivered orders included
    • a pasted order note    — adds an item, then asks who makes it
    • photo "ייצור <מספר>"   — photo of the product, or with "בד" / "חומר" /
                               "פלטה" / "רגל" a photo of that (as many as needed)

An order number is the end of the customer's phone, so two customers can share
one: items belong together by ``grp``, never by the number alone.
"""
import os
import re
import time
import uuid
from datetime import date
from typing import Optional

from src.core.exceptions import WooCommerceError
from src.core.logger import get_logger

logger = get_logger(__name__)

STAFF = ("סמדר", "יגל", "הראל")
MAKERS = {"גלל": "ריפוד", "עמיד": "נגרות", "אסי": ""}
SESSION_TTL_SEC = 15 * 60
_CHUNK = 3500
_STATUS = {"work": "בעבודה", "here": "הגיע למחסן", "done": "סופק", "cancelled": "בוטל"}

_WORK_RE = re.compile(r"^(?:מה\s+)?(?:יש\s+)?(?:בעבודה(?:\s+(?:אצל\s+)?(?P<a>\S.*))?|אצל\s+(?P<b>\S.*))$")
_HERE_RE = re.compile(
    r"^(?:(?:מה\s+)?(?:יש\s+)?ב?מחסן"
    r"|(?:סיכום\s+)?(?:(?:כל\s+)?ה?הזמנות\s+|מה\s+|כל\s+מה\s+)?ש?הגיעו?\s+(?:אבל\s+|ו?עדיין\s+|ו?עוד\s+)*ו?לא\s+סופקו?(?:\s+ללקוח(?:ות)?)?"
    r"|(?:סיכום\s+)?(?:כל\s+)?ה?הזמנות\s+ש(?:הגיעו|לא\s+סופקו)(?:\s+ללקוח(?:ות)?)?)$")
_OPEN_RE = re.compile(r"^(?:סיכום\s+(?:של\s+)?)?(?:כל\s+)?(?:ה?הזמנות\s+ה?פתוחות|ה?הזמנות\s+ייצור|(?<=סיכום )ייצור)$")
_MAKER_RE = re.compile(
    r"^(?:סיכום\s+(?:של\s+)?)?(?:(?:כל\s+)?ה?הזמנות\s+(?:של\s+|אצל\s+|מ)?|(?<=סיכום )|(?<=סיכום של ))"
    r"(?P<maker>" + "|".join(MAKERS) + r")$")
_MOVE_RE = re.compile(r"^(?P<no>לא\s+)?(?P<verb>הגיע|סופק)(?:ה|ו)?\s+(?:הזמנה\s+)?#?(?P<what>\S.*)$")
_CANCEL_RE = re.compile(r"^(?:בטל|מחק)\s+ייצור\s+(?P<what>\S.*)$")
_SHOW_RE = re.compile(r"^ייצור(?:\s+(?P<what>\S.*))?$")
_NOTE_HEAD_RE = re.compile(r"^(?:ייצור(?:\s+חדש)?|(?:ייצור\s+)?הזמנה\s*(?:מס(?:פר|['׳])?)?\s*[:#]?\s*\d{4,10})$")
_PHOTO_RE = re.compile(r"^ייצור\s+(?P<number>\d{4,10})(?:\s+(?P<rest>.+))?$")
# What a second photo may show. The page allows any label.
_SWATCHES = ("בד", "חומר", "פלטה", "רגל")
_BIDI_RE = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069]")

_HELP = (
    "🪚 *מעקב ייצור אישי*\n\n"
    "• `הזמנות גלל` · `הזמנות עמיד` · `הזמנות אסי`: סיכום לפי יצרן\n"
    "• `הזמנות פתוחות`: כל מה שבעבודה וכל מה שמחכה במחסן\n"
    "• `הגיע ולא סופק` או `מחסן`: מה מחכה לאספקה, ומה עוד חסר\n"
    "• `בעבודה`: רק מה שאצל היצרנים\n"
    "• `הגיע 7733` · `סופק 7733`\n"
    "• `לא הגיע 7733` · `לא סופק 7733`: תיקון טעות\n"
    "• `ייצור 7733` או `ייצור <שם לקוח>`: כל הפרטים\n"
    "• `מחק ייצור 7733`: הזמנה שנרשמה בטעות\n\n"
    "*פריט חדש:* בממשק באתר, או בהדבקת הפתק כאן:\n"
    "הזמנה מספר 7733\nשם הלקוח\n3 כיסאות בר\nבד dream3\nרגל זהב\nעלות 350\nליצרן: הערה שלא תופיע ללקוח\n\n"
    "*תמונה:* שליחת תמונה עם הכיתוב `ייצור 7733`, ולתמונות נוספות `ייצור 7733 בד`, `ייצור 7733 חומר` או `ייצור 7733 רגל`.")


_ASK_PHOTOS = "אפשר לשלוח עכשיו תמונת מוצר, ואחריה תמונות של הבד, החומר או הרגל (עם הכיתוב `בד`, `חומר` או `רגל`). לסיום: `סיום`"
_ASK_STAFF = "מי ביצע את ההזמנה?\n" + "\n".join(f"*{n}.* {s}" for n, s in enumerate(STAFF, 1))


def _lines(text: str) -> list[str]:
    clean = (re.sub(r"^[•*\-\s]+", "", x).strip() for x in _BIDI_RE.sub("", text or "").splitlines())
    return [x for x in clean if x]


def is_note(text: str) -> bool:
    lines = _lines(text)
    return len(lines) >= 3 and bool(_NOTE_HEAD_RE.match(lines[0]))


def is_production_command(text: str) -> bool:
    text = _BIDI_RE.sub("", text or "").strip()
    return is_note(text) or any(r.match(text) for r in (_WORK_RE, _HERE_RE, _OPEN_RE, _MAKER_RE, _MOVE_RE, _CANCEL_RE, _SHOW_RE))


def _date(raw: str, ahead: bool) -> str:
    """'20/12' → ISO. Without a year: the last such day for an order, the next
    one for a deadline. '' when there is no such date."""
    from src.whatsapp.owner_commands import now_il
    today = now_il().date()
    parts = [int(x) for x in re.split(r"[./]", raw) if x]
    try:
        if len(parts) == 3:
            return date(parts[2] + 2000 if parts[2] < 100 else parts[2], parts[1], parts[0]).isoformat()
        day = date(today.year, parts[1], parts[0])
        if ahead and day < today:
            day = day.replace(year=today.year + 1)
        elif not ahead and day > today:
            day = day.replace(year=today.year - 1)
        return day.isoformat()
    except (ValueError, IndexError):
        return ""


def parse_note(text: str) -> dict:
    """The order note as it is written today. Unknown lines are kept as notes."""
    item: dict = {}
    notes = []
    for line in _lines(text):
        def label(pattern: str) -> Optional[str]:
            m = re.match(rf"^(?:{pattern})(?:\s*[:\-]\s*|\s+)(.+)$", line)
            return m.group(1).strip() if m else None

        if re.match(r"^ייצור(?:\s+חדש)?$", line):
            continue
        number = re.match(r"^(?:ייצור\s+)?(?:הזמנה)?\s*(?:מס(?:פר|['׳])?)?\s*[:#]?\s*(\d{4,10})$", line)
        if number and "order_no" not in item:
            item["order_no"] = number.group(1)
        elif value := label(r"כמות\s+(?:בד|חומר)"):
            item["material_qty"] = value
        elif value := label("בד"):
            item.update(material=value, kind="ריפוד")
        elif value := label("חומר"):
            item["material"] = value
        elif "product" in item and "material" not in item \
                and re.match(r"^(?:עץ|פורניר|פורמייקה|פורמיקה|סנדוויץ)(?:\s|$)", line):
            item.update(material=line, kind="נגרות")
        elif value := label(r"(?:צבע\s+)?רגל(?:יים|י)?"):
            item["leg"] = value
        elif m := re.match(r"^(?:מחיר\s+)?(?:עלות|יצרן)\s*[:\-]?\s*(\d[\d,]*(?:\.\d{1,2})?)\s*(?:₪|ש[\"״]ח|שח)?$", line):
            item["cost"] = m[1].replace(",", "")
        elif m := re.match(r"^(?:הערה\s+|הערות\s+)?ליצרן\s*[:\-]\s*(.+)$", line):
            item["maker_notes"] = "\n".join(x for x in (item.get("maker_notes"), m[1]) if x)
        elif value := label("יצרן|אצל"):
            item["maker"] = value
        elif value := label("עיר"):
            item["city"] = value
        elif (value := label(r"טל(?:פון|')?")) and re.match(r"^[\d\-+ ]{7,}$", value):
            item["phone"] = value
        elif value := label("לקוחה?|שם"):
            item["customer"] = value
        elif (m := re.match(r"^(?:תאריך(?:\s+הזמנה)?|הוזמן)(?:\s+ב)?[\s:\-]*([\d./]+)$", line)) and _date(m[1], False):
            item["order_date"] = _date(m[1], False)
        elif (m := re.match(r"^(?:עד|צפוי|אספקה)(?:\s+ל)?[\s:\-]*([\d./]+)$", line)) and _date(m[1], True):
            item["due"] = _date(m[1], True)
        elif (m := re.match(r"^(ביצעה?|הזמין|הזמינה|מוכרת?)[\s:\-]+(\S+)$", line)) and m[2] in STAFF:
            item["ordered_by"] = m[2]
        elif line in STAFF and "customer" in item:
            item["ordered_by"] = line
        elif "customer" not in item and not re.match(r"^\d+\s", line):
            item["customer"] = line
        elif "product" not in item:
            m = re.match(r"^(\d{1,3})\s+(.+)$", line)
            item["qty"], item["product"] = (m.group(1), m.group(2)) if m else ("1", line)
        else:
            notes.append(line)
    if item.get("maker") in MAKERS and not item.get("kind"):
        item["kind"] = MAKERS[item["maker"]]
    if notes:
        item["notes"] = "\n".join(notes)
    return item


# ── wording ──────────────────────────────────────────────────

def _name(i: dict) -> str:
    qty = str(i.get("qty") or "")
    return f"{qty} {i['product']}" if qty not in ("", "1") else i["product"]


def _who(i: dict) -> str:
    return " · ".join(x for x in (i["order_no"], i.get("customer"), i.get("city")) if x)


def _day(stamp: str) -> str:
    return f"{stamp[8:10]}/{stamp[5:7]}" if stamp else ""


def _groups(items: list, key: str) -> dict:
    out: dict = {}
    for i in items:
        out.setdefault(i.get(key) or "", []).append(i)
    return out


def _missing(item: dict, items: list) -> list:
    return [x for x in items if x["grp"] == item["grp"] and x["status"] == "work"]


def _missing_text(missing: list) -> str:
    return ", ".join(_name(x) + (f" ({x['maker']})" if x.get("maker") else "") for x in missing)


def work_text(items: list, today: date) -> str:
    lines = []
    for maker, theirs in _groups([i for i in items if i["status"] == "work"], "maker").items():
        lines += ["", f"*{maker or 'לא נבחר יצרן'}* ({len(theirs)})"]
        for i in theirs:
            extra = ""
            if i.get("due"):
                over = i["due"] < today.isoformat()
                extra = f" ⚠️ באיחור מ-{_day(i['due'])}" if over else f" · צפוי {_day(i['due'])}"
            lines.append(f"• {_name(i)} · {_who(i)}{extra}")
    return "\n".join(lines).strip()


def here_text(items: list, maker: str = "") -> str:
    lines = []
    for theirs in _groups([i for i in items if i["status"] == "here" and maker in ("", i["maker"])], "grp").values():
        missing = _missing(theirs[0], items)
        lines += ["", f"*{_who(theirs[0])}*", "הגיע: " + ", ".join(_name(i) for i in theirs),
                  f"❗ חסר: {_missing_text(missing)}" if missing else "✅ כל הפריטים הגיעו, אפשר לתאם אספקה"]
    return "\n".join(lines).strip()


def open_text(items: list, today: date, maker: str = "") -> str:
    """What is at the makers and what waits here, for everyone or for one maker."""
    mine = [i for i in items if maker in ("", i["maker"])]
    work, here = ([i for i in mine if i["status"] == s] for s in ("work", "here"))
    return "\n".join([f"🪚 *בעבודה{'' if maker else ' אצל היצרנים'}* ({len(work)})", work_text(work, today) or "אין.",
                      "", f"📦 *הגיע ועוד לא סופק* ({len(here)})", here_text(items, maker) or "אין."])


def card_text(i: dict) -> str:
    material = ", ".join(x for x in (i.get("material"), i.get("material_qty")) if x)
    when = {"work": i.get("created_at"), "here": i.get("arrived_at"), "done": i.get("delivered_at")}.get(i["status"])
    lines = [f"*{_name(i)}*: {_STATUS.get(i['status'], i['status'])}"
             + (f" ({'מ-' if i['status'] == 'work' else ''}{_day(when)})" if when else ""),
             _who(i) + (f" · {i['phone']}" if i.get("phone") else ""),
             " · ".join(x for x in (i.get("kind"), f"אצל {i['maker']}" if i.get("maker") else "לא נבחר יצרן") if x)]
    if material:
        lines.append(f"{'חומר' if i.get('kind') == 'נגרות' else 'בד'}: {material}")
    if i.get("leg"):
        lines.append(f"רגל: {i['leg']}")
    lines.append(" · ".join(x for x in (
        f"הוזמן {_day(i['order_date'])}" if i.get("order_date") else "",
        f"ביצוע: {i['ordered_by']}" if i.get("ordered_by") else "",
        f"שונה {_day(i['changed_at'])}" if i.get("changed_at") else "") if x))
    if i.get("notes"):
        lines.append(i["notes"])
    if i.get("cost"):
        lines.append(f"עלות ליחידה: {i['cost']} ₪")
    if i.get("maker_notes"):
        lines.append(f"ליצרן בלבד: {i['maker_notes']}")
    if i.get("due") and i["status"] == "work":
        lines.append(f"צפוי: {_day(i['due'])}")
    return "\n".join(x for x in lines if x)


class ProductionStore:
    """The site's private production table."""

    def __init__(self, wc):
        self._wc = wc

    def _call(self, method: str, path: str = "", **kw):
        wc = self._wc
        url = f"{wc.base_url}/wp-json/smadar/v1/production{path}"
        resp = wc._session.request(method, url, headers=wc.wp_auth_headers(), verify=wc._verify, timeout=30, **kw)
        if resp.status_code not in (200, 201):
            raise WooCommerceError(f"{method} production{path} -> {resp.status_code}: {resp.text[:200]}")
        return resp.json()

    def find(self, **params) -> list:
        return self._call("GET", params=params)

    def add(self, item: dict) -> dict:
        return self._call("POST", json=item)

    def update(self, item_id: int, **data) -> dict:
        return self._call("POST", f"/{int(item_id)}", json=data)

    def customers(self, order_no: str) -> list:
        return self._call("GET", "/lookup", params={"order_no": order_no})


class ProductionMixin:

    def _init_production(self) -> None:
        self.production = ProductionStore(self.wc_client)
        # One open question per owner, in memory. The item itself is saved before
        # anything is asked, so a restart never loses an order.
        self._prod_sessions: dict[str, dict] = {}

    # ── session ──────────────────────────────────────────────

    def _prod_open(self, from_number: str, **session) -> None:
        with self._choices_lock:
            self._choices.pop(from_number, None)
            self._prod_sessions[from_number] = {"at": time.monotonic(), **session}

    def _prod_session(self, from_number: str) -> Optional[dict]:
        with self._choices_lock:
            session = self._prod_sessions.get(from_number)
            choice = self._choices.get(from_number)
            if session and time.monotonic() - session["at"] > SESSION_TTL_SEC:
                self._prod_sessions.pop(from_number, None)
                session = None
            # A product list sent after our question owns the next number.
            return None if session and choice and choice["at"] > session["at"] else session

    def _prod_close(self, from_number: str) -> None:
        with self._choices_lock:
            self._prod_sessions.pop(from_number, None)

    def _prod_failed(self, from_number: str, exc: Exception, message_id: str) -> None:
        logger.error(f"[production] {exc}")
        text = str(exc)
        if "-> 404" in text and "rest_no_route" in text:
            say = "⚠️ תוסף מעקב הייצור עוד לא מותקן באתר."
        elif "-> 403" in text or "-> 401" in text:
            say = "⚠️ האתר חסם את הבוט, ולכן אין גישה למעקב הייצור. אפשר לעבוד בינתיים בממשק באתר."
        else:
            say = "⚠️ לא הצלחתי להגיע למעקב הייצור, ולא בטוח שהשינוי נשמר. כדאי לבדוק ולנסות שוב."
        self._say(from_number, say, message_id)

    # ── commands ─────────────────────────────────────────────

    def _handle_production_command(self, from_number: str, text: str, message_id: str) -> bool:
        text = _BIDI_RE.sub("", text).strip()
        if not is_production_command(text):
            return False
        if not self._may_see_orders(from_number, message_id):
            return True
        try:
            if is_note(text):
                self._prod_add(from_number, text, message_id)
            elif m := _WORK_RE.match(text):
                self._prod_work(from_number, (m["a"] or m["b"] or "").strip(), message_id)
            elif _HERE_RE.match(text):
                items = self.production.find(status="open")
                self._say_long(from_number, "📦 *הגיע ועוד לא סופק*\n\n" + (here_text(items) or "אין כרגע."), message_id)
            elif _OPEN_RE.match(text):
                self._prod_open_orders(from_number, "", message_id)
            elif m := _MAKER_RE.match(text):
                self._prod_open_orders(from_number, m["maker"], message_id)
            elif m := _MOVE_RE.match(text):
                back = bool(m["no"])
                to = {("הגיע", False): "here", ("הגיע", True): "work",
                      ("סופק", False): "done", ("סופק", True): "here"}[(m["verb"], back)]
                self._prod_move(from_number, m["what"].strip(), to, back, message_id)
            elif m := _CANCEL_RE.match(text):
                self._prod_move(from_number, m["what"].strip(), "cancelled", False, message_id)
            elif m := _SHOW_RE.match(text):
                if not m["what"]:
                    self._say(from_number, _HELP, message_id)
                else:
                    self._prod_show(from_number, m["what"].strip(), message_id)
        except Exception as exc:
            self._prod_failed(from_number, exc, message_id)
        return True

    def _say_long(self, to: str, text: str, message_id: Optional[str] = None) -> Optional[str]:
        """WhatsApp limits a message's length; a long list goes out in parts."""
        part, sent = "", None
        for line in text.split("\n"):
            if part and len(part) + len(line) > _CHUNK:
                sent = self._say(to, part.strip(), message_id)
                part = ""
            part += line + "\n"
        return self._say(to, part.strip(), message_id) or sent

    def _prod_find(self, what: str, status: str) -> list:
        """Items for '7733', '7733 שולחן' or a customer's name."""
        m = re.match(r"^(\d{4,10})(?:\s+(.+))?$", what)
        if not m:
            return self.production.find(status=status, q=what)
        items = self.production.find(status=status, order_no=m[1])
        words = (m[2] or "").split()
        return [i for i in items if all(
            w in f"{i['product']} {i['maker']} {i['customer']} {i['material']}" for w in words)]

    def _prod_work(self, from_number: str, maker: str, message_id: str) -> None:
        from src.whatsapp.owner_commands import now_il
        items = [i for i in self.production.find(status="work") if not maker or maker in i["maker"]]
        body = work_text(items, now_il().date()) or "אין כרגע פריטים בעבודה."
        self._say_long(from_number, f"🪚 *בעבודה{f' אצל {maker}' if maker else ''}* ({len(items)})\n\n{body}", message_id)

    def _prod_open_orders(self, from_number: str, maker: str, message_id: str) -> None:
        from src.whatsapp.owner_commands import now_il
        items = self.production.find(status="open")
        text = f"🧾 *{f'הזמנות {maker}' if maker else 'כל ההזמנות הפתוחות'}*\n\n" + open_text(items, now_il().date(), maker)
        if maker:
            text += f"\n\nלהזמנות של לקוח בשם הזה: `הזמנות לקוח {maker}`"
        self._say_long(from_number, text, message_id)

    def _production_by_maker(self, from_number: str, name: str, message_id: str) -> bool:
        """'הזמנות <שם>' that is no customer → maybe a maker added along the way."""
        try:
            if not any(i["maker"] == name for i in self.production.find(status="work,here")):
                return False
            self._prod_open_orders(from_number, name, message_id)
            return True
        except Exception as exc:
            logger.warning(f"[production] lookup by maker failed: {exc}")
            return False

    def _prod_show(self, from_number: str, what: str, message_id: str) -> bool:
        items = self._prod_find(what, "work,here,done")
        if not items:
            self._say(from_number, f'🔍 לא מצאתי במעקב הייצור את "{what}".', message_id)
            return False
        shown = items[:10]
        text = "\n\n".join(card_text(i) for i in shown)
        if len(items) > len(shown):
            text += f"\n\n…ועוד {len(items) - len(shown)}. אפשר לצמצם עם מספר או שם מלא."
        self._say_long(from_number, text, message_id)
        if len(items) <= 3:
            for i in items:
                if i.get("photo_url"):
                    self.wa.send_image(from_number, i["photo_url"], _name(i))
                for extra in i.get("swatches") or []:
                    self.wa.send_image(from_number, extra["url"], f"{extra['label'] or 'תמונה'}: {_name(i)}")
        return True

    def _production_by_number(self, from_number: str, number: str, message_id: str) -> bool:
        """'הזמנה 7733' that is not a store order → maybe a production order."""
        try:
            return bool(self._prod_find(number, "work,here,done")) and self._prod_show(from_number, number, message_id)
        except Exception as exc:
            logger.warning(f"[production] lookup by number failed: {exc}")
            return False

    def _prod_move(self, from_number: str, what: str, to: str, back: bool, message_id: str) -> None:
        # Where an item has to be now, for this move to make sense.
        source = {("here", False): "work", ("work", True): "here", ("done", False): "here",
                  ("here", True): "done", ("cancelled", False): "work,here"}[(to, back)]
        items, sure = self._prod_find(what, source), to != "cancelled"
        if not items and to == "done":      # delivered straight from the maker
            items, sure = self._prod_find(what, "work"), False
        if not items:
            known = self._prod_find(what, "work,here,done")
            self._say(from_number, "\n".join(
                [f'לא מצאתי פריט מתאים ל"{what}", ולא שיניתי כלום.']
                + [f"• {_name(i)} · {_who(i)}: {_STATUS[i['status']]}" for i in known[:10]]), message_id)
            return
        if len(items) == 1 and sure:
            self._prod_apply(from_number, items, to, message_id)
            return
        shown = items[:20]
        ask = {"here": "מה הגיע?", "work": "מה עוד לא הגיע?", "done": "מה סופק?", "cancelled": "מה לבטל?"}[to]
        if to == "here" and back:
            ask = "מה עוד לא סופק?"
        lines = [ask, ""] + [f"*{n}.* {_name(i)} · {_who(i)} · {i['maker'] or 'ללא יצרן'}"
                             + (" (רשום שעוד לא הגיע)" if to == "done" and i["status"] == "work" else "")
                             for n, i in enumerate(shown, 1)]
        lines.append("\nאפשר להשיב *כן* לאישור, או *ביטול*." if len(shown) == 1 else
                     "\nאפשר להשיב במספר, בכמה (1+2), *הכל* או *ביטול*.")
        self._prod_open(from_number, step="pick", items=shown, to=to)
        self._say(from_number, "\n".join(lines), message_id)

    def _prod_apply(self, from_number: str, items: list, to: str, message_id: str) -> None:
        done = []
        for i in items:
            try:
                done.append(self.production.update(i["id"], status=to))
            except Exception as exc:
                logger.error(f"[production] {exc}")
                self._say(from_number, f"⚠️ {_name(i)}: העדכון לא נשמר. נסו שוב.", message_id)
        if not done:
            return
        verb = {"here": "📦 במחסן", "work": "🪚 בעבודה", "done": "✅ סופק", "cancelled": "🗑️ בוטל"}[to]
        lines = [f"{verb}: {_name(i)} · {_who(i)}" for i in done]
        if to in ("here", "done"):
            try:
                items = self.production.find(status="open")
                for grp in dict.fromkeys(i["grp"] for i in done):
                    missing = [x for x in items if x["grp"] == grp and x["status"] == "work"]
                    if missing:
                        lines.append(f"❗ עוד חסר בהזמנה: {_missing_text(missing)}")
                    elif to == "here":
                        lines.append("כל הפריטים בהזמנה הגיעו, אפשר לתאם אספקה.")
            except Exception as exc:        # the change itself is saved
                logger.warning(f"[production] could not check the rest of the order: {exc}")
        self._say(from_number, "\n".join(lines), message_id)

    # ── a new item from a note ───────────────────────────────

    def _prod_add(self, from_number: str, text: str, message_id: str) -> Optional[dict]:
        item = parse_note(text)
        if not item.get("order_no") or not item.get("product"):
            self._say(from_number, "לא הצלחתי לזהות מספר הזמנה ומוצר, ולא שמרתי כלום.\n\n"
                                   "כך כותבים:\nהזמנה מספר 7733\nשם הלקוח\n3 כיסאות בר\nבד dream3\nרגל זהב", message_id)
            return None
        words = set(item.get("customer", "").split())
        if not (item.get("city") and item.get("phone")):
            try:
                fits = [c for c in self.production.customers(item["order_no"])
                        if words and words & set(c["customer"].split())]
                if len(fits) == 1:
                    item = {**{k: v for k, v in fits[0].items() if v}, **item}
            except Exception as exc:
                logger.warning(f"[production] customer lookup failed: {exc}")
        same = [i for i in self.production.find(status="work,here", order_no=item["order_no"])
                if words & set(i["customer"].split())]
        item["grp"] = same[0]["grp"] if same else uuid.uuid4().hex
        # Meta may deliver one message twice; the same uid is saved once.
        row = self.production.add({**item, "uid": f"wa-{uuid.uuid5(uuid.NAMESPACE_URL, message_id).hex}"})
        reply = "נשמר ✅\n\n" + card_text(row)
        if same:
            reply += f"\n\nצורף להזמנה הפתוחה, יחד עם: {', '.join(_name(i) for i in same if i['id'] != row['id'])}."
        session = {"item": row, "photos": []}
        if row["maker"]:
            self._prod_open(from_number, step="staff" if not row["ordered_by"] else "photos", **session)
            reply += "\n\n" + (_ASK_STAFF if not row["ordered_by"] else _ASK_PHOTOS)
        else:
            makers = self._prod_makers()
            self._prod_open(from_number, step="maker", makers=makers, **session)
            reply += "\n\nאצל מי?\n" + "\n".join(f"*{n}.* {m}" for n, m in enumerate(makers, 1)) \
                     + "\nאפשר להשיב במספר או בשם של יצרן אחר."
        self._say(from_number, reply, message_id)
        return row

    def _prod_makers(self) -> list:
        try:
            used = [i["maker"] for i in self.production.find(status="work,here") if i["maker"]]
        except Exception:
            used = []
        return list(dict.fromkeys([*MAKERS, *used]))[:9]

    def _handle_production_reply(self, from_number: str, body: str, message_id: str) -> bool:
        """An answer to our open question. False → the message is something else."""
        session = self._prod_session(from_number)
        text = _BIDI_RE.sub("", body or "").strip()
        if not session or not text:
            return False
        if text in ("ביטול", "בטל", "לא", "סיום", "סיימתי", "דלג"):
            self._prod_close(from_number)
            self._say(from_number, "בוטל. לא שיניתי כלום." if session["step"] == "pick" else "סגור. הפריט שמור במעקב.", message_id)
            return True
        if self._is_owner_command(text):
            if session["step"] == "pick":
                self._prod_close(from_number)
            return False
        if session["step"] == "pick":
            return self._prod_picked(from_number, session, text, message_id)
        if session["step"] == "staff":
            return self._prod_staff(from_number, session, text, message_id)
        if session["step"] != "maker":
            return False
        maker = re.sub(r"^אצל\s+", "", text)
        if maker.isdigit():
            if not 1 <= int(maker) <= len(session["makers"]):
                self._say(from_number, f"אפשר לבחור מספר בין 1 ל-{len(session['makers'])}, או לכתוב שם.", message_id)
                return True
            maker = session["makers"][int(maker) - 1]
        elif len(maker) > 25 or len(maker.split()) > 2 or re.search(r"[\d:=?\n]", maker):
            return False
        item = session["item"]
        data = {"maker": maker}
        if not item.get("kind") and MAKERS.get(maker):
            data["kind"] = MAKERS[maker]
        try:
            row = self.production.update(item["id"], **data)
        except Exception as exc:
            self._prod_failed(from_number, exc, message_id)
            return True
        ask = not row["ordered_by"]
        session.update(step="staff" if ask else "photos", item=row, at=time.monotonic())
        self._say(from_number, f"נרשם אצל *{maker}* ✅\n\n{_ASK_STAFF if ask else _ASK_PHOTOS}", message_id)
        return True

    def _prod_staff(self, from_number: str, session: dict, text: str, message_id: str) -> bool:
        who = STAFF[int(text) - 1] if text in ("1", "2", "3") else text
        if who not in STAFF:
            if not text.isdigit():
                return False
            self._say(from_number, _ASK_STAFF, message_id)
            return True
        try:
            row = self.production.update(session["item"]["id"], ordered_by=who)
        except Exception as exc:
            self._prod_failed(from_number, exc, message_id)
            return True
        session.update(step="photos", item=row, at=time.monotonic())
        self._say(from_number, f"נרשם: ביצוע {who} ✅\n{_ASK_PHOTOS}", message_id)
        return True

    def _prod_picked(self, from_number: str, session: dict, text: str, message_id: str) -> bool:
        from src.whatsapp.owner_commands import parse_picks
        items = session["items"]
        picks = parse_picks(text, len(items))
        if picks is None:
            self._prod_close(from_number)
            return False
        if not picks or not all(1 <= n <= len(items) for n in picks):
            self._say(from_number, f"אפשר לבחור מספרים בין 1 ל-{len(items)}, או *ביטול*. לא שיניתי כלום.", message_id)
            return True
        self._prod_close(from_number)
        self._prod_apply(from_number, [items[n - 1] for n in picks], session["to"], message_id)
        return True

    # ── photos ───────────────────────────────────────────────

    def _handle_production_photo(self, from_number: str, caption: str, image: bytes, mime: str,
                                 message_id: str) -> bool:
        """A photo for a production item. False → an ordinary product photo."""
        caption = _BIDI_RE.sub("", caption or "").strip()
        session = self._prod_session(from_number)
        named, note = _PHOTO_RE.match(caption), is_note(caption)
        waiting = session if session and session["step"] in ("maker", "staff", "photos") and caption in ("", "מוצר", *_SWATCHES) else None
        if not (named or note or waiting):
            if session:         # a photo about something else ends the conversation
                self._prod_close(from_number)
            return False
        if not self._may_see_orders(from_number, message_id):
            return True
        try:
            if note:
                item, part = self._prod_add(from_number, caption, message_id), ""
                if not item:
                    return True
                current = self._prod_session(from_number)
                if current:
                    current["photos"].append("photo_id")
            elif named:
                words = (named["rest"] or "").split()
                part = next((w for w in words if w in _SWATCHES), "")
                rest = " ".join(w for w in words if w not in ("מוצר", *_SWATCHES))
                items = self._prod_find(f"{named['number']} {rest}".strip(), "work,here")
                if len(items) != 1:
                    self._say(from_number, "לא שמרתי את התמונה. " + (
                        "יש כמה פריטים פתוחים, אז צריך להוסיף לכיתוב את שם המוצר, למשל "
                        f"`ייצור {named['number']} {items[0]['product'].split()[-1]}`:\n"
                        + "\n".join(f"• {_name(i)} · {_who(i)}" for i in items[:10])
                        if items else f"לא מצאתי פריט פתוח בהזמנה {named['number']}."), message_id)
                    return True
                item = items[0]
            else:
                item = session["item"]
                with self._choices_lock:    # two photos sent together arrive in parallel
                    part = caption if caption in _SWATCHES else ""
                    if caption == "" and "photo_id" in session["photos"]:
                        part = "חומר" if item.get("kind") == "נגרות" else "בד"
                    session["photos"].append(part or "photo_id")
                    session["at"] = time.monotonic()
        except Exception as exc:
            self._prod_failed(from_number, exc, message_id)
            return True
        label = f"תמונת ה{part}" if part else "תמונת המוצר"
        try:
            ext = "png" if "png" in mime else "jpg"
            media = self.wc_client.upload_media(image, f"production-{uuid.uuid4().hex}.{ext}", mime)
        except Exception as exc:
            logger.error(f"[production] photo upload failed: {exc}")
            media = None
        try:
            if media:
                self.production.update(item["id"], **(
                    {"fabric_photo_id": media, "swatch_label": part} if part else {"photo_id": media}))
        except Exception as exc:
            logger.error(f"[production] photo not linked: {exc}")
            media = None
        self._say(from_number, f"📷 {label} נשמרה: {_name(item)} · {_who(item)}" if media else
                  f"⚠️ {label} לא נשמרה, כנראה כי האתר חוסם העלאת תמונות מהבוט. "
                  "פרטי ההזמנה שמורים, ואפשר להוסיף את התמונה בממשק באתר.", message_id)
        return True

    # ── the morning message ──────────────────────────────────

    def send_production_morning(self) -> bool:
        """WhatsApp delivers free text only within 24h of the owner's last message.
        With PRODUCTION_TEMPLATE set (an approved template with 3 body parameters:
        items in work by maker, how many are late, how many wait for delivery) a
        short version always arrives, and `בעבודה` brings the full list."""
        from src.whatsapp.owner_commands import now_il, owner_numbers
        owners = owner_numbers()
        if not owners:
            return False
        today = now_il().date()
        items = self.production.find(status="open")
        work, here = ([i for i in items if i["status"] == s] for s in ("work", "here"))
        if not work and not here:
            return True
        template = os.getenv("PRODUCTION_TEMPLATE", "").strip()
        if template:
            makers = ", ".join(f"{m or 'ללא יצרן'} {len(x)}" for m, x in _groups(work, "maker").items()) or "אין"
            late = sum(1 for i in work if i.get("due") and i["due"] < today.isoformat())
            return bool(self.wa.send_template(owners[0], template, "he", [makers, str(late), str(len(here))]))
        return bool(self._say_long(owners[0], "\n".join([
            "בוקר טוב, זה מצב הייצור האישי", "", open_text(items, today)])))
