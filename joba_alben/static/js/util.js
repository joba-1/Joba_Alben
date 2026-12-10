// Small DOM, API and UI helpers. All user text goes through textContent (spec-auth R11).

export const boot = JSON.parse(document.getElementById('boot').textContent);
export const ROOT = boot.root || '';

export function u(path) { return ROOT + '/' + String(path).replace(/^\//, ''); }

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === 'class') el.className = v;
    else if (k === 'text') el.textContent = v;
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else if (k === 'style' && typeof v === 'object') {
      for (const [sk, sv] of Object.entries(v)) {
        if (sk.startsWith('--')) el.style.setProperty(sk, sv); else el.style[sk] = sv;
      }
    }
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

// replaceChildren() would print "null"/"false" for empty slots: drop them
export function fill(el, ...children) { el.replaceChildren(...children.flat().filter(c => c != null && c !== false)); return el; }

export class ApiError extends Error {
  constructor(status, data) { super(data && data.error || data && data.detail || String(status)); this.status = status; this.data = data; }
}

export async function api(method, path, body) {
  const opt = { method, headers: { 'Accept': 'application/json' }, credentials: 'same-origin' };
  if (method !== 'GET') opt.headers['X-CSRF-Token'] = boot.csrf;
  if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
  const r = await fetch(u(path), opt);
  if (r.status === 401) { location.href = u('/login'); throw new ApiError(401, {}); }
  let data = null;
  try { data = await r.json(); } catch { /* empty */ }
  if (!r.ok) throw new ApiError(r.status, data);
  return data;
}

// ---- image format: AVIF if the browser decodes it, else WebP
export let FMT = 'webp';
export const fmtReady = new Promise(res => {
  const img = new Image();
  img.onload = () => { FMT = img.width > 0 ? 'avif' : 'webp'; res(); };
  img.onerror = () => { FMT = 'webp'; res(); };
  img.src = u('/static/probe.avif');
});
export function imgUrl(sha, variant) { return u(`/m/${sha}/${variant}.${FMT}`); }

// ---- toasts
let toastBox;
export function toast(msg, opts = {}) {
  if (!toastBox) { toastBox = h('div', { class: 'toasts', 'aria-live': 'polite' }); document.body.append(toastBox); }
  const el = h('div', { class: 'toast' + (opts.error ? ' error' : '') }, h('span', { text: msg }));
  if (opts.action) el.append(h('button', { class: 'link', text: opts.action.label, onclick: () => { opts.action.fn(); el.remove(); } }));
  toastBox.append(el);
  setTimeout(() => el.classList.add('out'), opts.ms || 4500);
  setTimeout(() => el.remove(), (opts.ms || 4500) + 400);
}

// ---- modal dialog (native <dialog>). content: Node; buttons: [{label, value, primary}]
export function modal(title, content, buttons = []) {
  return new Promise(resolve => {
    const dlg = h('dialog', { class: 'modal' });
    const form = h('form', { method: 'dialog' },
      h('h2', { text: title, tabindex: '-1', autofocus: true }), content,  // focus the title: nothing looks preselected, no phone keyboard
      h('div', { class: 'actions' }, buttons.map(b => h('button', {
        value: b.value, class: b.primary ? 'primary' : '', type: b.submit === false ? 'button' : 'submit',
        formnovalidate: !b.primary,  // cancel & co. must close even when a required field is empty
        onclick: b.onclick,
      }, b.label))));
    dlg.append(form);
    // Enter in a single-line input means the primary action, not the first button
    const primary = buttons.find(b => b.primary);
    form.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && primary && e.target.matches('input, select')) { e.preventDefault(); dlg.close(primary.value); }
    });
    dlg.addEventListener('close', () => { resolve(dlg.returnValue); dlg.remove(); });
    document.body.append(dlg);
    dlg.showModal();
  });
}

export function fmtBytes(n) {
  if (n > 1e6) return (n / 1e6).toFixed(1) + ' MB';
  if (n > 1e3) return Math.round(n / 1e3) + ' KB';
  return n + ' B';
}

export function fmtDate(iso, prec, lang) {
  if (!iso) return '';
  const loc = lang === 'en' ? 'en-GB' : 'de-DE';
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number);
  if (prec === 'year' || !m) return String(y);
  if (prec === 'month' || !d) return new Date(y, m - 1, 1).toLocaleDateString(loc, { year: 'numeric', month: 'long' });
  const dt = new Date(iso.length > 10 ? iso : iso + 'T12:00:00');
  return prec === 'day' ? dt.toLocaleDateString(loc, { dateStyle: 'long' })
    : dt.toLocaleString(loc, { dateStyle: 'long', timeStyle: 'short' });
}

export function fmtTs(iso, lang) {
  const d = new Date(typeof iso === 'number' ? iso * 1000 : iso);
  return d.toLocaleString(lang === 'en' ? 'en-GB' : 'de-DE', { dateStyle: 'medium', timeStyle: 'short' });
}

// word-level diff (LCS) -> [{op:'=',text}|{op:'+',text}|{op:'-',text}]
export function wordDiff(a, b) {
  const A = a.split(/(\s+)/), B = b.split(/(\s+)/);
  if (A.length * B.length > 4e6) return [{ op: '-', text: a }, { op: '+', text: b }];
  const n = A.length, m = B.length, L = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
    L[i][j] = A[i] === B[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const out = []; let i = 0, j = 0;
  const push = (op, text) => { const l = out[out.length - 1]; if (l && l.op === op) l.text += text; else out.push({ op, text }); };
  while (i < n && j < m) {
    if (A[i] === B[j]) { push('=', A[i]); i++; j++; }
    else if (L[i + 1][j] >= L[i][j + 1]) push('-', A[i++]); else push('+', B[j++]);
  }
  while (i < n) push('-', A[i++]);
  while (j < m) push('+', B[j++]);
  return out;
}
