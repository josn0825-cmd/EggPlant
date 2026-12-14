/* Minimal SVG charts (no external libraries). Light theme, validated reference palette. */
"use strict";

const C = {
  s1: "#257de0", s2: "#f47230", s3: "#00b894", s4: "#f2a600", s5: "#ee7fac", s6: "#008a17", s7: "#6a4ce2",
  s8: "#ec4647", other: "#b5b5b5", grid: "#e7e7e7", axis: "#c2c2c2", ink: "#191919", ink2: "#666666",
  good: "#0aac23", warning: "#fbb315", critical: "#dc3c3d", margin: "#fff1c9",
  seq: ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"],
};
const SERIES = [C.s1, C.s2, C.s3, C.s4, C.s5, C.s6, C.s7, C.s8];

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fmt(v, d = 3) {
  if (v === null || v === undefined || Number.isNaN(v)) return "-";
  if (typeof v !== "number") return String(v);
  const a = Math.abs(v);
  if (a !== 0 && (a < 0.001 || a >= 1e6)) return v.toExponential(2);
  return v.toLocaleString("ko-KR", { maximumFractionDigits: d });
}
function niceTicks(lo, hi, n = 5) {
  if (!(hi > lo)) { hi = lo + 1; }
  const span = hi - lo, step0 = span / n, mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= n) || 10 * mag;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-12; v += step) out.push(+v.toFixed(12));
  return out;
}
function scale(d0, d1, r0, r1) {
  const k = (r1 - r0) / ((d1 - d0) || 1);
  return (v) => r0 + (v - d0) * k;
}
function tipAttr(html) { return ` data-tip="${esc(html)}"`; }

/* global tooltip: any element with data-tip */
document.addEventListener("mousemove", (e) => {
  const t = document.getElementById("tooltip");
  const el = e.target.closest && e.target.closest("[data-tip]");
  if (!el) { t.style.display = "none"; return; }
  t.innerHTML = el.getAttribute("data-tip");
  t.style.display = "block";
  const x = Math.min(e.clientX + 14, window.innerWidth - t.offsetWidth - 8);
  const y = Math.min(e.clientY + 14, window.innerHeight - t.offsetHeight - 8);
  t.style.left = x + "px"; t.style.top = y + "px";
});

function legend(items) {
  return `<div class="legend">${items.map((i) =>
    `<span><i class="${i.line ? "line" : ""}" style="background:${i.color}"></i>${esc(i.label)}</span>`).join("")}</div>`;
}

/* Horizontal bars: items [{label, value, tip, sub}] */
function hbar(el, items, opts = {}) {
  if (!items.length) { el.innerHTML = `<div class="empty">데이터 없음</div>`; return; }
  const W = el.clientWidth || 600, labelW = opts.labelW || 150, valW = opts.valW || 130, rowH = 22, bar = 14;
  const H = items.length * rowH + 24;
  const max = Math.max(...items.map((d) => d.value), 1e-12);
  const x = scale(0, max, labelW, W - valW);
  let s = `<svg width="${W}" height="${H}" role="img" aria-label="${esc(opts.title || "막대 차트")}">`;
  niceTicks(0, max, 4).forEach((t) => {
    s += `<line x1="${x(t)}" x2="${x(t)}" y1="0" y2="${H - 20}" stroke="${C.grid}"/>`;
    s += `<text x="${x(t)}" y="${H - 6}" text-anchor="middle">${fmt(t, 2)}</text>`;
  });
  items.forEach((d, i) => {
    const y = i * rowH + (rowH - bar) / 2;
    const w = Math.max(x(d.value) - labelW, 1);
    const col = d.color || opts.color || C.s1;
    s += `<g${tipAttr(d.tip || `${d.label}: ${fmt(d.value)}`)} style="cursor:${opts.onClick ? "pointer" : "default"}" data-i="${i}">`;
    s += `<rect x="0" y="${i * rowH}" width="${W}" height="${rowH}" fill="transparent"/>`;
    s += `<text class="label-strong" x="${labelW - 8}" y="${y + bar - 3}" text-anchor="end">${esc(d.label)}</text>`;
    s += `<rect x="${labelW}" y="${y}" width="${w}" height="${bar}" rx="3" fill="${col}"/>`;
    s += `<text x="${labelW + w + 6}" y="${y + bar - 3}">${fmt(d.value, 3)}${d.sub ? " · " + esc(d.sub) : ""}</text></g>`;
  });
  s += `<line x1="${labelW}" x2="${labelW}" y1="0" y2="${H - 20}" stroke="${C.axis}"/></svg>`;
  el.innerHTML = s;
  if (opts.onClick) el.querySelectorAll("g[data-i]").forEach((g) => g.addEventListener("click", () => opts.onClick(items[+g.dataset.i])));
}

/* Distribution: good vs grade density on fixed (unequal) bins, with limits and margin zone */
function histCompare(el, dist) {
  if (!dist) { el.innerHTML = `<div class="empty">S2 결과가 없어 분포를 표시할 수 없습니다.</div>`; return; }
  const W = el.clientWidth || 640, H = 240, L = 48, R = 12, T = 10, B = 34;
  const e = dist.edges;
  const groups = [dist.good_grade, dist.grade];
  const dens = {};
  let ymax = 0;
  groups.forEach((g) => {
    const cnt = dist.counts[g] || [];
    const tot = cnt.reduce((a, b) => a + b, 0) || 1;
    dens[g] = [];
    for (let i = 1; i < e.length; i++) {
      const w = e[i] - e[i - 1] || 1e-9;
      const d = (cnt[i] || 0) / tot / w;
      dens[g].push({ lo: e[i - 1], hi: e[i], d, n: cnt[i] || 0, share: (cnt[i] || 0) / tot });
      ymax = Math.max(ymax, d);
    }
    dens[g].under = (cnt[0] || 0) / tot; dens[g].over = (cnt[e.length] || 0) / tot;
  });
  const x = scale(e[0], e[e.length - 1], L, W - R), y = scale(0, ymax * 1.08 || 1, H - B, T);
  let s = `<svg width="${W}" height="${H}" role="img" aria-label="분포 비교">`;
  const k = dist.k_sigma || 2, sd = dist.sigma_good;
  if (sd && dist.lower !== null && dist.lower !== undefined) {
    s += `<rect x="${x(dist.lower)}" y="${T}" width="${Math.max(x(dist.lower + k * sd) - x(dist.lower), 0)}" height="${H - B - T}" fill="${C.margin}"/>`;
  }
  if (sd && dist.upper !== null && dist.upper !== undefined) {
    s += `<rect x="${x(dist.upper - k * sd)}" y="${T}" width="${Math.max(x(dist.upper) - x(dist.upper - k * sd), 0)}" height="${H - B - T}" fill="${C.margin}"/>`;
  }
  niceTicks(0, ymax, 4).forEach((t) => { s += `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}" stroke="${C.grid}"/><text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${fmt(t, 2)}</text>`; });
  niceTicks(e[0], e[e.length - 1], 6).forEach((t) => { s += `<text x="${x(t)}" y="${H - B + 16}" text-anchor="middle">${fmt(t, 2)}</text>`; });
  s += `<line x1="${L}" x2="${W - R}" y1="${H - B}" y2="${H - B}" stroke="${C.axis}"/>`;
  [[dist.good_grade, C.s1, "정상"], [dist.grade, C.s2, dist.grade]].forEach(([g, col]) => {
    let p = "";
    dens[g].forEach((b, i) => { p += `${i ? "L" : "M"}${x(b.lo)},${y(b.d)}L${x(b.hi)},${y(b.d)}`; });
    s += `<path d="${p}" fill="none" stroke="${col}" stroke-width="2" stroke-linejoin="round"/>`;
  });
  dens[dist.grade].forEach((b, i) => {
    const gb = dens[dist.good_grade][i];
    s += `<rect x="${x(b.lo)}" y="${T}" width="${Math.max(x(b.hi) - x(b.lo), 1)}" height="${H - B - T}" fill="transparent"${tipAttr(
      `구간 ${fmt(b.lo, 3)} ~ ${fmt(b.hi, 3)}<br>정상: ${fmt(gb.share * 100, 2)}% (${gb.n})<br>${esc(dist.grade)}: ${fmt(b.share * 100, 2)}% (${b.n})`)}/>`;
  });
  [["하한", dist.lower], ["상한", dist.upper]].forEach(([lab, v]) => {
    if (v === null || v === undefined || v < e[0] || v > e[e.length - 1]) return;
    s += `<line x1="${x(v)}" x2="${x(v)}" y1="${T}" y2="${H - B}" stroke="${C.ink}" stroke-dasharray="4 3"/><text class="label-strong" x="${x(v) + 4}" y="${T + 12}">${lab}</text>`;
  });
  s += `<text x="${L}" y="${H - 2}">밀도(비율/구간폭) · 범위 밖: 정상 ${fmt((dens[dist.good_grade].under + dens[dist.good_grade].over) * 100, 2)}%, ${esc(dist.grade)} ${fmt((dens[dist.grade].under + dens[dist.grade].over) * 100, 2)}%</text></svg>`;
  el.innerHTML = legend([{ label: `정상(${dist.good_grade})`, color: C.s1, line: true }, { label: dist.grade, color: C.s2, line: true },
    { label: `마지널 구간 (기준선 ±${k}σ)`, color: C.margin }]) + s;
}

/* Per-unit effect over time with 95% interval */
function trendChart(el, pts) {
  if (!pts || !pts.length) { el.innerHTML = `<div class="empty">S2 결과가 없어 추이를 표시할 수 없습니다.</div>`; return; }
  const W = el.clientWidth || 640, H = 200, L = 48, R = 12, T = 10, B = 28;
  const clip = (v) => Math.max(-1, Math.min(1, v));
  pts = pts.map((p) => ({ ...p, lo: clip(p.effect - 1.96 * p.se), hi: clip(p.effect + 1.96 * p.se) }));
  const lo = Math.min(0, ...pts.map((p) => p.lo)), hi = Math.max(0, ...pts.map((p) => p.hi));
  const x = scale(0, Math.max(pts.length - 1, 1), L + 8, W - R - 8), y = scale(lo, hi, H - B, T);
  let s = `<svg width="${W}" height="${H}" role="img" aria-label="tray별 효과 추이">`;
  niceTicks(lo, hi, 4).forEach((t) => { s += `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}" stroke="${C.grid}"/><text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${fmt(t, 2)}</text>`; });
  s += `<line x1="${L}" x2="${W - R}" y1="${y(0)}" y2="${y(0)}" stroke="${C.axis}"/>`;
  pts.forEach((p, i) => {
    s += `<g${tipAttr(`${esc(p.tray_id)} (${esc(p.unit_time)})<br>효과 δ ${fmt(p.effect)} ± ${fmt(1.96 * p.se)}<br>n ${p.n}`)}>`;
    s += `<line x1="${x(i)}" x2="${x(i)}" y1="${y(p.lo)}" y2="${y(p.hi)}" stroke="${C.s1}" stroke-opacity=".45" stroke-width="2"/>`;
    s += `<circle cx="${x(i)}" cy="${y(p.effect)}" r="4" fill="${C.s1}" stroke="#fff" stroke-width="2"/><rect x="${x(i) - 8}" y="${T}" width="16" height="${H - B - T}" fill="transparent"/></g>`;
  });
  s += `<text x="${L}" y="${H - 6}">tray 순서(시간순) · 효과크기 δ = 2·AUC − 1, 막대 = 95% 구간</text></svg>`;
  el.innerHTML = s;
}

/* Sweet spot, 1-D: value/target per targeted grade over threshold position */
function curves1D(el, res, targets) {
  const W = el.clientWidth || 720, H = 300, L = 52, R = 16, T = 12, B = 40;
  const tg = targets.filter((t) => res.curves.some((c) => c.grade_code === t.group_grade && c.metric === t.type));
  if (!tg.length) { el.innerHTML = `<div class="empty">이 시나리오에 해당하는 목표가 없습니다.</div>`; return; }
  const series = tg.map((t, i) => {
    const pts = res.curves.filter((c) => c.grade_code === t.group_grade && c.metric === t.type).sort((a, b) => a.t1 - b.t1)
      .map((c) => ({ t: c.t1, r: c.value / t.value, v: c.value }));
    return { t, pts, color: SERIES[i % SERIES.length] };
  });
  const ts = series[0].pts.map((p) => p.t);
  const ymax = Math.max(1.2, ...series.flatMap((s) => s.pts.map((p) => p.r))) * 1.05;
  const x = scale(Math.min(...ts), Math.max(...ts), L, W - R), y = scale(0, ymax, H - B, T);
  let s = `<svg width="${W}" height="${H}" role="img" aria-label="목표 대비 판정량 곡선">`;
  (res.region || []).forEach(([a, b]) => { s += `<rect x="${x(a)}" y="${T}" width="${Math.max(x(b) - x(a), 2)}" height="${H - B - T}" fill="${C.good}" fill-opacity=".14"/>`; });
  niceTicks(0, ymax, 5).forEach((t) => { s += `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}" stroke="${C.grid}"/><text x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${fmt(t, 2)}</text>`; });
  niceTicks(Math.min(...ts), Math.max(...ts), 6).forEach((t) => { s += `<text x="${x(t)}" y="${H - B + 16}" text-anchor="middle">${fmt(t, 2)}</text>`; });
  s += `<line x1="${L}" x2="${W - R}" y1="${y(1)}" y2="${y(1)}" stroke="${C.ink}" stroke-dasharray="5 4"/><text class="label-strong" x="${W - R}" y="${y(1) - 6}" text-anchor="end">목표선</text>`;
  s += `<line x1="${L}" x2="${W - R}" y1="${H - B}" y2="${H - B}" stroke="${C.axis}"/>`;
  series.forEach((sr) => {
    s += `<path d="${sr.pts.map((p, i) => `${i ? "L" : "M"}${x(p.t)},${y(p.r)}`).join("")}" fill="none" stroke="${sr.color}" stroke-width="2" stroke-linejoin="round"/>`;
  });
  if (res.best && res.best.t1 !== undefined) {
    const bx = x(res.best.t1);
    s += `<line x1="${bx}" x2="${bx}" y1="${T}" y2="${H - B}" stroke="${C.ink}" stroke-width="2"/><text class="label-strong" x="${bx + 4}" y="${T + 12}">${res.feasible ? "권장점" : "최소 위반점"}</text>`;
  }
  ts.forEach((t) => {
    const rows = series.map((sr) => { const p = sr.pts.find((q) => q.t === t); return `${esc(sr.t.group_grade)} ${sr.t.type}: ${fmt(p.v, 4)} (목표의 ${fmt(p.r * 100, 1)}%)`; });
    s += `<rect x="${x(t) - 4}" y="${T}" width="8" height="${H - B - T}" fill="transparent"${tipAttr(`기준선 위치 ${fmt(t, 3)}<br>${rows.join("<br>")}`)}/>`;
  });
  s += `<text x="${L}" y="${H - 4}">x: 정규화된 기준선 위치 (0 = 현행, 1 = 가장 엄격) · y: 판정량 ÷ 목표치 (1 이하 = 달성)</text></svg>`;
  el.innerHTML = legend(series.map((sr) => ({ label: `${sr.t.group_grade} ${sr.t.type === "ratio" ? "비율" : "egg당 개수"} ÷ 목표 ${sr.t.value}`, color: sr.color, line: true }))
    .concat([{ label: "실현 가능 영역", color: "rgba(10,172,35,.25)" }])) + s;
}

/* Sweet spot, 2-D: feasibility map over (t1, t2) */
function heat2D(el, res, targets) {
  const W = Math.min(el.clientWidth || 560, 560), H = W, L = 56, B = 44, T = 10, R = 10;
  const pts = {};
  res.curves.forEach((c) => {
    const k = c.t1 + "|" + c.t2;
    (pts[k] = pts[k] || { t1: c.t1, t2: c.t2, vals: {} }).vals[c.grade_code + "|" + c.metric] = c.value;
  });
  const cells = Object.values(pts);
  const t1s = [...new Set(cells.map((c) => c.t1))].sort((a, b) => a - b);
  const t2s = [...new Set(cells.map((c) => c.t2))].sort((a, b) => a - b);
  cells.forEach((c) => {
    c.viol = targets.reduce((acc, t) => { const v = c.vals[t.group_grade + "|" + t.type]; return v === undefined ? acc : acc + Math.max(0, v / t.value - 1); }, 0);
  });
  const vmax = Math.max(...cells.map((c) => c.viol), 1e-9);
  const cw = (W - L - R) / t1s.length, ch = (H - T - B) / t2s.length;
  let s = `<svg width="${W}" height="${H}" role="img" aria-label="2차원 실현 가능 영역">`;
  cells.forEach((c) => {
    const i = t1s.indexOf(c.t1), j = t2s.indexOf(c.t2);
    const col = c.viol === 0 ? C.good : C.seq[Math.min(C.seq.length - 1, Math.floor((c.viol / vmax) * (C.seq.length - 1)))];
    const op = c.viol === 0 ? 0.55 : 1;
    const rows = targets.map((t) => `${esc(t.group_grade)} ${t.type}: ${fmt(c.vals[t.group_grade + "|" + t.type], 4)} / 목표 ${t.value}`);
    s += `<rect x="${L + i * cw + 1}" y="${H - B - (j + 1) * ch + 1}" width="${cw - 2}" height="${ch - 2}" rx="2" fill="${col}" fill-opacity="${op}"${tipAttr(
      `${esc(res.checks[0] || "t1")} ${fmt(c.t1, 2)}, ${esc(res.checks[1] || "t2")} ${fmt(c.t2, 2)}<br>${c.viol === 0 ? "모든 목표 달성" : "목표 초과 합 " + fmt(c.viol, 3)}<br>${rows.join("<br>")}`)}/>`;
  });
  if (res.best) {
    const i = t1s.indexOf(res.best.t1), j = t2s.indexOf(res.best.t2);
    s += `<circle cx="${L + (i + 0.5) * cw}" cy="${H - B - (j + 0.5) * ch}" r="${Math.max(Math.min(cw, ch) / 2, 5)}" fill="none" stroke="${C.ink}" stroke-width="2"/>`;
  }
  [0, 0.5, 1].forEach((t) => {
    s += `<text x="${L + t * (W - L - R)}" y="${H - B + 16}" text-anchor="middle">${fmt(t, 2)}</text>`;
    s += `<text x="${L - 6}" y="${H - B - t * (H - T - B) + 4}" text-anchor="end">${fmt(t, 2)}</text>`;
  });
  s += `<text x="${L + (W - L - R) / 2}" y="${H - 8}" text-anchor="middle">${esc(res.checks[0] || "check 1")} 기준선 위치</text>`;
  s += `<text transform="translate(14 ${T + (H - T - B) / 2}) rotate(-90)" text-anchor="middle">${esc(res.checks[1] || "check 2")} 기준선 위치</text></svg>`;
  el.innerHTML = legend([{ label: "모든 목표 달성", color: "rgba(10,172,35,.55)" }, { label: "목표 초과 (진할수록 초과량 큼)", color: C.seq[4] },
    { label: res.feasible ? "권장점 (원)" : "최소 위반점 (원)", color: C.ink }]) + s;
}
