/* Мини-приложение "Премия". Чистый JS без сборки. */
(() => {
  'use strict';

  const API_BASE = 'https://premia-bot.fadehost.app';
  const tg = window.Telegram && window.Telegram.WebApp;
  const IN_TG = !!(tg && tg.initData);
  const qs = new URLSearchParams(location.search);
  const DEV_USER = qs.get('dev') || '';
  const $app = document.getElementById('app');
  const $toast = document.getElementById('toast');
  const $modal = document.getElementById('modal');

  const S = { me: null, tab: 'mine', timer: null, form: null, busy: false };

  // ---------- утилиты ----------
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const plural = (n, a, b, c) => {
    const m10 = n % 10, m100 = n % 100;
    if (m10 === 1 && m100 !== 11) return a;
    if (m10 >= 2 && m10 <= 4 && !(m100 >= 12 && m100 <= 14)) return b;
    return c;
  };
  const votesWord = (n) => plural(n, 'голос', 'голоса', 'голосов');
  const hap = (t) => { try { tg && tg.HapticFeedback && tg.HapticFeedback.impactOccurred(t || 'light'); } catch (e) { /* нет */ } };
  const hapN = (t) => { try { tg && tg.HapticFeedback && tg.HapticFeedback.notificationOccurred(t); } catch (e) { /* нет */ } };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function toast(text, err) {
    $toast.textContent = text;
    $toast.className = 'toast' + (err ? ' err' : '');
    $toast.hidden = false;
    clearTimeout(toast.t);
    toast.t = setTimeout(() => { $toast.hidden = true; }, 2600);
    if (err) hapN('error');
  }

  async function ask(text) {
    if (IN_TG && tg.showConfirm) return new Promise((res) => tg.showConfirm(text, res));
    return window.confirm(text);
  }

  // Часовые пояса России: смещение от Москвы (МСК = 0)
  const ZONES = [[-1, 'Калининград'], [0, 'Москва'], [1, 'Самара'], [2, 'Екатеринбург'], [3, 'Омск'], [4, 'Красноярск'],
    [5, 'Иркутск'], [6, 'Якутск'], [7, 'Владивосток'], [8, 'Магадан'], [9, 'Камчатка']];
  const tzLabel = (o) => (o ? 'МСК' + (o > 0 ? '+' : '') + o : 'МСК');
  function fmtDate(ts, tz) {
    const off = Number(tz) || 0;
    const d = new Date((ts + (3 + off) * 3600) * 1000);  // показываем время в поясе премии
    return d.toLocaleString('ru-RU', { timeZone: 'UTC', day: '2-digit', month: 'long', hour: '2-digit', minute: '2-digit' }) + ` (${tzLabel(off)})`;
  }
  function left(ts) {
    const s = ts - Math.floor(Date.now() / 1000);
    if (s <= 0) return 'срок вышел';
    const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    if (d) return `осталось ${d} д. ${h} ч.`;
    if (h) return `осталось ${h} ч. ${m} мин.`;
    return `осталось ${Math.max(m, 1)} мин.`;
  }

  function authQuery() {
    return IN_TG ? 'auth=' + encodeURIComponent(tg.initData) : (DEV_USER ? 'dev=' + DEV_USER : '');
  }

  async function api(path, method, body) {
    const headers = { 'Content-Type': 'application/json' };
    if (IN_TG) headers['X-Init-Data'] = tg.initData;
    else if (DEV_USER) headers['X-Dev-User'] = DEV_USER;
    const r = await fetch(API_BASE + '/api' + path, { method: method || 'GET', headers, body: body ? JSON.stringify(body) : undefined });
    let data = {};
    try { data = await r.json(); } catch (e) { /* пусто */ }
    if (!r.ok) throw new Error(data.error || 'Ошибка ' + r.status);
    return data;
  }

  function confetti() {
    const colors = ['#ffd21f', '#ffb800', '#fff3b0', '#ffffff'];
    for (let i = 0; i < 70; i++) {
      const el = document.createElement('i');
      el.className = 'confetti';
      el.style.left = Math.random() * 100 + 'vw';
      el.style.background = colors[i % colors.length];
      el.style.animationDuration = 1.6 + Math.random() * 1.8 + 's';
      el.style.animationDelay = Math.random() * 0.5 + 's';
      el.style.transform = `rotate(${Math.random() * 360}deg)`;
      document.body.appendChild(el);
      setTimeout(() => el.remove(), 4200);
    }
  }

  // ---------- главная кнопка ----------
  let mainFn = null;
  function setMain(text, fn) {
    mainFn = fn;
    const dock = document.getElementById('dock');
    if (IN_TG && tg.MainButton) {
      if (dock) dock.remove();
      if (!text) { tg.MainButton.hide(); return; }
      tg.MainButton.setParams({ text, color: '#FFD21F', text_color: '#111111', is_active: true, is_visible: true });
    } else {
      if (dock) dock.remove();
      if (!text) return;
      const d = document.createElement('div');
      d.id = 'dock';
      d.className = 'dock';
      d.innerHTML = `<button class="btn primary block" id="dockBtn">${esc(text)}</button>`;
      document.body.appendChild(d);
      d.querySelector('button').onclick = () => mainFn && mainFn();
    }
  }
  function mainBusy(b) {
    S.busy = b;
    if (IN_TG && tg.MainButton) { b ? tg.MainButton.showProgress(false) : tg.MainButton.hideProgress(); }
    const btn = document.getElementById('dockBtn');
    if (btn) btn.disabled = b;
  }

  // ---------- модальное окно ----------
  function openModal(html, mount) {
    $modal.innerHTML = `<div class="sheet">${html}</div>`;
    $modal.hidden = false;
    $modal.onclick = (e) => { if (e.target === $modal) closeModal(); };
    if (mount) mount($modal.querySelector('.sheet'));
  }
  function closeModal() { $modal.hidden = true; $modal.innerHTML = ''; }

  // ---------- фото ----------
  function pickFile() {
    return new Promise((resolve) => {
      const inp = document.createElement('input');
      inp.type = 'file';
      inp.accept = 'image/*';
      inp.onchange = () => resolve(inp.files && inp.files[0]);
      inp.click();
    });
  }
  function compress(file) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      const url = URL.createObjectURL(file);
      img.onload = () => {
        const max = 1280, k = Math.min(1, max / Math.max(img.width, img.height));
        const c = document.createElement('canvas');
        c.width = Math.round(img.width * k);
        c.height = Math.round(img.height * k);
        c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
        URL.revokeObjectURL(url);
        c.toBlob((b) => (b ? resolve(b) : reject(new Error('Не удалось обработать фото'))), 'image/jpeg', 0.85);
      };
      img.onerror = () => reject(new Error('Это не картинка'));
      img.src = url;
    });
  }
  async function uploadPhoto(file) {
    const blob = await compress(file);
    const fd = new FormData();
    fd.append('file', blob, 'photo.jpg');
    const headers = {};
    if (IN_TG) headers['X-Init-Data'] = tg.initData; else if (DEV_USER) headers['X-Dev-User'] = DEV_USER;
    const r = await fetch(API_BASE + '/api/upload', { method: 'POST', headers, body: fd });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || 'Не удалось загрузить фото');
    return data.file_id;
  }
  function photoUi(root) {
    // возвращает объект с текущим file_id; кнопка и превью внутри root
    const st = { id: null };
    const btn = root.querySelector('[data-photo-btn]');
    const prev = root.querySelector('[data-photo-prev]');
    btn.onclick = async () => {
      const f = await pickFile();
      if (!f) return;
      btn.disabled = true;
      btn.textContent = 'Загружаю...';
      try {
        st.id = await uploadPhoto(f);
        prev.innerHTML = `<img class="ava" src="${URL.createObjectURL(f)}" alt="">`;
        btn.textContent = 'Заменить фото';
      } catch (e) {
        toast(e.message, true);
        btn.textContent = 'Добавить фото';
      }
      btn.disabled = false;
    };
    return st;
  }

  // ---------- шапка ----------
  const LOGO = `<svg class="logo" viewBox="0 0 64 64" aria-hidden="true"><defs><linearGradient id="lg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffd21f"/><stop offset="1" stop-color="#ffb800"/></linearGradient></defs><circle cx="32" cy="32" r="30" fill="url(#lg)"/><path d="M32 12l5.6 12 13 1.6-9.6 8.9 2.6 12.9L32 40.7 20.4 47.4 23 34.5l-9.6-8.9 13-1.6z" fill="#0a0a0a"/></svg>`;

  function header(title, back, extra) {
    return `<div class="top">
      ${back ? '<button class="back" data-act="back" aria-label="Назад">‹</button>' : LOGO}
      <div class="grow">${title ? `<div class="brand">${esc(title)}</div>` : '<div class="brand">ТРИ<span>УМФ</span></div>'}</div>
      ${extra || ''}
    </div>`;
  }

  // ---------- роутер ----------
  function clearTimer() {
    if (S.timer) { clearInterval(S.timer); S.timer = null; }
    if (S.tick) { clearInterval(S.tick); S.tick = null; }
    S.live = null;
  }
  function showNav(on) {
    const n = document.getElementById('nav');
    if (n) n.hidden = !on;
  }

  function setBack(show) {
    if (!IN_TG || !tg.BackButton) return;
    if (show) tg.BackButton.show(); else tg.BackButton.hide();
  }
  function goBack() {
    if (history.length > 1) history.back(); else location.hash = '#/';
  }

  async function route() {
    clearTimer();
    closeModal();
    setMain('', null);
    try { tg && tg.disableClosingConfirmation && tg.disableClosingConfirmation(); } catch (e) { /* нет */ }
    // Telegram кладёт в hash свои параметры (#tgWebAppData=...), маршрутом считаем только #/...
    const h = location.hash.startsWith('#/') ? location.hash.slice(1) : '/';
    const [path, query] = h.split('?');
    const params = new URLSearchParams(query || '');
    S.path = path;
    setBack(path !== '/');
    showNav(path === '/');
    if (path === '/') renderNav();
    window.scrollTo(0, 0);
    try {
      let m;
      if (path === '/') await viewHome();
      else if ((m = path.match(/^\/a\/(\d+)$/))) await viewAward(+m[1]);
      else if ((m = path.match(/^\/live\/(\d+)$/))) await viewLive(+m[1]);
      else if (path === '/create') await viewCreate(params.get('from'));
      else if (path === '/profile') await viewProfile();
      else if (path === '/shop') await viewShop();
      else await viewHome();
    } catch (e) {
      $app.innerHTML = header('', path !== '/') + `<div class="empty"><div class="big">😕</div>${esc(e.message)}<br><br><button class="btn" data-act="reload">Повторить</button></div>`;
    }
  }

  // ---------- главная ----------
  const TABS = [['mine', 'Мои'], ['joined', 'Участвую'], ['catalog', 'Каталог'], ['hall', 'Зал славы']];

  function statusChip(a) {
    if (a.status === 'active') return a.ends_at && a.ends_at * 1000 < Date.now()
      ? '<span class="chip r">Срок вышел</span>' : '<span class="chip g">● Идёт</span>';
    if (a.status === 'finished') return '<span class="chip y">🏁 Завершена</span>';
    if (a.status === 'draft') return '<span class="chip r">Ждёт оплаты</span>';
    return '<span class="chip r">Отменена</span>';
  }

  function cardHtml(a) {
    const chips = [];
    if (a.official) chips.push('<span class="chip y">👑 Официальная</span>');
    chips.push(statusChip(a));
    chips.push(`<span class="chip">${a.mode === 'vote' ? '🗳 Голосование' : '⚖️ Судья'}</span>`);
    chips.push(`<span class="chip">👥 ${a.nominees}</span>`);
    if (a.mode === 'vote' && a.votes != null && a.status !== 'draft') chips.push(`<span class="chip">${a.votes} ${votesWord(a.votes)}</span>`);
    if (a.status === 'active' && a.ends_at) chips.push(`<span class="chip">⏳ ${esc(left(a.ends_at))}</span>`);
    const win = a.winners && a.winners.length ? `<div class="winline">🏆 ${a.winners.map(esc).join(', ')}</div>` : '';
    return `<div class="card tap" data-act="open" data-id="${a.id}"><h3>${esc(a.title)}</h3><div class="chips">${chips.join('')}</div>${win}</div>`;
  }

  function profilePhoto() {
    const u = (tg && tg.initDataUnsafe && tg.initDataUnsafe.user) || {};
    return u.photo_url ? `<img src="${esc(u.photo_url)}" alt="" referrerpolicy="no-referrer" onerror="this.remove()">` : '';
  }

  function avatarBtn() {
    const u = (tg && tg.initDataUnsafe && tg.initDataUnsafe.user) || {};
    const letter = esc(((S.me && S.me.name) || u.first_name || '?').trim().charAt(0).toUpperCase());
    const img = u.photo_url ? `<img src="${esc(u.photo_url)}" alt="" referrerpolicy="no-referrer" onerror="this.remove()">` : '';
    return `<button class="avatar" data-act="profile" aria-label="Профиль"><b>${letter}</b>${img}</button>`;
  }

  async function viewHome() {
    if (!S.me) S.me = await api('/me');
    $app.innerHTML = header('', false, avatarBtn()) +
      `<div id="list"><div class="skeleton"></div><div class="skeleton"></div></div>`;
    const data = await api('/awards?tab=' + S.tab);
    const el = document.getElementById('list');
    if (!el) return;
    if (!data.items.length) {
      const first = S.me.price ? `Создайте первую за ${S.me.price} ⭐` : 'Создайте первую';
      const txt = {
        mine: `У вас пока нет премий.<br>${first}`,
        joined: 'Здесь появятся премии, где вы голосовали или участвуете',
        catalog: 'В каталоге пока пусто',
        hall: 'Пока нет завершённых открытых премий',
      }[S.tab];
      el.innerHTML = `<div class="empty"><div class="big">🏆</div>${txt}</div>`;
    } else {
      let items = data.items;
      let done = [];
      if (S.tab === 'mine') {  // завершённые уходят в сворачиваемый блок внизу
        done = items.filter((a) => a.status === 'finished');
        items = items.filter((a) => a.status !== 'finished');
      }
      let html = items.map(cardHtml).join('');
      if (done.length) {
        const open = !!S.doneOpen;
        html += `<div class="fold ${open ? 'open' : ''}" id="fold"><button class="fold-h" data-act="fold"><span>🏁 Завершённые премии · ${done.length}</span><i>›</i></button>`
          + `<div class="fold-b"${open ? '' : ' hidden'}>${done.map(cardHtml).join('')}</div></div>`;
      }
      el.innerHTML = html || '<div class="empty"><div class="big">🏆</div>Активных премий нет</div>';
    }
  }

  // ---------- нижнее меню (liquid glass) ----------
  const ICONS = {
    mine: '<path d="M4 6h16M4 12h16M4 18h10"/>',
    joined: '<circle cx="9" cy="8" r="3.2"/><path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6"/><path d="M16 5.2a3.2 3.2 0 010 6M18 14.3c1.9.8 3 2.6 3 5.7"/>',
    catalog: '<circle cx="12" cy="12" r="9"/><path d="M15.5 8.5l-2 5-5 2 2-5z"/>',
    hall: '<path d="M7 4h10v5a5 5 0 01-10 0z"/><path d="M7 6H4a3 3 0 003 4M17 6h3a3 3 0 01-3 4M12 14v4M8.5 20h7"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
  };
  const NAV = [['mine', 'Мои'], ['joined', 'Участвую'], ['create', ''], ['catalog', 'Каталог'], ['hall', 'Зал славы']];
  const REDUCED = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const canAnim = (el) => !REDUCED && el && typeof el.animate === 'function';

  // жидкий пузырь: при переезде тянется, как капля, и собирается обратно
  function moveBubble(bubble, from, to) {
    const end = `translateX(${to * 100}%)`;
    if (from === to || from == null || !canAnim(bubble)) { bubble.style.transform = end; return; }
    const mid = `translateX(${(from + to) * 50}%)`;
    const dist = Math.abs(to - from);
    bubble.style.transform = end;
    bubble.animate([
      { transform: `translateX(${from * 100}%) scale(1, 1)`, offset: 0 },
      { transform: `${mid} scale(${1 + 0.35 * Math.min(dist, 3)}, .86)`, offset: .45 },
      { transform: `${end} scale(.94, 1.06)`, offset: .78 },
      { transform: `${end} scale(1, 1)`, offset: 1 },
    ], { duration: 460 + dist * 40, easing: 'cubic-bezier(.3, .8, .35, 1)' });
  }

  function ripple(nav, e) {
    if (!canAnim(nav)) return;
    const r = nav.getBoundingClientRect();
    const d = document.createElement('i');
    d.className = 'ripple';
    d.style.left = (e.clientX - r.left) + 'px';
    d.style.top = (e.clientY - r.top) + 'px';
    nav.appendChild(d);
    const an = d.animate([{ transform: 'translate(-50%,-50%) scale(0)', opacity: .55 }, { transform: 'translate(-50%,-50%) scale(1)', opacity: 0 }],
      { duration: 620, easing: 'ease-out' });
    an.onfinish = () => d.remove();
  }

  function popIcon(btn) {
    const svg = btn && btn.querySelector('svg');
    if (!canAnim(svg)) return;
    svg.animate([{ transform: 'scale(1) translateY(0)' }, { transform: 'scale(1.32) translateY(-3px)' }, { transform: 'scale(.94) translateY(0)' }, { transform: 'scale(1)' }],
      { duration: 480, easing: 'ease-out' });
  }

  function renderNav() {
    let n = document.getElementById('nav');
    if (!n) {
      n = document.createElement('nav');
      n.id = 'nav';
      n.className = 'nav';
      n.innerHTML = '<i class="bubble"></i>' + NAV.map(([k, t]) => k === 'create'
        ? `<button data-act="create" aria-label="Создать"><span class="gem"><svg viewBox="0 0 24 24">${ICONS.plus}</svg></span></button>`
        : `<button data-k="${k}" data-act="tab" data-tab="${k}"><svg viewBox="0 0 24 24">${ICONS[k]}</svg><span>${t}</span></button>`).join('');
      n.addEventListener('pointerdown', (e) => ripple(n, e));
      document.body.appendChild(n);
    }
    const key = S.tab;
    const idx = NAV.findIndex(([k]) => k === key);
    const bubble = n.querySelector('.bubble');
    const prev = S.navIdx;
    n.querySelectorAll('button[data-k]').forEach((b) => b.classList.toggle('on', b.dataset.k === key));
    if (idx !== prev) {
      moveBubble(bubble, prev, idx);
      popIcon(n.querySelector(`button[data-k="${key}"]`));
      S.navIdx = idx;
    }
  }

  // ---------- профиль, кошелёк, магазин ----------
  const LEVEL_STEPS = [[0, 'Новичок'], [1, 'Организатор'], [5, 'Опытный организатор'], [15, 'Мастер премий'], [40, 'Легенда премий']];
  const fmtShort = (ts) => new Date(ts * 1000).toLocaleString('ru-RU', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
  const signed = (n) => (n > 0 ? '+' : '') + n;

  async function viewProfile() {
    $app.innerHTML = header('Профиль', true) + '<div class="skeleton"></div><div class="skeleton"></div>';
    if (!S.me) S.me = await api('/me');
    const d = await api('/profile');
    const p = d.profile;
    const li = LEVEL_STEPS.reduce((acc, [need], i) => (p.created >= need ? i : acc), 0);
    const next = LEVEL_STEPS[li + 1];
    const from = LEVEL_STEPS[li][0];
    const pct = next ? Math.min(100, Math.round(((p.created - from) / (next[0] - from)) * 100)) : 100;
    const since = p.since ? new Date(p.since * 1000).toLocaleDateString('ru-RU', { month: 'long', year: 'numeric' }) : '';
    const stat = (icon, val, label) => `<div class="stat"><b>${esc(val)}</b><span>${icon} ${esc(label)}</span></div>`;
    const hist = d.history.length ? d.history.map((h) => `<div class="row"><div class="grow"><div>${esc(h.note || h.kind)}</div><small>${esc(fmtShort(h.created_at))}</small></div>`
      + `<b class="${h.delta >= 0 ? 'pos' : 'neg'}">${signed(h.delta)} ⭐</b></div>`).join('') : '<div class="muted">Операций пока нет</div>';
    const gifts = d.gifts.length ? d.gifts.map((g) => `<div class="row"><div class="grow">${esc(g.title)}<br><small>${esc(fmtShort(g.created_at))}</small></div><b>${g.stars} ⭐</b></div>`).join('')
      : '<div class="muted">Подарков пока нет</div>';
    const badges = p.badges.length ? p.badges.map((b) => `<span class="badge">${b.icon} ${esc(b.title)}</span>`).join('')
      : '<span class="muted">Создайте премию и соберите первые голоса, чтобы получить значки</span>';
    $app.innerHTML = header('Профиль', true, S.me.is_admin ? '<button class="btn sm ghost" data-act="stats">📊</button>' : '') + `
      <div class="hero">
        <div class="ava"><b>${esc((d.name || '?').trim().charAt(0).toUpperCase())}</b>${profilePhoto()}</div>
        <div class="grow"><div class="hname">${esc(d.name)}</div><div class="hlvl">${esc(p.level)}${since ? ` · с ${esc(since)}` : ''}</div></div>
      </div>
      <div class="lvl"><div class="lvl-bar"><i style="width:${pct}%"></i></div>
        <small>${next ? `До уровня «${esc(next[1])}»: ещё ${next[0] - p.created} ${plural(next[0] - p.created, 'премия', 'премии', 'премий')}` : 'Максимальный уровень 🎉'}</small></div>
      <div class="wallet">
        <div><small>Внутренний счёт</small><div class="bal">${p.balance} ⭐</div>${p.pending ? `<small>В ожидании: ${p.pending} ⭐ (придут после завершения премий)</small>` : ''}</div>
        <div class="wbtns"><button class="btn primary sm" data-act="topup">Пополнить</button><button class="btn sm" data-act="shop">🎁 Магазин</button></div>
      </div>
      <h4 class="sec">Статистика</h4>
      <div class="stats">
        ${stat('🏆', p.created, 'премий создано')}${stat('🏁', p.finished, 'завершено')}
        ${stat('⭐', p.earned, 'звёзд получено')}${stat('🎁', p.gifts_stars, 'выведено подарками')}
        ${stat('🗳', p.votes_received, 'голосов за ваши премии')}${stat('💎', p.paid_votes_received, 'платных голосов')}
        ${stat('👥', p.participants, 'участников')}${stat('🥇', p.wins, 'побед')}
      </div>
      <h4 class="sec">Значки</h4><div class="badges">${badges}</div>
      <h4 class="sec">Операции</h4><div class="card">${hist}</div>
      <h4 class="sec">Подарки</h4><div class="card">${gifts}</div>
      <div class="note">Звёзды за платные голоса приходят на счёт после завершения премии. Комиссии бота нет. Потратить их можно на подарки в магазине.</div>
      <div style="height:110px"></div>`;
  }

  function topupSheet() {
    const amounts = [50, 100, 250, 500, 1000, 2500];
    openModal(`<h3>Пополнить счёт</h3><p class="muted">Звёзды поступят на внутренний счёт сразу после оплаты.</p>
      <div class="packs">${amounts.map((n) => `<button class="btn" data-n="${n}">${n} ⭐</button>`).join('')}</div>
      <div class="custom-amt"><input id="tu_own" type="number" inputmode="numeric" min="1" max="10000" placeholder="Своя сумма, ⭐"><button class="btn primary" id="tu_go" data-n="0">Оплатить</button></div>
      <button class="btn ghost block" id="tu_close">Закрыть</button>`, (sheet) => {
      sheet.querySelector('#tu_close').onclick = closeModal;
      sheet.querySelectorAll('[data-n]').forEach((b) => {
        b.onclick = async () => {
          b.disabled = true;
          try {
            const n = +b.dataset.n || Math.floor(+sheet.querySelector('#tu_own').value);
            if (!(n >= 1 && n <= 10000)) { b.disabled = false; toast('Введите сумму от 1 до 10000 ⭐', true); return; }
            const { link } = await api('/topup', 'POST', { stars: n });
            if (!IN_TG || !tg.openInvoice) { toast('Оплата работает только внутри Telegram', true); b.disabled = false; return; }
            closeModal();
            tg.openInvoice(link, async (status) => {
              if (status === 'paid') {
                hapN('success'); toast('Счёт пополнен! ⭐');
                await sleep(1200);
                if (S.path === '/shop') viewShop(true); else if (S.path === '/profile') viewProfile();
              } else if (status !== 'cancelled') toast('Не удалось оплатить', true);
            });
          } catch (e) { b.disabled = false; toast(e.message, true); }
        };
      });
    });
  }

  async function viewShop(keep) {
    if (!keep) $app.innerHTML = header('Магазин подарков', true) + '<div class="skeleton"></div><div class="skeleton"></div>';
    const d = await api('/shop');
    S.shop = d;
    if (d.enabled === false) {
      $app.innerHTML = header('Магазин', true) + `
        <div class="wallet"><div><small>Ваш счёт</small><div class="bal">${d.balance} ⭐</div></div>
          <div class="wbtns"><button class="btn primary sm" data-act="topup">Пополнить</button></div></div>
        <div class="empty"><div class="big">🎁</div>Здесь пока ничего нет<br><small class="muted">${esc(d.stub || '')}</small></div>`;
      return;
    }
    const f = S.shopF || 'all';
    let items = d.items;
    if (f === 'bear') items = items.filter((g) => g.bear);
    else if (f === 'lim') items = items.filter((g) => g.limited);
    const chip = (k, t) => `<button class="tab ${f === k ? 'on' : ''}" data-act="shopf" data-f="${k}">${t}</button>`;
    const cards = items.map((g) => {
      const tag = g.sold_out ? '<em class="gt out">раскуплен</em>' : g.limited ? `<em class="gt">⏳ ${g.remaining != null ? 'осталось ' + g.remaining : 'временный'}</em>` : '';
      const dis = g.sold_out || d.balance < g.stars;
      return `<button class="gift ${dis ? 'dis' : ''}" data-act="gift" data-id="${esc(g.id)}"><span class="ge">${esc(g.emoji)}</span>${tag}<b>${g.stars} ⭐</b></button>`;
    }).join('');
    $app.innerHTML = header('Магазин подарков', true) + `
      <div class="wallet"><div><small>Ваш счёт</small><div class="bal">${d.balance} ⭐</div></div>
        <div class="wbtns"><button class="btn primary sm" data-act="topup">Пополнить</button></div></div>
      <div class="tabs">${chip('all', 'Все')}${chip('bear', '🧸 Мишки')}${chip('lim', '⏳ Временные')}</div>
      ${items.length ? `<div class="gifts">${cards}</div>` : '<div class="empty"><div class="big">🎁</div>Здесь пока ничего нет</div>'}
      <div class="note">Подарок придёт к вам в Telegram от бота. Звёзды списываются с внутреннего счёта.</div>
      <div style="height:110px"></div>`;
  }

  async function buyGift(id) {
    const g = S.shop && S.shop.items.find((x) => x.id === id);
    if (!g) return;
    if (g.sold_out) { toast('Этот подарок раскуплен', true); return; }
    if (S.shop.balance < g.stars) { toast(`Не хватает ${g.stars - S.shop.balance} ⭐, пополните счёт`, true); topupSheet(); return; }
    if (!(await ask(`Купить подарок ${g.emoji} за ${g.stars} ⭐?`))) return;
    try {
      await api('/shop/buy', 'POST', { gift_id: id });
      hapN('success'); toast('Подарок отправлен! 🎁');
      confetti();
    } catch (e) { toast(e.message, true); }
    viewShop(true);
  }

  // ---------- страница премии ----------
  async function viewAward(id, silent) {
    if (!S.me) S.me = await api('/me');
    const a = await api('/awards/' + id);
    const y = window.scrollY;
    $app.innerHTML = renderAward(a);
    if (silent) window.scrollTo(0, y);
    setMain('', null);
    if (a.status === 'draft' && a.is_owner) {
      setMain(S.me.free ? 'Запустить премию' : `Оплатить ${S.me.price} ⭐ и запустить`, () => payFlow(a.id));
    }
    if (a.status === 'active' || a.status === 'draft') {
      S.timer = setInterval(async () => {
        if (!$modal.hidden || document.hidden || S.busy) return;
        const ae = document.activeElement;
        if (ae && /INPUT|TEXTAREA/.test(ae.tagName)) return;
        try {
          const fresh = await api('/awards/' + id);
          const y2 = window.scrollY;
          $app.innerHTML = renderAward(fresh);
          window.scrollTo(0, y2);
        } catch (e) { /* пропускаем */ }
      }, 8000);
    }
  }

  function renderAward(a) {
    const chips = [];
    if (a.official) chips.push('<span class="chip y">👑 Официальная</span>');
    chips.push(statusChip(a));
    chips.push(`<span class="chip">${a.mode === 'vote' ? '🗳 Голосование' : '⚖️ Судья выбирает'}</span>`);
    if (a.status === 'active' && a.ends_at) chips.push(`<span class="chip">⏳ ${esc(left(a.ends_at))}</span>`);
    if (a.hidden) chips.push('<span class="chip">🙈 Результаты скрыты</span>');
    if (a.vote_price) chips.push(`<span class="chip y">💎 ${a.vote_price} ⭐ за голос</span>`);
    else if (a.mode === 'vote' && a.anti_bot) chips.push('<span class="chip g">🛡 Поиск накрутки</span>');

    let sub = '';
    if (a.sub_required && !a.subscribed && a.mode === 'vote') {
      const need = (a.missing && a.missing.length) ? a.missing : (a.channel && a.channel.username ? [{ title: a.channel.title || 'канал', username: a.channel.username }] : []);
      const links = need.filter((r) => r.username).map((r) => `<button class="btn sm primary" data-act="channel" data-u="${esc(r.username)}">${esc(r.title)}</button>`).join('');
      sub = `<div class="card" style="margin-top:10px"><b>🔒 Нужна подписка</b><div class="muted small" style="margin:6px 0 10px">Чтобы голосовать, подпишитесь: ${need.map((r) => esc(r.title)).join(', ')}</div>
        <div class="row" style="flex-wrap:wrap;gap:8px">${links}<button class="btn sm" data-act="refresh">Я подписался</button></div></div>`;
    }

    const showVotes = a.mode === 'vote' && !a.hidden;
    let noms = a.nominees.slice();
    if (showVotes) noms.sort((x, y) => (y.votes || 0) - (x.votes || 0) || x.id - y.id);
    const total = a.total || 0;
    const nomsHtml = noms.map((n) => {
      const pct = showVotes && total ? Math.round((n.votes / total) * 100) : 0;
      const ava = n.photo
        ? `<img class="ava" src="/api/nphoto/${n.id}?${authQuery()}" alt="" loading="lazy">`
        : `<div class="ava">${esc((n.name || '?').trim().charAt(0).toUpperCase())}</div>`;
      const mineVote = a.my_vote === n.id;
      const acts = [];
      if (a.can_vote && a.vote_price && !(a.sub_required && !a.subscribed)) {
        acts.push(`<button class="btn sm primary" data-act="buy" data-id="${a.id}" data-n="${n.id}" data-name="${esc(n.name)}">⭐ Купить голос</button>`);
      } else if (a.can_vote && !(a.sub_required && !a.subscribed)) {
        acts.push(mineVote
          ? '<button class="btn sm primary" disabled>✓ Ваш голос</button>'
          : `<button class="btn sm primary" data-act="vote" data-id="${a.id}" data-n="${n.id}">${a.my_vote ? 'Сменить голос' : 'Голосовать'}</button>`);
      }
      if (a.is_owner && a.status === 'active' && a.mode === 'judge') {
        acts.push(`<button class="btn sm primary" data-act="pick" data-id="${a.id}" data-n="${n.id}" data-name="${esc(n.name)}">🏆 Победитель</button>`);
      }
      if (a.is_owner && (a.status === 'active' || a.status === 'draft')) {
        acts.push(`<button class="btn sm danger" data-act="rmnom" data-id="${a.id}" data-n="${n.id}">Убрать</button>`);
      }
      return `<div class="nom ${n.winner ? 'win' : ''} ${mineVote ? 'mine-vote' : ''}">
        ${showVotes ? `<div class="fill" style="width:${pct}%"></div>` : ''}
        <div class="row">${ava}<div class="grow"><div class="name">${n.winner ? '🏆 ' : ''}${esc(n.name)}${n.mine ? ' <span class="chip y">это вы</span>' : ''}</div>
          ${n.description ? `<div class="desc">${esc(n.description)}</div>` : ''}
          ${showVotes ? `<div class="desc">${n.votes} ${votesWord(n.votes)}</div>` : ''}</div>
          ${showVotes ? `<div class="pct">${pct}%</div>` : ''}</div>
        ${acts.length ? `<div class="actions">${acts.join('')}</div>` : ''}</div>`;
    }).join('') || '<div class="empty">Участников пока нет</div>';

    let join = '';
    if (a.can_join && !a.already_in) join = `<button class="btn block" style="margin-top:12px" data-act="join" data-id="${a.id}">➕ Участвовать в премии</button>`;

    let panel = '';
    if (a.is_owner) {
      const g = [];
      if (a.status === 'draft') {
        g.push(`<button class="btn danger" data-act="cancel" data-id="${a.id}">🗑 Удалить черновик</button>`);
      } else if (a.status === 'active') {
        g.push(`<button class="btn" data-act="addnom" data-id="${a.id}">➕ Участник</button>`);
        g.push(`<button class="btn" data-act="edit" data-id="${a.id}">✏️ Изменить</button>`);
        g.push(`<button class="btn" data-act="share" data-id="${a.id}">📤 В любой чат</button>`);
        g.push(`<button class="btn" data-act="multi" data-id="${a.id}">📣 В несколько чатов</button>`);
        if (a.mode === 'vote') g.push(`<button class="btn" data-act="widget" data-id="${a.id}">📊 Виджет-топ в личку</button>`);
        if (!a.hidden) {
          g.push(`<button class="btn" data-act="export" data-id="${a.id}" data-kind="img">🖼 Картинка итогов</button>`);
          g.push(`<button class="btn" data-act="export" data-id="${a.id}" data-kind="csv">📄 Таблица CSV</button>`);
        }
        g.push(`<button class="btn" data-act="tobot" data-id="${a.id}">⚙️ Управление в боте</button>`);
        if (a.mode === 'vote') g.push(`<button class="btn primary" data-act="finish" data-id="${a.id}">🏁 Завершить</button>`);
        g.push(`<button class="btn danger" data-act="cancel" data-id="${a.id}">🗑 Отменить</button>`);
      } else if (a.status === 'finished') {
        g.push(`<button class="btn" data-act="share" data-id="${a.id}">📤 Поделиться итогами</button>`);
        g.push(`<button class="btn" data-act="export" data-id="${a.id}" data-kind="img">🖼 Картинка итогов</button>`);
        g.push(`<button class="btn" data-act="export" data-id="${a.id}" data-kind="csv">📄 Таблица CSV</button>`);
        g.push(`<button class="btn" data-act="repeat" data-id="${a.id}">🔁 Повторить премию</button>`);
      }
      const codeBox = (a.status === 'active' || a.status === 'finished') ? `<div class="codebox"><div class="small muted">Код для inline: напишите в любом чате</div>
        <div class="code">${esc(a.inline)}</div><div class="row" style="margin-top:8px"><button class="btn sm" data-act="copycode" data-text="${esc(a.inline)}">📋 Скопировать</button>
        <button class="btn sm" data-act="inlinecode" data-code="${esc(a.code)}">✉️ Вставить в чат</button></div></div>` : '';
      let flag = '';
      if (a.mode === 'vote' && a.anti_bot && !a.vote_price && (a.suspects || a.flagged || a.status === 'active')) {
        flag = `<div class="codebox" style="margin:0 0 12px"><b>🛡 Защита от накрутки</b>
          <div class="small muted" style="margin:6px 0">${a.suspects ? `Подозрительных голосов: <b>${a.suspects}</b> (пока засчитаны)` : 'Подозрительных голосов нет'}${a.flagged ? `<br>Отсеяно: <b>${a.flagged}</b>` : ''}</div>
          <div class="row" style="flex-wrap:wrap">${a.suspects ? `<button class="btn sm primary" data-act="susp" data-id="${a.id}" data-do="remove">Отсеять подозрительные</button>` : ''}
          ${a.flagged ? `<button class="btn sm" data-act="susp" data-id="${a.id}" data-do="restore">↩️ Вернуть</button>` : ''}
          ${a.status === 'active' ? `<button class="btn sm ${a.anti_bot_auto ? 'primary' : ''}" data-act="autobot" data-id="${a.id}" data-v="${a.anti_bot_auto ? 0 : 1}">🤖 Автоотсев: ${a.anti_bot_auto ? 'вкл' : 'выкл'}</button>` : ''}</div></div>`;
      }
      if (g.length) panel = `<div class="panel"><h3>Управление</h3>${flag}<div class="grid">${g.join('')}</div>${codeBox}</div>`;
    } else if (a.status === 'active' || a.status === 'finished') {
      panel = `<div class="panel"><div class="grid"><button class="btn" data-act="sharelink" data-link="${esc(a.link)}">📤 Поделиться</button></div></div>`;
    }

    const win = a.status === 'finished' ? a.nominees.filter((n) => n.winner) : [];
    const winBox = win.length
      ? `<div class="sum" style="margin-top:0;margin-bottom:6px">🏆 ${win.length > 1 ? 'Победители' : 'Победитель'}: ${win.map((w) => esc(w.name)).join(', ')}</div>`
      : (a.status === 'finished' ? '<div class="sum" style="margin-top:0">Победитель не определён: никто не проголосовал</div>' : '');

    return header('', true) + `<div class="hero"><h1>${esc(a.title)}</h1>${a.description ? `<p>${esc(a.description)}</p>` : ''}
      <div class="chips">${chips.join('')}</div>
      <div class="muted small" style="margin-top:8px">👤 ${esc(a.owner_name)}${a.mode === 'vote' && a.total != null ? ` · всего ${a.total} ${votesWord(a.total)}` : ''}${a.ends_at ? ` · до ${esc(fmtDate(a.ends_at, a.tz))}` : ''}</div></div>
      ${a.status === 'active' || a.status === 'finished' ? `<button class="btn live-btn block" data-act="live" data-id="${a.id}"><span class="dot"></span> Прямой эфир${a.status === 'finished' ? ': повтор' : ''}</button>` : ''}
      ${winBox}${sub}${nomsHtml}${join}${panel}`;
  }

  // ---------- оплата ----------
  async function payFlow(id) {
    if (S.busy) return;
    mainBusy(true);
    try {
      const { link } = await api(`/awards/${id}/invoice`, 'POST', {});
      if (!IN_TG || !tg.openInvoice) { toast('Оплата работает только внутри Telegram', true); mainBusy(false); return; }
      tg.openInvoice(link, async (status) => {
        if (status === 'paid') {
          hapN('success');
          for (let i = 0; i < 12; i++) {
            const a = await api('/awards/' + id).catch(() => null);
            if (a && a.status === 'active') break;
            await sleep(1000);
          }
          mainBusy(false);
          confetti();
          toast('Премия запущена! 🎉');
          if (location.hash === '#/a/' + id) route(); else location.hash = '#/a/' + id;
        } else {
          mainBusy(false);
          toast(status === 'cancelled' ? 'Оплата отменена' : 'Не удалось оплатить', status !== 'cancelled');
          if (location.hash !== '#/a/' + id) location.hash = '#/a/' + id;
        }
      });
    } catch (e) {
      mainBusy(false);
      toast(e.message, true);
    }
  }

  // ---------- создание ----------
  const blank = () => ({ title: '', description: '', mode: 'vote', join_open: false, hide_results: false, public: false, show_owner: false, tz: 0, official: false, hours: 24, nominees: '', anti_bot: true, anti_bot_auto: false, vote_price: 0, multi_vote: true, pin_posts: false, result_image: true, reqs: [], custom: false, ends_local: '' });
  const PRICES = [0, 1, 5, 10, 25, 50];
  const HOURS = [[1, '1 час'], [6, '6 часов'], [24, '24 часа'], [72, '3 дня'], [168, '7 дней'], [720, '30 дней'], [0, 'Без срока']];

  async function viewCreate(from) {
    S.me = await api('/me');
    S.form = blank();
    if (!from && S.me.prefs) Object.assign(S.form, S.me.prefs);  // настройки прошлой премии
    if (!from) S.form.reqs = (S.me.saved_reqs || []).slice();  // условия подписки из прошлых премий
    if (from) {
      const a = await api('/awards/' + from);
      Object.assign(S.form, {
        title: a.title, description: a.description, mode: a.mode, join_open: a.join_open,
        hide_results: a.hide_results, public: a.public, anti_bot: a.anti_bot, anti_bot_auto: a.anti_bot_auto, vote_price: a.vote_price, multi_vote: a.multi_vote !== false, pin_posts: !!a.pin_posts, result_image: a.result_image !== false, reqs: (a.reqs || []).slice(), show_owner: !!a.show_owner, tz: a.tz || 0,
        nominees: a.nominees.map((n) => n.name + (n.description ? ' - ' + n.description : '')).join('\n'),
      });
    } else {
      try {
        const saved = await new Promise((res) => {
          if (IN_TG && tg.CloudStorage && tg.CloudStorage.getItem) tg.CloudStorage.getItem('draft', (e, v) => res(e ? null : v));
          else res(localStorage.getItem('draft'));
        });
        if (saved) Object.assign(S.form, JSON.parse(saved));
      } catch (e) { /* без черновика */ }
    }
    try { tg && tg.enableClosingConfirmation && tg.enableClosingConfirmation(); } catch (e) { /* нет */ }
    try { tg && tg.disableVerticalSwipes && tg.disableVerticalSwipes(); } catch (e) { /* нет */ }
    drawCreate();
  }

  function saveDraft() {
    clearTimeout(saveDraft.t);
    saveDraft.t = setTimeout(() => {
      const v = JSON.stringify(S.form);
      try {
        if (IN_TG && tg.CloudStorage && tg.CloudStorage.setItem) tg.CloudStorage.setItem('draft', v);
        else localStorage.setItem('draft', v);
      } catch (e) { /* не страшно */ }
    }, 600);
  }
  function clearDraft() {
    try {
      if (IN_TG && tg.CloudStorage && tg.CloudStorage.removeItem) tg.CloudStorage.removeItem('draft');
      else localStorage.removeItem('draft');
    } catch (e) { /* нет */ }
  }

  function opt(key, title, sub) {
    return `<button class="opt ${S.form[key] ? 'on' : ''}" data-act="toggle" data-k="${key}"><div class="t"><b>${title}</b><small>${sub}</small></div><div class="sw"></div></button>`;
  }

  function drawCreate() {
    const f = S.form, me = S.me;
    const free = f.official || me.free;
    const note = free ? ''
      : me.credits > 0 ? `🎁 Будет использован бесплатный запуск (осталось ${me.credits})`
        : `Стоимость запуска: ${me.price} ⭐`;
    const y = window.scrollY;
    $app.innerHTML = header('Новая премия', true) + `
      <label class="field"><span>Название</span><input type="text" id="f_title" maxlength="100" placeholder="Например: Лучший игрок сезона" value="${esc(f.title)}"></label>
      <label class="field"><span>Описание (необязательно)</span><textarea id="f_desc" maxlength="500" placeholder="За что премия, правила">${esc(f.description)}</textarea></label>
      <div class="field"><span>Как выбираем победителя</span>
        <div class="seg"><button class="${f.mode === 'vote' ? 'on' : ''}" data-act="mode" data-m="vote">🗳 Голосование</button>
        <button class="${f.mode === 'judge' ? 'on' : ''}" data-act="mode" data-m="judge">⚖️ Судья (вы)</button></div></div>
      <label class="field"><span>Участники (по одному в строке, описание после « - »)</span>
        <textarea id="f_noms" placeholder="Иван Петров - лучший игрок&#10;Мария Сидорова">${esc(f.nominees)}</textarea></label>
      <div class="field"><span>Таймер: завершить через</span><div class="pills">${HOURS.map(([h, t]) => `<button class="pill ${!f.custom && f.hours === h ? 'on' : ''}" data-act="hours" data-h="${h}">${t}</button>`).join('')}
        <button class="pill ${f.custom ? 'on' : ''}" data-act="custom">📅 Своя дата</button></div>
        ${f.custom ? `<input type="datetime-local" id="f_end" value="${esc(f.ends_local)}" style="margin-top:10px">` : ''}</div>
      <label class="field"><span>Часовой пояс (в скобках разница с Москвой)</span>
        <select id="f_tz">${ZONES.map(([o, n]) => `<option value="${o}" ${f.tz === o ? 'selected' : ''}>${n} (${tzLabel(o)})</option>`).join('')}</select></label>
      ${f.mode === 'vote' ? `<div class="field"><span>Цена голоса</span><div class="pills">${PRICES.map((p) => `<button class="pill ${f.vote_price === p ? 'on' : ''}" data-act="price" data-p="${p}">${p ? p + ' ⭐' : 'Бесплатно'}</button>`).join('')}</div></div>` : ''}
      <div class="field"><span>Нужна подписка (чаты и каналы)</span>
        <div class="chips">${(f.reqs || []).map((r, i) => `<span class="chip y">${esc(r.title)} <button class="x" data-act="reqdel" data-i="${i}" aria-label="Убрать">✕</button></span>`).join('') || '<span class="muted small">Условий нет, голосовать может любой</span>'}</div>
        ${(f.reqs || []).length < 5 ? `<div class="custom-amt"><input id="f_req" placeholder="t.me/канал или @канал"><button class="btn" data-act="reqadd">Добавить</button></div>
        <div class="muted small">Бот должен быть в этом чате (в канале администратором), иначе не сможет проверить подписку. Условия сохранятся для следующих премий.</div>` : ''}</div>
      <div class="field"><span>Настройки</span>
        ${opt('join_open', 'Заявки от участников', 'Любой сможет добавить себя по ссылке')}
        ${f.mode === 'vote' ? opt('hide_results', 'Скрыть результаты', 'Счёт виден только после завершения') : ''}
        ${opt('public', 'Показать в каталоге', 'Премию увидят все пользователи бота')}
        ${opt('result_image', '🖼 Картинка с итогами', 'После завершения бот ответит на пост картинкой с пьедесталом и победителями')}
        ${opt('pin_posts', '📌 Закреплять пост', 'Бот закрепит пост в группе или канале (нужно право закреплять) и сам открепит, когда премия закончится')}
        ${opt('show_owner', '👤 Показывать организатора', 'Строка «Организатор» в посте')}
        ${f.mode === 'vote' && f.vote_price ? opt('multi_vote', '🔁 Можно голосовать несколько раз', 'Один человек может купить голоса много раз. Если выключить, один платный голос на человека') : ''}
        ${f.mode === 'vote' && !f.vote_price ? opt('anti_bot', '🛡 Поиск накрутки ботами', 'Бот заметит серии голосов от пустых аккаунтов и предложит их отсеять') : ''}
        ${f.mode === 'vote' && !f.vote_price && f.anti_bot ? opt('anti_bot_auto', '🤖 Сразу отсеивать ботов', 'Подозрительные голоса не засчитываются автоматически') : ''}
      </div>
      ${note ? `<div class="sum">${note}</div>` : ''}`;
    window.scrollTo(0, y);
    setMain(free ? 'Запустить премию' : `Оплатить ${me.price} ⭐ и запустить`, submitCreate);
  }

  function readForm() {
    const g = (id) => { const e = document.getElementById(id); return e ? e.value : null; };
    if (g('f_title') !== null) S.form.title = g('f_title');
    if (g('f_desc') !== null) S.form.description = g('f_desc');
    if (g('f_noms') !== null) S.form.nominees = g('f_noms');
    if (g('f_end') !== null) S.form.ends_local = g('f_end');
    if (g('f_tz') !== null) S.form.tz = parseInt(g('f_tz'), 10) || 0;
  }

  async function submitCreate() {
    if (S.busy) return;
    readForm();
    const f = S.form;
    if (!f.title.trim()) return toast('Введите название', true);
    const lines = f.nominees.split('\n').map((s) => s.trim()).filter(Boolean);
    if (!lines.length && !f.join_open) return toast('Добавьте участников или включите заявки', true);
    let endsAt = 0;
    if (f.custom) {
      // введённое время считаем временем выбранного пояса, а не часового пояса телефона
      endsAt = f.ends_local ? Math.floor(Date.parse(f.ends_local + ':00Z') / 1000) - (3 + (f.tz || 0)) * 3600 : 0;
      if (!endsAt || endsAt < Date.now() / 1000 + 60) return toast('Выберите дату в будущем', true);
    }
    mainBusy(true);
    try {
      const res = await api('/awards', 'POST', {
        title: f.title, description: f.description, mode: f.mode, join_open: f.join_open,
        hide_results: f.mode === 'vote' && f.hide_results, public: f.public, show_owner: f.show_owner, tz: f.tz || 0, official: f.official,
        hours: f.custom ? 0 : f.hours, ends_at: endsAt, nominees: f.nominees, reqs: f.reqs || [],
        vote_price: f.mode === 'vote' ? f.vote_price : 0, multi_vote: f.multi_vote !== false, pin_posts: !!f.pin_posts, result_image: f.result_image !== false, anti_bot: f.anti_bot, anti_bot_auto: f.anti_bot && f.anti_bot_auto,
      });
      clearDraft();
      try { tg && tg.disableClosingConfirmation && tg.disableClosingConfirmation(); } catch (e) { /* нет */ }
      if (res.how === 'pay') {
        mainBusy(false);
        await payFlow(res.id);
      } else {
        mainBusy(false);
        hapN('success');
        confetti();
        toast('Премия запущена! 🎉');
        location.replace('#/a/' + res.id);
      }
    } catch (e) {
      mainBusy(false);
      toast(e.message, true);
    }
  }

  // ---------- модальные формы ----------
  function nomineeForm(title, id, isJoin) {
    const pre = isJoin && S.me ? esc(S.me.name) : '';
    openModal(`<h3>${title}</h3>
      <label class="field"><span>Имя</span><input type="text" id="m_name" maxlength="60" value="${pre}" placeholder="Имя или название"></label>
      <label class="field"><span>Описание (необязательно)</span><input type="text" id="m_desc" maxlength="200" placeholder="Коротко"></label>
      <div class="photo-pick"><span data-photo-prev></span><button class="btn sm" data-photo-btn>Добавить фото</button></div>
      <button class="btn primary block" style="margin-top:18px" id="m_ok">${isJoin ? 'Подать заявку' : 'Добавить'}</button>`, (root) => {
      const ph = photoUi(root);
      root.querySelector('#m_ok').onclick = async (ev) => {
        const name = root.querySelector('#m_name').value.trim();
        if (!name) return toast('Введите имя', true);
        ev.target.disabled = true;
        try {
          await api(`/awards/${id}/${isJoin ? 'join' : 'nominees'}`, 'POST', {
            name, description: root.querySelector('#m_desc').value, photo: ph.id,
          });
          closeModal();
          hapN('success');
          toast(isJoin ? 'Вы в списке участников!' : 'Участник добавлен');
          viewAward(id, true);
        } catch (e) { ev.target.disabled = false; toast(e.message, true); }
      };
    });
  }

  function editForm(id, a) {
    openModal(`<h3>Изменить премию</h3>
      <label class="field"><span>Название</span><input type="text" id="e_title" maxlength="100" value="${esc(a.title)}"></label>
      <label class="field"><span>Описание</span><textarea id="e_desc" maxlength="500">${esc(a.description)}</textarea></label>
      <div class="field"><span>Срок</span><div class="pills">
        <button class="pill" data-ext="24">+1 день</button><button class="pill" data-ext="168">+7 дней</button><button class="pill" data-ext="clear">Убрать срок</button></div></div>
      <button class="btn primary block" style="margin-top:18px" id="e_ok">Сохранить</button>`, (root) => {
      let extend = 0, clear = false;
      root.querySelectorAll('[data-ext]').forEach((b) => {
        b.onclick = () => {
          root.querySelectorAll('[data-ext]').forEach((x) => x.classList.remove('on'));
          b.classList.add('on');
          if (b.dataset.ext === 'clear') { clear = true; extend = 0; } else { clear = false; extend = +b.dataset.ext; }
        };
      });
      root.querySelector('#e_ok').onclick = async () => {
        try {
          await api(`/awards/${id}/edit`, 'POST', {
            title: root.querySelector('#e_title').value, description: root.querySelector('#e_desc').value,
            extend_hours: extend, clear_deadline: clear,
          });
          closeModal();
          toast('Сохранено');
          viewAward(id, true);
        } catch (e) { toast(e.message, true); }
      };
    });
  }

  // ---------- общие действия ----------
  async function shareAward(id) {
    try {
      const r = await api(`/awards/${id}/share`, 'POST', {});
      if (IN_TG && tg.shareMessage && tg.isVersionAtLeast && tg.isVersionAtLeast('8.0')) {
        tg.shareMessage(r.message_id, () => { /* готово */ });
        return;
      }
    } catch (e) { /* упадём в запасной вариант */ }
    const a = await api('/awards/' + id);
    shareLink(a.link, a.title);
  }
  function shareLink(link, title) {
    const url = 'https://t.me/share/url?url=' + encodeURIComponent(link) + '&text=' + encodeURIComponent(title ? '🏆 ' + title : '🏆 Премия');
    if (IN_TG && tg.openTelegramLink) tg.openTelegramLink(url); else window.open(url, '_blank');
  }

  // ---------- платные голоса ----------
  async function buySheet(aid, nid, name) {
    const a = await api('/awards/' + aid);
    openModal(`<h3>💎 Голоса за «${esc(name)}»</h3><div class="muted small">Один голос стоит ${a.vote_price} ⭐.${a.multi_vote === false ? ' В этой премии один платный голос на человека.' : ' Можно голосовать много раз.'}</div>
      <div class="stack" style="margin-top:14px">${a.packs.map((q) => `<button class="btn block" data-pack="${q}">${q} ${plural(q, 'голос', 'голоса', 'голосов')} - ${a.vote_price * q} ⭐</button>`).join('')}</div>`, (root) => {
      root.querySelectorAll('[data-pack]').forEach((b) => {
        b.onclick = async () => {
          b.disabled = true;
          try {
            const { link } = await api(`/awards/${aid}/vote_invoice`, 'POST', { nominee_id: nid, qty: +b.dataset.pack });
            if (!IN_TG || !tg.openInvoice) { toast('Оплата работает только внутри Telegram', true); b.disabled = false; return; }
            closeModal();
            tg.openInvoice(link, async (status) => {
              if (status === 'paid') { hapN('success'); toast('Голоса засчитаны! 💎'); await sleep(1200); viewAward(aid, true); }
              else if (status !== 'cancelled') toast('Не удалось оплатить', true);
            });
          } catch (e) { b.disabled = false; toast(e.message, true); }
        };
      });
    });
  }

  // ---------- публикация в несколько чатов ----------
  async function multiSheet(aid) {
    openModal('<h3>📣 Публикация в чаты</h3><div class="skeleton"></div>');
    let data;
    try { data = await api('/chats'); } catch (e) { closeModal(); return toast(e.message, true); }
    if (!data.items.length) {
      $modal.querySelector('.sheet').innerHTML = `<h3>📣 Публикация в чаты</h3><p class="muted">Пока нет чатов. Добавьте бота в группы и каналы (в канале сделайте администратором с правом публиковать сообщения), и они появятся здесь.<br><br>Или вставляйте премию вручную по коду в любом чате.</p>`;
      return;
    }
    const sel = new Set();
    const draw = () => {
      $modal.querySelector('.sheet').innerHTML = `<h3>📣 Публикация в чаты</h3><div class="muted small">Отметьте, куда отправить премию</div>
        <div class="stack" style="margin-top:12px">${data.items.map((c) => `<button class="opt ${sel.has(c.id) ? 'on' : ''}" data-c="${c.id}"><div class="t"><b>${c.type === 'channel' ? '📣' : '👥'} ${esc(c.title)}</b></div><div class="sw"></div></button>`).join('')}</div>
        <button class="btn primary block" style="margin-top:16px" id="pub_go" ${sel.size ? '' : 'disabled'}>Опубликовать (${sel.size})</button>`;
      $modal.querySelectorAll('[data-c]').forEach((b) => { b.onclick = () => { const id = +b.dataset.c; sel.has(id) ? sel.delete(id) : sel.add(id); hap(); draw(); }; });
      $modal.querySelector('#pub_go').onclick = async (ev) => {
        ev.target.disabled = true;
        try {
          const r = await api(`/awards/${aid}/publish`, 'POST', { chat_ids: [...sel] });
          const ok = r.results.filter((x) => x.ok).length;
          closeModal();
          hapN('success');
          toast(`Опубликовано: ${ok} из ${r.results.length}`, ok === 0);
        } catch (e) { ev.target.disabled = false; toast(e.message, true); }
      };
    };
    draw();
  }

  // ---------- прямой эфир ----------
  function fmtClock(sec) {
    sec = Math.max(0, Math.floor(sec));
    const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    const p = (n) => String(n).padStart(2, '0');
    return (d ? d + 'д ' : '') + `${p(h)}:${p(m)}:${p(s)}`;
  }
  const ROW_H = 72;

  async function viewLive(id) {
    if (!S.me) S.me = await api('/me');
    const L = { id, data: null, offset: 0, revealed: false, prev: null, polling: false };
    S.live = L;
    $app.innerHTML = `<div class="top"><button class="back" data-act="back">‹</button><div class="grow"><span class="livepill"><span class="dot"></span> LIVE</span></div>
      <div class="chip" id="l_view">👁 1</div></div>
      <div class="stage"><h1 class="ltitle" id="l_title"></h1>
        <div class="clock" id="l_clock">--:--:--</div><div class="clock-sub" id="l_sub"></div>
        <div class="lastvote" id="l_last"></div>
        <div class="board" id="l_board"></div>
        <div class="feed" id="l_feed"></div><div id="l_own"></div></div>`;
    await livePoll(L);
    if (S.live !== L) return;
    S.timer = setInterval(() => livePoll(L), 2000);
    S.tick = setInterval(() => liveTick(L), 250);
  }

  async function livePoll(L) {
    if (L.polling || S.live !== L) return;
    L.polling = true;
    try {
      const d = await api(`/awards/${L.id}/live`);
      if (S.live !== L) return;
      L.offset = d.now - Date.now() / 1000;
      const was = L.prev;
      L.data = d;
      L.prev = d.status;
      liveRender(L);
      if (was === 'active' && d.status === 'finished' && !L.revealed) { L.revealed = true; startReveal(d); }
      else if (was === null && d.status === 'finished') liveFinishedBanner(L);
    } catch (e) {
      if (S.live === L) { const t = document.getElementById('l_sub'); if (t) t.textContent = e.message; }
    } finally { L.polling = false; }
  }

  function liveTick(L) {
    const d = L.data; if (!d || S.live !== L) return;
    const clock = document.getElementById('l_clock'), sub = document.getElementById('l_sub');
    if (!clock) return;
    tickAges(L);
    if (d.status === 'finished') { clock.textContent = '🏁'; clock.classList.add('done'); sub.textContent = 'Премия завершена'; return; }
    if (d.status === 'cancelled') { clock.textContent = '❌'; sub.textContent = 'Премия отменена'; return; }
    if (d.ends_at) {
      const rem = d.ends_at - (Date.now() / 1000 + L.offset);
      if (rem > 0) {
        clock.textContent = fmtClock(rem);
        clock.classList.toggle('hot', rem < 60);
        sub.textContent = d.mode === 'vote' ? 'до объявления победителя' : 'до решения судьи';
      } else {
        clock.textContent = '00:00:00';
        sub.textContent = d.mode === 'vote' ? 'Подводим итоги...' : 'Судья выбирает победителя...';
      }
    } else {
      clock.textContent = '∞';
      sub.textContent = d.mode === 'vote' ? 'Таймера нет, организатор завершит премию сам' : 'Победителя объявит судья';
    }
  }

  // «5 с», «3 мин 12 с», «2 ч 5 мин»
  function fmtAge(sec) {
    sec = Math.max(0, Math.floor(sec));
    if (sec < 60) return sec + ' с';
    if (sec < 3600) return Math.floor(sec / 60) + ' мин ' + (sec % 60) + ' с';
    return Math.floor(sec / 3600) + ' ч ' + Math.floor((sec % 3600) / 60) + ' мин';
  }

  // обновляет только текст возраста, ничего не перерисовывая, поэтому ничего не мигает
  function tickAges(L) {
    const now = Date.now() / 1000 + L.offset;
    document.querySelectorAll('#l_feed [data-ts], #l_last [data-ts]').forEach((e) => { e.textContent = fmtAge(now - +e.dataset.ts) + ' назад'; });
  }

  function liveRender(L) {
    const d = L.data;
    const set = (id, v) => { const e = document.getElementById(id); if (e) e.textContent = v; };
    set('l_title', d.title);
    set('l_view', '👁 ' + d.viewers);
    // таблица: строки позиционируются по рангу, поэтому перестановки плавные
    const board = document.getElementById('l_board');
    if (!board) return;
    const noms = d.nominees.slice();
    if (!d.hidden && d.mode === 'vote') noms.sort((a, b) => (b.votes || 0) - (a.votes || 0) || a.id - b.id);
    const max = Math.max(1, ...noms.map((n) => n.votes || 0));
    board.style.height = noms.length * ROW_H + 'px';
    const seen = new Set();
    noms.forEach((n, i) => {
      seen.add(String(n.id));
      let row = board.querySelector(`[data-id="${n.id}"]`);
      if (!row) {
        row = document.createElement('div');
        row.className = 'lrow';
        row.dataset.id = n.id;
        row.innerHTML = `<div class="ava"></div><div class="grow"><div class="name"></div><div class="lbar"><i></i></div></div><div class="lv"></div>`;
        board.appendChild(row);
        row.style.top = i * ROW_H + 'px';
      }
      row.style.top = i * ROW_H + 'px';
      row.classList.toggle('win', !!n.winner);
      const ava = row.querySelector('.ava');
      if (n.photo) { if (!ava.querySelector('img')) ava.innerHTML = `<img src="/api/nphoto/${n.id}?${authQuery()}" alt="">`; }
      else ava.textContent = (n.name || '?').trim().charAt(0).toUpperCase();
      row.querySelector('.name').textContent = (n.winner ? '🏆 ' : '') + n.name;
      row.querySelector('.lbar i').style.width = d.hidden ? '0%' : Math.round(((n.votes || 0) / max) * 100) + '%';
      row.querySelector('.lv').textContent = d.hidden ? '?' : n.votes;
    });
    board.querySelectorAll('.lrow').forEach((r) => { if (!seen.has(r.dataset.id)) r.remove(); });
    // лента голосов
    const feed = document.getElementById('l_feed');
    if (feed) {
      // список перерисовываем только когда появился новый голос, иначе только тикают секунды
      const sig = d.hidden ? 'hidden' : d.recent.map((r) => r.ts + ':' + r.name + ':' + r.qty).join('|');
      if (L.feedSig !== sig) {
        L.feedSig = sig;
        feed.innerHTML = d.hidden ? '<div class="muted small">🙈 Голоса скрыты до объявления победителя</div>'
          : d.recent.map((r) => `<div class="fitem">${r.qty > 1 ? '💎 +' + r.qty : '🗳'} голос за «${esc(r.name)}» <span class="muted">· <span data-ts="${r.ts}"></span></span></div>`).join('');
        const last = document.getElementById('l_last');
        if (last) last.innerHTML = (d.hidden || !d.recent.length) ? '' : `Последний голос: <b data-ts="${d.recent[0].ts}"></b> · за «${esc(d.recent[0].name)}»`;
      }
      tickAges(L);
    }
    // управление организатора
    const own = document.getElementById('l_own');
    const ownKey = [d.status, d.is_owner, d.mode, d.nominees.length].join('|');
    if (own && L.ownKey !== ownKey) {
      L.ownKey = ownKey;
      if (d.is_owner && d.status === 'active') {
        own.innerHTML = d.mode === 'judge'
          ? `<div class="panel"><h3>⚖️ Вы судья: объявите победителя в эфире</h3><div class="stack">${d.nominees.map((n) => `<button class="btn block" data-act="lpick" data-n="${n.id}" data-name="${esc(n.name)}">🏆 ${esc(n.name)}</button>`).join('')}</div></div>`
          : '<div class="panel"><button class="btn primary block" data-act="lfinish">🏁 Завершить и показать победителя</button></div>';
      } else if (d.status === 'active') {
        own.innerHTML = `<div class="panel"><button class="btn block" data-act="lshare">📤 Позвать зрителей</button></div>`;
      } else if (d.status !== 'finished') { own.innerHTML = ''; }
      else if (L.revealed) { liveFinishedBanner(L); }
    }
    liveTick(L);
  }

  function liveFinishedBanner(L) {
    const d = L.data;
    const w = d.nominees.filter((n) => n.winner);
    const box = document.getElementById('l_own');
    if (!box) return;
    box.innerHTML = `<div class="sum" style="margin-top:14px">${w.length ? '🏆 ' + (w.length > 1 ? 'Победители: ' : 'Победитель: ') + w.map((x) => esc(x.name)).join(', ') : 'Победитель не определён'}</div>
      <button class="btn primary block" style="margin-top:12px" data-act="replay">▶ Повторить показ победителя</button>`;
  }

  // барабанная дробь (синтез через WebAudio, без файлов)
  function drumRoll(sec) {
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      const ctx = new AC();
      if (ctx.resume) ctx.resume();
      const len = Math.floor(ctx.sampleRate * 0.12);
      const buf = ctx.createBuffer(1, len, ctx.sampleRate), ch = buf.getChannelData(0);
      for (let i = 0; i < len; i++) ch[i] = (Math.random() * 2 - 1) * Math.exp(-i / (len * 0.18));
      const hit = (t, g) => {
        const src = ctx.createBufferSource(); src.buffer = buf;
        const f = ctx.createBiquadFilter(); f.type = 'bandpass'; f.frequency.value = 1800; f.Q.value = 0.8;
        const gn = ctx.createGain(); gn.gain.value = g;
        src.connect(f); f.connect(gn); gn.connect(ctx.destination); src.start(t);
      };
      const t0 = ctx.currentTime + 0.05;
      for (let t = 0; t < sec; t += 0.055) hit(t0 + t, 0.18 + 0.5 * (t / sec));
      return {
        end() { // финальный удар и тарелка
          const t = ctx.currentTime;
          for (let k = 0; k < 3; k++) hit(t + k * 0.01, 1.0);
          const nl = Math.floor(ctx.sampleRate * 1.2), nb = ctx.createBuffer(1, nl, ctx.sampleRate), d = nb.getChannelData(0);
          for (let i = 0; i < nl; i++) d[i] = (Math.random() * 2 - 1) * Math.exp(-i / (nl * 0.25));
          const s2 = ctx.createBufferSource(); s2.buffer = nb;
          const hp = ctx.createBiquadFilter(); hp.type = 'highpass'; hp.frequency.value = 5000;
          const g2 = ctx.createGain(); g2.gain.value = 0.5;
          s2.connect(hp); hp.connect(g2); g2.connect(ctx.destination); s2.start(t);
          setTimeout(() => { try { ctx.close(); } catch (e) {} }, 2500);
        },
        stop() { try { ctx.close(); } catch (e) {} },
      };
    } catch (e) { return null; }
  }

  // объявление победителя: «Премию "..." получает ...», пауза с барабанной дробью, затем имя
  function startReveal(d) {
    const winners = d.nominees.filter((n) => n.winner);
    const ov = document.createElement('div');
    ov.className = 'reveal';
    ov.innerHTML = `<div class="rv-label">Премию</div><div class="rv-title">«${esc(d.title)}»</div>
      <div class="rv-label" style="margin-top:18px">${winners.length > 1 ? 'получают' : 'получает'}</div>
      <div class="rv-name" id="rv_name"><span class="dots"><i>.</i><i>.</i><i>.</i></span></div><div class="rv-sub" id="rv_sub"></div>
      <button class="btn block hidden" id="rv_close" style="max-width:320px;margin-top:28px">Закрыть</button>`;
    document.body.appendChild(ov);
    const nameEl = ov.querySelector('#rv_name'), sub = ov.querySelector('#rv_sub'), close = ov.querySelector('#rv_close');
    let drum = null, beat = null, closed = false;
    const cleanup = () => { closed = true; clearInterval(beat); if (drum) drum.stop(); };
    close.onclick = () => { cleanup(); ov.remove(); const L = S.live; if (L) liveFinishedBanner(L); };
    const finish = () => {
      if (closed) return;
      clearInterval(beat);
      if (drum) drum.end();
      if (!winners.length) {
        nameEl.textContent = 'Победителя нет';
        sub.textContent = 'Никто не проголосовал';
      } else {
        nameEl.textContent = winners.map((w) => w.name).join(' и ');
        nameEl.classList.add('final');
        sub.textContent = winners.length > 1 ? 'Ничья, победа разделена. Поздравляем!' : 'Поздравляем!';
        confetti(); setTimeout(confetti, 900);
      }
      hapN('success');
      close.classList.remove('hidden');
    };
    const ROLL = winners.length ? 5 : 1.5;
    drum = drumRoll(ROLL);
    beat = setInterval(() => hap('light'), 110);
    setTimeout(finish, ROLL * 1000 + 300);
  }

  // ---------- события ----------
  const A = {
    back: () => goBack(),
    reload: () => route(),
    refresh: () => route(),
    create: () => { location.hash = '#/create'; },
    open: (t) => { hap(); location.hash = '#/a/' + t.dataset.id; },
    tab: (t) => {
      hap();
      const k = t.dataset.tab;
      S.tab = k;
      renderNav();
      viewHome();
    },
    shop: () => { hap(); location.hash = '#/shop'; },
    profile: () => { hap(); location.hash = '#/profile'; },
    topup: () => topupSheet(),
    shopf: (t) => { S.shopF = t.dataset.f; hap(); viewShop(true); },
    gift: (t) => buyGift(t.dataset.id),
    live: (t) => { hap(); location.hash = '#/live/' + t.dataset.id; },
    channel: (t) => { const u = 'https://t.me/' + t.dataset.u; IN_TG ? tg.openTelegramLink(u) : window.open(u, '_blank'); },
    sharelink: (t) => shareLink(t.dataset.link),
    fold: () => {
      const f = document.getElementById('fold');
      if (!f) return;
      S.doneOpen = !f.classList.contains('open');
      f.classList.toggle('open', S.doneOpen);
      f.querySelector('.fold-b').hidden = !S.doneOpen;
      hap();
    },
    stats: async () => {
      try {
        const s = await api('/admin/stats');
        openModal(`<h3>📊 Статистика</h3><div class="stack" style="margin-top:12px">
          <div class="card">Пользователей: <b>${s.users}</b></div>
          <div class="card">Премий запущено: <b>${s.awards}</b> (идут ${s.active}, завершены ${s.finished}, официальных ${s.official})</div>
          <div class="card">Голосов: <b>${s.votes}</b></div>
          <div class="card">Платежей: <b>${s.payments}</b>, получено <b>${s.stars} ⭐</b></div></div>`);
      } catch (e) { toast(e.message, true); }
    },
    // создание
    mode: (t) => { readForm(); S.form.mode = t.dataset.m; if (S.form.mode === 'judge') S.form.hide_results = false; saveDraft(); drawCreate(); },
    hours: (t) => { readForm(); S.form.hours = +t.dataset.h; S.form.custom = false; saveDraft(); drawCreate(); },
    custom: () => { readForm(); S.form.custom = true; hap(); drawCreate(); },
    export: async (t) => {
      hap();
      try {
        await api('/awards/' + t.dataset.id + '/export', 'POST', { kind: t.dataset.kind });
        toast(t.dataset.kind === 'csv' ? 'Таблицу прислал в чат с ботом 📄' : 'Картинку прислал в чат с ботом 🖼');
      } catch (e) { toast(e.message, true); }
    },
    reqadd: async () => {
      readForm();
      const inp = document.getElementById('f_req');
      const link = inp ? inp.value.trim() : '';
      if (!link) return toast('Вставьте ссылку на чат или канал', true);
      try {
        const r = await api('/reqs/resolve', 'POST', { link });
        if (!(S.form.reqs || []).some((x) => x.chat_id === r.chat_id)) (S.form.reqs = S.form.reqs || []).push(r);
        hap(); saveDraft(); drawCreate();
      } catch (e) { toast(e.message, true); }
    },
    reqdel: (t) => { readForm(); S.form.reqs.splice(+t.dataset.i, 1); hap(); saveDraft(); drawCreate(); },
    price: (t) => { readForm(); S.form.vote_price = +t.dataset.p; hap(); saveDraft(); drawCreate(); },
    toggle: (t) => { readForm(); const k = t.dataset.k; S.form[k] = !S.form[k]; hap(); saveDraft(); drawCreate(); },
    // премия
    vote: async (t) => {
      t.disabled = true;
      try {
        const r = await api(`/awards/${t.dataset.id}/vote`, 'POST', { nominee_id: +t.dataset.n });
        hapN('success');
        toast(r.outcome === 'changed' ? `Голос изменён на «${r.name}»` : `Голос за «${r.name}» принят`);
      } catch (e) { toast(e.message, true); }
      viewAward(+t.dataset.id, true);
    },
    join: (t) => nomineeForm('Заявка на участие', +t.dataset.id, true),
    addnom: (t) => nomineeForm('Новый участник', +t.dataset.id, false),
    edit: async (t) => { const a = await api('/awards/' + t.dataset.id); editForm(+t.dataset.id, a); },
    rmnom: async (t) => {
      if (!(await ask('Убрать участника? Голоса за него тоже удалятся.'))) return;
      try { await api(`/awards/${t.dataset.id}/nominees/${t.dataset.n}`, 'DELETE'); viewAward(+t.dataset.id, true); } catch (e) { toast(e.message, true); }
    },
    pick: async (t) => {
      if (!(await ask(`Объявить победителем «${t.dataset.name}»? Это нельзя отменить.`))) return;
      try {
        await api(`/awards/${t.dataset.id}/finish`, 'POST', { winner_ids: [+t.dataset.n] });
        hapN('success'); confetti(); viewAward(+t.dataset.id, true);
      } catch (e) { toast(e.message, true); }
    },
    finish: async (t) => {
      if (!(await ask('Завершить премию сейчас? Победитель определится по текущим голосам.'))) return;
      try {
        const r = await api(`/awards/${t.dataset.id}/finish`, 'POST', {});
        hapN('success'); if (r.winners.length) confetti();
        viewAward(+t.dataset.id, true);
      } catch (e) { toast(e.message, true); }
    },
    cancel: async (t) => {
      if (!(await ask('Отменить премию? Это нельзя вернуть, оплата не возвращается.'))) return;
      try { await api(`/awards/${t.dataset.id}/cancel`, 'POST', {}); toast('Премия отменена'); location.hash = '#/'; } catch (e) { toast(e.message, true); }
    },
    share: (t) => shareAward(+t.dataset.id),
    tobot: async (t) => {
      try {
        await api(`/awards/${t.dataset.id}/to_bot`, 'POST', {});
        toast('Отправил в чат с ботом');
        setTimeout(() => { if (IN_TG) tg.close(); }, 700);
      } catch (e) { toast(e.message, true); }
    },
    lpick: async (t) => {
      if (!(await ask(`Объявить победителем «${t.dataset.name}»? Это увидят все зрители эфира.`))) return;
      try { await api(`/awards/${S.live.id}/finish`, 'POST', { winner_ids: [+t.dataset.n] }); livePoll(S.live); } catch (e) { toast(e.message, true); }
    },
    lfinish: async () => {
      if (!(await ask('Завершить премию и показать победителя в эфире?'))) return;
      try { await api(`/awards/${S.live.id}/finish`, 'POST', {}); livePoll(S.live); } catch (e) { toast(e.message, true); }
    },
    lshare: () => shareLink(`https://t.me/${S.me.bot}?start=l_${S.live.id}`, '📺 Смотрите прямой эфир премии'),
    replay: () => { if (S.live && S.live.data) startReveal(S.live.data); },
    repeat: (t) => { location.hash = '#/create?from=' + t.dataset.id; },
    copycode: async (t) => {
      try { await navigator.clipboard.writeText(t.dataset.text); toast('Скопировано'); } catch (e) { toast(t.dataset.text); }
    },
    inlinecode: (t) => {
      try {
        if (IN_TG && tg.switchInlineQuery) { tg.switchInlineQuery(t.dataset.code, ['users', 'groups']); return; }
      } catch (e) { /* упадём в запасной вариант */ }
      navigator.clipboard && navigator.clipboard.writeText('@' + S.me.bot + ' ' + t.dataset.code);
      toast('Скопировано. Вставьте в любой чат');
    },
    buy: (t) => buySheet(+t.dataset.id, +t.dataset.n, t.dataset.name),
    multi: (t) => multiSheet(+t.dataset.id),
    susp: async (t) => {
      const remove = t.dataset.do === 'remove';
      if (remove && !(await ask('Отсеять подозрительные голоса? Они перестанут засчитываться (можно вернуть).'))) return;
      try {
        const r = await api(`/awards/${t.dataset.id}/suspects`, 'POST', { action: t.dataset.do });
        toast(remove ? `Отсеяно: ${r.changed}` : `Возвращено: ${r.changed}`);
        viewAward(+t.dataset.id, true);
      } catch (e) { toast(e.message, true); }
    },
    autobot: async (t) => {
      try {
        await api(`/awards/${t.dataset.id}/edit`, 'POST', { anti_bot_auto: t.dataset.v === '1' });
        toast(t.dataset.v === '1' ? 'Автоотсев включён' : 'Автоотсев выключен');
        viewAward(+t.dataset.id, true);
      } catch (e) { toast(e.message, true); }
    },
    widget: async (t) => {
      try {
        await api(`/awards/${t.dataset.id}/widget`, 'POST', {});
        toast('Виджет отправлен в чат с ботом');
        setTimeout(() => { if (IN_TG) tg.close(); }, 700);
      } catch (e) { toast(e.message, true); }
    },
  };

  document.addEventListener('click', (e) => {
    const t = e.target.closest('[data-act]');
    if (!t || t.disabled) return;
    const fn = A[t.dataset.act];
    if (fn) { Promise.resolve(fn(t, e)).catch((err) => toast(err.message, true)); }
  });
  document.addEventListener('input', (e) => {
    if (S.form && /^f_/.test(e.target.id || '')) { readForm(); saveDraft(); }
  });
  window.addEventListener('hashchange', route);

  // ---------- старт ----------
  async function boot() {
    if (tg) {
      try {
        tg.ready();
        tg.expand();
        tg.setHeaderColor && tg.setHeaderColor('#0a0a0a');
        tg.setBackgroundColor && tg.setBackgroundColor('#0a0a0a');
        tg.setBottomBarColor && tg.setBottomBarColor('#0a0a0a');
        tg.BackButton && tg.BackButton.onClick(goBack);
        tg.MainButton && tg.MainButton.onClick(() => mainFn && mainFn());
      } catch (e) { /* старый клиент */ }
    }
    const sp = (tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param) || qs.get('tgWebAppStartParam') || '';
    let m = sp.match(/^a_(\d+)$/);
    let ml = sp.match(/^l_(\d+)$/);
    const noRoute = !location.hash.startsWith('#/');
    const mc = sp.match(/^([pe])_([a-z0-9]{1,20})$/);
    if (mc && noRoute) {  // ссылки с кодом: p_код (карточка), e_код (эфир)
      try {
        const r = await api('/code/' + mc[2]);
        if (mc[1] === 'e') ml = [0, r.id]; else m = [0, r.id];
      } catch (e) { toast(e.message, true); }
    }
    if (ml && noRoute) location.hash = '#/live/' + ml[1];
    else if (m && noRoute) location.hash = '#/a/' + m[1];
    else if (/^\d+$/.test(qs.get('l') || '') && noRoute) location.hash = '#/live/' + qs.get('l');
    else if (/^\d+$/.test(qs.get('a') || '') && noRoute) location.hash = '#/a/' + qs.get('a');
    route();
  }
  boot();
})();
