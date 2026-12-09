// Uploads: drop files/folders or pick them, resumable chunked transfer with
// pause / continue / abort / retry (docs/spec-upload.md §1-§2).

import { h, api, u, boot, toast, modal, fmtBytes, ApiError } from './util.js';
import { t } from './i18n.js';

const IMG_RE = /\.(jpe?g|png|heic|heif|webp|avif|tiff?)$/i;
const PARALLEL = 2;
const MAX_TRIES = 8;
const ACTIVE = ['queued', 'hashing', 'uploading', 'waiting', 'finishing'];   // still in progress
const ABORTABLE = ['queued', 'hashing', 'uploading', 'waiting', 'paused', 'failed'];   // not yet on the server
const AUTO_HIDE_MS = 5000;   // a finished queue without problems disappears by itself

function isImage(f) { return IMG_RE.test(f.name) || /^image\//.test(f.type); }

// walk dropped folders (webkitGetAsEntry works in Chrome, Edge, Firefox, Safari)
async function filesFromDataTransfer(dt) {
  const out = [];
  const entries = [...dt.items].map(i => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
  if (!entries.length) return [...dt.files];
  const readAll = (reader) => new Promise((res, rej) => {
    const acc = [];
    const next = () => reader.readEntries(batch => { if (!batch.length) res(acc); else { acc.push(...batch); next(); } }, rej);
    next();
  });
  const walk = async (e) => {
    if (e.isFile) out.push(await new Promise((res, rej) => e.file(res, rej)));
    else if (e.isDirectory) for (const c of await readAll(e.createReader())) await walk(c);
  };
  for (const e of entries) await walk(e);
  return out;
}

async function sha256(file) {
  const buf = await file.arrayBuffer();
  const d = await crypto.subtle.digest('SHA-256', buf);
  return [...new Uint8Array(d)].map(b => b.toString(16).padStart(2, '0')).join('');
}

class Item {
  constructor(file, opts) {
    this.file = file; this.opts = opts; this.state = 'queued'; this.offset = 0; this.tries = 0;
    this.id = null; this.sha = null; this.error = ''; this.ctrl = null; this.el = null;
  }
}

export class Uploader {
  constructor(app) {
    this.app = app;
    this.items = [];
    this.running = 0;
    this.panel = null;
    this.batch = '';
    addEventListener('beforeunload', (e) => {
      if (this.items.some(i => ['queued', 'hashing', 'uploading'].includes(i.state))) { e.preventDefault(); e.returnValue = ''; }
    });
    this.installDropZone();
  }

  // ------------------------------------------------------------ entry points
  installDropZone() {
    let depth = 0;
    const zone = h('div', { class: 'dropzone' }, h('div', {}, h('div', { class: 'big', text: '⬆' }), h('p', { text: t('dropHere') })));
    document.body.append(zone);
    const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes('Files');
    addEventListener('dragenter', (e) => { if (!hasFiles(e)) return; depth++; zone.classList.add('on'); e.preventDefault(); });
    addEventListener('dragleave', (e) => { if (!hasFiles(e)) return; depth = Math.max(0, depth - 1); if (!depth) zone.classList.remove('on'); });
    addEventListener('dragover', (e) => { if (hasFiles(e)) e.preventDefault(); });
    addEventListener('drop', async (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault(); depth = 0; zone.classList.remove('on');
      this.offer(await filesFromDataTransfer(e.dataTransfer));
    });
  }

  pick(folder = false) {
    const input = h('input', { type: 'file', multiple: true, accept: 'image/*,.heic,.heif' });
    if (folder) input.webkitdirectory = true;
    input.addEventListener('change', () => this.offer([...input.files]));
    input.click();
  }

  // ------------------------------------------------------------ dialog (spec-upload §1)
  async offer(files) {
    const imgs = files.filter(isImage);
    const skipped = files.length - imgs.length;
    if (!imgs.length) { toast(t('noImages'), { error: true }); return; }
    const maxB = boot.upload.max_file_mb * 1024 * 1024;
    const tooBig = imgs.filter(f => f.size > maxB);
    const ok = imgs.filter(f => f.size <= maxB);
    const total = ok.reduce((a, f) => a + f.size, 0);
    const def = boot.upload.default_location;
    const radio = (v, label, hint) => h('label', { class: 'radio' },
      h('input', { type: 'radio', name: 'loc', value: v, checked: v === def }), h('span', {}, h('b', { text: label }), h('br'), h('small', { class: 'muted', text: hint })));
    const note = h('input', { maxlength: 300, placeholder: t('uploadNoteHint') });
    const form = h('div', { class: 'upload-dialog' },
      h('p', {}, h('b', { text: `${ok.length} ${t('photos')}` }), ` · ${fmtBytes(total)}`),
      skipped ? h('p', { class: 'small muted', text: `${skipped} ${t('notImagesSkipped')}` }) : null,
      tooBig.length ? h('p', { class: 'small error', text: `${tooBig.length} ${t('tooBigSkipped')} (> ${boot.upload.max_file_mb} MB)` }) : null,
      h('fieldset', { onchange: (e) => e.currentTarget.classList.remove('need') }, h('legend', { text: t('location') + ' – ' + t('pleaseChoose') }),
        radio('remove', t('locRemove'), t('locRemoveHint')),
        radio('keep', t('locKeep'), t('locKeepHint'))),
      h('label', {}, t('uploadNote'), note),
      h('p', { class: 'small muted', text: t('uploadLimitHint').replace('{n}', boot.upload.max_photos) }));
    const fs = form.querySelector('fieldset');
    const r = await modal(t('uploadTitle'), form, [{ label: t('cancel'), value: 'no' }, { label: t('startUpload'), value: 'yes', primary: true,
      onclick: (e) => {  // no preselection: the uploader must choose (decision Q5)
        if (!form.querySelector('input[name=loc]:checked')) { e.preventDefault(); fs.classList.add('need'); fs.querySelector('input').focus(); }
      } }]);
    if (r !== 'yes' || !ok.length) return;
    const picked = form.querySelector('input[name=loc]:checked');
    if (!picked) return;
    const loc = picked.value;
    this.batch = Math.random().toString(36).slice(2, 10);
    const opts = { location: loc, note: note.value.trim(), batch: this.batch };
    for (const f of ok) this.items.push(new Item(f, opts));
    this.showPanel(true);
    this.pump();
  }

  // ------------------------------------------------------------ queue
  pump() {
    this.render();
    while (this.running < PARALLEL) {
      const it = this.items.find(i => i.state === 'queued');
      if (!it) break;
      this.running++;
      this.process(it).finally(() => { this.running--; this.pump(); });
    }
    clearTimeout(this._hideT);
    if (!this.items.some(i => ACTIVE.includes(i.state)) && this.items.some(i => i.state === 'done')) {
      if (!this._doneToast) { this._doneToast = true; toast(t('uploadDone')); }
    } else this._doneToast = false;
    // all finished and nothing left to decide (no failed or paused uploads): tidy up
    if (this.items.length && this.items.every(i => ['done', 'duplicate', 'aborted'].includes(i.state))) {
      this._hideT = setTimeout(() => this.closePanel(), AUTO_HIDE_MS);
    }
  }

  async process(it) {
    try {
      if (!it.sha) { it.state = 'hashing'; this.render(); it.sha = await sha256(it.file); }
      if (it.state !== 'hashing' && it.state !== 'queued') return;
      it.state = 'uploading'; this.render();
      if (!it.id) {
        let r;
        try {
          r = await api('POST', '/api/uploads', { name: it.file.name, size: it.file.size, mtime: Math.round(it.file.lastModified / 1000),
            sha256: it.sha, location: it.opts.location, note: it.opts.note, batch: it.opts.batch });
        } catch (e) {
          if (e instanceof ApiError && e.status === 409 && e.data?.error === 'limit_reached') { it.state = 'failed'; it.error = t('limitReached'); it.fatal = true; return; }
          if (e instanceof ApiError && (e.status === 413 || e.status === 400)) { it.state = 'failed'; it.error = t('error'); it.fatal = true; return; }
          throw e;
        }
        if (r.duplicate) { it.state = 'duplicate'; it.dupPage = r.page; it.photo = r.duplicate; return; }
        it.id = r.id; it.offset = r.offset;
      }
      const chunk = Math.round(boot.upload.chunk_mb * 1024 * 1024);
      while (it.offset < it.file.size) {
        if (it.state !== 'uploading') return; // paused or aborted
        const end = Math.min(it.file.size, it.offset + chunk);
        it.ctrl = new AbortController();
        const resp = await fetch(u(`/api/uploads/${it.id}`), {
          method: 'PATCH', body: it.file.slice(it.offset, end), signal: it.ctrl.signal, credentials: 'same-origin',
          headers: { 'X-CSRF-Token': boot.csrf, 'Upload-Offset': String(it.offset), 'Content-Type': 'application/offset+octet-stream' },
        });
        if (resp.status === 204) { it.offset = +resp.headers.get('Upload-Offset'); it.tries = 0; this.renderItem(it); continue; }
        if (resp.status === 409 && resp.headers.get('Upload-Offset')) { it.offset = +resp.headers.get('Upload-Offset'); continue; }
        if (resp.status === 401) { location.href = u('/login'); return; }
        throw new Error(`HTTP ${resp.status}`);
      }
      it.state = 'finishing'; this.render();
      const done = await fetch(u(`/api/uploads/${it.id}/complete`), { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRF-Token': boot.csrf } });
      const data = await done.json().catch(() => ({}));
      if (done.ok) { it.state = 'done'; it.photo = data.photo_id; return; }
      if (done.status === 415) { it.state = 'failed'; it.error = t('notAnImage'); it.fatal = true; return; }
      if (done.status === 409 && data.offset != null) { it.offset = data.offset; throw new Error(data.error); }
      throw new Error(data.error || `HTTP ${done.status}`);
    } catch (e) {
      if (e.name === 'AbortError') return;
      if (it.state === 'paused' || it.state === 'aborted') return;
      it.tries++;
      if (it.tries >= MAX_TRIES) { it.state = 'failed'; it.error = String(e.message || e); return; }
      const wait = Math.min(60, 2 ** (it.tries - 1)) * 1000;
      it.state = 'waiting'; it.error = `${t('retryIn')} ${Math.round(wait / 1000)} s`; this.render();
      await new Promise(r => setTimeout(r, wait));
      if (it.state === 'waiting') { it.state = 'queued'; it.error = ''; }
    } finally { it.ctrl = null; }
  }

  pause(it) { if (['queued', 'uploading', 'waiting', 'hashing'].includes(it.state)) { it.state = 'paused'; it.ctrl?.abort(); this.pump(); } }
  resume(it) { if (it.state === 'paused' || (it.state === 'failed' && !it.fatal)) { it.state = 'queued'; it.tries = 0; it.error = ''; this.pump(); } }
  async abort(it) {
    // finished uploads ('finishing' is the server storing the photo) cannot be aborted any more
    if (!ABORTABLE.includes(it.state)) return;
    it.state = 'aborted'; it.ctrl?.abort();
    if (it.id) { try { await api('DELETE', `/api/uploads/${it.id}`); } catch { /* gone or already complete */ } }
    this.pump();
  }
  all(fn) { [...this.items].forEach(i => fn.call(this, i)); }

  // ------------------------------------------------------------ panel
  showPanel(open) {
    if (!this.panel) {
      this.list = h('div', { class: 'uq-list' });
      this.summary = h('span', { class: 'uq-sum' });
      this.panel = h('section', { class: 'uqueue', 'aria-label': t('uploads') },
        h('div', { class: 'uq-head' },
          h('button', { class: 'link', onclick: () => this.panel.classList.toggle('min') }, this.summary),
          h('span', { class: 'grow' }),
          this.btnPauseAll = h('button', { class: 'icon', title: t('pauseAll'), 'aria-label': t('pauseAll'), onclick: () => this.all(this.pause) }, '⏸'),
          this.btnResumeAll = h('button', { class: 'icon', title: t('resumeAll'), 'aria-label': t('resumeAll'), onclick: () => this.all(this.resume) }, '▶'),
          this.btnAbortAll = h('button', { class: 'icon', title: t('abortAll'), 'aria-label': t('abortAll'), onclick: () => this.all(this.abort) }, '✕'),
          h('button', { class: 'icon', title: t('close'), 'aria-label': t('close'), onclick: () => this.closePanel() }, '▾')),
        this.list);
      document.body.append(this.panel);
    }
    this.panel.hidden = false;
    if (open) this.panel.classList.remove('min');
    this.render();
  }

  closePanel() {
    clearTimeout(this._hideT);
    if (this.items.some(i => ACTIVE.includes(i.state))) { this.panel.classList.add('min'); return; }
    this.items = this.items.filter(i => ['paused', 'failed'].includes(i.state));
    if (!this.items.length) this.panel.hidden = true; else this.render();
  }

  render() {
    if (!this.panel) return;
    const n = this.items.length;
    const done = this.items.filter(i => ['done', 'duplicate'].includes(i.state)).length;
    const failed = this.items.filter(i => i.state === 'failed').length;
    const bytes = this.items.reduce((a, i) => a + i.file.size, 0);
    const sent = this.items.reduce((a, i) => a + (['done', 'duplicate'].includes(i.state) ? i.file.size : i.offset), 0);
    this.summary.textContent = `⬆ ${done}/${n} · ${Math.round(100 * sent / Math.max(1, bytes))} %${failed ? ` · ${failed} ${t('failed')}` : ''}`;
    // global buttons only when they can do something
    this.btnPauseAll.hidden = !this.items.some(i => ['queued', 'uploading', 'waiting', 'hashing'].includes(i.state));
    this.btnResumeAll.hidden = !this.items.some(i => i.state === 'paused' || (i.state === 'failed' && !i.fatal));
    this.btnAbortAll.hidden = !this.items.some(i => ABORTABLE.includes(i.state));
    for (const it of this.items) {
      if (!it.el) { it.el = this.itemEl(it); this.list.append(it.el); }
      this.renderItem(it);
    }
    for (const el of [...this.list.children]) if (!this.items.some(i => i.el === el)) el.remove();
  }

  itemEl(it) {
    it.bar = h('div', { class: 'bar' }, h('i'));
    it.stateEl = h('small', { class: 'muted' });
    it.btns = h('span', { class: 'uq-btns' });
    return h('div', { class: 'uq-item' }, h('div', { class: 'uq-name', text: it.file.name }), it.bar, h('div', { class: 'uq-row' }, it.stateEl, it.btns));
  }

  renderItem(it) {
    if (!it.el) return;
    const pct = ['done', 'duplicate'].includes(it.state) ? 100 : Math.round(100 * it.offset / Math.max(1, it.file.size));
    it.bar.firstChild.style.width = pct + '%';
    it.el.dataset.state = it.state;
    const label = { queued: t('stQueued'), hashing: t('stHashing'), uploading: `${pct} %`, paused: t('stPaused'),
      waiting: it.error, finishing: t('stFinishing'), done: t('stDone'), aborted: t('stAborted'),
      duplicate: `${t('stDuplicate')}${it.dupPage ? ` (${t('page')} ${it.dupPage})` : ''}`, failed: `${t('failed')}: ${it.error}` }[it.state];
    it.stateEl.textContent = label || it.state;
    const b = (sym, title, fn) => h('button', { class: 'icon', title, 'aria-label': title, onclick: () => fn.call(this, it) }, sym);
    const btns = [];
    if (['queued', 'uploading', 'waiting', 'hashing'].includes(it.state)) btns.push(b('⏸', t('pause'), this.pause));
    if (it.state === 'paused') btns.push(b('▶', t('resume'), this.resume));
    if (it.state === 'failed' && !it.fatal) btns.push(b('↻', t('retry'), this.resume));
    if (ABORTABLE.includes(it.state)) btns.push(b('✕', t('abort'), this.abort));
    if (it.photo && ['done', 'duplicate'].includes(it.state)) btns.push(h('button', { class: 'link', onclick: () => this.app.navigate(`/photo/${it.photo}`) }, t('show')));
    it.btns.replaceChildren(...btns);
  }
}
