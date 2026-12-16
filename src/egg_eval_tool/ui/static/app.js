/* egg_eval_tool console. Views depend only on section-6 result tables (fixture or real). */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const GETC = new Map();
let CASES_ALL = null;
const api = {
  async get(p) {
    // result tables and the overview only change when results are rebuilt: reuse them between screens
    const cacheable = p.startsWith("/api/table/") || p === "/api/overview";
    const gen = (STATUS && STATUS.results && STATUS.results.generated) || 0;
    const hit = cacheable && GETC.get(p);
    if (hit && hit.gen === gen && Date.now() - hit.t < 60000) return hit.v;
    const v = (async () => { const r = await fetch(p); const j = await r.json(); if (!r.ok || j.error) throw new Error(j.error || r.statusText); return j; })();
    if (cacheable) { GETC.set(p, { v, gen, t: Date.now() }); v.catch(() => GETC.delete(p)); if (GETC.size > 60) GETC.delete(GETC.keys().next().value); }
    return v;
  },
  async post(p, b) { GETC.clear();
    const r = await fetch(p, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b || {}) });
    const j = await r.json(); if (!r.ok || j.error) throw new Error(j.error || r.statusText); return j;
  },
};
const TITLES = { overview: "대시보드", run: "실행", ranking: "중요 항목", grade: "등급별 분석", cases: "항목 분류", firstfail: "불합격 원인",
  proposals: "기준 제안", sweetspot: "스윗스팟", evidence: "근거 패키지", storage: "저장소", config: "설정" };
const STATE = { running: "실행 중", paused: "일시정지", stopping: "정지 중", stopped: "정지됨", completed: "완료", partial: "부분 완료", failed: "실패", idle: "대기" };
const CASE = { case1: ["판정항목", "c1"], case2: ["타 등급 판정", "c2"], case3: ["신규 후보", "c3"], case1_weak: ["재검토", "cw"], screened: ["가비지 후보", "cg"] };
/* why a pair was set aside by the signal screening */
const SCREEN = {
  discrete: ["이산형", "값이 사실상 0/1처럼 한 값에 몰려 있습니다"],
  tail: ["극단값 주도", "효과가 극단값에서만 나오고, 몸통과 극단 사이에 중간값이 거의 없습니다"],
  step: ["계단형", "극단값이 맵에서 뭉쳐 있지만 경계 주변에 중간값(전이 띠)이 없습니다"],
  scatter: ["맵 비연속", "이웃 값으로 평활하면 효과가 사라집니다 (맵에서 점처럼 튐)"],
  small: ["효과 작음", "효과 크기가 최소 효과 기준을 넘지 못합니다"],
};
const screenTag = (x) => x && SCREEN[x] ? `<span class="tag sg term"${tip(SCREEN[x][1])}>${SCREEN[x][0]}</span>` : "";
let SCRF = "";   // reason filter on the screened tab
let STATUS = null, TIMER = null, SRC = "";


function gtip(k) { const t = GLOSS[k]; return t ? ` data-tip="<b>${esc(k)}</b><br>${esc(t)}"` : ""; }
/* filter by classification on every list with a 분류 column; choice kept per screen */
const CASEF = {};
const caseOf = (get) => (r) => get(r) || "none";
function caseSeg(page, rows, get) {
  const cnt = {}; rows.forEach((r) => { const c = caseOf(get)(r); cnt[c] = (cnt[c] || 0) + 1; });
  const keys = [...Object.keys(CASE).filter((k) => cnt[k]), ...(cnt.none ? ["none"] : [])], cur = CASEF[page] || "";
  if (keys.length < 2 && !cur) return "";
  const b = (k, label, n) => `<button data-c="${k}" class="${k === cur ? "on" : ""}">${label}<b>${n}</b></button>`;
  return `<div class="seg mini casef" data-cf="${page}">${b("", "전체", rows.length)}${keys.map((k) => b(k, k === "none" ? "미분류" : CASE[k][0], cnt[k])).join("")}</div>`;
}
const caseFilt = (page, rows, get) => CASEF[page] ? rows.filter((r) => caseOf(get)(r) === CASEF[page]) : rows;
function bindCaseSeg(root, page, redraw) {
  root.querySelectorAll(`[data-cf="${page}"] button`).forEach((x) => x.onclick = (e) => { e.stopPropagation(); CASEF[page] = x.dataset.c; redraw(); });
}
function caseTag(c) { const v = CASE[c]; return v ? `<span class="tag term ${v[1]}"${gtip(v[0])}>${v[0]}</span>` : ""; }
function dirTag(theta) { return theta < 0 ? `<span class="tag term cw"${gtip("낮음 ▼")}>낮음 ▼</span>` : `<span class="tag term c3"${gtip("높음 ▲")}>높음 ▲</span>`; }
function notify(msg, err = true) {
  let t = $("#toast");
  if (!t) { t = document.createElement("div"); t.id = "toast"; document.body.appendChild(t); }
  t.className = err ? "err" : ""; t.textContent = msg; t.style.display = "block";
  clearTimeout(t._h); t._h = setTimeout(() => { t.style.display = "none"; }, 4500);
}
/* results made under earlier settings: shared wording for the run page and the result pages */
const IC_CLOCK = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/></svg>`;
function staleInfo() {
  const B = STATUS && STATUS.basis;
  return B && B.stale ? B : null;
}
function staleDiffTable(B) {
  return `<div class="stdet"><span class="h">항목</span><span class="h">이 결과</span><span class="h">현재</span>
    ${B.diff.map((d) => `<span>${esc(d.label)}</span><span>${esc(d.old)}</span><span class="chg">${esc(d.new)}</span>`).join("")}</div>`;
}
const staleAction = (B) => B.needs_run ? "실행에서 ‘재개’를 누르면 tray 목록을 다시 확인하고, 이미 처리한 tray는 다시 쓴 뒤 자동으로 다시 집계합니다"
  : "실행에서 ‘다시 집계’만 누르면 됩니다 (tray 재조회 없음)";
let STALE_OPEN = false;
function drawStaleBand(show) {
  const el = $("#staleband"), B = show && staleInfo();
  if (!el) return;
  if (!B) { el.innerHTML = ""; return; }
  const when = B.generated ? new Date(B.generated * 1000).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
  const main = B.diff.filter((d) => d.part !== "units").map((d) => d.label);
  el.innerHTML = `<div class="stband${STALE_OPEN ? " open" : ""}" role="button" tabindex="0">${IC_CLOCK}
      <span><b>이전 설정 결과</b> · 지금 보시는 결과는 ${esc(B.result_scope)} · tray ${B.result_units ?? "–"} 기준입니다 (${when} 집계).
      ${main.length ? `바뀐 설정: ${esc(main.join(", "))}` : "그 뒤에 tray가 더 쌓였습니다"}</span>
      <a href="#run" class="go">실행으로 ›</a><span class="tg">${STALE_OPEN ? "접기" : "자세히"}</span></div>
    ${STALE_OPEN ? staleDiffTable(B) + `<div class="stact">${staleAction(B)}</div>` : ""}`;
  const band = el.querySelector(".stband");
  band.onclick = (e) => { if (e.target.closest(".go")) return; STALE_OPEN = !STALE_OPEN; drawStaleBand(true); };
}
function setSource(s) {
  SRC = s;
  drawStaleBand(s === "result");
  const demo = window.DEMO_MODE;
  const fin = STATUS && STATUS.status && STATUS.status.finished;
  const when = fin ? new Date(fin * 1000).toLocaleDateString("ko-KR", { month: "short", day: "numeric" }) : "";
  $("#src").innerHTML = !s ? (demo ? `<span class="tag demo" title="${esc(demo)}">데모</span>` : "")
    : s === "result" ? (demo ? `<span class="tag demo" title="합성 데이터로 실제 집계(S3~S6)까지 돌린 결과<br>${esc(demo)}">데모 · 집계 결과</span>`
      : `<span class="tag real" title="실제 데이터로 계산한 결과">실제 결과${when ? " · " + when : ""}</span>`)
    : `<span class="tag fx" title="집계가 끝나기 전이라 미리 만든 샘플 결과를 보여 줍니다${demo ? "<br>" + esc(demo) : ""}">${demo ? "데모 · " : ""}샘플 결과</span>`;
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
function bindList(root, rows, fn) { $$(".row[data-i]", root).forEach((el) => { el.classList.add("click"); el.addEventListener("click", () => fn(rows[+el.dataset.i])); }); }
let SS_KEEP = null; // sweet-spot conditions survive scenario switches

/* grade picker for 100-200 grades: search box + the busiest grades as chips */
function gradePicker(items, cur, href, opts = {}) {
  // items: [{g, n}] sorted by importance (desc)
  const TOP = opts.top || 8;
  const top = items.slice(0, TOP);
  if (cur && !top.some((x) => x.g === cur)) { const x = items.find((y) => y.g === cur); if (x) top.push(x); }
  const id = "gp" + Math.random().toString(36).slice(2, 7);
  return `<div class="gpick"><div class="gsearch"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>
      <input list="${id}" placeholder="등급 검색 · ${items.length}개" data-gp autocomplete="off"><datalist id="${id}">${items.map((x) => `<option value="${esc(x.g)}">${esc(opts.label ? opts.label(x) : "")}</option>`).join("")}</datalist></div>
    <div class="chips">${top.map((x) => `<button class="chip ${x.g === cur ? "on" : ""}" data-g="${esc(x.g)}">${esc(x.g)}<em>${esc(opts.count ? opts.count(x) : x.n)}</em></button>`).join("")}
      ${items.length > top.length ? `<span class="dim more">상위 ${TOP}개 · 나머지는 검색</span>` : ""}</div></div>`;
}
function bindGradePicker(root, items, href) {
  $$(".gpick .chip", root).forEach((b) => b.onclick = () => { location.hash = href(b.dataset.g); });
  const inp = $(".gpick [data-gp]", root);
  if (inp) inp.onchange = () => { const g = inp.value.trim(); if (items.some((x) => x.g === g)) location.hash = href(g); else if (g) notify(`없는 등급: ${g}`); };
}
const fmtBytes = (b) => b >= 1e9 ? fmt(b / 1e9, 2) + " GB" : b >= 1e6 ? fmt(b / 1e6, 1) + " MB" : b >= 1e3 ? fmt(b / 1e3, 0) + " KB" : (b || 0) + " B";
const tgtFmt = (t) => { const m = /^(ratio|count)\s*<=\s*([\d.eE+-]+)$/.exec(String(t || "").trim()); if (!m) return t ? esc(t) : "–";
  return m[1] === "ratio" ? `≤ ${fmt(+m[2] * 100, 3)} <span class="u">[%]</span>` : `≤ ${fmt(+m[2], 2)} <span class="u">[ea]</span>`; };
function table(cols, rows, opts = {}) {
  if (!rows.length) return `<div class="empty">없음</div>`;
  let last = null;
  return `<div class="scroll"><table><thead><tr>${cols.map((c) => `<th class="${c.n ? "n" : ""}">${c.h}</th>`).join("")}</tr></thead><tbody>${rows.map((r, i) => {
    let g = "";
    if (opts.group) { const k = opts.group(r); if (k !== last) { last = k; g = `<tr class="grp"><td colspan="${cols.length}">${opts.groupHtml ? opts.groupHtml(k, r) : esc(k)}</td></tr>`; } }
    return g + `<tr class="${opts.click ? "click" : ""} ${opts.rowClass ? opts.rowClass(r) : ""}" data-i="${i}">${cols.map((c) => `<td class="${c.n ? "n" : ""}">${c.html(r)}</td>`).join("")}</tr>`;
  }).join("")}</tbody></table></div>`;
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
    p.className = "pill " + s + (["completed", "idle"].includes(s) && !STATUS.worker_alive ? " hide" : "");
    p.lastElementChild.textContent = (STATE[s] || s) + (st.units_total ? ` · ${st.units_done}/${st.units_total}` : "");
    $("#foot").textContent = `job ${STATUS.job_id}`;
    $("#ver").textContent = `v${STATUS.version} · M4`;
  } catch (e) { /* server restarting */ }
}

/* ------------------------------------------------------------ drawer */
/* weekly first-fail trend: only shown when it stands out from week-to-week noise (|z| >= 2) */
function trendTag(r) {
  if (!r.trend_weeks) return `<span class="dim term"${tip("불합격이 충분한 주가 부족해 추세를 계산하지 않음")}>–</span>`;
  const z = r.trend_z || 0, up = r.trend_slope > 0;
  if (Math.abs(z) < 2) return `<span class="dim term"${tip(`${r.trend_weeks}주 · 뚜렷한 변화 없음 (z ${fmt(z, 1)})`)}>변화 없음</span>`;
  return `<span class="tag ${up ? "cw" : "c3"} term"${tip(`${r.trend_weeks}주 · 주당 ${fmt(r.trend_slope * 100, 2)}%p · z ${fmt(z, 1)}`)}>${up ? "▲ 증가" : "▼ 감소"}</span>`;
}

/* small pill with the grade a gate check decides (nothing for checks without a grade) */
function gatePill(gate) {
  return (code) => {
    const gs = [...new Set([gate[code], gate[code + "@E1"], gate[code + "@E2"]].filter(Boolean))];
    return gs.length ? gs.map((g) => `<span class="gpill term"${tip(`판정항목 · 불합격하면 <b>${esc(g)}</b> 등급`)}>${gdot(g)}${esc(g)}</span>`).join("") : "";
  };
}
function closeDrawer() { $("#drawer").classList.remove("open"); $("#scrim").classList.remove("on"); }
async function openDetail(grade, check) {
  $("#drawer").classList.add("open"); $("#scrim").classList.add("on");
  $("#drawer-body").innerHTML = `<div class="empty loading"><span class="spin"></span>불러오는 중…</div>`;
  try {
    const [d, cs] = await Promise.all([
      api.get(`/api/detail?grade=${encodeURIComponent(grade)}&check=${encodeURIComponent(check)}`),
      api.get(`/api/table/case_table?group_grade=${encodeURIComponent(grade)}&check_code=${encodeURIComponent(check)}&limit=1`)]);
    const m = d.meta || {};
    const c = cs.rows[0];
    const st = [["효과 δ", m.theta_shrunk], ["score A", m.score], ["lfsr", m.lfsr], ["안정성 π", m.pi_stability],
      ["n", m.n_total], ["n_eff", m.n_eff_total], ["τ²", m.tau2], ["마지널 σ", m.margin_sigma], ["꼬리 거리 σ", m.margin_tail_sigma]];
    // signal screening: shown when the result carries it
    const sc = m.screen_basis ? [["몸통 효과", m.core_theta], ["꼬리 기여율", m.tail_share], ["중간값 비율", m.valley_ratio],
      ["평활 유지율", m.retention], ["Moran's I", m.moran], ["전이 띠", m.halo]].filter(([, v]) => v != null) : [];
    const why = m.screen && SCREEN[m.screen] ? `<div class="scrbar"><b>가비지 후보 · ${SCREEN[m.screen][0]}</b> ${SCREEN[m.screen][1]}
        ${m.known_here ? " · 이 등급의 판정항목이라 순위에서는 빼지 않았습니다" : m.score_raw > 0 ? ` · 걸러지기 전 score A ${fmt(m.score_raw, 3)}` : ""}
        <span class="dim">${m.screen_basis === "raw" ? `tray ${m.screen_trays || 0}개의 정밀 통계 기준` : "저장된 구간 개수 기준 (근사)"}</span></div>` : "";
    $("#drawer-body").innerHTML = `<h2>${esc(grade)} <em>×</em> ${esc(check)}</h2>
      <div class="bar">${caseTag(c && c.case_type)} ${m.theta_shrunk != null ? dirTag(m.theta_shrunk) : ""} ${screenTag(m.screen)}</div>
      ${why}
      <div class="stats compact">${st.map(([k, v]) => `<div class="stat"><div class="k">${term(k)}</div><div class="v">${fmt(v, 3)}</div></div>`).join("")}</div>
      ${sc.length ? `<div class="stats compact scr">${sc.map(([k, v]) => `<div class="stat"><div class="k">${term(k)}</div><div class="v">${fmt(v, 3)}</div></div>`).join("")}</div>` : ""}
      <div class="card" style="margin-bottom:14px"><h3>분포</h3><div id="d-hist"></div></div>
      <div class="card"><h3>${term("기간별 효과")}</h3><div id="d-trend"></div></div>`;
    histCompare($("#d-hist"), d.dist);
    trendChart($("#d-trend"), d.trend);
  } catch (e) { $("#drawer-body").innerHTML = `<div class="empty bad">${esc(e.message)}</div>`; }
}

/* run view: current criteria tables per evaluation environment.
   The card shows only the state and two inputs; pasting happens in a spreadsheet-like popup. */
const CRIT = { grid: [[], []], msg: null };
const IC_XL = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13l3 3 3-3M12 9v7"/></svg>`;
const IC_PASTE = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="8" y="3" width="8" height="4" rx="1"/><path d="M8 5H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2"/></svg>`;
async function criteriaCard(el) {
  let st;
  try { st = await api.get("/api/criteria"); } catch (e) { el.innerHTML = `<h3>현행 기준표</h3><div class="bad-t">${esc(e.message)}</div>`; return; }
  const when = (t) => t ? new Date(t * 1000).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
  const m = st.merged || {}, E = st.envs || [];
  const chip = (e, i) => `<span class="cchip${e.error ? " bad" : ""}"><span class="badge">E${i + 1}</span>${esc(e.name)} <b>${e.error ? "오류" : e.rows}</b>${e.error ? "" : "행"}</span>`;
  const state = E.length
    ? `${E.map(chip).join(`<span class="carr term"${gtip("환경 덮어쓰기")}>→</span>`)}<span class="dim cwhen">${E[0].source === "excel" ? "엑셀" : "붙여넣기"} · ${when(E[0].saved_at)}</span>`
    : `<span class="dim">미입력 · 카탈로그 기준 사용${m.checks ? ` (항목 ${m.checks}개)` : ""}</span>`;
  const msg = CRIT.msg;
  el.innerHTML = `<div class="critrow"><h3>${term("현행 기준표")}</h3><div class="cstate">${state}${m.ok === false ? ` <span class="bad-t">${esc(m.error || "")}</span>` : ""}</div><span class="sp"></span>
      <label class="btn" for="xlin">${IC_XL}엑셀 불러오기</label><input type="file" id="xlin" accept=".xlsx,.xlsm,.xls" hidden>
      <button class="btn" id="pastebtn">${IC_PASTE}붙여넣기</button>
      ${E.length ? `<button class="btn ghost sm" id="critclear" title="환경 기준표를 지우고 카탈로그 기준으로 돌아갑니다">비우기</button>` : ""}</div>
    ${msg ? `<div class="cmsg ${msg.ok ? "ok" : msg.busy ? "" : "bad"}">${msg.html}</div>` : ""}`;
  $("#pastebtn", el).onclick = () => critModal(el);
  $("#xlin", el).onchange = async (ev) => {
    const f = ev.target.files[0]; ev.target.value = ""; if (!f) return;
    CRIT.msg = { busy: true, html: `<span class="dim">${esc(f.name)} 불러오는 중…</span>` }; criteriaCard(el);
    const b64 = await new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(String(r.result).split(",")[1]); r.onerror = rej; r.readAsDataURL(f); });
    const r = await api.post("/api/criteria/save", { excel_b64: b64 }).catch((e) => ({ ok: false, message: e.message }));
    if (r.ok) {
      const sk = (r.imported || []).reduce((a, x) => a + (x.skipped || 0), 0);
      const why = (r.imported || []).flatMap((x) => (x.skipped_rows || []).map((t) => `${x.name} ${t}`)).slice(0, 12);
      CRIT.msg = { ok: true, html: `<b>✓ 불러오기 완료</b> · ${(r.imported || []).map((x) => `${esc(x.name)} ${x.rows}행`).join(" · ")}${sk ? ` · <span class="term"${tip(why.map(esc).join("<br>"))}>읽지 못한 ${sk}행 제외</span>` : ""}` };
    } else CRIT.msg = { ok: false, html: `<b>✕ 불러오기 실패</b> · ${esc(r.message || "")}` };
    criteriaCard(el);
  };
  const cl = $("#critclear", el); if (cl) cl.onclick = async () => {
    if (!cl.dataset.armed) { cl.dataset.armed = 1; cl.textContent = "정말 비우기?"; setTimeout(() => { if (cl.isConnected) { delete cl.dataset.armed; cl.textContent = "비우기"; } }, 2500); return; }
    const r = await api.post("/api/criteria/clear").catch((e) => ({ ok: false, message: e.message }));
    CRIT.msg = null; notify(r.ok ? "기준표를 비웠습니다" : r.message, !r.ok); criteriaCard(el);
  };
}

/* paste popup: one sheet per environment, spreadsheet grid, Ctrl+V anywhere */
function critModal(card) {
  const MAXR = 1000, COLS = (g) => Math.max(5, ...g.map((r) => r.length));
  let tab = 0, P = null, timer = null;
  const text = (g) => g.map((r) => r.map((c) => c ?? "").join("\t")).join("\n");
  const bg = document.createElement("div"); bg.className = "cmodal-bg";
  bg.innerHTML = `<div class="cmodal" role="dialog" aria-label="기준표 붙여넣기">
    <div class="cmh"><b>기준표 붙여넣기</b><div class="seg" id="ctabs"></div><span class="sp"></span><button class="btn ghost sm" id="cmx" aria-label="닫기">✕</button></div>
    <div class="cmhint dim">엑셀에서 <b>머리글(등급 · 아이템 · 하한 · 상한 · 단위)부터</b> 셀을 복사한 뒤 표를 클릭하고 <kbd>Ctrl</kbd>+<kbd>V</kbd>. 셀을 직접 고칠 수도 있습니다.
      <span class="term"${gtip("환경 덮어쓰기")}>환경2는 환경1 양품만 덮어씀</span></div>
    <div class="xwrap" id="xwrap" tabindex="0"></div>
    <div class="cmf"><div id="cstat" class="cstat"></div><span class="sp"></span>
      <button class="btn ghost sm" id="cclr">이 시트 비우기</button><button class="btn" id="ccancel">닫기</button><button class="btn pri" id="csave" disabled>현행 기준으로 저장</button></div></div>`;
  document.body.appendChild(bg);
  const close = () => { bg.remove(); document.removeEventListener("keydown", onKey, true); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey, true);
  bg.onclick = (e) => { if (e.target === bg) close(); };
  $("#cmx", bg).onclick = close; $("#ccancel", bg).onclick = close;

  const envState = (i) => { const e = P && P.envs && P.envs[i]; return !CRIT.grid[i].length ? "" : !e ? "" : e.errors.length ? "bad" : e.rows ? "ok" : ""; };
  const tabs = () => {
    $("#ctabs", bg).innerHTML = [0, 1].map((i) => `<button data-t="${i}" class="${i === tab ? "on" : ""}"><i class="dot ${envState(i)}"></i>환경${i + 1}${CRIT.grid[i].length ? ` <span class="dim">${CRIT.grid[i].length - 1 > 0 ? CRIT.grid[i].length - 1 : 0}행</span>` : ""}</button>`).join("");
    $("#ctabs", bg).querySelectorAll("button").forEach((b) => { b.onclick = () => { tab = +b.dataset.t; grid(); status(); tabs(); }; });
  };
  const rowFlags = () => {
    const e = P && P.envs && P.envs[tab], bad = new Set();
    if (e) e.errors.forEach((x) => { const mm = /^(\d+)행/.exec(x); if (mm) bad.add(+mm[1]); });
    const header = e && CRIT.grid[tab].length && !e.warnings.some((w) => w.startsWith("머리글이 없어"));
    return { bad, header };
  };
  const grid = () => {
    const g = CRIT.grid[tab], nc = COLS(g), nr = Math.max(18, Math.min(g.length, MAXR) + 2), { bad, header } = rowFlags();
    const col = (j) => String.fromCharCode(65 + j);
    $("#xwrap", bg).innerHTML = `<table class="xgrid"><thead><tr><th class="rn"></th>${Array.from({ length: nc }, (_, j) => `<th>${col(j)}</th>`).join("")}</tr></thead><tbody>${
      Array.from({ length: nr }, (_, r) => `<tr class="${r === 0 && header ? "hdr" : ""}${bad.has(r + 1) ? " bad" : ""}"><th class="rn">${r + 1}</th>${
        Array.from({ length: nc }, (_, c) => `<td contenteditable="plaintext-only" spellcheck="false" data-r="${r}" data-c="${c}">${esc((g[r] || [])[c] ?? "")}</td>`).join("")}</tr>`).join("")
    }</tbody></table>${g.length > MAXR ? `<div class="dim xmore">… ${g.length - MAXR}행 더 (표시만 생략 · 모두 저장됩니다)</div>` : ""}${
      !g.length ? `<div class="xempty"><div>${IC_PASTE}</div>표를 클릭하고 <kbd>Ctrl</kbd>+<kbd>V</kbd></div>` : ""}`;
  };
  const marks = () => { // refresh row markers without re-rendering cells (keeps the caret)
    const { bad, header } = rowFlags();
    $("#xwrap", bg).querySelectorAll("tbody tr").forEach((tr, r) => { tr.classList.toggle("bad", bad.has(r + 1)); tr.classList.toggle("hdr", r === 0 && !!header); });
  };
  const status = () => {
    const e = P && P.envs && P.envs[tab], box = $("#cstat", bg);
    box.innerHTML = !CRIT.grid[tab].length ? `<span class="dim">${tab ? "비워 두면 환경2는 쓰지 않습니다" : "환경1 기준표를 붙여넣으세요"}</span>`
      : !P ? `<span class="dim">확인 중…</span>` : P.error ? `<span class="bad-t">${esc(P.error)}</span>`
      : !e ? "" : e.errors.length ? `<span class="bad-t"><b>오류 ${e.errors.length}</b></span> <span class="cerr">${e.errors.slice(0, 3).map(esc).join(" · ")}${e.errors.length > 3 ? ` 외 ${e.errors.length - 3}` : ""}</span>`
      : `<span class="ok-t"><b>✓ 정상</b></span> · ${e.rows}행 · 등급 ${e.grades} · 아이템 ${e.items}${e.warnings.length ? ` <span class="pw"${tip(e.warnings.map(esc).join("<br>"))}>· 참고 ${e.warnings.length}</span>` : ""}`;
    const ok = P && !P.error && P.envs && P.envs.some((x) => x.rows) && P.envs.every((x) => !x.errors.length);
    $("#csave", bg).disabled = !ok;
  };
  const reparse = (now) => { clearTimeout(timer); timer = setTimeout(async () => {
    P = await api.post("/api/criteria/parse", { envs: [0, 1].map((i) => ({ name: `환경${i + 1}`, text: text(CRIT.grid[i]) })) }).catch((e) => ({ envs: [], error: e.message }));
    marks(); status(); tabs();
  }, now ? 0 : 300); };
  const put = (r, c, v) => { const g = CRIT.grid[tab]; while (g.length <= r) g.push([]); const row = g[r]; while (row.length <= c) row.push(""); row[c] = v; };
  const trim = () => { const g = CRIT.grid[tab]; while (g.length && !g[g.length - 1].some((x) => String(x).trim())) g.pop(); };
  const wrap = $("#xwrap", bg);
  wrap.addEventListener("paste", (e) => {
    const t = (e.clipboardData || window.clipboardData).getData("text/plain"); if (!t) return;
    e.preventDefault();
    const cell = e.target.closest && e.target.closest("td[data-r]");
    const r0 = cell ? +cell.dataset.r : 0, c0 = cell ? +cell.dataset.c : 0;
    const rows = t.replace(/\r\n?/g, "\n").replace(/\n$/, "").split("\n").map((l) => l.split("\t"));
    if (!cell && !rows.some((r) => r.length > 1) && rows.length === 1) return;
    if (r0 === 0 && c0 === 0) CRIT.grid[tab] = [];
    rows.forEach((row, i) => row.forEach((v, j) => put(r0 + i, c0 + j, v.trim())));
    CRIT.grid[tab] = CRIT.grid[tab].filter((r, i) => i < r0 || r.some((x) => String(x).trim()));  // drop blank pasted rows
    trim(); P = null; grid(); tabs(); status(); reparse(true);
  });
  wrap.addEventListener("input", (e) => { const td = e.target.closest("td[data-r]"); if (!td) return; put(+td.dataset.r, +td.dataset.c, td.textContent.trim()); trim(); reparse(); });
  wrap.addEventListener("keydown", (e) => {
    const td = e.target.closest && e.target.closest("td[data-r]"); if (!td) return;
    const mv = e.key === "Enter" ? [1, 0] : e.key === "Tab" ? [0, e.shiftKey ? -1 : 1] : e.key === "ArrowDown" ? [1, 0] : e.key === "ArrowUp" ? [-1, 0] : null;
    if (!mv) return;
    const n = wrap.querySelector(`td[data-r="${+td.dataset.r + mv[0]}"][data-c="${+td.dataset.c + mv[1]}"]`);
    if (n) { e.preventDefault(); n.focus(); }
  });
  wrap.addEventListener("click", (e) => { if (!e.target.closest("td")) { const f = wrap.querySelector("td[data-r='0'][data-c='0']"); if (f) f.focus(); } });
  $("#cclr", bg).onclick = () => { CRIT.grid[tab] = []; P = null; grid(); tabs(); status(); reparse(true); };
  $("#csave", bg).onclick = async () => {
    const r = await api.post("/api/criteria/save", { envs: [0, 1].map((i) => ({ name: `환경${i + 1}`, text: text(CRIT.grid[i]) })) }).catch((e) => ({ ok: false, message: e.message }));
    if (!r.ok) return notify(r.message || "저장 실패");
    CRIT.grid = [[], []]; CRIT.msg = { ok: true, html: `<b>✓ 저장 완료</b> · ${(r.envs || []).map((x) => `${esc(x.name)} ${x.rows}행`).join(" · ")}` };
    close(); criteriaCard(card);
  };
  grid(); tabs(); status();
  if (CRIT.grid.some((g) => g.length)) reparse(true);
  setTimeout(() => { const f = wrap.querySelector("td[data-r='0'][data-c='0']"); if (f) f.focus(); }, 0);
}

/* run view: time and log */
const dur = (sec) => sec == null ? "–" : sec < 90 ? `${fmt(sec, 0)}초` : sec < 5400 ? `${fmt(sec / 60, 0)}분` : `${fmt(sec / 3600, 1)}시간`;
const clock = (t) => { const d = new Date(t * 1000), n = new Date(), same = d.toDateString() === n.toDateString();
  const tm = d.toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit" });
  return same ? `오늘 ${tm}` : `${d.getMonth() + 1}/${d.getDate()} ${tm}`; };
const hm = (sec) => sec == null ? "–" : sec < 60 ? `${fmt(sec, 0)}초` : sec < 3600 ? `${Math.round(sec / 60)}분` :
  `${Math.floor(sec / 3600)}시간 ${Math.round((sec % 3600) / 60)}분`;
function progressBlock(s, st) {
  const P = s.progress, now = Date.now() / 1000;
  const alive = st.worker_alive, state = s.state || "idle";
  const done = s.units_done ?? 0, total = s.units_total ?? 0;
  let head, sub = "";
  if (!P || !total) { head = state === "completed" ? `소요 ${hm(s.elapsed_seconds)}` : "시작 전"; }
  else if (state === "completed" || P.state === "finished") {
    head = `소요 ${hm(s.elapsed_seconds)}`;
    sub = P.rate_overall_per_min ? `평균 ${fmt(P.rate_overall_per_min, 1)} tray/분` : "";
  } else {
    const left = P.finish_at ? Math.max(P.finish_at - now, 0) : P.eta_seconds;
    const paused = state === "paused" || P.state === "pause";
    head = left == null ? "남은 시간 계산 중" : `남은 시간 약 ${hm(left)}`;
    sub = paused ? "일시정지 중 · 재개하면 다시 계산" : P.finish_at ? `S2 완료 예정 ${clock(now + left)}` : "";
    if (!alive && !paused) sub = "실행 중이 아님";
  }
  const post = P && P.post_eta_seconds && P.state !== "finished" ? `<span class="term"${tip("S2 다음 집계 · 기준 제안(표본 tray 재조회) · 검증 · 내보내기의 대략적인 시간")}>이후 집계·제안 약 ${hm(P.post_eta_seconds)}</span>` : "";
  const busy = s.governor ? s.governor.busy : P ? P.busy : s.workers;
  const tgt = s.governor ? s.governor.target : s.workers;
  const rate = P && (P.rate_recent_per_min || P.rate_overall_per_min);
  const stat = (k, v, t) => `<div class="stat"><div class="k">${t ? term(k, t) : k}</div><div class="v">${v}</div></div>`;
  return `<div class="ph"><div><div class="pt">${head}</div><div class="ps dim">${sub}${sub && post ? " · " : ""}${post}</div></div>
      <div class="pc mono"><b>${done.toLocaleString()}</b> / ${total.toLocaleString()} tray</div></div>
    ${progressChart(P, total, now)}
    <div class="kv kv5">
      ${stat("처리 속도", rate ? `${fmt(rate, rate < 10 ? 1 : 0)}<small> tray/분</small>` : "–", "처리 속도")}
      ${stat("워커", busy != null ? `${busy}<small class="dim"> / ${tgt ?? "–"}</small>` : "–", "워커")}
      ${stat("tray당 조회", P && P.per_tray_load_s != null ? `${fmt(P.per_tray_load_s, 1)}<small>초</small>` : "–", "tray당 조회")}
      ${stat("tray당 계산", P && P.per_tray_compute_s != null ? `${fmt(P.per_tray_compute_s, 1)}<small>초</small>` : "–")}
      ${stat("경과", P ? hm(((P.state === "finished" ? P.updated : now) - P.started)) : "–")}
    </div>`;
}
function progressChart(P, total, now) {
  if (!P || !P.history || !total) return "";
  const H = P.history, t0 = H[0][0], live = P.state !== "finished";
  const tNow = live ? now : P.updated, tEnd = Math.max(live && P.finish_at ? P.finish_at : tNow, tNow, t0 + 60);
  const W = 600, h = 96, X = (t) => ((t - t0) / (tEnd - t0)) * W, Y = (d) => h - 4 - (d / total) * (h - 10);
  const pts = H.map(([t, d]) => [X(t), Y(d)]).concat([[X(tNow), Y(P.done)]]);
  const line = pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join("");
  const area = `${line}L${X(tNow).toFixed(1)},${h}L0,${h}Z`;
  const proj = live && P.finish_at ? `<path d="M${X(tNow).toFixed(1)},${Y(P.done).toFixed(1)}L${X(P.finish_at).toFixed(1)},${Y(total).toFixed(1)}" stroke="${C.teal}" stroke-width="2" stroke-dasharray="5 5" fill="none" vector-effect="non-scaling-stroke"/>` : "";
  const rate = H.filter((x) => x[2] > 0), rmax = Math.max(...rate.map((x) => x[2]), 1e-9);
  const rl = rate.length > 1 ? `<path d="${rate.map((x, i) => `${i ? "L" : "M"}${X(x[0]).toFixed(1)},${(h - 4 - (x[2] / rmax) * (h * 0.38)).toFixed(1)}`).join("")}" stroke="${C.amber}" stroke-width="1.5" fill="none" opacity=".8" vector-effect="non-scaling-stroke"/>` : "";
  return `<div class="pchart"><div class="pplot"><svg viewBox="0 0 ${W} ${h}" preserveAspectRatio="none">
      <line x1="0" x2="${W}" y1="${Y(total)}" y2="${Y(total)}" stroke="${C.empty}" stroke-dasharray="2 4" vector-effect="non-scaling-stroke"/>
      <path d="${area}" fill="${C.teal}" opacity=".12"/>${rl}
      <path d="${line}" stroke="${C.teal}" stroke-width="2.5" fill="none" vector-effect="non-scaling-stroke"/>${proj}</svg>
    <div class="pdot" style="left:${(X(tNow) / W * 100).toFixed(2)}%;top:${(Y(P.done) / h * 100).toFixed(2)}%"></div></div>
    <div class="paxis dim"><span>${clock(t0)} 시작</span>${rl ? `<span class="pleg"><i style="background:${C.teal}"></i>완료 누적 <i style="background:${C.amber}"></i>처리 속도</span>` : ""}<span>${live && P.finish_at ? "완료 예정 " + clock(P.finish_at) : clock(tEnd)}</span></div></div>`;
}
function etaStat(s, st) {
  const state = st.worker_alive ? (s.state || "running") : (s.state || "idle");
  let k = "남은 시간", v = "–";
  if (state === "completed") { k = "소요 시간"; v = dur(s.elapsed_seconds); }
  else if (state === "paused") { k = "남은 시간"; v = s.eta_seconds ? dur(s.eta_seconds) + " · 일시정지" : "일시정지"; }
  else if (["running", "stopping"].includes(state)) v = s.eta_seconds ? "약 " + dur(s.eta_seconds) : "계산 중";
  else if (state === "stopped" || state === "partial") { k = "진행"; v = `${s.units_done ?? 0} / ${s.units_total ?? "–"} 에서 멈춤`; }
  else if (state === "failed") { k = "상태"; v = `${eggIcon("cracked", 18)} 실패 · 로그 확인`; }
  else v = "시작 전";
  return `<div class="stat"><div class="k">${k}</div><div class="v">${v}</div></div>`;
}
let LOGF = "main";
const EVT = {
  job_start: ["실행 시작", "info"], aggregate_without_failed: ["실패 tray 빼고 집계", "warn"], job_crashed: ["실행 중단 (오류)", "err"],
  status_write_skipped: ["상태 저장 건너뜀", "warn"], job_end: ["실행 종료", "info"], job_failed: ["실행 실패", "err"], job_auto_resume: ["자동 재개", "warn"],
  stage_done: ["단계 완료", "info"], stage_failed: ["단계 실패", "err"], stats_week_merged: ["주 단위 병합", "info"], unit_committed: ["tray 완료", "done"], unit_failed: ["tray 실패", "err"],
  s1_sample: ["S1 표본", "done"], cleanup_incomplete: ["미완료 정리", "warn"], unit_marked_incomplete: ["재계산 표시", "warn"], config_changed: ["설정 변경", "info"],
  supervisor_start: ["워커 시작", "info"], supervisor_worker_exit: ["워커 종료", "warn"], supervisor_unit_retry: ["재시도", "warn"],
  supervisor_unit_failed: ["실패 처리", "err"], supervisor_crash_shrink: ["워커 축소", "warn"], supervisor_hang_kill: ["멈춤 감지", "err"],
  supervisor_mem_kill: ["메모리 정지", "err"], supervisor_mem_shrink: ["메모리 축소", "mem"], supervisor_mem_grow: ["워커 확대", "mem"],
  replay_build_start: ["재판정 캐시 생성", "info"], replay_tray: ["재판정 tray", "done"], replay_build_done: ["재판정 캐시 완료", "info"],
  week_retired: ["주차 요약 전환", "info"], longterm_pruned: ["장기 요약 삭제", "info"], storage_cleanup: ["저장소 정리", "warn"],
  storage_warning: ["저장 용량 경고", "warn"], ui_slow: ["화면 응답 느림", "warn"], storage_blocked: ["저장 한도 · 일시정지", "err"],
};
const LOGFILTERS = { main: ["주요", (k) => k !== "done"], err: ["오류", (k) => k === "err"], warn: ["워커 · 메모리", (k) => ["warn", "mem", "err"].includes(k)], all: ["전체", () => true] };
function logCard(log) {
  const rows = log.slice().reverse().map((l) => { const [lab, kind] = EVT[l.event] || [l.event, "info"]; return { l, lab, kind }; });
  const f = LOGFILTERS[LOGF] || LOGFILTERS.main, shown = rows.filter((r) => f[1](r.kind));
  const nDone = rows.filter((r) => r.kind === "done").length, nTray = rows.filter((r) => r.l.event === "unit_committed").length;
  const det = (l) => [l.unit, l.week, l.stage, l.msg, l.error, l.event === "ui_slow" ? `${l.path} ${l.seconds}초` : "", l.attempt ? `${l.attempt}회째` : "", l.units && l.week ? `tray ${l.units}` : "",
    l.scored != null ? `유의 ${l.scored}` : "", l.where ? `위치 ${l.where}` : "", l.exitcode != null ? `종료 코드 ${l.exitcode}` : ""].filter(Boolean).map(esc).join(" · ");
  return `<div class="grid"><div class="card s12"><h3>로그<span class="sp"></span><div class="seg mini" id="logf">${Object.entries(LOGFILTERS).map(([k, [n]]) =>
    `<button data-lf="${k}" class="${k === LOGF ? "on" : ""}">${n}</button>`).join("")}</div></h3>
    <div class="log">${shown.map(({ l, lab, kind }) => `<div><b>${new Date(l.ts * 1000).toLocaleTimeString()}</b><span class="lk ${kind}">${kind === "err" ? eggIcon("cracked", 13) : ""}${lab}</span>${det(l)}</div>`).join("") || `<div class="dim">해당 로그 없음</div>`}</div>
    ${LOGF === "main" && nDone ? `<div class="dim logn">tray 완료 ${nTray}건${nDone > nTray ? ` 외 ${nDone - nTray}건` : ""}은 접어 두었습니다 · ‘전체’에서 보기</div>` : ""}</div></div>`;
}

const POST = ["S3_aggregate", "S7_proposal", "S8_validation", "exports", "snapshot", "retention", "storage", "done", "post_partial"];
/* signal screening summary: how many significant pairs were set aside, why, and on what evidence */
function screenLine(R) {
  const S = R && R.screen;
  if (!S || !S.scored_before) return "";
  const why = Object.keys(SCREEN).filter((k) => S.by_reason[k]).map((k) => `${SCREEN[k][0]} ${S.by_reason[k]}`).join(" · ");
  const cov = S.units ? `정밀 통계 tray ${S.trays_with_stats}/${S.units}` : "";
  const t = `유의 ${S.scored_before}쌍 중 ${S.screened}쌍을 가비지 후보로 분류${why ? "<br>" + why : ""}<br>${cov}${S.trays_with_stats < S.units ? " · 나머지는 저장된 구간 개수로 근사" : ""}${S.map_pairs ? `<br>맵 지표가 있는 쌍 ${S.map_pairs}` : "<br>맵 좌표 없음: 맵 연속성 판정은 하지 않음"}`;
  return ` · <a class="lnk term" href="#cases/screened"${tip(t)}>가비지 후보 ${S.screened}쌍 제외</a>`;
}
function postLine(s, st) {
  const R = st.results, P = s.post || {};
  const errs = Object.entries({ ...(s.aggregate && s.aggregate.error ? { S3_aggregate: s.aggregate } : {}), ...P }).filter(([, v]) => v && v.error);
  if (!R && !errs.length) return "";
  const when = R ? new Date(R.generated * 1000).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
  const s7 = R && R.s7, s8 = R && R.s8, ra = s8 && s8.rank_agreement;
  const NAME = { S3_aggregate: "집계", S7_proposal: "기준 제안", S8_validation: "검증", exports: "내보내기", snapshot: "스냅샷", retention: "보존 정리", storage: "용량 점검" };
  const B = st.basis && st.basis.stale ? st.basis : null;
  const stale = B ? `<div class="stline">${IC_CLOCK}<b>이전 설정 결과</b> · ${esc(B.result_scope)} · tray ${B.result_units ?? "–"} 기준 · ${staleAction(B)}</div>` : "";
  return `<div class="aggline">${stale}${R ? `집계 ${when} · tray ${R.units} · 등급×항목 ${(R.pairs || 0).toLocaleString()}쌍 · 유의 ${R.scored}` : ""}
    ${s7 ? ` · 제안 ${s7.proposals}건 · <span class="term"${tip(`표본 tray ${s7.replay_trays}개 · 원소 ${(s7.replay_elements || 0).toLocaleString()}개<br>현행 기준으로 다시 판정했을 때 실제 등급과 같은 비율 ${fmt((s7.replay_fidelity || 0) * 100, 2)}%`)}>재판정 ${s7.replay_trays} tray</span>` : ""}
    ${s8 ? ` · 채택 권장 ${s8.adopt || 0}건` : ""}${screenLine(R)}${R && R.excluded_failed ? ` · <span class="bad-t" style="display:inline">${eggIcon("cracked", 13)}실패 tray ${R.excluded_failed}개 제외</span>` : ""}${s7 && s7.warning ? `<div class="warn-t">⚠ ${esc(s7.warning)}</div>` : ""}${ra && !ra.skipped ? ` · <span class="term"${tip(`발견 ${ra.discovery_weeks}주 / 검증 ${ra.validation_weeks}주의 상위 ${ra.top} 겹침과 순위 상관`)}>순위 일치 ${fmt(ra.overlap * 100, 0)}%</span>` : ""}
    ${errs.map(([k, v]) => `<div class="bad-t">${eggIcon("cracked", 14)} ${NAME[k] || k} 실패 · ${esc(v.error)}</div>`).join("")}</div>`;
}

/* trays that failed every attempt: reasons, whether results left them out, retry */
function failedCard(s, st) {
  const ids = s.failed_units || [];
  if (!ids.length) return "";
  const why = {};
  (s.errors || []).forEach((e) => { const k = String(e.error || "알 수 없음").slice(0, 160); (why[k] = why[k] || []).push(e.unit); });
  const ex = s.excluded_units;
  return `<div class="grid"><div class="card s12 failcard"><h3>${eggIcon("cracked", 18)}실패 tray ${ids.length}개
      <small>${ex ? `전체의 ${fmt(ex / Math.max(s.units_total || 1, 1) * 100, 2)}% · 이 tray를 빼고 집계했습니다` : "집계 전에 다시 시도가 필요합니다"}</small><span class="sp"></span>
      <button class="btn sm" id="retryfail" ${st.worker_alive || st.post_running ? "disabled" : ""} title="실패한 tray만 다시 처리합니다 · 완료된 tray는 건너뜀 · 모두 성공하면 자동으로 다시 집계">다시 시도</button></h3>
    <div class="failwhy">${Object.entries(why).map(([k, us]) => `<div><b>${us.length}건</b><span class="mono">${esc(k)}</span><span class="dim mono">${us.slice(0, 4).map(esc).join(", ")}${us.length > 4 ? " …" : ""}</span></div>`).join("")
      || `<div class="dim">사유 기록 없음</div>`}</div>
    <div class="dim failids mono">${ids.slice(0, 30).map(esc).join(" · ")}${ids.length > 30 ? ` 외 ${ids.length - 30}개` : ""}</div></div></div>`;
}

/* live worker pool (run view) */
const WSTATE = { busy: ["작업 중", "busy"], idle: ["대기", "idle"], starting: ["시작 중", "start"], retiring: ["교체 중", "start"],
  backoff: ["재시작 대기", "bad"], empty: ["꺼짐", "off"] };
const WPHASE = { start: "시작", db_wait: "DB 대기", load: "조회", compute: "계산", write: "저장" };
const ADMIT = { ok: ["정상", "ok"], mem_pause: ["신규 투입 보류", "warn"], mem_shrink: ["워커 축소", "warn"], mem_kill: ["긴급 정지", "bad"] };
const EVK = { start: "시작", worker_exit: "워커 종료", unit_retry: "재시도", unit_failed: "실패 처리", crash_shrink: "축소",
  hang_kill: "멈춤 감지", mem_kill: "메모리 정지", mem_shrink: "메모리 축소", mem_grow: "확대" };
function workersCard(s, st) {
  const g = s.governor, ws = s.workers_live;
  if (!g || !ws) return "";
  const used = g.mem_used, th = g.thresholds || {};
  const pctx = (v) => `${(v * 100).toFixed(1)}%`;
  const ad = ADMIT[g.admission] || [g.admission, "warn"];
  const sec = (v) => v == null ? "" : v < 90 ? `${fmt(v, 0)}s` : `${fmt(v / 60, 1)}분`;
  const tiles = ws.map((w) => {
    const [lab, cls] = w.state === "empty" && w.last_exit === "memory" ? ["메모리로 쉼", "off"] : WSTATE[w.state] || [w.state, "off"];
    return `<div class="wt ${cls}">
      <div class="wh">${henIcon(cls)}<b>W${w.slot}</b><span class="wst">${lab}${w.state === "backoff" && w.backoff_s != null ? ` · ${fmt(w.backoff_s, 0)}s` : ""}</span>${w.restarts ? `<span class="wr" data-tip="비정상 종료 후 다시 띄운 횟수${w.last_exit ? `<br>최근: ${esc(w.last_exit)}` : ""}">↻${w.restarts}</span>` : ""}</div>
      <div class="wu mono">${w.unit ? esc(w.unit) : "–"}${w.attempt > 1 ? `<span class="dim"> #${w.attempt}</span>` : ""}</div>
      <div class="wm"><span>${w.unit ? (WPHASE[w.phase] || w.phase || "") : ""}</span><span class="mono">${sec(w.elapsed)}</span></div>
      <div class="wm dim"><span class="mono">${w.rss_gb != null ? fmt(w.rss_gb, 2) + " GB" : ""}</span><span>완료 ${w.units_done}</span></div></div>`;
  }).join("");
  const ev = (g.events || []).slice().reverse().slice(0, 6).map((e) => `<div><b>${new Date(e.t * 1000).toLocaleTimeString()}</b><span class="tag ${/kill|exit|failed/.test(e.kind) ? "cw" : "c2"}">${EVK[e.kind] || e.kind}</span> ${esc(e.msg)}</div>`).join("");
  const mark = (v, cls) => v != null ? `<i class="${cls}" style="left:${v * 100}%"></i>` : "";
  return `<div class="grid"><div class="card s12 wcard"><h3>${term("워커")}<small>${g.busy} 작업 · 목표 ${g.target} · 최대 ${g.max}</small><span class="sp"></span>
      <span class="tag ${ad[1] === "ok" ? "c3" : "cw"} term"${gtip(ad[0])}>${ad[0]}</span></h3>
    <div class="wgov">
      <div class="memb"><div class="k">${term("메모리")}<span class="mono">${used != null ? pctx(used) : "–"}${g.mem_avail_gb != null ? ` · 여유 ${fmt(g.mem_avail_gb, 1)} GB` : ""}</span></div>
        <div class="mbar"><div style="width:${used != null ? used * 100 : 0}%" class="${used >= th.mem_shrink ? "bad" : used >= th.mem_pause ? "warn" : ""}"></div>${mark(th.mem_pause, "p")}${mark(th.mem_shrink, "s")}${mark(th.mem_kill, "k")}</div></div>
      <div class="stat"><div class="k">${term("단위당 예상")}</div><div class="v">${fmt(g.est_unit_gb, 2)}<small> GB</small></div></div>
      <div class="stat"><div class="k">대기 tray</div><div class="v">${g.queue}</div></div>
      <div class="stat"><div class="k">${term("DB 동시 조회")}</div><div class="v">${g.db_limit ? `${g.db_in_use}<small> / ${g.db_limit}</small>` : `${g.db_in_use}<small> · 제한 없음</small>`}</div></div>
      <div class="stat"><div class="k">${term("자동 재개")}</div><div class="v">${st.auto_resumes || 0}</div></div>
    </div>
    ${g.grow_wait ? `<div class="growwait">${henIcon("idle").replace('<svg', '<svg width="18" height="18"')}${esc(g.grow_wait)}</div>` : ""}
    <div class="wgrid">${tiles}</div>
    ${ev ? `<div class="wev log">${ev}</div>` : ""}</div></div>`;
}

/* ------------------------------------------------------------ views */
const V = {
  async overview() {
    const [o, imp, meta, cases] = await Promise.all([api.get("/api/overview"), api.get("/api/table/importance?limit=400&sort=importance_volume"),
      api.get("/api/table/meta_assoc?limit=100000&min_score=0.0000001&cols=group_grade,check_code,score,theta_shrunk"),
      api.get("/api/table/case_table?limit=100000&cols=group_grade,check_code,case_type,score,two_sided_dir")]);
    setSource(o.source);
    const s = (STATUS || {}).status || {};
    const cmap = new Map(cases.rows.map((r) => [r.group_grade + "|" + r.check_code, r.case_type]));
    const case3 = cases.rows.filter((r) => r.case_type === "case3").sort((a, b) => b.score - a.score);
    const perGrade = o.per_grade.filter((g) => g.n_first_fail).sort((a, b) => b.n_first_fail - a.n_first_fail);
    const nsig = meta.rows.length;
    const kpi = (k, v, sub, color, m, href) => `<a class="card kpi s3 link" href="${href}"><div class="glow" style="background:${color}"></div><div class="k"><i style="background:${color}"></i>${k}<span class="go">›</span></div><div class="v">${v}${sub ? `<small>${sub}</small>` : ""}</div>${m != null ? `<div class="m"><div style="width:${(m * 100).toFixed(1)}%"></div></div>` : ""}</a>`;
    view(`<div class="grid">
        ${kpi("처리 tray", s.units_done ?? 0, "/ " + (s.units_total ?? "–"), "var(--accent)", s.units_total ? s.units_done / s.units_total : 0, "#run")}
        ${kpi("분석 등급", o.grades.length, "", "var(--s3)", null, "#grade")}
        ${kpi(term("유의 신호"), nsig, "쌍", "var(--s4)", null, "#ranking")}
        ${kpi(term("신규 후보"), case3.length, "항목", "var(--lo)", null, "#cases/case3")}
      </div>
      <div class="grid">
        <div class="card s8"><h3>신호 맵<small id="mapn"></small><span class="sp"></span><span class="legend" style="margin:0"><span><i style="background:${C.tealRamp[5]}"></i>등급군 높음</span><span><i style="background:${C.coralRamp[5]}"></i>등급군 낮음</span></span></h3><div id="map"></div><div class="maphint dim">물량이 큰 등급 순. 항목은 등급마다 점수 상위를 고루 뽑아 가장 강한 등급별로 묶음. 칸에 마우스를 올리면 점수, 누르면 상세</div></div>
        <div class="card s4"><h3>등급별 불합격<span class="sp"></span><small>${perGrade.reduce((a, r) => a + r.n_first_fail, 0).toLocaleString()}</small></h3><div id="grades"></div></div>
      </div>
      <div class="grid">
        <div class="card s6"><h3>중요 항목 Top 10<span class="sp"></span><a class="lnk" href="#ranking">전체 보기 ›</a></h3><div id="topf" class="topf"></div><div id="top"></div></div>
        <div class="card s6"><h3>신규 기준 후보<span class="sp"></span><a class="lnk" href="#cases/case3">전체 보기 ›</a></h3><div id="new"></div></div>
      </div>`);
    // signal map: the 12 largest grades × 60 representative checks.
    // Checks are picked round-robin by score within each shown grade so every grade gets its
    // strongest items, then grouped by the grade where each is strongest (reads as blocks).
    const MAP_G = 12, MAP_C = 60;
    const mapCells = meta.rows.filter((r) => r.score > 0).map((r) => ({ g: r.group_grade, c: r.check_code, score: r.score, dir: r.theta_shrunk, case: (CASE[cmap.get(r.group_grade + "|" + r.check_code)] || [""])[0] }));
    const gAll = perGrade.map((g) => g.group_grade).filter((g) => mapCells.some((c) => c.g === g));
    const mapGrades = gAll.slice(0, MAP_G);
    const byG = new Map(mapGrades.map((g) => [g, mapCells.filter((c) => c.g === g).sort((x, y) => y.score - x.score)]));
    const pick = new Set();
    for (let k = 0; pick.size < MAP_C && mapGrades.some((g) => byG.get(g).length > k); k++)
      for (const g of mapGrades) { const c = byG.get(g)[k]; if (c && pick.size < MAP_C) pick.add(c.c); }
    const inMap = mapCells.filter((c) => pick.has(c.c) && byG.has(c.g)), best = new Map();
    inMap.forEach((c) => { const b0 = best.get(c.c); if (!b0 || c.score > b0.score) best.set(c.c, c); });
    const mapChecks = [...pick].sort((x, y) => mapGrades.indexOf(best.get(x).g) - mapGrades.indexOf(best.get(y).g) || best.get(y).score - best.get(x).score);
    signalMap($("#map"), inMap, mapGrades, mapChecks, openDetail);
    const nChecks = new Set(mapCells.map((c) => c.c)).size;
    $("#mapn").textContent = `등급 ${mapGrades.length} × 대표 항목 ${mapChecks.length} (전체 ${gAll.length} × ${nChecks})`;
    const gmax = Math.max(...perGrade.map((r) => r.n_first_fail), 1);
    const gRows = perGrade.slice(0, 11);
    $("#grades").innerHTML = list(gRows, [{ w: "70px", html: (r) => `<span class="nm">${gname(r.group_grade)}</span>` }, { w: "1fr", html: (r) => `<span class="dim">${term("유의 항목")} ${r.n_sig}</span>` },
      { w: "70px", r: 1, cls: "num", html: (r) => r.n_first_fail.toLocaleString() }], { head: false, fill: (r) => r.n_first_fail / gmax, color: () => "var(--s3-bg)" });
    bindList($("#grades"), gRows, (r) => { location.hash = "#grade/" + r.group_grade; });
    const impAll = imp.rows.filter((r) => r.importance_volume > 0).map((r, i) => ({ ...r, _rank: i + 1 }));
    const gp = gatePill(o.gate_grade || {});
    const drawTop = () => {
    const top = caseFilt("overview", impAll, (r) => r.case_type).slice(0, 10), tmax = Math.max(...top.map((r) => r.importance_volume), 1e-9);
    const oneCase = new Set(top.map((r) => r.case_type)).size <= 1 && !CASEF.overview;
    $("#topf").innerHTML = caseSeg("overview", impAll, (r) => r.case_type);
    bindCaseSeg($("#topf"), "overview", drawTop);
    $("#top").innerHTML = list(top, [{ w: "28px", h: "#", html: (r) => `<span class="dim mono">${r._rank}</span>` }, { w: "1fr", h: "평가항목", html: (r) => `<span class="nm">${esc(r.check_code)}</span>${gp(r.check_code)}` },
      { w: "78px", h: "최강 등급", html: (r) => `<span class="dim mono">${gname(r.best_grade)}</span>` }, ...(oneCase ? [] : [{ w: "90px", h: "분류", html: (r) => caseTag(r.case_type) }]),
      { w: "70px", h: term("점수", "물량 기준"), r: 1, cls: "num", html: (r) => fmt(r.importance_volume, 3) }],
    { fill: (r) => r.importance_volume / tmax });
    bindList($("#top"), top, (r) => openDetail(r.best_grade, r.check_code));
    };
    drawTop();
    const nw = case3.slice(0, 10), nmax = Math.max(...nw.map((r) => r.score), 1e-9);
    $("#new").innerHTML = list(nw, [{ w: "70px", h: "등급", html: (r) => `<span class="nm">${gname(r.group_grade)}</span>` }, { w: "1fr", h: "평가항목", html: (r) => `<span class="nm">${esc(r.check_code)}</span>` },
      { w: "70px", h: "방향", html: (r) => dirTag(r.two_sided_dir === "low" ? -1 : 1) }, { w: "64px", h: term("score A"), r: 1, cls: "num", html: (r) => fmt(r.score, 3) }],
    { fill: (r) => r.score / nmax, color: (r) => r.two_sided_dir === "low" ? "var(--lo-bg)" : "var(--hi-bg)" });
    bindList($("#new"), nw, (r) => openDetail(r.group_grade, r.check_code));
  },

  async run() {
    setSource("");
    view(`<div id="run-top"></div><div class="grid"><div class="card s12 crit" id="crit"></div></div><div id="run-rest"></div>`);
    criteriaCard($("#crit"));
    const draw = async () => {
      const st = await api.get("/api/status"); STATUS = st;
      const s = st.status || {}, p = s.units_total ? (s.units_done || 0) / s.units_total : 0;
      const stg = s.stages || {}, ph = s.phase || "";
      const B = st.basis && st.basis.stale ? st.basis : null;
      const running = st.worker_alive || st.post_running;
      // which steps show 'earlier settings' (results) or 'needed again' (S0-S2 after a range / criteria change)
      const mark = (code, done) => {
        if (!B || !done) return null;
        const rs = { "S3–S6": B.steps.S3, S7: B.steps.S7, S8: B.steps.S8 }[code];
        if (rs === "stale") return "stale";
        if (["S0", "S1", "S2"].includes(code) && B.needs_run && !(st.worker_alive && !B.run_scope_changed)) return "need";
        return null;
      };
      const when = B && B.generated ? new Date(B.generated * 1000).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
      const staleTip = B ? `<b>이전 설정으로 완료된 결과</b><br>${B.diff.map((d) => `${esc(d.label)} ${esc(d.old)} → <b>${esc(d.new)}</b>`).join("<br>")}<br>${when} 집계` : "";
      const needTip = B ? (B.diff.some((d) => ["criteria", "profile"].includes(d.part)) ? "기준표·구간 설정이 바뀌어 재개하면 tray 통계를 다시 계산합니다"
        : "분석 범위가 바뀌어 재개하면 tray 목록을 다시 확인합니다 · 이미 처리한 tray는 다시 씁니다") : "";
      const step = (code, name, done, now) => {
        const m = now ? null : mark(code, done), k = m || (done ? "done" : now ? "now" : "wait");
        const ic = stepEgg(code.slice(0, 2)) + (k === "done" ? `<i class="ok"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg></i>` : k === "stale" ? `<i class="ck">${IC_CLOCK}</i>` : "");
        const lab = { done: "완료", now: "진행 중", wait: "대기", stale: "이전 설정", need: code === "S2" ? "다시 확인" : "다시 필요" }[k];
        const t = k === "stale" ? tip(staleTip) : k === "need" ? tip(needTip) : "";
        return `<div class="step ${k}"${t}><span class="si">${ic}</span><div class="sx"><div class="t">${code}<span class="ss">${lab}</span></div><div class="n">${name}</div></div></div>`; };
      if (!location.hash.startsWith("#run") || !$("#run-top")) return;
      $("#run-top").innerHTML = (`<div class="grid"><div class="card s12" style="display:flex;gap:32px;align-items:center;flex-wrap:wrap">
          ${eggPile(p, fmt(p * 100, 0) + "%", `${s.units_done ?? 0} / ${s.units_total ?? "–"} tray`, s.units_total,
            s.state === "completed" && !st.worker_alive && !st.post_running && !!(st.results && st.results.s8))}
          <div style="flex:1;min-width:280px">
            <div class="bar">
              <button class="btn pri" data-cmd="start" ${st.worker_alive ? "disabled" : ""}><svg viewBox="0 0 24 24" fill="currentColor"><path d="M7 5l12 7-12 7z"/></svg>시작</button>
              <button class="btn" data-cmd="pause" ${st.worker_alive ? "" : "disabled"}><svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>일시정지</button>
              <button class="btn" data-cmd="resume">재개</button>
              <button class="btn" data-cmd="stop" ${st.worker_alive ? "" : "disabled"}>중지</button>
            </div>
            ${progressBlock(s, st)}
            </div></div></div></div>`);
      $("#run-rest").innerHTML = (`<div class="grid"><div class="card s12"><h3>단계<span class="sp"></span>
            ${s.units_done ? `<button class="btn sm${B && !B.needs_run && !running ? " pri" : ""}" id="reagg" ${st.post_running || st.worker_alive ? "disabled" : ""} title="쌓인 tray 통계로 S3~S8을 다시 돌립니다. 재판정 캐시가 없을 때만 표본 tray를 다시 조회합니다">${st.post_running ? "집계 중…" : "다시 집계"}</button>` : ""}
            ${st.results ? `<button class="btn sm" id="xlsx" title="집계 결과를 엑셀 보고서로 저장">엑셀 보고서</button>` : ""}</h3><div class="steps">
          ${step("S0", "검증", !!stg.S0_validate, ph === "S0_validate")}
          ${step("S1", "프로파일", !!stg.S1_coverage, ph === "S1_coverage")}
          ${step("S2", "tray 통계", POST.includes(ph) || ph === "S2_done", ph === "S2_unit_association")}
          ${step("S3–S6", "집계 · 점수 · 분류", (!!st.results && ph !== "S3_aggregate") || POST.indexOf(ph) > 0, ph === "S3_aggregate")}
          ${step("S7", "기준 재판정 · 제안", !!(st.results && st.results.s7) && ph !== "S7_proposal", ph === "S7_proposal")}
          ${step("S8", "검증 · 내보내기", !!(st.results && st.results.s8) && !["S8_validation", "exports"].includes(ph), ["S8_validation", "exports", "snapshot", "retention", "storage"].includes(ph))}
        </div>${postLine(s, st)}</div></div>
        ${s.storage_blocked ? `<div class="grid"><div class="card s12 warnbar">저장 한도에 닿아 새 tray 처리를 멈췄습니다. <a href="#storage">저장소</a>에서 정리한 뒤 ‘재개’를 누르세요.</div></div>` : ""}
        ${failedCard(s, st)}
        ${workersCard(s, st)}
        ${logCard(st.log || [])}`);
      $$("#logf button").forEach((b) => b.onclick = () => { LOGF = b.dataset.lf; draw().catch(() => {}); });
      const rf = $("#retryfail"); if (rf) rf.onclick = async () => {
        rf.disabled = true;
        const r = await api.post("/api/control", { command: "resume" }).catch((e) => ({ ok: false, message: e.message }));
        notify(r.ok ? "실패 tray를 다시 처리합니다" : r.message, !r.ok); draw().catch(() => {});
      };
      const ra = $("#reagg"); if (ra) ra.onclick = async () => {
        ra.disabled = true; ra.textContent = "집계 중…";
        const r = await api.post("/api/aggregate").catch((e) => ({ ok: false, message: e.message }));
        notify(r.ok ? "다시 집계를 시작했습니다 · 단계 표시로 진행을 확인하세요" : r.message, !r.ok); draw().catch(() => {});
      };
      const xb = $("#xlsx"); if (xb) xb.onclick = async () => {
        xb.disabled = true;
        const r = await api.post("/api/export_excel").catch((e) => ({ ok: false, message: e.message }));
        xb.disabled = false;
        if (!r.ok) return notify(r.message);
        if (window.DEMO_MODE) return notify(r.message || "데모에서는 엑셀을 만들지 않습니다");
        const a = document.createElement("a"); a.href = "/download/" + encodeURIComponent(r.name); a.download = r.name; a.click();
        notify(`엑셀 저장 · ${r.path}`, false);
      };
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
    const [t, ov] = await Promise.all([api.get(`/api/table/importance?limit=400&sort=${key}`), api.get("/api/overview")]);
    setSource(t.source);
    const gp = gatePill(ov.gate_grade || {});
    const all = t.rows.filter((r) => r[key] > 0).map((r, i) => ({ ...r, _rank: i + 1 }));
    const rows = caseFilt("ranking", all, (r) => r.case_type), max = Math.max(...rows.map((r) => r[key]), 1e-9);
    view(`<div class="bar"><div class="seg"><button data-m="volume" class="${mode === "volume" ? "on" : ""}">${term("물량 기준")}</button><button data-m="critical" class="${mode === "critical" ? "on" : ""}">${term("강한 신호")}</button></div>
        ${caseSeg("ranking", all, (r) => r.case_type)}</div>
      <div class="card">${list(rows, [{ w: "36px", h: "#", html: (r) => `<span class="dim mono">${r._rank}</span>` }, { w: "minmax(120px,1fr)", h: "평가항목", html: (r) => `<span class="nm">${esc(r.check_code)}</span>${gp(r.check_code)}` },
        { w: "90px", h: "최강 등급", html: (r) => `<span class="mono dim">${gname(r.best_grade)}</span>` }, { w: "110px", h: "분류", html: (r) => caseTag(r.case_type) },
        { w: "90px", h: mode === "volume" ? "강한 신호" : "물량", r: 1, cls: "num", html: (r) => `<span class="dim">${fmt(r[mode === "volume" ? "importance_critical" : "importance_volume"], 3)}</span>` },
        { w: "90px", h: mode === "volume" ? "물량" : "강한 신호", r: 1, cls: "num", html: (r) => fmt(r[key], 3) }], { fill: (r) => r[key] / max })}</div>`);
    $$("[data-m]").forEach((b) => b.onclick = () => { location.hash = "#ranking/" + b.dataset.m; });
    bindCaseSeg($("#view"), "ranking", () => V.ranking(param));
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
    const allRows = t.rows.filter((r) => r[key] > 0), rows = caseFilt("grade", allRows, (r) => cmap[r.check_code]);
    const max = Math.max(...rows.map((r) => r[key]), 1e-9);
    const grades = o.per_grade.slice().sort((a, b) => (b.n_first_fail || 0) - (a.n_first_fail || 0));
    const thMax = Math.max(...rows.map((r) => Math.abs(r.theta_shrunk || 0)), 1e-9);
    const div = (th) => { const w = Math.min(Math.abs(th) / thMax, 1) * 100; return `<span class="div2"><span class="neg">${th < 0 ? `<b style="width:${w}%"></b>` : ""}</span><i></i><span class="pos">${th >= 0 ? `<b style="width:${w}%"></b>` : ""}</span><em class="${th < 0 ? "bad-t" : "ok-t"}">${fmt(th, 2)}</em></span>`; };
    const gItems = grades.map((x) => ({ g: x.group_grade, n: x.n_sig, ff: x.n_first_fail || 0 }));
    view(`${gradePicker(gItems, g, null, { label: (x) => `유의 항목 ${x.n} · 불합격 ${x.ff.toLocaleString()}` })}
      <div class="bar"><div class="seg"><button data-m="A" class="${mode === "A" ? "on" : ""}">${term("설명력 A")}</button><button data-m="C" class="${mode === "C" ? "on" : ""}">${term("마지널 위험 C")}</button></div>
        ${caseSeg("grade", allRows, (r) => cmap[r.check_code])}</div>
      <div class="card">${list(rows, [{ w: "minmax(120px,1fr)", h: "평가항목", html: (r) => `<span class="nm">${esc(r.check_code)}</span>` },
        { w: "260px", h: `<span class="div2h"><span>낮음 ▼</span>${term("효과 δ")}<span>높음 ▲</span></span>`, html: (r) => div(r.theta_shrunk) },
        { w: "100px", h: "분류", html: (r) => caseTag(cmap[r.check_code]) }, { w: "56px", h: term("π"), r: 1, cls: "num", html: (r) => `<span class="dim">${fmt(r.pi_stability, 2)}</span>` },
        { w: "80px", h: term(mode === "A" ? "score A" : "score C"), r: 1, cls: "num", html: (r) => fmt(r[key], 3) }], { fill: (r) => r[key] / max })}</div>`);
    bindGradePicker($("#view"), gItems, (x) => `#grade/${x}?m=${mode}`);
    $$("[data-m]").forEach((b) => b.onclick = () => { location.hash = `#grade/${g}?m=${b.dataset.m}`; });
    bindCaseSeg($("#view"), "grade", () => V.grade(param));
    bindList($("#view"), rows, (r) => openDetail(g, r.check_code));
  },

  async cases(param) {
    const tab = param || "case3";
    const [t, ov] = await Promise.all([api.get(`/api/table/case_table?limit=100000&cols=group_grade,check_code,case_type,two_sided_dir,opposite_across_grades,score,score_C,screen,score_raw`), api.get("/api/overview")]);
    setSource(t.source);
    const gate = ov.gate_grade || {};
    const cnt = {}; t.rows.forEach((r) => { cnt[r.case_type] = (cnt[r.case_type] || 0) + 1; });
    const scr = tab === "screened", sv = (r) => (scr ? r.score_raw : r.score) || 0;
    const opp = t.rows.filter((r) => r.opposite_across_grades && r.case_type !== "case1_weak" && r.case_type !== "screened");
    const tabRows = (tab === "opposite" ? opp : t.rows.filter((r) => r.case_type === tab)).sort((a, b) => sv(b) - sv(a));
    const rc = {}; if (scr) tabRows.forEach((r) => { rc[r.screen] = (rc[r.screen] || 0) + 1; });
    if (scr && SCRF && !rc[SCRF]) SCRF = "";
    const all = tab === "opposite" ? caseFilt("opposite", tabRows, (r) => r.case_type) : scr && SCRF ? tabRows.filter((r) => r.screen === SCRF) : tabRows;
    const SHOW = 300, more = CASES_ALL === tab ? 0 : Math.max(all.length - SHOW, 0), rows = more ? all.slice(0, SHOW) : all;
    const max = Math.max(...rows.map(sv), 1e-9);
    const tabs = [["case3", "신규 후보"], ["case2", "타 등급 판정"], ["case1", "판정항목"], ["case1_weak", "재검토"], ["opposite", "등급 간 반대"],
      ...(cnt.screened ? [["screened", "가비지 후보"]] : [])];
    const rseg = scr ? `<div class="seg mini casef"><button data-r="" class="${SCRF ? "" : "on"}">전체<b>${tabRows.length}</b></button>${Object.keys(SCREEN).filter((k) => rc[k]).map((k) =>
      `<button data-r="${k}" class="${SCRF === k ? "on" : ""}">${SCREEN[k][0]}<b>${rc[k]}</b></button>`).join("")}</div>` : "";
    view(`<div class="bar"><div class="seg">${tabs.map(([k, n]) => `<button data-t="${k}" class="${k === tab ? "on" : ""}">${term(n)}<b>${k === "opposite" ? opp.length : cnt[k] || 0}</b></button>`).join("")}</div>
        ${tab === "opposite" ? caseSeg("opposite", tabRows, (r) => r.case_type) : ""}${rseg}</div>
      ${scr ? `<div class="scrnote dim">유의하게 나왔지만 찾으려는 신호가 아니라고 판정해 순위에서 뺀 항목입니다. 눌러서 근거를 확인할 수 있고, 판정 기준은 설정에서 바꿉니다.</div>` : ""}
      <div class="card">${list(rows, [{ w: "80px", h: "등급", html: (r) => `<span class="nm">${gname(r.group_grade)}</span>` }, { w: "minmax(120px,1fr)", h: "평가항목", html: (r) => `<span class="nm">${esc(r.check_code)}</span>` },
        ...(tab === "opposite" ? [{ w: "100px", h: "분류", html: (r) => caseTag(r.case_type) }] : []),
        ...(scr ? [{ w: "110px", h: term("걸러진 이유", "가비지 후보"), html: (r) => screenTag(r.screen) }] : []),
        ...(tab === "case2" ? [{ w: "90px", h: `<span class="term"${gtip("판정 등급")}>판정 등급</span>`, html: (r) => `<span class="mono">${esc(gate[r.check_code] || "–")}</span>` }] : []),
        { w: "80px", h: "방향", html: (r) => dirTag(r.two_sided_dir === "low" ? -1 : 1) },
        ...(scr ? [{ w: "110px", h: `<span class="term"${tip("걸러지기 전의 score A")}>이전 score A</span>`, r: 1, cls: "num", html: (r) => `<span class="dim">${fmt(r.score_raw, 3)}</span>` }]
          : [{ w: "80px", h: term("score A"), r: 1, cls: "num", html: (r) => fmt(r.score, 3) }, { w: "80px", h: term("score C"), r: 1, cls: "num", html: (r) => `<span class="dim">${fmt(r.score_C, 2)}</span>` }])],
      { fill: (r) => sv(r) / max, color: (r) => scr ? "var(--line)" : r.two_sided_dir === "low" ? "var(--lo-bg)" : "var(--hi-bg)" })}
      ${more ? `<div class="morebar"><span class="dim">점수 상위 ${SHOW}개 표시 · ${more.toLocaleString()}개 더 있음</span><button class="btn sm" id="caseall">모두 보기</button></div>` : ""}</div>`);
    $$("[data-t]").forEach((b) => b.onclick = () => { CASES_ALL = null; location.hash = "#cases/" + b.dataset.t; });
    const ca = $("#caseall"); if (ca) ca.onclick = () => { CASES_ALL = tab; V.cases(tab); };
    bindCaseSeg($("#view"), "opposite", () => V.cases(tab));
    $$("[data-r]").forEach((b) => b.onclick = () => { SCRF = b.dataset.r; V.cases(tab); });
    bindList($("#view"), rows, (r) => openDetail(r.group_grade, r.check_code));
  },

  async firstfail(param) {
    const t = await api.get(`/api/table/first_fail_share?limit=100000`);
    setSource(t.source);
    const tot = {}; t.rows.forEach((r) => { tot[r.group_grade] = (tot[r.group_grade] || 0) + r.n_first_fail; });
    const grades = Object.keys(tot).sort((a, b) => tot[b] - tot[a]);
    const g = param || grades[0];
    const rows = t.rows.filter((r) => r.group_grade === g).sort((a, b) => b.share - a.share);
    const gItems = grades.map((x) => ({ g: x, n: tot[x] }));
    view(`${gradePicker(gItems, g, null, { count: (x) => x.n.toLocaleString(), label: (x) => `불합격 ${x.n.toLocaleString()}` })}
      <div class="card"><h3>${gname(g)}<span class="sp"></span><small>판정항목 ${rows.length} · 불합격 ${tot[g].toLocaleString()}</small></h3>
      ${list(rows, [{ w: "minmax(120px,1fr)", h: "판정항목", html: (r) => `<span class="nm">${esc(r.gate_check_code)}</span>` }, { w: "90px", h: "건수", r: 1, cls: "num", html: (r) => `<span class="dim">${r.n_first_fail.toLocaleString()}</span>` },
        { w: "80px", h: term("기여율"), r: 1, cls: "num", html: (r) => pct(r.share) },
        { w: "96px", h: term("주별 추세"), r: 1, html: (r) => trendTag(r) }], { fill: (r) => r.share, color: () => "var(--s3-bg)" })}</div>`);
    bindGradePicker($("#view"), gItems, (x) => "#firstfail/" + x);
  },

  async proposals(param) {
    const DEC = { adopt: ["채택 권장", "c3"], propose: ["제안", "c2"], review: ["검토", "cw"], keep: ["유지", ""] };
    const decTag = (r) => { const d = DEC[r.decision]; if (!d) return `<span class="dim">${esc(r.decision || "")}</span>`;
      const extra = r.validation_pass_share != null ? `<br>검증 통과 ${fmt(r.validation_pass_share * 100, 0)}% 구간` : "";
      const se = r.side_effects ? `<br>다른 등급 상승 ${r.side_effects}개` : "";
      return `<span class="tag ${d[1]} term"${tip(`${d[0]}${extra}${se}`)}>${d[0]}</span>`; };
    const [p, v] = await Promise.all([api.get(`/api/table/criteria_proposal?limit=500`), api.get(`/api/table/validation?limit=100000`)]);
    setSource(p.source);
    if (!STATUS) STATUS = await api.get("/api/status").catch(() => null);
    const scen = (p.source === "result" ? STATUS && STATUS.results && STATUS.results.scenarios : STATUS && STATUS.fixture && STATUS.fixture.scenarios) || {};
    const scenOf = (c) => Object.keys(scen).find((k) => (scen[k].checks || []).length === 1 && scen[k].checks[0] === c) || Object.keys(scen).find((k) => (scen[k].checks || []).includes(c));
    const rec = {}; v.rows.forEach((r) => { (rec[r.group_grade + "|" + r.check_code] = rec[r.group_grade + "|" + r.check_code] || []).push(r.recall); });
    const SORTS = { grade: ["등급순", (a, b) => a.group_grade.localeCompare(b.group_grade) || b.recall - a.recall], recall: ["검출 높은 순", (a, b) => b.recall - a.recall],
      fa: ["과검 낮은 순", (a, b) => a.false_alarm - b.false_alarm], auc: ["AUC 높은 순", (a, b) => b.auc - a.auc] };
    const sort = SORTS[param] ? param : "grade";
    const rows = p.rows.slice().sort(SORTS[sort][1]);
    const lim = (lo, hi) => lo != null && hi != null ? `${fmt(lo, 2)} – ${fmt(hi, 2)}` : lo != null ? `≥ ${fmt(lo, 2)}` : hi != null ? `≤ ${fmt(hi, 2)}` : "–";
    const change = (r) => {
      const parts = [];
      if (r.prop_lower != null && r.cur_lower != null && r.prop_lower !== r.cur_lower) parts.push(r.prop_lower - r.cur_lower);
      if (r.prop_upper != null && r.cur_upper != null && r.prop_upper !== r.cur_upper) parts.push(r.prop_upper - r.cur_upper);
      const cl = r.cur_lower, cu = r.cur_upper, pl = r.prop_lower, pu = r.prop_upper;
      const tight = (pl != null && (cl == null || pl > cl)) || (pu != null && (cu == null || pu < cu));
      const loose = (cl != null && (pl == null || pl < cl)) || (cu != null && (pu == null || pu > cu));
      const kind = tight && !loose ? "조임" : loose && !tight ? "완화" : tight && loose ? "변경" : "유지";
      const d = parts.map((x) => (x > 0 ? "+" : "−") + fmt(Math.abs(x), 2)).join(" / ");
      return `<span class="chg"><span class="dim">${lim(cl, cu)}</span><span class="arr">→</span><b>${lim(pl, pu)}</b>
        <span class="tag ${kind === "조임" ? "cw" : kind === "완화" ? "c3" : kind === "유지" ? "" : "c2"} term"${gtip(kind)}>${kind}${d ? " " + d : ""}</span></span>`;
    };
    const pwarn = (p.rows.find((r) => r.warning) || {}).warning;
    view(`${pwarn ? `<div class="card warnbar" style="margin-bottom:14px">${esc(pwarn)}</div>` : ""}<div class="bar"><div class="seg">${Object.entries(SORTS).map(([k, [n]]) => `<button data-sort="${k}" class="${k === sort ? "on" : ""}">${n}</button>`).join("")}</div></div>
      <div class="card noclip">${table([
      ...(sort === "grade" ? [] : [{ h: "등급", html: (r) => `<span class="nm">${gname(r.group_grade)}</span>` }]),
      { h: "평가항목", html: (r) => `<span class="nm">${esc(r.check_code)}</span>` },
      { h: "현행 → 제안", html: (r) => change(r) },
      { h: term("AUC"), n: 1, html: (r) => fmt(r.auc, 2) }, { h: term("검출"), n: 1, html: (r) => pct(r.recall) }, { h: term("과검"), n: 1, html: (r) => pct(r.false_alarm) },
      { h: term("검증 10구간"), n: 1, html: (r) => { const a = rec[r.group_grade + "|" + r.check_code] || []; return a.length ? `<span class="dim">${pct(Math.min(...a))} – ${pct(Math.max(...a))}</span>` : "–"; } },
      { h: "목표", n: 1, html: (r) => `<span class="mono">${tgtFmt(r.target)}</span>` },
      { h: term("판정", "제안 판정"), html: (r) => decTag(r) },
      { h: "", html: (r) => { const k = scenOf(r.check_code); return k ? `<button class="btn sm ghost" data-ss="${esc(k)}" title="이 평가항목 기준을 바꾸는 시나리오를 스윗스팟에서 열기">스윗스팟 ›</button>` : ""; } }],
      rows, { click: true, group: sort === "grade" ? (r) => r.group_grade : null, groupHtml: (k) => `<span class="nm">${esc(k)}</span><span class="dim"> · 제안 ${rows.filter((x) => x.group_grade === k).length}</span>` })}</div>`);
    $$("[data-sort]").forEach((b) => b.onclick = () => { location.hash = "#proposals/" + b.dataset.sort; });
    $$("[data-ss]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); location.hash = "#sweetspot/" + b.dataset.ss; });
    bindTable($("#view"), rows, (r) => openDetail(r.group_grade, r.check_code));
  },

  async sweetspot(param) {
    const o = await api.get("/api/overview");
    const scBody = (x) => x && x.startsWith("C_") ? { checks: x.slice(2).split("+") } : { scenario_id: x || null };
    const first = await api.post("/api/sweetspot", { ...scBody(param), targets: o.targets });
    const cand = first.source === "result" ? await api.get("/api/replay_candidates").catch(() => ({ candidates: [] })) : { candidates: [] };
    setSource(first.source);
    const sid = first.scenario_id, info = first.scenario_info || {};
    const gi = new Map((first.grade_info || []).map((x) => [x.grade_code, x]));
    const all = [...gi.keys()];
    const st = { unit: new Map(), val: new Map(), filt: "move", q: "", more: false, r: null, sets: [] };
    const setTargets = (ts) => { st.unit.clear(); st.val.clear(); (ts || []).filter((t) => gi.has(t.group_grade)).forEach((t) => { st.unit.set(t.group_grade, t.type); st.val.set(t.group_grade, +t.value); }); };
    setTargets(o.targets);
    const unitOf = (g) => g === "good_loss" ? "ratio" : st.unit.get(g) || "ratio";
    const unitVal = (t, v) => v == null ? "–" : t === "ratio" ? fmt(v * 100, 3) + "%" : fmt(v, 2) + "개";
    const relTxt = (v) => (v > 0 ? "+" : "") + (Math.abs(v) >= 1e8 ? "신규" : fmt(v * 100, Math.abs(v) < 0.01 ? 2 : 1) + "%");
    const copt = (cand.candidates || []).map((c) => `<option value="${esc(c.check_code)}">${esc(c.check_code)}${c.grade ? " · " + esc(c.grade) : ""}</option>`).join("");
    view(`<div class="bar"><div class="seg">${first.scenarios.map((s) => `<button data-s="${esc(s)}" class="${s === sid ? "on" : ""}">${esc(((info[s] && info[s].checks) || [s]).map((c) => c.replace("check_", "")).join(" + "))}</button>`).join("")}</div>
      ${copt ? `<span class="sspick"><span class="term"${tip("재판정 캐시에 있는 평가항목 1~2개를 골라 기준선을 함께 움직여 봅니다. 몇 초 안에 다시 계산됩니다")}>항목 조합</span>
        <select id="pk1">${copt}</select>+<select id="pk2"><option value="">없음</option>${copt}</select><button class="btn sm" id="pkgo">보기</button></span>` : ""}</div>
      <div class="grid">
        <div class="card s4 cond"><h3>프리셋 <small id="pcount"></small></h3>
          <div class="plist" id="plist"></div>
          <div class="psave" id="psave"></div>
          <div class="curbox">
            <div class="sub">현재 조건</div>
            <div class="crow"><span class="ck">${term("권장점 기준")}</span><div class="seg mini" id="obj"><button data-o="max_good">${esc(o.good_grade || "양품")} 최대</button><button data-o="center">구간 중앙</button></div></div>
            <div class="crow"><span class="ck">${term("입력 안 한 등급")}</span><span class="rule">현행 +<input type="number" step="any" min="0" id="tol">%</span></div>
            <div class="counts" id="counts"></div>
          </div>
          <button class="btn pri" id="go">탐색</button></div>
        <div class="card s8"><div id="sum"></div><div id="chart" style="margin-top:14px"></div></div>
      </div>
      <div class="card"><div class="imphead"><h3>등급 목표 · 영향</h3><div class="seg mini" id="filt"></div><input id="q" placeholder="등급 검색" autocomplete="off"></div>
        <div class="goodpin" id="goodpin"></div>
        <div class="hint">목표 칸에 값을 넣으면 목표, 비우면 현상 유지 · Enter로 탐색</div><div id="imp"></div></div>`);
    const BASE = { name: "제안 기준", builtin: true, targets: (o.targets || []).filter((t) => t.group_grade !== o.good_grade), tolerance: +((first.hold && first.hold.tolerance) || 0), objective: first.objective || "max_good" };
    const keep = SS_KEEP;
    if (keep) { setTargets(keep.targets); st.obj = keep.objective; st.active = keep.active; $("#tol").value = +(keep.tolerance * 100).toPrecision(6); }
    else { st.obj = BASE.objective; st.active = BASE.name; $("#tol").value = +(BASE.tolerance * 100).toPrecision(6); }
    const drawObj = () => {
      $$("#obj button").forEach((b) => { b.classList.toggle("on", b.dataset.o === st.obj); b.title = b.dataset.o === "max_good" ? "달성 구간 안에서 양품률이 가장 높은 점" : "달성 구간의 가운데 점"; });
    };
    drawObj();
    $$("#obj button").forEach((b) => b.onclick = () => { st.obj = b.dataset.o; drawObj(); presets(); go(); });
    const dirty = (on = true) => { $("#go").classList.toggle("dirty", on); presets(); };
    const collect = () => [...st.val].filter(([, v]) => v != null && !Number.isNaN(v)).map(([g, v]) => ({ group_grade: g, type: unitOf(g), value: v }));
    const counts = () => {
      const r = st.r, nT = collect().length, nMove = (r ? r.grade_info : first.grade_info).filter((x) => x.moving && x.grade_code !== "good_loss").length;
      $("#counts").innerHTML = `<div><b>${nT}</b><span>목표</span></div><div><b>${all.filter((g) => g !== "good_loss").length - collect().filter((t) => t.group_grade !== "good_loss").length}</b><span>현상 유지</span></div><div><b>${nMove}</b><span>${term("영향 등급")}</span></div>`;
    };
    const isWarn = (x) => x && (x.side_effect || x.status === "exceeded");
    const drawTable = () => {
      const r = st.r; if (!r) return;
      const imp = new Map(r.impact.map((x) => [x.grade_code, x]));
      const rows = r.grade_info.map((g) => ({ ...g, imp: imp.get(g.grade_code), tgt: st.val.has(g.grade_code) }));
      const mag = (x) => Math.max(x.max_up, -x.max_down);
      const isMove = (x) => x.moving || x.tgt || isWarn(x.imp);
      const n = { move: rows.filter(isMove).length, tgt: rows.filter((x) => x.tgt).length, warn: rows.filter((x) => isWarn(x.imp)).length, all: rows.length };
      $("#filt").innerHTML = [["move", "영향"], ["tgt", "목표"], ["warn", "주의"], ["all", "전체"]].map(([k, l]) => `<button data-f="${k}" class="${st.filt === k ? "on" : ""}">${l} ${n[k]}</button>`).join("");
      $$("#filt button").forEach((b) => b.onclick = () => { st.filt = b.dataset.f; st.more = false; drawTable(); });
      let list = rows.filter((x) => st.filt === "all" || (st.filt === "move" ? isMove(x) : st.filt === "tgt" ? x.tgt : isWarn(x.imp)));
      if (st.q) list = list.filter((x) => x.grade_code.includes(st.q) || (x.grade_code === "good_loss" && "정상 손실".includes(st.q)));
      list.sort((a, b) => (isWarn(b.imp) - isWarn(a.imp)) || (b.tgt - a.tgt) || mag(b) - mag(a));
      const LIM = 30, shown = st.more ? list : list.slice(0, LIM), hidden = rows.length - list.length;
      const curIn = (x, u) => u === "ratio" ? x.cur_ratio : x.cur_count;
      $("#imp").innerHTML = (list.length ? table([
        { h: "등급", html: (x) => `<span class="nm">${x.grade_code === "good_loss" ? term("정상 손실") : esc(x.grade_code)}</span>` },
        { h: "단위", html: (x) => x.grade_code === "good_loss" || x.cur_count == null ? `<span class="dim">%</span>` : `<div class="seg mini" data-g="${esc(x.grade_code)}"><button data-u="ratio" class="${unitOf(x.grade_code) === "ratio" ? "on" : ""}">%</button><button data-u="count" class="${unitOf(x.grade_code) === "count" ? "on" : ""}">개</button></div>` },
        { h: "목표 ≤", n: 1, html: (x) => { const u = unitOf(x.grade_code), v = st.val.get(x.grade_code), c = curIn(x, u);
          return `<input class="tin${x.tgt ? " set" : ""}" data-g="${esc(x.grade_code)}" type="number" step="any" min="0" value="${v == null ? "" : u === "ratio" ? +(v * 100).toPrecision(6) : v}" placeholder="${x.grade_code === "good_loss" ? "제약 없음" : "유지 " + (c == null ? "" : u === "ratio" ? fmt(c * 100, 3) : fmt(c, 2))}">`; } },
        { h: "현행", n: 1, html: (x) => x.imp ? unitVal(x.imp.metric, x.imp.cur_value) : "–" },
        { h: "권장점", n: 1, html: (x) => x.imp ? unitVal(x.imp.metric, x.imp.new_value) : "–" },
        { h: term("변화율"), n: 1, html: (x) => { const i = x.imp; if (!i || !i.cur_value) return `<span class="dim">–</span>`; const v = (i.new_value - i.cur_value) / Math.abs(i.cur_value);
          return Math.abs(v) < 1e-9 ? `<span class="dim">0%</span>` : `<span class="${v > r.side_effect_rel ? "bad-t" : v < 0 ? "ok-t" : "dim"}">${relTxt(v)}</span>`; } },
        { h: term("기준 범위 내 변화"), n: 1, html: (x) => !x.moving ? `<span class="dim">변화 없음</span>` : `<span class="rng"><span class="${x.max_down < -1e-9 ? "ok-t" : "dim"}">${Math.abs(x.max_down) < 1e-9 ? "0%" : relTxt(x.max_down)}</span><span class="dim"> ~ </span><span class="${x.max_up > r.side_effect_rel ? "bad-t" : "dim"}">${Math.abs(x.max_up) < 1e-9 ? "0%" : relTxt(x.max_up)}</span></span>` },
        { h: "상태", html: (x) => { const i = x.imp; if (!i) return ""; const t = i.status === "met" ? `<span class="tag c3">${i.target_type === "hold" ? "유지" : "달성"}</span>` : i.status === "exceeded" ? `<span class="tag cw">초과</span>` : "";
          return t + (i.side_effect ? ` <span class="tag term cw"${gtip("부작용")}>⚠ 부작용</span>` : ""); } }],
        shown, { rowClass: (x) => (isWarn(x.imp) ? "warn" : "") + (x.tgt ? " tgt-row" : "") }) : `<div class="empty">해당 등급 없음</div>`)
        + (list.length > shown.length ? `<button class="btn more" id="more">나머지 ${list.length - shown.length}개 더 보기</button>` : "")
        + (st.filt === "move" && hidden ? `<button class="btn more ghost" id="showall">변화 없음 ${hidden}개 등급 펼치기</button>` : "");
      $$("#imp .tin").forEach((inp) => {
        inp.oninput = () => { const g = inp.dataset.g; if (inp.value === "") st.val.delete(g); else st.val.set(g, unitOf(g) === "ratio" ? +inp.value / 100 : +inp.value); inp.classList.toggle("set", inp.value !== ""); dirty(); counts(); };
        inp.onkeydown = (e) => { if (e.key === "Enter") go(); };
      });
      $$("#imp .seg.mini").forEach((sg) => $$("button", sg).forEach((b) => b.onclick = () => { const g = sg.dataset.g; st.unit.set(g, b.dataset.u); st.val.delete(g); dirty(); drawTable(); counts(); }));
      const m = $("#more"); if (m) m.onclick = () => { st.more = true; drawTable(); };
      const sa = $("#showall"); if (sa) sa.onclick = () => { st.filt = "all"; st.more = false; drawTable(); };
    };
    $("#q").oninput = (e) => { st.q = e.target.value.trim(); drawTable(); };
    const run = async () => {
      const r = st.r = await api.post("/api/sweetspot", { ...scBody(sid), targets: collect(), hold: { tolerance: (+$("#tol").value || 0) / 100 }, objective: st.obj });
      const region = r.dims === 1 ? r.region.map(([a, b]) => `${fmt(a, 2)}–${fmt(b, 2)}`).join(", ") : r.bbox ? `${fmt(r.bbox.t1[0], 1)}–${fmt(r.bbox.t1[1], 1)} × ${fmt(r.bbox.t2[0], 1)}–${fmt(r.bbox.t2[1], 1)}` : "";
      const nm = (p) => `${p.group_grade}${p.hold ? "(유지)" : ""}`;
      const conf = r.conflicts.slice(0, 3).map((p) => `${nm(p[0])} ↔ ${nm(p[1])}`).join(", ") + (r.conflicts.length > 3 ? ` 외 ${r.conflicts.length - 3}쌍` : "");
      const nWarn = r.impact.filter(isWarn).length;
      $("#sum").innerHTML = `<div class="verdict ${r.feasible ? "ok" : "no"}"><i>${r.feasible ? "✓" : "✕"}</i>${r.feasible ? "모든 목표 달성 가능" : "동시 달성 불가"}</div>
        <div class="kv"><div class="stat"><div class="k">${term(r.feasible ? "달성 구간" : "충돌")}</div><div class="v" style="font-size:14px">${esc(r.feasible ? region : conf || "–")}</div></div>
        <div class="stat"><div class="k">${term(r.feasible ? "권장점" : "최소 위반점")}</div><div class="v" style="font-size:15px">${esc(Object.values(r.best).map((v) => fmt(v, 2)).join(" , "))}</div></div>
        <div class="stat"><div class="k">${term("주의 등급")}</div><div class="v" style="font-size:15px"><span class="${nWarn ? "bad-t" : ""}">${nWarn}</span></div></div></div>`;
      if (r.dims === 1) curves1D($("#chart"), r, r.targets); else heat2D($("#chart"), r, r.targets);
      const gd = r.good;
      $("#goodpin").innerHTML = !gd ? "" : (() => {
        const d = gd.new - gd.cur, cls = d < -1e-12 ? "bad-t" : d > 1e-12 ? "ok-t" : "dim";
        return `<div class="gp-name"><span class="nm">${esc(gd.grade_code)}</span><span class="dim">${term("최종 양품률")}</span></div>
          <div class="gp-v"><span class="k">현행</span><b>${fmt(gd.cur * 100, 2)}%</b></div>
          <div class="gp-arrow">→</div>
          <div class="gp-v"><span class="k">${r.feasible ? "권장점" : "최소 위반점"}${r.objective === "max_good" ? " · 최대화" : ""}</span><b>${fmt(gd.new * 100, 2)}%</b></div>
          <div class="gp-v"><span class="k">증감</span><b class="${cls}">${Math.abs(d) < 1e-12 ? "0%p" : (d > 0 ? "▲ " : "▼ ") + fmt(Math.abs(d) * 100, 2) + "%p"}</b></div>
          <div class="gp-v"><span class="k">${term("기준 범위 내")}</span><b class="rng">${fmt(gd.min * 100, 2)} ~ ${fmt(gd.max * 100, 2)}%</b></div>`; })();
      st.more = false; dirty(false); counts(); drawTable();
    };
    const go = () => run().catch((e) => notify(e.message));
    const snap = () => ({ targets: collect(), tolerance: (+$("#tol").value || 0) / 100, objective: st.obj });
    const sig = (x) => JSON.stringify([[...x.targets].map((t) => [t.group_grade, t.type, +(+t.value).toPrecision(8)]).sort(), +(+x.tolerance).toPrecision(8), x.objective || "max_good"]);
    const all3 = () => [BASE, ...st.sets];
    const tgtChip = (t) => `<span class="pchip">${esc(t.group_grade === "good_loss" ? "정상 손실" : t.group_grade)} ≤ ${t.type === "ratio" ? fmt(t.value * 100, 3) + "%" : fmt(t.value, 2) + "개"}</span>`;
    const presets = () => {
      if (!$("#plist")) return;
      const cur = sig(snap()), act = all3().find((x) => x.name === st.active), modified = act && sig(act) !== cur;
      SS_KEEP = { ...snap(), active: st.active };
      $("#pcount").textContent = `${all3().length}개`;
      $("#plist").innerHTML = all3().map((x) => {
        const on = x.name === st.active;
        return `<div class="pcard${on ? " on" : ""}" data-p="${esc(x.name)}" role="button" tabindex="0">
          <div class="ph"><span class="pn">${esc(x.name)}</span>${x.builtin ? `<span class="pb term"${tip("기준 제안 · 검증 · 엑셀 보고서에 쓰이는 목표입니다. 다른 프리셋의 ‘제안 기준으로’로 바꿀 수 있습니다")}>결과에 쓰임</span>` : ""}
            ${on ? `<span class="pstate ${modified ? "mod" : ""}">${modified ? "수정됨" : "사용 중"}</span>` : ""}
            ${x.builtin ? "" : `<button class="pdel" data-del="${esc(x.name)}" title="삭제">×</button>`}</div>
          <div class="pm">목표 ${x.targets.length} · ${x.objective === "center" ? "구간 중앙" : esc(o.good_grade || "양품") + " 최대"} · 유지 +${fmt(x.tolerance * 100, 3)}%</div>
          ${x.targets.length ? `<div class="pcs">${x.targets.slice(0, 3).map(tgtChip).join("")}${x.targets.length > 3 ? `<span class="pchip more">+${x.targets.length - 3}</span>` : ""}</div>` : ""}
          ${x.builtin || sameTargets(x, BASE) ? "" : `<button class="lnk pset" data-set="${esc(x.name)}" title="이 프리셋의 목표를 기준 제안 · 검증에 쓰는 목표로 바꿉니다">제안 기준으로 ›</button>`}
        </div>`;
      }).join("");
      $$("#plist .pset").forEach((b) => b.onclick = (e) => { e.stopPropagation(); const x = all3().find((p) => p.name === b.dataset.set); if (x) promote(x.targets, b); });
      $$("#plist .pcard").forEach((el) => {
        const apply = () => { const x = all3().find((p) => p.name === el.dataset.p); if (!x) return; st.active = x.name; setTargets(x.targets); $("#tol").value = +(x.tolerance * 100).toPrecision(6); st.obj = x.objective || "max_good"; drawObj(); go(); };
        el.onclick = (e) => { if (!e.target.closest(".pdel") && !e.target.closest(".pset")) apply(); };
        el.onkeydown = (e) => { if (e.key === "Enter") apply(); };
      });
      $$("#plist .pdel").forEach((b) => b.onclick = async () => {
        const name = b.dataset.del; if (!confirmDel(b)) return;
        try { await api.post("/api/target_sets", { name, delete: true }); if (st.active === name) st.active = null; await loadSets(); notify(`삭제됨 · ${name}`, false); } catch (e) { notify(e.message); }
      });
      // secondary actions
      const canOverwrite = modified && act && !act.builtin;
      $("#psave").innerHTML = st.saving
        ? `<div class="pform"><input id="setname" placeholder="프리셋 이름" maxlength="60" value="${esc(st.saving === true ? "" : st.saving)}"><button class="btn pri sm" id="setsave">저장</button><button class="btn sm" id="setcancel">취소</button></div>`
        : `<div class="pacts">${canOverwrite ? `<button class="lnk" id="setover">‘${esc(act.name)}’에 덮어쓰기</button>` : ""}<button class="lnk" id="setnew">＋ 현재 조건을 새 프리셋으로</button>
            ${sameTargets(snap(), BASE) ? "" : `<button class="lnk" id="setbase" title="지금 입력한 목표를 기준 제안 · 검증에 쓰는 목표로 바꿉니다">현재 목표를 제안 기준으로</button>`}</div>`;
      const bb = $("#setbase"); if (bb) bb.onclick = () => promote(snap().targets, bb);
      const nb = $("#setnew"); if (nb) nb.onclick = () => { st.saving = true; presets(); $("#setname").focus(); };
      const ob = $("#setover"); if (ob) ob.onclick = () => save(act.name);
      const sb = $("#setsave"); if (sb) { sb.onclick = () => save($("#setname").value.trim()); $("#setname").onkeydown = (e) => { if (e.key === "Enter") save($("#setname").value.trim()); if (e.key === "Escape") { st.saving = false; presets(); } }; }
      const cb = $("#setcancel"); if (cb) cb.onclick = () => { st.saving = false; presets(); };
    };
    const sameTargets = (a, b) => JSON.stringify([...a.targets].map((t) => [t.group_grade, t.type, +(+t.value).toPrecision(8)]).sort()) ===
      JSON.stringify([...b.targets].map((t) => [t.group_grade, t.type, +(+t.value).toPrecision(8)]).sort());
    const promote = async (targets, btn) => {
      if (!btn.dataset.armed) { btn.dataset.armed = 1; const t0 = btn.textContent; btn.textContent = `목표 ${targets.length}개로 바꿀까요? 다시 눌러 확인`;
        setTimeout(() => { if (btn.isConnected) { delete btn.dataset.armed; btn.textContent = t0; } }, 3000); return; }
      const r = await api.post("/api/proposal_targets", { targets }).catch((e) => ({ ok: false, message: e.message }));
      if (!r.ok) return notify(r.message || "저장 실패");
      BASE.targets = r.targets; o.targets = r.targets; st.active = BASE.name; setTargets(r.targets); go();
      notify(r.demo ? "제안 기준을 바꿨습니다 (데모: 이 화면에서만)" : "제안 기준을 바꿨습니다 · 실행 화면 ‘다시 집계’ 후 기준 제안 · 검증에 반영됩니다", false);
    };
    const confirmDel = (b) => { if (b.dataset.armed) return true; b.dataset.armed = 1; b.textContent = "삭제?"; b.classList.add("armed"); setTimeout(() => { if (b.isConnected) { delete b.dataset.armed; b.textContent = "×"; b.classList.remove("armed"); } }, 2500); return false; };
    const save = async (name) => {
      if (!name) { const i = $("#setname"); i && i.focus(); return notify("프리셋 이름을 입력하세요"); }
      if (name === BASE.name) return notify(`‘${BASE.name}’은 결과에 쓰이는 목표라 다른 이름을 쓰세요`);
      try { await api.post("/api/target_sets", { name, ...snap() }); st.active = name; st.saving = false; await loadSets(); notify(`저장됨 · ${name}`, false); } catch (e) { notify(e.message); }
    };
    const loadSets = async () => { st.sets = (await api.get("/api/target_sets")).sets || []; presets(); };
    $("#tol").oninput = () => dirty();
    presets();
    $("#go").onclick = go;
    $$("[data-s]").forEach((b) => b.onclick = () => { location.hash = "#sweetspot/" + b.dataset.s; });
    const pk = $("#pkgo"); if (pk) {
      const now = (info[sid] && info[sid].checks) || [];
      if (now[0]) $("#pk1").value = now[0];
      if (now[1]) $("#pk2").value = now[1];
      pk.onclick = () => { const a = $("#pk1").value, b = $("#pk2").value; location.hash = "#sweetspot/C_" + [a, b].filter((x, i) => x && (i === 0 || x !== a)).join("+"); };
    }
    await loadSets().catch(() => {});
    await run();
  },

  async evidence() {
    const o = await api.get("/api/overview");
    const ss = await api.post("/api/sweetspot", { targets: o.targets });
    setSource(ss.source);
    await EV.mount($("#view"), {
      targets: o.targets, scenarios: ss.scenarios, info: ss.scenario_info || {},
      onExport: async () => {
        try { const r = await api.post("/api/evidence", { top_n: 1000 }); notify(`내보냄 · ${r.dir}`, false); } catch (e) { notify(e.message); }
      },
    });
  },

  async storage() {
    setSource("");
    const s = await api.get("/api/storage"), GB = 1e9, tot = s.total / GB, used = fmtBytes(s.total).split(" ");
    const names = { unit_trays: "tray 결과", stats_weekly: "주 단위 통계", replay: "재판정 캐시", longterm: "장기 월 요약", results: "결과 테이블",
      snapshots: "결과 스냅샷", evidence: "근거 패키지", fixtures: "샘플 결과", ai_bundle: "AI 묶음", reports: "엑셀 보고서", state_other: "상태 · 로그" };
    const parts = Object.entries(s.parts).filter(([, v]) => v > 0).map(([k, v]) => ({ k: names[k] || k, v })).sort((x, y) => y.v - x.v), pmax = Math.max(...parts.map((p) => p.v), 1);
    const LV = { ok: ["정상", "ok-t"], over_target: ["목표 초과 · 정리 후보를 확인하세요", "warn-t"], near_max: ["상한 근접 · 자동 정리 대상", "bad-t"], over_max: ["상한 초과", "bad-t"] };
    const lv = LV[s.level] || LV.ok;
    view(`<div class="grid">
      <div class="card kpi s4"><div class="glow" style="background:var(--accent)"></div><div class="k"><i style="background:var(--accent)"></i>사용량</div><div class="v">${used[0]}<small>${used[1]} · 목표의 ${fmt(tot / s.target_gb * 100, tot / s.target_gb < 0.1 ? 2 : 0)}%</small></div>
        <div class="basketw">${eggBasket(tot / s.max_gb, s.target_gb / s.max_gb, s.level || "ok")}</div>
        <div class="bar" style="margin:10px 0 0;justify-content:space-between"><span class="mono dim">목표 ${s.target_gb} GB</span><span class="mono dim">상한 ${s.max_gb} GB</span></div>
        <div class="${lv[1]}" style="margin-top:8px;font-size:12.5px">${lv[0]}${s.blocked ? " · 새 tray 처리 멈춤" : ""}</div></div>
      <div class="card kpi s4"><div class="k"><i style="background:var(--s3)"></i>디스크 여유</div><div class="v">${fmt(s.disk_free / GB, 0)}<small>GB</small></div></div>
      <div class="card kpi s4"><div class="k"><i style="background:var(--s2)"></i>${term("분석 기간", "보존 기간")}</div><div class="v">${s.window_days ? s.window_days : "전체"}<small>${s.window_days ? "일" : ""}</small></div>
        <div class="dim" style="font-size:12px;margin-top:8px">지난 주차는 ${s.after_window === "delete" ? "삭제" : "월 요약으로 전환"} · 전환한 tray ${s.retired}</div></div>
      <div class="card s7">${list(parts, [{ w: "1fr", html: (p) => p.k }, { w: "120px", r: 1, cls: "num", html: (p) => fmtBytes(p.v) }], { head: false, fill: (p) => p.v / pmax })}</div>
      <div class="card s5"><h3>정리</h3>
        ${(s.candidates || []).map((c) => `<div class="cleanrow"><div><b>${esc(c.label)}</b><div class="dim">${esc(c.note)}</div></div><span class="mono">${fmtBytes(c.bytes)}</span><button class="btn sm" data-clean="${esc(c.key)}">지우기</button></div>`).join("") || `<div class="dim" style="font-size:12.5px">지울 수 있는 항목이 없습니다</div>`}
        ${s.oldest_weeks && s.oldest_weeks.length ? `<div class="cleanrow"><div><b>가장 오래된 주차 ${esc(s.oldest_weeks[0])}</b><div class="dim">분석 데이터 · ${s.after_window === "delete" ? "삭제" : "월 요약으로 전환 후 tray 결과 삭제"}</div></div><span></span>
          <button class="btn sm" id="retire" title="확인 후에만 실행됩니다">요약 전환</button></div>` : ""}</div></div>`);
    $$("[data-clean]").forEach((b) => b.onclick = async () => {
      if (!b.dataset.armed) { b.dataset.armed = 1; b.textContent = "정말 지우기?"; return; }
      const r = await api.post("/api/storage/cleanup", { keys: [b.dataset.clean] }).catch((e) => ({ ok: false, message: e.message }));
      notify(r.ok ? "정리했습니다" : r.message, !r.ok); route();
    });
    const rt = $("#retire"); if (rt) rt.onclick = async () => {
      if (!rt.dataset.armed) { rt.dataset.armed = 1; rt.textContent = `${s.oldest_weeks[0]} 전환 확인`; return; }
      const r = await api.post("/api/storage/retire", { n: 1 }).catch((e) => ({ ok: false, message: e.message }));
      notify(r.ok ? `전환함 · ${(r.weeks || []).join(", ")}` : r.message, !r.ok); route();
    };
  },

  async config() {
    setSource("");
    const [c, ov] = await Promise.all([api.get("/api/config"), api.get("/api/overview").catch(() => ({}))]);
    const f = c.form || {}, real = ov.source === "result";
    const fld = (k, label, type, hint, attrs = "") => `<label class="fld"><span>${label}${hint ? `<small>${hint}</small>` : ""}</span><input data-k="${k}" type="${type}" value="${f[k] ?? ""}" ${attrs}></label>`;
    view(`<div class="grid"><div class="card s7 cfgform"><h3>자주 바꾸는 설정<span class="sp"></span><span class="dim mono" style="font-weight:500">${esc(c.path)}</span></h3>
        <div class="fgrid">
          ${fld("data.date_from", "분석 시작일", "date", "")}${fld("data.date_to", "분석 종료일", "date", "비우면 끝까지")}
          ${fld("work.max_workers", "최대 워커", "number", "CPU 수 이하", 'min="1" max="64"')}${fld("work.memory_budget_gb", "메모리 한도 (GB)", "number", "", 'min="1" step="0.5"')}
          ${fld("work.supervisor.db_max_concurrent", "DB 동시 조회 상한", "number", "0 = 제한 없음", 'min="0"')}
        </div>
        <div class="tgth"><b>${term("가비지 판정 기준", "가비지 후보")}</b><a class="lnk" href="#cases/screened">걸러진 항목 보기 ›</a></div>
        <div class="fgrid">
          ${fld("analysis.screen.min_effect", "최소 효과", "number", "이보다 작은 효과는 제외", 'min="0" max="1" step="0.01"')}
          ${fld("analysis.screen.tail_share_max", "꼬리 기여율 상한", "number", "넘으면 극단값 주도", 'min="0" max="1" step="0.05"')}
          ${fld("analysis.screen.valley_min", "중간값 비율 하한", "number", "극단값 대비 중간값", 'min="0" step="0.05"')}
          ${fld("analysis.screen.retention_min", "평활 유지율 하한", "number", "맵 좌표가 있을 때", 'min="0" max="1" step="0.05"')}
          ${fld("analysis.screen.mode_mass_max", "한 값 쏠림 상한", "number", "넘으면 이산형", 'min="0.5" max="1" step="0.01"')}
          <label class="fld chk"><span>기존 tray 다시 처리<small>정밀 통계 · 맵 지표 채우기</small></span><input data-k="analysis.screen.backfill" type="checkbox" ${f["analysis.screen.backfill"] ? "checked" : ""}></label>
        </div>
        <div class="dim note" style="margin-top:6px">판정 기준은 저장 후 ‘다시 집계’ 때 반영됩니다. ‘기존 tray 다시 처리’를 켜고 ‘재개’하면 정밀 통계가 없는 tray를 전부 다시 조회합니다. 맵 연속성 판정에는 조회 결과에 position_x · position_y 컬럼이 있어야 합니다.</div>
        <div class="tgth"><b>기준 제안 목표</b><a class="lnk" href="#sweetspot">스윗스팟에서 바꾸기 ›</a></div>
        <div class="tgro">${(f.targets || []).length ? f.targets.map((t) => `<span class="pchip">${esc(t.group_grade)} ≤ ${t.type === "ratio" ? fmt(t.value * 100, 3) + " [%]" : fmt(t.value, 2) + " [ea]"}</span>`).join("")
          : `<span class="dim">없음 · 목표가 없으면 자동 기준 제안이 만들어지지 않습니다</span>`}</div>
        <div class="bar" style="margin:16px 0 0"><button class="btn pri" id="fsave">설정 저장</button>
          <button class="btn" id="probe" title="저장된 설정으로 평가항목 목록과 해당 기간의 tray 목록을 지금 조회해 봅니다 (데이터 소스 접속)">데이터 소스 확인</button></div>
        <div id="fmsg" class="savemsg"></div>
        <div class="dim note">저장은 형식만 확인하고 바로 끝납니다(데이터 조회 없음). 실제 조회는 실행 화면의 ‘시작’ · ‘재개’ 때 합니다. 폼으로 저장하면 YAML이 다시 쓰여 주석은 남지 않고, 이전 파일은 .bak 으로 보관됩니다.</div></div>
      <div class="card s5"><h3>${real ? "" : `<span class="sp"></span>`}${real ? "" : `<button class="btn" id="fx" title="실제 결과가 나오기 전 화면 확인용 샘플 결과를 현재 설정으로 다시 만듭니다">샘플 결과 다시 만들기</button>`}</h3>
        <div class="dim" style="font-size:12.5px;line-height:1.6">${real ? "실제 결과가 있어 샘플 결과는 쓰이지 않습니다." : "집계가 끝나기 전까지 화면은 샘플 결과로 표시됩니다."}</div><span id="msg"></span></div></div>
      <details class="card adv"><summary><b>고급 · YAML 직접 편집</b><span class="dim">모든 설정</span></summary>
        <textarea class="cfg" id="cfg" spellcheck="false">${esc(c.text)}</textarea>
        <div class="bar" style="margin:14px 0 0"><button class="btn pri" id="save">설정 저장</button></div><div id="ymsg" class="savemsg"></div></details>`);
    const NAMES = { "data.date_from": "분석 시작일", "data.date_to": "분석 종료일", "work.max_workers": "최대 워커",
      "work.memory_budget_gb": "메모리 한도", "work.supervisor.db_max_concurrent": "DB 동시 조회 상한",
      "analysis.screen.min_effect": "최소 효과", "analysis.screen.tail_share_max": "꼬리 기여율 상한", "analysis.screen.valley_min": "중간값 비율 하한",
      "analysis.screen.retention_min": "평활 유지율 하한", "analysis.screen.mode_mass_max": "한 값 쏠림 상한", "analysis.screen.backfill": "기존 tray 다시 처리" };
    const res = (el, r) => {
      if (!r.ok) { $(el).innerHTML = `<span class="bad-t">✕ 저장하지 않았습니다 · ${esc(r.message)}</span>`; return; }
      const t = new Date(r.saved_at * 1000).toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      const ch = r.changed || [], names = ch.map((k) => NAMES[k] || k);
      $(el).innerHTML = `<div class="ok-t"><b>✓ 설정을 저장했습니다</b> · ${t}</div>
        <div class="dim">${ch.length ? `바뀐 항목: ${names.slice(0, 6).map(esc).join(", ")}${ch.length > 6 ? ` 외 ${ch.length - 6}개` : ""}` : "바뀐 항목 없음"} ·
        ${r.running ? "실행 중인 작업에는 다음 ‘시작’ 또는 ‘재개’ 때 적용됩니다" : "실행 화면에서 ‘시작’ 또는 ‘재개’를 누르면 이 설정으로 조회합니다"}</div>`;
      notify("설정을 저장했습니다", false);
    };
    const saving = (b, on) => { b.disabled = on; b.textContent = on ? "저장 중…" : "설정 저장"; };
    $("#fsave").onclick = async () => {
      const values = {}, b = $("#fsave");
      $$(".cfgform [data-k]").forEach((i) => { values[i.dataset.k] = i.type === "checkbox" ? i.checked : i.value === "" ? null : i.type === "number" ? +i.value : i.value; });
      saving(b, true);
      res("#fmsg", await api.post("/api/config_form", { values }).catch((e) => ({ ok: false, message: e.message })));
      saving(b, false);
    };
    $("#save").onclick = async () => { const b = $("#save"); saving(b, true);
      res("#ymsg", await api.post("/api/config", { text: $("#cfg").value }).catch((e) => ({ ok: false, message: e.message }))); saving(b, false); };
    $("#probe").onclick = async () => {
      const b = $("#probe"); b.disabled = true; b.textContent = "조회 중…";
      $("#fmsg").innerHTML = `<span class="dim">저장된 설정으로 데이터 소스를 조회하는 중입니다…</span>`;
      const r = await api.post("/api/config_probe").catch((e) => ({ ok: false, message: e.message }));
      $("#fmsg").innerHTML = r.ok ? `<div class="ok-t"><b>✓ 데이터 소스 확인</b> · 평가항목 ${r.checks.toLocaleString()}개 · 해당 기간 tray ${r.units.toLocaleString()}개</div><div class="dim">${r.seconds}초 걸림 · 저장된 설정 기준</div>`
        : `<span class="bad-t">✕ 데이터 소스 확인 실패 · ${esc(r.message)}</span>`;
      b.disabled = false; b.textContent = "데이터 소스 확인";
    };
    const fx = $("#fx"); if (fx) fx.onclick = async () => { try { await api.post("/api/fixtures"); $("#msg").innerHTML = `<span class="ok-t">다시 만들었습니다</span>`; } catch (e) { notify(e.message); } };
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
  view(`<div class="empty loading"><span class="spin"></span>불러오는 중…</div>`);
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
