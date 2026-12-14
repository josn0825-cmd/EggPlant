/* SVG charts for the dark console theme. No external libraries.
   Palette validated (dark surface #141821): teal / coral / violet / amber. */
"use strict";

let C = {};
function hex2rgb(h) { h = h.trim().replace("#", ""); if (h.length === 3) h = h.split("").map((c) => c + c).join(""); const n = parseInt(h, 16); return [n >> 16 & 255, n >> 8 & 255, n & 255]; }
function mixHex(a, b, t) { const x = hex2rgb(a), y = hex2rgb(b); return "#" + x.map((v, i) => Math.round(v + (y[i] - v) * t).toString(16).padStart(2, "0")).join(""); }
function refreshTheme() {
  const cs = getComputedStyle(document.documentElement), v = (k) => cs.getPropertyValue(k).trim();
  const panel = v("--panel"), hi = v("--hi"), lo = v("--lo");
  const ramp = (c) => [0.10, 0.22, 0.36, 0.52, 0.68, 0.84, 1].map((t) => mixHex(panel, c, t));
  C = { teal: hi, tealHi: v("--hi-ink"), coral: lo, coralHi: v("--lo-ink"), violet: v("--s3"), amber: v("--s4"), amberHi: v("--s4-ink"),
    grid: v("--line"), axis: v("--line-2"), ink: v("--ink"), ink2: v("--ink-2"), ink3: v("--ink-3"), margin: v("--zone"), panel,
    tealRamp: ramp(hi), coralRamp: ramp(lo), empty: v("--neutral-bg") };
}
refreshTheme();

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fmt(v, d = 3) {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  if (typeof v !== "number") return String(v);
  const a = Math.abs(v);
  if (a !== 0 && (a < 0.001 || a >= 1e6)) return v.toExponential(1);
  return v.toLocaleString("en-US", { maximumFractionDigits: d });
}
function niceTicks(lo, hi, n = 5) {
  if (!(hi > lo)) hi = lo + 1;
  const span = hi - lo, step0 = span / n, mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= n) || 10 * mag;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-12; v += step) out.push(+v.toFixed(12));
  return out;
}
function scale(d0, d1, r0, r1) { const k = (r1 - r0) / ((d1 - d0) || 1); return (v) => r0 + (v - d0) * k; }
function tip(html) { return ` data-tip="${esc(html)}"`; }
function legend(items) {
  return `<div class="legend">${items.map((i) => `<span><i class="${i.line ? "ln" : ""}" style="background:${i.color}"></i>${esc(i.label)}</span>`).join("")}</div>`;
}

document.addEventListener("mousemove", (e) => {
  const t = document.getElementById("tooltip");
  const el = e.target.closest && e.target.closest("[data-tip]");
  if (!el) { t.style.display = "none"; return; }
  t.innerHTML = el.getAttribute("data-tip");
  t.style.display = "block";
  t.style.left = Math.min(e.clientX + 16, innerWidth - t.offsetWidth - 10) + "px";
  t.style.top = Math.min(e.clientY + 16, innerHeight - t.offsetHeight - 10) + "px";
});

/* progress ring */
function ring(pct, label, sub) {
  const r = 64, c = 2 * Math.PI * r, p = Math.max(0, Math.min(1, pct || 0));
  return `<div class="ring"><svg width="150" height="150" viewBox="0 0 150 150"><defs><linearGradient id="rg" x1="0" x2="1"><stop offset="0" stop-color="${C.teal}"/><stop offset="1" stop-color="${C.tealHi}"/></linearGradient></defs>
    <circle cx="75" cy="75" r="${r}" fill="none" stroke="${C.empty}" stroke-width="10"/>
    <circle cx="75" cy="75" r="${r}" fill="none" stroke="url(#rg)" stroke-width="10" stroke-linecap="round" stroke-dasharray="${c * p} ${c}" transform="rotate(-90 75 75)"/></svg>
    <div class="c"><div><b>${esc(label)}</b><span>${esc(sub)}</span></div></div></div>`;
}

/* signal map: grades (rows) x checks (cols), cell = score */
function signalMap(el, cells, grades, checks, onClick) {
  if (!grades.length || !checks.length) { el.innerHTML = `<div class="empty">신호 없음</div>`; return; }
  const W = el.clientWidth || 800, L = 64, T = 8, B = 70;
  const cw = Math.max(14, (W - L) / checks.length), ch = Math.min(31, Math.max(18, cw * 0.9));
  const H = T + grades.length * ch + B;
  const max = Math.max(...cells.map((c) => c.score), 1e-9);
  const map = new Map(cells.map((c) => [c.g + "|" + c.c, c]));
  let s = `<svg width="${W}" height="${H}" role="img" aria-label="신호 맵">`;
  grades.forEach((g, i) => { s += `<text x="${L - 10}" y="${T + i * ch + ch / 2 + 4}" text-anchor="end">${esc(g)}</text>`; });
  checks.forEach((c, j) => {
    const x = L + j * cw + cw / 2;
    s += `<text transform="translate(${x + 3} ${T + grades.length * ch + 10}) rotate(55)" text-anchor="start">${esc(c.replace("check_", ""))}</text>`;
  });
  grades.forEach((g, i) => checks.forEach((c, j) => {
    const d = map.get(g + "|" + c);
    const x = L + j * cw + 1.5, y = T + i * ch + 1.5;
    if (!d || d.score <= 0) { s += `<rect x="${x}" y="${y}" width="${cw - 3}" height="${ch - 3}" rx="4" fill="${C.empty}" fill-opacity=".6"/>`; return; }
    const ramp = d.dir < 0 ? C.coralRamp : C.tealRamp;
    const col = ramp[Math.min(ramp.length - 1, 1 + Math.floor((d.score / max) * (ramp.length - 2)))];
    s += `<rect class="cell" data-g="${esc(g)}" data-c="${esc(c)}" x="${x}" y="${y}" width="${cw - 3}" height="${ch - 3}" rx="4" fill="${col}" style="cursor:pointer"${tip(
      `<b>${esc(g)} × ${esc(c)}</b><br>score ${fmt(d.score)} · ${d.dir < 0 ? "등급군 낮음" : "등급군 높음"}<br>${esc(d.case || "")}`)}/>`;
  }));
  el.innerHTML = s + "</svg>";
  if (onClick) el.querySelectorAll("rect.cell").forEach((r) => r.addEventListener("click", () => onClick(r.dataset.g, r.dataset.c)));
}

/* distribution: good vs grade density with limits and margin zone */
function histCompare(el, dist) {
  if (!dist) { el.innerHTML = `<div class="empty">분포 데이터 없음</div>`; return; }
  const W = el.clientWidth || 640, H = 250, L = 44, R = 10, T = 14, B = 28;
  const e = dist.edges, groups = [dist.good_grade, dist.grade], dens = {};
  let ymax = 0;
  groups.forEach((g) => {
    const cnt = dist.counts[g] || [], tot = cnt.reduce((a, b) => a + b, 0) || 1;
    dens[g] = [];
    for (let i = 1; i < e.length; i++) {
      const w = e[i] - e[i - 1] || 1e-9, d = (cnt[i] || 0) / tot / w;
      dens[g].push({ lo: e[i - 1], hi: e[i], d, n: cnt[i] || 0, share: (cnt[i] || 0) / tot });
      ymax = Math.max(ymax, d);
    }
  });
  const x = scale(e[0], e[e.length - 1], L, W - R), y = scale(0, ymax * 1.1 || 1, H - B, T);
  const k = dist.k_sigma || 2, sd = dist.sigma_good;
  let s = `<svg width="${W}" height="${H}" role="img" aria-label="분포 비교"><defs>
    <linearGradient id="ga" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${C.teal}" stop-opacity=".45"/><stop offset="1" stop-color="${C.teal}" stop-opacity="0"/></linearGradient>
    <linearGradient id="gb" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${C.coral}" stop-opacity=".45"/><stop offset="1" stop-color="${C.coral}" stop-opacity="0"/></linearGradient></defs>`;
  const zone = (a, b) => { const lo = Math.max(Math.min(a, b), e[0]), hi = Math.min(Math.max(a, b), e[e.length - 1]); if (hi > lo) s += `<rect x="${x(lo)}" y="${T}" width="${x(hi) - x(lo)}" height="${H - B - T}" fill="${C.margin}"/>`; };
  if (sd && dist.lower != null) zone(dist.lower, dist.lower + k * sd);
  if (sd && dist.upper != null) zone(dist.upper - k * sd, dist.upper);
  niceTicks(0, ymax, 4).forEach((t) => { s += `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}" stroke="${C.grid}"/><text x="${L - 8}" y="${y(t) + 4}" text-anchor="end">${fmt(t, 2)}</text>`; });
  niceTicks(e[0], e[e.length - 1], 6).forEach((t) => { s += `<text x="${x(t)}" y="${H - 8}" text-anchor="middle">${fmt(t, 2)}</text>`; });
  [[dist.good_grade, C.teal, "ga"], [dist.grade, C.coral, "gb"]].forEach(([g, col, gid]) => {
    let p = "";
    dens[g].forEach((b, i) => { p += `${i ? "L" : "M"}${x(b.lo)},${y(b.d)}L${x(b.hi)},${y(b.d)}`; });
    const last = dens[g][dens[g].length - 1], first = dens[g][0];
    s += `<path d="${p}L${x(last.hi)},${y(0)}L${x(first.lo)},${y(0)}Z" fill="url(#${gid})"/>`;
    s += `<path d="${p}" fill="none" stroke="${col}" stroke-width="2" stroke-linejoin="round"/>`;
  });
  dens[dist.grade].forEach((b, i) => {
    const gb = dens[dist.good_grade][i];
    s += `<rect x="${x(b.lo)}" y="${T}" width="${Math.max(x(b.hi) - x(b.lo), 1)}" height="${H - B - T}" fill="transparent"${tip(
      `${fmt(b.lo, 3)} ~ ${fmt(b.hi, 3)}<br>정상 ${fmt(gb.share * 100, 2)}%<br>${esc(dist.grade)} ${fmt(b.share * 100, 2)}%`)}/>`;
  });
  [["하한", dist.lower], ["상한", dist.upper]].forEach(([lab, v]) => {
    if (v == null || v < e[0] || v > e[e.length - 1]) return;
    s += `<line x1="${x(v)}" x2="${x(v)}" y1="${T}" y2="${H - B}" stroke="${C.amberHi}" stroke-dasharray="4 4" stroke-width="1.5"/><text class="lab" x="${x(v) + 6}" y="${T + 12}" style="fill:${C.amberHi}">${lab}</text>`;
  });
  el.innerHTML = legend([{ label: "정상", color: C.teal, line: true }, { label: dist.grade, color: C.coral, line: true }, { label: `마지널 ±${k}σ`, color: C.amberHi }]) + s + "</svg>";
}

/* effect over time (weekly or per unit): one path per layer + a single hover overlay */
function trendChart(el, pts) {
  if (!pts || !pts.length) { el.innerHTML = `<div class="empty">추이 데이터 없음</div>`; return; }
  const W = el.clientWidth || 640, H = 190, L = 44, R = 10, T = 10, B = 22;
  const cl = (v) => Math.max(-1, Math.min(1, v));
  const P = pts.map((p) => ({ ...p, lo: cl(p.effect - 1.96 * p.se), hi: cl(p.effect + 1.96 * p.se) }));
  const lo = Math.min(0, ...P.map((p) => p.lo)), hi = Math.max(0, ...P.map((p) => p.hi));
  const x = scale(0, Math.max(P.length - 1, 1), L + 8, W - R - 8), y = scale(lo, hi, H - B, T);
  let s = `<svg width="${W}" height="${H}" role="img" aria-label="효과 추이">`;
  niceTicks(lo, hi, 4).forEach((t) => { s += `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}" stroke="${C.grid}"/><text x="${L - 8}" y="${y(t) + 4}" text-anchor="end">${fmt(t, 2)}</text>`; });
  s += `<line x1="${L}" x2="${W - R}" y1="${y(0)}" y2="${y(0)}" stroke="${C.axis}"/>`;
  const bars = (sign, col) => { const d = P.map((p, i) => (sign(p) ? `M${x(i)},${y(p.lo)}V${y(p.hi)}` : "")).join(""); return d ? `<path d="${d}" stroke="${col}" stroke-opacity=".4" stroke-width="3" stroke-linecap="round"/>` : ""; };
  s += bars((p) => p.effect >= 0, C.teal) + bars((p) => p.effect < 0, C.coral);
  s += `<path d="${P.map((p, i) => `${i ? "L" : "M"}${x(i)},${y(p.effect)}`).join("")}" fill="none" stroke="${C.violet}" stroke-opacity=".5" stroke-width="1.5"/>`;
  const dots = (sign, col) => { const d = P.map((p, i) => (sign(p) ? `M${x(i) - 0.01},${y(p.effect)}h0.02` : "")).join(""); return d ? `<path d="${d}" stroke="${col}" stroke-width="9" stroke-linecap="round"/>` : ""; };
  s += dots((p) => p.effect >= 0, C.teal) + dots((p) => p.effect < 0, C.coral);
  s += `<circle class="hl" r="7" fill="none" stroke="${C.ink}" stroke-width="2" style="display:none"/>`;
  s += `<rect class="ov" x="${L}" y="${T}" width="${W - L - R}" height="${H - B - T}" fill="transparent" data-tip=""/>`;
  if (P.length > 1) s += `<text x="${L + 8}" y="${H - 4}">${esc(P[0].label || "")}</text><text x="${W - R - 8}" y="${H - 4}" text-anchor="end">${esc(P[P.length - 1].label || "")}</text>`;
  el.innerHTML = s + "</svg>";
  const ov = el.querySelector(".ov"), hl = el.querySelector(".hl"), box = el.querySelector("svg");
  ov.addEventListener("mousemove", (e) => {
    const px = e.clientX - box.getBoundingClientRect().left;
    const i = Math.max(0, Math.min(P.length - 1, Math.round((px - (L + 8)) / ((W - R - 8 - (L + 8)) / Math.max(P.length - 1, 1)))));
    const p = P[i];
    hl.setAttribute("cx", x(i)); hl.setAttribute("cy", y(p.effect)); hl.style.display = "";
    ov.setAttribute("data-tip", `${esc(p.label || "")}<br>δ ${fmt(p.effect)} ± ${fmt(1.96 * p.se)} · n ${p.n}`);
  });
  ov.addEventListener("mouseleave", () => { hl.style.display = "none"; });
}

/* sweet spot 1-D: value / target per targeted grade */
function curves1D(el, res, targets) {
  const W = el.clientWidth || 720, H = 320, L = 46, R = 16, T = 16, B = 30;
  const cols = [C.teal, C.coral, C.violet, C.amber];
  const tg = targets.filter((t) => res.curves.some((c) => c.grade_code === t.group_grade && c.metric === t.type));
  if (!tg.length) { el.innerHTML = `<div class="empty">목표를 입력하세요</div>`; return; }
  let ci = 0;
  const series = tg.map((t) => ({ t, color: t.hold ? C.ink3 : cols[ci++ % cols.length],
    pts: res.curves.filter((c) => c.grade_code === t.group_grade && c.metric === t.type).sort((a, b) => a.t1 - b.t1).map((c) => ({ t: c.t1, r: c.value / t.value, v: c.value })) }));
  const ts = series[0].pts.map((p) => p.t);
  const ymax = Math.max(1.3, ...series.flatMap((s) => s.pts.map((p) => p.r))) * 1.05;
  const x = scale(Math.min(...ts), Math.max(...ts), L, W - R), y = scale(0, ymax, H - B, T);
  let s = `<svg width="${W}" height="${H}" role="img" aria-label="목표 대비 곡선"><defs><linearGradient id="fz" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${C.tealHi}" stop-opacity=".18"/><stop offset="1" stop-color="${C.tealHi}" stop-opacity=".03"/></linearGradient></defs>`;
  (res.region || []).forEach(([a, b]) => { s += `<rect x="${x(a)}" y="${T}" width="${Math.max(x(b) - x(a), 3)}" height="${H - B - T}" fill="url(#fz)" stroke="${C.teal}" stroke-opacity=".35"/>`; });
  niceTicks(0, ymax, 5).forEach((t) => { s += `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}" stroke="${C.grid}"/><text x="${L - 8}" y="${y(t) + 4}" text-anchor="end">${fmt(t, 2)}</text>`; });
  niceTicks(Math.min(...ts), Math.max(...ts), 6).forEach((t) => { s += `<text x="${x(t)}" y="${H - 8}" text-anchor="middle">${fmt(t, 2)}</text>`; });
  s += `<line x1="${L}" x2="${W - R}" y1="${y(1)}" y2="${y(1)}" stroke="${C.amberHi}" stroke-dasharray="5 5" stroke-width="1.5"/><text class="lab" x="${W - R}" y="${y(1) - 8}" text-anchor="end" style="fill:${C.amberHi}">목표</text>`;
  series.forEach((sr) => { s += `<path d="${sr.pts.map((p, i) => `${i ? "L" : "M"}${x(p.t)},${y(p.r)}`).join("")}" fill="none" stroke="${sr.color}" stroke-width="${sr.t.hold ? 1.2 : 2.5}" ${sr.t.hold ? 'stroke-dasharray="3 3" stroke-opacity=".7"' : ""} stroke-linejoin="round"/>`; });
  if (res.best && res.best.t1 != null) {
    const bx = x(res.best.t1);
    s += `<line x1="${bx}" x2="${bx}" y1="${T}" y2="${H - B}" stroke="${C.ink}" stroke-width="1.5"/>`;
    series.forEach((sr) => { const p = sr.pts.find((q) => q.t === res.best.t1); if (p) s += `<circle cx="${bx}" cy="${y(p.r)}" r="5" fill="${sr.color}" stroke="${C.panel}" stroke-width="2"/>`; });
    s += `<text class="lab" x="${bx + 8}" y="${T + 14}">${res.feasible ? "권장점" : "최소 위반"}</text>`;
  }
  ts.forEach((t) => {
    const rows = series.map((sr) => { const p = sr.pts.find((q) => q.t === t); return `${esc(sr.t.group_grade)} ${fmt(p.v, 4)} (${fmt(p.r * 100, 0)}%)`; });
    s += `<rect x="${x(t) - 5}" y="${T}" width="10" height="${H - B - T}" fill="transparent"${tip(`기준선 ${fmt(t, 3)}<br>${rows.join("<br>")}`)}/>`;
  });
  const nh = series.filter((sr) => sr.t.hold).length, NH = res.hold_total ?? nh;
  el.innerHTML = legend(series.filter((sr) => !sr.t.hold).map((sr) => ({ label: `${sr.t.group_grade} ÷ 목표`, color: sr.color, line: true }))
    .concat(nh ? [{ label: `현상 유지 중 상승 상위 ${nh}개 ÷ 현행 (유지 ${NH}개)`, color: C.ink3, line: true }] : []).concat([{ label: "달성 구간", color: C.tealRamp[2] }])) + s + "</svg>";
}

/* sweet spot 2-D feasibility map */
function heat2D(el, res, targets) {
  const W = Math.min(el.clientWidth || 600, 600), L = 50, B = 40, T = 8, R = 8, H = W - 40;
  const pts = {};
  res.curves.forEach((c) => { const k = c.t1 + "|" + c.t2; (pts[k] = pts[k] || { t1: c.t1, t2: c.t2, v: {} }).v[c.grade_code + "|" + c.metric] = c.value; });
  const cells = Object.values(pts);
  const t1s = [...new Set(cells.map((c) => c.t1))].sort((a, b) => a - b), t2s = [...new Set(cells.map((c) => c.t2))].sort((a, b) => a - b);
  cells.forEach((c) => { c.viol = targets.reduce((a, t) => { const v = c.v[t.group_grade + "|" + t.type]; return v === undefined ? a : a + Math.max(0, v / t.value - 1); }, 0); });
  if (res.point_viol) { const pv = new Map(res.point_viol.map(([a, b, v]) => [a + "|" + b, v])); cells.forEach((c) => { const v = pv.get(c.t1 + "|" + c.t2); if (v !== undefined) c.viol = v; }); }
  targets = targets.filter((t) => cells.some((c) => c.v[t.group_grade + "|" + t.type] !== undefined));
  const vmax = Math.max(...cells.map((c) => c.viol), 1e-9), cw = (W - L - R) / t1s.length, ch = (H - T - B) / t2s.length;
  let s = `<svg width="${W}" height="${H}" role="img" aria-label="2차원 달성 영역">`;
  cells.forEach((c) => {
    const i = t1s.indexOf(c.t1), j = t2s.indexOf(c.t2);
    const col = c.viol === 0 ? C.tealRamp[5] : C.coralRamp[Math.min(6, 1 + Math.floor((c.viol / vmax) * 5))];
    const rows = targets.map((t) => `${esc(t.group_grade)} ${fmt(c.v[t.group_grade + "|" + t.type], 4)} / ${t.value}`);
    s += `<rect x="${L + i * cw + 1}" y="${H - B - (j + 1) * ch + 1}" width="${cw - 2}" height="${ch - 2}" rx="3" fill="${col}" fill-opacity="${c.viol === 0 ? 0.85 : 0.9}"${tip(
      `${fmt(c.t1, 2)}, ${fmt(c.t2, 2)}<br>${c.viol === 0 ? "모든 목표 달성" : "초과 " + fmt(c.viol, 3)}<br>${rows.join("<br>")}`)}/>`;
  });
  if (res.best) {
    const i = t1s.indexOf(res.best.t1), j = t2s.indexOf(res.best.t2);
    s += `<circle cx="${L + (i + .5) * cw}" cy="${H - B - (j + .5) * ch}" r="${Math.max(Math.min(cw, ch) * .7, 6)}" fill="none" stroke="${C.ink}" stroke-width="2.5"/>`;
  }
  [0, .5, 1].forEach((t) => {
    s += `<text x="${L + t * (W - L - R)}" y="${H - B + 16}" text-anchor="middle">${fmt(t, 1)}</text><text x="${L - 8}" y="${H - B - t * (H - T - B) + 4}" text-anchor="end">${fmt(t, 1)}</text>`;
  });
  s += `<text class="lab" x="${L + (W - L - R) / 2}" y="${H - 4}" text-anchor="middle">${esc(res.checks[0] || "")}</text>`;
  s += `<text class="lab" transform="translate(12 ${T + (H - T - B) / 2}) rotate(-90)" text-anchor="middle">${esc(res.checks[1] || "")}</text>`;
  el.innerHTML = legend([{ label: "모든 목표 달성", color: C.tealRamp[5] }, { label: "목표 초과 (진할수록 큼)", color: C.coralRamp[5] }, { label: res.feasible ? "권장점" : "최소 위반", color: C.ink }]) + s + "</svg>";
}
