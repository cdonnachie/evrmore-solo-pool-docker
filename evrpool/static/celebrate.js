'use strict';
// A block found since this browser last looked: a burst of confetti and a banner, once per block.
// Which block was seen last is kept in this browser only, so a first visit never celebrates
// history, and a block found while the page was closed is celebrated on the next visit.
// Shared by the Avian, Radiant and Evrmore pool pages; only the colours and wording differ.
(function () {
  const reduced = () => window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function confetti(colors) {
    if (reduced()) return;
    const canvas = document.createElement('canvas');
    canvas.className = 'confetti';
    canvas.setAttribute('aria-hidden', 'true');
    document.body.append(canvas);
    const ctx = canvas.getContext('2d');
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = window.innerWidth, h = window.innerHeight;
    canvas.width = w * dpr;
    canvas.height = h * dpr;
    ctx.scale(dpr, dpr);
    // Two bursts from the lower corners, angled in, as a confetti cannon would
    const pieces = [];
    for (let i = 0; i < 160; i++) {
      const left = i % 2 === 0;
      const angle = (left ? -60 : -120) * (Math.PI / 180) + (Math.random() - 0.5) * 0.7;
      const speed = h * (0.022 + Math.random() * 0.018);
      pieces.push({
        x: left ? w * 0.05 : w * 0.95, y: h * 0.95,
        vx: Math.cos(angle) * speed, vy: Math.sin(angle) * speed,
        size: 6 + Math.random() * 6, spin: (Math.random() - 0.5) * 0.4, turn: Math.random() * Math.PI,
        color: colors[i % colors.length], wobble: Math.random() * 10,
      });
    }
    const start = performance.now();
    const LIFE = 4200;
    function frame(now) {
      const t = now - start;
      ctx.clearRect(0, 0, w, h);
      for (const p of pieces) {
        p.vy += h * 0.0006; // gravity
        p.vx *= 0.99;
        p.vy *= 0.99;
        p.x += p.vx + Math.sin((t / 300) + p.wobble) * 0.6;
        p.y += p.vy;
        p.turn += p.spin;
        ctx.save();
        ctx.globalAlpha = Math.max(0, 1 - Math.max(0, t - LIFE + 1200) / 1200);
        ctx.translate(p.x, p.y);
        ctx.rotate(p.turn);
        ctx.fillStyle = p.color;
        ctx.fillRect(-p.size / 2, -p.size / 4, p.size, p.size / 2 * Math.abs(Math.cos(p.turn * 2)) + 1);
        ctx.restore();
      }
      if (t < LIFE) requestAnimationFrame(frame);
      else canvas.remove();
    }
    requestAnimationFrame(frame);
  }

  function banner(text) {
    document.querySelector('.block-banner')?.remove();
    const div = document.createElement('div');
    div.className = 'block-banner';
    div.setAttribute('role', 'status');
    const strong = document.createElement('strong');
    strong.textContent = text;
    const close = document.createElement('button');
    close.type = 'button';
    close.textContent = '×';
    close.setAttribute('aria-label', 'Dismiss');
    close.addEventListener('click', () => div.remove());
    div.append(strong, close);
    document.body.append(div);
    setTimeout(() => div.remove(), 60000);
  }

  // key: where this browser remembers the newest block it has seen. describe(newBlocks) gives
  // the banner's text. check() takes the blocks on the chain, newest first, each with a hash.
  window.blockParty = function ({ key, colors, describe }) {
    const fresh = new Set();
    let seen;
    let started = false;
    const read = () => { try { return localStorage.getItem(key); } catch { return null; } };
    const write = (hash) => { try { localStorage.setItem(key, hash); } catch { /* no storage: this visit only */ } };
    return {
      isNew: (hash) => fresh.has(hash),
      check(blocks) {
        const newest = blocks.length ? blocks[0].hash : '';
        if (!started) {
          started = true;
          seen = read();
          // Never been here: what is there now is history, not news
          if (seen === null) { seen = newest; write(seen); return; }
        }
        if (newest === seen || !newest) return;
        const found = [];
        for (const b of blocks) { if (b.hash === seen) break; found.push(b); }
        seen = newest;
        write(seen);
        found.forEach((b) => fresh.add(b.hash));
        banner(describe(found));
        confetti(colors);
      },
    };
  };
})();
