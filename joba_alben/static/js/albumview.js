// Album view: pages like a printed album; spreads on wide screens, one page per
// screen on phones; native scroll-snap for swiping (spec-ui §2).

import { h, fill, imgUrl, boot, api, modal, toast, fmtTs, wordDiff, ApiError } from './util.js';
import { t, pick, lang } from './i18n.js';
import { layoutPage } from './layout.js';

export function isWide() { return innerWidth >= 1100 && innerWidth > innerHeight * 1.15; }

// sheets: arrays of page indexes; -1 is the title page (album description).
// Wide screens pair it with page 0 like a book; phones show it as the first screen.
export function sheetsFor(nPages, wide) {
  if (!wide) return [[-1], ...Array.from({ length: nPages }, (_, i) => [i])];
  const out = [[-1, 0]];
  for (let i = 1; i < nPages; i += 2) out.push(i + 1 < nPages ? [i, i + 1] : [i]);
  return out;
}

export class AlbumView {
  constructor(app) {
    this.app = app;
    this.el = null;
    this.wide = isWide();
    this.sheetIndex = 0;
    this._onResize = () => this.relayout();
    this._onKey = (e) => this.onKey(e);
  }

  mount(container, pageIndex) {
    this.wide = isWide();
    const pages = this.app.album.pages;
    this.sheets = sheetsFor(pages.length, this.wide);
    this.book = h('div', { class: 'book' + (this.wide ? ' wide' : ''), tabindex: '-1' });
    this.sheets.forEach((sh, si) => {
      const sheet = h('section', { class: 'sheet', dataset: { sheet: si } });
      sh.forEach(pi => sheet.append(pi === -1 ? this.titlePage() : this.pageEl(pi)));
      this.book.append(sheet);
    });
    this.strip = this.pageStrip();
    this.navL = h('button', { class: 'edge prev', 'aria-label': t('prevPage'), onclick: () => this.go(this.sheetIndex - 1) }, '‹');
    this.navR = h('button', { class: 'edge next', 'aria-label': t('nextPage'), onclick: () => this.go(this.sheetIndex + 1) }, '›');
    this.el = h('div', { class: 'albumview' }, this.book, this.navL, this.navR, this.strip);
    container.replaceChildren(this.el);
    this.book.addEventListener('scroll', () => this.onScroll(), { passive: true });
    // Dragging a photo with the mouse here does nothing (arranging is its own mode): instead of a
    // misleading browser drag, point to "Arrange" once per session.
    this.book.addEventListener('dragstart', (e) => e.preventDefault());
    this.book.addEventListener('pointerdown', (e) => {
      if (e.pointerType !== 'mouse' || e.button !== 0 || !e.target.closest('.ph')) return;
      const x0 = e.clientX, y0 = e.clientY;
      const move = (m) => {
        if (Math.hypot(m.clientX - x0, m.clientY - y0) < 12) return;
        removeEventListener('pointermove', move);
        this._dragHint = true;   // the following click must not open the photo
        let shown = false;
        try { shown = sessionStorage.getItem('fa_drag_hint') === '1'; sessionStorage.setItem('fa_drag_hint', '1'); } catch { /* private mode */ }
        if (!shown && !this.app.me.guest) toast(t('dragHint'), { ms: 8000, action: { label: '✥ ' + t('arrange'), fn: () => this.app.navigate('/arrange') } });
      };
      addEventListener('pointermove', move);
      addEventListener('pointerup', () => removeEventListener('pointermove', move), { once: true });
    });
    addEventListener('resize', this._onResize);
    addEventListener('keydown', this._onKey);
    requestAnimationFrame(() => {
      this.relayout();
      this.go(this.sheetOfPage(pageIndex || 0), false);
    });
  }

  unmount() {
    removeEventListener('resize', this._onResize);
    removeEventListener('keydown', this._onKey);
  }

  // re-render after an album change, keeping the position
  refresh() {
    const page = this.currentPage();
    this.unmount();
    this.mount(this.el.parentNode, Math.min(page, this.app.album.pages.length - 1));
  }

  titlePage() {
    const n = this.app.album.pages.reduce((a, p) => a + p.photos.length, 0);
    const [desc, fb] = pick(this.app.album.description);
    return h('div', { class: 'page titlepage' },
      h('div', { class: 'tp-inner' },
        h('img', { src: this.app.u('/static/logo.svg'), alt: '', width: 96, height: 96 }),
        h('h1', { text: boot.title }),
        h('div', { class: 'tp-desc' + (desc ? '' : ' muted') + (fb ? ' fallback' : '') }, desc || t('addAlbumDescription')),
        h('div', { class: 'tp-tools' },
          h('button', { class: 'icon member-only', title: t('edit'), 'aria-label': t('edit'), onclick: () => this.editDescription() }, '✎'),
          h('button', { class: 'icon', title: t('versions'), 'aria-label': t('versions'), onclick: () => this.descriptionVersions() }, '🕘')),
        h('p', { class: 'muted', text: `${n} ${t('photos')} · ${this.app.album.pages.length} ${t('pages')}` }),
        boot.map && this.app.album.located ? h('button', { class: 'tp-route', type: 'button', onclick: () => this.app.navigate('/map') }, '🗺 ', t('route')) : null,
        h('p', { class: 'muted small', text: t('privateNote') })));
  }

  async editDescription() {
    let hist = await api('GET', `/api/history?field=album_description&lang=${lang}`);
    const ta = h('textarea', { rows: 9, maxlength: 3000 });
    const [cur, fb] = pick(this.app.album.description);
    ta.value = fb ? '' : cur;
    if (fb) ta.placeholder = cur;
    const r = await modal(t('albumDescription'), h('div', { class: 'feedback' }, ta,
      h('p', { class: 'small muted', text: t('albumDescriptionHint') })),
      [{ label: t('cancel'), value: 'no' }, { label: t('save'), value: 'yes', primary: true }]);
    if (r !== 'yes') return;
    try {
      await api('POST', '/api/text', { field: 'album_description', lang, body: ta.value, parent: hist.length ? hist[0].id : null });
      await this.app.reloadAlbum(null, true, true);
    } catch (e) {
      toast(e instanceof ApiError && e.status === 409 ? t('conflictTitle') : t('error'), { error: true });
    }
  }

  async descriptionVersions() {
    const hist = await api('GET', `/api/history?field=album_description&lang=${lang}`);
    if (!hist.length) { toast(t('addAlbumDescription')); return; }
    const current = hist[0];
    const preview = h('div', { class: 'vpreview' });
    const show = (v) => fill(preview,
      h('p', { class: 'diff' }, wordDiff(current.body, v.body).map(p => p.op === '=' ? p.text : h(p.op === '+' ? 'ins' : 'del', { text: p.text }))),
      v.id !== current.id ? h('button', { class: 'primary member-only', type: 'button', onclick: async () => {
        await api('POST', '/api/text', { field: 'album_description', lang, body: v.body, parent: current.id });
        document.querySelector('dialog.modal')?.close();
        await this.app.reloadAlbum(null, true, true);
      } }, t('restore')) : null);
    const list = h('div', { class: 'versions' }, hist.map(v => h('button', { type: 'button', class: 'version', onclick: () => show(v) },
      h('b', { text: v.source === 'user' ? v.author_name : t('imported') }), ' · ', fmtTs(v.created_at, lang),
      v.id === current.id ? h('small', { text: ` (${t('current')})` }) : null)));
    show(current);
    await modal(`${t('versions')} – ${t('albumDescription')}`, h('div', { class: 'vwrap' }, list, preview), [{ label: t('close'), value: 'close' }]);
  }

  pageEl(pi) {
    const p = this.app.album.pages[pi];
    const [ptitle] = pick(p.title);
    const body = h('div', { class: 'page-body' });
    const el = h('div', { class: 'page', dataset: { page: pi } },
      ptitle ? h('div', { class: 'page-title', text: ptitle }) : null,
      body,
      h('div', { class: 'page-no', text: String(pi + 1) }));
    for (const ph of p.photos) {
      const [title, fb] = pick(ph.title);
      const img = h('img', { alt: title || t('noTitle'), loading: 'lazy', decoding: 'async', draggable: 'false' });
      img.dataset.sha = ph.sha;
      const fig = h('a', { class: 'ph', href: this.app.u(`/photo/${ph.id}`), dataset: { id: ph.id }, draggable: 'false',
        onclick: (e) => { e.preventDefault(); if (this._dragHint) { this._dragHint = false; return; } this.app.navigate(`/photo/${ph.id}`); } },
        h('div', { class: 'ph-img', style: { background: ph.color } }, img),
        h('div', { class: 'cap' + (fb ? ' fallback' : ''), text: title || '' }));
      if (ph.status === 'processing') fig.classList.add('processing');
      body.append(fig);
    }
    return el;
  }

  relayout() {
    if (!this.el) return;
    if (isWide() !== this.wide) { this.refresh(); return; }
    for (const pageEl of this.book.querySelectorAll('.page[data-page]')) {
      const pi = +pageEl.dataset.page;
      const body = pageEl.querySelector('.page-body');
      const W = body.clientWidth, H = body.clientHeight;
      const photos = this.app.album.pages[pi].photos;
      const capH = 24;  // caption: .9rem serif * 1.3 + 4px padding ~ 23px on every screen
      const { boxes, height } = layoutPage(photos.map(p => p.w / p.h), W, H, { gap: W < 500 ? 8 : 14, capH });
      body.classList.toggle('overflow', height > H + 1);
      [...body.children].forEach((fig, i) => {
        const b = boxes[i]; if (!b) return;
        Object.assign(fig.style, { left: b.x + 'px', top: b.y + 'px', width: b.w + 'px' });
        const box = fig.firstChild;
        box.style.height = b.h + 'px';
        const img = box.firstChild;
        const need = b.w * (devicePixelRatio || 1);
        const variant = need <= 520 ? 'thumb' : 'display';
        const src = imgUrl(img.dataset.sha, variant);
        if (img.getAttribute('src') !== src) img.src = src;
      });
      if (!photos.length) body.replaceChildren(h('div', { class: 'empty', text: t('emptyPage') }));
    }
    this.updateNav();
  }

  sheetOfPage(pi) { return Math.max(0, this.sheets.findIndex(sh => sh.includes(pi))); }
  // first photo page of the visible sheet; -1 while only the title page is visible
  currentPage() { const sh = this.sheets[this.sheetIndex] || [-1]; const p = sh.find(x => x >= 0); return p ?? -1; }

  go(si, smooth = true) {
    si = Math.max(0, Math.min(this.sheets.length - 1, si));
    const target = this.book.children[si];
    if (!target) return;
    this.book.scrollTo({ left: target.offsetLeft, behavior: smooth && !matchMedia('(prefers-reduced-motion: reduce)').matches ? 'smooth' : 'auto' });
    this.sheetIndex = si;
    this.updateNav();
  }

  onScroll() {
    clearTimeout(this._st);
    this._st = setTimeout(() => {
      const si = Math.round(this.book.scrollLeft / Math.max(1, this.book.clientWidth));
      if (si !== this.sheetIndex) {
        this.sheetIndex = si;
        this.updateNav();
      }
      this.app.replaceUrl(this.sheetIndex > 0 ? `/p/${Math.max(0, this.currentPage()) + 1}` : '/');
      this.app.onViewChange?.();
    }, 90);
  }

  updateNav() {
    this.navL.disabled = this.sheetIndex <= 0;
    this.navR.disabled = this.sheetIndex >= this.sheets.length - 1;
    const label = this.strip.querySelector('.strip-label');
    const sh = this.sheets[this.sheetIndex] || [];
    const nums = sh.filter(x => x >= 0).map(x => x + 1);
    label.textContent = nums.length ? `${t('page')} ${nums.join('–')} / ${this.app.album.pages.length}` : t('cover');
    this.strip.querySelectorAll('.mini').forEach(m => m.classList.toggle('on', sh.includes(+m.dataset.page)));
    const on = this.strip.querySelector('.mini.on');
    if (on && this.strip.classList.contains('open')) on.scrollIntoView({ block: 'nearest', inline: 'center' });
  }

  pageStrip() {
    const minis = this.app.album.pages.map((p, pi) => {
      const first = p.photos[0];
      return h('button', { class: 'mini', dataset: { page: pi }, 'aria-label': `${t('page')} ${pi + 1}`,
        onclick: () => this.go(this.sheetOfPage(pi)) },
        first ? h('img', { src: imgUrl(first.sha, 'thumb'), alt: '', loading: 'lazy' }) : h('span', { text: '·' }),
        h('small', { text: String(pi + 1) }));
    });
    const strip = h('nav', { class: 'strip' + (this.wide ? ' open' : '') },
      h('button', { class: 'strip-label', onclick: () => strip.classList.toggle('open') }),
      h('div', { class: 'minis' }, minis));
    return strip;
  }

  onKey(e) {
    if (e.target.closest('input, textarea, dialog, [contenteditable]')) return;
    if (e.key === 'ArrowRight' || e.key === 'PageDown') { this.go(this.sheetIndex + 1); e.preventDefault(); }
    else if (e.key === 'ArrowLeft' || e.key === 'PageUp') { this.go(this.sheetIndex - 1); e.preventDefault(); }
    else if (e.key === 'Home') this.go(0);
    else if (e.key === 'End') this.go(this.sheets.length - 1);
  }
}
