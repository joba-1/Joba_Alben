// Album view: pages like a printed album; spreads on wide screens, one page per
// screen on phones; native scroll-snap for swiping (spec-ui §2).

import { h, imgUrl, boot } from './util.js';
import { t, pick } from './i18n.js';
import { layoutPage } from './layout.js';

export function isWide() { return innerWidth >= 1100 && innerWidth > innerHeight * 1.15; }

// sheets: arrays of page indexes; on wide screens the title page (-1) pairs with page 0
export function sheetsFor(nPages, wide) {
  if (!wide) return Array.from({ length: nPages }, (_, i) => [i]);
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
    return h('div', { class: 'page titlepage' },
      h('div', { class: 'tp-inner' },
        h('img', { src: this.app.u('/static/logo.svg'), alt: '', width: 96, height: 96 }),
        h('h1', { text: boot.title }),
        h('p', { class: 'muted', text: `${n} ${t('photos')} · ${this.app.album.pages.length} ${t('pages')}` }),
        h('p', { class: 'muted small', text: t('privateNote') })));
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
      const fig = h('a', { class: 'ph', href: this.app.u(`/photo/${ph.id}`), dataset: { id: ph.id },
        onclick: (e) => { e.preventDefault(); this.app.navigate(`/photo/${ph.id}`); } },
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
  currentPage() { const sh = this.sheets[this.sheetIndex] || [0]; return Math.max(0, sh.find(x => x >= 0) ?? 0); }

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
      this.app.replaceUrl(this.currentPage() > 0 ? `/p/${this.currentPage() + 1}` : '/');
      this.app.onViewChange?.();
    }, 90);
  }

  updateNav() {
    this.navL.disabled = this.sheetIndex <= 0;
    this.navR.disabled = this.sheetIndex >= this.sheets.length - 1;
    const label = this.strip.querySelector('.strip-label');
    const sh = this.sheets[this.sheetIndex] || [];
    const nums = sh.filter(x => x >= 0).map(x => x + 1);
    label.textContent = `${t('page')} ${nums.join('–') || 1} / ${this.app.album.pages.length}`;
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
