/* Grades as points in three dimensions. Every grade is a vector of its effects over all items;
   grades with alike vectors lie close. The view is centred on one grade, turns slowly by itself,
   can be dragged, and a click on a point marks that grade and its most alike grades.
   The three dimensions are a reduction: lines carry the likeness of the full vectors. */
"use strict";
const GS = { data: null, loading: null, yaw: 0.6, pitch: 0.32, sel: null, hover: null, token: 0 };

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
  const size = () => { const r = box.getBoundingClientRect(), k = window.devicePixelRatio || 1; W = Math.max(200, r.width); H = 230; cv.style.width = W + "px"; cv.style.height = H + "px"; cv.width = W * k; cv.height = H * k; cv.getContext("2d").setTransform(k, 0, 0, k, 0, 0); };
  size();
  const say = () => {
    const g = GS.sel;
    cap.innerHTML = !g || g === grade ? `<b class="mono">${esc(grade)}</b> 중심 · 가까울수록 항목 연관이 닮은 등급 · 끌어서 회전, 점을 누르면 연결 표시`
      : `<b class="mono">${esc(g)}</b> ↔ <b class="mono">${esc(grade)}</b> 닮은 정도 <b>${sim(grade, g) != null ? sim(grade, g).toFixed(2) : sim(g, grade) != null ? sim(g, grade).toFixed(2) : "낮음"}</b> · <a class="lnk" data-go="${esc(g)}">이 등급 보기</a>`;
    const a = cap.querySelector("[data-go]"); if (a) a.onclick = () => onPick && onPick(a.dataset.go);
  };
  say();
  function frame() {
    if (my !== GS.token || !cv.isConnected) return;
    if (!drag && Date.now() > idle) GS.yaw += 0.0045;
    const ctx = cv.getContext("2d"), cy = Math.cos(GS.yaw), sy = Math.sin(GS.yaw), cp = Math.cos(GS.pitch), sp = Math.sin(GS.pitch), S = Math.min(W, H) * 0.42 / R;
    pts = P.map((p, i) => {
      const x = p[0] * cy + p[2] * sy, z0 = -p[0] * sy + p[2] * cy, y = p[1] * cp - z0 * sp, z = p[1] * sp + z0 * cp, k = 1 / (1 + z / (R * 4));
      return { i, g: d.grades[i], x: W / 2 + x * S * k, y: H / 2 - y * S * k, z, k, far: dist[i] > R * 1.6 };
    });
    ctx.clearRect(0, 0, W, H);
    ctx.strokeStyle = C.line; ctx.lineWidth = 1; ctx.setLineDash([3, 4]);
    [0.5, 1].forEach((f) => { ctx.beginPath(); ctx.ellipse(W / 2, H / 2, R * S * f, R * S * f * Math.max(0.12, Math.abs(sp)), 0, 0, Math.PI * 2); ctx.stroke(); });
    ctx.setLineDash([]);
    const link = (a, b, w, colr) => { const A = pts[a], B = pts[b]; if (!A || !B) return; ctx.strokeStyle = colr; ctx.globalAlpha = 0.25 + 0.6 * Math.min(1, Math.max(0, w)); ctx.lineWidth = 0.6 + 3 * Math.min(1, Math.max(0, w)); ctx.beginPath(); ctx.moveTo(A.x, A.y); ctx.lineTo(B.x, B.y); ctx.stroke(); ctx.globalAlpha = 1; };
    alike.forEach((w, g) => link(ix, d.grades.indexOf(g), w, C.lo));
    if (GS.sel && GS.sel !== grade) (d.top[GS.sel] || []).slice(0, 5).forEach(([g, w]) => link(d.grades.indexOf(GS.sel), d.grades.indexOf(g), w, C.hi));
    [...pts].sort((a, b) => b.z - a.z).forEach((p) => {
      if (p.far && p.g !== GS.sel) return;
      const me = p.i === ix, on = p.g === GS.sel, a = alike.get(p.g), r = (me ? 7 : on ? 6 : a != null ? 4.5 : 3.2) * p.k;
      ctx.globalAlpha = me || on ? 1 : a != null ? 0.95 : 0.55;
      ctx.fillStyle = me ? C.lo : on ? C.hi : a != null ? C.ink : C.ink3;
      ctx.beginPath(); ctx.ellipse(p.x, p.y, r, r * 1.15, 0, 0, Math.PI * 2); ctx.fill();
      if (me || on) { ctx.strokeStyle = C.panel; ctx.lineWidth = 2; ctx.stroke(); }
      ctx.globalAlpha = 1;
      if (me || on || a != null || p.g === GS.hover) {
        ctx.font = `${me || on ? 700 : 500} 11px ui-monospace, Menlo, monospace`; ctx.fillStyle = me ? C.lo : on ? C.hi : C.ink;
        ctx.lineWidth = 3; ctx.strokeStyle = C.panel; ctx.strokeText(p.g, p.x + r + 3, p.y + 3); ctx.fillText(p.g, p.x + r + 3, p.y + 3);
      }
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
