/* מעקב ייצור אישי: the page. Same data as the WhatsApp bot (smadar/v1/production). */
(() => {
'use strict';
const CFG = window.SMADAR, $ = s => document.querySelector(s), app = $('#app');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt() + ';');
const MAKERS = {'גלל': 'ריפוד', 'עמיד': 'נגרות', 'אסי': ''};
const STAFF = ['סמדר', 'יגל', 'הראל'];
const VIEWS = {work: ['בעבודה', 'אצל היצרנים'], here: ['הגיע, לא סופק', 'מחכה אצלנו במחסן'],
  orders: ['הזמנות עם חוסרים', 'לא כל הפריטים הגיעו'], done: ['סופק', 'חיפוש בארכיון']};
const TAG = {work: 'בעבודה', here: 'הגיע למחסן', done: 'סופק'};
let items = [], archive = [], view = 'work', timer;

// ── server ──────────────────────────────────────────────────
async function call(url, opt = {}) {
  let res;
  try {
    res = await fetch(url, {credentials: 'same-origin', ...opt, headers: {'X-WP-Nonce': CFG.nonce, ...(opt.headers || {})}});
  } catch (e) { throw new Error('אין חיבור לאתר. בדקו את האינטרנט ונסו שוב.'); }
  if (res.ok) return res.json();
  const err = await res.json().catch(() => ({}));
  if (err.code === 'rest_cookie_invalid_nonce' || res.status === 401) throw new Error('פג תוקף הכניסה. רעננו את הדף והתחברו שוב.');
  throw new Error('הפעולה לא נשמרה (שגיאה ' + res.status + '). נסו שוב.');
}
const url = params => CFG.api + (CFG.api.includes('?') ? '&' : '?') + new URLSearchParams(params);
const save = (id, data) => call(CFG.api.replace(/\/production(?=$|&)/, '/production' + (id ? '/' + id : '')),
  {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)});
async function load() {
  items = await call(url({status: 'open'}));
  draw();
}
async function loadArchive() {
  archive = await call(url({status: 'done', q: $('#q').value.trim(), limit: 60}));
  if (view === 'done') draw();
}

// ── photos: phone pictures are huge, so shrink before the upload ────
async function shrink(file) {
  const u = URL.createObjectURL(file);
  try {
    const img = await image(u), k = Math.min(1, 1600 / Math.max(img.width, img.height));
    const c = document.createElement('canvas');
    c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
    c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
    return await new Promise(r => c.toBlob(r, 'image/jpeg', .86));
  } finally { URL.revokeObjectURL(u); }
}
const image = src => new Promise((ok, no) => {
  const i = new Image(); i.onload = () => ok(i); i.onerror = () => no(new Error('התמונה לא נטענה')); i.src = src;
});
async function upload(file) {
  let blob;
  try { blob = await shrink(file); } catch (e) { throw new Error('לא הצלחתי לקרוא את התמונה. נסו קובץ JPG או PNG.'); }
  const name = 'production-' + uid() + '.jpg';
  return (await call(CFG.media, {method: 'POST', body: blob,
    headers: {'Content-Type': 'image/jpeg', 'Content-Disposition': 'attachment; filename="' + name + '"'}})).id;
}
const uid = () => Array.from(crypto.getRandomValues(new Uint8Array(12)), b => b.toString(16).padStart(2, '0')).join('');

// '20/12' → ISO. Without a year: the last such day for an order, the next one for a deadline.
function toDate(t, ahead) {
  const [d, m, y] = t.split(/[./]/).map(Number), now = today();
  const iso = Y => { const x = new Date(Date.UTC(Y, m - 1, d)); return x.getUTCMonth() === m - 1 && x.getUTCDate() === d ? x.toISOString().slice(0, 10) : ''; };
  if (!d || !m) return '';
  if (y) return iso(y < 100 ? 2000 + y : y);
  const Y = +now.slice(0, 4), a = iso(Y);
  return ahead ? (a >= now ? a : iso(Y + 1)) : (a <= now ? a : iso(Y - 1));
}

// ── the note, as it is written today in the phone's notes ───────
function parse(text) {
  const o = {}, rest = []; let m, dt;
  for (const l of text.replace(/[\u200e\u200f\u202a-\u202e\u2066-\u2069]/g, '').split('\n').map(x => x.replace(/^[•*\-\s]+/, '').trim()).filter(Boolean)) {
    if (/^ייצור(?:\s+חדש)?$/.test(l)) continue;
    if (!o.order_no && (m = l.match(/^(?:ייצור\s+)?(?:הזמנה)?\s*(?:מס(?:פר|['׳])?)?\s*[:#]?\s*(\d{4,10})$/))) o.order_no = m[1];
    else if (m = l.match(/^כמות\s+(?:בד|חומר)\s*[:\-]?\s*(.+)/)) o.material_qty = m[1];
    else if (m = l.match(/^בד(?:\s*[:\-]\s*|\s+)(.+)/)) { o.material = m[1]; o.kind = 'ריפוד'; }
    else if (m = l.match(/^חומר(?:\s*[:\-]\s*|\s+)(.+)/)) o.material = m[1];
    else if (o.customer && o.product && !o.material && /^(עץ|פורניר|פורמייקה|פורמיקה|סנדוויץ)(?=\s|$)/.test(l)) { o.material = l; o.kind = 'נגרות'; }
    else if (m = l.match(/^(?:צבע\s+)?רגל(?:יים|י)?(?:\s*[:\-]\s*|\s+)(.+)/)) o.leg = m[1];
    else if (m = l.match(/^(?:מחיר\s+)?(?:עלות|יצרן)\s*[:\-]?\s*(\d[\d,]*(?:\.\d{1,2})?)\s*(?:₪|ש["״]ח|שח)?$/)) o.cost = m[1].replace(/,/g, '');
    else if (m = l.match(/^(?:הערה\s+|הערות\s+)?ליצרן\s*[:\-]\s*(.+)/)) o.maker_notes = [o.maker_notes, m[1]].filter(Boolean).join('\n');
    else if (m = l.match(/^(?:יצרן|אצל)(?:\s*[:\-]\s*|\s+)(.+)/)) o.maker = m[1];
    else if (m = l.match(/^עיר(?:\s*[:\-]\s*|\s+)(.+)/)) o.city = m[1];
    else if (m = l.match(/^טל(?:פון|')?(?:\s*[:\-]\s*|\s+)([\d\-+ ]{7,})$/)) o.phone = m[1];
    else if (m = l.match(/^(?:לקוח(?:ה)?|שם)(?:\s*[:\-]\s*|\s+)(.+)/)) o.customer = m[1];
    else if ((m = l.match(/^(?:תאריך(?:\s+הזמנה)?|הוזמן)(?:\s+ב)?[\s:\-]*([\d./]+)$/)) && (dt = toDate(m[1], false))) o.order_date = dt;
    else if ((m = l.match(/^(?:עד|צפוי|אספקה)(?:\s+ל)?[\s:\-]*([\d./]+)$/)) && (dt = toDate(m[1], true))) o.due = dt;
    else if ((m = l.match(/^(?:(?:ביצע(?:ה)?|הזמין|הזמינה|מוכר(?:ת)?)[\s:\-]+)?(\S+)$/)) && STAFF.includes(m[1]) && (o.customer || m[0] !== m[1])) o.ordered_by = m[1];
    else if (!o.customer && !/^\d+\s/.test(l)) o.customer = l;
    else if (!o.product) { m = l.match(/^(\d{1,3})\s+(.+)/); o.qty = m ? m[1] : '1'; o.product = m ? m[2] : l; }
    else rest.push(l);
  }
  if (o.maker && !o.kind) o.kind = MAKERS[o.maker] || '';
  if (rest.length) o.notes = rest.join('\n');
  return o;
}

// ── lists ──────────────────────────────────────────────────
const today = () => { const d = new Date(); return new Date(d - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10); };
const day = s => s ? s.slice(8, 10) + '/' + s.slice(5, 7) : '';
const late = i => i.status === 'work' && i.due && i.due < today();
const group = (a, key) => a.reduce((m, x) => m.set(key(x), [...(m.get(key(x)) || []), x]), new Map());
const orderKey = i => i.grp;
const missing = i => items.filter(x => orderKey(x) === orderKey(i) && x.status === 'work');
const name = i => (i.qty && i.qty !== '1' ? i.qty + ' ' : '') + i.product;
const money = n => n.toLocaleString('he-IL', {maximumFractionDigits: 2}) + ' ₪';
const count_of = i => /^\d+$/.test(i.qty) && +i.qty > 0 ? +i.qty : 1;
const total = i => +i.cost * count_of(i);
const price = i => !+i.cost ? '' : count_of(i) > 1 ? `${money(+i.cost)} ליחידה, סה״כ ${money(total(i))}` : money(+i.cost);
const partial = () => [...group(items, orderKey).values()].filter(a => a.length > 1 && a.some(i => i.status === 'work'));
const matches = q => { const w = q.split(/\s+/).filter(Boolean);
  return i => { const t = [i.order_no, i.customer, i.phone, i.city, i.product, i.maker, i.material, i.leg, i.ordered_by].join(' '); return w.every(x => t.includes(x)); }; };

function card(i) {
  const pic = (u, thumb, alt) => u ? `<a href="${esc(u)}" target="_blank" rel="noopener" title="${esc(alt)}"><img class="pic" loading="lazy" src="${esc(thumb || u)}" alt="${esc(alt)}"></a>` : '';
  const left = i.status === 'here' ? missing(i) : [];
  const b = (s, label, main) => `<button ${main ? 'class="main"' : ''} data-id="${i.id}" data-status="${s}">${label}</button>`;
  return `<article class="card"><div class="pics">${pic(i.photo_url, i.photo_thumb, 'המוצר') || '<div class="pic nopic">אין תמונה</div>'}<div class="mini">${i.swatches.map(x => pic(x.url, x.thumb, x.label)).join('')}</div></div>
<div><h3>${esc(name(i))} <span class="tag ${i.status}">${TAG[i.status] || ''}</span></h3>
<div class="sub">${[`הזמנה ${esc(i.order_no)}`, esc(i.customer), esc(i.city)].filter(Boolean).join(' · ')}</div>
<div class="spec">${[esc(i.kind), i.maker ? 'אצל ' + esc(i.maker) : '<span class="late">לא נבחר יצרן</span>'].filter(Boolean).join(' ')}${i.material || i.material_qty ? ` · ${i.kind === 'נגרות' ? 'חומר' : 'בד'}: ${esc([i.material, i.material_qty].filter(Boolean).join(', '))}` : ''}${i.leg ? ' · רגל: ' + esc(i.leg) : ''}</div>
${i.notes ? `<div class="spec notes">${esc(i.notes)}</div>` : ''}
${i.maker_notes ? `<div class="spec inner"><b>ליצרן בלבד:</b> ${esc(i.maker_notes)}</div>` : ''}
${price(i) ? `<div class="spec">עלות: ${price(i)}</div>` : ''}
<div class="spec">הוזמן ${day(i.order_date)}${i.ordered_by ? ' · ביצוע: ' + esc(i.ordered_by) : ''}${i.changed_at ? ' · שונה ' + day(i.changed_at) : ''}</div>
<div class="spec">${i.status === 'done' ? 'סופק ' + day(i.delivered_at) : i.status === 'here' ? 'הגיע ' + day(i.arrived_at) : (i.sent_at ? 'ההזמנה הופקה ליצרן ' + day(i.sent_at) : '') + (i.due ? `${i.sent_at ? ' · ' : ''}<span class="${late(i) ? 'late' : ''}">${late(i) ? 'באיחור, היה צפוי' : 'צפוי'} ${day(i.due)}</span>` : '')}</div>
<div class="links"><button class="link" data-edit="${i.id}">עריכה</button><button class="link" data-copy="${i.id}">שכפול</button><button class="link" data-remove="${i.id}">מחיקה</button></div></div>
<div class="act">${i.status === 'work' ? b('here', 'הגיע למחסן', 1) + `<button data-sheet="${i.id}">עותק ליצרן</button>` : i.status === 'here' ? b('done', 'סופק ללקוח', 1) + b('work', 'עוד לא הגיע') : b('here', 'החזרה למחסן')}<button data-client="${i.id}">עותק ללקוח</button></div>
${i.status === 'here' ? `<div class="miss">${left.length ? 'חסר בהזמנה: ' + left.map(x => esc(name(x)) + (x.maker ? ' (' + esc(x.maker) + ')' : '')).join(', ') : '<span class="ok">כל הפריטים הגיעו, אפשר לתאם אספקה</span>'}</div>` : ''}</article>`;
}
function draw() {
  const hit = matches($('#q').value.trim());
  const n = {work: items.filter(i => i.status === 'work').length, here: items.filter(i => i.status === 'here').length, orders: partial().length, done: ''};
  $('nav').innerHTML = Object.entries(VIEWS).map(([k, v]) => `<button data-view="${k}" aria-pressed="${k === view}"><b>${n[k] === '' ? '&#128269;&#65038;' : n[k]}</b>${v[0]}<br><span class="sub">${v[1]}</span></button>`).join('');
  const count = a => a.length === 1 ? 'פריט אחד' : a.length + ' פריטים';
  const order = a => `הזמנה ${esc(a[0].order_no)} · ${esc(a[0].customer)}`;
  let h = '';
  if (view === 'orders') {
    for (const a of partial()) if (a.some(hit)) h += `<h2>${order(a)} <small>הגיעו ${a.filter(i => i.status !== 'work').length} מתוך ${a.length}</small></h2>` + a.map(card).join('');
  } else {
    const a = view === 'done' ? archive : items.filter(i => i.status === view && hit(i));
    for (const [k, b] of group(a, view === 'work' ? i => i.maker : orderKey)) h += `<h2>${view === 'work' ? esc(k || 'לא נבחר יצרן') : order(b)} <small>${count(b)}</small>${view === 'work' && k ? ` <button data-summary="${esc(k)}">דף סיכום ליצרן</button>` : ''}</h2>` + b.map(card).join('');
  }
  $('main').innerHTML = h || `<div class="empty">${$('#q').value ? 'לא נמצאו פריטים מתאימים.' : 'אין כאן פריטים כרגע.'}</div>`;
}
function fail(e, where = '#error') { const box = $(where); box.textContent = e.message; box.hidden = false; box.scrollIntoView({block: 'nearest'}); }

// ── add / edit form ───────────────────────────────────────────
const FIELDS = [['order_no', 'מספר הזמנה', 'required inputmode="numeric" pattern="[0-9]{4,10}" title="4 עד 10 ספרות"'], ['customer', 'שם לקוח', 'required'], ['city', 'עיר', ''], ['phone', 'טלפון', 'inputmode="tel" dir="ltr"'],
  ['product', 'מוצר', 'required'], ['qty', 'כמות', 'inputmode="numeric"'], ['maker', 'יצרן', 'required list="makers" autocomplete="off"'], ['kind', 'סוג עבודה', ['', 'ריפוד', 'נגרות']],
  ['material', 'בד או חומר, וצבע', ''], ['material_qty', 'כמות בד או חומר', ''], ['leg', 'צבע רגל', ''], ['cost', 'מחיר עלות ליחידה (₪)', 'inputmode="decimal" pattern="[0-9]{1,8}([.][0-9]{1,2})?" title="מספר בלבד, למשל 350"'], ['ordered_by', 'מי ביצע את ההזמנה', ['', ...STAFF], 'required'], ['order_date', 'תאריך ההזמנה המקורית', 'type="date" required'], ['due', 'תאריך צפוי', 'type="date"']];
const dlg = document.createElement('dialog');
const LABELS = ['בד', 'חומר', 'פלטה', 'רגל', 'זכוכית', 'ריפוד', 'פרט נוסף'];
let editing = null, token = '', base = {}, swatches = [];
function form(item, start = {}) {
  editing = item; token = uid();
  const v = base = item || {qty: '1', order_date: today(), ...start};
  swatches = (v.swatches || []).map(x => ({...x}));
  const makers = [...new Set([...Object.keys(MAKERS), ...items.map(i => i.maker)])].filter(Boolean);
  const file = (n, label) => `<div class="photo" data-photo="${n}" data-had="${v[n + '_url'] ? 1 : ''}"><label>${label}<input type="file" name="${n}" accept="image/*"></label><div class="has" ${v[n + '_url'] ? '' : 'hidden'}><img class="now" src="${esc(v[n + '_url'])}" alt="${label}"><button type="button" data-drop="${n}">מחיקת התמונה</button></div></div>`;
  dlg.innerHTML = `<form><h2>${item ? 'עריכת פריט' : start.copied ? 'שכפול: ' + esc(name(v)) : start.grp ? 'מוצר נוסף באותה הזמנה' : 'פריט חדש'}</h2>
${start.copied ? '<p class="sub">כל הפרטים והתמונות הועתקו, חוץ מהיצרן, המחיר וההערות ליצרן. משנים מה שצריך ושומרים.</p>' : ''}${item || start.grp || start.copied ? '' : '<label>הדבקת הפתק<textarea id="note" rows="5" placeholder="מדביקים כאן את ההזמנה מהפתקים, והשדות מתמלאים לבד"></textarea></label><p class="sub">כדאי לעבור על השדות לפני השמירה.</p>'}
<div class="grid">${FIELDS.map(([k, l, a, req = '']) => `<label>${l}${Array.isArray(a) ? `<select name="${k}" ${req}>${[...new Set([...a, v[k] || ''])].map(x => `<option value="${x}" ${x === (v[k] || '') ? 'selected' : ''}>${x || (req ? 'בחירה...' : 'לא צוין')}</option>`).join('')}</select>` : `<input name="${k}" value="${esc(v[k])}" ${a}>`}</label>`).join('')}
<label class="full">מידות והערות (מופיע גם בעותק ללקוח)<textarea name="notes" rows="3">${esc(v.notes)}</textarea></label>
<label class="full inner">הערות ליצרן בלבד (לא מופיע בעותק ללקוח)<textarea name="maker_notes" rows="2">${esc(v.maker_notes)}</textarea></label>${file('photo', 'תמונת המוצר')}
<div class="full"><label>תמונות של בד, חומר ורגל (אפשר כמה)<input type="file" id="addsw" accept="image/*" multiple></label><div id="swatches"></div></div></div>
<datalist id="labels">${LABELS.map(m => `<option value="${m}">`).join('')}</datalist>
<datalist id="makers">${makers.map(m => `<option value="${esc(m)}">`).join('')}</datalist><div id="same"></div><div id="ferror" class="error" role="alert" hidden></div>
<div class="row"><button class="main" value="sheet">${item ? 'שמירה והפקת הזמנה' : 'שמירה והפקת הזמנה ליצרן'}</button><button value="save">שמירה</button>${item ? '' : '<button value="more">שמירה ומוצר נוסף</button>'}<button type="button" data-close>סגירה</button>${item ? '<button type="button" class="link" data-remove="${item.id}">מחיקה</button>' : ''}</div></form>`;
  dlg.dataset.grp = start.copied ? '' : start.grp || '';
  drawSwatches();
  if (start.copied) sameOrder();
  if (!dlg.open) dlg.showModal();
  dlg.scrollTop = 0;
}
function copy(i) {      // same customer, usually another maker: the glass at one, the leg at the other
  const {id, uid, grp, status, sent_at, changed_at, arrived_at, delivered_at, created_at, updated_at, maker, cost, maker_notes, ...rest} = i;
  form(null, {...rest, copied: 1});
}
function drawSwatches() {
  $('#swatches').innerHTML = swatches.map((x, n) => `<div class="has"><img class="now" src="${esc(x.thumb || x.url)}" alt="${esc(x.label)}"><input data-label="${n}" list="labels" maxlength="60" aria-label="מה בתמונה" placeholder="מה בתמונה? למשל רגל" value="${esc(x.label)}"><button type="button" data-unswatch="${n}">מחיקה</button></div>`).join('');
}
function sameOrder() {      // the number is only the end of a phone, so ask before joining
  if (editing || dlg.dataset.grp) return;
  const f = dlg.querySelector('form').elements, open = items.filter(i => i.order_no === f.order_no.value.trim());
  const box = $('#same');
  if (!open.length) { box.innerHTML = ''; return; }
  const words = f.customer.value.trim().split(/\s+/).filter(Boolean), same = !words.length || open.some(i => words.some(w => i.customer.split(/\s+/).includes(w)));
  const pick = open.find(i => words.some(w => i.customer.split(/\s+/).includes(w))) || open[0];
  box.innerHTML = `<label class="check"><input type="checkbox" id="join" value="${esc(pick.grp)}" ${same ? 'checked' : ''}><span>לצרף להזמנה הפתוחה של ${esc(pick.customer)}: ${missingNames(pick)}</span></label>`;
}
const missingNames = p => esc(items.filter(i => orderKey(i) === orderKey(p)).map(name).join(', '));
async function lookup() {   // fill customer details from the shop's orders
  const f = dlg.querySelector('form')?.elements; if (!f || editing || !/^\d{4,10}$/.test(f.order_no.value)) return;
  const no = f.order_no.value;
  const found = await call(CFG.api.replace(/\/production(?=$|&)/, '/production/lookup') + (CFG.api.includes('?') ? '&' : '?') + 'order_no=' + no).catch(() => []);
  if (!f.order_no.isConnected || f.order_no.value !== no) return;
  const typed = f.customer.value.trim().split(/\s+/).filter(Boolean);
  const fit = found.filter(c => !typed.length || typed.some(w => c.customer.split(/\s+/).includes(w)));
  if (fit.length !== 1) return;
  for (const k of ['customer', 'city', 'phone']) if (!f[k].value) f[k].value = fit[0][k] || '';
}
dlg.addEventListener('input', e => {
  const f = dlg.querySelector('form')?.elements; if (!f) return;
  if (e.target.dataset.label) { swatches[e.target.dataset.label].label = e.target.value; return; }
  if (e.target.id === 'note') { const o = parse(e.target.value); for (const k in o) if (f[k]) f[k].value = o[k]; }
  if (e.target.name === 'maker' && MAKERS[e.target.value] && !f.kind.value) f.kind.value = MAKERS[e.target.value];
  if (['note', ''].includes(e.target.id) && (e.target.id === 'note' || ['order_no', 'customer'].includes(e.target.name))) {
    sameOrder(); clearTimeout(timer); timer = setTimeout(lookup, 500);
  }
});
dlg.addEventListener('submit', async e => {
  e.preventDefault();
  const f = e.target, next = e.submitter?.value || 'save', buttons = f.querySelectorAll('button'), was = editing;
  $('#ferror').hidden = true; buttons.forEach(b => b.disabled = true);
  try {
    const data = {};
    for (const [k] of FIELDS) data[k] = f.elements[k].value.trim();
    data.notes = f.elements.notes.value.trim();
    data.maker_notes = f.elements.maker_notes.value.trim();
    const input = f.elements.photo, pick = input.files[0];
    if (pick) { input.dataset.done ||= await upload(pick); data.photo_id = +input.dataset.done; }
    else if (input.closest('.photo').dataset.dropped) data.photo_id = 0;
    else if (!was && base.photo_id) data.photo_id = base.photo_id;
    for (const x of swatches) x.id ||= await upload(x.file);
    const list = a => a.map(x => ({id: x.id, label: x.label.trim()}));
    if (JSON.stringify(list(swatches)) !== JSON.stringify(list(was?.swatches || []))) data.swatches = list(swatches);
    if (!was) { data.uid = 'web-' + token; data.grp = dlg.dataset.grp || ($('#join')?.checked ? $('#join').value : '') || token; }
    const row = await save(was?.id, data);
    await load();
    if (view === 'done') loadArchive();
    if (next === 'sheet') await sheet(row);
    else if (next === 'more') form(null, {order_no: row.order_no, customer: row.customer, city: row.city, phone: row.phone, grp: row.grp, ordered_by: row.ordered_by, order_date: row.order_date});
    else dlg.close();
  } catch (err) { if (f.isConnected) fail(err, '#ferror'); else fail(err); }
  buttons.forEach(b => b.disabled = false);
});
dlg.addEventListener('change', e => {      // show the chosen picture, so a wrong one is noticed before saving
  const t = e.target; if (t.type !== 'file') return;
  if (t.id === 'addsw') {
    const wood = dlg.querySelector('form').elements.kind.value === 'נגרות';
    for (const file of t.files) if (swatches.length < 12) {
      const label = [wood ? 'חומר' : 'בד', 'רגל'].find(x => !swatches.some(y => y.label === x)) || '';
      swatches.push({file, label, url: URL.createObjectURL(file)});
    }
    t.value = ''; drawSwatches(); return;
  }
  delete t.dataset.done;
  const box = t.closest('.photo'), f = t.files[0];
  if (f) { box.querySelector('.now').src = URL.createObjectURL(f); box.querySelector('.has').hidden = false; }
  else if (!box.dataset.had || box.dataset.dropped) box.querySelector('.has').hidden = true;
  else box.querySelector('.now').src = base[t.name + '_url'];
});
function drop(n) {
  const box = dlg.querySelector(`[data-photo="${n}"]`), input = box.querySelector('input');
  input.value = ''; delete input.dataset.done;
  box.dataset.dropped = box.dataset.had; box.querySelector('.has').hidden = true;
}

// ── the order sheet: always ONE A4 page with the details and all the photos ──
// Two copies. The customer's has no cost and no notes for the maker. Neither shows the maker's name,
// who took the order, the due date, the phone or that the order was changed.
const PAGE = [1240, 1754], EDGE = 64, GREY = '#6d685f';
const full = s => s.slice(0, 10).split('-').reverse().join('/');
function blank() {
  const c = document.createElement('canvas'), x = c.getContext('2d');
  [c.width, c.height] = PAGE;
  x.fillStyle = '#fff'; x.fillRect(0, 0, ...PAGE);
  x.direction = 'rtl'; x.textAlign = 'right'; x.textBaseline = 'top';
  return [c, x];
}
const font = (x, size, bold) => { x.font = `${bold ? 700 : 400} ${size}px Arial, sans-serif`; };
const jpeg = c => new Promise(r => c.toBlob(r, 'image/jpeg', .92));
function wrap(x, text, width) {
  const out = [], fits = t => x.measureText(t).width <= width;
  for (const para of text.split('\n')) {
    let line = '';
    for (let w of para.split(' ')) {
      if (line && !fits(line + ' ' + w)) { out.push(line); line = ''; }
      while (!fits(w)) { let n = w.length; while (n > 1 && !fits(w.slice(0, n))) n--; out.push(w.slice(0, n)); w = w.slice(n); }
      line = line ? line + ' ' + w : w;
    }
    out.push(line);
  }
  return out;
}
// Fetched as data, so the picture may be exported again.
async function picture(u) {
  const r = await fetch(u); if (!r.ok) throw new Error('photo');
  return image(URL.createObjectURL(await r.blob()));
}
const fit = (img, w, h) => { const f = Math.min(w / img.width, h / img.height); return [img.width * f, img.height * f]; };
const CAPTION = 42;
/** Places for the pictures in a box, in the grid that shows them largest. */
function grid(pics, bx, by, bw, bh, gap = 24) {
  let best = {area: -1};
  for (let cols = 1; cols <= pics.length; cols++) {
    const rows = Math.ceil(pics.length / cols), w = (bw - gap * (cols - 1)) / cols, h = (bh - gap * (rows - 1)) / rows - CAPTION;
    if (w < 1 || h < 1) continue;
    const put = pics.map((p, n) => {
      const [iw, ih] = fit(p.img, w, h), cx = bx + bw - (n % cols + 1) * w - (n % cols) * gap;     // from the right
      return {...p, x: cx + (w - iw) / 2, y: by + Math.floor(n / cols) * (h + CAPTION + gap), w: iw, h: ih, mid: cx + w / 2, room: w};
    });
    const area = put.reduce((t, p) => t + p.w * p.h, 0);
    if (area > best.area) best = {area, put};
  }
  return best;
}
async function draw_sheet(i, forMaker) {
  const [W, H] = PAGE, P = EDGE, [c, x] = blank();
  let lost = 0;
  const load1 = async (u, label) => { try { return {img: await picture(u), label}; } catch (e) { lost++; } };
  const main = i.photo_url ? await load1(i.photo_url, '') : null, extra = [];
  for (const s of i.swatches) { const p = await load1(s.url, s.label); if (p) extra.push(p); }
  const wood = i.kind === 'נגרות';
  const rows = [forMaker && ['עותק ליצרן', 30, 1, GREY], ['הזמנה מספר ' + i.order_no, 64, 1], [[i.customer, i.city].filter(Boolean).join(', '), 42, 1],
    ['הוזמן ' + full(i.order_date), 34, 0, GREY], 'line',
    [name(i), 54, 1], i.material && [(wood ? 'חומר: ' : 'בד: ') + i.material, 44, 0], i.material_qty && [(wood ? 'כמות חומר: ' : 'כמות בד: ') + i.material_qty, 44, 0],
    i.leg && ['רגל: ' + i.leg, 44, 1], i.notes && [i.notes, 40, 0],
    forMaker && i.maker_notes && ['הערות ליצרן: ' + i.maker_notes, 40, 1], forMaker && price(i) && ['מחיר: ' + price(i), 44, 1]].filter(r => r && r[0]);
  // Long notes make the letters smaller, so the text never pushes a photo off the page.
  const write = (k, paint) => {
    let y = P;
    for (const r of rows) {
      if (r === 'line') { if (paint) { x.fillStyle = '#2f4a3e'; x.fillRect(P, y + 10, W - 2 * P, 5); } y += 34; continue; }
      const size = r[1] * k; font(x, size, r[2]); x.fillStyle = r[3] || '#23211e';
      for (const t of wrap(x, r[0], W - 2 * P)) { if (paint) x.fillText(t, W - P, y); y += size * 1.36; }
    }
    return y;
  };
  let k = 1; const room = main || extra.length ? H * .56 : H - 2 * P;
  while (write(k, false) > room && k > .3) k -= .04;
  const top = write(k, true) + 20, bw = W - 2 * P, bh = H - top - 70, gap = 24;
  let best = {area: -1};
  const offer = (...parts) => { const area = parts.reduce((t, p) => t + p.area, 0); if (area > best.area) best = {area, put: parts.flatMap(p => p.put || [])}; };
  if (main && extra.length) for (const f of [.5, .6]) {       // beside each other or one above the other: whichever is larger
    offer(grid([main], P + bw * (1 - f) + gap, top, bw * f - gap, bh), grid(extra, P, top, bw * (1 - f), bh));
    offer(grid([main], P, top, bw, bh * f), grid(extra, P, top + bh * f, bw, bh * (1 - f)));
  } else if (main || extra.length) offer(grid(main ? [main] : extra, P, top, bw, bh));
  x.textAlign = 'center';
  for (const p of best.put || []) {
    x.drawImage(p.img, p.x, p.y, p.w, p.h);
    if (!p.label) continue;
    let size = 30; font(x, size, 1); while (x.measureText(p.label).width > p.room && size > 12) font(x, --size, 1);
    x.fillStyle = '#23211e'; x.fillText(p.label, p.mid, p.y + p.h + 6);
  }
  x.textAlign = 'right'; font(x, 28); x.fillStyle = GREY; x.fillText(CFG.store, W - P, H - 50);
  return {blobs: [await jpeg(c)], lost};
}
// ── one maker's open orders that have not arrived, on as many A4 pages as needed ──
async function draw_summary(maker, prices) {
  const [W, H] = PAGE, P = EDGE, PIC = 200, MINI = 116, bottom = H - 90;
  const list = items.filter(i => i.status === 'work' && i.maker === maker).sort((a, b) => a.order_date.localeCompare(b.order_date) || a.id - b.id);
  const pages = []; let c, x, y, lost = 0;
  const page = () => {
    [c, x] = blank(); pages.push([c, x]); y = P;
    font(x, 46, 1); x.fillStyle = '#23211e'; x.fillText('הזמנות פתוחות: ' + maker, W - P, y);
    font(x, 30); x.fillStyle = GREY; x.textAlign = 'left'; x.fillText(full(today()), P, y + 12); x.textAlign = 'right';
    x.fillStyle = '#2f4a3e'; x.fillRect(P, y + 66, W - 2 * P, 5); y += 90;
  };
  const get = async u => { try { return u ? await picture(u) : null; } catch (e) { lost++; return null; } };
  page();
  for (const i of list) {
    const main = await get(i.photo_thumb), extra = [];
    for (const s of i.swatches.slice(0, 4)) { const img = await get(s.thumb); if (img) extra.push({img, label: s.label}); }
    const cols = Math.ceil(extra.length / 2), side = cols * (MINI + 12), width = W - 2 * P - PIC - 24 - (side ? side + 12 : 0), wood = i.kind === 'נגרות';
    const rows = [[name(i), 36, 1], [[`הזמנה ${i.order_no}`, i.customer, i.city, 'הוזמן ' + full(i.order_date)].filter(Boolean).join(' · '), 27, 0, GREY],
      [[i.material && (wood ? 'חומר: ' : 'בד: ') + i.material, i.material_qty && 'כמות: ' + i.material_qty, i.leg && 'רגל: ' + i.leg].filter(Boolean).join(' · '), 29, 0],
      [i.notes, 27, 0], i.maker_notes && ['הערות ליצרן: ' + i.maker_notes, 27, 1], prices && price(i) && ['מחיר: ' + price(i), 30, 1]].filter(r => r && r[0]);
    const write = (k, at) => {
      let h = 0;
      for (const [t, s, b, color] of rows) { font(x, s * k, b); x.fillStyle = color || '#23211e'; for (const l of wrap(x, t, width)) { if (at !== undefined) x.fillText(l, W - P - PIC - 24, at + h); h += s * k * 1.32; } }
      return h;
    };
    let k = 1; while (write(k) > bottom - P - 100 && k > .3) k -= .04;
    const height = Math.max(write(k), main ? PIC : 0, extra.length > 1 ? 2 * (MINI + 34) : extra.length ? MINI + 34 : 0);
    if (y + height > bottom) page();
    if (main) { const [w, h] = fit(main, PIC, PIC); x.drawImage(main, W - P - PIC + (PIC - w) / 2, y, w, h); }
    write(k, y);
    x.textAlign = 'center';
    extra.forEach(({img, label}, n) => {
      const [w, h] = fit(img, MINI, MINI), left = P + Math.floor(n / 2) * (MINI + 12), at = y + n % 2 * (MINI + 34);
      x.drawImage(img, left + (MINI - w) / 2, at, w, h);
      let size = 21; font(x, size); while (x.measureText(label).width > MINI && size > 9) font(x, --size); x.fillStyle = '#23211e'; x.fillText(label, left + MINI / 2, at + h + 3);
    });
    x.textAlign = 'right';
    y += height + 16; x.fillStyle = '#dedad2'; x.fillRect(P, y, W - 2 * P, 2); y += 18;
  }
  const priced = list.filter(i => +i.cost), sum = priced.reduce((t, i) => t + total(i), 0);
  if (y + 60 > bottom) page();
  font(x, 34, 1); x.fillStyle = '#23211e';
  x.fillText((list.length === 1 ? 'פריט אחד' : list.length + ' פריטים') + (prices && sum ? ` · סה״כ ${money(sum)}` + (priced.length < list.length ? ` (${list.length - priced.length} בלי מחיר)` : '') : ''), W - P, y + 8);
  pages.forEach(([, p], n) => { font(p, 26); p.fillStyle = GREY; p.fillText(CFG.store + (pages.length > 1 ? ` · עמוד ${n + 1} מתוך ${pages.length}` : ''), W - P, H - 50); });
  const blobs = []; for (const [cv] of pages) blobs.push(await jpeg(cv));
  return {blobs, lost};
}
// The same pages as an A4 PDF.
async function pdf(jpegs) {
  const enc = new TextEncoder(), parts = [], at = []; let size = 0;
  const add = d => { const u = typeof d === 'string' ? enc.encode(d) : d; parts.push(u); size += u.length; };
  const obj = (n, d) => { at[n] = size; add(`${n} 0 obj\n${d}`); };
  const paint = 'q 595 0 0 842 0 0 cm /I Do Q';
  add('%PDF-1.4\n');
  obj(1, '<</Type/Catalog/Pages 2 0 R>>\nendobj\n');
  obj(2, `<</Type/Pages/Kids[${jpegs.map((_, n) => 3 + n * 3 + ' 0 R').join(' ')}]/Count ${jpegs.length}>>\nendobj\n`);
  for (const [n, blob] of jpegs.entries()) {
    const img = new Uint8Array(await blob.arrayBuffer()), o = 3 + n * 3;
    obj(o, `<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Resources<</XObject<</I ${o + 1} 0 R>>>>/Contents ${o + 2} 0 R>>\nendobj\n`);
    obj(o + 1, `<</Type/XObject/Subtype/Image/Width ${PAGE[0]}/Height ${PAGE[1]}/ColorSpace/DeviceRGB/BitsPerComponent 8/Filter/DCTDecode/Length ${img.length}>>\nstream\n`); add(img); add('\nendstream\nendobj\n');
    obj(o + 2, `<</Length ${paint.length}>>\nstream\n${paint}\nendstream\nendobj\n`);
  }
  const xref = size;
  add(`xref\n0 ${at.length}\n0000000000 65535 f \n` + at.slice(1).map(o => String(o).padStart(10, '0') + ' 00000 n \n').join('') + `trailer\n<</Size ${at.length}/Root 1 0 R>>\nstartxref\n${xref}\n%%EOF`);
  return new Blob(parts, {type: 'application/pdf'});
}
/** Show finished pages and send them: the phone's share menu, or a download on a computer. */
async function show({blobs, lost}, {title, file, note, extra = '', imageFirst, sent}) {
  const doc = await pdf(blobs);
  const files = {pdf: [new File([doc], file + '.pdf', {type: 'application/pdf'})],
    jpg: blobs.map((b, n) => new File([b], file + (blobs.length > 1 ? '-' + (n + 1) : '') + '.jpg', {type: 'image/jpeg'}))};
  const phone = matchMedia('(pointer:coarse)').matches, can = f => phone && !!navigator.canShare?.({files: f});
  const button = (k, share, down) => `<button ${(k === 'jpg') === !!imageFirst ? 'class="main"' : ''} data-out="${k}">${can(files[k]) ? share : down}</button>`;
  const both = [button('pdf', 'שליחה כ-PDF', 'הורדת PDF'), button('jpg', 'שליחה כתמונה', 'הורדת תמונה')];
  dlg.innerHTML = `<h2>${title}</h2>${lost ? '<div class="error">תמונה אחת או יותר לא נטענה ולא מופיעה בדף.</div>' : ''}${extra}
${blobs.map(b => `<img class="sheet" alt="${title}" src="${URL.createObjectURL(b)}">`).join('')}<div id="ferror" class="error" role="alert" hidden></div>
<div class="row">${(imageFirst ? both.reverse() : both).join('')}<button data-close>סגירה</button></div><p class="sub">${note}</p>`;
  if (!dlg.open) dlg.showModal();
  dlg.scrollTop = 0;
  dlg.querySelectorAll('[data-out]').forEach(b => b.addEventListener('click', async () => {
    const f = files[b.dataset.out];
    if (can(f)) { try { await navigator.share({files: f}); } catch (e) { return; } }    // share menu closed → not sent
    else for (const one of f) { const a = document.createElement('a'); a.href = URL.createObjectURL(one); a.download = one.name; a.click(); await new Promise(r => setTimeout(r, 250)); }
    sent?.();
  }));
}
async function sheet(i, forMaker = true) {
  await show(await draw_sheet(i, forMaker), forMaker
    ? {title: 'עותק ליצרן' + (i.maker ? ': ' + esc(i.maker) : ''), file: `order-${i.order_no}-maker`,
      extra: `<div class="copy">ליצרן בלבד: ${[price(i) && 'עם מחיר עלות', i.maker_notes && 'עם הערות ליצרן'].filter(Boolean).join(', ') || 'לא נרשמו מחיר או הערות ליצרן'}. ללקוח שולחים את העותק ללקוח.</div>`,
      note: 'שם היצרן, מי שביצע, תאריך הסיום והטלפון לא מופיעים בדף.', sent: () => save(i.id, {sent: 1}).then(load).catch(e => fail(e, '#ferror'))}
    : {title: 'עותק ללקוח', file: `order-${i.order_no}`, imageFirst: 1,
      note: 'בלי מחיר ובלי ההערות ליצרן. מה שכתוב ב"מידות והערות" כן מופיע.'});
}
async function summary(maker, prices = true) {
  const priced = items.some(i => i.status === 'work' && i.maker === maker && +i.cost);
  await show(await draw_summary(maker, prices), {title: 'דף סיכום: ' + esc(maker), file: 'open-orders-' + today(),
    extra: priced ? `<label class="check"><input type="checkbox" id="prices" ${prices ? 'checked' : ''}><span>להציג מחירי עלות</span></label>` : '',
    note: 'כל מה שבעבודה אצל היצרן ועוד לא הגיע, כולל ההערות ליצרן.'});
  $('#prices')?.addEventListener('change', e => { e.target.disabled = true; summary(maker, e.target.checked).catch(err => fail(err, '#ferror')); });
}

// ── delete an order entered by mistake. The server only hides it, so it can be brought back. ──
async function remove(i) {
  const all = await call(url({grp: i.grp, status: 'work,here,done'})), what = a => a.map(x => `<li>${esc(name(x))}${x.maker ? ' · ' + esc(x.maker) : ''} · ${TAG[x.status]}</li>`).join('');
  dlg.innerHTML = `<h2>מחיקת הזמנה ${esc(i.order_no)} · ${esc(i.customer)}</h2><ul>${what(all)}</ul><div id="ferror" class="error" role="alert" hidden></div>
<div class="row">${all.length > 1 ? `<button data-kill="one">מחיקת "${esc(name(i))}" בלבד</button><button class="danger" data-kill="all">מחיקת כל ההזמנה (${all.length} פריטים)</button>` : '<button class="danger" data-kill="one">מחיקה</button>'}<button data-close>השארה</button></div>`;
  if (!dlg.open) dlg.showModal();
  dlg.querySelectorAll('[data-kill]').forEach(b => b.addEventListener('click', async () => {
    dlg.querySelectorAll('button').forEach(x => x.disabled = true);
    const gone = [];
    try {
      for (const x of b.dataset.kill === 'all' ? all : [i]) { await save(x.id, {status: 'cancelled'}); gone.push(x); }
      dlg.close();
    } catch (e) { dlg.querySelectorAll('button').forEach(x => x.disabled = false); fail(e, '#ferror'); }
    if (gone.length) undo(gone);
    await refresh().catch(fail);
  }));
}
const refresh = async () => { await load(); if (view === 'done') await loadArchive(); };
function undo(gone) {
  const box = $('#undo');
  box.innerHTML = `<span>נמחק: ${esc(gone.map(name).join(', '))}</span><button>שחזור</button>`; box.hidden = false;
  box.querySelector('button').onclick = async e => {
    e.target.disabled = true;
    try { while (gone.length) { await save(gone[0].id, {status: gone[0].status}); gone.shift(); } box.hidden = true; }
    catch (err) { e.target.disabled = false; fail(err); }
    await refresh().catch(fail);
  };
}

// ── start ────────────────────────────────────────────────────
app.innerHTML = `<header><h1>מעקב ייצור אישי</h1><button class="main" id="add">פריט חדש</button></header><nav></nav>
<input id="q" type="search" aria-label="חיפוש" placeholder="חיפוש לפי לקוח, מספר הזמנה, עיר, בד..."><div id="error" class="error" role="alert" hidden></div><div id="undo" class="undo" role="status" hidden></div><main><div class="empty">טוען...</div></main>`;
app.append(dlg);
$('#q').addEventListener('input', () => { if (view === 'done') { clearTimeout(timer); timer = setTimeout(() => loadArchive().catch(fail), 350); } else draw(); });
document.addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b) return;
  const d = b.dataset, find = id => [...items, ...archive].find(i => i.id === +id);
  try {
    $('#error').hidden = true;
    if (b.id === 'add') form();
    if (d.view) { view = d.view; draw(); if (view === 'done') await loadArchive(); }
    if (d.edit) form(find(d.edit));
    if (d.copy) copy(find(d.copy));
    if (d.remove) { b.disabled = true; await remove(find(d.remove)); b.disabled = false; }
    if (d.sheet || d.client) { b.disabled = true; await sheet(find(d.sheet || d.client), !!d.sheet); b.disabled = false; }
    if (d.summary) { b.disabled = true; await summary(d.summary); b.disabled = false; }
    if (d.unswatch) { swatches.splice(d.unswatch, 1); drawSwatches(); }
    if (d.status) { b.disabled = true; await save(d.id, {status: d.status}); await load(); if (view === 'done') await loadArchive(); }
    if (d.drop) drop(d.drop);
    if ('close' in d) dlg.close();
  } catch (err) { b.disabled = false; fail(err, dlg.open && $('#ferror') ? '#ferror' : '#error'); }
});
// Changes made in WhatsApp show up when returning to the page.
document.addEventListener('visibilitychange', () => { if (!document.hidden && !dlg.open) load().catch(fail); });
load().catch(e => { $('main').innerHTML = ''; fail(e); });
})();
