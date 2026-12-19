/* The reference card of a grade, the same content in three places:
   - a dock on the right of every sheet that follows the grade in view (or stays on a pinned one),
   - a short card when the pointer rests on a grade name,
   - a sheet of its own that can be opened in a second window and follows the main one.
   What is already settled about a grade (gate items, limits, where and when it occurs, earlier
   decisions) is what a new monitoring item has to be judged against. */
"use strict";

const GC = { info: {}, grade: null, pin: null, mon: null, open: null, peekT: null, peekG: null };
const gcLS = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { /* storage is optional */ } return null; };
const gcPc = (v, d) => (v == null || !isFinite(v) ? "–" : (v * 100).toFixed(d != null ? d : v < 0.01 ? 2 : v < 0.1 ? 1 : 0) + "%");

async function gcInfo(g) {
  if (!GC.info[g]) {
    try { GC.info[g] = await api.get("/api/grade_info?grade=" + encodeURIComponent(g)); }
    catch (e) { GC.info[g] = { grade: g, gates: [], alike: [], rate: [], weeks: [], card: {} }; }
  }
  return GC.info[g];
}
async function gcMon() {
  if (typeof MON !== "undefined" && MON.data) return MON.data;
  if (!GC.mon) { try { GC.mon = await api.get("/api/monitor"); } catch (e) { GC.mon = { rows: [], decisions: {} }; } }
  return GC.mon;
}

/* ---- small pictures ---- */
function gcEgg(info, cells, size, col, levels) {          // cells: indexes that are lit, or (levels) 0..9 per masked cell
  const N = info.cells, mask = info.mask;
  if (!N || !mask || !mask.length) return "";
  const c = size / N, lit = levels ? null : new Set(cells);
  let s = "";
  mask.forEach((m, i) => {
    const x = (m % N) * c, y = Math.floor(m / N) * c, on = levels ? cells[i] : lit.has(m) ? 9 : 0;
    s += `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${(c + 0.15).toFixed(2)}" height="${(c + 0.15).toFixed(2)}" fill="${on ? col : "var(--gc-cell)"}"${on && levels ? ` fill-opacity="${(0.25 + on / 12).toFixed(2)}"` : ""}/>`;
  });
  return `<svg class="gcegg" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">${s}</svg>`;
}
function gcShape(sh, w, h) {                               // good against the grade, with the limits
  if (!sh) return "";
  const n = sh.good.length, x = (i) => (sh.x ? sh.x[i] : (i + 0.5) / n) * w, y = (v) => h - 3 - v * (h - 7);
  const line = (a) => a.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const lim = (L) => (L == null || L < sh.x0 || L > sh.x1 ? "" : `<line x1="${((L - sh.x0) / (sh.x1 - sh.x0) * w).toFixed(1)}" x2="${((L - sh.x0) / (sh.x1 - sh.x0) * w).toFixed(1)}" y1="1" y2="${h - 2}" stroke="var(--ink)" stroke-dasharray="3 2"/>`);
  return `<svg class="gcshape" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><polygon points="0,${h - 3} ${line(sh.grade)} ${w},${h - 3}" fill="var(--lo-bg)"/>
    <polyline points="${line(sh.good)}" fill="none" stroke="var(--hi)" stroke-width="1.5"/><polyline points="${line(sh.grade)}" fill="none" stroke="var(--lo)" stroke-width="1.5"/>
    ${lim(sh.lower)}${lim(sh.upper)}<line x1="0" x2="${w}" y1="${h - 2.5}" y2="${h - 2.5}" stroke="var(--line-2)"/></svg>`;
}
/* weekly share of the grade: the line is every tray, the band the middle half of the sample eggs */
function gcTrend(info, w, h, weeks) {
  let wk = info.weeks || [], r = info.rate || [];
  if (wk.length < 2) return `<div class="gcnone">추이를 그릴 주가 부족합니다</div>`;
  if (weeks && wk.length > weeks) { wk = wk.slice(-weeks); r = r.slice(-weeks); }
  const band = new Map(((info.card || {}).band || []).map((b) => [b[0], b]));
  const top = Math.max(1e-9, ...r, ...wk.map((k) => (band.get(k) ? band.get(k)[3] : 0))) * 1.08;
  const pl = 38, pr = 8, pb = 17, pt = 6, x = (i) => pl + i / (wk.length - 1) * (w - pl - pr), y = (v) => h - pb - Math.min(v, top) / top * (h - pb - pt);
  const dg = top < 0.002 ? 3 : top < 0.02 ? 2 : top < 0.2 ? 1 : 0;
  let s = [0, 0.5, 1].map((f) => `<line x1="${pl}" x2="${w - pr}" y1="${y(top * f / 1.08)}" y2="${y(top * f / 1.08)}" stroke="var(--line)"/><text x="${pl - 5}" y="${y(top * f / 1.08) + 3.5}" text-anchor="end" class="gcax">${(top * f / 1.08 * 100).toFixed(dg)}%</text>`).join("");
  const seg = [];                                                  // runs of consecutive weeks that have a band
  wk.forEach((k, i) => { const b = band.get(k); if (b) { if (seg.length && seg[seg.length - 1].end === i - 1) { seg[seg.length - 1].p.push([i, b]); seg[seg.length - 1].end = i; } else seg.push({ p: [[i, b]], end: i }); } });
  seg.forEach((g) => {
    if (g.p.length === 1) { const [i, b] = g.p[0]; s += `<line x1="${x(i)}" x2="${x(i)}" y1="${y(b[3])}" y2="${y(b[1])}" stroke="var(--lo)" stroke-opacity=".22" stroke-width="7" stroke-linecap="round"/>`; return; }
    s += `<polygon points="${g.p.map(([i, b]) => `${x(i).toFixed(1)},${y(b[3]).toFixed(1)}`).join(" ")} ${g.p.slice().reverse().map(([i, b]) => `${x(i).toFixed(1)},${y(b[1]).toFixed(1)}`).join(" ")}" fill="var(--lo)" fill-opacity=".13"/>`;
  });
  s += `<polyline points="${r.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ")}" fill="none" stroke="var(--lo)" stroke-width="2"/>`;
  let last = "";
  wk.forEach((k, i) => {
    const m = k.slice(0, 7), b = band.get(k);
    if (m !== last) { last = m; if (i < wk.length - 1 || wk.length < 4) s += `<line x1="${x(i)}" x2="${x(i)}" y1="${h - pb}" y2="${h - pb + 4}" stroke="var(--ink-3)"/><text x="${x(i) + 3}" y="${h - 3}" class="gcax">${+k.slice(5, 7)}월</text>`; }
    s += `<circle cx="${x(i)}" cy="${y(r[i])}" r="2.2" fill="var(--lo)"/><rect x="${x(i) - (w - pl - pr) / wk.length / 2}" y="${pt}" width="${(w - pl - pr) / wk.length}" height="${h - pb - pt}" fill="transparent"${tip(`<b>${esc(k)} 주</b><br>전체 tray 평균 ${gcPc(r[i])}${b ? `<br>표본 egg ${b[5]}개: 가운데 절반 ${gcPc(b[1])} ~ ${gcPc(b[3])}` : "<br>이 주에는 표본 egg가 없습니다"}`)}/>`;
  });
  return `<svg class="gctrend" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">${s}</svg>`;
}
function gcTrays(info, w, h) {
  const t = info.trays || [];
  if (t.length < 3) return "";
  const mx = Math.max(1e-12, ...t), bw = w / t.length, sorted = t.slice().sort((a, b) => b - a), hot = sorted[Math.max(0, Math.floor(t.length / 10) - 1)];
  return `<svg class="gctrays" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">${t.map((v, i) => `<rect x="${(i * bw + 0.5).toFixed(1)}" y="${(h - 1 - v / mx * (h - 3)).toFixed(1)}" width="${Math.max(1, bw - 1).toFixed(1)}" height="${Math.max(0.5, v / mx * (h - 3)).toFixed(1)}" rx="1" fill="${v >= hot && v > 0 ? "var(--lo)" : "var(--gc-bar)"}"/>`).join("")}</svg>`;
}
const gcSpreadText = (s) => (!s ? null : s.top10 >= 0.5 ? ["몰림", `상위 10% tray에 이 fail 원소의 ${gcPc(s.top10, 0)}`] : s.top10 >= 0.3 ? ["약간 몰림", `상위 10% tray에 ${gcPc(s.top10, 0)}`] : ["고름", `상위 10% tray에 ${gcPc(s.top10, 0)}`]);
const gcLim = (x) => [x.lower != null ? `하한 ${fmt(x.lower, 3)}` : "", x.upper != null ? `상한 ${fmt(x.upper, 3)}` : ""].filter(Boolean).join(" · ") || "기준 없음";

/* ---- sections ---- */
function gcGates(info) {                                           // gate items: limit, share of the judgements, an affected egg, the distribution, the room
  const gates = info.gates || [], extra = new Map((((info.card || {}).gates) || []).map((x) => [x.check, x]));
  return gates.map((x) => ({ ...x, ...(extra.get(x.check) || {}) }));
}
function gcRoom(x) {
  const r = (x.shape || {}).room || {}, ks = Object.keys(r);
  if (!ks.length) return "";
  return ks.map((k) => `${k === "upper" ? "상한" : "하한"} 1σ 안 <b>${gcPc(r[k])}</b>`).join(" · ");
}
function gcHead(info, mode) {
  const c = info.card || {}, ch = (info.recent || {}).change, sp = gcSpreadText(info.spread), g = info.grade;
  const avg = (info.rate || []).length ? info.rate.slice(-13).reduce((a, b) => a + b, 0) / Math.min(13, info.rate.length) : null;
  return `<div class="gch"><div class="gct">${gdot(g)}<b class="mono">${esc(g)}</b>${info.rank != null ? `<span class="gcb">발생 ${info.rank}위</span>` : ""}<span class="sp"></span>
      ${mode === "dock" ? `<button class="gcbtn ${GC.pin ? "on" : ""}" data-act="pin"${tip(GC.pin ? "이 등급에 고정되어 있습니다. 누르면 다시 보고 있는 등급을 따라갑니다" : "지금은 보고 있는 등급을 따라갑니다. 누르면 이 등급에 고정합니다")}>${GC.pin ? "고정됨" : "따라감"}</button>
        <button class="gcbtn" data-act="sheet"${tip("등급 카드 시트에서 크게 봅니다")}>크게</button><button class="gcbtn" data-act="win"${tip("새 창으로 띄웁니다. 본 창에서 보는 등급을 따라갑니다")}>새 창</button><button class="gcbtn" data-act="close"${tip("접기")}>›</button>`
      : mode === "sheet" ? `<button class="gcbtn" data-act="win"${tip("새 창으로 띄웁니다. 본 창에서 보는 등급을 따라갑니다")}>새 창</button>` : `<button class="gcbtn on" data-act="pinpeek">도크에 고정</button><button class="gcbtn" data-act="sheetpeek">크게</button>`}</div>
    <div class="gckp"><div><small>egg 발생률</small><b>${info.egg_rate != null ? gcPc(info.egg_rate, 0) : "–"}</b></div>
      <div><small>fail 원소 · 3개월</small><b>${gcPc(avg)}</b>${ch != null ? `<i class="${ch > 0 ? "up" : "dn"}">${ch > 0 ? "▲" : "▼"}${Math.abs(ch * 100).toFixed(0)}%</i>` : ""}</div>
      <div${sp ? tip(sp[1]) : ""}><small>tray 편중</small><b>${sp ? sp[0] : "–"}</b></div></div></div>`;
}
function gcGateRows(info, big) {
  const gs = gcGates(info);
  if (!gs.length) return `<div class="gcnone">스크린 디스크립션에 이 등급의 판정 아이템이 없습니다</div>`;
  return gs.map((x) => {
    const rep = (x.reps || [])[0];
    return `<div class="gcgi">${rep ? `<div${tip(`이 아이템에서 판정된 원소가 가장 많은 표본 egg<br>tray ${esc(rep.tray)} · 원소 ${rep.n}개`)}>${gcEgg(info, rep.cells, big ? 64 : 52, "var(--lo)")}</div>` : `<div class="gcnoegg"${tip("표본 tray에서 이 아이템으로 판정된 원소가 없거나 좌표가 없습니다")}></div>`}
      <div><div class="gcnm mono">${wrapName(x.check)}</div><div class="gcsp">${gcLim(x)}${x.share != null ? ` · 이 등급 판정의 <b>${gcPc(x.share, 0)}</b>` : ""}</div>
        ${x.share != null ? `<div class="gcbar"><i style="width:${Math.max(1, x.share * 100).toFixed(1)}%"></i></div>` : ""}
        <div class="gcrow">${gcShape(x.shape, big ? 220 : 160, 38)}${gcRoom(x) ? `<span class="gcsp sm"${tip("good 원소 중 판정 기준에서 1σ(good 원소 기준) 안쪽에 있는 원소의 비율입니다. 클수록 기준 안쪽에 선을 더했을 때 걸리는 good 원소가 많습니다")}>good 중<br>${gcRoom(x)}</span>` : ""}</div></div></div>`;
  }).join("");
}
function gcPlace(info, size) {
  const c = info.card || {};
  return c.place ? gcEgg(info, c.place, size, "var(--warn, #c9781e)", true) : "";
}
const gcCo = (info) => (((info.card || {}).co) || []).map(([o, s, b]) => `<a class="gcchip" data-gp="${esc(o)}" data-gcgo="${esc(o)}"${tip(`이 등급이 나온 egg의 ${gcPc(s, 0)}에서 함께 나옵니다 (전체 egg에서는 ${gcPc(b, 0)})`)}>${gdot(o)}<span class="mono">${esc(o)}</span><em>${gcPc(s, 0)}</em></a>`).join("") || `<span class="gcnone">이 등급의 egg에서 유독 더 나오는 등급 없음</span>`;
function gcOrder(info) {
  const c = info.card || {}, gs = (c.gates || []).filter((x) => x.order != null);
  if (!gs.length || !c.checks) return "";
  const first = Math.min(...gs.map((x) => x.order)) + 1;
  return `<div class="gcsp">판정 순서 <b>${first} / ${c.checks}</b>번째${gs.length > 1 ? "부터" : ""} · 이 fail 원소의 <b>${gcPc(c.stopped, 0)}</b>는 판정에서 멈춰 뒤 아이템이 측정되지 않음</div>
    <div class="gcbar hi"><i style="width:${(first / c.checks * 100).toFixed(1)}%"></i></div>`;
}
function gcDecided(info, mon, limit) {
  const g = info.grade, dec = mon.decisions || {}, ord = { confirmed: 0, candidate: 1, hold: 2, excluded: 3 };
  const ks = Object.keys(dec).filter((k) => k.startsWith(g + "|") && dec[k].status).sort((a, b) => (ord[dec[a].status] ?? 9) - (ord[dec[b].status] ?? 9));
  if (!ks.length) return `<div class="gcnone">아직 판단을 남긴 정의가 없습니다</div>`;
  return ks.slice(0, limit || 99).map((k) => {
    const v = dec[k], r = (mon.rows || []).find((x) => x.group_grade + "|" + x.check_code === k) || {}, st = MSTAT[v.status] || ["", ""];
    const cap = v.capture != null ? v.capture : r.capture, bur = v.burden != null ? v.burden : r.burden;
    return `<a class="gcdl ${v.status}" data-gckey="${esc(k)}"><span class="mst ${st[1]}">${st[0]}</span><b class="mono">${k.slice(g.length + 1).split(" + ").map(wrapName).join(" + ")}</b>
      <p>${v.line_k != null ? `${v.side === "lower" ? "하한" : "상한"} ${v.side === "lower" ? "+" : "−"}${v.line_k}σ · ` : ""}${cap != null ? `Warning ${gcPc(cap, 0)} · 부담 ${gcPc(bur, 0)}` : ""}${v.memo ? `${cap != null || v.line_k != null ? " — " : ""}“${esc(v.memo)}”` : ""}</p></a>`;
  }).join("") + (ks.length > (limit || 99) ? `<div class="gcnone">외 ${ks.length - limit}건은 '크게'에서</div>` : "");
}
function gcSignals(info, mon, n) {
  const g = info.grade, rows = (mon.rows || []).filter((r) => r.group_grade === g && r.type !== "mix" && !r.family_of && !r.similar_to && r.capture != null)
    .sort((a, b) => (b.capture - b.burden) - (a.capture - a.burden)).slice(0, n);
  if (!rows.length) return `<div class="gcnone">정의가 나온 후보가 없습니다</div>`;
  return rows.map((r) => `<a class="gcsig" data-gckey="${esc(r.group_grade + "|" + r.check_code)}"><b class="mono">${wrapName(r.check_code)}</b>
    <p>${(MTYPE[r.type] || [""])[0]} · Warning ${gcPc(r.capture, 0)} · 부담 ${gcPc(r.burden, 0)}${r.family_n > 1 ? ` · 같은 계열 ${r.family_n}개` : ""}</p></a>`).join("");
}
const gcH = (t, s) => `<h5>${t}${s ? `<small>${s}</small>` : ""}</h5>`;

function gcBody(info, mon, W) {                                    // the dock: one column
  const c = info.card || {}, n = (info.gates || []).length;
  return `${gcH(`현행 판정 아이템 ${n}개`, "기준 · 실제 검출[%] · 대표 egg · 분포")}${gcGateRows(info)}
    ${gcH("최근 3개월 추이", "주별 fail 원소[%] · 띠는 표본 egg의 가운데 절반")}${gcTrend(info, W, 112, 13)}
    <div class="gctwo"><div>${gcH("나오는 자리", "표본 egg 겹침")}${gcPlace(info, 84) || `<div class="gcnone">좌표 없음</div>`}</div>
      <div>${gcH("같이 나오는 등급", "같은 egg · 평소보다 뚜렷이 많은 것")}<div class="gcchips">${gcCo(info)}</div></div></div>
    ${gcH("판단 기록", "확정 · 후보 · 보류 · 제외와 메모")}${gcDecided(info, mon, 5)}
    ${gcOrder(info) ? gcH("판정 순서에서의 자리") + gcOrder(info) : ""}
    ${(info.trays || []).length > 2 ? gcH("tray별 발생", (gcSpreadText(info.spread) || ["", ""])[1]) + gcTrays(info, W, 44) : ""}
    ${c.eggs ? `<div class="gcfoot">대표 egg · 나오는 자리 · 같이 나오는 등급 · 띠는 표본 egg ${c.eggs.toLocaleString()}개 기준, 나머지는 전체 tray 기준</div>` : ""}`;
}

/* ---- dock ---- */
function gcMount() {
  if ($("#gdock")) return;
  const d = document.createElement("div"); d.id = "gdock"; d.innerHTML = `<div class="gcin" id="gcin"></div>`;
  $(".shell").appendChild(d);
  const t = document.createElement("button"); t.id = "gdocktab"; t.innerHTML = `<span>등급 배경</span>`; t.onclick = () => gcOpen(true);
  document.body.appendChild(t);
  const p = document.createElement("div"); p.id = "gpeek"; document.body.appendChild(p);
  const saved = gcLS("eggDock");
  GC.open = saved != null ? saved === "1" : innerWidth >= 1700;
  GC.pin = gcLS("eggDockPin") || null;
  gcApply();
}
function gcApply() {
  const solo = /[?&]follow=1/.test(location.hash), sheet = (location.hash || "").startsWith("#gradecard"), g = GC.pin || GC.grade;
  const show = !!GC.open && !sheet && !solo && !!g;
  $(".shell").classList.toggle("dock", show);
  $(".shell").classList.toggle("solo", solo);
  $("#gdocktab").classList.toggle("show", !show && !sheet && !solo && !!g);
  if (show) gcDraw();
}
function gcOpen(on) { GC.open = on; gcLS("eggDock", on ? "1" : "0"); gcApply(); }
async function gcDraw() {
  const g = GC.pin || GC.grade, box = $("#gcin");
  if (!g || !box) return;
  const gen = (GC.gen = (GC.gen || 0) + 1);
  if (box.dataset.g !== g) box.innerHTML = `<div class="gcload"><span class="spin"></span>${esc(g)}</div>`;
  const [info, mon] = await Promise.all([gcInfo(g), gcMon()]);
  if (gen !== GC.gen) return;
  const keep = box.dataset.g === g ? box.querySelector(".gcb2")?.scrollTop : 0;
  box.dataset.g = g;
  box.innerHTML = gcHead(info, "dock") + `<div class="gcb2">${gcBody(info, mon, 328)}</div>`;
  if (keep) box.querySelector(".gcb2").scrollTop = keep;
  gcBind(box, g);
}
function gcBind(root, g) {
  root.querySelectorAll("[data-act]").forEach((b) => b.onclick = (e) => {
    e.stopPropagation();
    const a = b.dataset.act;
    if (a === "pin") { GC.pin = GC.pin ? null : g; gcLS("eggDockPin", GC.pin || ""); gcDraw(); }
    else if (a === "close") gcOpen(false);
    else if (a === "sheet" || a === "sheetpeek") { gcPeekHide(); location.hash = "#gradecard/" + encodeURIComponent(g); }
    else if (a === "win") gcWindow(g);
    else if (a === "pinpeek") { GC.pin = g; gcLS("eggDockPin", g); gcPeekHide(); gcOpen(true); }
  });
  root.querySelectorAll("[data-gckey]").forEach((a) => a.onclick = () => { if (typeof openDefDrawer === "function") openDefDrawer(a.dataset.gckey, () => { GC.mon = null; gcDraw(); }); });
  root.querySelectorAll("[data-gcgo]").forEach((a) => a.onclick = () => { if ((location.hash || "").startsWith("#gradecard")) location.hash = "#gradecard/" + encodeURIComponent(a.dataset.gcgo); else { GC.pin = a.dataset.gcgo; gcLS("eggDockPin", GC.pin); gcDraw(); } });
}
/* a sheet tells which grade it is showing; the dock (unless pinned) and a follower window go there */
function gcFocus(g) {
  if (!g) return;
  const changed = g !== GC.grade;
  GC.grade = g;
  if (changed) gcLS("eggGradeFocus", g + "|" + Date.now());
  if ($("#gdock") && ((changed && !GC.pin) || !$(".shell").classList.contains("dock"))) gcApply();
}
function gcWindow(g) {
  const url = location.href.split("#")[0] + "#gradecard/" + encodeURIComponent(g) + "?follow=1";
  let w = null;
  try { w = window.open(url, "eggGradeCard", "width=1500,height=980"); } catch (e) { /* blocked */ }
  if (!w) notify("새 창을 열 수 없습니다. 브라우저의 팝업 차단을 확인하세요");
}
addEventListener("storage", (e) => {
  if (e.key === "eggGradeFocus" && e.newValue && /[?&]follow=1/.test(location.hash)) location.hash = "#gradecard/" + encodeURIComponent(e.newValue.split("|")[0]) + "?follow=1";
});
addEventListener("hashchange", () => { gcPeekHide(); if ($("#gdock")) gcApply(); });      // the name the hover card belongs to goes with the sheet

/* ---- the short card on a grade name ---- */
function gcPeekHide() { clearTimeout(GC.peekT); GC.peekG = null; const p = $("#gpeek"); if (p) p.classList.remove("show"); }
async function gcPeekShow(el, g) {
  const p = $("#gpeek"), [info, mon] = await Promise.all([gcInfo(g), gcMon()]);
  if (GC.peekG !== g || !el.isConnected) return;
  const dec = mon.decisions || {}, ks = Object.keys(dec).filter((k) => k.startsWith(g + "|"));
  const cnt = (s) => ks.filter((k) => dec[k].status === s).length;
  const gs = gcGates(info);
  p.innerHTML = gcHead(info, "peek") + `<div class="gcpb">${gcH(`판정 아이템 ${gs.length}개`)}
      ${gs.slice(0, 4).map((x) => `<div class="gcpl"><span class="mono">${midName(x.check, 30)}</span><em>${gcLim(x)}${x.share != null ? ` · ${gcPc(x.share, 0)}` : ""}</em></div>`).join("") || `<div class="gcnone">없음</div>`}${gs.length > 4 ? `<div class="gcnone">외 ${gs.length - 4}개</div>` : ""}
      ${gcH("최근 3개월")}${gcTrend(info, 276, 84, 13)}
      <div class="gcsp" style="margin-top:6px">확정 ${cnt("confirmed")} · 후보 ${cnt("candidate")} · 보류 ${cnt("hold")} · 제외 ${cnt("excluded")}</div></div>`;
  gcBind(p, g);
  const r = el.getBoundingClientRect();
  p.classList.add("show");
  const pw = p.offsetWidth, ph = p.offsetHeight;
  let x = r.right + 10, y = r.top - 14;
  if (x + pw > innerWidth - 8) x = Math.max(8, r.left - pw - 10);
  if (y + ph > innerHeight - 8) y = Math.max(8, innerHeight - ph - 8);
  p.style.left = x + "px"; p.style.top = Math.max(8, y) + "px";
}
document.addEventListener("mouseover", (e) => {
  const t = e.target.closest && e.target.closest("[data-gp]");
  if (e.target.closest && e.target.closest("#gpeek")) { clearTimeout(GC.peekT); return; }
  if (!t || t.closest("#gdock .gct") || (location.hash || "").includes("follow=1")) return;
  const g = t.dataset.gp;
  if (GC.peekG === g) { clearTimeout(GC.peekT); return; }
  clearTimeout(GC.peekT);
  GC.peekT = setTimeout(() => { GC.peekG = g; gcPeekShow(t, g); }, 450);
});
document.addEventListener("mouseout", (e) => {
  const from = e.target.closest && (e.target.closest("[data-gp]") || e.target.closest("#gpeek"));
  if (!from) return;
  const to = e.relatedTarget && e.relatedTarget.closest && (e.relatedTarget.closest("#gpeek") || e.relatedTarget.closest("[data-gp]"));
  if (to) return;
  clearTimeout(GC.peekT);
  GC.peekT = setTimeout(gcPeekHide, 260);
});
addEventListener("scroll", () => { if (GC.peekG) gcPeekHide(); }, true);

/* ---- the sheet ---- */
async function viewGradeCard(param) {
  let space = {};
  try { space = await api.get("/api/grade_space"); } catch (e) { /* optional */ }
  const mon = await gcMon();
  const all = [...new Set([...Object.keys(space.rank || {}).sort((a, b) => space.rank[a] - space.rank[b]), ...(mon.rows || []).map((r) => r.group_grade)])];
  const g = all.includes(param) ? param : (GC.pin && all.includes(GC.pin) ? GC.pin : all.includes(GC.grade) ? GC.grade : all[0]);
  if (!g) { view(`<div class="card"><div class="empty"><b>등급 카드는 집계가 끝난 뒤에 볼 수 있습니다</b><br><a class="lnk" href="#run">실행</a>에서 실행을 마치거나 '다시 집계'를 누르세요</div></div>`); return; }
  const info = await gcInfo(g), c = info.card || {}, follow = /[?&]follow=1/.test(location.hash);
  const reps = gcGates(info).filter((x) => (x.reps || []).length);
  view(`<div class="gcsheet">
    <div class="gcpick"><select id="gcsel">${all.map((o) => `<option value="${esc(o)}" ${o === g ? "selected" : ""}>${esc(o)}${(space.rank || {})[o] ? ` · 발생 ${space.rank[o]}위` : ""}</option>`).join("")}</select>
      ${follow ? `<span class="gcb">본 창에서 보는 등급을 따라갑니다</span>` : `<span class="gcsp">등급을 고르거나, 다른 시트에서 등급 이름에 올려 '크게'를 누르세요</span>`}</div>
    <div class="gc3">
      <div class="card gccard">${gcHead(info, "sheet")}<div class="gcb2">${gcH(`현행 판정 아이템 ${(info.gates || []).length}개`, "기준 · 실제 검출[%] · 대표 egg · 분포")}${gcGateRows(info, true)}
        ${reps.length ? gcH("판정 아이템별 대표 egg", "그 아이템에서 판정된 원소가 많은 표본 egg") + reps.map((x) => `<div class="gcgalh mono">${wrapName(x.check)}</div><div class="gcgal">${x.reps.map((r) => `<div>${gcEgg(info, r.cells, 132, "var(--lo)")}<span>tray ${esc(r.tray)} · ${r.n}개</span></div>`).join("")}</div>`).join("") : ""}</div></div>
      <div class="card gccard"><div class="gcb2">${gcH("발생 추이", "주별 fail 원소[%] (전체 tray) · 띠는 표본 egg의 가운데 절반")}${gcTrend(info, 470, 210)}
        ${(info.trays || []).length > 2 ? gcH("tray별 발생", (gcSpreadText(info.spread) || ["", ""])[1] + (info.tray_span ? ` · ${info.tray_span[0]} ~ ${info.tray_span[1]}` : "")) + gcTrays(info, 470, 90) : ""}
        ${gcOrder(info) ? gcH("판정 순서에서의 자리", "이 등급 뒤로 측정되지 않는 아이템") + gcOrder(info) : ""}
        ${gcH("나오는 자리 · 같이 나오는 등급", "표본 egg 기준")}<div class="gcrow2">${gcPlace(info, 132) || ""}<div><div class="gcsp" style="margin-bottom:6px">${c.eggs ? `표본 egg ${c.eggs.toLocaleString()}개 중 ${c.eggs_with.toLocaleString()}개에서 발생` : ""}</div><div class="gcchips">${gcCo(info)}</div></div></div>
        ${gcH("아이템 연관이 닮은 등급", "전 아이템에 대한 반응 방향이 닮은 정도")}<div class="gcchips">${(info.alike || []).slice(0, 8).map(([o, s]) => `<a class="gcchip" data-gp="${esc(o)}" data-gcgo="${esc(o)}">${gdot(o)}<span class="mono">${esc(o)}</span><em>${(+s).toFixed(2)}</em></a>`).join("") || `<span class="gcnone">없음</span>`}</div></div></div>
      <div class="card gccard"><div class="gcb2">${gcH("판단 기록", "확정 · 후보 · 보류 · 제외와 메모")}${gcDecided(info, mon)}
        ${gcH("지금 정의가 가장 잘 가르는 후보", "계열 대표만 · 누르면 정의 보기")}${gcSignals(info, mon, 6)}
        ${gcH("기준 여유", "good 원소가 판정 기준에 얼마나 붙어 있는지")}${gcGates(info).map((x) => (gcRoom(x) ? `<div class="gcpl"><span class="mono">${midName(x.check, 34)}</span><em>${gcRoom(x)}</em></div>` : "")).join("") || `<div class="gcnone">계산할 수 없습니다</div>`}
        ${follow ? "" : `<div style="margin-top:14px"><a class="lnk" href="#monitor/${encodeURIComponent(g)}">이 등급의 모니터링 정의로 →</a></div>`}</div></div>
    </div></div>`);
  $("#gcsel").onchange = (e) => { location.hash = "#gradecard/" + encodeURIComponent(e.target.value) + (follow ? "?follow=1" : ""); };
  gcBind($("#view"), g);
  if (!follow) GC.grade = g;
}
