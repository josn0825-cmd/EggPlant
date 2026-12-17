/* Grades as points in three dimensions. Every grade is a vector of its effects over all items;
   grades with alike vectors lie close. The view is centred on one grade, turns slowly by itself,
   can be dragged, and a click on a point marks that grade and its most alike grades.
   The three dimensions are a reduction: lines carry the likeness of the full vectors. */
"use strict";
const GS = { data: null, loading: null, yaw: 0.6, pitch: 0.52, sel: null, hover: null, token: 0 };

async function loadGradeSpace() {
  if (GS.data) return GS.data;
  GS.loading = GS.loading || api.get("/api/grade_space").then((d) => { GS.data = d || {}; return GS.data; });
  return GS.loading;
}

async function mountGradeSpace(box, grade, onPick) {
  const d = await loadGradeSpace(), ix = (d.grades || []).indexOf(grade);
  if (!box.isConnected) return;
  if (ix < 0 || d.grades.length < 3) { box.innerHTML = `<div class="gsnone">이 등급은 비교할 신호가 없어 그림을 그리지 않습니다</div>`; return; }
  box.innerHTML = `<canvas class="gscv"></canvas><div class="gscap"></div>`;
  const cv = box.querySelector("canvas"), cap = box.querySelector(".gscap"), my = ++GS.token;
  const css = getComputedStyle(document.documentElement), col = (v, f) => (css.getPropertyValue(v) || f).trim();
  const C = { ink: col("--ink", "#33302e"), ink3: col("--ink-3", "#8a817a"), lo: col("--lo", "#990f3d"), hi: col("--hi", "#0d7680"), line: col("--line-2", "#d9c4ae"), panel: col("--panel", "#fff8f2") };
  const c0 = d.xyz[ix], P = d.xyz.map((p) => [p[0] - c0[0], p[1] - c0[1], p[2] - c0[2]]);
  const dist = P.map((p) => Math.hypot(p[0], p[1], p[2])), near = [...dist].sort((a, b) => a - b);
  const R = Math.max(1e-6, near[Math.min(near.length - 1, 12)] * 1.25);        // the dozen nearest grades fill the view
  const sim = (a, b) => { const t = (d.top[a] || []).find((x) => x[0] === b); return t ? t[1] : null; };
  const alike = new Map((d.top[grade] || []).map((x) => [x[0], x[1]]));
  GS.sel = null;
  let W = 0, H = 0, pts = [], drag = null, moved = false, idle = 0;
  const size = () => { const r = box.getBoundingClientRect(), k = window.devicePixelRatio || 1; W = Math.max(200, r.width); H = 260; cv.style.width = W + "px"; cv.style.height = H + "px"; cv.width = W * k; cv.height = H * k; cv.getContext("2d").setTransform(k, 0, 0, k, 0, 0); };
  size();
  const say = () => {
    const g = GS.sel;
    cap.innerHTML = !g || g === grade ? `<b class="mono">${esc(grade)}</b> 중심 · 가까울수록 항목 연관이 닮은 등급 · 끌어서 회전, 점을 누르면 연결 표시`
      : `<b class="mono">${esc(g)}</b> ↔ <b class="mono">${esc(grade)}</b> 닮은 정도 <b>${sim(grade, g) != null ? sim(grade, g).toFixed(2) : sim(g, grade) != null ? sim(g, grade).toFixed(2) : "낮음"}</b> · <a class="lnk" data-go="${esc(g)}">이 등급 보기</a>`;
    const a = cap.querySelector("[data-go]"); if (a) a.onclick = () => onPick && onPick(a.dataset.go);
  };
  say();
  // a dark box with a floor: the grid in perspective, a drop line and a shadow under every point, and
  // points that shrink and fade with distance are what make the depth readable
  const K = { bg0: "#3a322c", bg1: "#14110f", grid: "rgba(255,241,229,.13)", gridHi: "rgba(255,241,229,.26)", text: "#f6ece1", dim: "#a79d94", me: "#ff7a9c", sel: "#55d6c9", near: "#fff4e6", far: "#8c8680", drop: "rgba(255,241,229,.22)" };
  // left alone, the view wanders around the centre grade: the turning speed (and now and then its direction) and
  // the height of the eye change slowly and never repeat exactly. After a drag it eases back into that path.
  const ph = [0, 1, 2, 3].map(() => Math.random() * Math.PI * 2);
  let last = 0, tw = 0;
  function frame(now) {
    if (my !== GS.token || !cv.isConnected) return;
    const dt = Math.min(0.05, last ? (now - last) / 1000 : 0.016); last = now;
    if (!drag && Date.now() > idle) {
      tw += dt;
      GS.yaw += dt * (0.26 * Math.sin(tw * 0.11 + ph[0]) + 0.16 * Math.sin(tw * 0.27 + ph[1]) + 0.07);
      const want = 0.64 + 0.2 * Math.sin(tw * 0.17 + ph[2]) + 0.08 * Math.sin(tw * 0.41 + ph[3]);     // between a low and a high view, the floor stays visible
      GS.pitch += (want - GS.pitch) * Math.min(1, dt * 0.9);
    }
    const ctx = cv.getContext("2d"), cy = Math.cos(GS.yaw), sy = Math.sin(GS.yaw), cp = Math.cos(GS.pitch), sp = Math.sin(GS.pitch), S = Math.min(W, H) * 0.36 / R;
    const proj = (p) => { const x = p[0] * cy + p[2] * sy, z0 = -p[0] * sy + p[2] * cy, y = p[1] * cp - z0 * sp, z = p[1] * sp + z0 * cp, k = 1 / (1 + z / (R * 2.6)); return { x: W / 2 + x * S * k, y: H * 0.44 - y * S * k, z, k }; };
    const fog = (z) => Math.max(0.28, Math.min(1, 0.72 - z / (R * 2.4)));          // nearer = clearer
    const bg = ctx.createRadialGradient(W / 2, H * 0.42, 10, W / 2, H / 2, Math.max(W, H) * 0.75);
    bg.addColorStop(0, K.bg0); bg.addColorStop(1, K.bg1);
    ctx.fillStyle = bg; ctx.fillRect(0, 0, W, H);
    // floor under the points: rings and spokes
    const FY = -R * 0.7, ring = (r, colr) => { ctx.strokeStyle = colr; ctx.lineWidth = 1; ctx.beginPath(); for (let a = 0; a <= 48; a++) { const t = a / 48 * Math.PI * 2, q = proj([Math.cos(t) * r, FY, Math.sin(t) * r]); if (a) ctx.lineTo(q.x, q.y); else ctx.moveTo(q.x, q.y); } ctx.stroke(); };
    [0.35, 0.7, 1.05, 1.4].forEach((f, n) => ring(R * f, n === 1 ? K.gridHi : K.grid));
    ctx.strokeStyle = K.grid; ctx.lineWidth = 1;
    for (let a = 0; a < 12; a++) { const t = a / 12 * Math.PI * 2, q0 = proj([0, FY, 0]), q1 = proj([Math.cos(t) * R * 1.4, FY, Math.sin(t) * R * 1.4]); ctx.beginPath(); ctx.moveTo(q0.x, q0.y); ctx.lineTo(q1.x, q1.y); ctx.stroke(); }
    pts = P.map((p, i) => ({ i, g: d.grades[i], far: dist[i] > R * 1.6, p, ...proj(p) }));
    const shown = pts.filter((p) => !p.far || p.g === GS.sel);
    // drop lines and shadows first, so the points sit above them
    shown.forEach((p) => {
      const f = proj([p.p[0], FY, p.p[2]]), a = fog(p.z);
      ctx.strokeStyle = K.drop; ctx.globalAlpha = a; ctx.lineWidth = 1; ctx.setLineDash([2, 3]); ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(f.x, f.y); ctx.stroke(); ctx.setLineDash([]);
      ctx.fillStyle = "rgba(0,0,0,.45)"; ctx.beginPath(); ctx.ellipse(f.x, f.y, 5 * f.k, 2.2 * f.k, 0, 0, Math.PI * 2); ctx.fill(); ctx.globalAlpha = 1;
    });
    const link = (a, b, w, colr) => { const A = pts[a], B = pts[b]; if (!A || !B) return; const g = ctx.createLinearGradient(A.x, A.y, B.x, B.y); g.addColorStop(0, colr); g.addColorStop(1, "rgba(255,255,255,.15)"); ctx.strokeStyle = g; ctx.globalAlpha = (0.35 + 0.6 * Math.min(1, Math.max(0, w))) * fog((A.z + B.z) / 2); ctx.lineWidth = 0.8 + 3.2 * Math.min(1, Math.max(0, w)); ctx.beginPath(); ctx.moveTo(A.x, A.y); ctx.lineTo(B.x, B.y); ctx.stroke(); ctx.globalAlpha = 1; };
    alike.forEach((w, g) => link(ix, d.grades.indexOf(g), w, K.me));
    if (GS.sel && GS.sel !== grade) (d.top[GS.sel] || []).slice(0, 5).forEach(([g, w]) => link(d.grades.indexOf(GS.sel), d.grades.indexOf(g), w, K.sel));
    [...shown].sort((a, b) => b.z - a.z).forEach((p) => {
      const me = p.i === ix, on = p.g === GS.sel, a = alike.get(p.g), r = (me ? 8 : on ? 7 : a != null ? 5 : 3.4) * p.k, base = me ? K.me : on ? K.sel : a != null ? K.near : K.far;
      ctx.globalAlpha = me || on ? 1 : fog(p.z) * (a != null ? 1 : 0.8);
      if (me || on) { const halo = ctx.createRadialGradient(p.x, p.y, r * 0.6, p.x, p.y, r * 3.2); halo.addColorStop(0, base + "66"); halo.addColorStop(1, base + "00"); ctx.fillStyle = halo; ctx.beginPath(); ctx.arc(p.x, p.y, r * 3.2, 0, Math.PI * 2); ctx.fill(); }
      const ball = ctx.createRadialGradient(p.x - r * 0.35, p.y - r * 0.4, r * 0.1, p.x, p.y, r);      // lit from the upper left
      ball.addColorStop(0, "#ffffff"); ball.addColorStop(0.35, base); ball.addColorStop(1, "rgba(0,0,0,.55)");
      ctx.fillStyle = base; ctx.beginPath(); ctx.arc(p.x, p.y, r, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = ball; ctx.beginPath(); ctx.arc(p.x, p.y, r, 0, Math.PI * 2); ctx.fill();
      if (me || on || a != null || p.g === GS.hover) {
        ctx.font = `${me || on ? 700 : 500} ${Math.max(10, Math.min(13, 11 * p.k)).toFixed(1)}px ui-monospace, Menlo, monospace`; ctx.fillStyle = me ? K.me : on ? K.sel : K.text;
        ctx.lineWidth = 3; ctx.strokeStyle = "rgba(20,17,15,.85)"; ctx.strokeText(p.g, p.x + r + 4, p.y + 3); ctx.fillText(p.g, p.x + r + 4, p.y + 3);
      }
      ctx.globalAlpha = 1;
    });
    requestAnimationFrame(frame);
  }
  const at = (e) => { const r = cv.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top; let best = null, bd = 14; pts.forEach((p) => { if (p.far) return; const q = Math.hypot(p.x - x, p.y - y); if (q < bd) { bd = q; best = p; } }); return best; };
  cv.onpointerdown = (e) => { drag = { x: e.clientX, y: e.clientY }; moved = false; cv.setPointerCapture(e.pointerId); };
  cv.onpointermove = (e) => {
    if (drag) { const dx = e.clientX - drag.x, dy = e.clientY - drag.y; if (Math.abs(dx) + Math.abs(dy) > 3) moved = true; GS.yaw += dx * 0.01; GS.pitch = Math.max(-1.3, Math.min(1.3, GS.pitch + dy * 0.01)); drag = { x: e.clientX, y: e.clientY }; }
    else { const p = at(e); GS.hover = p ? p.g : null; cv.style.cursor = p ? "pointer" : "grab"; }
  };
  cv.onpointerup = (e) => { if (!moved) { const p = at(e); GS.sel = p ? p.g : null; say(); } drag = null; idle = Date.now() + 2500; };
  cv.onpointerleave = () => { GS.hover = null; };
  requestAnimationFrame(frame);
}
