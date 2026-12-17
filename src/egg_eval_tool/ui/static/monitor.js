/* Monitoring definitions: pick a grade, see the candidate items in four kinds, put a monitoring
   line inside the limit and an alert level per egg, and keep the decision. The limits themselves
   are never changed here. Every figure on the card is recomputed in the browser from the per-egg
   marginal shares the server sends (one array per line position). */
"use strict";

const MON = { grade: null, key: null, data: null, det: null, k: null, alert: null, unit: "egg", gen: 0 };
const GTYPE = { fixed: "고정 그리드형", inner: "그리드 내 위치형", whole: "그리드형" };
const posName = (r) => GTYPE[r.grid_type] || (r.position === "random" ? "산발형" : r.position === "region" ? "영역형" : "");
const MTYPE = { new: ["신규 아이템", "판정항목이 아닌 항목", "c3"], tighten: ["기존 기준 강화", "이 등급의 판정항목 안쪽", "c1"],
  other: ["타 아이템", "다른 등급의 판정항목", "c2"], mix: ["혼합", "여러 항목의 가중 합", "cw"] };
const MSTAT = { candidate: ["후보", "st-c"], confirmed: ["확정", "st-ok"], hold: ["보류", "st-h"], excluded: ["제외", "st-x"] };
const MNOTE = { no_limit: "그 방향에 판정 기준이 없어 선을 둘 수 없습니다", no_sigma: "산포를 알 수 없습니다",
  few_eggs: "비교할 egg 수가 부족합니다", no_margin: "기준 근처에 값이 없습니다" };
const mpc = (v, d = 0) => (v == null || !isFinite(v) ? "–" : (v * 100).toFixed(d) + "%");
const mdig = (v) => (v < 0.01 ? 2 : v < 0.1 ? 1 : 0);
const mpc1 = (v) => (v == null || !isFinite(v) ? "–" : (v * 100).toFixed(mdig(v)) + "%");
const mkey = (r) => r.group_grade + "|" + r.check_code;

async function loadMonitor() {
  const d = await api.get("/api/monitor");
  MON.data = d;
  return d;
}
const statBadge = (s) => (s && MSTAT[s] ? `<span class="mst ${MSTAT[s][1]}">${MSTAT[s][0]}</span>` : "");

/* capture, burden and lift of "value >= alert" among the eggs picked by `use` */
function monRates(x, w, use, alert) {
  let a = 0, b = 0, fa = 0, fb = 0;
  for (let i = 0; i < x.length; i++) {
    if (!use(i)) continue;
    if (w[i]) { a++; if (x[i] >= alert) fa++; } else { b++; if (x[i] >= alert) fb++; }
  }
  const cap = a ? fa / a : NaN, bur = b ? fb / b : NaN;
  const lift = fa + fb && a ? (fa / (fa + fb)) / (a / (a + b)) : NaN;
  return { cap, bur, lift, a, b, fa, fb };
}
/* the alert level that keeps the burden at the target: first value actually exceeded */
function monAlert(x, w, target) {
  const o = []; for (let i = 0; i < x.length; i++) if (!w[i]) o.push(x[i]);
  if (!o.length) return null;
  o.sort((p, q) => p - q);
  const q = o[Math.min(o.length - 1, Math.floor((1 - target) * (o.length - 1)))];
  let best = null; for (let i = 0; i < x.length; i++) if (x[i] > q && (best == null || x[i] < best)) best = x[i];
  return best;
}

/* how well a definition separates: capture beyond the burden it costs (the later period when it was measured) */
const monGain = (r) => (r.capture == null ? -1 : (r.val_capture != null ? (r.capture + r.val_capture) / 2 : r.capture) - (r.burden || 0));
const monBest = (rows) => rows.filter((r) => r.capture != null).sort((a, b) => monGain(b) - monGain(a))[0];

async function viewMonitor(param) {
  const d = await loadMonitor();
  try { await loadGradeSpace(); } catch (e) { /* the background is optional */ }
  if (!d.available || !(d.rows || []).length) {
    view(`<div class="card"><div class="empty"><b>모니터링 정의는 표본 tray의 원본 값으로 계산합니다</b><br>
      실행을 마치거나 <a class="lnk" href="#run">실행</a>에서 '다시 집계'를 누르면 등급별 후보가 여기에 나옵니다</div></div>`);
    return;
  }
  setSource("result");
  const grades = [...new Set(d.rows.map((r) => r.group_grade))];
  const [g, c] = (param || "").split("|");
  MON.grade = grades.includes(g) ? g : (grades.includes(MON.grade) ? MON.grade : grades[0]);
  const mine = d.rows.filter((r) => r.group_grade === MON.grade);
  const first = monPick(mine) || mine[0];
  const prev = MON.key;
  MON.key = c && mine.some((r) => r.check_code === c) ? MON.grade + "|" + c : (mine.some((r) => mkey(r) === MON.key) ? MON.key : mkey(first));
  if (MON.key !== prev) MON.k = MON.alert = null;      // another item: start from its own line and level
  drawMonitor();
}

/* long item names: break after '_' so a 50-character name wraps cleanly */
const wrapName = (n) => esc(n).replace(/_/g, "_<wbr>");
const monDots = (r) => (r.theta != null && isFinite(r.theta) ? seg5(strengthOf(r.theta)) : "");
const monStatusOf = (g) => {
  const dec = (MON.data.decisions || {}), ks = Object.keys(dec).filter((k) => k.startsWith(g + "|"));
  const ok = ks.filter((k) => dec[k].status === "confirmed").length, ca = ks.filter((k) => dec[k].status === "candidate").length;
  return { ok, ca, cls: ok ? "st-ok" : ca ? "st-c" : "st-h", text: ok ? `확정 ${ok}` : ca ? `후보 ${ca}` : "정의 없음" };
};
/* the candidate to start from: the best one that is not merely alike an existing gate item */
const monPick = (rows) => monBest(rows.filter((r) => !r.similar_to)) || monBest(rows);

function monGradeList() {
  const d = MON.data, sp = GS.data || {}, q = (MON.gq || "").trim().toLowerCase();
  let gs = [...new Set(d.rows.map((r) => r.group_grade))].map((g) => {
    const rows = d.rows.filter((r) => r.group_grade === g), best = monPick(rows);
    return { g, st: monStatusOf(g), gain: best ? monGain(best) : -1, rank: (sp.rank || {})[g] || 9999, rate: (sp.egg_rate || {})[g] };
  });
  if (q) gs = gs.filter((x) => x.g.toLowerCase().includes(q));
  if (MON.gfilter === "open") gs = gs.filter((x) => !x.st.ok);
  if (MON.gfilter === "done") gs = gs.filter((x) => x.st.ok);
  gs.sort(MON.gsort === "rank" ? (a, b) => a.rank - b.rank : MON.gsort === "name" ? (a, b) => a.g.localeCompare(b.g) : (a, b) => b.gain - a.gain);
  return gs.map((x) => `<button class="mgr ${x.g === MON.grade ? "on" : ""}" data-g="${esc(x.g)}">${gdot(x.g)}<b class="mono">${esc(x.g)}</b><span class="mst ${x.st.cls}">${x.st.text}</span>
      <small>${x.rate != null ? `egg의 ${mpc(x.rate)}에서 발생` : ""}${x.rank < 9999 ? ` · 발생 ${x.rank}위` : ""}</small></button>`).join("") || `<div class="mnone" style="padding:10px 12px">일치하는 등급 없음</div>`;
}

function drawMonitor() {
  const d = MON.data, dec = d.decisions || {};
  const all = [...new Set(d.rows.map((r) => r.group_grade))], nOk = all.filter((g) => monStatusOf(g).ok).length;
  const mine = d.rows.filter((r) => r.group_grade === MON.grade);
  const top = Math.max(0.0001, ...mine.filter((r) => r.type !== "mix").map((r) => Math.max(r.share_with || 0, r.share_without || 0)));
  const rec = monPick(mine);
  const row = (r) => {
    const k = mkey(r), off = r.capture == null, mix = r.type === "mix", ug = r.unit === "grid";
    const bars = off ? `<span class="mrn">${esc(MNOTE[r.note] || "계산할 수 없음")}</span>`
      : mix ? `<span class="mcap"><b>${mpc(r.capture)}</b> 포착 · 부담 ${mpc(r.burden)}</span>`
        : `<span class="mshr"><i class="w" style="width:${(r.share_with / top * 100).toFixed(1)}%"></i><em>${mpc1(r.share_with)}</em></span>
           <span class="mshr"><i class="o" style="width:${(r.share_without / top * 100).toFixed(1)}%"></i><em>${mpc1(r.share_without)}</em></span>`;
    const tags = `${rec && mkey(rec) === k && !off ? `<span class="tag trec">추천</span>` : ""}${r.similar_to ? `<span class="tag tsim"${tip(`이 등급의 기존 판정항목 <b>${esc(r.similar_to)}</b>와 이름 토큰이 ${(r.similar * 100).toFixed(0)}% 겹칩니다. 후보로 나오는 것이 당연한 항목이라 추천에서 뒤로 둡니다`)}>기존판정 유사 ${(+r.similar).toFixed(2)}</span>` : ""}${GTYPE[r.grid_type] ? `<span class="tag side">${GTYPE[r.grid_type]}</span>` : posName(r) ? `<span class="tag tpos">${posName(r)}</span>` : ""}${r.via === "grid" ? `<span class="tag side">그리드 신호</span>` : ""}${statBadge((dec[k] || {}).status)}`;
    const sub = off ? "" : mix ? `항목 ${r.check_code.split(" + ").length}개의 가중 합` : `${monDots(r)}<span>포착 <b>${mpc(ug ? r.g_capture : r.capture)}</b> · 부담 ${mpc(ug ? r.g_burden : r.burden)}${ug ? " · 그리드 단위" : ""}</span>`;
    return `<button class="mrow ${k === MON.key ? "on" : ""} ${off ? "off" : ""} ${r.similar_to ? "sim" : ""}" data-k="${esc(k)}">
      <span class="mn"><b class="mono">${mix ? esc(r.check_code) : wrapName(r.check_code)}</b><span class="mtags">${tags}</span><small>${sub}</small></span>
      <span class="mbars">${bars}</span></button>`;
  };
  const byGain = (a, b) => monGain(b) - monGain(a);
  const groups = Object.keys(MTYPE).map((t) => {
    const rs = mine.filter((r) => r.type === t && !r.similar_to).sort(byGain);
    return `<div class="mgrp"><h4>${MTYPE[t][0]}<small>${MTYPE[t][1]}</small></h4>${rs.length ? rs.map(row).join("") : `<div class="mnone">후보 없음</div>`}</div>`;
  }).join("");
  const sims = mine.filter((r) => r.similar_to).sort(byGain);
  const simBox = sims.length ? `<div class="mgrp msim"><h4>기존 판정과 유사 ${sims.length}개<small>이름이 닮아 당연한 후보 · 추천에서 뒤로</small></h4>${sims.map(row).join("")}</div>` : "";
  const seg = (key, cur, opts) => `<span class="seg mini" data-seg="${key}">${opts.map(([v, l]) => `<button class="${cur === v ? "on" : ""}" data-v="${v}">${l}</button>`).join("")}</span>`;
  view(`<div class="mon3">
      <div class="card mgpanel"><div class="mgph"><b>등급 ${all.length}개</b><span>확정 ${nOk}</span>
          <input id="mgq" class="mgq" placeholder="등급 검색" value="${esc(MON.gq || "")}">
          ${seg("gsort", MON.gsort || "rec", [["rec", "추천순"], ["rank", "발생 많은 순"], ["name", "이름순"]])}
          ${seg("gfilter", MON.gfilter || "all", [["all", "전체"], ["open", "미확정"], ["done", "확정"]])}</div>
        <div class="mglist" id="mglist" tabindex="0">${monGradeList()}</div></div>
      <div class="card mlist" id="mlist"><div id="mgates"></div>
        <div class="mlh"><span>후보 · 유형별</span><span>egg별 마지널 비율 <b class="w">등급 나온</b> / <b class="o">그 외</b></span></div>${groups}${simBox}
        <div class="mfoot">표본 tray ${d.trays}개의 원본 값 기준 · 판정 기준은 바꾸지 않습니다</div></div>
      <div class="mdcol"><div class="card mginfo" id="mginfo"></div>
        <div class="card mdet" id="mdet"><div class="empty loading"><span class="spin"></span>불러오는 중…</div></div></div>
    </div>`);
  const gl = $("#mglist"), ml = $("#mlist");
  gl.scrollTop = MON.gscroll || 0;                       // choosing a grade must not move the list
  if (MON.lkeep) ml.scrollTop = MON.lscroll || 0;
  MON.lkeep = false;
  const pickGrade = (g) => {
    MON.gscroll = gl.scrollTop; MON.grade = g;
    const rows = d.rows.filter((r) => r.group_grade === g), b = monPick(rows) || rows[0];
    MON.key = mkey(b); MON.k = MON.alert = null;
    history.replaceState(null, "", "#monitor/" + encodeURIComponent(g));
    drawMonitor();
  };
  MON.pickGrade = pickGrade;
  const bindGrades = () => $$("#mglist .mgr").forEach((b) => b.onclick = () => pickGrade(b.dataset.g));
  bindGrades();
  const redoList = () => { gl.innerHTML = monGradeList(); bindGrades(); };
  $("#mgq").oninput = (e) => { MON.gq = e.target.value; redoList(); };
  $$("[data-seg] button").forEach((b) => b.onclick = () => { MON[b.parentElement.dataset.seg] = b.dataset.v; b.parentElement.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); redoList(); });
  gl.onkeydown = (e) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const bs = $$("#mglist .mgr"), i = bs.findIndex((b) => b.dataset.g === MON.grade), n = bs[i + (e.key === "ArrowDown" ? 1 : -1)];
    if (n) { e.preventDefault(); pickGrade(n.dataset.g); requestAnimationFrame(() => { const l = $("#mglist"); if (l) l.focus(); }); }
  };
  $$(".mrow").forEach((b) => b.onclick = () => { MON.lscroll = ml.scrollTop; MON.lkeep = true; MON.gscroll = gl.scrollTop; MON.key = b.dataset.k; MON.k = MON.alert = null; drawMonitor(); });
  drawGradeInfo();
  loadMonDetail();
}

/* what is known about the grade itself: how often it occurs, its gate items, the grades alike it */
async function drawGradeInfo() {
  const g = MON.grade, box = $("#mginfo");
  MON.ginfo = MON.ginfo || {};
  let info = MON.ginfo[g];
  if (!info) { try { info = MON.ginfo[g] = await api.get("/api/grade_info?grade=" + encodeURIComponent(g)); } catch (e) { info = { grade: g, gates: [], alike: [], rate: [] }; } }
  if (MON.grade !== g || !box.isConnected) return;
  const fmtLim = (x) => [x.lower != null ? `하한 ${fmt(x.lower, 3)}` : "", x.upper != null ? `상한 ${fmt(x.upper, 3)}` : ""].filter(Boolean).join(" · ");
  const gates = info.gates || [];
  $("#mgates").innerHTML = `<div class="mgatebox"><b>${esc(g)}의 현행 판정항목 ${gates.length}개</b><small>기준표에서 이 등급으로 판정하는 항목</small>
    ${gates.length ? gates.map((x) => `<div><span class="mono">${wrapName(x.check)}</span><em>${fmtLim(x)}${x.share != null ? ` · 판정의 ${mpc(x.share)}` : ""}</em></div>`).join("") : `<div><em>기준표에 이 등급의 판정항목이 없습니다</em></div>`}</div>`;
  const r = info.rate || [], mx = Math.max(1e-12, ...r), W = 260, H = 40, k = (info.recent || {}).weeks || 0;
  const path = r.map((v, i) => `${i ? "L" : "M"}${(r.length > 1 ? i * W / (r.length - 1) : W / 2).toFixed(1)},${(H - 3 - v / mx * (H - 6)).toFixed(1)}`).join("");
  const ch = (info.recent || {}).change;
  box.innerHTML = `<div class="mgi">
      <div class="mgit wide"><small>${esc(g)} 발생 추이 (주별 원소 비율)</small>${r.length > 1 ? `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="width:100%;max-width:${W}px;height:${H}px">${k ? `<rect x="${((r.length - k - 0.5) * W / (r.length - 1)).toFixed(1)}" y="0" width="${W}" height="${H}" fill="var(--zone)"/>` : ""}<path d="${path}" fill="none" stroke="var(--lo)" stroke-width="1.8"/></svg>` : `<em>주별 자료 없음</em>`}
        <span class="mgtr">${ch != null ? `최근 ${k}주 <b class="${ch > 0 ? "up" : "dn"}">${ch > 0 ? "+" : ""}${(ch * 100).toFixed(0)}%</b> (그 전 평균 대비)` : r.length ? `${r.length}주` : ""}</span></div>
      <div class="mgit"><small>발생 순위</small><b class="big">${info.rank != null ? info.rank + "위" : "–"}</b><span>${info.grades ? `등급 ${info.grades}개 중 · 원소 수 기준` : ""}</span></div>
      <div class="mgit"><small>egg 발생률</small><b class="big">${info.egg_rate != null ? mpc(info.egg_rate) : "–"}</b><span>${info.eggs ? `표본 egg ${info.eggs.toLocaleString()}개 기준` : ""}</span></div>
      <div class="mgit wide"><small class="term"${tip("등급마다 전 항목에 대한 효과를 벡터로 놓고, 두 벡터의 방향이 닮은 정도(코사인)를 잰 값입니다. 1에 가까울수록 같은 항목들에서 같은 쪽으로 반응합니다")}>항목 연관이 닮은 등급</small>
        <div class="mgal">${(info.alike || []).slice(0, 6).map(([o, s]) => `<a data-g="${esc(o)}">${gdot(o)}<span class="mono">${esc(o)}</span><em>${(+s).toFixed(2)}</em></a>`).join("") || `<em>없음</em>`}</div></div>
    </div><div class="mgs3" id="mgs3"></div>`;
  $$("#mginfo [data-g]").forEach((a) => a.onclick = () => { if (MON.data.rows.some((x) => x.group_grade === a.dataset.g)) MON.pickGrade(a.dataset.g); else notify(`${a.dataset.g}에는 모니터링 후보가 없습니다`, false); });
  mountGradeSpace($("#mgs3"), g, (o) => { if (MON.data.rows.some((x) => x.group_grade === o)) MON.pickGrade(o); else notify(`${o}에는 모니터링 후보가 없습니다`, false); });
}

/* the same line on every screen: element-level strength first, then the egg-level figures, then the decision */
function pairSummary(theta, cap, bur, status, extra) {
  const st = theta != null && isFinite(theta) ? strengthOf(theta) : 0;
  return `<div class="psum"><div><small>신호 세기 (원소 단위)</small><span>${st ? seg5(st) : ""}<b>${st ? `${STRENGTH[st]} · ${theta >= 0 ? "높음" : "낮음"}` : "–"}</b></span></div>
    <div><small>포착 (egg 단위)</small><b class="mono big">${mpc(cap)}</b></div><div><small>부담</small><b class="mono big">${mpc(bur)}</b></div>
    <div><small>정의 상태</small>${status && MSTAT[status] ? `<span class="mst ${MSTAT[status][1]}" style="margin:0">${MSTAT[status][0]}</span>` : `<span class="mst st-h" style="margin:0">없음</span>`}</div>${extra || ""}</div>`;
}

async function loadMonDetail() {
  const gen = ++MON.gen, [g, c] = MON.key.split("|");
  const r = MON.data.rows.find((x) => mkey(x) === MON.key), el = $("#mdet");
  if (r.capture == null) { el.innerHTML = monHead(r) + `<div class="empty">${esc(MNOTE[r.note] || "계산할 수 없습니다")}</div>`; bindMonHead(r); return; }
  let det;
  try { det = await api.get(`/api/monitor_detail?grade=${encodeURIComponent(g)}&check=${encodeURIComponent(c)}`); }
  catch (e) { if (gen === MON.gen) el.innerHTML = `<div class="bad-t">${esc(e.message)}</div>`; return; }
  if (gen !== MON.gen || !$("#mdet")) return;
  MON.det = det;
  const saved = (MON.data.decisions || {})[MON.key] || {};
  const hasGrid = !det.mix && det.eggs.gshares && Object.keys(det.eggs.gshares).length > 0;
  if (MON.k == null) {
    MON.unit = hasGrid && (saved.unit || r.unit) === "grid" ? "grid" : "egg";
    const g = MON.unit === "grid";
    MON.k = det.mix ? 0 : (saved.line_k != null ? +saved.line_k : +(g ? r.g_line_k : r.line_k));
    MON.alert = saved.alert != null ? +saved.alert : +(g ? r.g_alert : r.alert);
  }
  paintMon();
}

function monHead(r) {
  const dec = (MON.data.decisions || {})[MON.key] || {}, t = MTYPE[r.type] || ["", "", ""];
  const side = r.side === "upper" ? "판정 상한 쪽" : r.side === "lower" ? "판정 하한 쪽" : "";
  const btn = (s) => `<button class="btn sm ${dec.status === s ? "pri" : ""}" data-st="${s}">${MSTAT[s][0]}</button>`;
  return `<div class="mhd"><div class="mtt">${gdot(r.group_grade)}<b class="mono">${esc(r.group_grade)}</b><i>×</i><b class="mono mtn">${r.type === "mix" ? esc(r.check_code) : wrapName(r.check_code)}</b>
      <span class="tag ${t[2]}">${t[0]}</span>${side ? `<span class="tag side">${side}</span>` : ""}</div>
    <div class="mact">${["candidate", "confirmed", "hold", "excluded"].map(btn).join("")}${dec.status ? `<button class="btn sm ghost" data-st="">지우기</button>` : ""}</div></div>
    <input class="mmemo" id="mmemo" maxlength="300" placeholder="메모 (판단과 함께 저장됩니다)" value="${esc(dec.memo || "")}"><div id="mpsum"></div>`;
}
function bindMonHead(r, cur) {
  $$("#mdet [data-st]").forEach((b) => b.onclick = async () => {
    const body = { key: MON.key, status: b.dataset.st, memo: $("#mmemo").value, type: r.type, side: r.side || null, parts: r.parts || null, ...(cur || {}) };
    try {
      const out = await api.post("/api/decision", body);
      MON.data.decisions = out.decisions;
      notify(b.dataset.st ? `${MSTAT[b.dataset.st][0]}(으)로 담았습니다` : "판단을 지웠습니다", false);
      drawMonitor(); navCount();
    } catch (e) { notify(e.message); }
  });
}

function paintMon() {
  const det = MON.det, r = MON.data.rows.find((x) => mkey(x) === MON.key), el = $("#mdet");
  const E = det.eggs, w = E.with, byGrid = MON.unit === "grid", hasGrid = !det.mix && E.gshares && Object.keys(E.gshares).length > 0;
  const pick = (k) => { const S = byGrid ? E.gshares : E.shares; return S[String(k)] || S[(+k).toFixed(1)]; };
  const x = det.mix ? E.index : pick(MON.k);
  const all = monRates(x, w, () => true, MON.alert), val = monRates(x, w, (i) => E.val[i] === 1, MON.alert);
  const hasVal = val.a >= 3 && val.b >= 3;
  const line = det.mix ? null : (det.side === "upper" ? det.limit - MON.k * det.sigma : det.limit + MON.k * det.sigma);
  const cur = { unit: det.mix ? null : MON.unit, line_k: det.mix ? null : MON.k, line, alert: MON.alert, capture: all.cap, burden: all.bur,
    val_capture: hasVal ? val.cap : null, val_burden: hasVal ? val.bur : null };
  const unit = det.mix ? "" : "%", shown = det.mix ? MON.alert.toFixed(2) : (MON.alert * 100).toFixed(mdig(MON.alert));
  const ctl = det.mix
    ? `<div class="mctl"><label>egg 주의 기준 <span class="mnum">혼합 지수 ≥ <input id="malert" type="number" step="0.1" value="${shown}"></span></label>
        <button class="btn sm ghost" id="mauto">부담 ${mpc(det.burden_target)}에 맞추기</button></div>`
    : `<div class="mctl"><label>모니터링 선 <span class="seg mini" id="mk">${det.lines.map((k) => `<button class="${k === MON.k ? "on" : ""}" data-k="${k}">${det.side === "upper" ? "상한 −" : "하한 +"}${k}σ</button>`).join("")}</span></label>
        ${hasGrid ? `<label>세는 단위 <span class="seg mini" id="munit"><button class="${byGrid ? "" : "on"}" data-u="egg">egg 전체</button><button class="${byGrid ? "on" : ""}" data-u="grid">가장 나쁜 그리드</button></span></label>` : ""}
        <label>egg 주의 기준 <span class="mnum">${byGrid ? "그 그리드의 " : ""}마지널 비율 ≥ <input id="malert" type="number" step="0.1" min="0" value="${shown}">%</span></label>
        <button class="btn sm ghost" id="mauto">부담 ${mpc(det.burden_target)}에 맞추기</button></div>`;
  const rule = det.with_rule === "above_median" ? "이 등급이 평소보다 많이 나온 egg" : `${esc(det.grade)} 나온 egg`;
  const tiles = [
    ["포착률", mpc(all.cap), `${rule} ${all.a}개 중 ${all.fa}개 주의${hasVal ? ` · 뒤 기간 ${mpc(val.cap)}` : ""}`],
    ["부담률", mpc(all.bur), `그 외 egg ${all.b}개 중 ${all.fb}개 주의${hasVal ? ` · 뒤 기간 ${mpc(val.bur)}` : ""}`],
    ["농축 배수", isFinite(all.lift) ? all.lift.toFixed(1) + "×" : "–", "주의 egg에서 이 등급이 나오는 비율 ÷ 전체에서의 비율"],
    det.mix ? ["구성", det.parts.length + "개 항목", "각 항목의 마지널 비율을 그 외 egg 기준으로 맞춰 가중 합"]
      : ["값 연속성", det.cut_off >= 0.00005 ? "끊김 " + mpc1(det.cut_off) : "모두 이어짐", `egg 분포와 끊긴 값만 제외 · 흩어진 점은 포함${posName(r) ? " · " + posName(r) : ""}`],
  ].map(([k, v, s]) => `<div class="mtile"><small>${k}</small><b>${v}</b><span>${s}</span></div>`).join("");
  const partsTbl = det.mix ? `<div class="mbox"><h4>혼합 구성<small>가중치는 각 항목이 등급 나온 egg를 가르는 정도에 비례</small></h4>
      <div class="mparts">${det.parts.map((p) => `<div><b class="mono">${esc(p.check)}</b><span class="tag ${MTYPE[p.type][2]}">${MTYPE[p.type][0]}</span>
        <span>${p.side === "upper" ? "상한 −" : "하한 +"}${p.line_k}σ 선</span><span class="mwt"><i style="width:${(p.weight * 100).toFixed(0)}%"></i></span><em class="mono">× ${p.weight.toFixed(2)}</em></div>`).join("")}</div></div>` : "";
  el.innerHTML = monHead(r) + (det.mix ? partsTbl : `<div class="mtwo">
      ${det.map ? `<div class="mbox"><h4>egg 한 장에서 본 모습<small>표본 중 이 등급이 나온 egg 하나</small></h4><div id="mmap"></div></div>` : ""}
      <div class="mbox"><h4>모니터링 선<small>판정 기준은 그대로 두고 안쪽에 선을 더함</small></h4><div id="mhist"></div></div></div>`)
    + ctl + `${det.grid ? `<div class="mbox"><h4>그리드로 본 모습<small>기본 선(${det.side === "upper" ? "상한 −" : "하한 +"}${det.grid.k}σ) 기준 · 표본 egg 전체를 겹침</small></h4><div id="mgrid"></div></div>` : ""}
    <div class="mbox"><h4>egg별 ${det.mix ? "혼합 지수" : byGrid ? "가장 나쁜 그리드의 마지널 비율" : "마지널 비율"}<small>egg 하나가 점 하나 · 주의 기준을 넘으면 오른쪽</small></h4><div id="mdots"></div></div>
    <div class="mtiles">${tiles}</div>
    <div class="mfoot">${hasVal ? "선과 주의 기준의 기본값은 앞 기간 egg로 정했고, '뒤 기간' 값은 나머지 egg에서 다시 잰 것입니다 · " : ""}egg ${x.length.toLocaleString()}개</div>`;
  bindMonHead(r, cur);
  $("#mpsum").innerHTML = pairSummary(r.theta, all.cap, all.bur, ((MON.data.decisions || {})[MON.key] || {}).status);
  if (!det.mix) { if (det.map) drawMonMap(det, line); drawMonHist(det, line); if (det.grid) drawMonGrid(det); }
  $$("#munit button").forEach((b) => b.onclick = () => {
    if (b.dataset.u === MON.unit) return;
    MON.unit = b.dataset.u;
    const g = MON.unit === "grid", k0 = g ? r.g_line_k : r.line_k, a0 = g ? r.g_alert : r.alert;
    if (k0 != null) { MON.k = +k0; MON.alert = +a0; }
    else { const a = monAlert((g ? E.gshares : E.shares)[String(MON.k)] || [], w, det.burden_target); if (a != null) MON.alert = a; }
    paintMon();
  });
  drawMonDots(det, x, w, unit);
  $$("#mk button").forEach((b) => b.onclick = () => {
    MON.k = +b.dataset.k;
    const a = monAlert(pick(MON.k), w, det.burden_target); if (a != null) MON.alert = a;
    paintMon();
  });
  $("#malert").onchange = (e) => { const v = +e.target.value; if (isFinite(v)) { MON.alert = det.mix ? v : v / 100; paintMon(); } };
  $("#mauto").onclick = () => { const a = monAlert(x, w, det.burden_target); if (a != null) { MON.alert = a; paintMon(); } };
}

/* one egg: every element at its position, coloured by where its value sits */
function drawMonMap(det, line) {
  const m = det.map, n = m.x.length, up = det.side === "upper";
  const xs = [...new Set(m.x)].sort((a, b) => a - b), ys = [...new Set(m.y)].sort((a, b) => a - b);
  const step = (a) => { let s = Infinity; for (let i = 1; i < a.length; i++) s = Math.min(s, a[i] - a[i - 1]); return isFinite(s) && s > 0 ? s : 1; };
  const sx = step(xs), sy = step(ys), nx = Math.round((xs[xs.length - 1] - xs[0]) / sx) + 1, ny = Math.round((ys[ys.length - 1] - ys[0]) / sy) + 1;
  const W = 300, c = Math.max(2, Math.min(W / nx, W / ny)), pad = c > 4 ? 1 : 0.4;
  let cells = "", nm = 0, nv = 0, edges = "";
  if (m.grid) {     // a line wherever the neighbour to the right or below belongs to another grid
    const at = new Map(); const X = (i) => Math.round((m.x[i] - xs[0]) / sx), Y = (i) => Math.round((ys[ys.length - 1] - m.y[i]) / sy);
    for (let i = 0; i < n; i++) at.set(X(i) * 4096 + Y(i), i);
    for (let i = 0; i < n; i++) {
      const cx = X(i), cy = Y(i), rt = at.get((cx + 1) * 4096 + cy), dn = at.get(cx * 4096 + cy + 1), o = pad / 2;
      if (rt != null && m.grid[rt] !== m.grid[i]) edges += `M${((cx + 1) * c - o).toFixed(1)},${(cy * c - o).toFixed(1)}v${c.toFixed(1)}`;
      if (dn != null && m.grid[dn] !== m.grid[i]) edges += `M${(cx * c - o).toFixed(1)},${((cy + 1) * c - o).toFixed(1)}h${c.toFixed(1)}`;
    }
  }
  for (let i = 0; i < n; i++) {
    const v = m.v[i], at = `x="${((m.x[i] - xs[0]) / sx * c).toFixed(1)}" y="${((ys[ys.length - 1] - m.y[i]) / sy * c).toFixed(1)}" width="${(c - pad).toFixed(1)}" height="${(c - pad).toFixed(1)}" rx="${c > 5 ? 1.5 : 0}"`;
    if (v == null) { cells += `<rect class="${m.grade[i] ? "g" : "n"}" ${at}/>`; continue; } nv++;
    const beyond = up ? v >= det.limit : v <= det.limit, marg = !beyond && !m.cut[i] && (up ? v >= line : v <= line);
    if (marg) nm++;
    const cls = m.grade[i] ? "g" : beyond ? "b" : m.cut[i] ? "x" : marg ? "m" : "s";
    cells += `<rect class="${cls}" ${at}/>`;
  }
  $("#mmap").innerHTML = `<svg class="mmap" viewBox="0 0 ${(nx * c).toFixed(0)} ${(ny * c).toFixed(0)}" style="max-width:${W}px">${cells}${edges ? `<path class="ge" d="${edges}"/>` : ""}</svg>
    <div class="mleg"><span><i class="s"></i>안정범위</span><span><i class="m"></i>마지널</span><span><i class="g"></i>${esc(det.grade)} 원소</span><span><i class="b"></i>기준 밖</span><span><i class="x"></i>끊긴 값</span><span><i class="n"></i>측정 안 함</span>${m.grid ? `<span><i class="gb"></i>그리드 경계</span>` : ""}</div>
    <div class="mcap2">이 egg의 마지널 비율 <b>${mpc1(nm / Math.max(nv, 1))}</b> · 위치가 모여 있든 흩어져 있든 모두 셉니다</div>`;
}

function drawMonHist(det, line) {
  const e = det.dist.edges, a = det.dist.all, g = det.dist.grade, W = 380, H = 230, L = 8, R = 8, T = 40, B = 24;
  const X = scale(e[0], e[e.length - 1], L, W - R), ma = Math.max(1, ...a), mg = Math.max(1, ...g), Y = (v, m) => H - B - (v / m) * (H - B - T);
  const stepPath = (arr, m) => arr.map((v, i) => `${i ? "L" : "M"}${X(e[i]).toFixed(1)},${Y(v, m).toFixed(1)}H${X(e[i + 1]).toFixed(1)}`).join("");
  const up = det.side === "upper", x0 = X(Math.min(line, det.limit)), x1 = X(Math.max(line, det.limit));
  const ticks = niceTicks(e[0], e[e.length - 1], 4).map((t) => `<text class="ax" x="${X(t).toFixed(1)}" y="${H - 8}" text-anchor="middle">${fmt(t, 2)}</text>`).join("");
  const lx = X(line), mx = X(det.limit);
  $("#mhist").innerHTML = `<svg class="mhist" viewBox="0 0 ${W} ${H}">
    <rect class="zone" x="${x0.toFixed(1)}" y="${T}" width="${(x1 - x0).toFixed(1)}" height="${H - B - T}"/>
    <path class="all" d="${stepPath(a, ma)}V${H - B}H${X(e[0]).toFixed(1)}Z"/>
    <path class="grd" d="${stepPath(g, mg)}"/>
    <line class="base" x1="${L}" x2="${W - R}" y1="${H - B}" y2="${H - B}"/>
    <line class="lim" x1="${mx.toFixed(1)}" x2="${mx.toFixed(1)}" y1="16" y2="${H - B}"/>
    <line class="mline" x1="${lx.toFixed(1)}" x2="${lx.toFixed(1)}" y1="31" y2="${H - B}"/><circle class="mline" cx="${lx.toFixed(1)}" cy="33" r="3.5"/>
    <text class="lb lim" x="${mx.toFixed(1)}" y="12" text-anchor="${mx > W * 0.7 ? "end" : mx < W * 0.3 ? "start" : "middle"}">판정 ${up ? "상한" : "하한"} ${fmt(det.limit, 3)}</text>
    <text class="lb mline" x="${lx.toFixed(1)}" y="27" text-anchor="${lx > W * 0.7 ? "end" : lx < W * 0.3 ? "start" : "middle"}">모니터링 선 ${fmt(line, 3)}</text>
    ${ticks}</svg>
    <div class="mleg"><span><i class="s"></i>전체 원소</span><span><i class="gl"></i>${esc(det.grade)} 원소 (자체 높이)</span><span><i class="m"></i>마지널 구간</span></div>`;
}

/* the marginal elements of every sample egg laid over each other: by grid (same grid on every egg)
   and folded into one grid (same place in every grid). Colour = marginal rate, dot = where the grade occurs */
function drawMonGrid(det) {
  const g = det.grid, r = MON.data.rows.find((x) => mkey(x) === MON.key);
  const heat = (h, title, note, cell) => {
    if (!h) return "";
    // colour and dots are relative to the average place: an even spread stays pale, a place at 4x the average is darkest
    const tot = h.n.reduce((a, b) => a + b, 0) || 1, avg = (arr) => Math.max(1e-9, arr.reduce((a, v, i) => a + v * h.n[i], 0) / tot);
    const am = avg(h.marg), ag = avg(h.grade), W = h.nx * cell, H = h.ny * cell, nmax = Math.max(...h.n);
    let out = "";
    for (let ix = 0; ix < h.nx; ix++) for (let iy = 0; iy < h.ny; iy++) {
      const i = ix * h.ny + iy; if (!h.n[i]) continue;
      if (h.n[i] < 0.25 * nmax) {   // a grid cut by the edge of the egg: too few elements to read a rate from
        out += `<rect x="${ix * cell + 0.5}" y="${(h.ny - 1 - iy) * cell + 0.5}" width="${cell - 1}" height="${cell - 1}" rx="2" fill="none" stroke="var(--line-2)" stroke-dasharray="2 2"><title>원소가 적어 제외</title></rect>`;
        continue;
      }
      const t = Math.max(0, Math.min(1, (h.marg[i] / am - 1) / 3)), gr = h.grade[i] / ag, x = ix * cell, y = (h.ny - 1 - iy) * cell;
      out += `<rect x="${x + 0.5}" y="${y + 0.5}" width="${cell - 1}" height="${cell - 1}" rx="2" fill="${mixHex("#f3e3d3", "#c86a00", t)}"><title>마지널 ${mpc1(h.marg[i])} · 등급 ${mpc1(h.grade[i])}</title></rect>`;
      if (gr >= 2) out += `<circle cx="${x + cell / 2}" cy="${y + cell / 2}" r="${Math.min(cell * 0.3, 1.5 + gr * 0.5).toFixed(1)}" fill="var(--lo)"/>`;
    }
    return `<div class="mgh"><b>${title}</b><svg viewBox="0 0 ${W} ${H}" style="width:${Math.min(W, 230)}px">${out}</svg><small>${note}</small></div>`;
  };
  const lift = (v) => (v != null && isFinite(v) ? v.toFixed(1) + "배" : "–");
  const mate = g.mate_with != null && g.mate_expected != null
    ? `<div class="mcap2">등급이 나온 그리드의 <b>나머지 원소</b> 마지널 비율 <b>${mpc1(g.mate_with)}</b> · 같은 egg의 다른 그리드 <b>${mpc1(g.mate_expected)}</b>${g.mate_expected > 0 ? ` (${(g.mate_with / g.mate_expected).toFixed(1)}배)` : ""}</div>` : "";
  $("#mgrid").innerHTML = `<div class="mghw">
      ${heat(g.stack, "egg를 겹쳐 그리드별로", `한 칸 = 그리드 하나 · 몇 곳에 몰린 정도 ${lift(g.stack_lift)}`, Math.max(12, Math.min(30, Math.floor(220 / Math.max(g.stack.nx, g.stack.ny)))))}
      ${heat(g.fold, "그리드를 겹쳐 한 장으로", `한 칸 = 그리드 안의 한 자리 · 몰린 정도 ${lift(g.fold_lift)}`, g.fold ? Math.max(12, Math.min(34, Math.floor(220 / Math.max(g.fold.nx, g.fold.ny)))) : 0)}
      <div class="mgt"><span class="tag side">${GTYPE[g.grid_type] || (r && posName(r)) || "그리드와 무관"}</span>
        <small>칸 색 = 마지널 비율이 평균보다 높은 정도 · 점 = ${esc(det.grade)} 원소가 평균의 2배 넘게 나온 곳<br>이웃끼리 같이 마지널인 정도: 그리드 안이 경계 너머의 ${g.align_ratio != null && isFinite(g.align_ratio) ? g.align_ratio.toFixed(1) + "배" : "–"}</small></div>
    </div>${mate}`;
}

/* eggs as stacked dots along the value axis, the two groups one above the other */
function drawMonDots(det, x, w, unit) {
  const W = 720, L = 128, R = 16, rowH = 80, B = 24, cols = 84;
  const sorted = [...x].sort((p, q) => p - q), q99 = sorted[Math.floor(sorted.length * 0.99)] || 0;
  const lo = det.mix ? Math.min(sorted[0], 0) : 0, hi = Math.max(q99, MON.alert * 1.6, lo + 1e-6);
  const X = scale(lo, hi, L, W - R), bin = (v) => Math.max(0, Math.min(cols - 1, Math.floor((Math.min(v, hi) - lo) / (hi - lo) * (cols - 1))));
  const cnt = [new Array(cols).fill(0), new Array(cols).fill(0)];
  for (let i = 0; i < x.length; i++) cnt[w[i] ? 1 : 0][bin(x[i])]++;
  const r = 3, cap = Math.floor((rowH - 22) / (2 * r + 1));
  const tot = [cnt[0].reduce((s, v) => s + v, 0), cnt[1].reduce((s, v) => s + v, 0)];
  const group = (gi, base, cls) => cnt[gi].map((n, c) => {
    let s = ""; const k = Math.min(n, cap), cx = L + (c + 0.5) * (W - R - L) / cols;
    for (let j = 0; j < k; j++) s += `<circle class="${cls}" cx="${cx.toFixed(1)}" cy="${(base - r - j * (2 * r + 1)).toFixed(1)}" r="${r}"/>`;
    if (n > cap) s += `<text class="over" x="${cx.toFixed(1)}" y="${(base - cap * (2 * r + 1) - 4).toFixed(1)}" text-anchor="middle">${n}</text>`;   // taller than the row: the count instead
    return s;
  }).join("");
  const y0 = rowH, y1 = rowH * 2 + 10, H = y1 + B, ax = X(MON.alert);
  const ticks = niceTicks(lo, hi, 5).map((t) => `<text class="ax" x="${X(t).toFixed(1)}" y="${H - 6}" text-anchor="middle">${det.mix ? fmt(t, 1) : (t * 100).toFixed(hi < 0.05 ? 1 : 0) + "%"}</text>`).join("");
  const other = det.with_rule === "above_median" ? "그 외 egg" : `${det.grade} 없는 egg`, withL = det.with_rule === "above_median" ? `${det.grade} 많은 egg` : `${det.grade} 나온 egg`;
  $("#mdots").innerHTML = `<svg class="mdots" viewBox="0 0 ${W} ${H}">
    <line class="base" x1="${L}" x2="${W - R}" y1="${y0}" y2="${y0}"/><line class="base" x1="${L}" x2="${W - R}" y1="${y1}" y2="${y1}"/>
    ${group(0, y0, "o")}${group(1, y1, "w")}
    <line class="alert" x1="${ax.toFixed(1)}" x2="${ax.toFixed(1)}" y1="6" y2="${y1 + 4}"/>
    <text class="lb" x="${(ax + 6).toFixed(1)}" y="12" text-anchor="${ax > W * 0.75 ? "end" : "start"}" dx="${ax > W * 0.75 ? -12 : 0}">egg 주의 기준 ${det.mix ? MON.alert.toFixed(2) : (MON.alert * 100).toFixed(mdig(MON.alert)) + "%"} →</text>
    <text class="gl o" x="0" y="${y0 - 26}">${esc(other)}</text><text class="gn" x="0" y="${y0 - 8}">${tot[0].toLocaleString()}개</text>
    <text class="gl w" x="0" y="${y1 - 26}">${esc(withL)}</text><text class="gn" x="0" y="${y1 - 8}">${tot[1].toLocaleString()}개</text>
    ${ticks}</svg>`;
}

/* per grade: is a definition confirmed, picked as a candidate, or still open */
function monState(d) {
  const dec = d.decisions || {}, keys = Object.keys(dec), grades = [...new Set((d.rows || []).map((r) => r.group_grade))];
  const state = grades.map((g) => {
    const ks = keys.filter((k) => k.startsWith(g + "|")), ok = ks.filter((k) => dec[k].status === "confirmed").length, ca = ks.filter((k) => dec[k].status === "candidate").length;
    return `<a class="mgs ${ok ? "ok" : ca ? "ca" : ""}" href="#monitor/${encodeURIComponent(g)}">${gdot(g)}<b class="mono">${esc(g)}</b><em>${ok ? `확정 ${ok}` : ca ? `후보 ${ca}` : "정의 없음"}</em></a>`;
  }).join("");
  return { grades, state, done: grades.filter((g) => keys.some((k) => k.startsWith(g + "|") && dec[k].status === "confirmed")).length };
}

/* summary screen: where the definitions stand, and a self-check of the method on what is already known:
   a grade's own gate item should come out as a signal for that grade */
async function overviewMon(rows) {
  const at = location.hash;
  let d = null;
  try { d = await loadMonitor(); } catch (e) { /* optional */ }
  if (location.hash !== at || !$("#view")) return;
  const own = rows.filter((r) => r.case_type === "case1" || r.case_type === "case1_weak"), hit = own.filter((r) => r.case_type === "case1");
  const miss = own.filter((r) => r.case_type === "case1_weak").slice(0, 6);
  const self = own.length ? `<div class="selfchk"><b>자가 점검</b> 등급 자신의 판정항목이 신호로 다시 잡힌 비율
      <b class="mono">${hit.length}/${own.length}</b> (${(hit.length / own.length * 100).toFixed(0)}%)${tip("이미 아는 관계(등급 × 그 등급의 판정항목)를 이 분석이 다시 찾아내는지 본 것입니다. 낮으면 기간이 짧거나 그 등급의 원소가 적은 경우가 많습니다")}
      ${miss.length ? `<small>못 잡은 예: ${miss.map((r) => `<a class="lnk mono" href="#signals?c=case1_weak">${esc(r.group_grade)}×${esc(r.check_code)}</a>`).join(" · ")}${own.length - hit.length > miss.length ? " …" : ""}</small>` : ""}</div>` : "";
  let body = "";
  if (d && d.available) {
    const st = monState(d);
    body = `<h3>등급별 모니터링 정의<small>${st.grades.length}개 등급 중 ${st.done}개 확정</small><span class="sp"></span><a class="lnk" href="#decided">확정 목록 ›</a></h3><div class="mgsw">${st.state}</div>`;
  }
  if (!body && !self) return;
  const el = document.createElement("div");
  el.className = "card ovmon";
  el.innerHTML = body + self;
  $("#view").appendChild(el);
}

/* ------------------------------------------------------------ decided list */
async function viewDecided() {
  const d = await loadMonitor(), dec = d.decisions || {}, keys = Object.keys(dec);
  const { grades, state, done } = monState(d);
  const order = ["confirmed", "candidate", "hold", "excluded"];
  const rowsOf = (s) => keys.filter((k) => dec[k].status === s).sort().map((k) => {
    const v = dec[k], [g, c] = k.split("|"), t = MTYPE[v.type] || ["", "", ""];
    const def = v.type === "mix" ? `혼합 지수 ≥ ${(+v.alert).toFixed(2)}` : v.line_k != null ? `${v.side === "upper" ? "상한 −" : "하한 +"}${v.line_k}σ (${fmt(v.line, 3)}) · ${v.unit === "grid" ? "가장 나쁜 그리드의 " : ""}마지널 비율 ≥ ${mpc1(v.alert)}` : "–";
    return `<tr data-k="${esc(k)}"><td>${gdot(g)}<span class="mono">${esc(g)}</span></td><td><a class="lnk mono" href="#monitor/${encodeURIComponent(k)}">${esc(c)}</a></td>
      <td><span class="tag ${t[2]}">${t[0]}</span></td><td>${def}</td><td class="num">${mpc(v.capture)}${v.val_capture != null ? `<small> · ${mpc(v.val_capture)}</small>` : ""}</td>
      <td class="num">${mpc(v.burden)}${v.val_burden != null ? `<small> · ${mpc(v.val_burden)}</small>` : ""}</td><td class="memo">${esc(v.memo || "")}</td>
      <td><select class="dsel">${order.map((o) => `<option value="${o}" ${o === s ? "selected" : ""}>${MSTAT[o][0]}</option>`).join("")}<option value="">지우기</option></select></td></tr>`;
  }).join("");
  const blocks = order.map((s) => { const r = rowsOf(s); return r ? `<h4 class="dh"><span class="mst ${MSTAT[s][1]}">${MSTAT[s][0]}</span>${keys.filter((k) => dec[k].status === s).length}건</h4>
    <table class="dtbl"><colgroup><col style="width:92px"><col><col style="width:118px"><col style="width:30%"><col style="width:112px"><col style="width:112px"><col style="width:17%"><col style="width:96px"></colgroup><thead><tr><th>등급</th><th>항목</th><th>유형</th><th>정의</th><th class="num">포착률<small> · 뒤 기간</small></th><th class="num">부담률<small> · 뒤 기간</small></th><th>메모</th><th>판단</th></tr></thead><tbody>${r}</tbody></table>` : ""; }).join("");
  view(`<div class="card"><h3>등급별 정의 현황<small>${grades.length ? `${grades.length}개 등급 중 ${done}개 확정` : ""}</small><span class="sp"></span>
      <button class="btn sm" id="dxl">엑셀로 내보내기</button></h3><div class="mgsw">${state || `<span class="mnone">아직 후보가 계산되지 않았습니다</span>`}</div><div id="dmsg"></div></div>
    <div class="card">${keys.length ? blocks : `<div class="empty">아직 담은 정의가 없습니다 · <a class="lnk" href="#monitor">모니터링 정의</a>에서 후보를 보고 후보 · 확정 · 보류 · 제외로 담으세요</div>`}</div>`);
  $$(".dsel").forEach((s) => s.onchange = async () => {
    const k = s.closest("tr").dataset.k;
    try { await api.post("/api/decision", { ...dec[k], key: k, status: s.value }); navCount(); viewDecided(); } catch (e) { notify(e.message); }
  });
  $("#dxl").onclick = async () => {
    try {
      const r = await api.post("/api/export_excel");
      $("#dmsg").innerHTML = r.ok === false ? `<span class="bad-t">${esc(r.message || "")}</span>` : `<span class="ok-t">내보냈습니다</span> <a class="lnk" href="/download/${encodeURIComponent(r.name || "")}">${esc(r.name || "")}</a> · '모니터링 정의'와 '확정 목록' 시트`;
    } catch (e) { notify(e.message); }
  };
}

/* confirmed count next to the menu entry */
async function navCount() {
  try {
    const d = MON.data || await loadMonitor(), n = Object.values(d.decisions || {}).filter((v) => v.status === "confirmed").length;
    const a = $('#nav a[href="#decided"]'); if (!a) return;
    let b = a.querySelector(".nc"); if (!b) { b = document.createElement("span"); b.className = "nc"; a.appendChild(b); }
    b.textContent = n || "";
  } catch (e) { /* the list is optional */ }
}
