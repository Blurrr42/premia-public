/* Мини-приложение "Премия". Чистый JS без сборки. */
(() => {
  'use strict';

  const API_BASE = '';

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
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    }[c]));

  const plural = (n, a, b, c) => {
    const m10 = n % 10, m100 = n % 100;
    if (m10 === 1 && m100 !== 11) return a;
    if (m10 >= 2 && m10 <= 4 && !(m100 >= 12 && m100 <= 14)) return b;
    return c;
  };

  const votesWord = (n) => plural(n, 'голос', 'голоса', 'голосов');

  const hap = (t) => {
    try { tg && tg.HapticFeedback && tg.HapticFeedback.impactOccurred(t || 'light'); } catch (e) {}
  };
  const hapN = (t) => {
    try { tg && tg.HapticFeedback && tg.HapticFeedback.notificationOccurred(t); } catch (e) {}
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
    const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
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
    try { data = await r.json(); } catch (e) {}

    if (!r.ok) throw new Error(data.error || 'Ошибка ' + r.status);
    return data;
  }

  // ... (остальной код без изменений, как в репозитории) ...
})();
