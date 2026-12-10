// Arrange mode: all pages as a vertical contact sheet; drag within and between
// pages (SortableJS), plus a menu fallback that needs no dragging (spec-ui §5).

import { h, api, imgUrl, toast, modal, ApiError } from './util.js';
import { t, pick } from './i18n.js';

const ERR = { nothing_to_undo: 'nothingToUndo', moved_since: 'movedSince', page_not_empty: 'pageNotEmpty' };

export class ArrangeView {
  constructor(app) { this.app = app; this.sortables = []; }

  mount(container) {
    this.container = container;
    this.render();
  }

  unmount() { this.sortables.forEach(s => s.destroy()); this.sortables = []; }

  refresh() {
    const y = this.scroller ? this.scroller.scrollTop : 0;
    this.unmount();
    this.render();
    this.scroller.scrollTop = y;
  }

  async op(body, okMsg) {
    try {
      const r = await api('POST', '/api/op', body);
      await this.app.reloadAlbum(r.rev);
      if (okMsg) toast(okMsg, { action: { label: t('undo'), fn: () => this.undo() } });
    } catch (e) {
      toast(e instanceof ApiError && ERR[e.message] ? t(ERR[e.message]) : t('error'), { error: true });
      await this.app.reloadAlbum();
    }
  }

  async undo() {
    try {
      const r = await api('POST', '/api/undo');
      await this.app.reloadAlbum(r.rev);
    } catch (e) {
      toast(e instanceof ApiError && ERR[e.message] ? t(ERR[e.message]) : t('error'), { error: true });
    }
  }

  render() {
    const pages = this.app.album.pages;
    const list = h('div', { class: 'arrange-list' });
    list.append(this.insertBtn(0));
    pages.forEach((p, pi) => {
      list.append(this.pageBlock(p, pi, pages.length));
      list.append(this.insertBtn(pi + 1));
    });
    const banner = h('div', { class: 'arrange-banner' },
      h('span', { text: '✥ ' + t('arrangeBanner') }),
      h('span', { class: 'grow' }),
      h('button', { onclick: () => this.undo() }, '↶ ', t('undo')),
      h('button', { class: 'primary', onclick: () => this.app.navigate('/') }, t('done')));
    this.trash = h('section', { class: 'trash', hidden: true });
    this.scroller = h('div', { class: 'arrange-scroll' }, list, this.trash);
    if (this.app.me.admin) this.loadTrash();
    this.container.replaceChildren(h('div', { class: 'arrangeview' }, banner, this.scroller));
    const Sortable = window.Sortable;
    for (const grid of list.querySelectorAll('.grid')) {
      this.sortables.push(Sortable.create(grid, {
        group: 'photos', animation: 150, delay: 180, delayOnTouchOnly: true, ghostClass: 'ghost',
        chosenClass: 'chosen', handle: '.thumb', filter: '.menu-btn', preventOnFilter: false,
        scroll: true, scrollSensitivity: 90, scrollSpeed: 18, bubbleScroll: true,
        onEnd: (ev) => {
          const id = +ev.item.dataset.id;
          const toPage = +ev.to.dataset.pageId;
          if (ev.from === ev.to && ev.oldIndex === ev.newIndex) return;
          const pi = this.app.album.pages.findIndex(p => p.id === toPage);
          this.op({ op: 'move', photo: id, to_page: toPage, to_index: ev.newIndex }, `${t('moved')} ${pi + 1}`);
        },
      }));
    }
  }

  async loadTrash() {
    let items = [];
    try { items = await api('GET', '/api/trash'); } catch { return; }
    this.trash.hidden = !items.length;
    this.trash.replaceChildren(
      h('h2', { text: `🗑 ${t('trash')} (${items.length})` }),
      h('p', { class: 'small muted', text: t('trashHint') }),
      h('div', { class: 'grid' }, items.map(it => h('div', { class: 'athumb', style: { '--r': it.w / it.h } },
        h('img', { class: 'thumb', src: imgUrl(it.sha, 'thumb'), alt: pick(it.title)[0] || '', loading: 'lazy' }),
        h('div', { class: 'cap', text: `${pick(it.title)[0] || t('noTitle')} · ${it.deleted_by}` }),
        h('button', { class: 'restore', type: 'button', onclick: () => this.op({ op: 'photo.restore', photo: it.id }, t('restored')) }, '↩ ', t('restore'))))));
  }

  insertBtn(at) {
    return h('button', { class: 'insert-page', onclick: () => this.op({ op: 'page.add', at_position: at }) }, t('insertPage'));
  }

  pageBlock(p, pi, n) {
    const [ptitle] = pick(p.title);
    const grid = h('div', { class: 'grid', dataset: { pageId: p.id } },
      p.photos.map((ph, i) => this.thumb(ph, p, pi, i)));
    const head = h('div', { class: 'page-head' },
      h('b', { text: `${t('page')} ${pi + 1}` }),
      h('button', { class: 'link ptitle-edit', onclick: () => this.editPageTitle(p) }, ptitle ? `„${ptitle}“ ✎` : `${t('pageTitle')} ✎`),
      h('span', { class: 'grow' }),
      h('button', { class: 'icon', title: t('movePageUp'), 'aria-label': t('movePageUp'), disabled: pi === 0,
        onclick: () => this.op({ op: 'page.move', page: p.id, to_position: pi - 1 }) }, '↑'),
      h('button', { class: 'icon', title: t('movePageDown'), 'aria-label': t('movePageDown'), disabled: pi === n - 1,
        onclick: () => this.op({ op: 'page.move', page: p.id, to_position: pi + 1 }) }, '↓'),
      !p.photos.length && n > 1 ? h('button', { class: 'icon', title: t('deletePage'), 'aria-label': t('deletePage'),
        onclick: () => this.op({ op: 'page.remove', page: p.id }) }, '🗑') : null);
    return h('section', { class: 'apage' + (p.photos.length ? '' : ' empty') }, head, grid,
      p.photos.length ? null : h('div', { class: 'empty-hint', text: t('emptyPage') }));
  }

  thumb(ph, p, pi, i) {
    const [title] = pick(ph.title);
    const ratio = ph.w / ph.h;
    return h('div', { class: 'athumb', dataset: { id: ph.id }, style: { '--r': ratio } },
      h('img', { class: 'thumb', src: imgUrl(ph.sha, 'thumb'), alt: title, draggable: 'false', loading: 'lazy', style: { background: ph.color } }),
      h('div', { class: 'cap', text: title || '' }),
      h('button', { class: 'menu-btn', 'aria-label': '⋯', onclick: (e) => { e.stopPropagation(); this.menu(ph, p, pi, i); } }, '⋯'));
  }

  async menu(ph, p, pi, i) {
    const pages = this.app.album.pages;
    const sel = h('select', { class: 'pagesel' }, pages.map((pg, k) => h('option', { value: pg.id, selected: k === pi }, `${t('page')} ${k + 1}`)));
    const mine = ph.uploader_email === this.app.me.email || this.app.me.admin;
    const choice = await modal(pick(ph.title)[0] || t('noTitle'), h('div', { class: 'menu' },
      h('label', {}, t('moveTo'), ' ', sel)), [
      { label: t('moveEarlier'), value: 'earlier' },
      { label: t('moveLater'), value: 'later' },
      { label: t('toNewPage'), value: 'newpage' },
      mine ? { label: t('removePhoto'), value: 'remove' } : null,
      { label: t('cancel'), value: 'cancel' },
      { label: 'OK', value: 'move', primary: true },
    ].filter(Boolean));
    if (choice === 'move' && +sel.value !== p.id) {
      const k = pages.findIndex(pg => pg.id === +sel.value);
      this.op({ op: 'move', photo: ph.id, to_page: +sel.value, to_index: 1e6 }, `${t('moved')} ${k + 1}`);
    } else if (choice === 'earlier') {
      if (i > 0) this.op({ op: 'move', photo: ph.id, to_page: p.id, to_index: i - 1 });
      else if (pi > 0) this.op({ op: 'move', photo: ph.id, to_page: pages[pi - 1].id, to_index: 1e6 }, `${t('moved')} ${pi}`);
    } else if (choice === 'later') {
      if (i < p.photos.length - 1) this.op({ op: 'move', photo: ph.id, to_page: p.id, to_index: i + 1 });
      else if (pi < pages.length - 1) this.op({ op: 'move', photo: ph.id, to_page: pages[pi + 1].id, to_index: 0 }, `${t('moved')} ${pi + 2}`);
    } else if (choice === 'newpage') {
      try {
        const r = await api('POST', '/api/op', { op: 'page.add', at_position: pi + 1 });
        await this.op({ op: 'move', photo: ph.id, to_page: r.op.page, to_index: 0 }, `${t('moved')} ${pi + 2}`);
      } catch { toast(t('error'), { error: true }); }
    } else if (choice === 'remove') {
      if (await modal(t('removePhoto'), h('p', { text: t('reallyRemove') }), [{ label: t('cancel'), value: 'no' }, { label: t('removePhoto'), value: 'yes', primary: true }]) === 'yes')
        this.op({ op: 'photo.delete', photo: ph.id });
    }
  }

  async editPageTitle(p) {
    const lang = this.app.lang;
    const cur = (p.title || {})[lang] || '';
    const input = h('input', { maxlength: 200, value: cur });
    let parent = null;
    try {
      const hist = await api('GET', `/api/history?page=${p.id}&field=page_title&lang=${lang}`);
      parent = hist.length ? hist[0].id : null;
    } catch { /* ignore */ }
    const r = await modal(t('pageTitle'), input, [{ label: t('cancel'), value: 'no' }, { label: t('save'), value: 'yes', primary: true }]);
    if (r !== 'yes') return;
    try {
      await api('POST', '/api/text', { page: p.id, field: 'page_title', lang, body: input.value, parent });
      await this.app.reloadAlbum();
    } catch { toast(t('error'), { error: true }); }
  }
}
