/* Мини-приложение "Премия". Чистый JS без сборки. */
(() => {
  'use strict';

  const API_BASE = 'https://premia.fadehost.app'; // <-- при необходимости замените на актуальный адрес
  const tg = window.Telegram && window.Telegram.WebApp;
  const IN_TG = !!(tg && tg.initData);
  const qs = new URLSearchParams(location.search);
  const DEV_USER = qs.get('dev') || '';

  const $app = document.getElementById('app');
  const $toast = document.getElementById('toast');
  const $modal = document.getElementById('modal');

  const S = {
    me: null,
    tab: 'mine',
    timer: null,
    form: null,
    busy: false,
  };

  // ---------- утилиты ----------
  const esc = (s) =>
    String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
      '&': '&',
      '<': '<',
      '>': '>',
      '"': '"',
      "'": ''',
    }[c]));

  const plural = (n, a, b, c) => {
    const m10 = n % 10,
      m100 = n % 100;
    if (m10 === 1 && m100 !== 11) return a;
    if (m10 >= 2 && m10 <= 4 && !(m100 >= 12 && m100 <= 14)) return b;
    return c;
  };
  const votesWord = (n) => plural(n, 'голос', 'голоса', 'голосов');

  const hap = (t) => {
    try {
      tg && tg.HapticFeedback && tg.HapticFeedback.impactOccurred(t || 'light');
    } catch (e) { /* нет */ }
  };
  const hapN = (t) => {
    try {
      tg && tg.HapticFeedback && tg.HapticFeedback.notificationOccurred(t);
    } catch (e) { /* нет */ }
  };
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
  const ZONES = [
    [-1, 'Калининград'], [0, 'Москва'], [1, 'Самара'], [2, 'Екатеринбург'],
    [3, 'Омск'], [4, 'Красноярск'], [5, 'Иркутск'], [6, 'Якутск'],
    [7, 'Владивосток'], [8, 'Магадан'], [9, 'Камчатка'],
  ];
  const tzLabel = (o) => (o ? 'МСК' + (o > 0 ? '+' : '') + o : 'МСК');

  function fmtDate(ts, tz) {
    const off = Number(tz) || 0;
    const d = new Date((ts + (3 + off) * 3600) * 1000);
    return (
      d.toLocaleString('ru-RU', {
        timeZone: 'UTC',
        day: '2-digit',
        month: 'long',
        hour: '2-digit',
        minute: '2-digit',
      }) + ` (${tzLabel(off)})`
    );
  }

  function left(ts) {
    const s = ts - Math.floor(Date.now() / 1000);
    if (s <= 0) return 'срок вышел';
    const d = Math.floor(s / 86400),
      h = Math.floor((s % 86400) / 3600),
      m = Math.floor((s % 3600) / 60);
    if (d) return `осталось ${d} д. ${h} ч.`;
    if (h) return `осталось ${h} ч. ${m} мин.`;
    return `осталось ${Math.max(m, 1)} мин.`;
  }

  function authQuery() {
    return IN_TG
      ? 'auth=' + encodeURIComponent(tg.initData)
      : (DEV_USER ? 'dev=' + DEV_USER : '');
  }

  async function api(path, method, body) {
    const headers = { 'Content-Type': 'application/json' };
    if (IN_TG) headers['X-Init-Data'] = tg.initData;
    else if (DEV_USER) headers['X-Dev-User'] = DEV_USER;
    const r = await fetch(API_BASE + '/api' + path, {
      method: method || 'GET',
      headers,
      body: body ? JSON.stringify(body) : undefined,
    });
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
      tg.MainButton.setParams({
        text, color: '#FFD21F', text_color: '#111111',
        is_active: true, is_visible: true,
      });
    } else {
      if (dock) dock.remove();
      if (!text) return;
      const d = document.createElement('div');
      d.id = 'dock';
      d.className = 'dock';
      d.innerHTML = `${esc(text)}`;
      document.body.appendChild(d);
      d.querySelector('button').onclick = () => mainFn && mainFn();
    }
  }

  function mainBusy(b) {
    S.busy = b;
    if (IN_TG && tg.MainButton) {
      b ? tg.MainButton.showProgress(false) : tg.MainButton.hideProgress();
    }
    const btn = document.getElementById('dockBtn');
    if (btn) btn.disabled = b;
  }

  // ---------- модальное окно ----------
  function openModal(html, mount) {
    $modal.innerHTML = `${html}`;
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
        const max = 900;
        let w = img.width, h = img.height;
        if (w > h && w > max) { h = Math.round(h * max / w); w = max; }
        else if (h > max) { w = Math.round(w * max / h); h = max; }
        const c = document.createElement('canvas');
        c.width = w; c.height = h;
        c.getContext('2d').drawImage(img, 0, 0, w, h);
        URL.revokeObjectURL(url);
        c.toBlob((b) => b ? resolve(b) : reject(new Error('Не удалось сжать фото')), 'image/jpeg', 0.82);
      };
      img.onerror = () => reject(new Error('Не удалось прочитать фото'));
      img.src = url;
    });
  }

  async function uploadPhoto(file) {
    const blob = await compress(file);
    const fd = new FormData();
    fd.append('file', blob, 'photo.jpg');
    const headers = {};
    if (IN_TG) headers['X-Init-Data'] = tg.initData;
    else if (DEV_USER) headers['X-Dev-User'] = DEV_USER;
    const r = await fetch(API_BASE + '/api/upload', { method: 'POST', headers, body: fd });
    let data = {};
    try { data = await r.json(); } catch (e) { /* пусто */ }
    if (!r.ok) throw new Error(data.error || 'Ошибка загрузки фото');
    return data.url;
  }

  // ---------- шапка ----------
  function header(title, back) {
    return `
      <header class="top">
        <div class="brand">${title ? esc(title) : 'ТРИУМФ'}</div>
      </header>`;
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
    if (history.length > 1) history.back();
    else location.hash = '#/';
  }

  async function route() {
    clearTimer();
    closeModal();
    setMain('', null);
    try { tg && tg.disableClosingConfirmation && tg.disableClosingConfirmation(); } catch (e) { /* нет */ }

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
      $app.innerHTML = header('', path !== '/') + `
        <div class="card"><div class="err">${esc(e.message)}</div>
        <button class="btn" onclick="location.reload()">Повторить</button></div>`;
    }
  }

  // ---------- главная ----------
  const TABS = [
    ['mine', 'Мои'],
    ['joined', 'Участвую'],
    ['catalog', 'Каталог'],
    ['hall', 'Зал славы'],
  ];

  function statusChip(a) {
    if (a.status === 'active') return a.ends_at && a.ends_at * 1000 < Date.now() ? 'Срок вышел' : '● Идёт';
    if (a.status === 'finished') return '🏁 Завершена';
    if (a.status === 'draft') return 'Ждёт оплаты';
    return 'Отменена';
  }

  function cardHtml(a) {
    const chips = [];
    if (a.official) chips.push('⭐ Официальная');
    chips.push(statusChip(a));
    chips.push(`${a.mode === 'vote' ? '🗳 Голосование' : '⚖️ Судья'}`);
    chips.push(`👥 ${a.nominees}`);
    if (a.mode === 'vote' && a.votes != null && a.status !== 'draft')
      chips.push(`${a.votes} ${votesWord(a.votes)}`);
    if (a.status === 'active' && a.ends_at) chips.push(`⏳ ${esc(left(a.ends_at))}`);
    const win = a.winners && a.winners.length
      ? `<div class="win">🏆 ${a.winners.map(esc).join(', ')}</div>` : '';
    return `
      <div class="card" onclick="location.hash='#/a/${a.id}'">
        <h3>${esc(a.title)}</h3>
        <div class="chips">${chips.map((c) => `<span class="chip">${c}</span>`).join('')}</div>
        ${win}
      </div>`;
  }

  function profilePhoto() {
    const u = tg && tg.initDataUnsafe && tg.initDataUnsafe.user;
    return u && u.photo_url ? `[Image 4]` : '';
  }

  async function viewHome() {
    if (!S.me) S.me = await api('/me');
    const data = await api('/awards?tab=' + S.tab);
    const list = data.awards || [];
    $app.innerHTML = header('', false) + `
      <div class="tabs">${TABS.map(([k, t]) =>
        `<button class="tab ${S.tab === k ? 'on' : ''}" onclick="S.tab='${k}';viewHome()">${t}</button>`
      ).join('')}</div>
      <div class="list">${list.map(cardHtml).join('') || '<div class="empty">Пока ничего нет</div>'}</div>`;
  }

  // ---------- премия ----------
  async function viewAward(id) {
    $app.innerHTML = header('Загрузка...', true);
    const a = await api('/awards/' + id);
    S.award = a;

    const chips = [];
    if (a.official) chips.push('⭐ Официальная');
    chips.push(statusChip(a));
    chips.push(`${a.mode === 'vote' ? '🗳 Голосование' : '⚖️ Судья выбирает'}`);
    if (a.status === 'active' && a.ends_at) chips.push(`⏳ ${esc(left(a.ends_at))}`);
    if (a.hidden) chips.push('🙈 Результаты скрыты');
    if (a.vote_price) chips.push(`💎 ${a.vote_price} ⭐ за голос`);
    else if (a.mode === 'vote' && a.anti_bot) chips.push('🛡 Поиск накрутки');

    let sub = '';
    if (a.sub_required && !a.subscribed && a.mode === 'vote') {
      const need = (a.missing && a.missing.length)
        ? a.missing
        : (a.channel && a.channel.username
            ? [{ title: a.channel.title || 'канал', username: a.channel.username }]
            : []);
      const links = need.filter((r) => r.username)
        .map((r) => `<a href="https://t.me/${r.username}" target="_blank">${esc(r.title)}</a>`).join('');
      sub = `
        <div class="card sub">
          <b>Нужна подписка</b>
          <p>Чтобы голосовать, подпишитесь: ${need.map((r) => esc(r.title)).join(', ')}</p>
          ${links}
          <button class="btn" onclick="checkSub(${a.id})">Я подписался</button>
        </div>`;
    }

    const showVotes = a.mode === 'vote' && !a.hidden;
    let noms = a.nominees.slice();
    if (showVotes) noms.sort((x, y) => (y.votes || 0) - (x.votes || 0) || x.id - y.id);
    const total = a.total || 0;

    const nomsHtml = noms.map((n) => {
      const pct = showVotes && total ? Math.round((n.votes / total) * 100) : 0;
      const ava = n.photo ? `[Image 5]` : `[Image 6]`;
      const mineVote = a.my_vote === n.id;
      const acts = [];
      if (a.can_vote && a.vote_price && !(a.sub_required && !a.subscribed)) {
        acts.push(`<button class="btn small" onclick="buyVote(${a.id},${n.id})">⭐ Купить голос</button>`);
      } else if (a.can_vote && !(a.sub_required && !a.subscribed)) {
        acts.push(mineVote
          ? `<button class="btn small on">✓ Ваш голос</button>`
          : `<button class="btn small" onclick="vote(${a.id},${n.id})">${a.my_vote ? 'Сменить голос' : 'Голосовать'}</button>`);
      }
      if (a.is_owner && a.status === 'active' && a.mode === 'judge') {
        acts.push(`<button class="btn small" onclick="setWinner(${a.id},${n.id})">🏆 Победитель</button>`);
      }
      if (a.is_owner && (a.status === 'active' || a.status === 'draft')) {
        acts.push(`<button class="btn small" onclick="removeNom(${a.id},${n.id})">Убрать</button>`);
      }
      return `
        <div class="nom">
          <div class="nom-head">
            ${ava}
            <div class="nom-name">${n.winner ? '🏆 ' : ''}${esc(n.name)}${n.mine ? ' <span class="tag">это вы</span>' : ''}</div>
          </div>
          ${n.description ? `<div class="nom-desc">${esc(n.description)}</div>` : ''}
          ${showVotes ? `
            <div class="bar"><div class="bar-fill" style="width:${pct}%"></div></div>
            <div class="nom-stats">${n.votes} ${votesWord(n.votes)} · ${pct}%</div>` : ''}
          ${acts.length ? `<div class="nom-acts">${acts.join('')}</div>` : ''}
        </div>`;
    }).join('') || '<div class="empty">Участников пока нет</div>';

    let join = '';
    if (a.can_join && !a.already_in) {
      join = `<button class="btn" onclick="joinAward(${a.id})">➕ Участвовать в премии</button>`;
    }

    let panel = '';
    if (a.is_owner) {
      const g = [];
      if (a.status === 'draft') g.push(`<button class="btn" onclick="deleteDraft(${a.id})">🗑 Удалить черновик</button>`);
      else if (a.status === 'active') {
        g.push(`<button class="btn" onclick="addNom(${a.id})">➕ Участник</button>`);
        g.push(`<button class="btn" onclick="location.hash='#/create?from=${a.id}'">✏️ Изменить</button>`);
        g.push(`<button class="btn" onclick="publish(${a.id})">📢 В любой чат</button>`);
        g.push(`<button class="btn" onclick="publish(${a.id},true)">📢 В несколько чатов</button>`);
        if (a.mode === 'vote') g.push(`<button class="btn" onclick="widgetTop(${a.id})">📊 Виджет-топ в личку</button>`);
        if (!a.hidden) {
          g.push(`<button class="btn" onclick="finishImage(${a.id})">🖼 Картинка итогов</button>`);
          g.push(`<button class="btn" onclick="csv(${a.id})">📄 Таблица CSV</button>`);
        }
        g.push(`<button class="btn" onclick="manageBot(${a.id})">⚙️ Управление в боте</button>`);
        if (a.mode === 'vote') g.push(`<button class="btn" onclick="finish(${a.id})">🏁 Завершить</button>`);
        g.push(`<button class="btn danger" onclick="cancel(${a.id})">Отменить</button>`);
      } else if (a.status === 'finished') {
        g.push(`<button class="btn" onclick="shareResults(${a.id})">📤 Поделиться итогами</button>`);
        g.push(`<button class="btn" onclick="finishImage(${a.id})">🖼 Картинка итогов</button>`);
        g.push(`<button class="btn" onclick="csv(${a.id})">📄 Таблица CSV</button>`);
        g.push(`<button class="btn" onclick="repeatAward(${a.id})">🔄 Повторить премию</button>`);
      }
      const codeBox = (a.status === 'active' || a.status === 'finished') ? `
        <div class="card code">
          <div class="muted">Код для inline: напишите в любом чате</div>
          <code>${esc(a.inline)}</code>
          <button class="btn small" onclick="copyInline('${esc(a.inline)}')">Скопировать</button>
        </div>` : '';
      panel = `<div class="panel">${g.join('')}</div>${codeBox}`;
    }

    $app.innerHTML = header(esc(a.title), true) + `
      <div class="card">
        <div class="chips">${chips.map((c) => `<span class="chip">${c}</span>`).join('')}</div>
        ${a.description ? `<p class="desc">${esc(a.description)}</p>` : ''}
        ${a.status === 'finished' ? `<div class="finished">🏁 Премия завершена</div>` : ''}
        ${showVotes ? `<div class="total">Всего голосов: ${total}</div>` : ''}
      </div>
      ${sub}
      <div class="noms">${nomsHtml}</div>
      ${join}
      ${panel}
    `;

    if (a.status === 'active' && a.ends_at) {
      S.tick = setInterval(() => {
        if (S.path === `/a/${id}`) viewAward(id);
      }, 60000);
    }
    if (a.status === 'finished') confetti();
  }

  async function viewLive(id) {
    $app.innerHTML = header('Эфир', true) + '<div class="card">Загрузка...</div>';
    const data = await api('/awards/' + id + '/live');
    $app.innerHTML = header('📺 Эфир: ' + esc(data.title || ''), true) + `
      <div class="card">
        <div class="live-status">${data.status === 'active' ? '● В эфире' : 'Эфир завершён'}</div>
        <div class="live-total">Всего голосов: ${data.total || 0}</div>
        ${(data.top || []).map((n) => `
          <div class="nom">
            <div class="nom-name">${esc(n.name)}</div>
            <div class="bar"><div class="bar-fill" style="width:${n.pct || 0}%"></div></div>
            <div class="nom-stats">${n.votes} ${votesWord(n.votes)} · ${n.pct || 0}%</div>
          </div>`).join('')}
      </div>`;
    S.live = setInterval(() => {
      if (S.path === `/live/${id}`) viewLive(id);
    }, 5000);
  }

  // ---------- действия ----------
  async function vote(awardId, nomId) {
    hap();
    try {
      await api(`/awards/${awardId}/vote`, 'POST', { nominee_id: nomId });
      hapN('success');
      await viewAward(awardId);
    } catch (e) { toast(e.message, true); }
  }

  async function buyVote(awardId, nomId) {
    hap();
    try {
      const { link } = await api(`/awards/${awardId}/buy_vote`, 'POST', { nominee_id: nomId });
      if (!IN_TG || !tg.openInvoice) { toast('Оплата только в Telegram', true); return; }
      tg.openInvoice(link, (status) => {
        if (status === 'paid') { hapN('success'); toast('Голос куплен!'); viewAward(awardId); }
      });
    } catch (e) { toast(e.message, true); }
  }

  async function joinAward(awardId) {
    hap();
    try {
      await api(`/awards/${awardId}/join`, 'POST');
      toast('Заявка отправлена');
      await viewAward(awardId);
    } catch (e) { toast(e.message, true); }
  }

  async function checkSub(awardId) {
    try {
      await api(`/awards/${awardId}/check_sub`, 'POST');
      await viewAward(awardId);
    } catch (e) { toast(e.message, true); }
  }

  async function setWinner(awardId, nomId) {
    if (!await ask('Сделать этого участника победителем?')) return;
    try {
      await api(`/awards/${awardId}/winner`, 'POST', { nominee_id: nomId });
      hapN('success');
      await viewAward(awardId);
    } catch (e) { toast(e.message, true); }
  }

  async function removeNom(awardId, nomId) {
    if (!await ask('Убрать участника?')) return;
    try {
      await api(`/awards/${awardId}/nominees/${nomId}`, 'DELETE');
      await viewAward(awardId);
    } catch (e) { toast(e.message, true); }
  }

  async function addNom(awardId) {
    openModal(`
      <div class="sheet">
        <h3>Новый участник</h3>
        <input id="nom_name" placeholder="Имя" />
        <input id="nom_desc" placeholder="Описание (необязательно)" />
        <button class="btn" id="nom_save">Добавить</button>
        <button class="btn ghost" id="nom_close">Закрыть</button>
      </div>`, (sheet) => {
      sheet.querySelector('#nom_close').onclick = closeModal;
      sheet.querySelector('#nom_save').onclick = async () => {
        const name = sheet.querySelector('#nom_name').value.trim();
        if (!name) return toast('Введите имя', true);
        try {
          await api(`/awards/${awardId}/nominees`, 'POST', {
            name, description: sheet.querySelector('#nom_desc').value.trim(),
          });
          closeModal();
          await viewAward(awardId);
        } catch (e) { toast(e.message, true); }
      };
    });
  }

  async function finish(awardId) {
    if (!await ask('Завершить премию?')) return;
    try { await api(`/awards/${awardId}/finish`, 'POST'); await viewAward(awardId); }
    catch (e) { toast(e.message, true); }
  }

  async function cancel(awardId) {
    if (!await ask('Отменить премию?')) return;
    try { await api(`/awards/${awardId}/cancel`, 'POST'); await viewAward(awardId); }
    catch (e) { toast(e.message, true); }
  }

  async function deleteDraft(awardId) {
    if (!await ask('Удалить черновик?')) return;
    try { await api(`/awards/${awardId}`, 'DELETE'); location.hash = '#/'; }
    catch (e) { toast(e.message, true); }
  }

  async function publish(awardId, multiple) {
    try {
      const res = await api(`/awards/${awardId}/publish`, 'POST', { multiple: !!multiple });
      toast(res.message || 'Опубликовано');
    } catch (e) { toast(e.message, true); }
  }

  async function widgetTop(awardId) {
    try {
      await api(`/awards/${awardId}/widget`, 'POST');
      toast('Виджет отправлен в личку');
    } catch (e) { toast(e.message, true); }
  }

  async function finishImage(awardId) {
    try {
      const { url } = await api(`/awards/${awardId}/image`);
      window.open(url, '_blank');
    } catch (e) { toast(e.message, true); }
  }

  async function csv(awardId) {
    try {
      const { url } = await api(`/awards/${awardId}/csv`);
      window.open(url, '_blank');
    } catch (e) { toast(e.message, true); }
  }

  async function shareResults(awardId) {
    try {
      await api(`/awards/${awardId}/share`, 'POST');
      toast('Итоги отправлены');
    } catch (e) { toast(e.message, true); }
  }

  async function repeatAward(awardId) {
    try {
      const res = await api(`/awards/${awardId}/repeat`, 'POST');
      if (res.id) location.hash = `#/a/${res.id}`;
    } catch (e) { toast(e.message, true); }
  }

  async function manageBot(awardId) {
    try {
      await api(`/awards/${awardId}/manage`, 'POST');
      toast('Ссылка на управление отправлена в бота');
    } catch (e) { toast(e.message, true); }
  }

  function copyInline(code) {
    navigator.clipboard.writeText(code).then(() => toast('Скопировано'));
  }

  // ---------- создание ----------
  async function viewCreate(fromId) {
    $app.innerHTML = header('Новая премия', true) + `
      <div class="card">
        <input id="c_title" placeholder="Название премии" />
        <textarea id="c_desc" placeholder="Описание (необязательно)"></textarea>
        <button class="btn" id="c_save">Создать</button>
      </div>`;
    document.getElementById('c_save').onclick = async () => {
      const title = document.getElementById('c_title').value.trim();
      if (!title) return toast('Введите название', true);
      try {
        const res = await api('/awards', 'POST', {
          title, description: document.getElementById('c_desc').value.trim(),
          from_id: fromId ? +fromId : null,
        });
        if (res.id) location.hash = `#/a/${res.id}`;
      } catch (e) { toast(e.message, true); }
    };
  }

  // ---------- профиль / магазин ----------
  async function viewProfile() {
    $app.innerHTML = header('Профиль', true) + '<div class="card">Загрузка...</div>';
    if (!S.me) S.me = await api('/me');
    const d = await api('/profile');
    const p = d.profile;
    $app.innerHTML = header('Профиль', true) + `
      <div class="card">
        <div class="balance">${p.balance} ⭐</div>
        <button class="btn" onclick="topupSheet()">Пополнить</button>
      </div>`;
  }

  function topupSheet() {
    const amounts = [50, 100, 250, 500, 1000, 2500];
    openModal(`
      <div class="sheet">
        <h3>Пополнить счёт</h3>
        ${amounts.map((n) => `<button class="btn" data-n="${n}">${n} ⭐</button>`).join('')}
        <button class="btn ghost" id="tu_close">Закрыть</button>
      </div>`, (sheet) => {
      sheet.querySelector('#tu_close').onclick = closeModal;
      sheet.querySelectorAll('[data-n]').forEach((b) => {
        b.onclick = async () => {
          b.disabled = true;
          try {
            const n = +b.dataset.n;
            const { link } = await api('/topup', 'POST', { stars: n });
            if (!IN_TG || !tg.openInvoice) { toast('Оплата в Telegram', true); b.disabled = false; return; }
            closeModal();
            tg.openInvoice(link, async (status) => {
              if (status === 'paid') { hapN('success'); toast('Счёт пополнен'); await viewProfile(); }
            });
          } catch (e) { b.disabled = false; toast(e.message, true); }
        };
      });
    });
  }

  async function viewShop() {
    $app.innerHTML = header('Магазин', true) + '<div class="card">Загрузка...</div>';
    const d = await api('/shop');
    $app.innerHTML = header('Магазин', true) + `
      <div class="card">
        <div class="balance">${d.balance} ⭐</div>
        <button class="btn" onclick="topupSheet()">Пополнить</button>
      </div>
      <div class="list">${(d.items || []).map((g) => `
        <div class="card shop-item">
          <div>${esc(g.emoji)} ${esc(g.title)}</div>
          <div>${g.stars} ⭐</div>
        </div>`).join('') || '<div class="empty">Пока ничего нет</div>'}
      </div>`;
  }

  // ---------- навигация ----------
  const NAV = [
    ['mine', 'Мои'],
    ['joined', 'Участвую'],
    ['create', ''],
    ['catalog', 'Каталог'],
    ['hall', 'Зал славы'],
  ];

  function renderNav() {
    let n = document.getElementById('nav');
    if (!n) {
      n = document.createElement('nav');
      n.id = 'nav';
      n.className = 'nav';
      n.innerHTML = NAV.map(([k, t]) => {
        if (k === 'create') return `<button data-k="create" class="plus">+</button>`;
        return `<button data-k="${k}">${t}</button>`;
      }).join('');
      n.addEventListener('click', (e) => {
        const btn = e.target.closest('button[data-k]');
        if (!btn) return;
        const k = btn.dataset.k;
        if (k === 'create') { location.hash = '#/create'; return; }
        S.tab = k;
        location.hash = '#/';
      });
      document.body.appendChild(n);
    }
    n.querySelectorAll('button[data-k]').forEach((b) =>
      b.classList.toggle('on', b.dataset.k === S.tab));
  }

  // ---------- обработка start_param из ссылок t.me/...?startapp=... ----------
  function handleStartParam() {
    const startParam =
      (tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param) ||
      qs.get('tgWebAppStartParam') ||
      '';

    if (!startParam) return;

    // p_<code> или a_<id> — открыть карточку премии
    if (startParam.startsWith('p_') || startParam.startsWith('a_')) {
      const key = startParam.slice(2);
      // Если это числовой id — открываем напрямую, иначе ищем по коду через API
      if (/^\d+$/.test(key)) {
        location.hash = `#/a/${key}`;
      } else {
        // Если в ссылке используется код премии, получаем id через API
        api('/awards/by_code/' + encodeURIComponent(key))
          .then((res) => {
            if (res && res.id) location.hash = `#/a/${res.id}`;
          })
          .catch(() => { /* остаёмся на главной */ });
      }
      return;
    }

    // e_<code> или l_<id> — открыть эфир премии
    if (startParam.startsWith('e_') || startParam.startsWith('l_')) {
      const key = startParam.slice(2);
      if (/^\d+$/.test(key)) {
        location.hash = `#/live/${key}`;
      } else {
        api('/awards/by_code/' + encodeURIComponent(key))
          .then((res) => {
            if (res && res.id) location.hash = `#/live/${res.id}`;
          })
          .catch(() => {});
      }
      return;
    }
  }

  // ---------- запуск ----------
  window.addEventListener('hashchange', route);
  window.addEventListener('load', () => {
    if (tg) {
      tg.ready();
      tg.expand();
      try { tg.setHeaderColor && tg.setHeaderColor('#0b0b0b'); } catch (e) {}
    }
    handleStartParam();
    route();
  });
})();
