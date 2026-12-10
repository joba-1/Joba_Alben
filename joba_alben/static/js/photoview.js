// Photo view (single photo, texts, metadata, versions) and full view via
// PhotoSwipe (spec-ui §3, §4, §6).

import { h, fill, api, imgUrl, toast, modal, fmtBytes, fmtDate, fmtTs, wordDiff, ApiError, boot } from './util.js';
import { t, pick, lang } from './i18n.js';
import PhotoSwipe from '../vendor/photoswipe.esm.min.js';
import { editMessage, deleteMessage } from './live.js';

const SWIPE_MIN = 60;

export class PhotoView {
  constructor(app) {
    this.app = app;
    this.cache = new Map(); // id -> detail
    this._onKey = (e) => this.onKey(e);
    this._onResize = () => this.fit();
    this.pswp = null;
  }

  mount(container, id, full = false) {
    this.container = container;
    this.id = id;
    addEventListener('keydown', this._onKey);
    addEventListener('resize', this._onResize);
    this.render();
    if (full) this.openFull();
  }

  // the view needs a redraw when the photo to show is not the one drawn
  stale() { return !this.shown || this.shown.id !== this.id || !this.el || !this.el.isConnected; }

  unmount() {
    this.shown = null;
    this._opening = false;
    removeEventListener('keydown', this._onKey);
    removeEventListener('resize', this._onResize);
    if (this.pswp) { const p = this.pswp; this.pswp = null; p.close(); }
  }

  neighbours() {
    const order = this.app.order;
    const i = order.findIndex(p => p.id === this.id);
    return { i, prev: order[i - 1], next: order[i + 1], cur: order[i] };
  }

  async detail(id, force = false) {
    if (!force && this.cache.has(id)) return this.cache.get(id);
    const d = await api('GET', `/api/photo/${id}`);
    this.cache.set(id, d);
    return d;
  }

  invalidate(id) { this.cache.delete(id); }

  render() {
    const { i, prev, next, cur } = this.neighbours();
    if (!cur) { this.app.navigate('/', true); return; }
    this.shown = cur;  // what is actually drawn; the full view may move this.id ahead
    this.img = h('img', { class: 'main', alt: '', draggable: 'false', src: imgUrl(cur.sha, 'display') });
    this.stage = h('div', { class: 'stage', style: { background: `color-mix(in srgb, ${cur.color} 30%, #0d0d0c)` } }, this.img);
    const btnPrev = h('button', { class: 'edge prev', 'aria-label': t('prev'), disabled: !prev, onclick: () => this.step(-1) }, '‹');
    const btnNext = h('button', { class: 'edge next', 'aria-label': t('next'), disabled: !next, onclick: () => this.step(1) }, '›');
    this.panel = h('aside', { class: 'panel' }, h('div', { class: 'spinner small' }));
    const counter = h('div', { class: 'counter', text: `${i + 1} / ${this.app.order.length}` });
    this.el = h('div', { class: 'photoview' }, h('div', { class: 'stage-wrap' }, this.stage, btnPrev, btnNext, counter), this.panel);
    this.container.replaceChildren(this.el);
    this.bindSwipe();
    this.img.addEventListener('click', () => { if (!this._swiped) this.app.navigate(`/photo/${this.id}/full`); });
    this.img.addEventListener('load', () => this.fit(), { once: true });
    this.fit();
    this.fillPanel();
    // prefetch neighbours once the current image is there (spec-images §4)
    const pre = () => [next, prev].forEach(p => { if (p) { const im = new Image(); im.src = imgUrl(p.sha, 'display'); } });
    if (this.img.complete) pre(); else this.img.addEventListener('load', pre, { once: true });
  }

  fit() {
    // size by the drawn photo, never by this.id (which the full view advances while swiping)
    const cur = this.shown;
    if (!this.stage || !cur) return;
    const W = this.stage.clientWidth, H = this.stage.clientHeight;
    const s = Math.min(W / cur.w, H / cur.h);
    Object.assign(this.img.style, { width: Math.round(cur.w * s) + 'px', height: Math.round(cur.h * s) + 'px' });
  }

  async fillPanel() {
    const id = this.id;
    let d;
    try { d = await this.detail(id); } catch (e) { this.panel.replaceChildren(h('p', { class: 'error', text: t('error') })); return; }
    if (id !== this.id) return;
    const titleBlock = this.textBlock(d, 'title');
    const descBlock = this.textBlock(d, 'description');
    const tech = this.techBlock(d);
    const mayRemove = d.uploader_email === this.app.me.email || this.app.me.admin;
    const dl = h('div', { class: 'downloads member-only' },
      h('a', { class: 'button', href: this.app.u(`/dl/${d.id}`), download: '' }, '⬇ ', t('download'), h('small', { text: ` (${d.ext.toUpperCase()}, ${fmtBytes(d.bytes)})` })),
      d.ext === 'heic' ? h('a', { class: 'button', href: this.app.u(`/dl/${d.id}?jpeg=1`), download: '' }, '⬇ ', t('downloadJpeg')) : null,
      mayRemove ? h('button', { class: 'remove', type: 'button', onclick: () => this.remove(d) }, '🗑 ', t('removePhoto')) : null);
    // every photo whose location was kept is on the route: as a stop or "on the way" (spec-ui §9)
    const onRoute = boot.map && d.location_policy === 'keep' && this.app.album?.located;
    const routeLink = (sep = ' · ') => onRoute ? h('a', { class: 'small', href: this.app.u(`/map/${d.id}`), onclick: (e) => { e.preventDefault(); this.app.navigate(`/map/${d.id}`); }, text: sep + '🗺 ' + t('route') }) : null;
    const guess = d.place_guess;
    const meta = h('div', { class: 'meta' },
      d.taken ? h('div', { class: 'when', text: fmtDate(d.taken, d.taken_precision, lang) }) : null,
      d.location ? h('div', { class: 'where' }, '📍 ', d.location.display || [d.location.name, d.location.city].filter(Boolean).join(', '),
        d.location.likely ? h('small', { class: 'muted', text: ` (${t('likely')})` }) : null,
        d.exif.lat != null ? h('a', { class: 'small', href: `https://www.openstreetmap.org/?mlat=${d.exif.lat}&mlon=${d.exif.lon}#map=14/${d.exif.lat}/${d.exif.lon}`, target: '_blank', rel: 'noopener noreferrer', text: ' ↗ OSM' }) : null,
        routeLink())
      : guess ? h('div', { class: 'where' }, '📍 ', guess.place,
        guess.likely ? h('small', { class: 'muted', title: t('likelyHint'), text: ` (${t('likely')})` }) : null, routeLink())
      : onRoute ? h('div', { class: 'where' }, routeLink('')) : null,
      d.location && (d.uploader_email === this.app.me.email || this.app.me.admin)
        ? h('button', { class: 'link small', onclick: () => this.removeLocation(d) }, '✕ ', t('removeLocation')) : null,
      d.people.length ? h('div', { class: 'people' }, d.people.map(p => h('span', { class: 'chip', text: p }))) : null);
    const live = this.app.live;
    const cta = h('textarea', { rows: 2, maxlength: 1000, placeholder: t('addComment') });
    const sendComment = () => { const v = cta.value.trim(); if (v) { live.send({ t: 'chat', photo: d.id, text: v }); cta.value = ''; } };
    const comments = h('section', { class: 'comments' }, h('h3', { text: t('comments') }),
      d.comments.length ? d.comments.map(c => h('div', { class: 'comment' + (c.deleted ? ' deleted' : '') },
        h('b', { text: c.author_name + (c.guest ? ` (${t('guestTag')})` : '') }), ' ', h('small', { class: 'muted', text: fmtTs(c.ts, lang) + (c.show ? ' · ▶' : '') + (c.edited ? ` · ${t('edited')}` : '') }),
        c.author === this.app.me.email && !c.deleted ? h('span', { class: 'msg-tools' },
          h('button', { class: 'icon', title: t('edit'), 'aria-label': t('edit'), onclick: () => editMessage(live, { id: c.id, text: c.body }) }, '✎'),
          h('button', { class: 'icon', title: t('delete'), 'aria-label': t('delete'), onclick: () => deleteMessage(live, c) }, '🗑')) : null,
        h('p', { text: c.deleted ? t('deleted') : c.body }))) : h('p', { class: 'muted small', text: t('noComments') }),
      live.show ? null : h('form', { class: 'comment-form', onsubmit: (e) => { e.preventDefault(); sendComment(); } }, cta,
        h('button', { type: 'submit' }, t('send'))));
    this.panel.replaceChildren(...[titleBlock, meta, descBlock,
      d.status === 'processing' ? h('p', { class: 'muted', text: t('describing') }) : null,
      dl, tech, comments,
      h('p', { class: 'muted small', text: `${t('uploadedBy')} ${d.uploader}` })].filter(Boolean));
  }

  textBlock(d, field) {
    const [text, fb] = pick(d[field]);
    const isTitle = field === 'title';
    const view = h(isTitle ? 'h2' : 'div', { class: isTitle ? 'ptitle' : 'pdesc' + (text ? '' : ' muted') },
      text || (isTitle ? t('noTitle') : t('noDescription')));
    const tools = h('span', { class: 'tools' },
      fb ? h('span', { class: 'badge', title: t('otherLang'), text: lang === 'de' ? 'EN' : 'DE' }) : null,
      h('button', { class: 'icon member-only', title: t('edit'), 'aria-label': t('edit'), onclick: () => this.edit(d, field, block) }, '✎'),
      h('button', { class: 'icon', title: t('versions'), 'aria-label': t('versions'), onclick: () => this.versions(d, field) }, '🕘'));
    const block = h('div', { class: 'textblock ' + field }, view, tools);
    return block;
  }

  edit(d, field, block) {
    const [text, fb] = pick(d[field]);
    const ta = h(field === 'title' ? 'input' : 'textarea', { class: 'edit', maxlength: field === 'title' ? 200 : 5000 });
    ta.value = fb ? '' : text;
    if (fb) ta.placeholder = text;
    if (field !== 'title') ta.rows = 8;
    let parent = (d.version_ids[field] || {})[lang] ?? null;
    const save = async () => {
      try {
        await api('POST', '/api/text', { photo: d.id, field, lang, body: ta.value, parent });
        this.invalidate(d.id);
        if (field === 'title') this.app.patchTitle(d.id, lang, ta.value.trim());
        this.fillPanel();
      } catch (e) {
        if (e instanceof ApiError && e.status === 409 && e.data && e.data.current) {
          const cur = e.data.current;
          const choice = await modal(t('conflictTitle'),
            h('div', {}, h('p', { text: `${cur.author_name} ${t('conflictText')}` }),
              h('h4', { text: t('theirs') }), h('blockquote', { text: cur.body }),
              h('h4', { text: t('mine') }), h('blockquote', { text: ta.value })),
            [{ label: t('keepTheirs'), value: 'theirs' }, { label: t('mergeHand'), value: 'merge' }, { label: t('takeMine'), value: 'mine', primary: true }]);
          parent = cur.id;
          if (choice === 'mine') return save();
          if (choice === 'theirs') { this.invalidate(d.id); this.fillPanel(); }
          if (choice === 'merge') { ta.value = cur.body + '\n\n' + ta.value; ta.focus(); }
        } else toast(t('error'), { error: true });
      }
    };
    const form = h('form', { class: 'editform', onsubmit: (e) => { e.preventDefault(); save(); } }, ta,
      h('div', { class: 'actions' },
        h('button', { type: 'button', onclick: () => this.fillPanel() }, t('cancel')),
        h('button', { type: 'submit', class: 'primary' }, t('save'))));
    block.replaceWith(form);
    ta.focus();
  }

  async versions(d, field) {
    const hist = await api('GET', `/api/history?photo=${d.id}&field=${field}&lang=${lang}`);
    if (!hist.length) { toast(t('noDescription')); return; }
    const current = hist[0];
    const seen = new Set();
    const list = h('div', { class: 'versions' });
    const preview = h('div', { class: 'vpreview' });
    const show = (v) => {
      const diff = wordDiff(current.body, v.body);
      fill(preview, h('p', { class: 'diff' }, diff.map(p => p.op === '=' ? p.text : h(p.op === '+' ? 'ins' : 'del', { text: p.text }))),
        v.id !== current.id ? h('button', { class: 'primary member-only', type: 'button', onclick: async () => {
          await api('POST', '/api/text', { photo: d.id, field, lang, body: v.body, parent: current.id });
          this.invalidate(d.id); this.fillPanel(); toast(t('restored'));
          document.querySelector('dialog.modal')?.close();
        } }, t('restore')) : null);
    };
    for (const v of hist) {
      const key = v.body + '|' + v.author;
      if (seen.has(key) && v.id !== current.id) continue; // AI history duplicates (spec-data §2)
      seen.add(key);
      const who = v.source === 'user' ? v.author_name : (v.source === 'ai' ? t('ai') : t('imported'));
      list.append(h('button', { type: 'button', class: 'version', onclick: () => show(v) },
        h('b', { text: who }), ' · ', fmtTs(v.created_at, lang), v.id === current.id ? h('small', { text: ` (${t('current')})` }) : null,
        h('div', { class: 'small muted', text: v.body.slice(0, 120) })));
    }
    show(current);
    await modal(`${t('versions')} – ${t(field)}`, h('div', { class: 'vwrap' }, list, preview), [{ label: t('close'), value: 'close' }]);
  }

  async remove(d) {
    const r = await modal(t('removePhoto'), h('p', { text: t('reallyRemove') }),
      [{ label: t('cancel'), value: 'no' }, { label: t('removePhoto'), value: 'yes', primary: true }]);
    if (r !== 'yes') return;
    const { next, prev } = this.neighbours();
    try {
      await api('POST', '/api/op', { op: 'photo.delete', photo: d.id });
      toast(t('removed'));
      await this.app.reloadAlbum(null, false, true);
      const target = next || prev;
      this.app.navigate(target ? `/photo/${target.id}` : '/', true);
    } catch { toast(t('error'), { error: true }); }
  }

  async removeLocation(d) {
    const r = await modal(t('removeLocation'), h('p', { text: t('removeLocationConfirm') }),
      [{ label: t('cancel'), value: 'no' }, { label: t('removeLocation'), value: 'yes', primary: true }]);
    if (r !== 'yes') return;
    try { await api('POST', `/api/photo/${d.id}/location`); this.invalidate(d.id); this.fillPanel(); }
    catch { toast(t('error'), { error: true }); }
  }

  techBlock(d) {
    const e = d.exif || {};
    const rows = [
      [t('taken'), fmtDate(d.taken, d.taken_precision, lang)],
      [t('camera'), [e.make, e.model].filter(Boolean).join(' ')],
      [t('lens'), e.lens],
      [t('exposure'), [e.fnumber && `f/${e.fnumber}`, e.exposure && (e.exposure < 1 ? `1/${Math.round(1 / e.exposure)} s` : `${e.exposure} s`),
        e.iso && `ISO ${e.iso}`, e.focal && `${Math.round(e.focal)} mm`].filter(Boolean).join(' · ')],
      [t('resolution'), `${d.w} × ${d.h} (${(d.w * d.h / 1e6).toFixed(1)} MP)`],
      [t('fileSize'), `${fmtBytes(d.bytes)} · ${d.ext.toUpperCase()}`],
      [t('file'), d.orig_name],
      [t('aiModel'), d.ai_model],
    ].filter(([, v]) => v);
    return h('details', { class: 'tech' }, h('summary', { text: 'ⓘ ' + t('tech') }),
      h('dl', {}, rows.flatMap(([k, v]) => [h('dt', { text: k }), h('dd', { text: v })])),
      d.keywords.length ? h('p', { class: 'small muted', text: d.keywords.join(', ') }) : null);
  }

  step(dir) {
    const { prev, next } = this.neighbours();
    const target = dir < 0 ? prev : next;
    if (target) this.app.navigate(`/photo/${target.id}`, true);
  }

  bindSwipe() {
    let x0 = null, y0 = 0, t0 = 0, dx = 0, id = null;
    const st = this.stage;
    st.addEventListener('pointerdown', (e) => {
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      x0 = e.clientX; y0 = e.clientY; t0 = performance.now(); dx = 0; id = e.pointerId; this._swiped = false;
    });
    st.addEventListener('pointermove', (e) => {
      if (x0 === null || e.pointerId !== id) return;
      dx = e.clientX - x0;
      if (Math.abs(dx) > 10 && Math.abs(dx) > Math.abs(e.clientY - y0)) {
        this._swiped = true;
        this.img.style.transform = `translateX(${dx}px)`;
        this.img.style.opacity = String(1 - Math.min(0.5, Math.abs(dx) / 600));
      }
    });
    const end = () => {
      if (x0 === null) return;
      const v = Math.abs(dx) / Math.max(1, performance.now() - t0);
      const { prev, next } = this.neighbours();
      const target = dx < 0 ? next : prev;
      if (this._swiped && target && (Math.abs(dx) > SWIPE_MIN || v > 0.5)) {
        this.img.style.transition = 'transform .15s ease-out, opacity .15s';
        this.img.style.transform = `translateX(${dx < 0 ? -innerWidth : innerWidth}px)`;
        setTimeout(() => this.step(dx < 0 ? 1 : -1), 140);
      } else {
        this.img.style.transition = 'transform .2s';
        this.img.style.transform = '';
        this.img.style.opacity = '';
      }
      x0 = null;
      setTimeout(() => { this._swiped = false; }, 50);
    };
    st.addEventListener('pointerup', end);
    st.addEventListener('pointercancel', end);
  }

  onKey(e) {
    if (e.target.closest('input, textarea, dialog') || this.pswp) return;
    if (e.key === 'ArrowRight') this.step(1);
    else if (e.key === 'ArrowLeft') this.step(-1);
    else if (e.key === 'Escape' || e.key === 'ArrowUp') this.app.backToAlbum(this.id);
    else if (e.key === 'Enter' || e.key === 'f') this.app.navigate(`/photo/${this.id}/full`);
  }

  // ---------------------------------------------------------------- full view
  // Enter browser fullscreen FIRST and start PhotoSwipe with the final window size: started the
  // other way round, the window grows while PhotoSwipe lays out and the next photo peeks in.
  openFull() {
    if (this.pswp || this._opening) return;
    const start = () => {
      if (!this._opening) return;   // cancelled (unmounted or navigated away meanwhile)
      this._opening = false;
      if (!this.app.path().endsWith('/full')) return;
      this.startFull();
    };
    this._opening = true;
    let fs = null;
    try {
      if (document.fullscreenEnabled && !document.fullscreenElement) fs = document.documentElement.requestFullscreen();
    } catch { fs = null; }   // iOS: no fullscreen API
    if (fs) {
      fs.then(() => requestAnimationFrame(() => requestAnimationFrame(start))).catch(start);  // no user gesture (live follow) -> reject
      setTimeout(start, 700);   // never wait longer than that
    } else start();
  }

  startFull() {
    const order = this.app.order;
    const index = Math.max(0, order.findIndex(p => p.id === this.id));
    const dataSource = order.map(p => ({
      src: imgUrl(p.sha, 'large'), msrc: imgUrl(p.sha, 'display'), width: p.w, height: p.h,
      alt: pick(p.title)[0] || '', id: p.id,
    }));
    this.pswp = new PhotoSwipe({
      dataSource, index, bgOpacity: 1, loop: false, preload: [1, 1], showHideAnimationType: 'fade',
      closeTitle: t('close'), arrowPrevTitle: t('prev'), arrowNextTitle: t('next'),
      wheelToZoom: true, pinchToClose: false, clickToCloseNonZoomable: false,
      imageClickAction: 'zoom-or-close', tapAction: 'toggle-controls', doubleTapAction: 'zoom',
    });
    this.pswp.on('change', () => {
      const id = dataSource[this.pswp.currIndex].id;
      this.id = id;
      this.app.replaceUrl(`/photo/${id}/full`);
      this.app.onViewChange?.();
    });
    this.pswp.on('destroy', () => {
      const was = this.pswp; this.pswp = null;
      if (was && location.pathname.endsWith('/full')) this.app.navigate(`/photo/${this.id}`, true);
    });
    this.pswp.init();
    this.app.onViewChange?.();   // live: the presenter is in the full view now
    // Esc in browser fullscreen is consumed by the browser: leaving fullscreen closes the full view
    const onFs = () => { if (!document.fullscreenElement && this.pswp) this.pswp.close(); };
    // any later size change (phone address bar, rotation, fullscreen on/off): re-layout the slides
    const onResize = () => requestAnimationFrame(() => { if (this.pswp) this.pswp.updateSize(true); });
    document.addEventListener('fullscreenchange', onFs);
    addEventListener('resize', onResize);
    addEventListener('orientationchange', onResize);
    window.visualViewport?.addEventListener('resize', onResize);   // iOS: address bar in/out, no window resize
    // some browsers report "fullscreen entered" before the final window size: re-layout once the
    // opening animation is over and once more a moment later
    this.pswp.on('openingAnimationEnd', onResize);
    setTimeout(onResize, 500);
    this.pswp.on('close', () => {
      document.removeEventListener('fullscreenchange', onFs);
      removeEventListener('resize', onResize);
      removeEventListener('orientationchange', onResize);
      window.visualViewport?.removeEventListener('resize', onResize);
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    });
  }
}
