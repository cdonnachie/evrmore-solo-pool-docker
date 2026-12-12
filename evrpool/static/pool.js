'use strict';
// Pool page: reads /api/state every 5 seconds; the Settings tab reads and saves /api/settings.
(function () {
  const $ = (id) => document.getElementById(id);
  const NETWORK_NAMES = { main: '', test: 'Testnet', regtest: 'Regtest' };
  const COIN = 1e8;

  const fmtInt = (n) => (n == null ? '–' : Number(n).toLocaleString('en-US'));
  function fmtUnits(n, units, step) {
    if (n == null || !isFinite(n)) return '–';
    let i = 0;
    while (Math.abs(n) >= step && i < units.length - 1) { n /= step; i++; }
    return `${n.toFixed(i === 0 ? 0 : n < 10 ? 2 : n < 100 ? 1 : 0)} ${units[i]}`;
  }
  const fmtHash = (n) => fmtUnits(n, ['H/s', 'kH/s', 'MH/s', 'GH/s', 'TH/s', 'PH/s', 'EH/s'], 1000);
  function fmtDiff(n) {
    if (n == null) return '–';
    if (n >= 1e6) return fmtUnits(n, ['', 'k', 'M', 'G', 'T', 'P'], 1000).trim();
    if (n >= 100) return fmtInt(Math.round(n));
    if (n < 0.001) return Number(n).toExponential(2);
    return String(Number(n.toPrecision(4)));
  }
  const fmtEvr = (sats) => (sats == null ? '–' : `${(sats / COIN).toLocaleString('en-US', { maximumFractionDigits: 2 })} EVR`);
  function fmtSpan(s) {
    if (s == null || !isFinite(s)) return '–';
    const units = [[365 * 86400, 'year'], [30 * 86400, 'month'], [7 * 86400, 'week'], [86400, 'day'], [3600, 'hour'], [60, 'minute']];
    for (const [n, name] of units) {
      const v = s / n;
      if (v >= 1) { const r = v < 10 ? Math.round(v * 10) / 10 : Math.round(v); return `${r} ${name}${r === 1 ? '' : 's'}`; }
    }
    return 'under a minute';
  }
  function fmtAgo(unix) {
    if (!unix) return '–';
    const s = Math.max(0, Math.round(Date.now() / 1000 - unix));
    if (s < 60) return `${s} s ago`;
    if (s < 3600) return `${Math.floor(s / 60)} min ago`;
    if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
    return `${Math.floor(s / 86400)} d ago`;
  }
  function cell(text, cls, title) {
    const td = document.createElement('td');
    td.textContent = text;
    if (cls) td.className = cls;
    if (title) td.title = title;
    return td;
  }
  const EXPLORER_BLOCK = 'https://evr.explorerhub.net/block/?blockhash=';
  function linkCell(text, cls, href) {
    const td = cell('', cls, text);
    const a = document.createElement('a');
    a.href = href;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    a.textContent = text;
    td.append(a);
    return td;
  }
  // For pool-charts.js
  window.poolFmt = { fmtInt, fmtHash, fmtDiff };

  function setPill(kind, text) { $('pill').className = `pill pill-${kind}`; $('pill').textContent = text; }

  async function getJson(path) {
    const res = await fetch(path, { cache: 'no-store' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  const shortWorker = (w) => (w.includes('.') ? w.slice(w.indexOf('.') + 1) : w);
  // Confetti and a banner for a block this browser has not seen yet (celebrate.js)
  const party = window.blockParty && window.blockParty({
    key: 'evrmore-solo-pool-seen-block',
    colors: ['#06c6ff', '#6addff', '#3ef2a1', '#e8eff7', '#d28e05'],
    describe: (found) => (found.length === 1
      ? `Block ${fmtInt(found[0].height)} found by ${shortWorker(found[0].worker)} · ${fmtEvr(found[0].value)}`
      : `${found.length} new blocks found, the latest at height ${fmtInt(found[0].height)}`),
  });

  const STATUS = {
    pending: ['Confirming', 'sync'], mature: ['Mature', 'ok'], orphaned: ['Orphaned', 'bad'],
    stale: ['Stale', 'wait'], rejected: ['Rejected', 'bad'],
  };

  function render(s) {
    const net = NETWORK_NAMES[s.network] ?? s.network;
    $('network').hidden = !net;
    $('network').textContent = net;
    $('url').textContent = `stratum+tcp://${location.hostname}:${s.stratumPort}`;
    const online = s.workers.filter((w) => w.online);
    $('problem').hidden = !s.error;
    $('problem').textContent = s.error || '';
    if (s.error) setPill('wait', 'Waiting for the node');
    else if (!online.length) setPill('wait', 'No miners');
    else setPill('ok', 'Mining');

    $('hashrate').textContent = fmtHash(s.hashrate);
    $('workers').textContent = fmtInt(online.length);
    const total = s.accepted + s.rejected;
    $('shares').textContent = total ? `${fmtInt(s.accepted)} shares · ${((s.rejected / total) * 100).toFixed(1)}% rejected` : 'no shares yet';
    const ttf = s.hashrate > 0 && s.networkHashrate ? (s.networkHashrate / s.hashrate) * s.spacing : null;
    $('ttf').textContent = ttf ? fmtSpan(ttf) : '–';
    $('ttf-note').textContent = ttf ? 'on average, at this hashrate' : 'once a miner is connected';
    const onChain = s.blocks.filter((b) => b.status === 'pending' || b.status === 'mature');
    $('found').textContent = fmtInt(s.blocksFound ?? onChain.length);
    $('found-note').textContent = onChain.length ? `last ${fmtAgo(onChain[0].time)}` : 'none yet';

    $('height').textContent = fmtInt(s.height);
    $('difficulty').textContent = fmtDiff(s.difficulty);
    $('net-hashrate').textContent = fmtHash(s.networkHashrate);
    $('reward').textContent = fmtEvr(s.reward);
    const best = s.bestSinceBlock;
    $('best-since').textContent = best ? fmtDiff(best.difficulty) : '–';
    $('best-pct').textContent = best && s.difficulty ? `${((best.difficulty / s.difficulty) * 100).toPrecision(3)}%` : '–';
    $('best-ever').textContent = s.bestEver ? fmtDiff(s.bestEver.difficulty) : '–';
    $('best-by').textContent = best ? best.worker : '–';

    const rows = s.workers.map((w) => {
      const tr = document.createElement('tr');
      if (!w.online) tr.className = 'offline';
      const name = w.name.includes('.') ? w.name.slice(w.name.indexOf('.') + 1) : '(no name)';
      const who = document.createElement('td');
      const strong = document.createElement('strong');
      strong.textContent = name;
      const addr = document.createElement('span');
      addr.className = 'addr mono small muted';
      addr.textContent = w.address;
      who.append(strong, addr);
      tr.append(
        who,
        cell(w.online ? (w.software || 'Unknown') : `Offline ${fmtAgo(w.disconnectedAt)}`, 'small'),
        cell(fmtHash(w.hashrate), 'num'),
        cell(fmtDiff(w.difficulty), 'num mono'),
        cell(fmtInt(w.accepted), 'num'),
        cell(fmtInt(w.rejected), 'num'),
        cell(fmtDiff(w.best), 'num mono'),
        cell(fmtAgo(w.lastShare), 'num'),
      );
      return tr;
    });
    if (rows.length) $('worker-rows').replaceChildren(...rows);

    // Only blocks on the chain are news; a stale or rejected one is not worth a party
    if (party) party.check(s.blocks.filter((b) => b.status === 'pending' || b.status === 'mature'));
    const brows = s.blocks.map((b) => {
      const tr = document.createElement('tr');
      const [label, kind] = STATUS[b.status] || [b.status, 'wait'];
      const st = document.createElement('td');
      const tag = document.createElement('span');
      tag.className = `status status-${kind}`;
      tag.textContent = b.status === 'pending' ? `${label} ${b.confirmations}/100` : label;
      if (b.reason) tag.title = b.reason;
      st.append(tag);
      if (party && party.isNew(b.hash)) {
        const badge = document.createElement('span');
        badge.className = 'new-badge';
        badge.textContent = 'New';
        st.append(badge);
      }
      // The explorer only knows blocks still on the chain
      const onChain = b.status === 'pending' || b.status === 'mature';
      tr.append(
        cell(fmtInt(b.height), 'mono'),
        st,
        cell(shortWorker(b.worker), 'small', b.address),
        cell(fmtEvr(b.value), 'num'),
        onChain ? linkCell(b.hash, 'mono small hash', EXPLORER_BLOCK + b.hash) : cell(b.hash, 'mono small hash', b.hash),
        cell(fmtAgo(b.time), 'num'),
      );
      return tr;
    });
    if (brows.length) $('block-rows').replaceChildren(...brows);
  }

  async function poll() {
    try {
      render(await getJson('api/state'));
      $('updated').textContent = `Updated ${new Date().toLocaleTimeString()}`;
    } catch {
      setPill('bad', 'Offline');
      $('updated').textContent = 'The page cannot reach the pool.';
    }
  }

  // navigator.clipboard needs HTTPS or localhost; an Umbrel page is plain http://umbrel.local,
  // so fall back to copying from a selected, off-screen text field
  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      try { await navigator.clipboard.writeText(text); return true; } catch {}
    }
    const field = document.createElement('textarea');
    field.value = text;
    field.setAttribute('readonly', '');
    field.style.cssText = 'position:fixed;top:0;left:-9999px;opacity:0';
    document.body.appendChild(field);
    field.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch {}
    field.remove();
    return ok;
  }

  document.querySelectorAll('.copy').forEach((btn) => btn.addEventListener('click', async () => {
    btn.textContent = (await copyText($(btn.dataset.copy).textContent)) ? 'Copied' : 'Copy failed';
    setTimeout(() => { btn.textContent = 'Copy'; }, 1500);
  }));

  document.querySelectorAll('.tabs button').forEach((btn) => btn.addEventListener('click', () => {
    document.querySelectorAll('.tabs button').forEach((b) => {
      b.setAttribute('aria-selected', String(b === btn));
      $(`tab-${b.dataset.tab}`).hidden = b !== btn;
    });
    if (btn.dataset.tab === 'settings') loadSettings();
  }));

  // Settings
  let saved = null;
  const tag = (name) => (name.trim() ? `/evrmore-solo/${name.trim()}/` : '/evrmore-solo/');
  function changed() {
    $('tag-preview').textContent = tag($('s-name').value);
    $('settings-save').disabled = !saved || ($('s-name').value.trim() === saved.name && Number($('s-start').value) === saved.startDifficulty);
  }
  async function loadSettings() {
    try {
      saved = (await getJson('api/settings')).values;
    } catch { $('settings-msg').textContent = 'The settings cannot be read right now.'; return; }
    $('s-name').value = saved.name;
    $('s-start').value = String(saved.startDifficulty);
    changed();
  }
  $('settings-form').addEventListener('input', () => { $('settings-msg').textContent = ''; changed(); });
  $('settings-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const values = { name: $('s-name').value.trim(), startDifficulty: Number($('s-start').value) };
    const msg = $('settings-msg');
    $('settings-save').disabled = true;
    let r;
    try {
      const res = await fetch('api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(values) });
      r = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
    } catch { r = { error: 'The page cannot reach the pool.' }; }
    msg.className = r.error ? 'small bad' : 'small ok';
    msg.textContent = r.error || 'Saved.';
    if (!r.error) saved = values;
    changed();
  });

  poll();
  setInterval(poll, 5000);
})();
