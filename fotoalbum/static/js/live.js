// Live shows: presenter steers, watchers follow; chat with own edit/delete
// (docs/spec-live.md). All transport is the app's WebSocket.

import { h, toast, modal, fmtTs, imgUrl } from './util.js';
import { t, lang } from './i18n.js';

const FOLLOW_SETTLE_MS = 900;
const USER_INPUT_MS = 1500;  // a navigation within this time after real input counts as "looking around"

export class Live {
  constructor(app) {
    this.app = app;
    this.shows = [];
    this.show = null;          // {id, role}
    this.members = null;
    this.following = false;
    this.pstate = null;        // presenter's last state
    this.chat = [];
    this.unread = 0;
    this.applying = false;
    this.chatOpen = false;
    this._sendTimer = null;
    this.bar = h('div', { class: 'livebar', hidden: true });
    // only real input makes a watcher "look around"; programmatic scrolling (following the
    // presenter, slow smooth scroll on phones) must never drop them out of the show
    this.lastInput = 0;
    const mark = (e) => { if (!e.target.closest || !e.target.closest('.livebar, .chatpanel, dialog')) this.lastInput = performance.now(); };
    for (const ev of ['pointerdown', 'keydown', 'wheel', 'touchstart']) addEventListener(ev, mark, { capture: true, passive: true });
    this.panel = h('aside', { class: 'chatpanel', hidden: true, 'aria-label': t('chat') });
    addEventListener('resize', () => { if (this.chatOpen) this.placePanel(); });
  }

  send(obj) { const ws = this.app.ws; if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj)); }
  get me() { return this.app.me.email; }
  // the presenter is a device (connection), not a person: same login may watch on a 2nd device
  isPresenter() { return !!(this.show && this.members && this.connId && this.members.presenter_conn === this.connId); }

  // ---------------------------------------------------------------- incoming
  onMessage(m) {
    switch (m.t) {
      case 'shows': this.shows = m.shows; break;
      case 'show.joined':
        this.show = { id: m.show };
        this.role = m.role;
        this.chat = m.chat || [];
        this.pstate = m.state;
        this.following = m.role === 'watcher';
        if (this.following) this.apply(m.state);
        else this.sendState(true, true);
        break;
      case 'show.members':
        if (!this.show || m.show !== this.show.id) break;
        { const wasPresenter = this.isPresenter();
          this.members = m;
          this.wasPresenter = this.isPresenter();
          if (!wasPresenter && this.isPresenter()) { toast(t('youPresent')); this.following = false; this.sendState(true); }
          if (wasPresenter && !this.isPresenter()) { this.following = true; this.send({ t: 'show.follow', on: true }); } }
        break;
      case 'show.state':
        if (!this.show || m.show !== this.show.id) break;
        this.pstate = m;
        if (m.next) this.prefetch(m.next);
        if (this.following && !this.isPresenter()) this.apply(m);
        break;
      case 'show.recall':
        if (this.show && m.show === this.show.id && !this.isPresenter()) { this.setFollow(true); }
        break;
      case 'show.ended':
        if (this.show && m.show === this.show.id) {
          toast(m.reason === 'presenter_gone' ? t('showEndedGone') : t('showEnded'));
          this.show = null; this.members = null; this.following = false; this.closeChat();
        }
        break;
      case 'chat': this.onChat(m); break;
      case 'error': if (m.error === 'rate_limited') toast(t('slowDown'), { error: true }); break;
      default: return;
    }
    this.render();
  }

  onChat(m) {
    const i = this.chat.findIndex(x => x.id === m.id);
    const isNew = i < 0;
    if (this.show && m.show === this.show.id) {
      if (isNew) this.chat.push(m); else this.chat[i] = m;
      if (isNew && m.user !== this.me) {
        if (!this.chatOpen) { this.unread++; toast(`💬 ${m.name}: ${m.text}`, { ms: 5000 }); }
      }
      this.renderChat();
    }
    if (m.photo) this.app.onComment(m.photo);
  }

  // ---------------------------------------------------------------- presenter
  onLocalNav() {
    if (!this.show) return;
    if (this.isPresenter()) { this.sendState(); return; }
    if (this.following && !this.applying && performance.now() - this.lastInput < USER_INPUT_MS) this.setFollow(false);
    else this.render();
  }

  viewState() {
    const a = this.app;
    if (a.view === a.views.photo) {
      const pv = a.views.photo;
      const { next } = pv.neighbours();
      return { view: pv.pswp ? 'full' : 'photo', photo: pv.id, next: next ? next.id : undefined };
    }
    if (a.view === a.views.album) return { view: 'album', page: a.views.album.currentPage() };
    return null;
  }

  sendState(now = false, force = false) {
    if (!this.isPresenter() && !(force && this.show)) return;
    clearTimeout(this._sendTimer);
    const go = () => { const st = this.viewState(); if (st) this.send({ t: 'show.state', ...st }); };
    if (now) go(); else this._sendTimer = setTimeout(go, 250);
  }

  // ---------------------------------------------------------------- watcher
  async apply(st) {
    if (!st) return;
    const a = this.app;
    this.applying = true;
    clearTimeout(this._applyT);
    try {
      if ((st.view === 'photo' || st.view === 'full') && st.photo) {
        if (!a.order.some(p => p.id === st.photo)) await a.reloadAlbum();
        const path = `/photo/${st.photo}${st.view === 'full' ? '/full' : ''}`;
        if (a.path() !== path) a.navigate(path);
      } else if (st.view === 'album') {
        const page = st.page ?? -1;  // -1: title page
        if (a.view === a.views.album) a.views.album.go(a.views.album.sheetOfPage(page));
        else a.navigate(page >= 0 ? `/p/${page + 1}` : '/');
      }
    } finally {
      this._applyT = setTimeout(() => { this.applying = false; }, FOLLOW_SETTLE_MS);
    }
  }

  setFollow(on) {
    this.following = on;
    this.send({ t: 'show.follow', on });
    if (on) this.apply(this.pstate);
    this.render();
  }

  prefetch(id) {
    const p = this.app.order.find(x => x.id === id);
    if (p) { const im = new Image(); im.src = imgUrl(p.sha, 'display'); }
  }

  // ---------------------------------------------------------------- actions
  start() { this.send({ t: 'show.start' }); }
  join(id) { this.send({ t: 'show.join', show: id }); }
  rejoin() { if (this.show) this.send({ t: 'show.join', show: this.show.id, resume: !!this.wasPresenter }); }
  leave() {
    this.send({ t: 'show.leave' });
    this.show = null; this.members = null; this.following = false; this.wasPresenter = false; this.closeChat(); this.render();
  }
  async end() {
    const r = await modal(t('endShow'), h('p', { text: t('endShowConfirm') }), [{ label: t('cancel'), value: 'no' }, { label: t('endShow'), value: 'yes', primary: true }]);
    if (r === 'yes') this.send({ t: 'show.end' });
  }
  async handover() {
    const others = (this.members?.members || []).filter(m => m.conn !== this.connId);
    if (!others.length) return;
    const sel = h('select', {}, others.map(m => h('option', { value: m.conn }, this.label(m))));
    const r = await modal(t('handover'), h('label', {}, t('handoverTo'), ' ', sel), [{ label: t('cancel'), value: 'no' }, { label: t('handover'), value: 'yes', primary: true }]);
    if (r === 'yes') this.send({ t: 'show.handover', to: +sel.value });
  }

  // ---------------------------------------------------------------- rendering
  render() {
    if (this.chatOpen) requestAnimationFrame(() => this.placePanel());
    const bar = this.bar;
    bar.replaceChildren();
    const btn = (label, fn, cls = '') => h('button', { class: cls, onclick: fn }, label);
    const chatBtn = () => h('button', { class: 'chatbtn', onclick: () => this.toggleChat() }, '💬', this.unread ? h('span', { class: 'badge-n', text: String(this.unread) }) : null);
    if (!this.show) {
      const others = this.shows.filter(s => s.presenter_conn !== this.connId);
      for (const s of others) {
        bar.append(h('div', { class: 'lb-row' },
          h('span', { class: 'dot live' }), h('span', { class: 'grow', text: `${s.presenter} ${t('isPresenting')}${s.watchers ? ` · ${s.watchers} 👁` : ''}` }),
          btn('👁 ' + t('watch'), () => this.join(s.id), 'primary')));
      }
      bar.hidden = !others.length;
      this.app.updateLiveButton?.(true);
      return;
    }
    this.app.updateLiveButton?.(false);
    bar.hidden = false;
    const mem = this.members || { members: [] };
    const watchers = mem.members.filter(m => m.conn !== mem.presenter_conn);
    if (this.isPresenter()) {
      const fol = watchers.filter(m => m.following).length;
      bar.append(h('div', { class: 'lb-row' }, h('span', { class: 'dot live' }),
        // everyone who joined is a watcher; only mention those currently browsing on their own
        h('span', { class: 'grow', text: `${t('youPresent')} · ${watchers.length} ${t('watchersN')}${watchers.length - fol > 0 ? ` · ${watchers.length - fol} ${t(watchers.length - fol === 1 ? 'lookingAround' : 'lookingAroundN')}` : ''}` }),
        watchers.length && fol < watchers.length ? btn('⟲ ' + t('recallAll'), () => this.send({ t: 'show.recall' })) : null,
        watchers.length ? btn(t('handover'), () => this.handover()) : null,
        chatBtn(), btn(t('endShow'), () => this.end())));
    } else if (mem.presenter_gone) {
      bar.append(h('div', { class: 'lb-row' }, h('span', { class: 'dot' }),
        h('span', { class: 'grow', text: `${mem.presenter_name} ${t('presenterGone')}` }),
        btn(t('takeOver'), () => this.send({ t: 'show.takeover' }), 'primary'), chatBtn(), btn(t('leave'), () => this.leave())));
    } else if (this.following) {
      bar.append(h('div', { class: 'lb-row' }, h('span', { class: 'dot live' }),
        h('span', { class: 'grow', text: `${t('youFollow')} ${mem.presenter_name || ''}` }), chatBtn(), btn(t('leave'), () => this.leave())));
    } else {
      bar.append(h('div', { class: 'lb-row away' }, h('span', { class: 'dot' }),
        h('span', { class: 'grow', text: `${mem.presenter_name || ''} ${t('showsNow')} ${this.describe(this.pstate)}` }),
        btn('⟲ ' + t('backToShow'), () => this.setFollow(true), 'primary'), chatBtn(), btn(t('leave'), () => this.leave())));
    }
  }

  // "Alex" or "Alex (Gerät 2)" when one person is in the show on several devices
  label(m) {
    const same = (this.members?.members || []).filter(x => x.email === m.email);
    if (same.length < 2) return m.name;
    return `${m.name} (${same.findIndex(x => x.conn === m.conn) + 1})`;  // same numbering as in the chat
  }

  describe(st) {
    if (!st) return '';
    if (st.view === 'album') return (st.page ?? -1) < 0 ? t('cover') : `${t('page')} ${st.page + 1}`;
    const i = this.app.order.findIndex(p => p.id === st.photo);
    return `${t('photo')} ${i + 1}`;
  }

  placePanel() {  // the chat panel starts below the live bar, never covering its buttons
    if (innerWidth >= 1000) this.panel.style.top = Math.round(this.bar.getBoundingClientRect().bottom) + 'px';
    else this.panel.style.top = '';
  }

  toggleChat() { if (this.chatOpen) this.closeChat(); else this.openChat(); }
  openChat() {
    this.chatOpen = true; this.unread = 0; this.panel.hidden = false;
    document.body.classList.add('chat-open'); this.renderChat(); this.render(); this.placePanel();
    dispatchEvent(new Event('resize'));
    setTimeout(() => this.panel.querySelector('textarea')?.focus(), 50);
  }
  closeChat() {
    this.chatOpen = false; this.panel.hidden = true;
    document.body.classList.remove('chat-open'); dispatchEvent(new Event('resize'));
  }

  renderChat() {
    if (!this.chatOpen) return;
    const list = h('div', { class: 'chat-list' }, this.chat.map(m => this.msgEl(m)));
    const ta = h('textarea', { rows: 2, maxlength: 1000, placeholder: t('chatPlaceholder') });
    const sendMsg = () => { const v = ta.value.trim(); if (v) { this.send({ t: 'chat', text: v }); ta.value = ''; } };
    ta.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMsg(); } });
    this.panel.replaceChildren(
      h('div', { class: 'chat-head' }, h('b', { text: t('chat') }), h('span', { class: 'grow' }),
        h('button', { class: 'icon', 'aria-label': t('close'), onclick: () => this.closeChat() }, '✕')),
      list,
      h('form', { class: 'chat-form', onsubmit: (e) => { e.preventDefault(); sendMsg(); } }, ta, h('button', { class: 'primary', type: 'submit' }, t('send'))));
    list.scrollTop = list.scrollHeight;
  }

  msgEl(m) {
    const mine = m.user === this.me;
    const photoIdx = m.photo ? this.app.order.findIndex(p => p.id === m.photo) : -1;
    return h('div', { class: 'msg' + (mine ? ' mine' : '') + (m.deleted ? ' deleted' : '') },
      h('div', { class: 'msg-head' }, h('b', { text: m.name }), ' ',
        h('small', { class: 'muted', text: fmtTs(m.ts, lang) + (m.edited ? ` · ${t('edited')}` : '') }),
        photoIdx >= 0 ? h('button', { class: 'link small', onclick: () => this.app.navigate(`/photo/${m.photo}`) }, `📷 ${photoIdx + 1}`) : null,
        mine && !m.deleted ? h('span', { class: 'msg-tools' },
          h('button', { class: 'icon', title: t('edit'), 'aria-label': t('edit'), onclick: () => editMessage(this, m) }, '✎'),
          h('button', { class: 'icon', title: t('delete'), 'aria-label': t('delete'), onclick: () => deleteMessage(this, m) }, '🗑')) : null),
      h('p', { text: m.deleted ? t('deleted') : m.text }));
  }
}

// shared by chat panel and photo comments
export async function editMessage(live, m) {
  const ta = h('textarea', { rows: 4, maxlength: 1000 });
  ta.value = m.text || m.body || '';
  const r = await modal(t('edit'), ta, [{ label: t('cancel'), value: 'no' }, { label: t('save'), value: 'yes', primary: true }]);
  if (r === 'yes' && ta.value.trim()) live.send({ t: 'chat.edit', id: m.id, text: ta.value.trim() });
}

export async function deleteMessage(live, m) {
  const r = await modal(t('delete'), h('p', { text: t('deleteConfirm') }), [{ label: t('cancel'), value: 'no' }, { label: t('delete'), value: 'yes', primary: true }]);
  if (r === 'yes') live.send({ t: 'chat.delete', id: m.id });
}
