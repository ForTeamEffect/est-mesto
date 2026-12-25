import { html, render, useState, useEffect, useRef, useCallback } from './vendor/preact.js';
import { platform } from './platform.js';

// ---------- основа ----------
const BASE = new URL(document.baseURI).pathname;
const DEMO = document.body.dataset.demo;
const store = { get: () => { try { return localStorage.getItem('mesto:token') || ''; } catch { return mem; } }, set: (t) => { mem = t; try { t ? localStorage.setItem('mesto:token', t) : localStorage.removeItem('mesto:token'); } catch { /* только память */ } } };
let mem = '';
const messenger = () => (platform.initData ? { platform: platform.name, initData: platform.initData } : undefined);

async function api(method, path, body) {
  let r;
  try {
    r = await fetch(`${BASE}api${path}`, { method, headers: { 'content-type': 'application/json', ...(store.get() ? { authorization: `Bearer ${store.get()}` } : {}) }, body: body ? JSON.stringify(body) : undefined });
  } catch { throw Object.assign(new Error('Нет связи. Проверьте интернет и попробуйте ещё раз'), { code: 'net' }); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(j.error || 'Не получилось. Попробуйте ещё раз'), { code: j.code, status: r.status });
  return j;
}

// Сервер по вебсокету сообщает, что календарь изменился, и страница перечитывает его.
// Редкий опрос остаётся на случай, если сокет закрыт сетью или прокси.
function live(slug, load) {
  let ws; let retry; let soon; let fails = 0; let off = false;
  const refresh = () => { clearTimeout(soon); soon = setTimeout(() => document.hidden || load(), 100 + Math.random() * 300); };
  const open = () => {
    const url = new URL(`ws/${slug}`, document.baseURI); url.protocol = url.protocol.replace('http', 'ws');
    try { ws = new WebSocket(url); } catch { return; }
    ws.onopen = () => { if (fails) refresh(); fails = 0; };
    ws.onmessage = refresh;
    ws.onclose = () => { if (!off) retry = setTimeout(open, Math.min(60000, 1000 * 2 ** fails++)); };
  };
  open();
  const poll = setInterval(refresh, 60000);
  document.addEventListener('visibilitychange', refresh);
  return () => { off = true; clearTimeout(retry); clearTimeout(soon); clearInterval(poll); document.removeEventListener('visibilitychange', refresh); ws?.close(); };
}

const pathNow = () => location.pathname.slice(BASE.length - 1) || '/';
const depth = { n: 0 };
let unsaved = false;   // черновик на экране «Ведущие»
function go(to, replace) {
  if (unsaved && !confirm('Назначения не сохранены. Уйти без сохранения?')) return;
  unsaved = false;
  history[replace ? 'replaceState' : 'pushState'](null, '', BASE.replace(/\/$/, '') + to);
  if (!replace) depth.n++;
  dispatchEvent(new Event('route')); scrollTo(0, 0);
}
const A = ({ to, children, ...p }) => html`<a href=${BASE.replace(/\/$/, '') + to} ...${p} onClick=${(e) => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); go(to); }}>${children}</a>`;

let say = () => {};
function Toast() {
  const [t, set] = useState('');
  useEffect(() => { let id; say = (m) => { set(m); clearTimeout(id); id = setTimeout(() => set(''), 2600); }; }, []);
  return html`<div role="status">${t && html`<div class="toast">${t}</div>`}</div>`;
}

const plural = (n, a, b, c) => { const d = n % 10; const h = n % 100; return d === 1 && h !== 11 ? a : d > 1 && d < 5 && (h < 12 || h > 14) ? b : c; };
const seatsWord = (n) => `${n} ${plural(n, 'место', 'места', 'мест')}`;
const D = (iso) => new Date(iso + 'T12:00:00Z');
const fmt = (iso, o) => new Intl.DateTimeFormat('ru', { timeZone: 'UTC', ...o }).format(D(iso));
const longDay = (iso) => { const s = fmt(iso, { weekday: 'long', day: 'numeric', month: 'long' }); return s[0].toUpperCase() + s.slice(1); };
const myTz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'Europe/Moscow';
const cityOf = (tz) => ({ 'Europe/Moscow': 'Москва', 'Europe/Kaliningrad': 'Калининград', 'Europe/Samara': 'Самара', 'Asia/Yekaterinburg': 'Екатеринбург', 'Asia/Omsk': 'Омск', 'Asia/Novosibirsk': 'Новосибирск', 'Asia/Krasnoyarsk': 'Красноярск', 'Asia/Irkutsk': 'Иркутск', 'Asia/Yakutsk': 'Якутск', 'Asia/Vladivostok': 'Владивосток', 'Asia/Magadan': 'Магадан', 'Asia/Kamchatka': 'Камчатка' }[tz] || tz.split('/').pop().replace(/_/g, ' '));
const ZONES = ['Europe/Kaliningrad', 'Europe/Moscow', 'Europe/Samara', 'Asia/Yekaterinburg', 'Asia/Omsk', 'Asia/Novosibirsk', 'Asia/Krasnoyarsk', 'Asia/Irkutsk', 'Asia/Yakutsk', 'Asia/Vladivostok', 'Asia/Magadan', 'Asia/Kamchatka'];

function phoneMask(v) {
  let d = v.replace(/\D/g, '');
  if (!d) return '';
  if (/^[78]/.test(d)) d = d.slice(1); else if (v.trim().startsWith('+')) return '+' + d.slice(0, 15);
  d = d.slice(0, 10);
  return '+7' + (d ? ` ${d.slice(0, 3)}` : '') + (d.length > 3 ? ` ${d.slice(3, 6)}` : '') + (d.length > 6 ? `-${d.slice(6, 8)}` : '') + (d.length > 8 ? `-${d.slice(8)}` : '');
}

function Seats({ taken, capacity, mine, pop }) {
  if (capacity > 12) return null;
  return html`<span class="seats" aria-hidden="true">${Array.from({ length: Math.max(capacity, taken) }, (_, i) =>
    html`<i class=${`seat ${mine && i === taken - 1 ? `mine ${pop ? 'pop' : ''}` : i < taken ? 'taken' : ''}`} />`)}</span>`;
}

// ---------- вход по телефону ----------
function PhoneGate({ names = true, me, after, onDone, extraFields }) {
  const [f, setF] = useState({ firstName: me?.profile?.firstName || '', lastName: me?.profile?.lastName || '', phone: '' });
  const [step, setStep] = useState('form');
  const [code, setCode] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const codeRef = useRef();
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const run = async (fn) => { setBusy(true); setErr(''); try { await fn(); } catch (e) { setErr(e.message); if (e.code === 'code') { setCode(''); codeRef.current?.focus(); } } finally { setBusy(false); } };
  const finish = async (s) => { store.set(s.token); await onDone(s, f); };
  const ready = () => { if (names && (!f.firstName.trim() || !f.lastName.trim())) throw new Error('Заполните имя и фамилию'); };
  const send = (e) => { e?.preventDefault(); return run(async () => { ready(); await api('POST', '/auth/code', { phone: f.phone }); setStep('code'); }); };
  const verify = (c) => run(async () => finish(await api('POST', '/auth/verify', { ...f, code: c, messenger: messenger() })));
  const share = () => run(async () => {
    ready();
    const r = await platform.askPhone();
    if (!r) throw new Error('Номер не передан. Введите его вручную');
    if (r.contact) return finish(await api('POST', '/auth/messenger', { ...messenger(), contact: r.contact, firstName: f.firstName, lastName: f.lastName }));
    setF({ ...f, phone: phoneMask(r.phone) });
  });
  useEffect(() => { if (step === 'code') codeRef.current?.focus(); }, [step]);

  if (step === 'code') return html`<form class="stack" onSubmit=${(e) => { e.preventDefault(); verify(code); }}>
    <label class="field code"><span>Код для номера ${f.phone}</span>
      <input ref=${codeRef} inputmode="numeric" autocomplete="one-time-code" maxlength="4" value=${code} disabled=${busy}
        onInput=${(e) => { const c = e.target.value.replace(/\D/g, ''); setCode(c); if (c.length === 4) verify(c); }} /></label>
    <p class="muted">Сервис работает в тестовом режиме, SMS не приходит. Введите <b>0000</b>${after ? `, и ${after}` : ''}.</p>
    ${err && html`<p class="error" role="alert">${err}</p>`}
    <button type="button" class="link" onClick=${() => { setStep('form'); setCode(''); setErr(''); }}>Изменить номер</button>
  </form>`;
  return html`<form class="stack" onSubmit=${send}>
    ${names && html`<div class="two">
      <label class="field"><span>Имя</span><input autocomplete="given-name" maxlength="60" value=${f.firstName} onInput=${set('firstName')} /></label>
      <label class="field"><span>Фамилия</span><input autocomplete="family-name" maxlength="60" value=${f.lastName} onInput=${set('lastName')} /></label></div>`}
    <label class="field"><span>Телефон</span><input type="tel" autocomplete="tel" placeholder="+7 900 123-45-67" value=${f.phone} onInput=${(e) => { const v = e.target.value; const m = e.inputType?.startsWith('delete') ? v : phoneMask(v); e.target.value = m; setF({ ...f, phone: m }); }} /></label>
    ${extraFields}
    ${err && html`<p class="error" role="alert">${err}</p>`}
    <p class="muted">Дальше попросим код из 4 цифр. Сейчас он у всех 0000.</p>
    <div class="row"><button class="btn" disabled=${busy}>Получить код</button>
      ${platform.askPhone && html`<button type="button" class="btn soft" disabled=${busy} onClick=${share}>Взять номер из ${platform.name === 'max' ? 'MAX' : 'Telegram'}</button>`}</div>
  </form>`;
}

// ---------- шапка ----------
const Logo = () => html`<${A} to="/" class="logo"><svg viewBox="0 0 42 14" aria-hidden="true"><circle cx="6" cy="7" r="5" fill="none" stroke="#8fb3b4" stroke-width="2"/><circle cx="35" cy="7" r="6.5" fill="#ffcb2e"/><circle cx="20" cy="7" r="5" fill="none" stroke="#8fb3b4" stroke-width="2"/></svg>Есть место<//>`;
function Top({ me, here, children }) {
  return html`<header class="top"><div class="wrap bar"><${Logo} /><nav aria-label="Основное меню">
    <${A} to="/" aria-current=${here === 'home' ? 'page' : null}>Главная<//>
    <${A} to="/my" aria-current=${here === 'my' ? 'page' : null}>Мои записи<//>
    <${A} to="/admin" aria-current=${here === 'admin' ? 'page' : null}>Мой календарь<//></nav></div>${children}</header>`;
}

// ---------- первая страница ----------
// Карусель студий: стрелки, перетягивание мышью, свайп и клавиши ← →
function Studios() {
  const [list, setList] = useState([]);
  const [at, setAt] = useState(0);
  const box = useRef();
  const drag = useRef(null);
  const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
  const show = (i) => { const b = box.current; b.scrollTo({ left: b.children[i].offsetLeft - b.children[0].offsetLeft, behavior: still() ? 'auto' : 'smooth' }); };
  const step = (k) => show((at + k + list.length) % list.length);
  const look = () => { const b = box.current; setAt(Math.min(list.length - 1, Math.round(b.scrollLeft / (b.children[1] ? b.children[1].offsetLeft - b.children[0].offsetLeft : 1)))); };
  useEffect(() => { api('GET', '/studios').then((r) => setList(r.studios)).catch(() => {}); }, []);
  useEffect(() => {   // слушаем окно: мышь может уйти за край карточки
    const move = (e) => { const d = drag.current; if (!d || !d.on) return; d.dx = e.clientX - d.x; if (Math.abs(d.dx) > 5) { d.moved = true; box.current.classList.add('dragging'); box.current.scrollLeft = d.left - d.dx; } };
    const up = () => {
      const d = drag.current; if (!d || !d.on) return; d.on = false;
      if (!d.moved) return;
      show(Math.max(0, Math.min(list.length - 1, d.from + (d.dx < -40 ? 1 : d.dx > 40 ? -1 : 0))));
      setTimeout(() => box.current?.classList.remove('dragging'), still() ? 0 : 500);
    };
    addEventListener('pointermove', move); addEventListener('pointerup', up); addEventListener('pointercancel', up);
    return () => { removeEventListener('pointermove', move); removeEventListener('pointerup', up); removeEventListener('pointercancel', up); };
  }, [list]);
  if (!list.length) return null;
  return html`<section class="reel" aria-label="Студии, куда можно записаться" onKeyDown=${(e) => { const k = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (k && list.length > 1) { e.preventDefault(); step(k); } }}>
    <ul ref=${box} onScroll=${look} onDragStart=${(e) => e.preventDefault()}
      onPointerDown=${(e) => { drag.current = e.pointerType === 'mouse' && e.button === 0 ? { on: true, x: e.clientX, left: box.current.scrollLeft, from: at, dx: 0 } : null; }}
      onClickCapture=${(e) => { if (drag.current?.moved) { drag.current = null; e.preventDefault(); e.stopPropagation(); } }}>${list.map((s, i) => html`<li key=${s.slug} class="demo" inert=${i !== at}>
      ${s.photo ? html`<img src=${photoUrl(s.slug, s.photo)} alt="" />` : s.slug === DEMO ? html`<img src="img/class.webp" alt="" width="1000" height="400" />` : html`<div class="dots" />`}
      <div class="in"><h2><${A} to=${`/c/${s.slug}`}>${s.title}<//></h2>
        <p class="muted">${s.day ? `${longDay(s.day.date)}${s.timezone !== myTz ? `, время: ${cityOf(s.timezone)}` : ''}${s.slug === DEMO ? '. Пример, можно записаться' : ''}` : 'Свободных мест пока нет'}</p>
        ${s.day && html`<div class="slots">${s.day.slots.slice(0, 4).map((x) => html`<div class="slot"><${A} to=${`/c/${s.slug}?at=${x.startsAt}`}><time>${x.time}</time><${Seats} taken=${x.taken} capacity=${s.capacity} /><span class="left">${x.taken >= s.capacity ? (s.capacity > 1 ? 'мест нет' : 'занято') : s.capacity > 1 ? seatsWord(s.capacity - x.taken) : 'свободно'}</span><//></div>`)}</div>`}</div></li>`)}</ul>
    ${list.length > 1 && html`<div class="turnover"><button aria-label="Предыдущая студия" onClick=${() => step(-1)}>‹</button><span aria-live="polite">${at + 1} из ${list.length}</span><button aria-label="Следующая студия" onClick=${() => step(1)}>›</button></div>`}</section>`;
}

function Landing({ me }) {
  return html`<${Top} me=${me} here="home"><div class="wrap hero"><div>
      <h1>Клиенты видят, где есть место</h1>
      <p class="lead">Отметьте рабочие часы и отправьте ссылку. Люди запишутся сами: на сайте, в Telegram или в MAX.</p>
      <${A} to=${me.hasCalendar ? '/admin' : '/start'} class="btn sun">${me.hasCalendar ? 'Открыть мой календарь' : 'Создать календарь'}<//>
      ${!me.user && html`<p class="again">Уже есть календарь? <${A} to="/admin">Войти<//></p>`}</div>
    <${Studios} /></div><//>
  <footer class="wrap foot muted">Прототип онлайн-записи. Работает с тестовым кодом 0000, не вводите чужие номера.</footer>`;
}

// ---------- неделя ----------
const WD = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
const WDL = ['понедельник', 'вторник', 'среда', 'четверг', 'пятница', 'суббота', 'воскресенье'];
const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
const HOLD_MS = 450;
function Week({ cells, onChange, from = 8, to = 21, shift = 0, mark, onHold }) {
  const hold = useRef({});      // удержание часа, дня или строки: выбор ведущего
  const paint = useRef(null);   // мышь закрашивает протягиванием; палец нажимает, чтобы не мешать прокрутке
  const cur = useRef(cells); cur.current = cells;
  const put = (keys, on) => { const n = new Set(cur.current); keys.forEach((k) => (on ? n.add(k) : n.delete(k))); cur.current = n; onChange(n); };
  const mins = []; for (let h = from; h <= to; h++) if (h * 60 + shift <= 1380) mins.push(h * 60 + shift);
  const toggleAll = (keys) => put(keys, !keys.every((k) => cells.has(k)));
  const release = () => { clearTimeout(hold.current.id); hold.current.id = 0; };
  useEffect(() => { const up = () => { paint.current = null; release(); }; const ev = ['pointerup', 'pointercancel']; ev.forEach((n) => addEventListener(n, up)); return () => { ev.forEach((n) => removeEventListener(n, up)); release(); }; }, []);
  const fire = (keys, label) => {
    const h = hold.current; release();
    if (h.before) { cur.current = h.before; onChange(h.before); h.before = null; }   // мышь успела закрасить клетку: возвращаем
    paint.current = null; h.fired = Date.now(); onHold(keys, label);
  };
  // Нажатие с удержанием, правая кнопка мыши и клавиша меню делают одно и то же
  const held = (keys, label) => (onHold ? {
    onPointerDownCapture: (e) => { release(); hold.current = { x: e.clientX, y: e.clientY, before: e.pointerType === 'mouse' && e.button === 0 ? cur.current : null, id: e.button === 0 ? setTimeout(() => fire(keys, label), HOLD_MS) : 0 }; },
    onPointerMove: (e) => { const h = hold.current; if (h.id && Math.hypot(e.clientX - h.x, e.clientY - h.y) > 8) release(); },
    onContextMenu: (e) => { e.preventDefault(); if (!(Date.now() - hold.current.fired < 1500)) fire(keys, label); },
    onClickCapture: (e) => { if (hold.current.fired) { hold.current.fired = 0; e.stopImmediatePropagation(); } },
  } : {});
  const cap = (s) => s[0].toUpperCase() + s.slice(1);
  return html`<table class=${`week ${onHold ? 'holds' : ''}`}><thead><tr><th></th>${WD.map((w, i) => html`<th scope="col"><button type="button" title=${`Весь ${WDL[i]}`} aria-label=${`Переключить весь день: ${WDL[i]}`} ...${held(mins.map((m) => `${i + 1}:${m}`), cap(WDL[i]))} onClick=${() => toggleAll(mins.map((m) => `${i + 1}:${m}`))}>${w}</button></th>`)}</tr></thead>
    <tbody>${mins.map((m) => html`<tr><th scope="row"><button type="button" aria-label=${`Переключить ${hhmm(m)} во все дни`} ...${held(WD.map((_, i) => `${i + 1}:${m}`), `Все дни, ${hhmm(m)}`)} onClick=${() => toggleAll(WD.map((_, i) => `${i + 1}:${m}`))}>${hhmm(m)}</button></th>
      ${WD.map((_, i) => { const k = `${i + 1}:${m}`; const on = cells.has(k); const who = on && mark ? mark(k) : ''; return html`<td><button type="button" class="cell" aria-pressed=${on} title=${who || null} aria-label=${`${WDL[i]}, ${hhmm(m)}${who ? `, ведёт ${who}` : ''}`} ...${held([k], `${cap(WDL[i])}, ${hhmm(m)}`)}
        onPointerDown=${(e) => { if (e.pointerType === 'mouse' && e.button === 0) { paint.current = !on; put([k], !on); } }}
        onPointerEnter=${(e) => { if (e.pointerType === 'mouse' && paint.current !== null) put([k], paint.current); }}
        onClick=${(e) => { if (e.detail === 0 || e.pointerType !== 'mouse') put([k], !cur.current.has(k)); }}>${who && initials(who)}</button></td>`; })}</tr>`)}</tbody></table>`;
}

// ---------- фото студии ----------
const photoUrl = (slug, version) => `api/public/${slug}/photo?v=${version}`;
// Уменьшаем в браузере: снимок с телефона весит 5–10 МБ, а для страницы хватает 1200 точек
async function shrink(file) {
  const img = new Image(); img.src = URL.createObjectURL(file);
  try { await img.decode(); } catch { throw new Error('Не удалось прочитать фото. Подойдёт JPG, PNG или WebP'); } finally { URL.revokeObjectURL(img.src); }
  const k = Math.min(1, 1200 / Math.max(img.naturalWidth, img.naturalHeight));
  const c = document.createElement('canvas'); c.width = Math.max(1, Math.round(img.naturalWidth * k)); c.height = Math.max(1, Math.round(img.naturalHeight * k));
  const g = c.getContext('2d'); g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height); g.drawImage(img, 0, 0, c.width, c.height);
  return new Promise((ok, no) => c.toBlob((b) => (b ? ok(b) : no(new Error('Не удалось обработать фото'))), 'image/jpeg', 0.85));
}
async function sendPhoto(blob) {
  const r = await fetch(`${BASE}api/calendar/photo`, { method: 'PUT', headers: { 'content-type': 'image/jpeg', authorization: `Bearer ${store.get()}` }, body: blob }).catch(() => { throw new Error('Нет связи. Фото не загрузилось'); });
  const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || 'Фото не загрузилось. Попробуйте ещё раз');
  return j.photo;
}
function PhotoField({ src, onPick, onClear }) {
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const input = useRef();
  const run = async (fn) => { setBusy(true); setErr(''); try { await fn(); } catch (e) { setErr(e.message); } finally { setBusy(false); } };
  return html`<div class="photo"><span>Фото студии, если есть</span>
    ${src && html`<img src=${src} alt="Фото студии" />`}
    <input ref=${input} type="file" accept="image/*" hidden aria-label="Файл с фото" onChange=${(e) => { const f = e.target.files[0]; e.target.value = ''; if (f) run(async () => onPick(await shrink(f))); }} />
    <div class="row"><button type="button" class="btn soft small" disabled=${busy} onClick=${() => input.current.click()}>${busy ? 'Загружаем…' : src ? 'Заменить фото' : 'Выбрать фото'}</button>
      ${src && html`<button type="button" class="link" disabled=${busy} onClick=${() => run(onClear)}>Убрать</button>`}</div>
    <small class="muted">Видно на главной и на странице записи.</small>
    ${err && html`<p class="error" role="alert">${err}</p>`}</div>`;
}

// ---------- регистрация ----------
function Start({ me, setMe }) {
  const [biz, setBiz] = useState('');
  const [pic, setPic] = useState(null);   // { blob, url }: отправим, когда появится календарь
  const [err, setErr] = useState('');
  useEffect(() => { if (me.hasCalendar) go('/admin', true); }, []);
  const create = async (s) => {
    setMe({ ...me, user: s.user, hasCalendar: s.hasCalendar });
    if (!s.hasCalendar) {
      await api('POST', '/calendar', { businessName: biz, timezone: myTz });
      if (pic) await sendPhoto(pic.blob).catch((e) => say(`${e.message}. Добавить фото можно в расписании`));
    }
    setMe({ ...me, user: s.user, hasCalendar: true });
    go(s.hasCalendar ? '/admin' : '/admin/schedule', true);
  };
  const bizField = html`<label class="field"><span>Название бизнеса, если есть</span><input autocomplete="organization" maxlength="80" value=${biz} onInput=${(e) => setBiz(e.target.value)} /></label>
    <${PhotoField} src=${pic?.url} onPick=${(blob) => setPic({ blob, url: URL.createObjectURL(blob) })} onClear=${() => setPic(null)} />`;
  return html`<${Top} me=${me} /><main class="narrow page stack"><h1>Создать календарь</h1>
    <p class="muted">Дальше отметите рабочие часы и получите ссылку для клиентов.</p>
    ${me.user?.firstName && me.user?.lastName ? html`<p>Вы вошли как ${me.user.firstName} ${me.user.lastName}, ${phoneMask(me.user.phone)}</p>${bizField}${err && html`<p class="error" role="alert">${err}</p>`}
        <button class="btn" onClick=${() => create({ user: me.user }).catch((e) => setErr(e.message))}>Перейти к расписанию</button>`
      : html`<${PhoneGate} me=${me} after="откроется расписание" onDone=${create} extraFields=${bizField} />`}</main>`;
}

// ---------- кабинет администратора ----------
function Admin({ me, tab, setMe }) {
  const [cal, setCal] = useState(null);
  const [err, setErr] = useState('');
  useEffect(() => { if (me.user) api('GET', '/calendar').then(setCal).catch((e) => (e.code === 'nocalendar' ? go('/start', true) : setErr(e.message))); }, [me.user]);
  if (!me.user) return html`<${Login} me=${me} setMe=${setMe} here="admin" title="Вход в календарь" note=${html`Введите номер, на который создавали календарь. Если его ещё нет, <${A} to="/start">создайте новый<//>.`} />`;
  const box = tab === 'instructors' ? 'wrap' : 'narrow';
  const T = ({ id, children }) => html`<${A} to=${id ? `/admin/${id}` : '/admin'} aria-current=${tab === id ? 'page' : null}>${children}<//>`;
  return html`<${Top} me=${me} here="admin"><div class=${box}><div class="head" style="padding-bottom:8px"><h1>${cal ? cal.businessName || `${me.user.firstName} ${me.user.lastName}` : ' '}</h1></div>
      <nav class="tabs" aria-label="Разделы календаря"><${T} id="">Записи<//><${T} id="schedule">Расписание<//><${T} id="instructors">Ведущие<//><${T} id="integration">Интеграция<//></nav></div><//>
    <main class=${`${box} page`}>${err && html`<p class="error" role="alert">${err}</p>`}
      ${cal && (tab === 'schedule' ? html`<${Schedule} cal=${cal} setCal=${setCal} />` : tab === 'integration' ? html`<${Integration} />` : tab === 'instructors' ? html`<${Instructors} />` : html`<${Lessons} cal=${cal} />`)}
      <p style="margin-top:48px"><${Logout} setMe=${setMe} /></p></main>`;
}

async function copy(text) {
  try { await navigator.clipboard.writeText(text); } catch {
    const t = document.createElement('textarea'); t.value = text; document.body.append(t); t.select(); document.execCommand('copy'); t.remove();
  }
  say('Ссылка скопирована');
}
function Share({ cal }) {
  const title = cal.businessName || 'Онлайн-запись';
  const share = platform.share || (navigator.share ? (url) => navigator.share({ title, url }).catch(() => {}) : null);
  const main = (platform.name === 'telegram' && cal.links.telegram) || (platform.name === 'max' && cal.links.max) || cal.links.web;
  return html`<section class="share"><h2>Ссылка для клиентов</h2><p>Отправьте её в чат или поставьте в профиль.</p>
    <dl>${[['Сайт', cal.links.web], ['Telegram', cal.links.telegram], ['MAX', cal.links.max]].filter((x) => x[1]).map(([n, u]) => html`<div><dt>${n}</dt><dd><a href=${u} target="_blank" rel="noopener">${u.replace(/^https?:\/\//, '')}</a></dd><button class="btn small" onClick=${() => copy(u)} aria-label=${`Скопировать ссылку: ${n}`}>Скопировать</button></div>`)}</dl>
    ${share && html`<button class="btn small" style="margin-top:14px;background:var(--pine);color:#fff" onClick=${() => share(main, `${title}: выберите время`)}>Отправить</button>`}</section>`;
}

function Lessons({ cal }) {
  const [d, setD] = useState(null);
  const [err, setErr] = useState('');
  const [date, setDate] = useState(null);
  const [booked, setBooked] = useState(true);   // true: все, кто записан, по дням; false: все занятия выбранного дня, даже пустые
  useEffect(() => {
    const load = () => api('GET', '/calendar/lessons').then((x) => { setD(x); setErr(''); setDate((v) => v || (x.days.find((y) => y.lessons.length) || x.days[0]).date); }).catch((e) => setErr(e.message));
    load(); return live(cal.slug, load);
  }, [cal.slug]);
  const count = (day) => day.lessons.reduce((n, l) => n + l.people.length, 0);
  const day = d?.days.find((x) => x.date === date) || d?.days[0];
  const shown = !d ? [] : booked ? d.days.map((x) => ({ ...x, lessons: x.lessons.filter((l) => l.people.length) })).filter((x) => x.lessons.length) : [day];
  const total = d ? d.days.reduce((n, x) => n + count(x), 0) : 0;
  const share = cal.slots.length ? html`<${Share} cal=${cal} />` : html`<section class="share"><h2>Часы для записи ещё закрыты</h2><p style="margin-bottom:14px">Отметьте, когда вы принимаете, и появится ссылка для клиентов.</p><${A} to="/admin/schedule" class="btn small">Настроить расписание<//></section>`;
  // Обёртки постоянные: список приходит позже ссылки и без них вставлялся бы не на своё место
  return html`<div>${!total && share}</div>
    ${err && html`<p class="error" role="alert">${err}</p>`}
    <div>${d && d.days.some((x) => x.lessons.length) && html`<div class="seg" style=${total ? '' : 'margin-top:28px'}><button aria-pressed=${booked} onClick=${() => setBooked(true)}>Кто записан${total ? `: ${total}` : ''}</button><button aria-pressed=${!booked} onClick=${() => setBooked(false)}>Все занятия</button></div>
    ${!booked && html`<${Days} light days=${d.days.map((x) => ({ date: x.date, on: x.lessons.length > 0, note: count(x) ? `${count(x)} чел.` : '' }))} date=${day.date} pick=${setDate} />`}
    ${booked && !shown.length && html`<p style="margin-top:20px"><b>Пока никто не записался.</b> Отправьте клиентам ссылку выше. Имя и телефон каждого появятся здесь сами.</p>`}
    ${shown.map((x) => html`<div class="dayhead"><h2>${longDay(x.date)}</h2>${x.lessons.length > 0 && html`<${A} to=${`/admin/instructors?date=${x.date}`}>Ведущие на этот день<//>`}</div>
      ${!x.lessons.length && html`<p>В этот день занятий нет.</p>`}
      ${x.lessons.map((l) => html`<div class="lesson" key=${l.startsAt}><time>${l.time}</time><div>
        <div class="row"><${Seats} taken=${l.people.length} capacity=${d.capacity} /><span class="muted">${d.capacity > 1 ? `${l.people.length} из ${d.capacity}` : l.people.length ? '' : 'свободно'}</span></div>
        ${l.instructor && html`<span class="lead-by">Ведёт ${l.instructor}</span>`}
        ${l.people.length > 0 && html`<ul class="people">${l.people.map((b) => html`<li><span>${b.firstName} ${b.lastName}</span><a href=${`tel:${b.phone}`}>${phoneMask(b.phone)}</a></li>`)}</ul>`}</div></div>`)}`)}`}</div>
    <div style="margin-top:44px">${total > 0 && share}</div>`;
}

// ---------- ведущие ----------
// Кисть заполняет только пустое. Изменить назначенное можно нажатием с подтверждением,
// и всё остаётся черновиком, пока владелец не нажал «Сохранить».
const addDays = (iso, n) => { const x = D(iso); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); };
const isoWeekday = (iso) => D(iso).getUTCDay() || 7;
const NOBODY = 'nobody';
const emptyDraft = () => ({ weekly: new Map(), dates: new Map(), open: new Set() });

function Instructors() {
  const want = useRef(new URLSearchParams(location.search).get('date'));
  const [d, setD] = useState(null);
  const [draft, setDraft] = useState(emptyDraft);
  const [brush, setBrush] = useState(null);         // null, id ведущего или NOBODY
  const [byDate, setByDate] = useState(!!want.current);
  const [over, setOver] = useState(false);          // «Заменять назначенных»
  const [week, setWeek] = useState(0);
  const [date, setDate] = useState(null);           // день, открытый на телефоне
  const [ask, setAsk] = useState(null);
  const [form, setForm] = useState(null);           // { id?, name }
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const paint = useRef(null);
  const live = useRef(draft); live.current = draft;
  const dirty = draft.weekly.size + draft.dates.size + draft.open.size > 0;

  const monday = (iso) => addDays(iso, 1 - isoWeekday(iso));
  useEffect(() => { api('GET', '/calendar/instructors').then((x) => {
    const last = addDays(x.today, x.horizonDays - 1);
    const start = want.current && want.current >= x.today && want.current <= last ? want.current : x.today;
    setD(x); setDate(start); setWeek(Math.round((D(monday(start)) - D(monday(x.today))) / 6048e5));
  }).catch((e) => setErr(e.message)); }, []);
  useEffect(() => { unsaved = dirty; const f = (e) => { if (dirty) e.preventDefault(); }; addEventListener('beforeunload', f); return () => { unsaved = false; removeEventListener('beforeunload', f); }; }, [dirty]);
  useEffect(() => { const up = () => { paint.current = null; }; addEventListener('pointerup', up); return () => removeEventListener('pointerup', up); }, []);
  if (!d) return err ? html`<p class="error" role="alert">${err}</p>` : null;

  // ---- что назначено: сохранённое + черновик ----
  const saved = { weekly: new Map(d.weekly.map(([w, m, i]) => [`${w}:${m}`, i])), dates: new Map(d.overrides.map(([x, m, i]) => [`${x}:${m}`, i])) };
  const booked = new Map(d.booked.map(([x, m, n]) => [`${x}:${m}`, n]));
  const nameOf = (id) => (id ? d.instructors.find((i) => i.id === id)?.name || '' : 'без ведущего');
  const key = (c) => (byDate ? `${c.date}:${c.m}` : `${c.w}:${c.m}`);
  const regular = (c, t = live.current) => { const k = `${c.w}:${c.m}`; return t.weekly.has(k) ? t.weekly.get(k) : t.open.has(k) ? null : saved.weekly.get(k); };
  const special = (c, t = live.current) => { const k = `${c.date}:${c.m}`; return t.dates.has(k) ? t.dates.get(k) : saved.dates.get(k); };
  const valueOf = (c, t = live.current) => { const s = byDate ? special(c, t) : undefined; return (s === undefined ? regular(c, t) : s) ?? null; };
  const before = (k, dates) => { if (!dates) return saved.weekly.get(k) ?? null; const [x, m] = k.split(':'); return (saved.dates.has(k) ? saved.dates.get(k) : saved.weekly.get(`${isoWeekday(x)}:${m}`)) ?? null; };

  // ---- неделя на экране ----
  const start = addDays(monday(d.today), week * 7);
  const weeks = Math.round((D(monday(addDays(d.today, d.horizonDays - 1))) - D(monday(d.today))) / 6048e5);
  const openKeys = [...saved.weekly.keys(), ...draft.open];
  const mins = openKeys.map((k) => Number(k.split(':')[1]));
  const shift = mins.length && mins.every((m) => m % 60 === 30) ? 30 : 0;
  const from = Math.max(0, Math.floor(Math.min(...mins) / 60) - 1); const to = Math.min(23, Math.floor(Math.max(...mins) / 60) + 1);
  const days = WD.map((_, i) => {
    const day = addDays(start, i); const w = i + 1;
    const open = new Set(openKeys.filter((k) => k.startsWith(`${w}:`)).map((k) => Number(k.split(':')[1])));
    if (byDate) for (const k of booked.keys()) if (k.startsWith(`${day}:`)) open.add(Number(k.split(':')[1]));   // час закрыли, а записи остались
    const closed = []; for (let h = from; h <= to; h++) { const m = h * 60 + shift; if (m <= 1380 && ![...open].some((o) => Math.abs(o - m) < 60)) closed.push(m); }
    const cells = [...open].map((m) => ({ m, open: true })).concat(closed.map((m) => ({ m, open: false }))).sort((a, b) => a.m - b.m)
      .map((c) => ({ ...c, w, date: day, past: day < d.today || (day === d.today && c.m <= d.nowMin) }));
    return { date: day, w, cells };
  });
  const busyHours = new Set(days.flatMap((x) => x.cells.filter((c) => c.open).map((c) => c.m)));
  const usable = (c) => c.open && !(byDate && c.past);
  const empty = days.flatMap((x) => x.cells).filter((c) => usable(c) && !valueOf(c));

  // ---- изменения ----
  const put = (cells, who) => {
    const t = { weekly: new Map(live.current.weekly), dates: new Map(live.current.dates), open: live.current.open };
    for (const c of cells) {
      const k = key(c); const map = byDate ? t.dates : t.weekly;
      const same = byDate ? before(k, true) === who && (regular(c) ?? null) === (saved.weekly.get(`${c.w}:${c.m}`) ?? null) : before(k, false) === who;
      if (same) map.delete(k); else map.set(k, who);
    }
    live.current = t; setDraft(t); setAsk(null);
  };
  const real = brush && brush !== NOBODY;
  const drag = (c) => { if (real && usable(c) && valueOf(c) !== brush && (over || !valueOf(c))) put([c], brush); };
  const when = (c) => (byDate ? `${longDay(c.date)}, ${hhmm(c.m)}` : `Каждую неделю, ${WDL[c.w - 1]}, ${hhmm(c.m)}`);
  const tap = (c) => {
    setAsk(null);
    if (!brush) { const n = booked.get(`${c.date}:${c.m}`) || 0; return say(c.open ? `${hhmm(c.m)}: ${nameOf(valueOf(c))}, записано ${n} из ${d.capacity}` : 'Час закрыт для записи'); }
    if (!c.open) {
      if (byDate) return say('Закрытый час открывается только «Каждую неделю»');
      return real ? setAsk({ c, text: `${when(c)}. Час закрыт для записи.`, yes: `Открыть и назначить: ${nameOf(brush)}`, run: () => { live.current = { ...live.current, open: new Set([...live.current.open, `${c.w}:${c.m}`]) }; put([c], brush); } }) : undefined;
    }
    const who = real ? brush : null; const cur = valueOf(c);
    if (cur === who) return undefined;
    if (!cur || (real && over)) return put([c], who);
    return setAsk({ c, text: `${when(c)}. Сейчас: ${nameOf(cur)}.`, yes: real ? `Заменить на: ${nameOf(who)}` : 'Снять ведущего', run: () => put([c], who) });
  };
  const sum = { add: 0, swap: 0, drop: 0 };
  for (const [map, dates] of [[draft.weekly, false], [draft.dates, true]]) for (const [k, v] of map) { const b = before(k, dates); sum[!b ? 'add' : v ? 'swap' : 'drop'] += b === v ? 0 : 1; }

  const run = async (fn) => { setBusy(true); setErr(''); try { return await fn(); } catch (e) { setErr(e.message); return null; } finally { setBusy(false); } };
  const reset = () => { live.current = emptyDraft(); setDraft(live.current); setAsk(null); setOver(false); };
  const save = () => run(async () => {
    const list = (map, dates) => [...map].map(([k, v]) => { const [a, m] = k.split(':'); return [dates ? a : Number(a), Number(m), v]; });
    setD(await api('PUT', '/calendar/instructors/assign', { open: [...draft.open].map((k) => k.split(':').map(Number)), weekly: list(draft.weekly), dates: list(draft.dates, true) }));
    reset(); platform.haptic(); say('Ведущие сохранены');
  });
  const submit = (e) => { e.preventDefault(); return run(async () => {
    const r = await (form.id ? api('PATCH', `/calendar/instructors/${form.id}`, { name: form.name }) : api('POST', '/calendar/instructors', { name: form.name }));
    setD(r); setForm(null); if (r.id) setBrush(r.id);
  }); };
  const remove = () => {
    if (dirty) return say('Сначала сохраните или отмените изменения');
    const n = d.weekly.filter((x) => x[2] === brush).length + d.overrides.filter((x) => x[2] === brush).length;
    return setAsk({ text: `Удалить: ${nameOf(brush)}?${n ? ` Назначений: ${n}. Занятия и записи останутся, исчезнет только ведущий.` : ''}`, yes: 'Удалить', danger: true, run: () => run(async () => { setD(await api('DELETE', `/calendar/instructors/${brush}`)); setBrush(null); setAsk(null); }) });
  };
  const chip = (id, text) => html`<button class=${`chip ${id === NOBODY ? 'nobody' : ''}`} aria-pressed=${brush === id} onClick=${() => { setBrush(brush === id ? null : id); setAsk(null); setForm(null); }}>${text}</button>`;
  const shownDay = days.some((x) => x.date === date) ? date : days[0].date;

  return html`<p class="intro">Поле необязательное: если ведущий не назначен, клиенты просто не увидят эту строку.</p>
    <div class="chips" role="group" aria-label="Кого назначать">${d.instructors.map((i) => chip(i.id, i.name))}${d.instructors.length > 0 && chip(NOBODY, 'Без ведущего')}
      ${!form && html`<button class="link" onClick=${() => { setForm({ name: '' }); setAsk(null); }}>Добавить ведущего</button>`}</div>
    ${form && html`<form class="row addform" onSubmit=${submit}><label class="field"><span>${form.id ? 'Новое имя' : 'Имя ведущего'}</span><input maxlength="60" autofocus ref=${(el) => { if (el && !el.dataset.f) { el.dataset.f = 1; el.focus(); } }} value=${form.name} onInput=${(e) => setForm({ ...form, name: e.target.value })} /></label><button class="btn" disabled=${busy}>${form.id ? 'Переименовать' : 'Добавить'}</button><button type="button" class="link" onClick=${() => setForm(null)}>Не нужно</button></form>`}
    ${err && html`<p class="error" role="alert">${err}</p>`}
    ${!mins.length ? html`<p style="margin-top:20px">Сначала откройте часы для записи.</p><p style="margin-top:12px"><${A} to="/admin/schedule" class="btn small">Настроить расписание<//></p>` : d.instructors.length > 0 && html`
    <p class="hint muted">${!brush ? 'Выберите имя, а потом занятия в неделе ниже.' : real ? html`Нажимайте на занятия.<span class="mouse"> Мышью можно провести сразу по нескольким: ${over ? 'назначенные тоже заменятся' : 'уже назначенные не изменятся'}.</span>` : 'Нажмите на занятие, чтобы снять с него ведущего.'}
      ${real && !form && html` <button class="link" onClick=${() => setForm({ id: brush, name: nameOf(brush) })}>Переименовать</button> <button class="link" onClick=${remove}>Удалить</button>`}</p>
    <div class="tools"><div class="seg"><button aria-pressed=${!byDate} onClick=${() => { setByDate(false); setAsk(null); }}>Каждую неделю</button><button aria-pressed=${byDate} onClick=${() => { setByDate(true); setAsk(null); }}>Только эта дата</button></div>
      <div class="weeknav"><button aria-label="Предыдущая неделя" disabled=${week <= 0} onClick=${() => { setWeek(week - 1); setDate(addDays(shownDay, -7)); setAsk(null); }}>‹</button><b>${fmt(start, { day: 'numeric', month: 'short' })} – ${fmt(addDays(start, 6), { day: 'numeric', month: 'short' })}</b><button aria-label="Следующая неделя" disabled=${week >= weeks} onClick=${() => { setWeek(week + 1); setDate(addDays(shownDay, 7)); setAsk(null); }}>›</button></div></div>
    <div class="row state"><span class=${empty.length ? 'todo' : ''}>${empty.length ? `Без ведущего: ${empty.length}` : 'Ведущие назначены на все занятия недели'}</span>
      ${real && empty.length > 0 && html`<button class="btn soft small" onClick=${() => put(empty, brush)}>Назначить всем: ${nameOf(brush)}</button>`}
      ${real && html`<label class="check"><input type="checkbox" checked=${over} onChange=${(e) => setOver(e.target.checked)} />Заменять назначенных</label>`}</div>
    <div class="pick"><${Days} light days=${days.map((x) => ({ date: x.date, on: x.cells.some(usable) }))} date=${shownDay} pick=${setDate} /></div>
    <div class="board">${days.map((x) => html`<section key=${x.date} class=${x.date === shownDay ? 'shown' : ''}><h3 class=${x.date === d.today ? 'today' : ''}>${WD[x.w - 1]}, ${Number(x.date.slice(8))}</h3>
      ${x.cells.map((c) => { const who = valueOf(c); const sp = special(c); const n = booked.get(`${c.date}:${c.m}`) || 0; const k = key(c);
        const changed = c.open && (byDate ? draft.dates : draft.weekly).has(k); const swap = c.open && sp !== undefined && sp !== (regular(c) ?? null);
        return html`<button key=${c.m} class=${`turn ${!c.open ? `closed ${busyHours.has(c.m) ? '' : 'thin'}` : who ? 'has' : 'free'} ${changed ? 'changed' : ''} ${ask?.c && ask.c.date === c.date && ask.c.m === c.m ? 'asked' : ''} ${real && who === brush ? 'mine' : ''}`} disabled=${byDate && c.past}
          aria-label=${`${when(c)}: ${c.open ? nameOf(who) : 'закрыто'}${n ? `, записано ${n}` : ''}`}
          onPointerDown=${(e) => { if (e.pointerType === 'mouse' && e.button === 0) paint.current = c; }}
          onPointerEnter=${(e) => { if (e.pointerType === 'mouse' && paint.current) { drag(paint.current); drag(c); } }}
          onClick=${() => tap(c)}><span class="t">${hhmm(c.m)}${n > 0 && html`<i>${n} чел.</i>`}</span>${c.open && html`<span class="n">${who ? nameOf(who) : 'не назначен'}</span>`}${swap && html`<span class="s">${byDate ? 'замена' : `${Number(c.date.slice(8))}-го: ${nameOf(sp)}`}</span>`}</button>`; })}</section>`)}</div>`}
    ${(ask || dirty) && html`<div class="save">${ask ? html`<p style="flex:1 1 260px" role="alert">${ask.text}</p><button class="btn" style=${ask.danger ? 'background:var(--alert)' : ''} disabled=${busy} onClick=${ask.run}>${ask.yes}</button><button class="btn soft" onClick=${() => setAsk(null)}>Не менять</button>`
      : html`<button class="btn" disabled=${busy} onClick=${save}>Сохранить</button><button class="btn soft" onClick=${reset}>Отменить всё</button><span class="muted">Назначено ${sum.add}, заменено ${sum.swap}, снято ${sum.drop}${draft.open.size ? `, открыто часов ${draft.open.size}` : ''}</span>`}</div>`}`;
}

const initials = (name) => { const w = name.split(' ').filter(Boolean); return (w.length > 1 ? w[0][0] + w[1][0] : name.slice(0, 2)); };

// Выбор ведущего для удержанного часа, дня или строки
function WhoLeads({ ask, people, whoOf, onPick, onAdd, onClose }) {
  const box = useRef();
  const down = useRef();   // палец, который удерживал час, отпускают уже над окном: это не закрытие
  const taken = ask.keys.filter((k) => whoOf(k));
  const mixed = taken.length > 0 && taken.length < ask.keys.length;
  const [over, setOver] = useState(!mixed);
  const [name, setName] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const one = ask.keys.length === 1;
  const now = [...new Set(taken.map(whoOf))];
  useEffect(() => { box.current.showModal(); }, []);
  const pick = (id) => onPick(id === null || over ? ask.keys : ask.keys.filter((k) => !whoOf(k)), id);
  const add = async (e) => { e.preventDefault(); setBusy(true); setErr(''); try { pick(await onAdd(name)); } catch (x) { setErr(x.message); setBusy(false); } };
  return html`<dialog class="sheet" ref=${box} aria-labelledby="who" onClose=${onClose} onPointerDown=${(e) => { down.current = e.target; }} onClick=${(e) => { if (e.target === box.current && down.current === box.current) box.current.close(); }}><div>
    <h2 id="who">${ask.label}</h2>
    <p class="muted">${ask.closed ? 'Час закрыт для записи. Выберите ведущего, и он откроется.' : `${one ? '' : `${ask.keys.length} ${plural(ask.keys.length, 'занятие', 'занятия', 'занятий')}. `}${now.length ? `Сейчас: ${now.map((id) => people.find((p) => p.id === id)?.name).join(', ')}.` : 'Ведущий не назначен.'}`} Назначение повторяется каждую неделю.</p>
    ${mixed && html`<label class="check"><input type="checkbox" checked=${over} onChange=${(e) => setOver(e.target.checked)} />Заменить и уже назначенных: ${taken.length}</label>`}
    ${people.length > 0 && html`<div class="chips" role="group" aria-label="Кто ведёт">${people.map((p) => html`<button class="chip" aria-pressed=${now.length === 1 && now[0] === p.id && !mixed} onClick=${() => pick(p.id)}>${p.name}</button>`)}${taken.length > 0 && html`<button class="chip nobody" onClick=${() => pick(null)}>Без ведущего</button>`}</div>`}
    <form class="row addform" onSubmit=${add}><label class="field"><span>Новый ведущий</span><input maxlength="60" value=${name} onInput=${(e) => setName(e.target.value)} /></label><button class="btn" disabled=${busy || !name.trim()}>Добавить и назначить</button></form>
    ${err && html`<p class="error" role="alert">${err}</p>`}
    <button class="link" onClick=${() => box.current.close()}>Закрыть</button></div></dialog>`;
}

function Schedule({ cal, setCal }) {
  const [people, setPeople] = useState(cal.instructors);
  const [who, setWho] = useState(() => new Map(cal.assigned.map(([d, m, i]) => [`${d}:${m}`, i])));
  const [touched, setTouched] = useState(() => new Set());   // кого выбрали здесь: только это и отправляем
  const [ask, setAsk] = useState(null);
  const [name, setName] = useState(cal.businessName);
  const [format, setFormat] = useState(cal.format);
  const [cap, setCap] = useState(cal.format === 'group' ? cal.capacity : 8);
  const [tz, setTz] = useState(cal.timezone);
  const [cells, setCells] = useState(() => new Set(cal.slots.map(([d, m]) => `${d}:${m}`)));
  const [shift, setShift] = useState(cal.slots.length && cal.slots.every(([, m]) => m % 60 === 30) ? 30 : 0);
  const [all, setAll] = useState(cal.slots.some(([, m]) => m < 480 || m >= 1320));
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const first = !cal.slots.length;
  const fill = (days, a, b) => setCells(new Set(days.flatMap((d) => Array.from({ length: b - a }, (_, i) => `${d}:${(a + i) * 60 + shift}`))));
  const move = (s) => {
    const to = (k) => { const [d, m] = k.split(':').map(Number); return `${d}:${Math.floor(m / 60) * 60 + s}`; };
    setShift(s); setCells(new Set([...cells].map(to).filter((k) => Number(k.split(':')[1]) <= 1380)));
    setWho(new Map([...who].map(([k, v]) => [to(k), v]))); setTouched(new Set([...touched].map(to)));
  };
  const hold = (keys, label) => {
    const open = keys.filter((k) => cells.has(k));
    if (!open.length && keys.length > 1) return say('Сначала закрасьте часы, потом назначайте ведущего');
    platform.haptic();
    return setAsk({ keys: open.length ? open : keys, label, closed: !open.length });
  };
  const lead = (keys, id) => {
    setCells(new Set([...cells, ...keys])); setWho(new Map([...who, ...keys.map((k) => [k, id])])); setTouched(new Set([...touched, ...keys]));
    setAsk(null); say('Не забудьте сохранить расписание');
  };
  const addPerson = async (name) => { const r = await api('POST', '/calendar/instructors', { name }); setPeople(r.instructors); return r.id; };
  const save = async () => {
    setBusy(true); setErr('');
    try {
      if (!cells.size) throw new Error('Закрасьте хотя бы один час, иначе клиентам нечего выбрать');
      setCal(await api('PUT', '/calendar', { businessName: name, format, capacity: Number(cap), timezone: tz, slots: [...cells].map((k) => k.split(':').map(Number)),
        assigned: [...touched].filter((k) => cells.has(k)).map((k) => [...k.split(':').map(Number), who.get(k) ?? null]) }));
      setTouched(new Set());
      platform.haptic(); say('Расписание сохранено');
      if (first) go('/admin');
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  return html`<section><h2 style="margin-top:0">Кто приходит на одно время</h2>
      <div class="seg" style="margin-top:12px"><button aria-pressed=${format === 'individual'} onClick=${() => setFormat('individual')}>Один клиент</button><button aria-pressed=${format === 'group'} onClick=${() => setFormat('group')}>Группа</button></div>
      ${format === 'group' && html`<div class="row" style="margin-top:16px"><label for="cap">Мест в группе</label><span class="step"><button aria-label="Меньше мест" onClick=${() => setCap(Math.max(1, Number(cap) - 1))}>−</button><input id="cap" inputmode="numeric" value=${cap} onInput=${(e) => setCap(e.target.value.replace(/\D/g, '').slice(0, 3))} /><button aria-label="Больше мест" onClick=${() => setCap(Math.min(100, Number(cap) + 1))}>+</button></span><${Seats} taken=${0} capacity=${Number(cap) || 1} /></div>`}</section>
    <section class="block"><h2>Когда вы принимаете</h2>
      <p>Закрасьте часы, они повторяются каждую неделю. Нажмите на день или время, чтобы закрасить весь ряд.</p>
      <p>Чтобы выбрать ведущего, удерживайте час, день или время.</p>
      <div class="row" style="margin:14px 0"><button class="btn soft small" onClick=${() => fill([1, 2, 3, 4, 5], 10, 19)}>Будни 10–19</button><button class="btn soft small" onClick=${() => fill([1, 2, 3, 4, 5], 18, 22)}>Вечера будней</button><button class="btn soft small" onClick=${() => fill([6, 7], 11, 17)}>Выходные</button>${cells.size > 0 && html`<button class="link" onClick=${() => setCells(new Set())}>Очистить</button>`}</div>
      <${Week} cells=${cells} onChange=${setCells} from=${all ? 0 : 8} to=${all ? 23 : 21} shift=${shift} onHold=${hold} mark=${(k) => people.find((p) => p.id === who.get(k))?.name || ''} />
      ${ask && html`<${WhoLeads} ask=${ask} people=${people} whoOf=${(k) => (cells.has(k) && who.get(k)) || null} onPick=${lead} onAdd=${addPerson} onClose=${() => setAsk(null)} />`}
      <div class="row"><button class="link" onClick=${() => setAll(!all)}>${all ? 'Показать с 8 до 22' : 'Показать все сутки'}</button><button class="link" onClick=${() => move(shift ? 0 : 30)}>${shift ? 'Начинать ровно в час' : 'Начинать в половину часа'}</button></div></section>
    <section class="block two"><label class="field"><span>Название бизнеса</span><input maxlength="80" value=${name} onInput=${(e) => setName(e.target.value)} /><small class="muted">С названием календарь виден на главной странице, без него открывается только по ссылке.</small></label>
      <label class="field"><span>Часовой пояс</span><select value=${tz} onChange=${(e) => setTz(e.target.value)}>${[...new Set([tz, ...ZONES])].map((z) => html`<option value=${z} selected=${z === tz}>${cityOf(z)}</option>`)}</select></label></section>
    <section class="block"><${PhotoField} src=${cal.photo && photoUrl(cal.slug, cal.photo)}
      onPick=${async (blob) => { const photo = await sendPhoto(blob); setCal((c) => ({ ...c, photo })); say('Фото сохранено'); }}
      onClear=${async () => { await api('DELETE', '/calendar/photo'); setCal((c) => ({ ...c, photo: null })); say('Фото убрано'); }} /></section>
    <div class="save"><button class="btn" disabled=${busy} onClick=${save}>${first ? 'Сохранить и получить ссылку' : 'Сохранить расписание'}</button><span class="muted">${cells.size} ${plural(cells.size, 'час', 'часа', 'часов')} в неделю</span>
      ${err && html`<p class="error" role="alert" style="width:100%">${err}</p>`}</div>
    ${!first && html`<p class="muted">Если закрыть час или уменьшить группу, уже сделанные записи сохранятся.</p>`}`;
}

function Integration() {
  const [d, setD] = useState(null);
  const [url, setUrl] = useState('');
  const [err, setErr] = useState('');
  const load = () => api('GET', '/calendar/integration').then((x) => { setD(x); return x; });
  useEffect(() => { load().then((x) => setUrl(x.url || '')).catch((e) => setErr(e.message)); const id = setInterval(() => document.hidden || load().catch(() => {}), 10000); return () => clearInterval(id); }, []);
  const save = async (e) => { e.preventDefault(); setErr(''); try { await api('PUT', '/calendar/integration', { url }); await load(); say('Адрес сохранён'); } catch (x) { setErr(x.message); } };
  const retry = async (id) => { try { const r = await api('POST', `/calendar/integration/${id}/retry`, {}); setD({ ...d, deliveries: r.deliveries }); } catch (x) { say(x.message); } };
  const ST = { delivered: 'доставлено', pending: 'ждёт повтора', failed: 'не доставлено' };
  const EV = { 'booking.created': 'Новая запись', 'booking.cancelled': 'Отмена записи' };
  if (!d) return err ? html`<p class="error" role="alert">${err}</p>` : null;
  return html`<h2 style="margin-top:0">Передача записей в другую систему</h2>
    <p>Каждая запись и отмена уходит POST-запросом двум получателям независимо. Внутренняя система (в прототипе это встроенная имитация) получает всё, уже ${d.mockReceived}. Ваша CRM получает копию, если указать её адрес.</p>
    <form class="stack" style="margin-top:20px" onSubmit=${save}><label class="field"><span>Адрес вашей CRM, если есть</span><input type="url" placeholder="https://" value=${url} onInput=${(e) => setUrl(e.target.value)} /></label>
      ${err && html`<p class="error" role="alert">${err}</p>`}<button class="btn">Сохранить адрес</button></form>
    <details class="hook" style="margin-top:20px"><summary>Как проверить подпись</summary><p style="margin-top:10px">Заголовок X-Mesto-Signature содержит t и v1. Значение v1 равно HMAC-SHA256 от строки «t.тело» с этим секретом:</p><pre>${d.secret}</pre></details>
    <h2>Последние отправки</h2>
    ${!d.deliveries.length && html`<p>Пока пусто. Запишитесь по своей ссылке, и событие появится здесь.</p>`}
    ${d.deliveries.map((x) => html`<details class="hook" key=${x.id}><summary>${EV[x.event] || x.event}: ${x.payload.client.firstName} ${x.payload.client.lastName}. ${x.destination === 'internal' ? 'Внутренняя система' : 'Ваша CRM'}: <span class=${x.status === 'failed' ? 'error' : 'muted'}>${ST[x.status]}</span></summary>
      ${x.error && html`<p style="margin-top:8px">${x.error}. Попыток: ${x.attempts}</p>`}<pre>${JSON.stringify(x.payload, null, 2)}</pre>
      ${x.status !== 'delivered' && html`<button class="btn soft small" onClick=${() => retry(x.id)}>Отправить ещё раз</button>`}</details>`)}`;
}

// ---------- запись клиента ----------
function Days({ days, date, pick, light }) {
  const box = useRef();
  useEffect(() => { const b = box.current; const x = b?.querySelector('[aria-pressed=true]'); if (x) b.scrollLeft = x.offsetLeft - b.offsetLeft - (b.clientWidth - x.offsetWidth) / 2; }, [date]);
  return html`<div class=${`days ${light ? 'light' : ''}`} ref=${box} role="group" aria-label="Выберите день">${days.map((d) => html`<button key=${d.date} class=${`day ${d.on ? '' : 'none'}`} aria-pressed=${d.date === date} aria-label=${`${longDay(d.date)}${d.note ? `, ${d.note}` : ''}`} onClick=${() => pick(d.date)}><span>${fmt(d.date, { weekday: 'short' })}</span><b>${Number(d.date.slice(8))}</b><span>${d.note || fmt(d.date, { month: 'short' }).replace('.', '')}</span></button>`)}</div>`;
}

function Calendar({ me, setMe, slug }) {
  const [cal, setCal] = useState(null);
  const [err, setErr] = useState('');
  const want = useRef(new URLSearchParams(location.search).get('at'));
  const [date, setDate] = useState(null);
  const [open, setOpen] = useState(want.current);
  const [just, setJust] = useState(null);
  const load = useCallback(() => api('GET', `/public/${slug}`).then((c) => { setCal(c); setErr(''); return c; }), [slug]);
  useEffect(() => {
    load().then((c) => { const hit = c.days.find((d) => d.slots.some((s) => s.startsAt === want.current)) || c.days.find((d) => d.slots.some((s) => s.taken < c.capacity)) || c.days[0]; setDate(hit.date); }).catch((e) => setErr(e.message));
    return live(slug, () => load().catch(() => {}));
  }, [slug]);
  if (err && !cal) return html`<${Top} me=${me} /><main class="narrow page stack"><h1>Не удалось открыть календарь</h1><p>${err}</p><button class="btn" onClick=${() => location.reload()}>Попробовать ещё раз</button></main>`;
  if (!cal || !date) return html`<${Top} me=${me}><div class="narrow head"><h1> </h1></div><//>`;
  const day = cal.days.find((d) => d.date === date) || cal.days[0];
  const any = cal.days.some((d) => d.slots.length);
  const booked = async (s) => { platform.haptic(); setJust(s.startsAt); setOpen(s.startsAt); await load().catch(() => {}); };
  return html`<${Top} me=${me}>${cal.photo && html`<div class="narrow"><img class="cover" src=${photoUrl(cal.slug, cal.photo)} alt="" /></div>`}<div class="narrow head"><h1>${cal.title}</h1>
      <p>${cal.format === 'group' ? `Группа до ${cal.capacity} человек` : 'Индивидуально'}, 60 минут${cal.timezone !== myTz ? `. Время: ${cityOf(cal.timezone)}` : ''}</p></div>
    ${any && html`<${Days} days=${cal.days.map((d) => ({ date: d.date, on: d.slots.length > 0 }))} date=${day.date} pick=${(x) => { setDate(x); setOpen(null); }} />`}<//>
    <main class="narrow page" style="padding-top:22px">
      ${!any ? html`<p>Владелец ещё не открыл часы для записи. Загляните позже.</p>` : html`<h2 style="margin:0 0 6px">${longDay(day.date)}</h2>`}
      ${any && !day.slots.length && html`<p>В этот день записи нет. Выберите другой.</p>`}
      <ul class="slots">${day.slots.map((s) => { const left = cal.capacity - s.taken; const isOpen = open === s.startsAt; const full = left <= 0 && !s.mine; return html`<li class="slot" key=${s.startsAt}>
        <button disabled=${full} aria-expanded=${isOpen} onClick=${() => setOpen(isOpen ? null : s.startsAt)}><time>${s.time}</time><span><${Seats} taken=${s.taken} capacity=${cal.capacity} mine=${s.mine} pop=${just === s.startsAt} />${s.instructor && html`<span class="lead-by">Ведёт ${s.instructor}</span>`}</span><span class="left">${s.mine ? 'вы записаны' : full ? (cal.capacity > 1 ? 'мест нет' : 'занято') : cal.capacity > 1 ? seatsWord(left) : 'свободно'}</span></button>
        ${isOpen && full && html`<div class="open"><p class="error" role="alert">Последнее место только что заняли. Выберите другое время.</p></div>`}
        ${isOpen && !full && html`<div class="open">${s.mine ? html`<div class="done stack" role="status"><p><b>${just === s.startsAt ? 'Готово, вы записаны' : 'Вы записаны на это время'}</b><br/>${longDay(day.date)}, ${s.time}${s.instructor && html`<br/>Ведёт ${s.instructor}`}</p><${A} to="/my" class="btn small">Мои записи<//></div>`
          : html`<${Confirm} me=${me} setMe=${setMe} slug=${slug} slot=${s} label=${`${fmt(day.date, { day: 'numeric', month: 'long' })} в ${s.time}`} onBooked=${() => booked(s)} onStale=${load} />`}</div>`}</li>`; })}</ul></main>`;
}

function Confirm({ me, setMe, slug, slot, label, onBooked, onStale }) {
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const book = async (names) => {
    setBusy(true); setErr('');
    try { await api('POST', `/public/${slug}/bookings`, { startsAt: slot.startsAt, messenger: messenger(), ...names }); await onBooked(); } catch (e) { setErr(e.message); if (e.code === 'auth') { store.set(''); setMe({ ...me, user: null }); } else if (e.code) await onStale().catch(() => {}); } finally { setBusy(false); }
  };
  const box = err && html`<p class="error" role="alert">${err}</p>`;
  if (me.user?.firstName && me.user?.lastName) return html`<div class="stack"><p>${me.user.firstName} ${me.user.lastName}, ${phoneMask(me.user.phone)}</p>${box}<button class="btn" disabled=${busy} onClick=${() => book()}>Записаться на ${label}</button></div>`;
  return html`${box}<p><b>Запись на ${label}</b></p><${PhoneGate} me=${me} after="запись подтвердится сама" onDone=${async (s) => { await book(); setMe({ ...me, user: s.user, hasCalendar: s.hasCalendar }); }} />`;
}

// ---------- кабинет клиента ----------
function Login({ me, setMe, title, note, here }) {
  return html`<${Top} me=${me} here=${here} /><main class="narrow page stack"><h1>${title}</h1>${note && html`<p>${note}</p>`}
    <${PhoneGate} me=${me} names=${false} onDone=${(s) => setMe({ ...me, user: s.user, hasCalendar: s.hasCalendar })} /></main>`;
}
const Logout = ({ setMe }) => html`<button class="link muted" onClick=${async () => { await api('POST', '/auth/logout', { messenger: messenger() }).catch(() => {}); store.set(''); setMe({ user: null, hasCalendar: false }); go('/'); }}>Выйти</button>`;

function My({ me, setMe }) {
  const [list, setList] = useState(null);
  const [ask, setAsk] = useState(null);
  const [err, setErr] = useState('');
  const load = () => api('GET', '/my/bookings').then((r) => setList(r.bookings)).catch((e) => setErr(e.message));
  useEffect(() => { if (me.user) load(); }, [me.user]);
  if (!me.user) return html`<${Login} me=${me} setMe=${setMe} here="my" title="Мои записи" note="Войдите по номеру, на который записывались." />`;
  const cancel = async (b) => { setErr(''); try { await api('DELETE', `/my/bookings/${b.id}`); say('Запись отменена, место свободно'); } catch (e) { setErr(e.message); } setAsk(null); load(); };
  const next = (list || []).filter((b) => b.status === 'active' && !b.past).reverse();
  const old = (list || []).filter((b) => b.status !== 'active' || b.past);
  const when = (b) => `${longDay(b.date)}, ${b.time}${b.timezone !== myTz ? ` (${cityOf(b.timezone)})` : ''}`;
  return html`<${Top} me=${me} here="my" /><main class="narrow page"><h1>Мои записи</h1><p class="muted" style="margin-top:8px">${me.user.firstName} ${me.user.lastName} ${phoneMask(me.user.phone)}</p>
    ${err && html`<p class="error" role="alert">${err}</p>`}
    ${list && !next.length && html`<p style="margin-top:24px">Предстоящих записей нет. Откройте ссылку от студии или мастера либо <${A} to="/">выберите студию на главной<//>.</p>`}
    ${next.map((b) => html`<div class="visit" key=${b.id}><div><b>${when(b)}</b><br/><${A} to=${`/c/${b.slug}`}>${b.title}<//>${b.instructor && html`<br/><span>Ведёт ${b.instructor}</span>`}</div>
      ${ask === b.id ? html`<div class="row"><button class="btn small" style="background:var(--alert)" onClick=${() => cancel(b)}>Да, отменить</button><button class="btn soft small" onClick=${() => setAsk(null)}>Оставить</button></div>` : html`<button class="btn soft small" onClick=${() => setAsk(b.id)}>Отменить</button>`}</div>`)}
    ${old.length > 0 && html`<h2>Прошедшие и отменённые</h2>${old.map((b) => html`<div class="visit old" key=${b.id}><div>${when(b)}<br/><span class="muted">${b.title}</span></div><span class="muted">${b.status === 'cancelled' ? 'отменена' : 'прошла'}</span></div>`)}`}
    <p style="margin-top:40px"><${Logout} setMe=${setMe} /></p></main>`;
}

// ---------- приложение ----------
function App({ first }) {
  const [path, setPath] = useState(pathNow());
  const [me, setMe] = useState(first);
  useEffect(() => { const f = () => setPath(pathNow()); const pop = () => { depth.n = Math.max(0, depth.n - 1); f(); }; addEventListener('route', f); addEventListener('popstate', pop); return () => { removeEventListener('route', f); removeEventListener('popstate', pop); }; }, []);
  useEffect(() => { platform.setBack(depth.n > 0 ? () => history.back() : null); }, [path]);
  const p = path.replace(/\/$/, '') || '/';
  const m = p.match(/^\/c\/([a-z0-9-]+)$/); const a = p.match(/^\/admin(?:\/(schedule|instructors|integration))?$/);
  const view = m ? html`<${Calendar} key=${m[1]} me=${me} setMe=${setMe} slug=${m[1]} />`
    : a ? html`<${Admin} me=${me} setMe=${setMe} tab=${a[1] || ''} />`
    : p === '/my' ? html`<${My} me=${me} setMe=${setMe} />`
    : p === '/start' ? html`<${Start} me=${me} setMe=${setMe} />`
    : p === '/' ? html`<${Landing} me=${me} />`
    : html`<${Top} me=${me} /><main class="narrow page stack"><h1>Такой страницы нет</h1><${A} to="/" class="btn">На главную<//></main>`;
  return html`${view}<${Toast} />`;
}

async function boot() {
  const me = { user: null, hasCalendar: false, profile: null };
  if (platform.initData) {   // в мессенджере источник входа — привязка аккаунта, а не старый токен
    try { const s = await api('POST', '/auth/messenger', messenger()); store.set(s.token || ''); Object.assign(me, s.token ? { user: s.user, hasCalendar: s.hasCalendar } : { profile: s.profile }); } catch (e) { console.warn(e.message); }
  } else if (store.get()) {
    try { Object.assign(me, await api('GET', '/me')); } catch (e) { if (e.status === 401) store.set(''); }
  }
  const slug = platform.startParam;
  let opened = false; try { opened = sessionStorage.getItem('mesto:start') === slug; sessionStorage.setItem('mesto:start', slug); } catch { /* ок */ }
  if (/^[a-z0-9-]{3,64}$/.test(slug) && pathNow() === '/' && !opened) go(`/c/${slug}`, true);
  render(html`<${App} first=${me} />`, document.getElementById('app'));
}
boot();
