// Joba_Alben single-page app: routing, header, push updates (spec-ui §1).

import { h, api, u, boot, toast, modal, fmtReady, fmtTs, ROOT, ApiError } from './util.js';
import { t, setLang, setAdminName, lang as curLang } from './i18n.js';
import { AlbumView } from './albumview.js';
import { PhotoView } from './photoview.js';
import { ArrangeView } from './arrangeview.js';
import { MapView } from './mapview.js';
import { Uploader } from './upload.js';
import { Live } from './live.js';

class App {
  constructor() {
    this.me = boot.me;
    this.u = u;
    if (this.me.guest) document.body.classList.add('guest');   // look, chat, present - nothing else (CSS hides .member-only)
    setLang(boot.lang);
    setAdminName(boot.admin_name);
    this.lang = boot.lang;
    this.album = null;
    this.order = [];
    this.view = null;
    this.views = { album: new AlbumView(this), photo: new PhotoView(this), arrange: new ArrangeView(this), map: new MapView(this) };
    this.live = new Live(this);
    this.onViewChange = () => this.live.onLocalNav();
  }

  async start() {
    await fmtReady;
    await this.reloadAlbum(null, false);
    this.root = document.getElementById('app');
    this.root.classList.remove('loading');
    this.header = this.buildHeader();
    this.main = h('main', { id: 'main' });
    this.root.replaceChildren(this.header, this.live.bar, this.main);
    document.body.append(this.live.panel);
    this.uploader = this.me.guest ? null : new Uploader(this);
    addEventListener('popstate', () => this.route());
    this.route();
    this.connect();
  }

  // ---------------------------------------------------------------- data
  async reloadAlbum(expectRev = null, rerender = true, force = false) {
    if (!force && expectRev && this.album && this.album.rev >= expectRev) return;
    this.album = await api('GET', '/api/album');
    this.order = this.album.pages.flatMap(p => p.photos);
    if (rerender && this.view && this.view.refresh) this.view.refresh();
    else if (rerender && this.view === this.views.photo) this.view.render();
  }

  patchTitle(id, lang, text) {
    const p = this.order.find(x => x.id === id);
    if (p) p.title = { ...p.title, [lang]: text };
  }

  // ---------------------------------------------------------------- routing
  path() {
    let p = location.pathname;
    if (ROOT && p.startsWith(ROOT)) p = p.slice(ROOT.length);
    return p || '/';
  }

  navigate(path, replace = false) {
    const url = u(path);
    if (replace) history.replaceState({}, '', url); else history.pushState({}, '', url);
    this.route();
  }

  replaceUrl(path) {
    const url = u(path);
    if (location.pathname !== url) history.replaceState({}, '', url);
  }

  backToAlbum(photoId) {
    const pi = this.album.pages.findIndex(p => p.photos.some(x => x.id === photoId));
    this.navigate(`/p/${Math.max(0, pi) + 1}`);
  }

  route() {
    const p = this.path();
    let m;
    let next, arg, full = false;
    if ((m = p.match(/^\/photo\/(\d+)(\/full)?$/))) { next = this.views.photo; arg = +m[1]; full = !!m[2]; }
    else if (p === '/arrange' && !this.me.guest) next = this.views.arrange;
    else if (boot.map && (m = p.match(/^\/map(?:\/(\d+))?$/))) { next = this.views.map; arg = m[1] ? +m[1] : null; }
    else if (p === '/me') next = 'me';
    else if ((m = p.match(/^\/p\/(\d+)$/))) { next = this.views.album; arg = +m[1] - 1; }
    else { next = this.views.album; arg = -1; }  // '/' = title page

    // staying in the photo view: only switch photo / full mode
    if (next === this.views.photo && this.view === next) {
      if (full) {
        if (next.id !== arg) next.id = arg;
        if (!next.pswp && next.stale()) next.render();
        next.openFull();
      } else {
        next._opening = false;   // a pending full view start is cancelled
        if (next.pswp) { const ps = next.pswp; next.pswp = null; ps.close(); }
        next.id = arg;
        if (next.stale()) next.render();  // e.g. back from a full view that was swiped
      }
      this.updateHeader();
      this.live.onLocalNav();
      return;
    }
    if (this.view && this.view.unmount) this.view.unmount();
    this.view = next;
    if (next === 'me') this.renderMe();
    else next.mount(this.main, arg, full);
    this.updateHeader();
    this.main.focus?.();
    this.live.onLocalNav();
  }

  // ---------------------------------------------------------------- header
  buildHeader() {
    this.btnArrange = h('button', { class: 'hbtn', title: t('arrange'), onclick: () => this.navigate('/arrange') }, h('span', { text: '✥' }), h('span', { class: 'lbl', text: t('arrange') }));
    this.btnBack = h('button', { class: 'hbtn back', title: t('album'), onclick: () => {
      if (this.view === this.views.photo) this.backToAlbum(this.views.photo.id); else this.navigate('/');
    } }, h('span', { text: '←' }), h('span', { class: 'lbl', text: t('album') }));
    this.btnLive = h('button', { class: 'hbtn', title: t('present'), onclick: () => this.live.start() }, h('span', { text: '▶' }), h('span', { class: 'lbl', text: t('present') }));
    const up = h('button', { class: 'hbtn', title: t('upload'), onclick: () => this.uploadMenu() }, h('span', { text: '⬆' }), h('span', { class: 'lbl', text: t('upload') }));
    const fb = h('button', { class: 'hbtn', title: t('feedback'), onclick: () => this.feedback() }, h('span', { text: '💬' }), h('span', { class: 'lbl', text: t('feedback') }));
    const me = h('button', { class: 'hbtn', title: t('me'), onclick: () => this.navigate('/me') }, h('span', { text: '👤' }), h('span', { class: 'lbl', text: this.me.name }));
    this.status = h('span', { class: 'conn', title: '' });
    const home = boot.portal_url && boot.portal_url !== u('/')
      ? h('a', { class: 'hbtn home', href: boot.portal_url, title: t('allAlbums') }, h('span', { text: '⌂' }), h('span', { class: 'lbl', text: t('allAlbums') }))
      : null;
    return h('header', { class: 'top' },
      this.btnBack,
      h('a', { class: 'brand', href: u('/'), onclick: (e) => { e.preventDefault(); this.navigate('/'); } },
        h('img', { src: u('/static/logo.svg'), alt: '', width: 28, height: 28 }), h('span', { class: 'lbl', text: boot.title })),
      h('span', { class: 'grow' }), this.status, home, this.btnLive, ...(this.me.guest ? [] : [up, this.btnArrange, fb]), me);
  }

  updateHeader() {
    const inAlbum = this.view === this.views.album;
    this.btnBack.hidden = inAlbum;
    this.btnArrange.hidden = !inAlbum || this.me.guest;
    document.body.dataset.view = this.view === 'me' ? 'me' : Object.keys(this.views).find(k => this.views[k] === this.view);
  }

  async uploadMenu() {
    const folderOk = 'webkitdirectory' in document.createElement('input') && !/Android|iPhone|iPad/.test(navigator.userAgent);
    const r = await modal(t('uploadTitle'), h('p', { class: 'muted', text: t('uploadOr') }), [
      { label: t('cancel'), value: 'no' },
      folderOk ? { label: '📁 ' + t('uploadFolder'), value: 'folder' } : null,
      { label: '🖼 ' + t('uploadFiles'), value: 'files', primary: true },
    ].filter(Boolean));
    if (r === 'files') this.uploader.pick(false);
    else if (r === 'folder') this.uploader.pick(true);
  }

  // the server runs a newer version: reload, unless the user is in the middle of something
  outdated(v) {
    const busy = () => document.querySelector('.editform, dialog[open]') ||
      (this.uploader && this.uploader.items.some(i => ['queued', 'hashing', 'uploading', 'waiting', 'finishing'].includes(i.state)));
    if (!busy()) { location.reload(); return; }
    if (this._outdatedShown) return;
    this._outdatedShown = true;
    toast(t('newVersion'), { ms: 60000, action: { label: t('reload'), fn: () => location.reload() } });
  }

  updateLiveButton(show) { if (this.btnLive) this.btnLive.hidden = !show; }

  onComment(photoId) {
    this.views.photo.invalidate(photoId);
    if (this.view === this.views.photo && this.views.photo.id === photoId && !document.querySelector('.editform, .comment-form textarea:focus'))
      this.views.photo.fillPanel();
  }

  // ---------------------------------------------------------------- feedback (spec-ui §7)
  context() {
    const ctx = { url: location.pathname, view: document.body.dataset.view };
    if (this.view === this.views.photo) ctx.photo = String(this.views.photo.id);
    if (this.view === this.views.album) ctx.page = String(this.views.album.currentPage() + 1 || 'title');
    ctx.screen = `${innerWidth}x${innerHeight}@${devicePixelRatio}`;
    return ctx;
  }

  async feedback() {
    const ctx = this.context();
    const cat = h('select', {}, [['idea', 'fbIdea'], ['problem', 'fbProblem'], ['question', 'fbQuestion'], ['other', 'fbOther']]
      .map(([v, k]) => h('option', { value: v }, t(k))));
    const ta = h('textarea', { rows: 6, maxlength: 5000, placeholder: t('fbPlaceholder'), required: true });
    const r = await modal(t('fbTitle'), h('div', { class: 'feedback' }, cat, ta,
      h('p', { class: 'small muted', text: `${t('fbContext')} ${Object.entries(ctx).map(([k, v]) => `${k}=${v}`).join(', ')}` })),
      [{ label: t('cancel'), value: 'no' }, { label: t('send'), value: 'yes', primary: true }]);
    if (r !== 'yes' || !ta.value.trim()) return;
    try {
      await api('POST', '/api/feedback', { category: cat.value, body: ta.value, context: ctx });
      toast(t('fbThanks'));
    } catch { toast(t('error'), { error: true }); }
  }

  // ---------------------------------------------------------------- me
  async renderMe() {
    const d = await api('GET', '/api/me');
    if (d.guest) { this.renderGuestMe(d); return; }
    const devs = h('ul', { class: 'devices' }, d.devices.map(dev => h('li', {},
      h('div', {}, h('b', { text: shortUa(dev.ua) }), dev.current ? h('span', { class: 'chip', text: t('thisDevice') }) : null),
      h('div', { class: 'small muted', text: `${t('lastUsed')} ${fmtTs(dev.last_seen_at, curLang)} · ${dev.remember ? t('remembered') : t('sessionOnly')}` }),
      dev.current ? null : h('button', { onclick: async () => { await api('POST', `/api/devices/${dev.id}/logout`); this.renderMe(); } }, t('logoutDevice')))));
    const langSel = h('select', { onchange: () => {
      document.cookie = `fa_lang=${langSel.value}; path=${ROOT || ''}/; max-age=31536000; samesite=lax`;
      location.reload();
    } }, [['de', 'Deutsch'], ['en', 'English']].map(([v, l]) => h('option', { value: v, selected: v === curLang }, l)));
    const logout = h('form', { method: 'post', action: u('/logout') }, h('button', { class: 'primary', type: 'submit' }, t('logout')));
    this.main.replaceChildren(h('div', { class: 'me card' },
      h('h1', { text: d.name }), h('p', { class: 'muted', text: d.email }),
      h('label', {}, t('language'), ' ', langSel),
      h('h2', { text: t('myDevices') }), devs, logout,
      this.guestLinksSection(),
      h('p', { class: 'small muted', text: `Joba_Alben ${boot.version}` })));
  }

  langSelect() {
    const sel = h('select', { onchange: () => {
      document.cookie = `fa_lang=${sel.value}; path=${ROOT || ''}/; max-age=31536000; samesite=lax`;
      location.reload();
    } }, [['de', 'Deutsch'], ['en', 'English']].map(([v, l]) => h('option', { value: v, selected: v === curLang }, l)));
    return sel;
  }

  renderGuestMe(d) {
    const logout = h('form', { method: 'post', action: u('/logout') }, h('button', { class: 'primary', type: 'submit' }, t('logout')));
    this.main.replaceChildren(h('div', { class: 'me card' },
      h('h1', { text: d.name }), h('p', { class: 'muted', text: `${t('guestUntil')} ${fmtTs(d.until, curLang)}` }),
      h('p', { text: t('guestHint') }),
      h('label', {}, t('language'), ' ', this.langSelect()), logout,
      h('p', { class: 'small muted', text: `Joba_Alben ${boot.version}` })));
  }

  // ---------------------------------------------------------------- guest links (spec-auth §3d)
  guestLinksSection() {
    const box = h('section', { class: 'guestlinks' });
    const load = async () => {
      let d;
      try { d = await api('GET', '/api/guest-links'); } catch { box.replaceChildren(); return; }
      if (!d.enabled) { box.replaceChildren(); return; }
      const list = d.links.length ? h('ul', { class: 'devices' }, d.links.map(l => h('li', {},
        h('div', {}, h('b', { text: l.label || '🔗' }), this.me.admin && l.created_by !== this.me.email
          ? h('span', { class: 'muted', text: ` ${t('byIssuer')} ${l.created_by_name}` }) : null),
        h('div', { class: 'small muted', text: `${t('validUntil')} ${fmtTs(l.expires_at, curLang)}`
          + (l.mailed_to.length ? ` · ✉ ${l.mailed_to.join(', ')}` : '') }),
        l.guests.length ? h('div', { class: 'small', text: `${t('guestsJoined')} ${l.guests.map(g => g.name + (g.ended ? ' ✕' : '')).join(', ')}` }) : null,
        h('button', { onclick: async () => {
          if (await modal(t('revoke'), h('p', { text: t('reallyRevoke') }), [{ label: t('cancel'), value: 'no' }, { label: t('revoke'), value: 'yes', primary: true }]) !== 'yes') return;
          try { await api('POST', `/api/guest-links/${l.id}/revoke`); toast(t('revoked')); } catch { toast(t('error'), { error: true }); }
          load();
        } }, t('revoke'))))) : h('p', { class: 'muted small', text: t('noGuestLinks') });
      box.replaceChildren(h('h2', { text: t('guestLinks') }),
        h('p', { class: 'small muted', text: t('guestLinksIntro').replace('{hours}', d.hours) }),
        h('button', { onclick: () => this.createGuestLink(load) }, t('newGuestLink')), list);
    };
    load();
    return box;
  }

  async createGuestLink(reload) {
    const label = h('input', { maxlength: 100 });
    const to = h('input', { type: 'text', inputmode: 'email', placeholder: 'anna@example.org, ben@example.org' });
    const note = h('textarea', { rows: 2, maxlength: 1000 });
    const r = await modal(t('newGuestLink').replace('+ ', ''), h('div', { class: 'feedback' },
      h('label', {}, t('guestLabel'), label), h('label', {}, t('guestMailTo'), to), h('label', {}, t('guestNote'), note)),
      [{ label: t('cancel'), value: 'no' }, { label: t('create'), value: 'yes', primary: true }]);
    if (r !== 'yes') return;
    const mail_to = to.value.split(/[,;\s]+/).map(s => s.trim()).filter(Boolean);
    let d;
    try { d = await api('POST', '/api/guest-links', { label: label.value, mail_to, note: note.value }); }
    catch (e) {
      const msg = e instanceof ApiError && e.status === 400 ? t('badAddress') : e instanceof ApiError && e.status === 429 ? t('tooMany') : t('error');
      toast(msg, { error: true }); return;
    }
    const field = h('input', { value: d.url, readonly: true, class: 'linkfield', onfocus: (e) => e.target.select() });
    const copy = h('button', { type: 'button', onclick: async () => {
      try { await navigator.clipboard.writeText(d.url); toast(t('copied')); } catch { field.select(); }
    } }, t('copy'));
    const share = navigator.share ? h('button', { type: 'button', onclick: () => navigator.share({ title: boot.title, url: d.url }).catch(() => {}) }, t('share')) : null;
    await modal(t('guestLinkReady'), h('div', { class: 'feedback' },
      h('p', { class: 'small', text: t('guestLinkShown') }), field, h('div', { class: 'row' }, copy, share),
      h('p', { class: 'small muted', text: `${t('validUntil')} ${fmtTs(d.expires_at, curLang)}`
        + (d.mailed_to.length ? ` · ${t('mailedTo')} ${d.mailed_to.join(', ')}` : '') })),
      [{ label: t('close'), value: 'ok', primary: true }]);
    reload();
  }

  // ---------------------------------------------------------------- push updates (spec-live §2)
  connect(delay = 1000) {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${location.host}${u('/ws')}`);
    let alive = false;
    ws.onopen = () => { ws.send(JSON.stringify({ csrf: boot.csrf })); };
    ws.onmessage = async (ev) => {
      let m; try { m = JSON.parse(ev.data); } catch { return; }
      if (m.t === 'hello') {
        alive = true; delay = 1000; this.live.render();
        if (m.version && m.version !== boot.version) { this.outdated(m.version); return; } this.status.classList.remove('off'); this.status.title = '';
        if (this.album && m.rev !== this.album.rev) await this.reloadAlbum(m.rev);
        this.live.connId = m.conn;
        if (this.live.show) this.live.rejoin();  // after a reconnect; the presenting device gets its role back
      } else if (m.t === 'ping') ws.send('{"t":"pong"}');
      else if (m.t === 'album.changed') {
        if (!this.album || m.rev > this.album.rev) {
          await this.reloadAlbum(m.rev);
          if (m.user && m.user !== this.me.name) toast(`${m.user} ${t('changedBy')}`);
        }
      } else if (m.t === 'text.changed') {
        if (m.photo) {
          this.views.photo.invalidate(m.photo);
          if (m.field === 'title') this.patchTitle(m.photo, m.lang, m.body);
          if (this.view === this.views.photo && this.views.photo.id === m.photo && !document.querySelector('.editform')) this.views.photo.fillPanel();
          if (this.view === this.views.album && m.field === 'title') this.views.album.refresh();
        } else await this.reloadAlbum(null, true, true);  // page title or album description
      } else this.live.onMessage(m);
    };
    ws.onclose = (ev) => {
      if (ev.code === 4401) { location.href = u(this.me.guest ? '/' : '/login'); return; }  // a guest sees why it ended
      this.status.classList.add('off'); this.status.title = t('offline');
      setTimeout(() => this.connect(Math.min(delay * 2, 30000)), alive ? 1000 : delay);
    };
    this.ws = ws;
  }
}

function shortUa(ua) {
  if (!ua) return '?';
  const os = /Android/.test(ua) ? 'Android' : /iPhone|iPad/.test(ua) ? 'iOS' : /Windows/.test(ua) ? 'Windows' : /Mac OS/.test(ua) ? 'macOS' : /Linux/.test(ua) ? 'Linux' : '';
  const br = /Edg\//.test(ua) ? 'Edge' : /Firefox\//.test(ua) ? 'Firefox' : /Chrome\//.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari' : 'Browser';
  return `${br}${os ? ' · ' + os : ''}`;
}

new App().start().catch(e => {
  console.error(e);
  document.getElementById('app').textContent = 'Error: ' + e.message;
});
