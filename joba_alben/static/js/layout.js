// Album page layout: photos keep their aspect ratio and are arranged in rows
// that fill a page box as well as possible (spec-ui §2).
//
// For up to MAX_ENUM photos every split into consecutive rows is tried and the
// one covering the largest area wins; larger pages fall back to greedy
// justified rows (the page then scrolls).

const MAX_ENUM = 9;

function rowsFor(ratios, splits) {
  const rows = []; let start = 0;
  for (const end of [...splits, ratios.length]) { rows.push([start, end]); start = end; }
  return rows;
}

function evaluate(ratios, rows, W, H, gap, capH) {
  const fixed = rows.length * capH + gap * (rows.length - 1);
  const availH = H - fixed;
  if (availH <= 20) return null;
  const heights = rows.map(([a, b]) => {
    let sum = 0; for (let i = a; i < b; i++) sum += ratios[i];
    return (W - gap * (b - a - 1)) / sum;
  });
  const total = heights.reduce((x, y) => x + y, 0);
  const s = Math.min(1, availH / total);
  let area = 0;
  rows.forEach(([a, b], r) => { for (let i = a; i < b; i++) area += (heights[r] * s) ** 2 * ratios[i]; });
  // mild penalty for very unequal row heights (looks restless)
  const hmax = Math.max(...heights), hmin = Math.min(...heights);
  area *= 1 - 0.15 * (1 - hmin / hmax);
  return { area, heights: heights.map(x => x * s), s };
}

// returns {boxes:[{x,y,w,h}], height} – boxes are for the image; caption sits below each
export function layoutPage(ratios, W, H, { gap = 12, capH = 22 } = {}) {
  const n = ratios.length;
  if (!n || W < 10 || H < 10) return { boxes: [], height: 0 };
  let best = null, bestRows = null;
  if (n <= MAX_ENUM) {
    for (let mask = 0; mask < (1 << (n - 1)); mask++) {
      const splits = [];
      for (let i = 0; i < n - 1; i++) if (mask & (1 << i)) splits.push(i + 1);
      const rows = rowsFor(ratios, splits);
      const ev = evaluate(ratios, rows, W, H, gap, capH);
      if (ev && (!best || ev.area > best.area * 1.0001 || (Math.abs(ev.area - best.area) < 1e-6 && rows.length < bestRows.length))) {
        best = ev; bestRows = rows;
      }
    }
  }
  if (!best) { // greedy justified rows with a target height; page may overflow and scroll
    const target = Math.max(120, Math.min(260, H / 3));
    bestRows = []; const heights = []; let start = 0, sum = 0;
    for (let i = 0; i < n; i++) {
      sum += ratios[i];
      const rowH = (W - gap * (i - start)) / sum;
      if (rowH <= target || i === n - 1) {
        bestRows.push([start, i + 1]);
        heights.push(i === n - 1 && rowH > target ? target : rowH);
        start = i + 1; sum = 0;
      }
    }
    best = { heights };
  }
  const boxes = new Array(n);
  let y = 0;
  const contentH = best.heights.reduce((a, b) => a + b, 0) + bestRows.length * capH + gap * (bestRows.length - 1);
  y = Math.max(0, (H - contentH) / 2);
  bestRows.forEach(([a, b], r) => {
    const rh = best.heights[r];
    let rowW = gap * (b - a - 1);
    for (let i = a; i < b; i++) rowW += rh * ratios[i];
    let x = Math.max(0, (W - rowW) / 2);
    for (let i = a; i < b; i++) {
      const w = rh * ratios[i];
      boxes[i] = { x, y, w, h: rh };
      x += w + gap;
    }
    y += rh + capH + gap;
  });
  return { boxes, height: Math.max(H, y - gap) };
}
