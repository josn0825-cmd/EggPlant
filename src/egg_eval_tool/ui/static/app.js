/* egg_eval_tool console. Views depend only on section-6 result tables (fixture or real). */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const GETC = new Map();
/* what a pair's card is drawn from only changes with the results: kept apart from the short-lived
   answers, longer, and not thrown away when a decision is saved */
const isDetailPath = (p) => p.startsWith("/api/monitor_detail") || p.startsWith("/api/detail?");
const DETC = new Map();
const api = {
  async get(p) {
    // result tables and the overview only change when results are rebuilt: reuse them between screens
    const det = isDetailPath(p);
    const cacheable = det || p.startsWith("/api/table/") || p === "/api/overview" || p === "/api/signals" || p === "/api/monitor" || p.startsWith("/api/item_grades");
    const gen = (STATUS && STATUS.results && STATUS.results.generated) || 0;
    const C = det ? DETC : GETC, hit = cacheable && C.get(p);
    if (hit && hit.gen === gen && Date.now() - hit.t < (det ? 1800000 : 60000)) { if (det) { C.delete(p); C.set(p, hit); } return hit.v; }
    const v = (async () => { const r = await fetch(p); const j = await r.json(); if (!r.ok || j.error) throw new Error(j.error || r.statusText); return j; })();
    if (cacheable) { C.set(p, { v, gen, t: Date.now() }); v.catch(() => C.delete(p)); if (C.size > (det ? 48 : 60)) C.delete(C.keys().next().value); }
    return v;
  },
  has(p) { const h = (isDetailPath(p) ? DETC : GETC).get(p); return !!h && h.gen === ((STATUS && STATUS.results && STATUS.results.generated) || 0); },
  async post(p, b) { GETC.clear();
    reqBusy(1);
    try {
      const r = await fetch(p, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b || {}) });
      const j = await r.json(); if (!r.ok || j.error) throw new Error(j.error || r.statusText); return j;
    } finally { reqBusy(-1); }
  },
};
/* Cards likely to be opened next, asked for ahead when the browser is idle. The server only hands
   over what it has ready (and prepares the rest in the background), so asking ahead never makes the
   card being waited for slower. A card not ready yet is asked for once more a little later. */
function prefetch(paths, again = true) {
  const gen = (STATUS && STATUS.results && STATUS.results.generated) || 0;
  const run = async () => {
    const late = [];
    for (const p of paths) {
      if (api.has(p)) continue;
      try {
        const r = await fetch(p + (p.includes("?") ? "&" : "?") + "pre=1");
        if (r.status === 200) { const j = await r.json(); if (!j.error) { DETC.set(p, { v: Promise.resolve(j), gen, t: Date.now() }); if (DETC.size > 48) DETC.delete(DETC.keys().next().value); } }
        else if (r.status === 204) late.push(p);
      } catch (e) { /* fetched when it is opened */ }
    }
    if (late.length && again) setTimeout(() => prefetch(late, false), 1500);
  };
  if (window.requestIdleCallback) requestIdleCallback(run, { timeout: 800 }); else setTimeout(run, 120);
}
const TITLES = { overview: "요약", run: "실행", signals: "신호 탐색", gradecard: "등급 카드", monitor: "모니터링 정의", decided: "확정 목록", evidence: "근거 패키지", storage: "저장소", config: "설정", manual: "매뉴얼" };
/* screens that were merged into the signal explorer: old links keep working */
const MOVED = { proposals: () => "#monitor", sweetspot: () => "#monitor", ranking: () => "#signals", grade: (p) => "#signals/grade" + (p ? "/" + encodeURIComponent(p) : ""), firstfail: (p) => "#signals/fail" + (p ? "/" + encodeURIComponent(p) : ""),
  cases: (p) => "#signals" + (p && p !== "opposite" ? "?c=" + p : "") };
const STATE = { cut: "끊김 · 이어서 실행 필요", running: "실행 중", paused: "일시정지", stopping: "정지 중", stopped: "정지됨", completed: "완료", partial: "부분 완료", failed: "실패", idle: "대기" };
const CASE = { case1: ["판정 아이템", "c1"], case2: ["타 아이템", "c2"], case3: ["신규 아이템", "c3"], case1_weak: ["재검토", "cw"], screened: ["가비지 후보", "cg"] };
/* why a pair was set aside by the signal screening */
const SCREEN = {
  discrete: ["이산형", "값이 사실상 0/1처럼 한 값에 몰려 있습니다"],
  tail: ["급격한 이상치", "효과가 분포와 끊긴 극단값에서만 나옵니다 (몸통과 극단 사이에 중간값이 거의 없음)"],
  step: ["계단형", "극단값이 맵에서 뭉쳐 있고 경계 주변에 중간값(전이 띠)이 없습니다"],
  scatter: ["맵 비연속 (이전 규칙)", "이전 규칙으로 걸러진 아이템입니다 · ‘다시 집계’하면 걸러지지 않고 위치 유형(산발형)으로 표시됩니다"],
  small: ["효과 작음", "효과 크기가 최소 효과 기준을 넘지 못합니다"],
};
const screenTag = (x) => x && SCREEN[x] ? `<span class="tag sg term"${tip(SCREEN[x][1])}>${SCREEN[x][0]}</span>` : "";
let STATUS = null, TIMER = null, SRC = "", BACKFILL_SEEN = null;


function gtip(k) { const t = GLOSS[k]; return t ? ` data-tip="<b>${esc(k)}</b><br>${esc(t)}"` : ""; }
function caseTag(c) { const v = CASE[c]; return v ? `<span class="tag term ${v[1]}"${gtip(v[0])}>${v[0]}</span>` : ""; }
function dirTag(theta) { return theta < 0 ? `<span class="tag term cw"${gtip("낮음 ▼")}>낮음 ▼</span>` : `<span class="tag term c3"${gtip("높음 ▲")}>높음 ▲</span>`; }
function notify(msg, err = true) {
  let t = $("#toast");
  if (!t) { t = document.createElement("div"); t.id = "toast"; document.body.appendChild(t); }
  t.className = err ? "err" : ""; t.innerHTML = `${eggIcon(err ? "cracked" : "chick", 22)}<span></span>`; t.lastElementChild.textContent = msg; t.style.display = "flex";
  clearTimeout(t._h); t._h = setTimeout(() => { t.style.display = "none"; }, 4500);
}
/* results made under earlier settings: shared wording for the run page and the result pages */
const IC_CLOCK = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/></svg>`;
function staleInfo() {
  const B = STATUS && STATUS.basis;
  return B && B.stale ? B : null;
}
function staleDiffTable(B) {
  return `<div class="stdet"><span class="h">아이템</span><span class="h">이 결과</span><span class="h">현재</span>
    ${B.diff.map((d) => `<span>${esc(d.label)}</span><span>${esc(d.old)}</span><span class="chg">${esc(d.new)}</span>`).join("")}</div>`;
}
const staleAction = (B) => B.needs_run ? "실행 시트에서 다시 실행하면 tray 목록을 다시 확인하고, 이미 처리한 tray는 다시 쓴 뒤 자동으로 다시 집계합니다"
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
/* The loading screen of a sheet: an egg that rocks and cracks while the sheet's data is fetched.
   It fades in after a moment, so a sheet that is ready at once never flashes it. */
const EGG_PATH = "M0 -1.3C.75 -1.3 1 -.2 1 .35 1 .95 .55 1.3 0 1.3-.55 1.3-1 .95-1 .35-1-.2-.75-1.3 0-1.3Z";
const LOADING = { overview: "요약을 준비하고 있어요", run: "실행 상태를 확인하고 있어요", signals: "신호 목록을 불러오고 있어요", gradecard: "등급 카드를 준비하고 있어요",
  monitor: "후보와 표본을 준비하고 있어요", decided: "확정 목록을 불러오고 있어요", evidence: "근거 패키지를 불러오고 있어요", storage: "저장소 크기를 재고 있어요", config: "설정을 읽고 있어요", manual: "매뉴얼을 펼치고 있어요" };
function eggLoader(sub, now) {
  return `<div class="eggload${now ? " now" : ""}"><div class="elart"><svg viewBox="-1.5 -1.7 3 3.4" width="92" height="104" aria-hidden="true"><ellipse class="elsh" cx="0" cy="1.42" rx=".85" ry=".13"/>
    <g class="elegg"><path d="${EGG_PATH}" fill="#fff6df" stroke="#33302e" stroke-opacity=".35" stroke-width=".06"/><path class="elcr" d="M-.98 .1l.3-.22 .26 .3 .3-.34 .28 .3 .3-.26 .5 .22" fill="none" stroke="#33302e" stroke-opacity=".55" stroke-width=".07" stroke-linecap="round" stroke-linejoin="round" pathLength="1"/>
    <ellipse cx="-.38" cy="-.62" rx=".16" ry=".3" fill="#fff" opacity=".8" transform="rotate(-22 -.38 -.62)"/></g></svg></div>
    <b class="elt">달걀을 품는 중이에요</b><span class="els">${esc(sub || "화면을 준비하고 있어요")}</span><span class="elh">처음 열 때나 설정을 바꾼 직후에는 조금 더 걸릴 수 있어요</span></div>`;
}
/* a thin moving line at the top while the server is working on something this page sent (a command, a save) */
let REQ_N = 0;
function reqBusy(d) { REQ_N = Math.max(0, REQ_N + d); const b = $("#reqbar"); if (b) b.classList.toggle("on", REQ_N > 0); }
/* a button that was pressed: shows it at once, cannot be pressed twice, comes back when the work is done */
async function pressed(btn, label, work) {
  if (!btn || btn.classList.contains("busy")) return undefined;
  const html = btn.innerHTML, was = btn.disabled;
  btn.classList.add("busy"); btn.disabled = true; btn.innerHTML = `<span class="spin"></span>${esc(label)}`;
  try { return await work(); }
  finally { if (btn.isConnected) { btn.classList.remove("busy"); btn.disabled = was; btn.innerHTML = html; } }
}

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
    { h: "등급", html: (x) => `<span class="nm">${x.grade_code === "good_loss" ? "good 손실" : esc(x.grade_code)}</span>` },
    { h: "지표", html: (x) => `<span class="dim">${x.metric === "ratio" ? "비율" : "egg당 개수"}</span>` },
    { h: "현행", n: 1, html: (x) => fmt(x.cur_value, 4) }, { h: "변경 후", n: 1, html: (x) => fmt(x.new_value, 4) },
    { h: "증감", n: 1, html: (x) => `<span class="${x.delta > 0 ? "bad-t" : "ok-t"}">${x.delta > 0 ? "▲" : "▼"} ${fmt(Math.abs(x.delta), 4)}</span>` },
    { h: "목표", n: 1, html: (x) => x.target_value == null ? `<span class="dim">–</span>` : fmt(x.target_value, 4) },
    { h: "상태", html: (x) => x.status === "met" ? `<span class="tag c3">달성</span>` : x.status === "exceeded" ? `<span class="tag cw">초과</span>` : "" },
    { h: "", html: (x) => x.side_effect ? `<span class="tag cw">⚠ 부작용</span>` : "" }], rows, { rowClass: (x) => x.side_effect ? "warn" : "" });
}

/* ------------------------------------------------------------ header */
/* the source credit at the foot of the sidebar (ui.credit in the job file): a reference line, quieter than the app's own name,
   set in the app's own type. One line; when the names are long the type steps down until it fits. */
let CREDIT_KEY = null;
function paintCredit(c) {
  const el = $("#credit"); if (!el) return;
  const key = JSON.stringify(c || null); if (key === CREDIT_KEY) return; CREDIT_KEY = key;
  if (!c || !c.name) { el.className = "credit hide"; el.innerHTML = ""; el.removeAttribute("data-tip"); return; }
  el.className = "credit";
  el.setAttribute("data-tip", `<b>${esc(c.label)} ${esc(c.name)}</b><br>DB 조회에 ${esc(c.name)} 패키지를 사용합니다${c.by ? `<br>by ${esc(c.by)}` : ""}`);
  el.setAttribute("data-tip-up", "");
  el.innerHTML = `<span class="sck">${esc(c.label)}</span><span class="scw">${esc(c.name)}</span><span class="scm" aria-hidden="true">${esc(c.name.slice(0, 1).toUpperCase())}</span>${c.by ? `<span class="scn">${esc(c.by)}</span>` : ""}`;
  const fit = () => {
    let z = 1; el.classList.remove("clip"); el.style.setProperty("--cz", z);
    while (el.scrollWidth > el.clientWidth + 0.5 && z > 0.72) { z -= 0.04; el.style.setProperty("--cz", z.toFixed(2)); }
    el.classList.toggle("clip", el.scrollWidth > el.clientWidth + 0.5);          // still too long: the names end in an ellipsis (the tip has them in full)
  };
  fit(); if (document.fonts && document.fonts.ready) document.fonts.ready.then(fit);
}

async function refreshHeader(have) {
  try {
    STATUS = have && have.status ? have : await api.get("/api/status");
    const br = STATUS.backfill_reset;
    if (br && br.at !== BACKFILL_SEEN) { BACKFILL_SEEN = br.at;
      notify(`기존 tray ${(br.trays || 0).toLocaleString()}개 다시 처리를 마쳐서 설정의 ‘${br.switches.map((k) => k === "grid" ? "기존 tray에 그리드 통계 채우기" : "기존 tray 다시 처리").join("’ · ‘")}’를 껐습니다`, false); }
    const st = STATUS.status || {};
    const moving = !!st.updated && Date.now() / 1000 - st.updated < 30;
    const s = STATUS.worker_alive ? (st.state || "running") : ["running", "paused", "stopping"].includes(st.state) && !moving ? "cut" : (st.state || "idle");
    const p = $("#state");
    p.className = "pill " + s + (["completed", "idle"].includes(s) && !STATUS.worker_alive ? " hide" : "");
    p.lastElementChild.textContent = (STATE[s] || s) + (st.units_total ? ` · ${st.units_done}/${st.units_total}` : "");
    // progress stays in sight on every screen: header pill, sidebar nest, tab title
    const frac = st.units_total ? (st.units_done || 0) / st.units_total : 0, live = ["running", "stopping", "paused"].includes(s) && st.units_total;
    const gcol = s === "paused" || s === "stopping" ? "var(--s4)" : s === "failed" ? "var(--lo)" : "var(--hi)";
    p.firstElementChild.outerHTML = `<i class="g">${eggGauge(frac, 18, gcol)}</i>`;
    const P = st.progress, left = P && P.finish_at ? Math.max(P.finish_at - Date.now() / 1000, 0) : P ? P.eta_seconds : null;
    $("#nest").className = "nest" + (live ? "" : " hide");
    if (live) $("#nest").innerHTML = `${eggGauge(frac, 34, gcol)}<div class="nt"><b>${fmt(frac * 100, 0)}%</b><small>${STATE[s] || s}${s === "running" && left != null ? ` · ${hm(left)} 남음` : ""}</small></div>`;
    document.title = (live ? `${fmt(frac * 100, 0)}% · ` : "") + "Egg Plant";
    $("#foot").textContent = `job ${STATUS.job_id}`;
    paintCredit(STATUS.credit);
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
    return gs.length ? gs.map((g) => `<span class="gpill term"${tip(`판정 아이템 · 불합격하면 <b>${esc(g)}</b> 등급`)}>${gdot(g)}${esc(g)}</span>`).join("") : "";
  };
}
/* run view: current criteria tables per evaluation environment.
   The card shows only the state and two inputs; pasting happens in a spreadsheet-like popup. */
const CRIT = { grid: [[], []], msg: null };
const IC_XL = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13l3 3 3-3M12 9v7"/></svg>`;
const IC_PASTE = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="8" y="3" width="8" height="4" rx="1"/><path d="M8 5H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2"/></svg>`;
async function criteriaCard(el) {
  let st;
  try { st = await api.get("/api/criteria"); } catch (e) { el.innerHTML = `<h3>스크린 디스크립션</h3><div class="bad-t">${esc(e.message)}</div>`; return; }
  const when = (t) => t ? new Date(t * 1000).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
  const m = st.merged || {}, E = st.envs || [];
  const chip = (e, i) => `<span class="cchip${e.error ? " bad" : ""}"><span class="badge">E${i + 1}</span>${esc(e.name)} <b>${e.error ? "오류" : e.rows}</b>${e.error ? "" : "행"}</span>`;
  const state = E.length
    ? `${E.map(chip).join(`<span class="carr term"${gtip("환경 덮어쓰기")}>→</span>`)}<span class="dim cwhen">${E[0].source === "excel" ? "엑셀" : "붙여넣기"} · ${when(E[0].saved_at)}</span>`
    : `<span class="dim">미입력 · 카탈로그 기준 사용${m.checks ? ` (아이템 ${m.checks}개)` : ""}</span>`;
  const msg = CRIT.msg;
  el.innerHTML = `<div class="critrow"><h3>${term("스크린 디스크립션")}</h3><div class="cstate">${state}${m.ok === false ? ` <span class="bad-t">${esc(m.error || "")}</span>` : ""}</div><span class="sp"></span>
      <label class="btn" for="xlin">${IC_XL}엑셀 불러오기</label><input type="file" id="xlin" accept=".xlsx,.xlsm,.xls" hidden>
      <button class="btn" id="pastebtn">${IC_PASTE}붙여넣기</button>
      ${E.length ? `<button class="btn ghost sm" id="critclear" title="스크린 디스크립션을 지우고 카탈로그 기준으로 돌아갑니다">비우기</button>` : ""}</div>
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
    const r = await pressed(cl, "비우는 중…", () => api.post("/api/criteria/clear").catch((e) => ({ ok: false, message: e.message })));
    if (!r) return;
    CRIT.msg = null; notify(r.ok ? "스크린 디스크립션을 비웠습니다" : r.message, !r.ok); criteriaCard(el);
  };
}

/* analysis period on the run sheet: which trays a run takes, shown before the start and changed in place.
   Two limits work together: a date range, and a window counted back from the newest tray (0 = no window). */
const IC_CAL = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><rect x="4" y="5" width="16" height="15" rx="2"/><path d="M4 10h16M9 3v4M15 3v4"/></svg>`;
const PERIOD_PRESETS = [[30, "1개월"], [90, "3개월"], [180, "6개월"], [365, "1년"], [0, "전체"]];
const PERIOD_TIP = "어느 tray를 분석할지 정합니다. 날짜 범위와, 가장 최근 tray에서 거꾸로 센 최근 기간을 함께 쓸 수 있습니다. 둘 다 정하면 둘 다에 드는 tray만 처리합니다";
function periodParts(a, b, w) {
  const range = a || b ? `${a || "처음"} ~ ${b || "끝"}` : "", win = w > 0 ? `가장 최근 tray 기준 최근 ${w.toLocaleString()}일` : "";
  return { range, win, plain: !a && !b && w === 365 };
}
async function periodCard(el) {
  let c;
  try { c = await api.get("/api/config"); } catch (e) { el.innerHTML = `<h3>분석 기간</h3><div class="bad-t">${esc(e.message)}</div>`; return; }
  const f = c.form || {}, a = f["data.date_from"] || "", b = f["data.date_to"] || "", w = f["work.window_days"] == null ? 365 : +f["work.window_days"] || 0;
  const P = periodParts(String(a).slice(0, 10), String(b).slice(0, 10), w);
  const state = P.range && P.win ? `<b class="mono">${esc(P.range)}</b><span class="dim">그중</span><b>${P.win}</b>`
    : P.range ? `<b class="mono">${esc(P.range)}</b>` : P.win ? `<b>${P.win}</b>${P.plain ? `<span class="ptag">기본값</span>` : ""}` : `<b>전체 기간</b>`;
  el.innerHTML = `<div class="critrow"><h3><span class="term"${tip(`<b>분석 기간</b><br>${PERIOD_TIP}`)}>분석 기간</span></h3><div class="cstate">${state}</div><span class="sp"></span>
      <button class="btn" id="periodbtn">${IC_CAL}기간 설정</button></div>`;
  $("#periodbtn", el).onclick = () => periodModal(el, { a: String(a).slice(0, 10), b: String(b).slice(0, 10), w });
}
function periodModal(card, cur) {
  const bg = document.createElement("div"); bg.className = "cmodal-bg";
  const s = (STATUS && STATUS.status) || {}, running = !!(STATUS && STATUS.worker_alive);
  const note = running ? "실행 중인 작업에는 다음 실행 때 적용됩니다" : s.units_done ? "이미 처리한 tray가 있습니다 · 저장한 뒤 다시 실행해야 결과에 반영됩니다" : "저장한 뒤 ‘시작’을 누르면 이 기간으로 분석합니다";
  bg.innerHTML = `<div class="pmodal" role="dialog" aria-label="분석 기간 설정">
    <div class="cmh"><b>분석 기간 설정</b><span class="sp"></span><button class="btn ghost sm" id="pmx" aria-label="닫기">✕</button></div>
    <div class="pmb">
      <section><h4>최근 기간</h4><p>가장 최근 tray에서 거꾸로 센 기간입니다(오늘 기준이 아님). 새 tray가 들어오면 함께 움직입니다.</p>
        <div class="pmrow"><span class="seg" id="pmpre">${PERIOD_PRESETS.map(([d, l]) => `<button data-d="${d}">${l}</button>`).join("")}</span>
          <label class="pmday"><input type="number" id="pmw" min="0" step="1" inputmode="numeric"><span>일</span></label></div></section>
      <section><h4>날짜 범위<small>선택</small></h4><p>비우면 처음부터 · 끝까지입니다. 최근 기간과 함께 쓰면 둘 다에 드는 tray만 처리합니다.</p>
        <div class="pmrow"><label class="fld"><span>시작일</span><input type="date" id="pma"></label><label class="fld"><span>종료일</span><input type="date" id="pmb"></label>
          <button class="btn ghost sm" id="pmclr">날짜 비우기</button></div></section>
      <div class="pmsum" id="pmsum"></div>
    </div>
    <div class="cmf"><span class="dim pmnote">${note}</span><span class="sp"></span><button class="btn" id="pmcancel">취소</button><button class="btn pri" id="pmsave">저장</button></div></div>`;
  document.body.appendChild(bg);
  const W = $("#pmw", bg), A = $("#pma", bg), B = $("#pmb", bg);
  W.value = cur.w; A.value = cur.a; B.value = cur.b;
  const read = () => ({ a: A.value, b: B.value, w: W.value === "" ? null : +W.value });
  const paint = () => {
    const v = read(), bad = v.w == null || v.w < 0 || !Number.isInteger(v.w) ? "최근 기간은 0 이상의 정수로 적어 주세요 (0 = 전체)" : v.a && v.b && v.a > v.b ? "시작일이 종료일보다 늦습니다" : "";
    $$("#pmpre button", bg).forEach((x) => x.classList.toggle("on", +x.dataset.d === v.w));
    const P = periodParts(v.a, v.b, v.w || 0);
    $("#pmsum", bg).innerHTML = bad ? `<span class="bad-t">${bad}</span>`
      : `<span class="dim">분석 대상</span><b>${P.range ? `<span class="mono">${esc(P.range)}</span>${P.win ? " 가운데 " : ""}` : ""}${P.win || (P.range ? "" : "전체 기간")}</b>`;
    $("#pmsave", bg).disabled = !!bad;
  };
  const close = () => { bg.remove(); document.removeEventListener("keydown", onKey, true); };
  const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
  document.addEventListener("keydown", onKey, true);
  bg.onclick = (e) => { if (e.target === bg) close(); };
  $("#pmx", bg).onclick = $("#pmcancel", bg).onclick = close;
  $$("#pmpre button", bg).forEach((x) => x.onclick = () => { W.value = x.dataset.d; paint(); });
  [W, A, B].forEach((i) => i.oninput = paint);
  $("#pmclr", bg).onclick = () => { A.value = ""; B.value = ""; paint(); };
  $("#pmsave", bg).onclick = async () => {
    const v = read(), btn = $("#pmsave", bg);
    const r = await pressed(btn, "저장 중…", () => api.post("/api/config_form", { values: { "data.date_from": v.a || null, "data.date_to": v.b || null, "work.window_days": v.w } }).catch((e) => ({ ok: false, message: e.message })));
    if (!r) return;
    if (!r.ok) { $("#pmsum", bg).innerHTML = `<span class="bad-t">✕ 저장하지 않았습니다 · ${esc(r.message || "")}</span>`; return; }
    close(); notify(`분석 기간을 저장했습니다${r.running ? " · 다음 실행부터 적용됩니다" : ""}`, false);
    if (card.isConnected) periodCard(card);
  };
  paint();
}

/* paste popup: one sheet per environment, spreadsheet grid, Ctrl+V anywhere */
function critModal(card) {
  const MAXR = 1000, COLS = (g) => Math.max(5, ...g.map((r) => r.length));
  let tab = 0, P = null, timer = null;
  const text = (g) => g.map((r) => r.map((c) => c ?? "").join("\t")).join("\n");
  const bg = document.createElement("div"); bg.className = "cmodal-bg";
  bg.innerHTML = `<div class="cmodal" role="dialog" aria-label="스크린 디스크립션 붙여넣기">
    <div class="cmh"><b>스크린 디스크립션 붙여넣기</b><div class="seg" id="ctabs"></div><span class="sp"></span><button class="btn ghost sm" id="cmx" aria-label="닫기">✕</button></div>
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
    box.innerHTML = !CRIT.grid[tab].length ? `<span class="dim">${tab ? "비워 두면 환경2는 쓰지 않습니다" : "환경1 스크린 디스크립션을 붙여넣으세요"}</span>`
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
    const r = await pressed($("#csave", bg), "저장 중…", () => api.post("/api/criteria/save", { envs: [0, 1].map((i) => ({ name: `환경${i + 1}`, text: text(CRIT.grid[i]) })) }).catch((e) => ({ ok: false, message: e.message })));
    if (!r) return;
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
/* ---- the run's controls: what state the run is in, what each button will do, and why one cannot be pressed ----
   A command does not take effect at once (the work program has to start; a pause or stop waits for the trays
   in hand). The controls say so the moment a button is pressed and keep saying it until the run has followed. */
let RUNCMD = null, RUNFAST = null, RUNPREV = null;
const RUNBUSY = {};
function runMode(st) {
  const s = st.status || {}, ctl = st.control || "run", state = s.state || "idle";
  // a run started elsewhere (another window, the command line) is not this server's process, but its status keeps moving
  const elsewhere = !st.worker_alive && ["running", "paused", "stopping"].includes(state) && !!s.updated && Date.now() / 1000 - s.updated < 30;
  const alive = !!st.worker_alive || elsewhere;
  const busy = s.governor ? (s.governor.busy || 0) : (s.current || []).length;
  if (!alive) {
    const cut = ["running", "paused", "stopping"].includes(state);            // the status says so, but no work program is there
    const kind = state === "completed" ? "done" : state === "idle" || !(s.units_total || s.units_done) ? "idle" : "resumable";
    return { mode: "off", kind, cut, state, busy: 0 };
  }
  if (ctl === "stop") return { mode: "stopping", busy, state };
  if (ctl === "pause") return { mode: busy > 0 ? "pausing" : "paused", busy, state };
  // the work program is up but has not written its own status yet (the status on file is the previous run's)
  if (state !== "running" || (st.worker_pid && s.pid && s.pid !== st.worker_pid)) return { mode: "starting", busy, state };
  return { mode: "running", busy, state };
}
function runControls(st) {
  const s = st.status || {}, M = runMode(st), P = RUNCMD;
  // a command counts as followed once the server reports the control it set (or the run is gone)
  if (P && P.sent) {
    const ctl = st.control || "run", alive = !!st.worker_alive;
    const followed = P.cmd === "pause" ? ctl === "pause" || !alive : P.cmd === "stop" ? ctl === "stop" || !alive : alive && ctl === "run";
    if (followed || P.failed || Date.now() - P.t > 20000) RUNCMD = null;
  }
  const pend = RUNCMD, slow = pend && Date.now() - pend.t > 8000;
  if (!pend && RUNPREV && RUNPREV !== M.mode) {                                 // the run has followed: say so once
    const said = { "starting>running": "실행을 시작했어요", "pausing>paused": "일시정지했어요", "stopping>off": "중지했어요 · 처리한 tray는 보존됩니다", "paused>running": "다시 진행합니다", "pausing>running": "다시 진행합니다" }[RUNPREV + ">" + M.mode];
    if (said) notify(said, false);
  }
  RUNPREV = M.mode;
  const IC = { play: `<svg viewBox="0 0 24 24" fill="currentColor"><path d="M7 5l12 7-12 7z"/></svg>`, pause: `<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>`,
    stop: `<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>` };
  const spin = `<span class="spin"></span>`;
  const mainLabel = M.mode === "off" ? { idle: "시작", resumable: "이어서 실행", done: "다시 실행" }[M.kind] : ["pausing", "paused"].includes(M.mode) ? "재개" : M.mode === "starting" ? "시작하는 중…" : M.mode === "stopping" ? "이어서 실행" : "실행 중";
  const B = {
    main: { cmd: M.mode === "off" ? "start" : "resume", label: mainLabel, icon: M.mode === "starting" ? spin : M.mode === "running" ? `<i class="rclive"></i>` : IC.play,
      on: M.mode === "off" || M.mode === "pausing" || M.mode === "paused", pri: true, wait: M.mode === "starting",
      why: { starting: "시작하는 중이에요. 잠시만 기다려 주세요", running: "이미 실행 중이에요", stopping: "중지가 끝나면 다시 시작할 수 있어요" }[M.mode],
      does: { idle: "tray 목록을 확인한 뒤 분석을 시작합니다", resumable: "남은 tray부터 이어서 처리합니다 · 끝난 tray는 건너뜁니다", done: "새로 들어온 tray가 있으면 그것만 추가로 처리합니다" }[M.kind] || "멈춘 곳부터 이어서 진행합니다" },
    pause: { cmd: "pause", label: M.mode === "pausing" ? "일시정지하는 중…" : M.mode === "paused" ? "일시정지됨" : "일시정지", icon: M.mode === "pausing" ? spin : IC.pause, on: M.mode === "running", wait: M.mode === "pausing",
      why: { off: "실행 중일 때만 일시정지할 수 있어요", starting: "준비가 끝나면 누를 수 있어요", pausing: "이미 일시정지하는 중이에요", paused: "이미 일시정지되어 있어요 · 계속하려면 ‘재개’", stopping: "중지하는 중이에요" }[M.mode],
      does: "처리 중인 tray는 마치고 멈춥니다 · ‘재개’로 이어서 진행" },
    stop: { cmd: "stop", label: M.mode === "stopping" ? "중지하는 중…" : "중지", icon: M.mode === "stopping" ? spin : IC.stop, on: ["starting", "running", "pausing", "paused"].includes(M.mode), wait: M.mode === "stopping",
      why: { off: "실행 중이 아니에요", stopping: "이미 중지하는 중이에요" }[M.mode],
      does: "처리 중인 tray를 마치고 끝냅니다 · 처리한 tray는 보존되고 나중에 이어서 실행할 수 있어요" },
  };
  const btn = (k) => {
    const b = B[k], mine = pend && pend.key === k, on = b.on && !pend;
    const why = pend ? (mine ? "요청을 보내는 중이에요" : "다른 요청을 처리하는 중이에요 · 곧 다시 누를 수 있어요") : b.why;
    return `<span class="rcw" data-tip-up${tip(on ? esc(b.does) : `<b>지금은 누를 수 없어요</b><br>${esc(why || "")}`)}><button class="btn ${b.pri && (on || mine || M.mode === "running" || M.mode === "starting") ? "pri" : ""} ${mine || (b.wait && !pend) ? "busy" : ""} ${!on && !mine && M.mode === "running" && k === "main" ? "live" : ""}" data-cmd="${b.cmd}" data-key="${k}" data-label="${esc(b.label)}" ${on ? "" : "disabled"}>${mine ? spin : b.icon}${mine ? "요청 중…" : b.label}</button></span>`;
  };
  const done = s.units_done ?? 0, total = s.units_total ?? 0;
  const line = pend ? [slow ? "warn" : "wait", slow ? "요청은 보냈는데 응답이 늦어지고 있어요 · 화면은 자동으로 갱신됩니다" : `‘${pend.label}’ 요청을 보내는 중이에요…`]
    : M.mode === "starting" ? ["wait", "시작하는 중이에요 · 작업 프로그램을 띄우고 tray 목록을 확인합니다 (수 초 ~ 수십 초)"]
    : M.mode === "running" ? ["run", "실행 중이에요 · 일시정지나 중지는 처리 중인 tray를 마친 뒤에 적용됩니다"]
    : M.mode === "pausing" ? ["wait", `일시정지하는 중이에요 · 처리 중인 tray ${M.busy}개를 마치면 멈춥니다`]
    : M.mode === "paused" ? ["hold", "일시정지했어요 · ‘재개’를 누르면 멈춘 곳부터 이어서 진행합니다"]
    : M.mode === "stopping" ? ["wait", `중지하는 중이에요 · 처리 중인 tray${M.busy ? ` ${M.busy}개` : ""}를 마치면 끝납니다. 처리한 tray는 보존됩니다`]
    : M.cut ? ["warn", `실행이 중간에 끊겼어요 (작업 프로그램이 꺼져 있음) · ‘이어서 실행’을 누르면 남은 tray ${Math.max(total - done, 0).toLocaleString()}개부터 진행합니다`]
    : M.kind === "idle" ? ["idle", "아직 실행하지 않았어요 · ‘시작’을 누르면 tray 목록을 확인한 뒤 분석을 시작합니다"]
    : M.kind === "done" ? ["ok", "분석이 끝났어요 · ‘다시 실행’은 새로 들어온 tray가 있을 때만 필요합니다"]
    : ["hold", `${STATE[M.state] || M.state} · tray ${done.toLocaleString()} / ${total.toLocaleString()}개까지 처리했어요. ‘이어서 실행’으로 남은 tray를 처리합니다`];
  return `<div class="bar rcbar ${pend ? "pending" : ""}">${btn("main")}${btn("pause")}${btn("stop")}</div>
    <div class="rcline ${line[0]}" role="status"><i></i><span>${esc(line[1])}</span>${M.mode === "off" && M.kind === "idle" ? `<a class="lnk" href="#manual">처음이면 매뉴얼 보기 →</a>` : ""}</div>`;
}
/* a control button was pressed: show it at once, send it, and keep the controls locked until the server has taken it */
async function runCommand(cmd, label, draw, opts) {
  if (RUNCMD) return;
  const key = cmd === "pause" ? "pause" : cmd === "stop" ? "stop" : "main";
  RUNCMD = { cmd, key, label: label || cmd, t: Date.now(), sent: false, wasAlive: !!(STATUS && STATUS.worker_alive) };
  const top = $("#run-top .rcbar");
  if (top && STATUS) { const box = top.parentElement, tmp = document.createElement("div"); tmp.innerHTML = runControls(STATUS); box.querySelector(".rcline").remove(); top.replaceWith(...tmp.children); }
  try {
    const r = await api.post("/api/control", { command: cmd, ...(opts || {}) });
    if (r && r.need_confirm) {   // committed trays would be processed again: ask first, send nothing yet
      RUNCMD = null; draw().catch(() => {});
      reworkModal(r.rework, (o) => runCommand(cmd, label, draw, o));
      return;
    }
    if (r && r.ok === false) { RUNCMD.failed = true; notify(r.message === "already running" ? "이미 실행 중이에요" : r.message || "요청을 처리하지 못했어요"); }
  } catch (e) { if (RUNCMD) RUNCMD.failed = true; notify(e instanceof TypeError ? "요청을 보내지 못했어요 · 서버에 연결할 수 없습니다" : e.message); }
  if (RUNCMD) RUNCMD.sent = true;
  draw().catch(() => {});
}

/* a start that would throw away the statistics of trays already processed asks first */
const REWORK_WHY = {
  screen: (n) => [`설정의 <b>기존 tray 다시 처리</b>가 켜져 있음`, `정밀 통계가 없는 tray ${n.toLocaleString()}개`],
  grid: (n) => [`설정의 <b>기존 tray에 그리드 통계 채우기</b>가 켜져 있음`, `그리드 통계가 없는 tray ${n.toLocaleString()}개`],
  edges: (n) => [`평가 아이템 목록 · 구간 수 · 마지널 폭 · good 등급 중 하나가 바뀜`, `처리한 tray 전체 ${n.toLocaleString()}개`],
  resume_off: (n) => [`설정에서 이어서 처리(<code>work.resume</code>)가 꺼져 있음`, `처리한 tray 전체 ${n.toLocaleString()}개`],
};
function reworkModal(plan, go) {
  $$(".cmodal-bg").forEach((x) => x.remove());
  const bg = document.createElement("div"); bg.className = "cmodal-bg";
  // from the pace of the last run: trays per minute, else time per tray over the workers
  const s = (STATUS && STATUS.status) || {}, P = s.progress || {}, rate = P.rate_overall_per_min || P.rate_recent_per_min;
  const eta = rate ? hm(plan.redo / rate * 60) : P.per_tray_s ? hm(plan.redo * P.per_tray_s / Math.max(1, P.busy || s.workers || 1)) : null;
  const fillOnly = plan.reasons.every((r) => r.key === "screen" || r.key === "grid");
  bg.innerHTML = `<div class="pmodal rwmodal" role="alertdialog" aria-label="기존 tray 다시 처리 확인">
    <div class="cmh"><b>기존 tray를 다시 처리합니다</b><span class="sp"></span><button class="btn ghost sm" id="rwx" aria-label="닫기">✕</button></div>
    <div class="pmb">
      <p class="rwlead">이미 처리한 tray <b>${plan.committed.toLocaleString()}개</b> 중 <b class="rwn">${plan.redo.toLocaleString()}개</b>의 통계를 지우고 다시 조회 · 계산합니다.${eta ? ` 예상 시간은 약 <b>${eta}</b>입니다.` : ""}</p>
      <div class="rwwhy">${plan.reasons.map((r) => { const [a, b] = REWORK_WHY[r.key] ? REWORK_WHY[r.key](r.trays) : [esc(r.key), `${r.trays}개`]; return `<div><span>${a}</span><b>${b}</b></div>`; }).join("")}</div>
      <p class="dim rwnote">${fillOnly ? "진행하면 다시 처리가 끝난 뒤 이 설정은 자동으로 꺼집니다. 중간에 멈추면 다음 실행 때 이어서 처리합니다." : "되돌릴 수 없습니다. 지운 통계는 다시 처리해야만 돌아옵니다."}</p>
    </div>
    <div class="cmf">${fillOnly ? `<button class="btn" id="rwskip" title="설정을 끄고, 이미 처리한 tray는 그대로 둔 채 시작합니다">다시 처리 없이 시작</button>` : ""}<span class="sp"></span>
      <button class="btn" id="rwno">취소</button><button class="btn pri warn" id="rwyes">다시 처리하고 시작</button></div></div>`;
  document.body.appendChild(bg);
  const close = () => { bg.remove(); document.removeEventListener("keydown", onKey, true); };
  const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
  document.addEventListener("keydown", onKey, true);
  bg.onclick = (e) => { if (e.target === bg) close(); };
  $("#rwx", bg).onclick = $("#rwno", bg).onclick = close;
  $("#rwyes", bg).onclick = () => { close(); go({ confirm_rework: true }); };
  const sk = $("#rwskip", bg); if (sk) sk.onclick = () => { close(); go({ skip_backfill: true }); };
  $("#rwno", bg).focus();
}

function progressBlock(s, st) {
  const P = s.progress, now = Date.now() / 1000;
  const alive = st.worker_alive, state = s.state || "idle";
  const done = s.units_done ?? 0, total = s.units_total ?? 0;
  // one sentence for where the run stands; the icon is the mood (chick: fine, sleepy: waiting, cracked: needs a look)
  const g = s.governor, nFail = (s.failed_units || []).length, nests = g ? g.busy : s.workers;
  const paused = state === "paused" || (P && P.state === "pause");
  const left = P && total && P.state !== "finished" ? (P.finish_at ? Math.max(P.finish_at - now, 0) : P.eta_seconds) : null;
  let mood = "plain", head = "아직 시작 전이에요", sub = "시작을 누르면 품기 시작해요";
  if (state === "failed") { mood = "cracked"; head = "앗, 깨졌어요"; sub = "아래 로그에서 원인을 확인하세요"; }
  else if (s.storage_blocked) { mood = "sleepy"; head = "저장 한도에 닿아 멈췄어요"; sub = "저장소를 정리한 뒤 재개를 누르세요"; }
  else if (st.post_running || (alive && POST.includes(s.phase))) { mood = "chick"; head = "다 품었어요 · 지금은 알을 세는 중이에요"; sub = "집계 · 모니터링 정의 · 순위 확인"; }
  else if (state === "completed" || (P && P.state === "finished")) {
    mood = "chick"; head = `다 끝났어요 · ${hm(s.elapsed_seconds)} 걸렸어요`;
    sub = P && P.rate_overall_per_min ? `평균 ${fmt(P.rate_overall_per_min, 1)} tray/분` : "";
  } else if (alive && st.control === "stop") { mood = "sleepy"; head = "마무리하는 중이에요"; sub = "처리 중인 tray를 마치면 멈춰요 · 처리한 tray는 보존돼요"; }
  else if (paused) { mood = "sleepy"; head = "일시정지 중이에요"; sub = "재개를 누르면 이어서 품어요"; }
  else if (alive && !total) { mood = "plain"; head = "품을 준비를 하고 있어요"; sub = "tray 목록을 확인하고 구간을 정하는 중이에요 (검증 · 프로파일)"; }
  else if (alive && P && total) {
    const eta = left == null ? "남은 시간 계산 중" : `약 ${hm(left)} 남았어요`;
    const tight = { mem_pause: "메모리가 빠듯해서 새 둥지는 잠시 미뤄요", mem_shrink: "메모리가 빠듯해서 둥지를 줄였어요", mem_kill: "메모리가 모자라 둥지를 급히 비웠어요" }[g && g.admission];
    if (tight) { mood = "sleepy"; head = `${tight} · ${eta}`; }
    else head = `둥지 ${nests ?? "–"}곳에서 품는 중이에요 · ${eta}`;
    sub = P.finish_at && left != null ? `S2 완료 예정 ${clock(now + left)}` : "";
    if (nFail) sub += `${sub ? " · " : ""}tray ${nFail}개는 깨져서 끝나고 다시 시도해요`;
  } else if (total && done < total && (done || ["stopped", "partial"].includes(state))) { head = `${done.toLocaleString()} / ${total.toLocaleString()}에서 멈춰 있어요`; sub = "재개를 누르면 이어서 품어요"; }
  const post = P && P.post_eta_seconds && P.state !== "finished" ? `<span class="term"${tip("S2 다음 집계 · 모니터링 정의(표본 tray 재조회) · 검증 · 내보내기의 대략적인 시간")}>이후 집계·제안 약 ${hm(P.post_eta_seconds)}</span>` : "";
  const busy = s.governor ? s.governor.busy : P ? P.busy : s.workers;
  const tgt = s.governor ? s.governor.target : s.workers;
  const rate = P && (P.rate_recent_per_min || P.rate_overall_per_min);
  const stat = (k, v, t) => `<div class="stat"><div class="k">${t ? term(k, t) : k}</div><div class="v">${v}</div></div>`;
  return `<div class="ph"><div class="say">${eggIcon(mood, 46, "mood")}<div class="bub"><div class="pt">${head}</div><div class="ps dim">${sub}${sub && post ? " · " : ""}${post}</div></div></div>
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
  replay_build_start: ["표본 캐시 생성", "info"], replay_tray: ["표본 tray", "done"], replay_build_done: ["표본 캐시 완료", "info"],
  week_retired: ["주차 요약 전환", "info"], longterm_pruned: ["장기 요약 삭제", "info"], storage_cleanup: ["저장소 정리", "warn"],
  storage_warning: ["저장 용량 경고", "warn"], ui_slow: ["화면 응답 느림", "warn"], storage_blocked: ["저장 한도 · 일시정지", "err"],
};
const LOGFILTERS = { main: ["주요", (k) => k !== "done"], err: ["오류", (k) => k === "err"], warn: ["워커 · 메모리", (k) => ["warn", "mem", "err"].includes(k)], all: ["전체", () => true] };
/* a small picture for the events worth noticing: broken, worker trouble, memory, finished */
function logIcon(event, kind) {
  if (kind === "err") return eggIcon("cracked", 14);
  if (kind === "mem") return workerEgg("idle", 0, 16);
  if (/worker_exit|unit_retry|crash_shrink|auto_resume/.test(event)) return workerEgg("bad", 0, 16);
  if (event === "stage_done" || event === "job_end") return eggIcon("chick", 14);
  return "";
}
function logCard(log) {
  const rows = log.slice().reverse().map((l) => { const [lab, kind] = EVT[l.event] || [l.event, "info"]; return { l, lab, kind }; });
  const f = LOGFILTERS[LOGF] || LOGFILTERS.main, shown = rows.filter((r) => f[1](r.kind));
  const nDone = rows.filter((r) => r.kind === "done").length, nTray = rows.filter((r) => r.l.event === "unit_committed").length;
  const det = (l) => [l.unit, l.week, l.stage, l.msg, l.error, l.event === "ui_slow" ? `${l.path} ${l.seconds}초` : "", l.attempt ? `${l.attempt}회째` : "", l.units && l.week ? `tray ${l.units}` : "",
    l.scored != null ? `유의 ${l.scored}` : "", l.where ? `위치 ${l.where}` : "", l.exitcode != null ? `종료 코드 ${l.exitcode}` : ""].filter(Boolean).map(esc).join(" · ");
  return `<div class="grid"><div class="card s12"><h3>로그<span class="sp"></span><div class="seg mini" id="logf">${Object.entries(LOGFILTERS).map(([k, [n]]) =>
    `<button data-lf="${k}" class="${k === LOGF ? "on" : ""}">${n}</button>`).join("")}</div></h3>
    <div class="log">${shown.map(({ l, lab, kind }) => `<div><b>${new Date(l.ts * 1000).toLocaleTimeString()}</b><span class="lk ${kind}">${logIcon(l.event, kind)}${lab}</span>${det(l)}</div>`).join("") || `<div class="dim">해당 로그 없음</div>`}</div>
    ${LOGF === "main" && nDone ? `<div class="dim logn">tray 완료 ${nTray}건${nDone > nTray ? ` 외 ${nDone - nTray}건` : ""}은 접어 두었습니다 · ‘전체’에서 보기</div>` : ""}</div></div>`;
}

const POST = ["S3_aggregate", "S7_monitor", "S8_validation", "exports", "snapshot", "retention", "storage", "done", "post_partial"];
/* signal screening summary: how many significant pairs were set aside, why, and on what evidence */
function screenLine(R) {
  const S = R && R.screen;
  if (!S || !S.scored_before) return "";
  const why = Object.keys(SCREEN).filter((k) => S.by_reason[k]).map((k) => `${SCREEN[k][0]} ${S.by_reason[k]}`).join(" · ");
  const cov = S.units ? `정밀 통계 tray ${S.trays_with_stats}/${S.units}` : "";
  const t = `유의 ${S.scored_before}쌍 중 ${S.screened}쌍을 가비지 후보로 분류${why ? "<br>" + why : ""}<br>${cov}${S.trays_with_stats < S.units ? " · 나머지는 저장된 구간 개수로 근사" : ""}${S.map_pairs ? `<br>맵 지표가 있는 쌍 ${S.map_pairs}` : "<br>맵 좌표 없음: 맵 연속성 판정은 하지 않음"}`;
  return ` · <a class="lnk term" href="#signals?c=screened"${tip(t)}>가비지 후보 ${S.screened}쌍 제외</a>`;
}
function postLine(s, st) {
  const R = st.results, P = s.post || {};
  const errs = Object.entries({ ...(s.aggregate && s.aggregate.error ? { S3_aggregate: s.aggregate } : {}), ...P }).filter(([, v]) => v && v.error);
  if (!R && !errs.length) return "";
  const when = R ? new Date(R.generated * 1000).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
  const s7 = R && R.s7, s8 = R && R.s8, ra = s8 && s8.rank_agreement;
  const NAME = { S3_aggregate: "집계", S7_monitor: "모니터링 정의", S8_validation: "순위 확인", exports: "내보내기", snapshot: "스냅샷", retention: "보존 정리", storage: "용량 점검" };
  const B = st.basis && st.basis.stale ? st.basis : null;
  const stale = B ? `<div class="stline">${IC_CLOCK}<b>이전 설정 결과</b> · ${esc(B.result_scope)} · tray ${B.result_units ?? "–"} 기준 · ${staleAction(B)}</div>` : "";
  return `<div class="aggline">${stale}${R ? `집계 ${when} · tray ${R.units} · 등급×아이템 ${(R.pairs || 0).toLocaleString()}쌍 · 유의 ${R.scored}` : ""}
    ${s7 ? ` · <a class="lnk" href="#monitor"${tip(`표본 tray ${s7.replay_trays || 0}개 · 원소 ${(s7.replay_elements || 0).toLocaleString()}개의 원본 값으로 계산`)}>모니터링 정의 ${s7.defined || 0}건</a>` : ""}
    ${screenLine(R)}${R && R.grid && R.grid.trays ? ` · <span class="term"${tip(`그리드 통계가 있는 tray ${R.grid.trays}개 기준<br>그리드의 good 원소에서 유의한 쌍 ${R.grid.signals}개 · 그중 그리드로만 보이는 쌍 ${R.grid.promoted}개`)}>그리드 신호 ${R.grid.signals}쌍</span>` : R && R.grid ? ` · <span class="term dim"${tip("그리드 통계가 있는 tray가 없습니다<br>· 조회 결과에 그리드 컬럼이 없거나 이름이 다른 경우: 설정의 '선택 컬럼 이름'을 확인하세요<br>· 이전에 처리한 tray만 있는 경우: 설정의 '기존 tray에 그리드 통계 채우기'를 켜고 실행하세요")}>그리드 통계 없음</span>` : ""}${R && R.excluded_failed ? ` · <span class="bad-t" style="display:inline">${eggIcon("cracked", 13)}실패 tray ${R.excluded_failed}개 제외</span>` : ""}${ra && !ra.skipped ? ` · <span class="term"${tip(`발견 ${ra.discovery_weeks}주 / 검증 ${ra.validation_weeks}주의 상위 ${ra.top} 겹침과 순위 상관`)}>순위 일치 ${fmt(ra.overlap * 100, 0)}%</span>` : ""}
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
const WSTEP = { start: 1, db_wait: 1, load: 1, compute: 2, write: 3 };   // ring parts lit: load, compute, write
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
      <div class="wh">${workerEgg(cls, cls === "busy" ? (WSTEP[w.phase] || 1) : 0, 34)}<div class="wn"><b>W${w.slot}</b><span class="wst">${lab}${w.state === "backoff" && w.backoff_s != null ? ` · ${fmt(w.backoff_s, 0)}s` : ""}</span></div>${w.restarts ? `<span class="wr" data-tip="비정상 종료 후 다시 띄운 횟수${w.last_exit ? `<br>최근: ${esc(w.last_exit)}` : ""}">↻${w.restarts}</span>` : ""}</div>
      <div class="wu mono">${w.unit ? esc(w.unit) : "–"}${w.attempt > 1 ? `<span class="dim"> #${w.attempt}</span>` : ""}</div>
      <div class="wm"><span>${w.unit ? (WPHASE[w.phase] || w.phase || "") : ""}</span><span class="mono">${sec(w.elapsed)}</span></div>
      <div class="wm dim"><span class="mono">${w.rss_gb != null ? fmt(w.rss_gb, 2) + " GB" : ""}</span><span>완료 ${w.units_done}</span></div></div>`;
  }).join("");
  const ev = (g.events || []).slice().reverse().slice(0, 6).map((e) => `<div><b>${new Date(e.t * 1000).toLocaleTimeString()}</b><span class="tag ${/kill|exit|failed/.test(e.kind) ? "cw" : "c2"}">${EVK[e.kind] || e.kind}</span> ${esc(e.msg)}</div>`).join("");
  const mark = (v, cls) => v != null ? `<i class="${cls}" style="left:${v * 100}%"></i>` : "";
  return `<div class="grid"><div class="card s12 wcard"><h3>${term("워커")}<small>${g.busy} 작업 · 목표 ${g.target} · 최대 ${g.max}</small><span class="sp"></span>
      <span class="wkey">${workerEgg("busy", 2, 18)}고리 3칸 = 조회 → 계산 → 저장</span>
      <span class="tag ${ad[1] === "ok" ? "c3" : "cw"} term"${gtip(ad[0])}>${ad[0]}</span></h3>
    <div class="wgov">
      <div class="memb"><div class="k">${term("메모리")}<span class="mono">${used != null ? pctx(used) : "–"}${g.mem_avail_gb != null ? ` · 여유 ${fmt(g.mem_avail_gb, 1)} GB` : ""}</span></div>
        <div class="mbar"><div style="width:${used != null ? used * 100 : 0}%" class="${used >= th.mem_shrink ? "bad" : used >= th.mem_pause ? "warn" : ""}"></div>${mark(th.mem_pause, "p")}${mark(th.mem_shrink, "s")}${mark(th.mem_kill, "k")}</div></div>
      <div class="stat"><div class="k">${term("단위당 예상")}</div><div class="v">${fmt(g.est_unit_gb, 2)}<small> GB</small></div></div>
      <div class="stat"><div class="k">대기 tray</div><div class="v">${g.queue}</div></div>
      <div class="stat"><div class="k">${term("DB 동시 조회")}</div><div class="v">${g.db_limit ? `${g.db_in_use}<small> / ${g.db_limit}</small>` : `${g.db_in_use}<small> · 제한 없음</small>`}</div></div>
      <div class="stat"><div class="k">${term("자동 재개")}</div><div class="v">${st.auto_resumes || 0}</div></div>
    </div>
    ${g.grow_wait ? `<div class="growwait">${workerEgg("idle", 0, 20)}${esc(g.grow_wait)}</div>` : ""}
    <div class="wgrid">${tiles}</div>
    ${ev ? `<div class="wev log">${ev}</div>` : ""}</div></div>`;
}

/* ------------------------------------------------------------ views */
const V = {
  gradecard: (p) => viewGradeCard(p),
  manual: (p) => viewManual(p),
  monitor: (p) => viewMonitor(p),
  decided: () => viewDecided(),
  overview: () => viewOverview(),
  signals: () => viewSignals(),

  async run() {
    setSource("");
    view(`<div id="run-top"></div><div class="grid"><div class="card s12 crit" id="period"></div><div class="card s12 crit" id="crit"></div></div><div id="run-rest"></div>`);
    periodCard($("#period")); criteriaCard($("#crit"));
    const draw = async () => {
      const st = await api.get("/api/status"); STATUS = st;
      refreshHeader(st);                                   // the header says the same as this sheet, at the same moment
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
      const needTip = B ? (B.diff.some((d) => ["criteria", "profile"].includes(d.part)) ? "스크린 디스크립션·구간 설정이 바뀌어, 다시 실행하면 tray 통계를 다시 계산합니다"
        : "분석 범위가 바뀌어 재개하면 tray 목록을 다시 확인합니다 · 이미 처리한 tray는 다시 씁니다") : "";
      const step = (code, name, done, now) => {
        const m = now ? null : mark(code, done), k = m || (done ? "done" : now ? "now" : "wait");
        const lab = { done: "완료", now: "진행 중", wait: "대기", stale: "이전 설정", need: code === "S2" ? "다시 확인" : "다시 필요" }[k];
        const t = k === "stale" ? tip(staleTip) : k === "need" ? tip(needTip) : "";
        const glyph = k === "done" ? `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 12.5l4 4 8-9"/></svg>` : stepEgg(code.slice(0, 2));
        return `<div class="rstep ${k}"${t}>${k === "now" ? `<span class="here">${eggIcon("chick", 24)}</span>` : ""}<span class="ri">${glyph}${k === "stale" ? `<i class="ck">${IC_CLOCK}</i>` : ""}</span>
          <b>${code}</b><span class="rn">${name}</span><span class="rs">${lab}</span></div>`; };
      if (!location.hash.startsWith("#run") || !$("#run-top")) return;
      const finished = s.state === "completed" && !st.worker_alive && !st.post_running && !!(st.results && st.results.s8);
      const R = st.results || {}, nNew = (R.cases || {}).case3;
      const fin = finished ? `<div class="grid"><a class="finline" href="#overview">${eggIcon("chick", 40)}<div><b>다 낳았어요!${nNew ? ` 신규 아이템 ${nNew.toLocaleString()}개가 기다려요` : " 결과를 확인하세요"}</b>
          <small>tray ${(R.units ?? s.units_done ?? 0).toLocaleString()}개${R.scored != null ? ` · 유의 ${R.scored.toLocaleString()}쌍` : ""}${R.screen && R.screen.screened ? ` · 가비지 ${R.screen.screened.toLocaleString()}쌍 제외` : ""}</small></div><span class="btn pri">요약 보기 →</span></a></div>` : "";
      $("#run-top").innerHTML = (fin + `<div class="grid"><div class="card s12 runtop" style="display:flex;gap:32px;align-items:flex-start;flex-wrap:wrap">
          ${eggPile(p, fmt(p * 100, 0) + "%", `${s.units_done ?? 0} / ${s.units_total ?? "–"} tray`, s.units_total,
            finished)}
          <div style="flex:1;min-width:280px">
            ${runControls(st)}
            ${progressBlock(s, st)}
            </div></div></div></div>`);
      $("#run-rest").innerHTML = (`<div class="grid"><div class="card s12"><h3>단계<span class="sp"></span>
            ${s.units_done ? `<button class="btn sm${B && !B.needs_run && !running ? " pri" : ""}" id="reagg" ${st.post_running || st.worker_alive ? "disabled" : ""} title="쌓인 tray 통계로 S3~S8을 다시 돌립니다. 표본 캐시가 없을 때만 표본 tray를 다시 조회합니다">${st.post_running ? "집계 중…" : "다시 집계"}</button>` : ""}
            ${st.results ? `<button class="btn sm" id="xlsx" title="집계 결과를 엑셀 보고서로 저장">엑셀 보고서</button>` : ""}</h3><div class="rail">
          ${step("S0", "검증", !!stg.S0_validate, ph === "S0_validate")}
          ${step("S1", "프로파일", !!stg.S1_coverage, ph === "S1_coverage")}
          ${step("S2", "tray 통계", POST.includes(ph) || ph === "S2_done", ph === "S2_unit_association")}
          ${step("S3–S6", "집계 · 점수 · 분류", (!!st.results && ph !== "S3_aggregate") || POST.indexOf(ph) > 0, ph === "S3_aggregate")}
          ${step("S7", "모니터링 정의", !!(st.results && st.results.s7) && ph !== "S7_monitor", ph === "S7_monitor")}
          ${step("S8", "순위 확인 · 내보내기", !!(st.results && st.results.s8) && !["S8_validation", "exports"].includes(ph), ["S8_validation", "exports", "snapshot", "retention", "storage"].includes(ph))}
        </div>${postLine(s, st)}</div></div>
        ${s.storage_blocked ? `<div class="grid"><div class="card s12 warnbar">저장 한도에 닿아 새 tray 처리를 멈췄습니다. <a href="#storage">저장소</a>에서 정리한 뒤 ‘재개’를 누르세요.</div></div>` : ""}
        ${failedCard(s, st)}
        ${workersCard(s, st)}
        ${logCard(st.log || [])}`);
      $$("#logf button").forEach((b) => b.onclick = () => { LOGF = b.dataset.lf; draw().catch(() => {}); });
      // these three keep their "working" look across the sheet's own redraws (RUNBUSY), until the answer is in
      const act = (id, label, work) => {
        const b = $("#" + id); if (!b) return;
        if (RUNBUSY[id]) { b.classList.add("busy"); b.disabled = true; b.innerHTML = `<span class="spin"></span>${esc(RUNBUSY[id])}`; return; }
        b.onclick = async () => {
          RUNBUSY[id] = label; b.classList.add("busy"); b.disabled = true; b.innerHTML = `<span class="spin"></span>${esc(label)}`;
          try { await work(); } finally { delete RUNBUSY[id]; draw().catch(() => {}); }
        };
      };
      act("retryfail", "요청 중…", () => runCommand("resume", "실패 tray 다시 시도", draw));
      act("reagg", "집계 시작 중…", async () => {
        const r = await api.post("/api/aggregate").catch((e) => ({ ok: false, message: e.message }));
        notify(r.ok ? "다시 집계를 시작했습니다 · 단계 표시로 진행을 확인하세요" : r.message, !r.ok);
      });
      act("xlsx", "엑셀 만드는 중…", async () => {
        const r = await api.post("/api/export_excel").catch((e) => ({ ok: false, message: e.message }));
        if (!r.ok) return notify(r.message);
        if (window.DEMO_MODE) return notify(r.message || "데모에서는 엑셀을 만들지 않습니다");
        const a = document.createElement("a"); a.href = "/download/" + encodeURIComponent(r.name); a.download = r.name; a.click();
        notify(`엑셀 저장 · ${r.path}`, false);
      });
      $$("button[data-cmd]").forEach((b) => b.addEventListener("click", () => runCommand(b.dataset.cmd, b.dataset.label, draw)));
      // while a command is taking effect the sheet follows it closely
      const M = runMode(st);
      if (RUNCMD || ["starting", "pausing", "stopping"].includes(M.mode)) { clearTimeout(RUNFAST); RUNFAST = setTimeout(() => { if (location.hash.startsWith("#run")) draw().catch(() => {}); }, 700); }
    };
    await draw();
    TIMER = setInterval(() => draw().catch(() => {}), 2000);
  },

  async evidence() {
    try { if (!MON.data) await loadMonitor(); } catch (e) { /* capture, burden and verdicts are optional here */ }
    const o = await api.get("/api/overview");
    setSource(o.source);
    await EV.mount($("#view"), {
      targets: [], scenarios: [], info: {},
      onExport: async () => {
        try { const r = await api.post("/api/evidence", { top_n: 1000 }); notify(`한 판 포장 완료 · ${r.dir}`, false); } catch (e) { notify(e.message); }
      },
    });
  },

  async storage() {
    setSource("");
    const s = await api.get("/api/storage"), GB = 1e9, tot = s.total / GB, used = fmtBytes(s.total).split(" ");
    const names = { unit_trays: "tray 결과", stats_weekly: "주 단위 통계", replay: "표본 캐시", longterm: "장기 월 요약", results: "결과 테이블",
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
      const r = await pressed(b, "지우는 중…", () => api.post("/api/storage/cleanup", { keys: [b.dataset.clean] }).catch((e) => ({ ok: false, message: e.message })));
      if (!r) return;
      notify(r.ok ? "정리했습니다" : r.message, !r.ok); route();
    });
    const rt = $("#retire"); if (rt) rt.onclick = async () => {
      if (!rt.dataset.armed) { rt.dataset.armed = 1; rt.textContent = `${s.oldest_weeks[0]} 전환 확인`; return; }
      const r = await pressed(rt, "전환하는 중…", () => api.post("/api/storage/retire", { n: 1 }).catch((e) => ({ ok: false, message: e.message })));
      if (!r) return;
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
          ${fld("work.window_days", "최근 기간 (일)", "number", "가장 최근 tray 기준 · 0 = 전체 기간", 'min="0" step="1"')}          ${fld("work.max_workers", "최대 워커", "number", "CPU 수 이하", 'min="1" max="64"')}${fld("work.memory_budget_gb", "메모리 한도 (GB)", "number", "", 'min="1" step="0.5"')}
          ${fld("work.supervisor.db_max_concurrent", "DB 동시 조회 상한", "number", "0 = 제한 없음", 'min="0"')}
        </div>
        <div class="tgth"><b>${term("가비지 판정 기준", "가비지 후보")}</b><a class="lnk" href="#signals?c=screened">걸러진 아이템 보기 ›</a></div>
        <div class="fgrid">
          ${fld("analysis.screen.min_effect", "최소 효과", "number", "이보다 작은 효과는 제외", 'min="0" max="1" step="0.01"')}
          ${fld("analysis.screen.tail_share_max", "꼬리 기여율 상한", "number", "넘으면 극단값 주도", 'min="0" max="1" step="0.05"')}
          ${fld("analysis.screen.valley_min", "중간값 비율 하한", "number", "극단값 대비 중간값", 'min="0" step="0.05"')}
          ${fld("analysis.screen.retention_min", "영역형 기준 (평활 유지율)", "number", "이 값 이상이면 영역형, 아니면 산발형 · 표시용", 'min="0" max="1" step="0.05"')}
          ${fld("analysis.screen.mode_mass_max", "한 값 쏠림 상한", "number", "넘으면 이산형", 'min="0.5" max="1" step="0.01"')}
          <label class="fld chk"><span>기존 tray 다시 처리<small>정밀 통계 · 맵 지표 채우기 · 시작 전에 확인 · 끝나면 자동으로 꺼짐</small></span><input data-k="analysis.screen.backfill" type="checkbox" ${f["analysis.screen.backfill"] ? "checked" : ""}></label>
          <label class="fld chk"><span>기존 tray에 그리드 통계 채우기<small>grid_x · grid_y가 있을 때 · 다시 조회 · 끝나면 자동으로 꺼짐</small></span><input data-k="analysis.grid.backfill" type="checkbox" ${f["analysis.grid.backfill"] ? "checked" : ""}></label>
        </div>
        <div class="dim note" style="margin-top:6px">판정 기준은 저장 후 ‘다시 집계’ 때 반영됩니다. ‘기존 tray 다시 처리’를 켜고 실행 시트에서 다시 실행하면 정밀 통계가 없는 tray를 전부 다시 조회합니다. 맵 연속성 판정에는 조회 결과에 position_x · position_y 컬럼이 있어야 합니다.</div>
        <div class="tgth"><b>모니터링 정의</b><a class="lnk" href="#monitor">정의 보기 ›</a></div>
        <div class="fgrid">
          ${fld("analysis.monitor.per_grade", "등급별 후보 수", "number", "비우면 15", 'min="1" max="40" step="1" placeholder="15"')}
          ${fld("analysis.monitor.family_tokens", "계열로 묶는 이름 토큰 수", "number", "이름 앞 몇 토큰이 같으면 한 계열 · 비우면 3 · 0이면 묶지 않음", 'min="0" max="12" step="1" placeholder="3"')}
          ${fld("analysis.monitor.burden_target", "부담률 목표", "number", "주의 기준의 기본값을 정하는 값 · 비우면 0.05", 'min="0.01" max="0.5" step="0.01" placeholder="0.05"')}
          ${fld("analysis.replay.sample_trays", "표본 tray 수", "number", "원본 값을 보관하는 tray · 비우면 40", 'min="4" max="400" step="1" placeholder="40"')}
        </div>
        <div class="tgth"><b>선택 컬럼 이름</b><span class="dim" style="font-weight:500">조회 결과의 컬럼명이 다를 때만 적습니다</span></div>
        <div class="fgrid">
          ${fld("source.columns.position_x", "원소 좌표 x", "text", "기본 position_x", 'placeholder="position_x"')}${fld("source.columns.position_y", "원소 좌표 y", "text", "기본 position_y", 'placeholder="position_y"')}
          ${fld("source.columns.grid_x", "그리드 x", "text", "기본 grid_x", 'placeholder="grid_x"')}${fld("source.columns.grid_y", "그리드 y", "text", "기본 grid_y", 'placeholder="grid_y"')}
        </div>
        <div class="dim note" style="margin-top:6px">컬럼 이름이 맞지 않으면 오류 없이 맵 · 그리드 기능만 꺼집니다. 컬럼 이름과 표본 tray 수는 다음 실행부터, 나머지는 ‘다시 집계’ 때 반영됩니다.</div>
        <div class="bar" style="margin:16px 0 0"><button class="btn pri" id="fsave">설정 저장</button>
          <button class="btn" id="probe" title="저장된 설정으로 평가 아이템 목록과 해당 기간의 tray 목록을 지금 조회해 봅니다 (데이터 소스 접속)">데이터 소스 확인</button></div>
        <div id="fmsg" class="savemsg"></div>
        <div class="dim note">저장은 형식만 확인하고 바로 끝납니다(데이터 조회 없음). 실제 조회는 실행 시트에서 실행을 시작할 때 합니다. 폼으로 저장하면 YAML이 다시 쓰여 주석은 남지 않고, 이전 파일은 .bak 으로 보관됩니다.</div></div>
      <div class="card s5"><h3>${real ? "" : `<span class="sp"></span>`}${real ? "" : `<button class="btn" id="fx" title="실제 결과가 나오기 전 화면 확인용 샘플 결과를 현재 설정으로 다시 만듭니다">샘플 결과 다시 만들기</button>`}</h3>
        <div class="dim" style="font-size:12.5px;line-height:1.6">${real ? "실제 결과가 있어 샘플 결과는 쓰이지 않습니다." : "집계가 끝나기 전까지 화면은 샘플 결과로 표시됩니다."}</div><span id="msg"></span></div></div>
      <details class="card adv"><summary><b>고급 · YAML 직접 편집</b><span class="dim">모든 설정</span></summary>
        <textarea class="cfg" id="cfg" spellcheck="false">${esc(c.text)}</textarea>
        <div class="bar" style="margin:14px 0 0"><button class="btn pri" id="save">설정 저장</button></div><div id="ymsg" class="savemsg"></div></details>`);
    const NAMES = { "data.date_from": "분석 시작일", "data.date_to": "분석 종료일", "work.window_days": "최근 기간", "work.max_workers": "최대 워커",
      "work.memory_budget_gb": "메모리 한도", "work.supervisor.db_max_concurrent": "DB 동시 조회 상한",
      "analysis.screen.min_effect": "최소 효과", "analysis.screen.tail_share_max": "꼬리 기여율 상한", "analysis.screen.valley_min": "중간값 비율 하한",
      "analysis.screen.retention_min": "영역형 기준 (평활 유지율)", "analysis.screen.mode_mass_max": "한 값 쏠림 상한", "analysis.screen.backfill": "기존 tray 다시 처리", "analysis.grid.backfill": "기존 tray에 그리드 통계 채우기",
      "analysis.monitor.per_grade": "등급별 후보 수", "analysis.monitor.family_tokens": "계열 토큰 수", "analysis.monitor.burden_target": "부담률 목표", "analysis.replay.sample_trays": "표본 tray 수",
      "source.columns.position_x": "원소 좌표 x 컬럼", "source.columns.position_y": "원소 좌표 y 컬럼", "source.columns.grid_x": "그리드 x 컬럼", "source.columns.grid_y": "그리드 y 컬럼" };
    const res = (el, r) => {
      if (!r.ok) { $(el).innerHTML = `<span class="bad-t">✕ 저장하지 않았습니다 · ${esc(r.message)}</span>`; return; }
      const t = new Date(r.saved_at * 1000).toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      const ch = r.changed || [], names = ch.map((k) => NAMES[k] || k);
      $(el).innerHTML = `<div class="ok-t"><b>✓ 설정을 저장했습니다</b> · ${t}</div>
        <div class="dim">${ch.length ? `바뀐 설정: ${names.slice(0, 6).map(esc).join(", ")}${ch.length > 6 ? ` 외 ${ch.length - 6}개` : ""}` : "바뀐 설정 없음"} ·
        ${r.running ? "실행 중인 작업에는 다음 실행 때 적용됩니다" : "실행 시트에서 실행을 시작하면 이 설정으로 조회합니다"}</div>`;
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
      $("#fmsg").innerHTML = r.ok ? `<div class="ok-t"><b>✓ 데이터 소스 확인</b> · 평가 아이템 ${r.checks.toLocaleString()}개 · 해당 기간 tray ${r.units.toLocaleString()}개</div><div class="dim">${r.seconds}초 걸림 · 저장된 설정 기준</div>`
        : `<span class="bad-t">✕ 데이터 소스 확인 실패 · ${esc(r.message)}</span>`;
      b.disabled = false; b.textContent = "데이터 소스 확인";
    };
    const fx = $("#fx"); if (fx) fx.onclick = () => pressed(fx, "만드는 중…", async () => { try { await api.post("/api/fixtures"); $("#msg").innerHTML = `<span class="ok-t">다시 만들었습니다</span>`; } catch (e) { notify(e.message); } });
  },
};

/* ------------------------------------------------------------ router */
/* Sheets load on their own time, so one that was left can come back with its answer after the next sheet has drawn.
   Every route gets a number: a sheet that finishes (or fails) after a newer one has drawn is not shown, and the
   current sheet is drawn again over whatever the late one left. */
let ROUTE_SEQ = 0, ROUTE_DONE = 0, ROUTE_KEY = null;
async function route() {
  if (TIMER) { clearInterval(TIMER); TIMER = null; }
  closeDrawer();
  $$(".cmodal-bg").forEach((x) => x.remove());
  const tipEl = $("#tooltip"); if (tipEl) tipEl.style.display = "none";      // what it pointed at is about to go
  const [name, ...rest] = (location.hash || "#overview").slice(1).split("?")[0].split("/"), param = rest.join("/");
  if (MOVED[name]) { location.replace(MOVED[name](param ? decodeURIComponent(param) : "")); return; }
  const key = V[name] ? name : "overview";
  if (ROUTE_KEY !== key) { ROUTE_KEY = key; scrollTo(0, 0); }                 // another sheet starts at its top, wherever the last one was left
  const navKey = key === "storage" ? "evidence" : key;   // one menu entry for sharing and storage
  $$("#nav a").forEach((a) => a.classList.toggle("on", a.getAttribute("href") === "#" + navKey));
  $("#title").textContent = TITLES[key];
  $("#subnav").innerHTML = navKey === "evidence" ? `<div class="seg mini"><a class="${key === "evidence" ? "on" : ""}" href="#evidence">근거 패키지</a><a class="${key === "storage" ? "on" : ""}" href="#storage">저장소</a></div>` : "";
  const my = ++ROUTE_SEQ;
  view(eggLoader(LOADING[key], !STATUS));
  let failed = null;
  try { await V[key](param ? decodeURIComponent(param) : undefined); } catch (e) { failed = e; }
  if (my === ROUTE_SEQ) { ROUTE_DONE = my; if (failed) view(`<div class="card"><div class="bad-t">${esc(failed.message)}</div></div>`); return; }
  // a sheet that was left: if the current one had already drawn, this one has just drawn over it
  if (ROUTE_DONE === ROUTE_SEQ) return route();
  if (TIMER && !location.hash.startsWith("#run")) { clearInterval(TIMER); TIMER = null; }     // the run sheet's refresh, started late
}
addEventListener("hashchange", route);
/* the four workflow sections as one life cycle: egg, cracked egg, hatching, chick */
(function sidebarLife() {
  const chick = `<svg class="eggi" width="16" height="18" viewBox="-1.1 -1.3 2.2 2.4" aria-hidden="true"><circle cx="0" cy="0" r=".95" fill="#ffd84d" stroke="#00000026" stroke-width=".07"/><circle cx="-.32" cy="-.15" r=".11" fill="#3b2f2a"/><circle cx=".32" cy="-.15" r=".11" fill="#3b2f2a"/><path d="M-.13,.08L.13,.08L0,.26Z" fill="#ff9a3d"/><path d="M-.08,-.98q.08,-.25 .16,0" fill="none" stroke="#f2b600" stroke-width=".1" stroke-linecap="round"/></svg>`;
  const life = [eggIcon("plain", 19), eggIcon("cracked", 19), eggIcon("chick", 19), chick];
  $$(".navsec b").forEach((b, i) => { if (life[i]) { b.className = "life"; b.innerHTML = life[i]; } });
})();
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
gcMount();
refreshHeader().then(route).then(() => navCount());
setInterval(refreshHeader, 4000);
