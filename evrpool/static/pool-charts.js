'use strict';
// Charts tab: plain SVG from /api/history, in the style of the Core dashboards' charts.
// Formatting comes from pool.js (window.poolFmt).
(function () {
  const NS = 'http://www.w3.org/2000/svg';
  const SURFACE = '#122032';
  // Validated in this order on the card colour, including for colour-blind readers
  const WORKER_COLORS = ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b'];
  const OTHER = '#8ba2bb';
  const ACCEPTED = '#338ced';
  const REJECTED = '#eb6263';
  const NETWORK = '#e8eff7';
  const HEIGHT = 190;
  const PAD = { top: 14, right: 10, bottom: 26, left: 70 };
  const RANGE_KEY = 'evrmore-pool-charts-range';

  const $ = (id) => document.getElementById(id);
  const panel = $('tab-charts');
  if (!panel) return;
  const F = window.poolFmt;
  let range = '24h';
  try { range = localStorage.getItem(RANGE_KEY) || range; } catch { /* no storage */ }
  let data = null;
  let timer = null;

  function svgEl(tag, attrs = {}, parent) {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (parent) parent.append(e);
    return e;
  }

  function niceTicks(max) {
    if (!(max > 0)) max = 1;
    const raw = max / 4;
    const mag = 10 ** Math.floor(Math.log10(raw));
    const step = [1, 2, 2.5, 5, 10].find((s) => s * mag >= raw) * mag;
    const ticks = [];
    for (let v = 0; v <= max + step * 1e-9; v += step) ticks.push(v);
    if (ticks[ticks.length - 1] < max) ticks.push(ticks.length * step);
    return ticks;
  }

  const pad2 = (n) => String(n).padStart(2, '0');
  const clock = (t) => { const d = new Date(t * 1000); return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`; };
  const weekday = (t) => new Date(t * 1000).toLocaleDateString(undefined, { weekday: 'short' });
  const bucketLabel = (t) => `${data.range === '24h' ? '' : `${weekday(t)} `}${clock(t)}–${clock(t + data.bucket)}`;

  // Axes, gridlines and time ticks. `scale` maps a value to 0..1 up the plot; `ticks` are values.
  function frame(fig, ticks, scale, fmtTick, label) {
    fig.replaceChildren();
    const w = Math.max(240, Math.round(fig.clientWidth));
    const n = data.buckets.length;
    const plot = { x: PAD.left, y: PAD.top, w: w - PAD.left - PAD.right, h: HEIGHT - PAD.top - PAD.bottom };
    const sx = (i) => plot.x + (i + 0.5) * (plot.w / n);
    const sy = (v) => plot.y + plot.h - scale(v) * plot.h;
    const svg = svgEl('svg', { width: w, height: HEIGHT, viewBox: `0 0 ${w} ${HEIGHT}`, role: 'img', 'aria-label': label, tabindex: 0 }, fig);
    for (const v of ticks) {
      svgEl('line', { class: 'grid', x1: plot.x, x2: plot.x + plot.w, y1: sy(v), y2: sy(v) }, svg);
      svgEl('text', { class: 'tick', x: plot.x - 8, y: sy(v) + 4, 'text-anchor': 'end' }, svg).textContent = fmtTick(v);
    }
    const start = data.buckets[0].t;
    const end = start + n * data.bucket;
    const d = new Date(start * 1000);
    d.setMinutes(0, 0, 0);
    if (data.range === '24h') d.setHours(Math.ceil((d.getHours() + (d.getTime() < start * 1000 ? 1 : 0)) / 6) * 6);
    else { d.setHours(0); d.setDate(d.getDate() + 1); }
    for (; d.getTime() / 1000 < end; data.range === '24h' ? d.setHours(d.getHours() + 6) : d.setDate(d.getDate() + 1)) {
      const t = d.getTime() / 1000;
      if (t < start) continue;
      const x = plot.x + ((t - start) / (end - start)) * plot.w;
      svgEl('line', { class: 'axis', x1: x, x2: x, y1: plot.y + plot.h, y2: plot.y + plot.h + 4 }, svg);
      svgEl('text', { class: 'tick', x, y: HEIGHT - 6, 'text-anchor': 'middle' }, svg).textContent = data.range === '24h' ? clock(t) : weekday(t);
    }
    svgEl('line', { class: 'axis', x1: plot.x, x2: plot.x + plot.w, y1: plot.y + plot.h, y2: plot.y + plot.h }, svg);
    return { svg, plot, sx, sy, n, w };
  }

  function hover(fig, f, rows, onIndex) {
    const tip = document.createElement('div');
    tip.className = 'chart-tip';
    tip.hidden = true;
    fig.append(tip);
    const cross = svgEl('line', { class: 'cross', y1: f.plot.y, y2: f.plot.y + f.plot.h, visibility: 'hidden' }, f.svg);
    let at = null;
    function show(i) {
      at = i;
      const x = f.sx(i);
      cross.setAttribute('x1', x);
      cross.setAttribute('x2', x);
      cross.setAttribute('visibility', 'visible');
      onIndex(i);
      const head = document.createElement('p');
      head.className = 'tip-head';
      head.textContent = bucketLabel(data.buckets[i].t);
      tip.replaceChildren(head, ...rows(i).map(([color, value, name]) => {
        const p = document.createElement('p');
        const key = document.createElement('span');
        key.className = 'tip-key';
        key.style.background = color;
        const strong = document.createElement('strong');
        strong.textContent = value;
        p.append(key, strong, ` ${name}`);
        return p;
      }));
      tip.hidden = false;
      const left = x + 12 + tip.offsetWidth > f.w ? x - 12 - tip.offsetWidth : x + 12;
      tip.style.left = `${Math.max(0, left)}px`;
      tip.style.top = `${f.plot.y}px`;
    }
    function hide() { at = null; cross.setAttribute('visibility', 'hidden'); tip.hidden = true; onIndex(null); }
    const index = (e) => {
      const r = f.svg.getBoundingClientRect();
      return Math.max(0, Math.min(f.n - 1, Math.floor((e.clientX - r.left - f.plot.x) / (f.plot.w / f.n))));
    };
    f.svg.addEventListener('pointermove', (e) => show(index(e)));
    f.svg.addEventListener('pointerleave', hide);
    f.svg.addEventListener('focus', () => show(at ?? f.n - 1));
    f.svg.addEventListener('blur', hide);
    f.svg.addEventListener('keydown', (e) => {
      const step = { ArrowLeft: -1, ArrowRight: 1, Home: -f.n, End: f.n }[e.key];
      if (step == null) return;
      e.preventDefault();
      show(Math.max(0, Math.min(f.n - 1, (at ?? f.n - 1) + step)));
    });
  }

  // Columns stacked from the baseline, 2px apart, rounded only at the top
  function columnChart(fig, series, fmt, label) {
    const totals = data.buckets.map((_, i) => series.reduce((s, x) => s + x.values[i], 0));
    const ticks = niceTicks(Math.max(...totals));
    const top = ticks[ticks.length - 1];
    const f = frame(fig, ticks, (v) => v / top, fmt, label);
    const slot = f.plot.w / f.n;
    const bw = Math.max(1, Math.min(24, slot - 2));
    const cols = [];
    for (let i = 0; i < f.n; i++) {
      const g = svgEl('g', { class: 'col' }, f.svg);
      cols.push(g);
      let y = f.plot.y + f.plot.h;
      const parts = series.filter((s) => s.values[i] > 0);
      parts.forEach((s, k) => {
        const h = f.plot.y + f.plot.h - f.sy(s.values[i]) - (k ? 2 : 0);
        if (h <= 0) return;
        const x = f.sx(i) - bw / 2;
        const top2 = y - (k ? 2 : 0) - h;
        const r = k === parts.length - 1 ? Math.min(4, bw / 2, h) : 0;
        svgEl('path', { d: `M${x},${top2 + h} V${top2 + r} Q${x},${top2} ${x + r},${top2} H${x + bw - r} Q${x + bw},${top2} ${x + bw},${top2 + r} V${top2 + h} Z`, fill: s.color }, g);
        y = top2;
      });
    }
    hover(fig, f, (i) => {
      const rows = series.filter((s) => s.values[i] > 0 || series.length <= 2).map((s) => [s.color, fmt(s.values[i]), s.name]);
      return series.length > 1 ? [...rows, ['transparent', fmt(totals[i]), 'in all']] : rows;
    }, (i) => cols.forEach((g, k) => g.classList.toggle('dim', i != null && k !== i)));
  }

  // Best share in each bucket as a dot, under the network difficulty, on a log scale
  function bestChart(fig) {
    const best = data.buckets.map((b) => b.best);
    const net = data.buckets.map((b) => b.net);
    const values = [...best, ...net].filter((v) => v > 0);
    if (!values.length) { fig.replaceChildren(); return; }
    const lo = Math.floor(Math.log10(Math.min(...values)));
    const hi = Math.ceil(Math.log10(Math.max(...values)));
    const span = Math.max(1, hi - lo);
    const ticks = [];
    for (let e = lo; e <= lo + span; e++) ticks.push(10 ** e);
    const f = frame(fig, ticks, (v) => (Math.log10(v) - lo) / span, F.fmtDiff, 'Best share against the network difficulty');
    // A step across each bucket's width, so even one bucket of data shows the line
    const half = f.plot.w / f.n / 2;
    let path = '';
    net.forEach((v, i) => {
      if (!v) return;
      const y = f.sy(v).toFixed(1);
      path += `${i && net[i - 1] ? 'L' : 'M'}${(f.sx(i) - half).toFixed(1)},${y} L${(f.sx(i) + half).toFixed(1)},${y} `;
    });
    if (path) svgEl('path', { d: path, fill: 'none', stroke: NETWORK, 'stroke-width': 2, 'stroke-dasharray': '6 4', opacity: 0.7 }, f.svg);
    const dots = best.map((v, i) => (v ? svgEl('circle', { cx: f.sx(i), cy: f.sy(v), r: 4, fill: '#00a888', stroke: SURFACE, 'stroke-width': 2 }, f.svg) : null));
    hover(fig, f, (i) => [
      ['#00a888', best[i] ? F.fmtDiff(best[i]) : 'no shares', 'best share'],
      [NETWORK, net[i] ? F.fmtDiff(net[i]) : '–', 'network difficulty'],
      ...(best[i] && net[i] ? [['transparent', `${((best[i] / net[i]) * 100).toPrecision(3)}%`, 'of a block']] : []),
    ], (i) => dots.forEach((d, k) => d && d.setAttribute('r', i === k ? 6 : 4)));
  }

  function legend(el, items) {
    el.replaceChildren(...items.map(([color, name]) => {
      const s = document.createElement('span');
      const sw = document.createElement('span');
      sw.className = 'swatch';
      sw.style.background = color;
      s.append(sw, name);
      return s;
    }));
  }

  const workerName = (w) => (w.includes('.') ? w.slice(w.indexOf('.') + 1) : `${w.slice(0, 6)}…${w.slice(-4)}`);

  function render() {
    if (!data || panel.hidden) return;
    panel.querySelectorAll('.chart').forEach((c) => c.replaceChildren());
    const b = data.buckets;
    const series = data.workers.map((w, i) => ({ name: workerName(w), color: WORKER_COLORS[i], values: b.map((x) => x.hashrate[w] || 0) }));
    if (b.some((x) => x.other > 0)) series.push({ name: 'Other', color: OTHER, values: b.map((x) => x.other) });
    legend($('legend-hash'), series.map((s) => [s.color, s.name]));
    columnChart($('chart-hash'), series, F.fmtHash, 'Hashrate by worker');
    legend($('legend-shares'), [[ACCEPTED, 'Accepted'], [REJECTED, 'Rejected']]);
    columnChart($('chart-shares'), [
      { name: 'accepted', color: ACCEPTED, values: b.map((x) => x.accepted) },
      { name: 'rejected', color: REJECTED, values: b.map((x) => x.rejected) },
    ], F.fmtInt, 'Shares accepted and rejected');
    legend($('legend-best'), [['#00a888', 'Best share'], [NETWORK, 'Network difficulty (a block)']]);
    bestChart($('chart-best'));
    const per = data.range === '24h' ? 'per 15 minutes' : 'per 2 hours';
    $('period-hash').textContent = per;
    $('period-shares').textContent = per;
    $('period-best').textContent = per;
    const acc = b.reduce((s, x) => s + x.accepted, 0);
    const rej = b.reduce((s, x) => s + x.rejected, 0);
    $('charts-summary').textContent = acc + rej
      ? `${F.fmtInt(acc)} shares accepted, ${F.fmtInt(rej)} rejected (${((rej / (acc + rej)) * 100).toFixed(2)}%)`
      : 'No shares in this period yet.';
    renderTable(series);
  }

  function renderTable(series) {
    $('chart-head').replaceChildren(...['Time', ...series.map((s) => s.name), 'Accepted', 'Rejected', 'Best share', 'Network difficulty'].map((t, i) => {
      const th = document.createElement('th');
      th.textContent = t;
      if (i) th.className = 'num';
      return th;
    }));
    $('chart-rows').replaceChildren(...data.buckets.slice().reverse().map((x, ri) => {
      const i = data.buckets.length - 1 - ri;
      const tr = document.createElement('tr');
      [bucketLabel(x.t), ...series.map((s) => F.fmtHash(s.values[i])), F.fmtInt(x.accepted), F.fmtInt(x.rejected),
        x.best ? F.fmtDiff(x.best) : '–', x.net ? F.fmtDiff(x.net) : '–'].forEach((text, k) => {
        const td = document.createElement('td');
        td.textContent = text;
        if (k) td.className = 'num';
        tr.append(td);
      });
      return tr;
    }));
  }

  async function load() {
    clearTimeout(timer);
    if (panel.hidden) return;
    try {
      const res = await fetch(`api/history?range=${range}`, { cache: 'no-store' });
      data = await res.json();
      render();
    } catch {
      $('charts-summary').textContent = 'The charts cannot be loaded right now.';
    }
    timer = setTimeout(load, 60000);
  }

  for (const btn of panel.querySelectorAll('[data-range]')) {
    btn.setAttribute('aria-pressed', String(btn.dataset.range === range));
    btn.addEventListener('click', () => {
      range = btn.dataset.range;
      try { localStorage.setItem(RANGE_KEY, range); } catch { /* no storage */ }
      panel.querySelectorAll('[data-range]').forEach((b) => b.setAttribute('aria-pressed', String(b === btn)));
      load();
    });
  }
  $('charts-table-toggle').addEventListener('click', (e) => {
    const t = $('charts-table');
    t.hidden = !t.hidden;
    e.currentTarget.textContent = t.hidden ? 'Show as table' : 'Hide table';
  });
  document.querySelector('.tabs [data-tab="charts"]').addEventListener('click', load);
  let pending = false;
  window.addEventListener('resize', () => {
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => { pending = false; render(); });
  });
})();
