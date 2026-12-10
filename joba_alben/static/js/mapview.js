// Travel route: the album's photos with a location, in the order they were taken, on an
// OpenStreetMap map (spec-ui §9). Leaflet is loaded only when the map is opened. Stops whose
// place was only inferred (`joba-alben locate`) are drawn lighter and say "likely"; photos
// without a known place are listed in the popup of the stop before them ("on the way").

import { h, api, u, boot, imgUrl, fmtDate } from './util.js';
import { t, lang } from './i18n.js';

const THUMBS = 8;   // photos shown in a stop's popup
let leaflet = null;

function loadLeaflet() {
  if (!leaflet) {
    leaflet = new Promise((resolve, reject) => {
      document.head.append(h('link', { rel: 'stylesheet', href: u(`/static/vendor/leaflet.css?v=${boot.version}`) }));
      const s = h('script', { src: u(`/static/vendor/leaflet.js?v=${boot.version}`) });
      s.onload = () => resolve(window.L);
      s.onerror = () => { leaflet = null; reject(new Error('leaflet')); };
      document.head.append(s);
    });
  }
  return leaflet;
}

const all = s => [...(s.before || []), ...s.photos, ...(s.after || [])];

function when(s) {
  const prec = s.prec === 'second' || s.prec === 'minute' ? 'day' : s.prec;
  const a = fmtDate(s.first, prec, lang), b = fmtDate(s.last, prec, lang);
  return a === b ? a : `${a} – ${b}`;
}

export class MapView {
  constructor(app) { this.app = app; }

  async mount(container, focus) {
    this.info = h('span', { class: 'small muted' });
    this.mapEl = h('div', { class: 'routemap' });
    this.el = h('div', { class: 'mapview' }, h('div', { class: 'mv-head' }, h('h2', { text: '🗺 ' + t('route') }), this.info), this.mapEl);
    container.replaceChildren(this.el);
    let L, data;
    try { [L, data] = await Promise.all([loadLeaflet(), api('GET', '/api/route')]); }
    catch { this.info.textContent = t('error'); return; }
    if (!this.el.isConnected) return;   // navigated away meanwhile
    const stops = data.stops;
    const n = stops.reduce((a, s) => a + all(s).length, 0);
    this.info.textContent = stops.length ? `${stops.length} ${t('places')} · ${n} ${t('photos')}` : t('noLocations');
    if (!stops.length) return;

    const map = this.map = L.map(this.mapEl);   // whole zoom levels: fractional ones show seams between tiles
    map.attributionControl.setPrefix(false);
    L.tileLayer(u('/tiles/{z}/{x}/{y}.png'), { maxZoom: 19, attribution: boot.map.attribution }).addTo(map);
    const pts = stops.map(s => [s.lat, s.lon]);
    const accent = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim() || '#b5532f';
    if (pts.length > 1) L.polyline(pts, { color: accent, weight: 3, opacity: 0.8, dashArray: '6 6' }).addTo(map);
    this.markers = stops.map((s, i) => L.marker([s.lat, s.lon], {
      title: `${i + 1}. ${s.place || ''}${s.likely ? ` (${t('likely')})` : ''}`,
      icon: L.divIcon({ className: 'mv-stop' + (s.likely ? ' likely' : ''), html: `<span>${i + 1}</span>`, iconSize: [28, 28] }),
    }).addTo(map).bindPopup(() => this.popup(s, i), { minWidth: 220, maxWidth: 320 }));
    map.fitBounds(pts, { padding: [36, 36], maxZoom: 15 });
    const at = focus ? stops.findIndex(s => all(s).some(p => p.id === focus)) : -1;
    if (at >= 0) { map.setView(pts[at], Math.max(map.getZoom(), 14)); this.markers[at].openPopup(); }
    this._onResize = () => map.invalidateSize();
    addEventListener('resize', this._onResize);
  }

  popup(s, i) {
    const n = all(s).length;
    const open = (e, id) => { e.preventDefault(); this.app.navigate(`/photo/${id}`); };
    const thumbs = (list) => h('div', { class: 'mv-thumbs' }, list.slice(0, THUMBS).map(p =>
      h('a', { href: u(`/photo/${p.id}`), onclick: (e) => open(e, p.id) },
        h('img', { src: imgUrl(p.sha, 'thumb'), alt: '', loading: 'lazy', style: { aspectRatio: `${p.w} / ${p.h}` } }))),
      list.length > THUMBS ? h('span', { class: 'small muted', text: `+ ${list.length - THUMBS}` }) : null);
    const onTheWay = (list, label) => list?.length ? [h('div', { class: 'small muted mv-way', text: label }), thumbs(list)] : [];
    return h('div', { class: 'mv-pop' },
      h('b', { text: `${i + 1}. ${s.place || t('unknownPlace')}` }),
      s.likely ? h('span', { class: 'small muted', title: t('likelyHint'), text: ` (${t('likely')})` }) : null,
      h('div', { class: 'small muted', text: [when(s), `${n} ${t(n === 1 ? 'photo' : 'photos')}`].filter(Boolean).join(' · ') }),
      ...onTheWay(s.before, t('beforeOnTheWay')),
      s.before?.length || s.after?.length ? h('div', { class: 'small muted mv-way', text: t('atThisPlace') }) : null,
      thumbs(s.photos),
      ...onTheWay(s.after, t('afterOnTheWay')));
  }

  unmount() {
    if (this._onResize) removeEventListener('resize', this._onResize);
    this.map?.remove();
    this.map = null;
  }
}
