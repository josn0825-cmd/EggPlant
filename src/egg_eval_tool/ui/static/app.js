/* egg_eval_tool console. Views depend only on section-6 result tables (fixture or real). */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const api = {
  async get(p) { const r = await fetch(p); const j = await r.json(); if (!r.ok || j.error) throw new Error(j.error || r.statusText); return j; },
  async post(p, b) {
    const r = await fetch(p, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b || {}) });
    const j = await r.json(); if (!r.ok || j.error) throw new Error(j.error || r.statusText); return j;
  },
};
const TITLES = { overview: "대시보드", run: "실행", ranking: "중요도 랭킹", grade: "등급별 분석", cases: "CASE 분류", firstfail: "판정 기여",
  proposals: "기준 제안", sweetspot: "스윗스팟", evidence: "근거 패키지", storage: "저장소", config: "설정" };
const STATE = { running: "실행 중", paused: "일시정지", stopping: "정지 중", stopped: "정지됨", completed: "완료", partial: "부분 완료", failed: "실패", idle: "대기" };
const CASE = { case1: ["판정항목", "c1"], case2: ["타 등급 판정", "c2"], case3: ["신규 후보", "c3"], case1_weak: ["재검토", "cw"] };
let STATUS = null, TIMER = null, SRC = "";


function caseTag(c) { const v = CASE[c]; return v ? `<span class="tag ${v[1]}">${v[0]}</span>` : ""; }
function dirTag(theta) { return theta < 0 ? `<span class="tag cw">낮음 ▼</span>` : `<span class="tag c3">높음 ▲</span>`; }
function notify(msg, err = true) {
  let t = $("#toast");
  if (!t) { t = document.createElement("div"); t.id = "toast"; document.body.appendChild(t); }
  t.className = err ? "err" : ""; t.textContent = msg; t.style.display = "block";
  clearTimeout(t._h); t._h = setTimeout(() => { t.style.display = "none"; }, 4500);
}
function setSource(s) {
  SRC = s;
  $("#src").innerHTML = s === "result" ? `<span class="tag real">실제 결과</span>` : s ? `<span class="tag fx" title="M2/M3 연산 전 고정 결과">Fixture</span>` : "";
}
function view(html) { $("#view").innerHTML = html; }

/* inline-bar list: cols = [{w, html(row)}], fill(row) -> 0..1, color */
function list(rows, cols, opts = {}) {
  if (!rows.length) return `<div class="empty">없음</div>`;
  const tpl = cols.map((c) => c.w).join(" ");
  const head = opts.head === false ? "" : `<div class="lh" style="grid-template-columns:${tpl}">${cols.map((c) => `<span class="${c.r ? "r" : ""}">${c.h || ""}</span>`).join("")}</div>`;
  return head + `<div class="list">${rows.map((r, i) => {
    const f = opts.fill ? Math.max(0, Math.min(1, opts.fill(r))) : 0;
    const col = opts.color ? opts.color(r) : "var(--hi-bg)";
    return `<div class="row" data-i="${i}" style="grid-template-columns:${tpl}">${f ? `<span class="fill" style="width:${(f * 100).toFixed(1)}%;background:${col}"></span>` : ""}${cols.map((c) => `<span class="${c.cls || ""}">${c.html(r, i)}</span>`).join("")}</div>`;
  }).join("")}</div>`;
}
function bindList(root, rows, fn) { $$(".row[data-i]", root).forEach((el) => el.addEventListener("click", () => fn(rows[+el.dataset.i]))); }
function table(cols, rows, opts = {}) {
  if (!rows.length) return `<div class="empty">없음</div>`;
  return `<div class="scroll"><table><thead><tr>${cols.map((c) => `<th class="${c.n ? "n" : ""}">${c.h}</th>`).join("")}</tr></thead><tbody>${rows.map((r, i) =>
    `<tr class="${opts.click ? "click" : ""} ${opts.rowClass ? opts.rowClass(r) : ""}" data-i="${i}">${cols.map((c) => `<td class="${c.n ? "n" : ""}">${c.html(r)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
function bindTable(root, rows, fn) { $$("tr[data-i]", root).forEach((el) => el.addEventListener("click", () => fn(rows[+el.dataset.i]))); }
const pct = (v) => fmt(v * 100, 1) + "%";


function impactTable(rows) {
  return table([
    { h: "등급", html: (x) => `<span class="nm">${x.grade_code === "good_loss" ? "정상 손실" : esc(x.grade_code)}</span>` },
    { h: "지표", html: (x) => `<span class="dim">${x.metric === "ratio" ? "비율" : "egg당 개수"}</span>` },
    { h: "현행", n: 1, html: (x) => fmt(x.cur_value, 4) }, { h: "변경 후", n: 1, html: (x) => fmt(x.new_value, 4) },
    { h: "증감", n: 1, html: (x) => `<span class="${x.delta > 0 ? "bad-t" : "ok-t"}">${x.delta > 0 ? "▲" : "▼"} ${fmt(Math.abs(x.delta), 4)}</span>` },
    { h: "목표", n: 1, html: (x) => x.target_value == null ? `<span class="dim">–</span>` : fmt(x.target_value, 4) },
    { h: "상태", html: (x) => x.status === "met" ? `<span class="tag c3">달성</span>` : x.status === "exceeded" ? `<span class="tag cw">초과</span>` : "" },
    { h: "", html: (x) => x.side_effect ? `<span class="tag cw">⚠ 부작용</span>` : "" }], rows, { rowClass: (x) => x.side_effect ? "warn" : "" });
}

/* ------------------------------------------------------------ header */
async function refreshHeader() {
  try {
    STATUS = await api.get("/api/status");
    const st = STATUS.status || {};
    const s = STATUS.worker_alive ? (st.state || "running") : (st.state || "idle");
    const p = $("#state");
    p.className = "pill " + s;
    p.lastElementChild.textContent = (STATE[s] || s) + (st.units_total ? ` · ${st.units_done}/${st.units_total}` : "");
    $("#foot").textContent = `job ${STATUS.job_id}`;
    $("#ver").textContent = `v${STATUS.version} · M1`;
  } catch (e) { /* server restarting */ }
}

/* ------------------------------------------------------------ drawer */
function closeDrawer() { $("#drawer").classList.remove("open"); $("#scrim").classList.remove("on"); }
async function openDetail(grade, check) {
  $("#drawer").classList.add("open"); $("#scrim").classList.add("on");
  $("#drawer-body").innerHTML = `<div class="empty">…</div>`;
  try {
    const [d, cs] = await Promise.all([
      api.get(`/api/detail?grade=${encodeURIComponent(grade)}&check=${encodeURIComponent(check)}`),
      api.get(`/api/table/case_table?group_grade=${encodeURIComponent(grade)}&check_code=${encodeURIComponent(check)}&limit=1`)]);
    const m = d.meta || {};
    const c = cs.rows[0];
    const st = [["효과 δ", m.theta_shrunk], ["score A", m.score], ["lfsr", m.lfsr], ["안정성 π", m.pi_stability],
      ["n", m.n_total], ["n_eff", m.n_eff_total], ["τ²", m.tau2], ["마지널 σ", m.margin_sigma]];
    $("#drawer-body").innerHTML = `<h2>${esc(grade)} <em>×</em> ${esc(check)}</h2>
      <div class="bar">${caseTag(c && c.case_type)} ${m.theta_shrunk != null ? dirTag(m.theta_shrunk) : ""} <span class="tag ${d.source === "result" ? "real" : "fx"}">${d.source === "result" ? "실제 결과" : "Fixture"}</span></div>
      <div class="stats">${st.map(([k, v]) => `<div class="stat"><div class="k">${k}</div><div class="v">${fmt(v, 3)}</div></div>`).join("")}</div>
      <div class="card" style="margin-bottom:14px"><h3>분포</h3><div id="d-hist"></div></div>
      <div class="card"><h3>tray별 효과</h3><div id="d-trend"></div></div>`;
    histCompare($("#d-hist"), d.dist);
    trendChart($("#d-trend"), d.trend);
  } catch (e) { $("#drawer-body").innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}

/* ------------------------------------------------------------ views */
const V = {
  async overview() {
    const [o, imp, meta, cases] = await Promise.all([api.get("/api/overview"), api.get("/api/table/importance?limit=400&sort=importance_volume"),
      api.get("/api/table/meta_assoc?limit=100000&min_score=0.0000001"), api.get("/api/table/case_table?limit=100000")]);
    setSource(o.source);
    const s = (STATUS || {}).status || {};
    const cmap = new Map(cases.rows.map((r) => [r.group_grade + "|" + r.check_code, r.case_type]));
    const case3 = cases.rows.filter((r) => r.case_type === "case3").sort((a, b) => b.score - a.score);
    const perGrade = o.per_grade.filter((g) => g.n_first_fail).sort((a, b) => b.n_first_fail - a.n_first_fail);
    const nsig = meta.rows.length;
    const kpi = (k, v, sub, color, m) => `<div class="card kpi s3"><div class="glow" style="background:${color}"></div><div class="k"><i style="background:${color}"></i>${k}</div><div class="v">${v}${sub ? `<small>${sub}</small>` : ""}</div>${m != null ? `<div class="m"><div style="width:${(m * 100).toFixed(1)}%"></div></div>` : ""}</div>`;
    view(`<div class="grid">
        ${kpi("처리 tray", s.units_done ?? 0, "/ " + (s.units_total ?? "–"), "var(--accent)", s.units_total ? s.units_done / s.units_total : 0)}
        ${kpi("분석 등급", o.grades.length, "", "var(--s3)")}
        ${kpi("유의 신호", nsig, "쌍", "var(--s4)")}
        ${kpi("신규 후보", case3.length, "CASE3", "var(--lo)")}
      </div>
      <div class="grid">
        <div class="card s8"><h3>신호 맵<span class="sp"></span><span class="legend" style="margin:0"><span><i style="background:${C.tealRamp[5]}"></i>등급군 높음</span><span><i style="background:${C.coralRamp[5]}"></i>등급군 낮음</span></span></h3><div id="map"></div></div>
        <div class="card s4"><h3>등급별 불합격<span class="sp"></span><small>${perGrade.reduce((a, r) => a + r.n_first_fail, 0).toLocaleString()}</small></h3><div id="grades"></div></div>
      </div>
      <div class="grid">
        <div class="card s6"><h3>중요 항목 Top 10</h3><div id="top"></div></div>
        <div class="card s6"><h3>신규 기준 후보</h3><div id="new"></div></div>
      </div>`);
    // signal map
    const topChecks = imp.rows.filter((r) => r.importance_volume > 0).slice(0, 18).map((r) => r.check_code);
    case3.forEach((r) => { if (!topChecks.includes(r.check_code)) topChecks.push(r.check_code); });
    const cells = meta.rows.filter((r) => topChecks.includes(r.check_code)).map((r) => ({ g: r.group_grade, c: r.check_code, score: r.score, dir: r.theta_shrunk, case: (CASE[cmap.get(r.group_grade + "|" + r.check_code)] || [""])[0] }));
    const grades = perGrade.map((g) => g.group_grade).filter((g) => cells.some((c) => c.g === g));
    signalMap($("#map"), cells, grades, topChecks, openDetail);
    const gmax = Math.max(...perGrade.map((r) => r.n_first_fail), 1);
    const gRows = perGrade.slice(0, 11);
    $("#grades").innerHTML = list(gRows, [{ w: "70px", html: (r) => `<span class="nm">${esc(r.group_grade)}</span>` }, { w: "1fr", html: (r) => `<span class="dim">신호 ${r.n_sig}</span>` },
      { w: "70px", r: 1, cls: "num", html: (r) => r.n_first_fail.toLocaleString() }], { head: false, fill: (r) => r.n_first_fail / gmax, color: () => "var(--s3-bg)" });
    bindList($("#grades"), gRows, (r) => { location.hash = "#grade/" + r.group_grade; });
    const top = imp.rows.filter((r) => r.importance_volume > 0).slice(0, 10), tmax = Math.max(...top.map((r) => r.importance_volume), 1e-9);
    $("#top").innerHTML = list(top, [{ w: "28px", html: (r, i) => `<span class="dim mono">${i + 1}</span>` }, { w: "1fr", html: (r) => `<span class="nm">${esc(r.check_code)}</span>` },
      { w: "70px", html: (r) => `<span class="dim mono">${esc(r.best_grade)}</span>` }, { w: "90px", html: (r) => caseTag(r.case_type) }, { w: "64px", r: 1, cls: "num", html: (r) => fmt(r.importance_volume, 3) }],
    { head: false, fill: (r) => r.importance_volume / tmax });
    bindList($("#top"), top, (r) => openDetail(r.best_grade, r.check_code));
    const nw = case3.slice(0, 10), nmax = Math.max(...nw.map((r) => r.score), 1e-9);
    $("#new").innerHTML = list(nw, [{ w: "70px", html: (r) => `<span class="nm">${esc(r.group_grade)}</span>` }, { w: "1fr", html: (r) => `<span class="nm">${esc(r.check_code)}</span>` },
      { w: "70px", html: (r) => r.two_sided_dir === "low" ? `<span class="tag cw">낮음 ▼</span>` : `<span class="tag c3">높음 ▲</span>` }, { w: "64px", r: 1, cls: "num", html: (r) => fmt(r.score, 3) }],
    { head: false, fill: (r) => r.score / nmax, color: (r) => r.two_sided_dir === "low" ? "var(--lo-bg)" : "var(--hi-bg)" });
    bindList($("#new"), nw, (r) => openDetail(r.group_grade, r.check_code));
  },

  async run() {
    setSource("");
    const draw = async () => {
      const st = await api.get("/api/status"); STATUS = st;
      const s = st.status || {}, p = s.units_total ? (s.units_done || 0) / s.units_total : 0;
      const stg = s.stages || {}, ph = s.phase || "";
      const step = (code, name, done, now) => `<div class="step ${done ? "done" : now ? "now" : ""}"><div class="t">${code}</div><div class="n">${name}</div></div>`;
      if (!location.hash.startsWith("#run")) return;
      view(`<div class="grid"><div class="card s12" style="display:flex;gap:32px;align-items:center;flex-wrap:wrap">
          ${ring(p, fmt(p * 100, 0) + "%", `${s.units_done ?? 0} / ${s.units_total ?? "–"} tray`)}
          <div style="flex:1;min-width:280px">
            <div class="bar">
              <button class="btn pri" data-cmd="start" ${st.worker_alive ? "disabled" : ""}><svg viewBox="0 0 24 24" fill="currentColor"><path d="M7 5l12 7-12 7z"/></svg>시작</button>
              <button class="btn" data-cmd="pause" ${st.worker_alive ? "" : "disabled"}><svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>일시정지</button>
              <button class="btn" data-cmd="resume">재개</button>
              <button class="btn" data-cmd="stop" ${st.worker_alive ? "" : "disabled"}>중지</button>
            </div>
            <div class="kv">
              <div class="stat"><div class="k">worker</div><div class="v">${s.workers ?? "–"}</div></div>
              <div class="stat"><div class="k">tray당</div><div class="v">${s.avg_unit_seconds ? fmt(s.avg_unit_seconds, 1) + "s" : "–"}</div></div>
              <div class="stat"><div class="k">남은 시간</div><div class="v">${s.eta_seconds ? fmt(s.eta_seconds / 60, 0) + "분" : "–"}</div></div>
            </div></div></div></div>
        <div class="grid"><div class="card s12"><h3>단계</h3><div class="steps">
          ${step("S0", "검증", !!stg.S0_validate, ph === "S0_validate")}
          ${step("S1", "프로파일", !!stg.S1_coverage, ph === "S1_coverage")}
          ${step("S2", "tray 통계", ph === "S2_done", ph === "S2_unit_association")}
          ${step("S3–S8", "집계 · 기준 (M2+)", false, false)}
        </div></div></div>
        <div class="grid"><div class="card s12"><h3>로그</h3><div class="log">${(st.log || []).slice().reverse().map((l) =>
          `<div><b>${new Date(l.ts * 1000).toLocaleTimeString()}</b>${esc(l.event)} ${esc(l.unit || l.stage || "")} ${esc(l.error || "")}</div>`).join("")}</div></div></div>`);
      $$("button[data-cmd]").forEach((b) => b.addEventListener("click", async () => {
        b.disabled = true;
        try { await api.post("/api/control", { command: b.dataset.cmd }); } catch (e) { notify(e.message); }
        setTimeout(() => draw().catch(() => {}), 600);
      }));
    };
    await draw();
    TIMER = setInterval(() => draw().catch(() => {}), 2000);
  },

  async ranking(param) {
    const mode = param === "critical" ? "critical" : "volume", key = "importance_" + mode;
    const t = await api.get(`/api/table/importance?limit=400&sort=${key}`);
    setSource(t.source);
    const rows = t.rows.filter((r) => r[key] > 0), max = Math.max(...rows.map((r) => r[key]), 1e-9);
    view(`<div class="bar"><div class="seg"><button data-m="volume" class="${mode === "volume" ? "on" : ""}">물량 기준</button><button data-m="critical" class="${mode === "critical" ? "on" : ""}">강한 신호</button></div></div>
      <div class="card">${list(rows, [{ w: "36px", h: "#", html: (r, i) => `<span class="dim mono">${i + 1}</span>` }, { w: "minmax(120px,1fr)", h: "평가항목", html: (r) => `<span class="nm">${esc(r.check_code)}</span>` },
        { w: "90px", h: "최강 등급", html: (r) => `<span class="mono dim">${esc(r.best_grade)}</span>` }, { w: "110px", h: "CASE", html: (r) => caseTag(r.case_type) },
        { w: "90px", h: mode === "volume" ? "강한 신호" : "물량", r: 1, cls: "num", html: (r) => `<span class="dim">${fmt(r[mode === "volume" ? "importance_critical" : "importance_volume"], 3)}</span>` },
        { w: "90px", h: mode === "volume" ? "물량" : "강한 신호", r: 1, cls: "num", html: (r) => fmt(r[key], 3) }], { fill: (r) => r[key] / max })}</div>`);
    $$("[data-m]").forEach((b) => b.onclick = () => { location.hash = "#ranking/" + b.dataset.m; });
    bindList($("#view"), rows, (r) => openDetail(r.best_grade, r.check_code));
  },

  async grade(param) {
    const o = await api.get("/api/overview");
    const g = param || o.per_grade.slice().sort((a, b) => (b.n_first_fail || 0) - (a.n_first_fail || 0))[0].group_grade;
    const mode = new URLSearchParams(location.hash.split("?")[1] || "").get("m") || "A", key = mode === "A" ? "score" : "score_C";
    const [t, cs] = await Promise.all([api.get(`/api/table/meta_assoc?group_grade=${encodeURIComponent(g)}&limit=500&sort=${key}`),
      api.get(`/api/table/case_table?group_grade=${encodeURIComponent(g)}&limit=500`)]);
    setSource(t.source);
    const cmap = Object.fromEntries(cs.rows.map((r) => [r.check_code, r.case_type]));
    const rows = t.rows.filter((r) => r[key] > 0), max = Math.max(...rows.map((r) => r[key]), 1e-9);
    const grades = o.per_grade.slice().sort((a, b) => (b.n_first_fail || 0) - (a.n_first_fail || 0));
    const div = (th) => { const w = Math.min(Math.abs(th), 1) * 50; return `<span class="div"><span>${th < 0 ? `<b style="right:0;width:${w * 2}%;background:var(--lo)"></b>` : ""}</span><span>${th >= 0 ? `<b style="left:0;width:${w * 2}%;background:var(--hi)"></b>` : ""}</span></span>`; };
    view(`<div class="chips" style="margin-bottom:14px">${grades.map((x) => `<button class="chip ${x.group_grade === g ? "on" : ""}" data-g="${esc(x.group_grade)}">${esc(x.group_grade)}<em>${x.n_sig}</em></button>`).join("")}</div>
      <div class="bar"><div class="seg"><button data-m="A" class="${mode === "A" ? "on" : ""}">설명력 A</button><button data-m="C" class="${mode === "C" ? "on" : ""}">마지널 위험 C</button></div></div>
      <div class="card">${list(rows, [{ w: "minmax(120px,1fr)", h: "평가항목", html: (r) => `<span class="nm">${esc(r.check_code)}</span>` },
        { w: "130px", h: "방향 · 효과", html: (r) => div(r.theta_shrunk) }, { w: "60px", h: "δ", r: 1, cls: "num", html: (r) => fmt(r.theta_shrunk, 2) },
        { w: "100px", h: "CASE", html: (r) => caseTag(cmap[r.check_code]) }, { w: "56px", h: "π", r: 1, cls: "num", html: (r) => `<span class="dim">${fmt(r.pi_stability, 2)}</span>` },
        { w: "80px", h: mode === "A" ? "score A" : "score C", r: 1, cls: "num", html: (r) => fmt(r[key], 3) }], { fill: (r) => r[key] / max })}</div>`);
    $$(".chip").forEach((b) => b.onclick = () => { location.hash = `#grade/${b.dataset.g}?m=${mode}`; });
    $$("[data-m]").forEach((b) => b.onclick = () => { location.hash = `#grade/${g}?m=${b.dataset.m}`; });
    bindList($("#view"), rows, (r) => openDetail(g, r.check_code));
    const on = $(".chip.on"); if (on) on.scrollIntoView({ inline: "center", block: "nearest" });
  },

  async cases(param) {
    const tab = param || "case3";
    const t = await api.get(`/api/table/case_table?limit=100000`);
    setSource(t.source);
    const cnt = {}; t.rows.forEach((r) => { cnt[r.case_type] = (cnt[r.case_type] || 0) + 1; });
    const opp = t.rows.filter((r) => r.opposite_across_grades && r.case_type !== "case1_weak");
    const rows = (tab === "opposite" ? opp : t.rows.filter((r) => r.case_type === tab)).sort((a, b) => (b.score || 0) - (a.score || 0));
    const max = Math.max(...rows.map((r) => r.score || 0), 1e-9);
    const tabs = [["case3", "신규 후보"], ["case2", "타 등급 판정"], ["case1", "판정항목"], ["case1_weak", "재검토"], ["opposite", "등급 간 반대"]];
    view(`<div class="bar"><div class="seg">${tabs.map(([k, n]) => `<button data-t="${k}" class="${k === tab ? "on" : ""}">${n}<b>${k === "opposite" ? opp.length : cnt[k] || 0}</b></button>`).join("")}</div></div>
      <div class="card">${list(rows, [{ w: "80px", h: "등급", html: (r) => `<span class="nm">${esc(r.group_grade)}</span>` }, { w: "minmax(120px,1fr)", h: "평가항목", html: (r) => `<span class="nm">${esc(r.check_code)}</span>` },
        { w: "100px", h: "CASE", html: (r) => caseTag(r.case_type) }, { w: "80px", h: "방향", html: (r) => r.two_sided_dir === "low" ? `<span class="tag cw">낮음 ▼</span>` : `<span class="tag c3">높음 ▲</span>` },
        { w: "80px", h: "score A", r: 1, cls: "num", html: (r) => fmt(r.score, 3) }, { w: "80px", h: "score C", r: 1, cls: "num", html: (r) => `<span class="dim">${fmt(r.score_C, 2)}</span>` }],
      { fill: (r) => (r.score || 0) / max, color: (r) => r.two_sided_dir === "low" ? "var(--lo-bg)" : "var(--hi-bg)" })}</div>`);
    $$("[data-t]").forEach((b) => b.onclick = () => { location.hash = "#cases/" + b.dataset.t; });
    bindList($("#view"), rows, (r) => openDetail(r.group_grade, r.check_code));
  },

  async firstfail(param) {
    const t = await api.get(`/api/table/first_fail_share?limit=100000`);
    setSource(t.source);
    const tot = {}; t.rows.forEach((r) => { tot[r.group_grade] = (tot[r.group_grade] || 0) + r.n_first_fail; });
    const grades = Object.keys(tot).sort((a, b) => tot[b] - tot[a]);
    const g = param || grades[0];
    const rows = t.rows.filter((r) => r.group_grade === g).sort((a, b) => b.share - a.share);
    view(`<div class="chips" style="margin-bottom:14px">${grades.map((x) => `<button class="chip ${x === g ? "on" : ""}" data-g="${esc(x)}">${esc(x)}<em>${tot[x].toLocaleString()}</em></button>`).join("")}</div>
      <div class="card"><h3>${esc(g)}<span class="sp"></span><small>판정항목 ${rows.length} · 불합격 ${tot[g].toLocaleString()}</small></h3>
      ${list(rows, [{ w: "minmax(120px,1fr)", h: "판정항목", html: (r) => `<span class="nm">${esc(r.gate_check_code)}</span>` }, { w: "90px", h: "건수", r: 1, cls: "num", html: (r) => `<span class="dim">${r.n_first_fail.toLocaleString()}</span>` },
        { w: "80px", h: "기여율", r: 1, cls: "num", html: (r) => pct(r.share) }], { fill: (r) => r.share, color: () => "var(--s3-bg)" })}</div>`);
    $$(".chip").forEach((b) => b.onclick = () => { location.hash = "#firstfail/" + b.dataset.g; });
    const on = $(".chip.on"); if (on) on.scrollIntoView({ inline: "center", block: "nearest" });
  },

  async proposals() {
    const [p, v] = await Promise.all([api.get(`/api/table/criteria_proposal?limit=500`), api.get(`/api/table/validation?limit=100000`)]);
    setSource(p.source);
    const rec = {}; v.rows.forEach((r) => { (rec[r.group_grade + "|" + r.check_code] = rec[r.group_grade + "|" + r.check_code] || []).push(r.recall); });
    const lim = (r, which) => { const lo = which === "cur" ? r.cur_lower : r.prop_lower, hi = which === "cur" ? r.cur_upper : r.prop_upper;
      return lo != null && hi != null ? `${fmt(lo, 2)} – ${fmt(hi, 2)}` : lo != null ? `≥ ${fmt(lo, 2)}` : hi != null ? `≤ ${fmt(hi, 2)}` : "–"; };
    view(`<div class="card">${table([
      { h: "등급", html: (r) => `<span class="nm">${esc(r.group_grade)}</span>` }, { h: "평가항목", html: (r) => `<span class="nm">${esc(r.check_code)}</span>` },
      { h: "현행", n: 1, html: (r) => `<span class="dim">${lim(r, "cur")}</span>` }, { h: "제안", n: 1, html: (r) => `<span class="ok-t">${lim(r, "prop")}</span>` },
      { h: "AUC", n: 1, html: (r) => fmt(r.auc, 2) }, { h: "검출", n: 1, html: (r) => pct(r.recall) }, { h: "과검", n: 1, html: (r) => pct(r.false_alarm) },
      { h: "검증 10구간", n: 1, html: (r) => { const a = rec[r.group_grade + "|" + r.check_code] || []; return a.length ? `<span class="dim">${pct(Math.min(...a))} – ${pct(Math.max(...a))}</span>` : "–"; } },
      { h: "목표", html: (r) => `<span class="mono dim">${esc(r.target || "")}</span>` }], p.rows, { click: true })}</div>`);
    bindTable($("#view"), p.rows, (r) => openDetail(r.group_grade, r.check_code));
  },

  async sweetspot(param) {
    const o = await api.get("/api/overview");
    const first = await api.post("/api/sweetspot", { scenario_id: param || null, targets: o.targets });
    setSource(first.source);
    const sid = first.scenario_id, info = first.scenario_info || {};
    const keys = [...new Set(first.curves.map((c) => c.grade_code + "|" + c.metric))].filter((k) => !k.startsWith("good_loss"));
    const tmap = Object.fromEntries((o.targets || []).map((t) => [t.group_grade + "|" + t.type, t.value]));
    view(`<div class="bar"><div class="seg">${first.scenarios.map((s) => `<button data-s="${esc(s)}" class="${s === sid ? "on" : ""}">${esc(((info[s] && info[s].checks) || [s]).map((c) => c.replace("check_", "")).join(" + "))}</button>`).join("")}</div></div>
      <div class="grid">
        <div class="card s4"><h3>목표 상한</h3><div class="tg">${keys.map((k) => { const [g, m] = k.split("|");
          return `<label>${esc(g)}<small>${m === "ratio" ? "전체 비율" : "egg당 개수"}</small></label><input type="number" step="any" data-k="${esc(k)}" value="${tmap[k] ?? ""}" placeholder="없음">`; }).join("")}</div>
          <div style="margin-top:16px"><button class="btn pri" id="go" style="width:100%;justify-content:center">탐색</button></div></div>
        <div class="card s8"><div id="sum"></div><div id="chart" style="margin-top:14px"></div></div>
      </div>
      <div class="card"><h3>등급 간 영향</h3><div id="imp"></div></div>`);
    const run = async () => {
      const targets = $$("input[data-k]").filter((i) => i.value !== "").map((i) => { const [g, m] = i.dataset.k.split("|"); return { group_grade: g, type: m, value: +i.value }; });
      const r = await api.post("/api/sweetspot", { scenario_id: sid, targets });
      const region = r.dims === 1 ? r.region.map(([a, b]) => `${fmt(a, 2)}–${fmt(b, 2)}`).join(", ") : r.bbox ? `${fmt(r.bbox.t1[0], 1)}–${fmt(r.bbox.t1[1], 1)} × ${fmt(r.bbox.t2[0], 1)}–${fmt(r.bbox.t2[1], 1)}` : "";
      const conf = r.conflicts.map((p) => `${p[0].group_grade} ↔ ${p[1].group_grade}`).join(", ");
      $("#sum").innerHTML = `<div class="verdict ${r.feasible ? "ok" : "no"}"><i>${r.feasible ? "✓" : "✕"}</i>${r.feasible ? "모든 목표 달성 가능" : "동시 달성 불가"}</div>
        <div class="kv"><div class="stat"><div class="k">${r.feasible ? "달성 구간" : "충돌"}</div><div class="v" style="font-size:15px">${esc(r.feasible ? region : conf || "–")}</div></div>
        <div class="stat"><div class="k">${r.feasible ? "권장점" : "최소 위반점"}</div><div class="v" style="font-size:15px">${esc(Object.values(r.best).map((v) => fmt(v, 2)).join(" , "))}</div></div>
        <div class="stat"><div class="k">초과 합</div><div class="v" style="font-size:15px">${fmt(r.violation_sum, 3)}</div></div></div>`;
      if (r.dims === 1) curves1D($("#chart"), r, targets); else heat2D($("#chart"), r, targets);
      $("#imp").innerHTML = impactTable(r.impact);
    };
    $("#go").onclick = () => run().catch((e) => notify(e.message));
    $$("[data-s]").forEach((b) => b.onclick = () => { location.hash = "#sweetspot/" + b.dataset.s; });
    await run();
  },

  async evidence() {
    const [m, cs, o] = await Promise.all([api.get(`/api/table/meta_assoc?limit=30&min_score=0.0000001`),
      api.get(`/api/table/case_table?limit=100000`), api.get("/api/overview")]);
    setSource(m.source);
    const first = await api.post("/api/sweetspot", { targets: o.targets });
    const info = first.scenario_info || {};
    const cmap = new Map(cs.rows.map((r) => [r.group_grade + "|" + r.check_code, r.case_type]));
    const items = m.rows.map((r) => ({ kind: "f", g: r.group_grade, c: r.check_code, score: r.score, theta: r.theta_shrunk, case: cmap.get(r.group_grade + "|" + r.check_code) }))
      .concat(first.scenarios.map((s) => ({ kind: "s", id: s, checks: (info[s] && info[s].checks) || [s] })));
    const label = (it) => it.kind === "f" ? `${it.g} × ${it.c}` : it.checks.join(" + ");
    view(`<div class="split">
      <div class="pa card">
        <div class="pa-h"><b>근거 항목</b><span class="dim mono">${items.length}</span><span class="sp"></span><button class="btn sm" id="exp" title="로컬 서버에서 out/evidence 로 저장">내보내기</button></div>
        <div class="pa-g">발견</div>
        ${items.map((it, i) => it.kind === "f" ? `<button class="pa-i" data-i="${i}"><span class="nm">${esc(it.g)}</span><span class="nm">${esc(it.c)}</span>${it.theta < 0 ? `<span class="tag cw">▼</span>` : `<span class="tag c3">▲</span>`}</button>`
          : (it === items.find((x) => x.kind === "s") ? `<div class="pa-g">기준 시나리오</div>` : "") + `<button class="pa-i" data-i="${i}"><span class="nm" style="grid-column:span 2">${esc(it.checks.map((c) => c.replace("check_", "")).join(" + "))}</span><span class="tag c2">◎</span></button>`).join("")}
      </div>
      <div class="pb" id="pb">${items.map((it, i) => `<section class="card ev ${it.kind === "f" ? "evf" : "evs"}" id="ev-${i}" data-i="${i}">
          <div class="ev-h"><h3>${esc(label(it))}</h3>${it.kind === "f" ? caseTag(it.case) + (it.theta < 0 ? `<span class="tag cw">낮음 ▼</span>` : `<span class="tag c3">높음 ▲</span>`) : `<span class="tag c2">기준 시나리오</span>`}</div>
          <div class="ev-b"><div class="empty">…</div></div></section>`).join("")}<div style="height:40vh"></div></div>
    </div>`);
    const pb = $("#pb"), btns = $$(".pa-i");
    const mark = (i) => { btns.forEach((b) => b.classList.toggle("on", +b.dataset.i === i)); const b = btns.find((x) => +x.dataset.i === i); if (b) b.scrollIntoView({ block: "nearest" }); };
    let lock = 0;
    const jump = (i) => { pb.scrollTop = $("#ev-" + i).offsetTop - pb.offsetTop - 4; };
    btns.forEach((b) => b.addEventListener("click", async () => {
      const i = +b.dataset.i; lock = Date.now() + 1500; mark(i);
      await render($("#ev-" + i)); jump(i);
      setTimeout(() => jump(i), 350); setTimeout(() => jump(i), 900);   // re-anchor after nearby sections render
    }));
    const render = async (sec) => {
      if (sec.dataset.done) return;
      sec.dataset.done = "1";
      const it = items[+sec.dataset.i], body = $(".ev-b", sec);
      try {
        if (it.kind === "f") {
          const d = await api.get(`/api/detail?grade=${encodeURIComponent(it.g)}&check=${encodeURIComponent(it.c)}`);
          const mm = d.meta || {};
          body.innerHTML = `<div class="stats">${[["효과 δ", mm.theta_shrunk], ["score A", mm.score], ["lfsr", mm.lfsr], ["안정성 π", mm.pi_stability]]
            .map(([k, v]) => `<div class="stat"><div class="k">${k}</div><div class="v">${fmt(v, 3)}</div></div>`).join("")}</div>
            <div class="ev-2"><div><div class="ev-t">분포</div><div class="d1"></div></div><div><div class="ev-t">tray별 효과</div><div class="d2"></div></div></div>`;
          histCompare($(".d1", body), d.dist);
          trendChart($(".d2", body), d.trend);
        } else {
          const r = await api.post("/api/sweetspot", { scenario_id: it.id, targets: o.targets });
          body.innerHTML = `<div class="verdict ${r.feasible ? "ok" : "no"}" style="font-size:15px"><i>${r.feasible ? "✓" : "✕"}</i>${r.feasible ? "모든 목표 달성 가능" : "동시 달성 불가"}</div>
            <div class="d1" style="margin:14px 0"></div><div class="d2"></div>`;
          if (r.dims === 1) curves1D($(".d1", body), r, o.targets); else heat2D($(".d1", body), r, o.targets);
          $(".d2", body).innerHTML = impactTable(r.impact);
        }
      } catch (e) { body.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
    };
    const lazy = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) render(e.target); }), { root: pb, rootMargin: "300px 0px" });
    const spy = new IntersectionObserver((es) => {
      if (Date.now() < lock) return;
      const vis = es.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
      if (vis.length) mark(+vis[0].target.dataset.i);
    }, { root: pb, rootMargin: "0px 0px -70% 0px" });
    $$(".ev", pb).forEach((s) => { lazy.observe(s); spy.observe(s); });
    mark(0);
    $("#exp").onclick = async () => {
      try {
        const r = await api.post("/api/evidence", { findings: items.filter((x) => x.kind === "f").map((x) => ({ group_grade: x.g, check_code: x.c })), proposals: items.filter((x) => x.kind === "s").map((x) => x.id) });
        notify(`내보냄 · ${r.dir}`, false);
      } catch (e) { notify(e.message); }
    };
  },

  async storage() {
    setSource("");
    const s = await api.get("/api/storage"), GB = 1e9, tot = s.total / GB;
    const names = { state_units: "tray 결과", state_other: "상태 · 로그", results: "결과 테이블", fixtures: "Fixture", evidence: "근거 패키지" };
    const parts = Object.entries(s.parts).map(([k, v]) => ({ k: names[k] || k, v })), pmax = Math.max(...parts.map((p) => p.v), 1);
    view(`<div class="grid">
      <div class="card kpi s4"><div class="glow" style="background:var(--accent)"></div><div class="k"><i style="background:var(--accent)"></i>사용량</div><div class="v">${fmt(tot, 3)}<small>GB</small></div>
        <div class="meter" style="margin-top:14px"><div style="width:${Math.min(100, tot / s.max_gb * 100)}%"></div><span style="left:${s.target_gb / s.max_gb * 100}%"></span></div>
        <div class="bar" style="margin:10px 0 0;justify-content:space-between"><span class="mono dim">목표 ${s.target_gb} GB</span><span class="mono dim">상한 ${s.max_gb} GB</span></div></div>
      <div class="card kpi s4"><div class="k"><i style="background:var(--s3)"></i>디스크 여유</div><div class="v">${fmt(s.disk_free / GB, 0)}<small>GB</small></div></div>
      <div class="card s12">${list(parts, [{ w: "1fr", html: (p) => p.k }, { w: "120px", r: 1, cls: "num", html: (p) => fmt(p.v / 1e6, 2) + " MB" }], { head: false, fill: (p) => p.v / pmax })}</div></div>`);
  },

  async config() {
    setSource("");
    const c = await api.get("/api/config");
    view(`<div class="card"><h3><span class="mono dim">${esc(c.path)}</span></h3><textarea class="cfg" id="cfg" spellcheck="false">${esc(c.text)}</textarea>
      <div class="bar" style="margin:14px 0 0"><button class="btn pri" id="save">검증 후 저장</button><button class="btn" id="fx">Fixture 갱신</button><span id="msg"></span></div></div>`);
    $("#save").onclick = async () => {
      const r = await api.post("/api/config", { text: $("#cfg").value }).catch((e) => ({ ok: false, message: e.message }));
      $("#msg").innerHTML = r.ok ? `<span class="ok-t">저장됨 · check ${r.checks} · tray ${r.units}</span>` : `<span class="bad-t">${esc(r.message)}</span>`;
    };
    $("#fx").onclick = async () => { try { await api.post("/api/fixtures"); $("#msg").innerHTML = `<span class="ok-t">갱신됨</span>`; } catch (e) { notify(e.message); } };
  },
};

/* ------------------------------------------------------------ router */
async function route() {
  if (TIMER) { clearInterval(TIMER); TIMER = null; }
  closeDrawer();
  const [name, param] = (location.hash || "#overview").slice(1).split("?")[0].split("/");
  const key = V[name] ? name : "overview";
  $$("#nav a").forEach((a) => a.classList.toggle("on", a.getAttribute("href") === "#" + key));
  $("#title").textContent = TITLES[key];
  view(`<div class="empty">…</div>`);
  try { await V[key](param ? decodeURIComponent(param) : undefined); } catch (e) { view(`<div class="card"><div class="bad-t">${esc(e.message)}</div></div>`); }
}
addEventListener("hashchange", route);
(function sidebarFold() {
  const shell = $(".shell");
  let folded = false;
  try { folded = localStorage.getItem("egg-side-folded") === "1"; } catch (e) { /* storage unavailable */ }
  shell.classList.toggle("folded", folded);
  $("#fold").addEventListener("click", () => {
    folded = !shell.classList.contains("folded");
    shell.classList.toggle("folded", folded);
    try { localStorage.setItem("egg-side-folded", folded ? "1" : "0"); } catch (e) { /* storage unavailable */ }
    setTimeout(route, 220);  // redraw charts for the new width
  });
})();
addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });
refreshHeader().then(route);
setInterval(refreshHeader, 4000);
