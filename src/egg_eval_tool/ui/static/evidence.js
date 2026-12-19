/* Evidence view engine.
   Data : one columnar bundle (TypedArray views, uint16 quantised), stats computed at build time.
   DOM  : virtual list with fixed card heights, card node reuse, cached element refs, measure once.
   Draw : canvas; frame-budget scheduler (8 ms, centre first); fast scroll = cached image copy only;
          idle warm-up widening overscan step by step; byte-budget LRU image cache keyed by all state.
   Stats: window.EV_STATS counters + performance marks. */
"use strict";

const EV = (() => {
  const NULL16 = 65535, GAP = 16, H_F = 434, H_S = 900, BUDGET_MS = 8, FAST_PX_MS = 2, SETTLE_MS = 100, WARM_MS = 250;
  const S = (window.EV_STATS = { draws: 0, hits: 0, miss: 0, created: 0, reused: 0, fastFrames: 0 });

  /* ---------- LRU (count + bytes) ---------- */
  class Lru {
    constructor(maxN, maxB) { this.m = new Map(); this.maxN = maxN; this.maxB = maxB; this.bytes = 0; }
    get(k) { const e = this.m.get(k); if (e === undefined) return; this.m.delete(k); this.m.set(k, e); return e.v; }
    set(k, v, b = 0) {
      const old = this.m.get(k); if (old) { this.bytes -= old.b; this.m.delete(k); }
      this.m.set(k, { v, b }); this.bytes += b;
      while ((this.m.size > this.maxN || this.bytes > this.maxB) && this.m.size > 1) {
        const [fk, fe] = this.m.entries().next().value; this.m.delete(fk); this.bytes -= fe.b;
      }
    }
  }
  const IMG = new Lru(600, 96e6), SCN = new Lru(32, 1e9);

  /* ---------- data: columnar bundle ---------- */
  async function loadBundle() {
    performance.mark("ev-data-start");
    const r = await fetch("/api/evidence_bundle");
    const buf = await r.arrayBuffer();
    if (!buf.byteLength) return null;
    const hl = new DataView(buf).getUint32(0, true);
    const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, hl)));
    const base = 4 + hl, CT = { uint16: Uint16Array, uint32: Uint32Array, float32: Float32Array };
    const c = {};
    for (const [k, d] of Object.entries(head.cols)) c[k] = new CT[d[0]](buf, base + d[1], d[2]);
    performance.mark("ev-data-end");
    return { ...head, c, n: head.keys.length };
  }
  const deq = (q, r) => (q === NULL16 ? NaN : r[0] + (q / (NULL16 - 1)) * (r[1] - r[0]));

  /* ---------- theme (read CSS vars once, version on change) ---------- */
  let TH = null, themeVer = 0;
  function theme() {
    refreshTheme();
    const rgb = (h) => hex2rgb(h);
    TH = { ...C, font: `500 11px "Geist Mono", ui-monospace, monospace`, fontB: `600 12px "Pretendard Variable", sans-serif`,
      tealRGB: C.tealRamp.map(rgb), coralRGB: C.coralRamp.map(rgb) };
    themeVer++;
  }

  /* ---------- sprites (dots) ---------- */
  const SPR = new Map();
  function dot(color, r, dpr) {
    const k = color + r + "@" + dpr; let s = SPR.get(k);
    if (!s) {
      if (SPR.size > 256) SPR.clear();
      const d = Math.ceil((r + 2) * 2 * dpr); s = document.createElement("canvas"); s.width = s.height = d;
      const x = s.getContext("2d"); x.scale(dpr, dpr); x.beginPath(); x.arc(d / dpr / 2, d / dpr / 2, r, 0, 7);
      x.fillStyle = color; x.fill(); x.lineWidth = 2; x.strokeStyle = TH.panel; x.stroke(); SPR.set(k, s);
    }
    return s;
  }

  /* ---------- drawing helpers ---------- */
  const sc = (d0, d1, r0, r1) => { const k = (r1 - r0) / ((d1 - d0) || 1); return (v) => r0 + (v - d0) * k; };
  function axisY(ctx, W, L, R, y, lo, hi, n = 4) {
    ctx.strokeStyle = TH.grid; ctx.lineWidth = 1; ctx.fillStyle = TH.ink3; ctx.font = TH.font; ctx.textAlign = "right";
    ctx.beginPath();
    niceTicks(lo, hi, n).forEach((t) => { const yy = Math.round(y(t)) + 0.5; ctx.moveTo(L, yy); ctx.lineTo(W - R, yy); ctx.fillText(fmt(t, 2), L - 8, yy + 4); });
    ctx.stroke();
  }
  function axisX(ctx, x, lo, hi, yb, n = 6) {
    ctx.fillStyle = TH.ink3; ctx.font = TH.font; ctx.textAlign = "center";
    niceTicks(lo, hi, n).forEach((t) => ctx.fillText(fmt(t, 2), x(t), yb));
  }
  function grad(ctx, top, bottom, col) {
    const g = ctx.createLinearGradient(0, top, 0, bottom); g.addColorStop(0, col + "73"); g.addColorStop(1, col + "00"); return g;
  }

  function drawHist(ctx, W, H, M, i) {
    const c = M.c, a = c.d_off[i], b = c.d_off[i + 1], m = M.meta[i];
    if (b <= a) { ctx.fillStyle = TH.ink3; ctx.font = TH.fontB; ctx.fillText("분포 없음", 20, 30); return null; }
    const L = 44, R = 10, T = 14, B = 26, bins = [];
    let ymax = 0;
    for (let j = a; j < b; j++) {
      const w = (c.d_hi[j] - c.d_lo[j]) || 1e-9, g = deq(c.d_good[j], M.q.d_good) / w, x = deq(c.d_grade[j], M.q.d_grade) / w;
      bins.push({ lo: c.d_lo[j], hi: c.d_hi[j], g, x, ng: c.d_ng[j], nx: c.d_nx[j] }); ymax = Math.max(ymax, g || 0, x || 0);
    }
    if (typeof HISTVIEW === "undefined" || HISTVIEW === "self") {      // as the other distribution charts: each curve at its own height
      const mg = Math.max(1e-12, ...bins.map((bn) => bn.g || 0)), mx = Math.max(1e-12, ...bins.map((bn) => bn.x || 0));
      bins.forEach((bn) => { bn.g = (bn.g || 0) / mg; bn.x = (bn.x || 0) / mx; });
      ymax = 1;
    }
    const x0 = bins[0].lo, x1 = bins[bins.length - 1].hi;
    const x = sc(x0, x1, L, W - R), y = sc(0, ymax * 1.1 || 1, H - B, T);
    const k = m.k_sigma || 2, sd = m.sigma_good;
    ctx.fillStyle = TH.margin;
    const zone = (p, q) => { const l = Math.max(Math.min(p, q), x0), h = Math.min(Math.max(p, q), x1); if (h > l) ctx.fillRect(x(l), T, x(h) - x(l), H - B - T); };
    if (sd && m.lower != null) zone(m.lower, m.lower + k * sd);
    if (sd && m.upper != null) zone(m.upper - k * sd, m.upper);
    axisY(ctx, W, L, R, y, 0, ymax);
    axisX(ctx, x, x0, x1, H - 6);
    for (const [key, col] of [["g", TH.teal], ["x", TH.coral]]) {
      ctx.beginPath(); ctx.moveTo(x(bins[0].lo), y(0));
      bins.forEach((bn) => { ctx.lineTo(x(bn.lo), y(bn[key] || 0)); ctx.lineTo(x(bn.hi), y(bn[key] || 0)); });
      ctx.lineTo(x(x1), y(0)); ctx.closePath(); ctx.fillStyle = grad(ctx, T, H - B, col); ctx.fill();
      ctx.beginPath(); bins.forEach((bn, n) => { const yy = y(bn[key] || 0); n ? ctx.lineTo(x(bn.lo), yy) : ctx.moveTo(x(bn.lo), yy); ctx.lineTo(x(bn.hi), yy); });
      ctx.strokeStyle = col; ctx.lineWidth = 2; ctx.lineJoin = "round"; ctx.stroke();
    }
    ctx.setLineDash([4, 4]); ctx.strokeStyle = TH.amberHi; ctx.lineWidth = 1.5; ctx.fillStyle = TH.amberHi; ctx.font = TH.fontB; ctx.textAlign = "left";
    [["하한", m.lower], ["상한", m.upper]].forEach(([lab, v]) => {
      if (v == null || v < x0 || v > x1) return;
      ctx.beginPath(); ctx.moveTo(x(v), T); ctx.lineTo(x(v), H - B); ctx.stroke(); ctx.fillText(lab, x(v) + 6, T + 12);
    });
    ctx.setLineDash([]);
    return { type: "hist", bins: bins.map((bn) => ({ ...bn, px0: x(bn.lo), px1: x(bn.hi) })), grade: m.group_grade };
  }

  function drawTrend(ctx, W, H, M, i) {
    const c = M.c, a = c.t_off[i], b = c.t_off[i + 1];
    if (b <= a) { ctx.fillStyle = TH.ink3; ctx.font = TH.fontB; ctx.fillText("추이 없음", 20, 30); return null; }
    const L = 44, R = 10, T = 10, B = 24, P = [];
    for (let j = a; j < b; j++) {
      const e = deq(c.t_eff[j], M.q.t_eff), s = deq(c.t_se[j], M.q.t_se);
      P.push({ e, lo: Math.max(-1, e - 1.96 * s), hi: Math.min(1, e + 1.96 * s), n: c.t_n[j], lab: M.weeks[c.t_wk[j]] });
    }
    const lo = Math.min(0, ...P.map((p) => p.lo)), hi = Math.max(0, ...P.map((p) => p.hi));
    const x = sc(0, Math.max(P.length - 1, 1), L + 8, W - R - 8), y = sc(lo, hi, H - B, T);
    axisY(ctx, W, L, R, y, lo, hi);
    ctx.strokeStyle = TH.axis; ctx.beginPath(); ctx.moveTo(L, Math.round(y(0)) + 0.5); ctx.lineTo(W - R, Math.round(y(0)) + 0.5); ctx.stroke();
    ctx.lineCap = "round"; ctx.lineWidth = 3; ctx.globalAlpha = 0.4;
    for (const [pos, col] of [[true, TH.teal], [false, TH.coral]]) {
      ctx.beginPath(); P.forEach((p, n) => { if ((p.e >= 0) === pos) { ctx.moveTo(x(n), y(p.lo)); ctx.lineTo(x(n), y(p.hi)); } });
      ctx.strokeStyle = col; ctx.stroke();
    }
    ctx.globalAlpha = 0.5; ctx.lineWidth = 1.5; ctx.strokeStyle = TH.violet; ctx.beginPath();
    P.forEach((p, n) => (n ? ctx.lineTo(x(n), y(p.e)) : ctx.moveTo(x(n), y(p.e)))); ctx.stroke(); ctx.globalAlpha = 1;
    const dpr = ctx.getTransform().a;
    P.forEach((p, n) => { const s = dot(p.e < 0 ? TH.coral : TH.teal, 4.5, dpr), d = s.width / dpr; ctx.drawImage(s, x(n) - d / 2, y(p.e) - d / 2, d, d); });
    ctx.fillStyle = TH.ink3; ctx.font = TH.font;
    if (P.length > 1) {
      // period labels at even steps: as many as fit, the year only where it changes
      const n = P.length, room = Math.max(2, Math.floor((W - R - L - 16) / 62)), step = Math.max(1, Math.ceil((n - 1) / (room - 1)));
      const idx = []; for (let q = 0; q < n; q += step) idx.push(q);
      if (n - 1 - idx[idx.length - 1] >= step * 0.6) idx.push(n - 1); else idx[idx.length - 1] = n - 1;
      const year = (t) => String(t).split("-")[0], short = (t) => String(t).split("-").slice(1).join("-") || String(t);
      ctx.strokeStyle = TH.grid || TH.axis; ctx.lineWidth = 1; ctx.globalAlpha = 0.7;
      idx.forEach((q) => { const px = Math.round(x(q)) + 0.5; ctx.beginPath(); ctx.moveTo(px, T); ctx.lineTo(px, H - B + 4); ctx.stroke(); });
      ctx.globalAlpha = 1;
      idx.forEach((q, m) => {
        const full = m === 0 || year(P[q].lab) !== year(P[idx[m - 1]].lab);
        ctx.textAlign = m === 0 ? "left" : m === idx.length - 1 ? "right" : "center";
        ctx.fillText(full ? P[q].lab : short(P[q].lab), m === 0 ? x(q) - 6 : m === idx.length - 1 ? x(q) + 6 : x(q), H - 6);
      });
    }
    return { type: "trend", pts: P.map((p, n) => ({ ...p, px: x(n) })) };
  }

  const COPY_BTN = `<button class="evcopy" type="button" title="클립보드에 복사 (이미지 + 텍스트)" aria-label="클립보드에 복사"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="8" y="8" width="12" height="12" rx="2.5"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></svg><svg class="okic" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg></button>`;

  function drawCurves(ctx, W, H, r, targets) {
    const L = 46, R = 16, T = 16, B = 30, cols = [TH.teal, TH.coral, TH.violet, TH.amber];
    const tg = targets.filter((t) => r.curves.some((c) => c.grade_code === t.group_grade && c.metric === t.type));
    let ci = 0;
    const ser = tg.map((t) => ({ t, col: t.hold ? TH.ink3 : cols[ci++ % 4], pts: r.curves.filter((c) => c.grade_code === t.group_grade && c.metric === t.type).sort((p, q) => p.t1 - q.t1).map((c) => ({ t: c.t1, r: c.value / t.value, v: c.value })) }));
    if (!ser.length) return null;
    const ts = ser[0].pts.map((p) => p.t), ymax = Math.max(1.3, ...ser.flatMap((s) => s.pts.map((p) => p.r))) * 1.05;
    const x = sc(Math.min(...ts), Math.max(...ts), L, W - R), y = sc(0, ymax, H - B, T);
    ctx.fillStyle = TH.tealRamp[1];
    (r.region || []).forEach(([p, q]) => ctx.fillRect(x(p), T, Math.max(x(q) - x(p), 3), H - B - T));
    axisY(ctx, W, L, R, y, 0, ymax, 5); axisX(ctx, x, Math.min(...ts), Math.max(...ts), H - 8);
    ctx.setLineDash([5, 5]); ctx.strokeStyle = TH.amberHi; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.moveTo(L, y(1)); ctx.lineTo(W - R, y(1)); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = TH.amberHi; ctx.font = TH.fontB; ctx.textAlign = "right"; ctx.fillText("목표", W - R, y(1) - 8);
    ser.forEach((s) => { ctx.beginPath(); s.pts.forEach((p, n) => (n ? ctx.lineTo(x(p.t), y(p.r)) : ctx.moveTo(x(p.t), y(p.r))));
      ctx.strokeStyle = s.col; ctx.lineWidth = s.t.hold ? 1.2 : 2.5; ctx.setLineDash(s.t.hold ? [3, 3] : []); ctx.stroke(); ctx.setLineDash([]); });
    if (r.best && r.best.t1 != null) {
      const bx = x(r.best.t1); ctx.strokeStyle = TH.ink; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.moveTo(bx, T); ctx.lineTo(bx, H - B); ctx.stroke();
      ctx.fillStyle = TH.ink; ctx.textAlign = "left"; ctx.fillText(r.feasible ? "권장점" : "최소 위반", bx + 8, T + 14);
    }
    return { type: "curves", ts: ts.map((t) => ({ t, px: x(t), rows: ser.map((s) => { const p = s.pts.find((q) => q.t === t); return `${s.t.group_grade} ${fmt(p.v, 4)} (${fmt(p.r * 100, 0)}%)`; }) })) };
  }

  function drawHeat(ctx, W, H, r, targets) {
    const L = 50, B = 40, T = 8, R = 8;
    const pts = new Map();
    r.curves.forEach((c) => { const k = c.t1 + "|" + c.t2; let p = pts.get(k); if (!p) { p = { t1: c.t1, t2: c.t2, v: {} }; pts.set(k, p); } p.v[c.grade_code + "|" + c.metric] = c.value; });
    const cells = [...pts.values()];
    const t1s = [...new Set(cells.map((c) => c.t1))].sort((a, b) => a - b), t2s = [...new Set(cells.map((c) => c.t2))].sort((a, b) => a - b);
    cells.forEach((c) => { c.viol = targets.reduce((s, t) => { const v = c.v[t.group_grade + "|" + t.type]; return v === undefined ? s : s + Math.max(0, v / t.value - 1); }, 0); });
    if (r.point_viol) { const pv = new Map(r.point_viol.map(([a, b, v]) => [a + "|" + b, v])); cells.forEach((c) => { const v = pv.get(c.t1 + "|" + c.t2); if (v !== undefined) c.viol = v; }); }
    const vmax = Math.max(...cells.map((c) => c.viol), 1e-9), nx = t1s.length, ny = t2s.length;
    const S = Math.min(W - L - R, H - T - B), ox = L, oy = T;
    // ImageData 1:1, then one scaled drawImage
    const off = document.createElement("canvas"); off.width = nx; off.height = ny;
    const o = off.getContext("2d"), img = o.createImageData(nx, ny), d = img.data;
    cells.forEach((c) => {
      const i = t1s.indexOf(c.t1), j = ny - 1 - t2s.indexOf(c.t2), p = (j * nx + i) * 4;
      const col = c.viol === 0 ? TH.tealRGB[5] : TH.coralRGB[Math.min(6, 1 + Math.floor((c.viol / vmax) * 5))];
      d[p] = col[0]; d[p + 1] = col[1]; d[p + 2] = col[2]; d[p + 3] = 255;
    });
    o.putImageData(img, 0, 0);
    ctx.imageSmoothingEnabled = false; ctx.drawImage(off, ox, oy, S, S); ctx.imageSmoothingEnabled = true;
    const cw = S / nx, ch = S / ny;
    ctx.strokeStyle = TH.panel; ctx.lineWidth = 2; ctx.beginPath();     // cell gaps: one path, one stroke
    for (let i = 0; i <= nx; i++) { ctx.moveTo(ox + i * cw, oy); ctx.lineTo(ox + i * cw, oy + S); }
    for (let j = 0; j <= ny; j++) { ctx.moveTo(ox, oy + j * ch); ctx.lineTo(ox + S, oy + j * ch); }
    ctx.stroke();
    if (r.best) {
      const i = t1s.indexOf(r.best.t1), j = t2s.indexOf(r.best.t2);
      ctx.strokeStyle = TH.ink; ctx.lineWidth = 2.5; ctx.beginPath(); ctx.arc(ox + (i + 0.5) * cw, oy + S - (j + 0.5) * ch, Math.max(Math.min(cw, ch) * 0.7, 6), 0, 7); ctx.stroke();
    }
    ctx.fillStyle = TH.ink3; ctx.font = TH.font; ctx.textAlign = "center";
    [0, 0.5, 1].forEach((t) => { ctx.fillText(fmt(t, 1), ox + t * S, oy + S + 16); ctx.textAlign = "right"; ctx.fillText(fmt(t, 1), ox - 8, oy + S - t * S + 4); ctx.textAlign = "center"; });
    ctx.fillStyle = TH.ink; ctx.font = TH.fontB; ctx.fillText(r.checks[0] || "", ox + S / 2, oy + S + 34);
    ctx.save(); ctx.translate(14, oy + S / 2); ctx.rotate(-Math.PI / 2); ctx.fillText(r.checks[1] || "", 0, 0); ctx.restore();
    return { type: "heat", ox, oy, cw, ch, nx, ny, cells, t1s, t2s, targets };
  }

  /* ---------- mount ---------- */
  async function mount(root, opts) {
    theme();
    const M = await loadBundle();
    const targets = opts.targets;
    const items = [];
    if (M) for (let i = 0; i < M.n; i++) items.push({ kind: "f", i, key: M.keys[i], m: M.meta[i] });
    opts.scenarios.forEach((s) => items.push({ kind: "s", id: s, key: "s:" + s, checks: (opts.info[s] && opts.info[s].checks) || [s] }));
    const tops = [], hts = [];
    let acc = 0; items.forEach((it) => { tops.push(acc); const h = it.kind === "f" ? H_F : H_S; hts.push(h); acc += h + GAP; });
    const total = acc;
    const firstS = items.findIndex((x) => x.kind === "s");
    const tagDir = (t) => (t < 0 ? `<span class="tag cw">▼</span>` : `<span class="tag c3">▲</span>`);
    root.innerHTML = `<div class="split">
      <div class="pa card" id="pa"><div class="pa-h"><b>근거 아이템</b><span class="dim mono">${items.length}</span><span class="sp"></span><button class="btn sm" id="exp">내보내기</button></div>
        <div class="pa-g">발견</div>${items.map((it, n) => (n === firstS ? `<div class="pa-g">기준 시나리오</div>` : "") + (it.kind === "f"
          ? `<button class="pa-i" data-i="${n}"><span class="nm">${esc(it.m.group_grade)}</span><span class="nm">${midName(it.m.check_code, 21)}</span>${tagDir(it.m.theta_shrunk)}</button>`
          : `<button class="pa-i" data-i="${n}"><span class="nm" style="grid-column:span 2">${esc(it.checks.map((c) => c.replace("check_", "")).join(" + "))}</span><span class="tag c2">◎</span></button>`)).join("")}</div>
      <div class="pb" id="pb"><div class="vin" style="height:${total + 0.45 * innerHeight}px"></div></div></div>`;
    const pa = root.querySelector("#pa"), pb = root.querySelector("#pb"), vin = pb.firstElementChild;
    const btns = [...pa.querySelectorAll(".pa-i")];
    const dpr = Math.min(devicePixelRatio || 1, 2);
    let vh = pb.clientHeight, vw = vin.clientWidth;   // measured once (and on resize)
    let top = 0, lastTop = 0, lastT = performance.now(), fast = false, overscan = 1, settleT = 0, warmT = 0, warmStep = 0, onIdx = -1;
    const active = new Map(), pool = { f: [], s: [] }, queue = new Map();
    let raf = 0, firstDraw = false;

    const at = (yy) => { let lo = 0, hi = tops.length - 1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (tops[m] <= yy) lo = m; else hi = m - 1; } return lo; };

    /* ---- copy a card to the clipboard: PNG of the card (as shown) + plain-text summary ---- */
    function cardText(n) {
      const it = items[n];
      if (it.kind === "f") {
        const m = it.m;
        return [`${m.group_grade} × ${m.check_code}`, `CASE ${m.case_type || "-"} · ${m.theta_shrunk < 0 ? "낮음 ▼" : "높음 ▲"}`,
          `효과 δ ${fmt(m.theta_shrunk, 3)} · 설명력 점수 ${fmt(m.score, 3)} · 방향 오류 확률 ${fmt(m.lfsr, 3)} · 안정성 π ${fmt(m.pi_stability, 3)}`].join("\n");
      }
      const r = SCN.get(it.key), u = (x, v) => x.metric === "ratio" ? fmt(v * 100, 3) + "%" : fmt(v, 2) + "개";
      const lines = [`기준 시나리오 ${it.checks.join(" + ")}`, r ? (r.feasible ? "모든 목표 달성 가능" : "동시 달성 불가") : ""];
      if (r) {
        if (r.good) lines.push(`${r.good.grade_code} ${fmt(r.good.cur * 100, 2)}% → ${fmt(r.good.new * 100, 2)}%`);
        lines.push("등급\t현행\t변경 후\t목표\t상태");
        r.impact.filter((x) => x.target_type && x.target_type !== "hold" || x.side_effect || x.status === "exceeded")
          .forEach((x) => lines.push([x.grade_code === "good_loss" ? "good 손실" : x.grade_code, u(x, x.cur_value), u(x, x.new_value),
            x.target_value == null ? "-" : "≤ " + u(x, x.target_value), (x.status === "met" ? "달성" : x.status === "exceeded" ? "초과" : "") + (x.side_effect ? " 부작용" : "")].join("\t")));
      }
      return lines.filter(Boolean).join("\n");
    }
    function snapshot(el) {
      const n = el._idx, box = el.getBoundingClientRect(), S2 = 2;
      const c = document.createElement("canvas"); c.width = Math.round(box.width * S2); c.height = Math.round(box.height * S2);
      const g = c.getContext("2d"); g.scale(S2, S2);
      const rr = (x, y, w, h, r) => { g.beginPath(); g.roundRect ? g.roundRect(x, y, w, h, r) : g.rect(x, y, w, h); };
      const vis = (cs) => cs.display !== "none" && cs.visibility !== "hidden" && +cs.opacity > 0.05;
      const walk = (node) => {
        if (node.nodeType === 1) {
          if (node.classList.contains("evcopy")) return;
          const cs = getComputedStyle(node); if (!vis(cs)) return;
          const b = node.getBoundingClientRect(), x = b.left - box.left, y = b.top - box.top;
          if (b.width && b.height) {
            const bg = cs.backgroundColor, rad = parseFloat(cs.borderTopLeftRadius) || 0;
            if (bg && !/rgba\(.*,\s*0\)$/.test(bg) && bg !== "transparent") { g.fillStyle = bg; rr(x, y, b.width, b.height, rad); g.fill(); }
            const bw = parseFloat(cs.borderTopWidth) || 0;
            if (bw && cs.borderTopStyle !== "none" && parseFloat(cs.borderLeftWidth) === bw) { g.strokeStyle = cs.borderTopColor; g.lineWidth = bw; rr(x + bw / 2, y + bw / 2, b.width - bw, b.height - bw, rad); g.stroke(); }
            else if ((parseFloat(cs.borderBottomWidth) || 0) && cs.borderBottomStyle !== "none") { g.strokeStyle = cs.borderBottomColor; g.lineWidth = parseFloat(cs.borderBottomWidth); g.beginPath(); g.moveTo(x, y + b.height - 0.5); g.lineTo(x + b.width, y + b.height - 0.5); g.stroke(); }
          }
          if (node.tagName === "CANVAS") {
            const j = el._cv.indexOf(node);
            let src = node;
            if (j >= 0 && !node._geo) { const res = render({ n, j, W: node._W, H: node._H, k: keyOf(n, j, node) }); if (res) src = res.img; }
            g.drawImage(src, x, y, b.width, b.height); return;
          }
          node.childNodes.forEach(walk);
        } else if (node.nodeType === 3 && node.nodeValue.trim()) {
          const pe = node.parentElement, cs = getComputedStyle(pe), rg = document.createRange(); rg.selectNodeContents(node);
          const rs = rg.getClientRects(); if (!rs.length) return;
          g.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`; g.fillStyle = cs.color; g.textBaseline = "middle"; g.textAlign = "left";
          const t = node.nodeValue.replace(/\s+/g, " ").trim(), r0 = rs[0];
          g.fillText(t, r0.left - box.left, r0.top - box.top + r0.height / 2, Math.max(...[...rs].map((r) => r.right)) - r0.left + 2);
        }
      };
      walk(el);
      return c;
    }
    async function copyCard(el) {
      const btn = el._copy, n = el._idx, txt = cardText(n);
      const done = (label, ok = true) => { btn.classList.add(ok ? "ok" : "bad"); btn.dataset.l = label; setTimeout(() => { btn.classList.remove("ok", "bad"); delete btn.dataset.l; }, 1600); };
      let png;
      try { await document.fonts.ready; png = new Promise((res) => snapshot(el).toBlob(res, "image/png")); } catch (e) { png = null; }
      try {
        if (!png || !window.ClipboardItem || !navigator.clipboard || !navigator.clipboard.write) throw new Error("no image clipboard");
        await navigator.clipboard.write([new ClipboardItem({ "image/png": png, "text/plain": new Blob([txt], { type: "text/plain" }) })]);
        return done("이미지 복사됨");
      } catch (e) { /* fall through */ }
      try { await navigator.clipboard.writeText(txt); return done("텍스트 복사됨"); } catch (e) { /* fall through */ }
      try {  // last resort: legacy copy of the text, then offer the PNG as a file
        const ta = document.createElement("textarea"); ta.value = txt; ta.style.cssText = "position:fixed;left:-9999px"; document.body.appendChild(ta); ta.select();
        const ok = document.execCommand("copy"); ta.remove(); if (ok) return done("텍스트 복사됨");
      } catch (e) { /* ignore */ }
      if (png) { const blob = await png, a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = (items[n].key || "evidence").replace(/[^\w.-]+/g, "_") + ".png"; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 4000); return done("PNG 저장"); }
      done("복사 실패", false);
    }

    /* card skeletons with cached refs */
    function makeCard(kind) {
      const el = document.createElement("section");
      el.className = "card ev vcard " + (kind === "f" ? "evf" : "evs");
      el.innerHTML = kind === "f"
        ? `<div class="ev-h"><h3></h3><span class="tags"></span>${COPY_BTN}</div><div class="stats">${"<div class=\"stat\"><div class=\"k\"></div><div class=\"v\"></div></div>".repeat(4)}</div>
           <div class="ev-2"><div><div class="ev-t">분포</div><canvas class="cv" data-tip=""></canvas>${legend([{ label: "good", color: TH.teal, line: true }, { label: "fail", color: TH.coral, line: true }, { label: "마지널", color: TH.amberHi, term: "마지널" }])}</div>
           <div><div class="ev-t">${term("기간별 효과")}</div><canvas class="cv" data-tip=""></canvas></div></div>`
        : `<div class="ev-h"><h3></h3><span class="tags"></span>${COPY_BTN}</div><div class="verdict"><i></i><span></span></div><canvas class="cv big" data-tip=""></canvas><div class="tbl"></div>`;
      el._kind = kind; el._h3 = el.querySelector("h3"); el._tags = el.querySelector(".tags");
      el._k = [...el.querySelectorAll(".stat .k")]; el._v = [...el.querySelectorAll(".stat .v")];
      // the same four figures as on every other sheet; the raw statistics stay one hover away
      ["신호 세기 (원소)", "Warning (egg)", "부담", "판단"].forEach((k, j) => { if (el._k[j]) el._k[j].textContent = k; });
      el._stats = el.querySelector(".stats");
      el._cv = [...el.querySelectorAll("canvas")]; el._ver = el.querySelector(".verdict"); el._tbl = el.querySelector(".tbl");
      el._cv.forEach((cv) => { cv._ctx = cv.getContext("2d"); cv.addEventListener("mousemove", hover); });
      el._copy = el.querySelector(".evcopy");
      el._copy.addEventListener("click", (e) => { e.stopPropagation(); copyCard(el); });
      vin.appendChild(el); S.created++;
      return el;
    }
    function sizeCanvas(cv) {
      const W = cv._W || (cv._W = cv.clientWidth), H = cv._H || (cv._H = cv.clientHeight);
      const pw = Math.round(W * dpr), ph = Math.round(H * dpr);
      if (cv.width !== pw || cv.height !== ph) { cv.width = pw; cv.height = ph; }
      else { cv._ctx.setTransform(1, 0, 0, 1, 0, 0); cv._ctx.clearRect(0, 0, pw, ph); }
      return [W, H];
    }
    function fill(el, n) {
      const it = items[n];
      el._idx = n; el.style.cssText = `top:${tops[n]}px;height:${hts[n]}px;display:`;
      if (it.kind === "f") {
        const m = it.m;
        el._h3.textContent = `${m.group_grade} × ${m.check_code}`;
        el._tags.innerHTML = caseTag(m.case_type) + dirTag(m.theta_shrunk);
        const md = (typeof MON !== "undefined" && MON.data) || {}, key = m.group_grade + "|" + m.check_code;
        const mr = (md.rows || []).find((x) => x.group_grade + "|" + x.check_code === key), dc = (md.decisions || {})[key];
        const ug = mr && mr.unit === "grid", cap = mr && mr.capture != null ? (ug ? mr.g_capture : mr.capture) : null, bur = cap != null ? (ug ? mr.g_burden : mr.burden) : null;
        const pc = (v) => (v == null ? "–" : (v * 100).toFixed(0) + "%");
        el._v[0].textContent = `${STRENGTH[strengthOf(m.theta_shrunk)]} · ${m.theta_shrunk >= 0 ? "높음" : "낮음"}`;
        el._v[1].textContent = pc(cap); el._v[2].textContent = pc(bur);
        el._v[3].textContent = dc && dc.status && MSTAT[dc.status] ? MSTAT[dc.status][0] : "없음";
        el._stats.setAttribute("data-tip", `<b>통계 값</b><br>효과 δ ${fmt(m.theta_shrunk, 3)} · 점수 ${fmt(m.score, 3)}<br>방향 오류 확률 ${m.lfsr != null && m.lfsr < 0.001 ? "< 0.001" : fmt(m.lfsr, 3)} · 기간 안정성 ${fmt(m.pi_stability, 3)}${cap == null ? "<br>Warning · 부담은 등급별 상위 후보에만 계산됩니다" : ""}`);
      } else {
        el._h3.textContent = it.checks.join(" + ");
        el._tags.innerHTML = `<span class="tag c2">기준 시나리오</span>`;
        const r = SCN.get(it.key);
        el._ver.className = "verdict " + (r ? (r.feasible ? "ok" : "no") : "");
        el._ver.firstElementChild.textContent = r ? (r.feasible ? "✓" : "✕") : "…";
        el._ver.lastElementChild.textContent = r ? (r.feasible ? "모든 목표 달성 가능" : "동시 달성 불가") : "";
        el._tbl.innerHTML = r ? (r._tbl || (r._tbl = impactTable(r.impact.filter((x) => (x.target_type && x.target_type !== "hold") || x.side_effect || x.status === "exceeded")))) : "";
        if (!r) loadScenario(it);
      }
      el._cv.forEach((cv, j) => paint(cv, n, j));
    }
    async function loadScenario(it) {
      if (it._loading) return; it._loading = true;
      try {
        const r = await api.post("/api/sweetspot", { scenario_id: it.id, targets });
        SCN.set(it.key, r);
        const el = [...active.values()].find((e) => e._idx === items.indexOf(it)); if (el) fill(el, el._idx);
      } finally { it._loading = false; }
    }
    const keyOf = (n, j, cv) => `${items[n].key}|${j}|${cv._W}x${cv._H}@${dpr}|t${themeVer}|v${typeof HISTVIEW === "undefined" ? "" : HISTVIEW}|${targets.map((t) => t.value).join(",")}`;

    /* paint: cached copy, or queue a real draw */
    function paint(cv, n, j) {
      cv._job = n + ":" + j;
      const [W, H] = sizeCanvas(cv);
      if (!W || !H) { cv._W = cv._H = 0; return; }  // not laid out (view switching): skip, measured again next time
      const k = keyOf(n, j, cv), hit = IMG.get(k);
      if (hit) { cv._ctx.drawImage(hit.img, 0, 0); cv._geo = hit.geo; S.hits++; queue.delete(cv); return; }
      S.miss++; cv._geo = null;
      cv._ctx.fillStyle = TH.empty; cv._ctx.globalAlpha = 0.35; cv._ctx.fillRect(0, 0, cv.width, cv.height); cv._ctx.globalAlpha = 1;
      queue.set(cv, { n, j, W, H, k });
      if (!fast) kickRaf();
    }
    function render(job) {
      if (!(job.W > 0 && job.H > 0)) return null;
      const it = items[job.n], off = document.createElement("canvas");
      off.width = Math.round(job.W * dpr); off.height = Math.round(job.H * dpr);
      const ctx = off.getContext("2d"); ctx.scale(dpr, dpr);
      let geo = null;
      if (it.kind === "f") geo = job.j === 0 ? drawHist(ctx, job.W, job.H, M, it.i) : drawTrend(ctx, job.W, job.H, M, it.i);
      else { const r = SCN.get(it.key); if (!r) return null; geo = r.dims === 1 ? drawCurves(ctx, job.W, job.H, r, r.targets || targets) : drawHeat(ctx, job.W, job.H, r, r.targets || targets); }
      IMG.set(job.k, { img: off, geo }, off.width * off.height * 4);
      S.draws++;
      return { img: off, geo };
    }
    function kickRaf() { if (!raf) raf = requestAnimationFrame(frame); }
    function frame() {
      raf = 0;
      if (fast || !pb.isConnected) return;
      const t0 = performance.now(), mid = top + vh / 2;
      const jobs = [...queue.entries()].sort((a, b) => Math.abs(tops[a[1].n] + hts[a[1].n] / 2 - mid) - Math.abs(tops[b[1].n] + hts[b[1].n] / 2 - mid));
      let done = 0;
      for (const [cv, job] of jobs) {
        if (done && performance.now() - t0 > BUDGET_MS) break;
        queue.delete(cv);
        if (!cv.isConnected || cv._job !== job.n + ":" + job.j) continue;
        const res = render(job);
        if (!res) continue;
        cv._ctx.setTransform(1, 0, 0, 1, 0, 0); cv._ctx.clearRect(0, 0, cv.width, cv.height); cv._ctx.drawImage(res.img, 0, 0); cv._geo = res.geo;
        done++;
        if (!firstDraw) { firstDraw = true; performance.mark("ev-first-draw"); }
      }
      if (queue.size) kickRaf(); else armWarm();
    }

    /* virtual range: reuse nodes out of range, keep the active (focused) one */
    function layout() {
      const a = Math.max(0, at(top) - overscan), b = Math.min(items.length - 1, at(top + vh) + overscan);
      const free = [];
      active.forEach((el, n) => { if (n < a || n > b) { active.delete(n); free.push(el); } });
      for (let n = a; n <= b; n++) {
        if (active.has(n)) continue;
        const kind = items[n].kind;
        let el = free.findIndex((e) => e._kind === kind);
        if (el >= 0) { el = free.splice(el, 1)[0]; S.reused++; } else if (pool[kind].length) { el = pool[kind].pop(); S.reused++; } else el = makeCard(kind);
        active.set(n, el); fill(el, n);
      }
      free.forEach((el) => { el.style.display = "none"; el._cv.forEach((cv) => { cv._job = null; queue.delete(cv); }); pool[el._kind].push(el); });
    }
    function spy() {
      const n = at(top + 8);
      if (n === onIdx) return; onIdx = n;
      btns.forEach((b) => b.classList.toggle("on", +b.dataset.i === n));
      { const nm = btns[n] && btns[n].querySelector(".nm"); if (nm && typeof gcFocus === "function") gcFocus(nm.textContent); }   // the grade card follows the item in view
      const b = btns[n]; if (b) { const r = b.offsetTop - pa.scrollTop; if (r < 40 || r > pa.clientHeight - 40) pa.scrollTop = b.offsetTop - pa.clientHeight / 2; }
    }
    function armWarm() {
      clearTimeout(warmT);
      warmT = setTimeout(function step() {   // widen overscan one card at a time, up to ~1 screen
        if (fast || !pb.isConnected) return;
        const maxOver = Math.ceil(vh / H_F) + 1;
        if (overscan < maxOver) { overscan++; warmStep++; layout(); kickRaf(); warmT = setTimeout(step, 30); }
      }, WARM_MS);
    }
    pb.addEventListener("scroll", () => {
      const now = performance.now(), y = pb.scrollTop, dy = Math.abs(y - lastTop), v = dy / Math.max(now - lastT, 1);
      lastTop = y; lastT = now; top = y;
      if (v > FAST_PX_MS || dy > 0.8 * vh) { if (!fast) { fast = true; overscan = 1; if (raf) { cancelAnimationFrame(raf); raf = 0; } } S.fastFrames++; }
      layout(); spy();
      clearTimeout(settleT); clearTimeout(warmT);
      settleT = setTimeout(() => { fast = false; kickRaf(); }, SETTLE_MS);
    }, { passive: true });
    pa.addEventListener("click", (e) => {
      const b = e.target.closest(".pa-i"); if (!b) return;
      const n = +b.dataset.i; onIdx = -1; pb.scrollTop = tops[n] - 4;
    });
    function hover(e) {
      const cv = e.currentTarget, g = cv._geo; if (!g) { cv.dataset.tip = ""; return; }
      const r = cv.getBoundingClientRect(), px = e.clientX - r.left, py = e.clientY - r.top;
      let tip = "";
      if (g.type === "hist") { const bn = g.bins.find((q) => px >= q.px0 && px < q.px1); if (bn) tip = `${fmt(bn.lo, 3)} ~ ${fmt(bn.hi, 3)}<br>good ${bn.ng.toLocaleString()} · ${esc(g.grade)} ${bn.nx.toLocaleString()}`; }
      else if (g.type === "trend") { let best = null; g.pts.forEach((p) => { if (!best || Math.abs(p.px - px) < Math.abs(best.px - px)) best = p; }); if (best) tip = `${esc(best.lab)}<br>δ ${fmt(best.e)} · n ${best.n}`; }
      else if (g.type === "curves") { let best = null; g.ts.forEach((p) => { if (!best || Math.abs(p.px - px) < Math.abs(best.px - px)) best = p; }); if (best) tip = `판정 기준 ${fmt(best.t, 3)}<br>${best.rows.join("<br>")}`; }
      else if (g.type === "heat") {
        const i = Math.floor((px - g.ox) / g.cw), j = g.ny - 1 - Math.floor((py - g.oy) / g.ch);
        const c = g.cells.find((q) => q.t1 === g.t1s[i] && q.t2 === g.t2s[j]);
        if (c) tip = `${fmt(c.t1, 2)}, ${fmt(c.t2, 2)}<br>${c.viol === 0 ? "모든 목표 달성" : "초과 " + fmt(c.viol, 3)}<br>` + g.targets.map((t) => `${esc(t.group_grade)} ${fmt(c.v[t.group_grade + "|" + t.type], 4)}`).join("<br>");
      }
      cv.dataset.tip = tip;
    }
    const ro = new ResizeObserver(() => {
      if (!pb.isConnected) { ro.disconnect(); return; }
      const w = vin.clientWidth, h = pb.clientHeight; if (w === vw && h === vh) return;
      vw = w; vh = h;
      active.forEach((el) => el._cv.forEach((cv) => { cv._W = cv._H = 0; }));
      pool.f.concat(pool.s).forEach((el) => el._cv.forEach((cv) => { cv._W = cv._H = 0; }));
      active.forEach((el, n) => fill(el, n)); layout();
    });
    ro.observe(pb);
    layout(); spy();
    root.querySelector("#exp").onclick = opts.onExport;
    return { items };
  }

  return { mount };
})();
