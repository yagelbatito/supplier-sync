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
const stale = i => i.status === 'work' && i.sent_at && i.changed_at > i.sent_at;
const group = (a, key) => a.reduce((m, x) => m.set(key(x), [...(m.get(key(x)) || []), x]), new Map());
const orderKey = i => i.grp;
const missing = i => items.filter(x => orderKey(x) === orderKey(i) && x.status === 'work');
const name = i => (i.qty && i.qty !== '1' ? i.qty + ' ' : '') + i.product;
const partial = () => [...group(items, orderKey).values()].filter(a => a.length > 1 && a.some(i => i.status === 'work'));
const matches = q => { const w = q.split(/\s+/).filter(Boolean);
  return i => { const t = [i.order_no, i.customer, i.phone, i.city, i.product, i.maker, i.material, i.leg, i.ordered_by].join(' '); return w.every(x => t.includes(x)); }; };

function card(i) {
  const pic = (u, alt) => u ? `<a href="${esc(u)}" target="_blank" rel="noopener"><img class="pic" loading="lazy" src="${esc(u)}" alt="${alt}"></a>` : '';
  const left = i.status === 'here' ? missing(i) : [];
  const b = (s, label, main) => `<button ${main ? 'class="main"' : ''} data-id="${i.id}" data-status="${s}">${label}</button>`;
  return `<article class="card"><div class="pics">${pic(i.photo_url, 'המוצר') || '<div class="pic nopic">אין תמונה</div>'}${pic(i.fabric_photo_url, 'הבד')}</div>
<div><h3>${esc(name(i))} <span class="tag ${i.status}">${TAG[i.status] || ''}</span></h3>
<div class="sub">${[`הזמנה ${esc(i.order_no)}`, esc(i.customer), esc(i.city)].filter(Boolean).join(' · ')}</div>
<div class="spec">${[esc(i.kind), i.maker ? 'אצל ' + esc(i.maker) : '<span class="late">לא נבחר יצרן</span>'].filter(Boolean).join(' ')}${i.material || i.material_qty ? ` · ${i.kind === 'נגרות' ? 'חומר' : 'בד'}: ${esc([i.material, i.material_qty].filter(Boolean).join(', '))}` : ''}${i.leg ? ' · רגל: ' + esc(i.leg) : ''}</div>
${i.notes ? `<div class="spec notes">${esc(i.notes)}</div>` : ''}
<div class="spec">הוזמן ${day(i.order_date)}${i.ordered_by ? ' · ביצוע: ' + esc(i.ordered_by) : ''}${i.changed_at ? ' · שונה ' + day(i.changed_at) : ''}</div>
${stale(i) ? '<div class="spec late">הפרטים השתנו אחרי שההזמנה הופקה. כדאי לשלוח ליצרן שוב.</div>' : ''}
<div class="spec">${i.status === 'done' ? 'סופק ' + day(i.delivered_at) : i.status === 'here' ? 'הגיע ' + day(i.arrived_at) : (i.sent_at ? 'ההזמנה הופקה ליצרן ' + day(i.sent_at) : '') + (i.due ? `${i.sent_at ? ' · ' : ''}<span class="${late(i) ? 'late' : ''}">${late(i) ? 'באיחור, היה צפוי' : 'צפוי'} ${day(i.due)}</span>` : '')}</div>
<button class="link" data-edit="${i.id}">עריכה</button></div>
<div class="act">${i.status === 'work' ? b('here', 'הגיע למחסן', 1) + `<button data-sheet="${i.id}">הזמנה ליצרן</button>` : i.status === 'here' ? b('done', 'סופק ללקוח', 1) + b('work', 'עוד לא הגיע') : b('here', 'החזרה למחסן')}</div>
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
    for (const [k, b] of group(a, view === 'work' ? i => i.maker : orderKey)) h += `<h2>${view === 'work' ? esc(k || 'לא נבחר יצרן') : order(b)} <small>${count(b)}</small></h2>` + b.map(card).join('');
  }
  $('main').innerHTML = h || `<div class="empty">${$('#q').value ? 'לא נמצאו פריטים מתאימים.' : 'אין כאן פריטים כרגע.'}</div>`;
}
function fail(e, where = '#error') { const box = $(where); box.textContent = e.message; box.hidden = false; box.scrollIntoView({block: 'nearest'}); }

// ── add / edit form ───────────────────────────────────────────
const FIELDS = [['order_no', 'מספר הזמנה', 'required inputmode="numeric" pattern="[0-9]{4,10}" title="4 עד 10 ספרות"'], ['customer', 'שם לקוח', 'required'], ['city', 'עיר', ''], ['phone', 'טלפון', 'inputmode="tel" dir="ltr"'],
  ['product', 'מוצר', 'required'], ['qty', 'כמות', 'inputmode="numeric"'], ['maker', 'יצרן', 'required list="makers" autocomplete="off"'], ['kind', 'סוג עבודה', ['', 'ריפוד', 'נגרות']],
  ['material', 'בד או חומר, וצבע', ''], ['material_qty', 'כמות בד או חומר', ''], ['leg', 'צבע רגל', ''], ['ordered_by', 'מי ביצע את ההזמנה', ['', ...STAFF], 'required'], ['order_date', 'תאריך ההזמנה המקורית', 'type="date" required'], ['due', 'תאריך צפוי', 'type="date"']];
const dlg = document.createElement('dialog');
let editing = null, token = '';
function form(item, start = {}) {
  editing = item; token = uid();
  const v = item || {qty: '1', order_date: today(), ...start}, makers = [...new Set([...Object.keys(MAKERS), ...items.map(i => i.maker)])].filter(Boolean);
  const file = (n, label) => `<div class="photo" data-photo="${n}" data-had="${v[n + '_url'] ? 1 : ''}"><label>${label}<input type="file" name="${n}" accept="image/*"></label><div class="has" ${v[n + '_url'] ? '' : 'hidden'}><img class="now" src="${esc(v[n + '_url'])}" alt="${label}"><button type="button" data-drop="${n}">מחיקת התמונה</button></div></div>`;
  dlg.innerHTML = `<form><h2>${item ? 'עריכת פריט' : start.grp ? 'מוצר נוסף באותה הזמנה' : 'פריט חדש'}</h2>
${item || start.grp ? '' : '<label>הדבקת הפתק<textarea id="note" rows="5" placeholder="מדביקים כאן את ההזמנה מהפתקים, והשדות מתמלאים לבד"></textarea></label><p class="sub">כדאי לעבור על השדות לפני השמירה.</p>'}
<div class="grid">${FIELDS.map(([k, l, a, req = '']) => `<label>${l}${Array.isArray(a) ? `<select name="${k}" ${req}>${[...new Set([...a, v[k] || ''])].map(x => `<option value="${x}" ${x === (v[k] || '') ? 'selected' : ''}>${x || (req ? 'בחירה...' : 'לא צוין')}</option>`).join('')}</select>` : `<input name="${k}" value="${esc(v[k])}" ${a}>`}</label>`).join('')}
<label class="full">מידות והערות<textarea name="notes" rows="3">${esc(v.notes)}</textarea></label>${file('photo', 'תמונת המוצר')}${file('fabric_photo', 'תמונת הבד או החומר')}</div>
<datalist id="makers">${makers.map(m => `<option value="${esc(m)}">`).join('')}</datalist><div id="same"></div><div id="ferror" class="error" role="alert" hidden></div>
<div class="row"><button class="main" value="sheet">${item ? 'שמירה והפקת הזמנה' : 'שמירה והפקת הזמנה ליצרן'}</button><button value="save">שמירה</button>${item ? '' : '<button value="more">שמירה ומוצר נוסף</button>'}<button type="button" data-close>סגירה</button>${item ? '<button type="button" class="link" data-cancel>ביטול הפריט</button>' : ''}</div></form>`;
  dlg.dataset.grp = start.grp || '';
  if (!dlg.open) dlg.showModal();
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
    for (const n of ['photo', 'fabric_photo']) {
      const input = f.elements[n], pick = input.files[0];
      if (pick) { input.dataset.done ||= await upload(pick); data[n + '_id'] = +input.dataset.done; }
      else if (input.closest('.photo').dataset.dropped) data[n + '_id'] = 0;
    }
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
  delete t.dataset.done;
  const box = t.closest('.photo'), f = t.files[0];
  if (f) { box.querySelector('.now').src = URL.createObjectURL(f); box.querySelector('.has').hidden = false; }
  else if (!box.dataset.had || box.dataset.dropped) box.querySelector('.has').hidden = true;
  else box.querySelector('.now').src = editing[t.name + '_url'];
});
function drop(n) {
  const box = dlg.querySelector(`[data-photo="${n}"]`), input = box.querySelector('input');
  input.value = ''; delete input.dataset.done;
  box.dataset.dropped = box.dataset.had; box.querySelector('.has').hidden = true;
}

// ── the order sheet: always ONE A4 page with the details and both photos ──
// The customer gets this page too: never print the maker, who took the order, the due date or the phone.
const PAGE = [1240, 1754];
async function draw_sheet(i) {
  const [W, H] = PAGE, P = 64, c = document.createElement('canvas'), x = c.getContext('2d');
  c.width = W; c.height = H;
  let lost = 0;
  const pics = [];
  for (const [u, label] of [[i.photo_url, 'המוצר'], [i.fabric_photo_url, i.kind === 'נגרות' ? 'החומר' : 'הבד']]) {
    if (!u) continue;
    try {     // fetched as data, so the picture may be exported again
      const r = await fetch(u); if (!r.ok) throw 0;
      pics.push([await image(URL.createObjectURL(await r.blob())), label]);
    } catch (e) { lost++; }
  }
  const full = s => s.slice(0, 10).split('-').reverse().join('/'), wood = i.kind === 'נגרות';
  const rows = [['הזמנה מספר ' + i.order_no, 64, 1], [[i.customer, i.city].filter(Boolean).join(', '), 42, 1],
    ['הוזמן ' + full(i.order_date), 34, 0, '#6d685f'],
    i.changed_at && ['עודכן ' + full(i.changed_at), 34, 1, '#ab2a20'], 'line',
    [name(i), 54, 1], i.material && [(wood ? 'חומר: ' : 'בד: ') + i.material, 44, 0], i.material_qty && [(wood ? 'כמות חומר: ' : 'כמות בד: ') + i.material_qty, 44, 0],
    i.leg && ['רגל: ' + i.leg, 44, 1], i.notes && [i.notes, 40, 0]].filter(r => r && r[0]);
  // Long notes make the letters smaller, so the text never pushes a photo off the page.
  const write = (k, paint) => {
    let y = P;
    for (const r of rows) {
      if (r === 'line') { if (paint) { x.fillStyle = '#2f4a3e'; x.fillRect(P, y + 10, W - 2 * P, 5); } y += 34; continue; }
      const size = r[1] * k; x.font = `${r[2] ? 700 : 400} ${size}px Arial, sans-serif`; x.fillStyle = r[3] || '#23211e';
      const put = t => { if (paint) x.fillText(t, W - P, y); y += size * 1.36; };
      for (const para of r[0].split('\n')) {
        let line = '';
        for (let w of para.split(' ')) {
          if (line && x.measureText(line + ' ' + w).width > W - 2 * P) { put(line); line = ''; }
          while (x.measureText(w).width > W - 2 * P) { let n = w.length; while (x.measureText(w.slice(0, n)).width > W - 2 * P) n--; put(w.slice(0, n)); w = w.slice(n); }
          line = line ? line + ' ' + w : w;
        }
        put(line);
      }
    }
    return y;
  };
  x.direction = 'rtl'; x.textAlign = 'right'; x.textBaseline = 'top';
  let k = 1; const room = pics.length ? H * .56 : H - 2 * P;
  while (write(k, false) > room && k > .3) k -= .04;
  x.fillStyle = '#fff'; x.fillRect(0, 0, W, H);
  const top = write(k, true) + 20, bw = W - 2 * P, bh = H - top - 70, gap = 24;
  if (pics.length) {
    const fit = (img, w, h) => { const f = Math.min(w / img.width, h / img.height); return [img.width * f, img.height * f]; };
    const boxes = pics.length === 1 ? [[[P, top, bw, bh]]] : [      // beside each other or one above the other: whichever is larger
      [[P + bw * .4 + gap, top, bw * .6 - gap, bh], [P, top, bw * .4, bh]],
      [[P, top, bw, bh * .62 - gap], [P, top + bh * .62, bw, bh * .38]]];
    const area = set => set.reduce((t, b, n) => { const [w, h] = fit(pics[n][0], b[2], b[3]); return t + w * h; }, 0);
    const best = boxes.sort((m, n) => area(n) - area(m))[0];
    pics.forEach(([img], n) => { const [bx, by, w0, h0] = best[n], [w, h] = fit(img, w0, h0); x.drawImage(img, bx + (w0 - w) / 2, by, w, h); });
  }
  x.font = '400 28px Arial, sans-serif'; x.fillStyle = '#6d685f'; x.fillText(CFG.store, W - P, H - 50);
  return {blob: await new Promise(r => c.toBlob(r, 'image/jpeg', .92)), lost};
}
// The same page as a one-page A4 PDF.
async function pdf(jpeg) {
  const img = new Uint8Array(await jpeg.arrayBuffer()), enc = new TextEncoder(), parts = [], at = []; let size = 0;
  const add = d => { const u = typeof d === 'string' ? enc.encode(d) : d; parts.push(u); size += u.length; };
  const obj = (n, d) => { at[n] = size; add(`${n} 0 obj\n${d}`); };
  const draw = 'q 595 0 0 842 0 0 cm /I Do Q';
  add('%PDF-1.4\n');
  obj(1, '<</Type/Catalog/Pages 2 0 R>>\nendobj\n'); obj(2, '<</Type/Pages/Kids[3 0 R]/Count 1>>\nendobj\n');
  obj(3, '<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Resources<</XObject<</I 4 0 R>>>>/Contents 5 0 R>>\nendobj\n');
  obj(4, `<</Type/XObject/Subtype/Image/Width ${PAGE[0]}/Height ${PAGE[1]}/ColorSpace/DeviceRGB/BitsPerComponent 8/Filter/DCTDecode/Length ${img.length}>>\nstream\n`); add(img); add('\nendstream\nendobj\n');
  obj(5, `<</Length ${draw.length}>>\nstream\n${draw}\nendstream\nendobj\n`);
  const xref = size;
  add('xref\n0 6\n0000000000 65535 f \n' + at.slice(1).map(o => String(o).padStart(10, '0') + ' 00000 n \n').join('') + `trailer\n<</Size 6/Root 1 0 R>>\nstartxref\n${xref}\n%%EOF`);
  return new Blob(parts, {type: 'application/pdf'});
}
async function sheet(i) {
  const {blob, lost} = await draw_sheet(i), doc = await pdf(blob);
  const files = {pdf: new File([doc], `order-${i.order_no}.pdf`, {type: 'application/pdf'}), jpg: new File([blob], `order-${i.order_no}.jpg`, {type: 'image/jpeg'})};
  const phone = matchMedia('(pointer:coarse)').matches, can = f => phone && !!navigator.canShare?.({files: [f]});
  const src = URL.createObjectURL(blob);
  dlg.innerHTML = `<h2>הזמנה ל${esc(i.maker || 'יצרן')}</h2>${lost ? '<div class="error">תמונה אחת או יותר לא נטענה ולא מופיעה בדף.</div>' : ''}
<img class="sheet" alt="דף ההזמנה ליצרן" src="${src}"><div id="ferror" class="error" role="alert" hidden></div>
<div class="row"><button class="main" data-out="pdf">${can(files.pdf) ? 'שליחה כ-PDF' : 'הורדת PDF'}</button><button data-out="jpg">${can(files.jpg) ? 'שליחה כתמונה' : 'הורדת תמונה'}</button><button data-close>סגירה</button></div>
<p class="sub">${can(files.jpg) ? 'בוחרים וואטסאפ ואז את היצרן.' : 'אחרי ההורדה שולחים את הקובץ ליצרן בוואטסאפ.'} היצרן, מי שביצע, תאריך הסיום והטלפון לא מופיעים בדף. מה שכתוב ב"מידות והערות" כן מופיע.</p>`;
  if (!dlg.open) dlg.showModal();
  dlg.scrollTop = 0;
  dlg.querySelectorAll('[data-out]').forEach(b => b.addEventListener('click', async () => {
    const f = files[b.dataset.out];
    if (can(f)) { try { await navigator.share({files: [f]}); } catch (e) { return; } }    // share menu closed → not sent
    else { const a = document.createElement('a'); a.href = URL.createObjectURL(f); a.download = f.name; a.click(); }
    save(i.id, {sent: 1}).then(load).catch(e => fail(e, '#ferror'));
  }));
}

// ── start ────────────────────────────────────────────────────
app.innerHTML = `<header><h1>מעקב ייצור אישי</h1><button class="main" id="add">פריט חדש</button></header><nav></nav>
<input id="q" type="search" aria-label="חיפוש" placeholder="חיפוש לפי לקוח, מספר הזמנה, עיר, בד..."><div id="error" class="error" role="alert" hidden></div><main><div class="empty">טוען...</div></main>`;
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
    if (d.sheet) { b.disabled = true; await sheet(find(d.sheet)); b.disabled = false; }
    if (d.status) { b.disabled = true; await save(d.id, {status: d.status}); await load(); if (view === 'done') await loadArchive(); }
    if (d.drop) drop(d.drop);
    if ('close' in d) dlg.close();
    if ('cancel' in d && confirm('לבטל את הפריט "' + name(editing) + '"? הוא יירד מהרשימות.')) { await save(editing.id, {status: 'cancelled'}); dlg.close(); await load(); if (view === 'done') await loadArchive(); }
  } catch (err) { b.disabled = false; fail(err, dlg.open && $('#ferror') ? '#ferror' : '#error'); }
});
// Changes made in WhatsApp show up when returning to the page.
document.addEventListener('visibilitychange', () => { if (!document.hidden && !dlg.open) load().catch(fail); });
load().catch(e => { $('main').innerHTML = ''; fail(e); });
})();
