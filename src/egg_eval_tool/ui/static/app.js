/* egg_eval_tool local UI. Views depend only on section-6 result tables (fixture or real). */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const api = {
  async get(path) { const r = await fetch(path); const j = await r.json(); if (!r.ok || j.error) throw new Error(j.error || r.statusText); return j; },
  async post(path, body) {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
    const j = await r.json(); if (!r.ok || j.error) throw new Error(j.error || r.statusText); return j;
  },
};
const STATE_LABEL = { running: "실행 중", paused: "일시정지", stopping: "정지 중", stopped: "정지됨", completed: "완료", partial: "부분 완료", failed: "실패" };
const CASE_LABEL = { case1: "CASE1 판정항목", case2: "CASE2 타 등급 판정항목", case3: "CASE3 비판정 신규후보", case1_weak: "CASE1 약함(재검토)" };
let STATUS = null, TIMER = null;
function notify(msg, isErr = true) {
  let t = document.getElementById("toast");
  if (!t) { t = document.createElement("div"); t.id = "toast"; document.body.appendChild(t); }
  t.className = isErr ? "err" : "";
  t.textContent = msg;
  t.style.display = "block";
  clearTimeout(t._h);
  t._h = setTimeout(() => { t.style.display = "none"; }, 5000);
}

function badge(source) {
  if (source === "result") return `<span class="badge result">실제 결과</span>`;
  if (source === "s2") return `<span class="badge s2">S2 실측</span>`;
  return `<span class="badge fixture" title="M2/M3 연산 완료 전까지 고정 결과(fixture)로 표시">Fixture</span>`;
}
function casePill(c) { return c ? `<span class="case-pill ${c}">${esc(CASE_LABEL[c] || c)}</span>` : ""; }
function statusIcon(ok, label) { return `<span class="status-icon ${ok === null ? "neutral" : ok ? "ok" : "bad"}">${ok === null ? "•" : ok ? "✓" : "✕"} ${esc(label)}</span>`; }
function table(cols, rows, opts = {}) {
  if (!rows.length) return `<div class="empty">${opts.empty || "표시할 행이 없습니다."}</div>`;
  const head = cols.map((c) => `<th class="${c.num ? "num" : ""}">${esc(c.label)}</th>`).join("");
  const body = rows.map((r, i) => `<tr class="${opts.onRow ? "click" : ""} ${opts.rowClass ? opts.rowClass(r) : ""}" data-i="${i}">${cols.map((c) =>
    `<td class="${c.num ? "num" : ""}">${c.html ? c.html(r) : esc(c.fmt ? c.fmt(r[c.key], r) : (typeof r[c.key] === "number" ? fmt(r[c.key]) : r[c.key] ?? "-"))}</td>`).join("")}</tr>`).join("");
  return `<div class="tablewrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}
function bindRows(root, rows, fn) { root.querySelectorAll("tr[data-i]").forEach((tr) => tr.addEventListener("click", () => fn(rows[+tr.dataset.i]))); }
function view(html) { $("#view").innerHTML = html; }
function errorView(e) { view(`<div class="card"><h3>오류</h3><div class="msg err">${esc(e.message || e)}</div></div>`); }

/* ------------------------------------------------------------------ header */
async function refreshHeader() {
  try {
    STATUS = await api.get("/api/status");
    const st = STATUS.status || {};
    const state = STATUS.worker_alive ? (st.state || "running") : (st.state || "idle");
    $("#hdr-job").textContent = `job: ${STATUS.job_id}`;
    $("#hdr-version").textContent = `v${STATUS.version} · M1`;
    const chip = $("#hdr-state");
    chip.className = "chip " + (state === "stopping" ? "paused" : state);
    chip.lastElementChild.textContent = STATE_LABEL[state] || (state === "idle" ? "대기" : state);
    $("#hdr-source").outerHTML = `<span id="hdr-source">${STATUS.fixture && STATUS.fixture.basis ? badge("fixture") : ""}</span>`;
  } catch (e) { /* server restarting */ }
}

/* ---------------------------------------------------------------- drawer */
function closeDrawer() { $("#drawer").classList.remove("open"); }
async function openDetail(grade, check) {
  $("#drawer").classList.add("open");
  $("#drawer-body").innerHTML = `<div class="empty">불러오는 중…</div>`;
  try {
    const d = await api.get(`/api/detail?grade=${encodeURIComponent(grade)}&check=${encodeURIComponent(check)}`);
    const m = d.meta || {};
    const kv = [["효과 δ (축소)", m.theta_shrunk], ["lfsr", m.lfsr], ["π (안정성)", m.pi_stability], ["score_A", m.score], ["score_C", m.score_C],
      ["경로", m.path], ["tray 수", m.n_units_present], ["n 합계", m.n_total], ["n_eff 합계", m.n_eff_total], ["τ²", m.tau2], ["I²", m.i2],
      ["마지널 거리(σ)", m.margin_sigma]];
    $("#drawer-body").innerHTML = `<h2>${esc(grade)} × ${esc(check)}</h2>
      <p class="sub">${badge(d.source)} 점수 지표 · 분포와 추이는 ${badge("s2")}</p>
      <div class="kv">${kv.map(([k, v]) => `<div><span>${k}</span>${esc(typeof v === "number" ? fmt(v, 4) : v ?? "-")}</div>`).join("")}</div>
      <div class="card"><h3>분포 비교 (정상 vs ${esc(grade)})</h3><div id="d-hist"></div></div>
      <div class="card"><h3>tray별 효과 추이</h3><div id="d-trend"></div></div>`;
    histCompare($("#d-hist"), d.dist);
    trendChart($("#d-trend"), d.trend);
  } catch (e) { $("#drawer-body").innerHTML = `<div class="msg err">${esc(e.message)}</div>`; }
}

/* ---------------------------------------------------------------- views */
const VIEWS = {
  async overview() {
    const [o, st] = [await api.get("/api/overview"), STATUS || await api.get("/api/status")];
    const s = st.status || {};
    const nsig = o.per_grade.reduce((a, r) => a + (r.n_sig || 0), 0);
    view(`<h2>개요</h2><p class="sub">작업 상태와 결과 요약 ${badge(o.source)}</p>
      <div class="tiles">
        <div class="tile"><div class="k">처리 tray (S2)</div><div class="v">${s.units_done ?? 0} / ${s.units_total ?? "-"}</div><div class="s">실패 ${s.units_failed ?? 0}</div></div>
        <div class="tile"><div class="k">상태</div><div class="v" style="font-size:18px">${esc(STATE_LABEL[s.state] || s.state || "대기")}</div><div class="s">${esc(s.phase || "")}</div></div>
        <div class="tile"><div class="k">분석 등급 수</div><div class="v">${o.grades.length}</div><div class="s">정상 등급 ${esc(o.good_grade)}</div></div>
        <div class="tile"><div class="k">유의 (등급×항목)</div><div class="v">${nsig}</div><div class="s">score_A &gt; 0</div></div>
      </div>
      <div class="row">
        <div class="card"><h3>등급별 요약 ${badge(o.source)}</h3>${table([
          { key: "group_grade", label: "등급" }, { key: "n_sig", label: "유의 항목", num: true },
          { key: "top", label: "최고 score_A", num: true }, { key: "n_first_fail", label: "최초 불합격 수", num: true }],
          o.per_grade.sort((a, b) => (b.n_first_fail || 0) - (a.n_first_fail || 0)), { onRow: true })}</div>
        <div class="card" style="flex:0 1 360px"><h3>목표 (config)</h3>${table([
          { key: "group_grade", label: "등급" }, { key: "type", label: "단위", fmt: (v) => v === "ratio" ? "전체 비율" : "egg당 평균 개수" },
          { key: "value", label: "상한", num: true }], o.targets, { empty: "config에 targets가 없습니다." })}</div>
      </div>`);
    bindRows($("#view"), o.per_grade, (r) => { location.hash = "#grade/" + r.group_grade; });
  },

  async run() {
    const draw = async () => {
      const st = await api.get("/api/status");
      STATUS = st;
      const s = st.status || {};
      const pct = s.units_total ? (100 * (s.units_done || 0) / s.units_total) : 0;
      const stages = Object.entries(s.stages || {});
      const html = `<h2>실행 제어</h2><p class="sub">파이프라인은 별도 프로세스로 실행됩니다. 브라우저를 닫아도 계속 진행됩니다.</p>
        <div class="card"><div class="toolbar">
          <button class="primary" data-cmd="start" ${st.worker_alive ? "disabled" : ""}>시작 / 이어서</button>
          <button data-cmd="pause" ${st.worker_alive ? "" : "disabled"}>일시정지</button>
          <button data-cmd="resume">재개</button>
          <button data-cmd="stop" ${st.worker_alive ? "" : "disabled"}>중지</button>
          <span class="note">제어 상태: ${esc(st.control)} · 작업 프로세스 ${st.worker_alive ? "실행 중" : "없음"}</span></div>
          <div class="progress"><div style="width:${pct.toFixed(1)}%"></div></div>
          <div class="tiles" style="margin-top:12px">
            <div class="tile"><div class="k">S2 진행</div><div class="v">${s.units_done ?? 0} / ${s.units_total ?? "-"}</div><div class="s">${fmt(pct, 1)}%</div></div>
            <div class="tile"><div class="k">worker</div><div class="v">${s.workers ?? "-"}</div><div class="s">메모리 예산 기준 자동</div></div>
            <div class="tile"><div class="k">tray당 평균</div><div class="v">${s.avg_unit_seconds ? fmt(s.avg_unit_seconds, 1) + "s" : "-"}</div><div class="s">조회 ${s.avg_load_seconds ? fmt(s.avg_load_seconds, 1) + "s" : "-"}</div></div>
            <div class="tile"><div class="k">예상 남은 시간</div><div class="v">${s.eta_seconds ? fmt(s.eta_seconds / 60, 1) + "분" : "-"}</div><div class="s">${esc(s.phase || "")}</div></div>
          </div></div>
        <div class="row">
          <div class="card"><h3>단계</h3>${table([{ key: "name", label: "단계" }, { key: "info", label: "내용" }],
            stages.map(([k, v]) => ({ name: k, info: JSON.stringify(v) }))
              .concat([{ name: "S2_unit_association", info: `${s.units_done ?? 0}/${s.units_total ?? "-"} tray` },
                { name: "S3~S8", info: "M2 이후 구현 (현재 결과 화면은 fixture)" }]))}
            ${st.s1 && st.s1.stage_mode ? `<p class="note">단계 모드 추정(S1): ${esc(JSON.stringify(st.s1.stage_mode))} · tray당 피크 메모리 추정 ${fmt(st.s1.unit_peak_gb, 3)} GB</p>` : ""}
            ${(s.errors || []).length ? `<div class="msg err">최근 오류: ${esc(s.errors.map((e) => e.unit + " " + e.error).join(" / "))}</div>` : ""}</div>
          <div class="card"><h3>최근 로그</h3><div class="log">${(st.log || []).slice().reverse().map((l) =>
            `${new Date(l.ts * 1000).toLocaleTimeString()} ${esc(l.event)} ${esc(l.unit || l.stage || "")} ${esc(l.error || "")}`).join("<br>")}</div></div>
        </div>`;
      if (location.hash.startsWith("#run")) {
        view(html);
        document.querySelectorAll("button[data-cmd]").forEach((b) => b.addEventListener("click", async () => {
          b.disabled = true;
          try { await api.post("/api/control", { command: b.dataset.cmd }); } catch (e) { notify(e.message); }
          setTimeout(draw, 600);
        }));
      }
    };
    await draw();
    TIMER = setInterval(() => { if (location.hash.startsWith("#run")) draw().catch(() => {}); }, 2000);
  },

  async config() {
    const c = await api.get("/api/config");
    view(`<h2>설정</h2><p class="sub">${esc(c.path)} · 저장 전에 adapter 로딩과 카탈로그를 검증합니다. 이전 파일은 .bak으로 보관됩니다.</p>
      <div class="card"><textarea class="config" id="cfg">${esc(c.text)}</textarea>
      <div class="toolbar" style="margin-top:8px"><button class="primary" id="save">검증 후 저장</button><button id="fx">fixture 다시 만들기</button></div>
      <div id="cfg-msg" class="msg"></div></div>`);
    $("#save").onclick = async () => {
      const r = await api.post("/api/config", { text: $("#cfg").value }).catch((e) => ({ ok: false, message: e.message }));
      $("#cfg-msg").className = "msg " + (r.ok ? "ok" : "err");
      $("#cfg-msg").textContent = r.ok ? `저장됨 · check ${r.checks}개, tray ${r.units}개 · 백업 ${r.backup}` : r.message;
    };
    $("#fx").onclick = async () => {
      await api.post("/api/fixtures");
      $("#cfg-msg").className = "msg ok"; $("#cfg-msg").textContent = "fixture를 다시 만들었습니다 (현재 S2 결과 기준).";
    };
  },

  async ranking(param) {
    const mode = param === "critical" ? "critical" : "volume";
    const t = await api.get(`/api/table/importance?limit=200&sort=importance_${mode}`);
    const rows = t.rows.filter((r) => r[`importance_${mode}`] > 0);
    view(`<h2>중요도 랭킹</h2><p class="sub">항목별 최종 중요도. 물량 기준 = Σ 등급 점유율 × score_A, 강한 신호 기준 = 등급별 score_A 최대값 ${badge(t.source)}</p>
      <div class="toolbar"><div class="seg"><button data-m="volume" class="${mode === "volume" ? "on" : ""}">물량 기준 (volume)</button><button data-m="critical" class="${mode === "critical" ? "on" : ""}">강한 신호 (critical)</button></div>
      <span class="note">막대나 행을 누르면 상세 분포가 열립니다.</span></div>
      <div class="card"><h3>상위 20</h3><div id="bars"></div></div>
      <div class="card"><h3>전체 (${rows.length})</h3>${table([
        { key: "check_code", label: "평가항목" }, { key: `importance_${mode}`, label: mode === "volume" ? "volume" : "critical", num: true },
        { key: mode === "volume" ? "importance_critical" : "importance_volume", label: mode === "volume" ? "critical" : "volume", num: true },
        { key: "best_grade", label: "최강 등급" }, { key: "case_type", label: "CASE", html: (r) => casePill(r.case_type) }], rows, { onRow: true })}</div>`);
    document.querySelectorAll("[data-m]").forEach((b) => b.onclick = () => { location.hash = "#ranking/" + b.dataset.m; });
    hbar($("#bars"), rows.slice(0, 20).map((r) => ({ label: r.check_code, value: r[`importance_${mode}`], sub: r.best_grade, row: r,
      tip: `${r.check_code}<br>volume ${fmt(r.importance_volume)} · critical ${fmt(r.importance_critical)}<br>최강 등급 ${r.best_grade} · ${CASE_LABEL[r.case_type] || "-"}` })),
    { onClick: (d) => openDetail(d.row.best_grade, d.row.check_code), title: "중요도 상위 20" });
    bindRows($("#view"), rows, (r) => openDetail(r.best_grade, r.check_code));
  },

  async grade(param) {
    const o = await api.get("/api/overview");
    const grade = param || o.grades[0];
    const [mode] = [new URLSearchParams(location.hash.split("?")[1] || "").get("m") || "A"];
    const t = await api.get(`/api/table/meta_assoc?group_grade=${encodeURIComponent(grade)}&limit=300&sort=${mode === "A" ? "score" : "score_C"}`);
    const cases = await api.get(`/api/table/case_table?group_grade=${encodeURIComponent(grade)}&limit=500`);
    const cmap = Object.fromEntries(cases.rows.map((r) => [r.check_code, r.case_type]));
    const key = mode === "A" ? "score" : "score_C";
    const rows = t.rows.filter((r) => r[key] > 0);
    view(`<h2>등급별 분석</h2><p class="sub">A = 등급을 설명하는 항목(score_A), C = 기준선 근처 위험 상승(score_C). 두 랭킹은 섞지 않습니다. ${badge(t.source)}</p>
      <div class="toolbar"><label>등급</label><select id="gsel">${o.grades.map((g) => `<option ${g === grade ? "selected" : ""}>${esc(g)}</option>`).join("")}</select>
      <div class="seg"><button data-m="A" class="${mode === "A" ? "on" : ""}">A 설명력</button><button data-m="C" class="${mode === "C" ? "on" : ""}">C 마지널 위험</button></div></div>
      <div class="card"><h3>${esc(grade)} 상위 항목</h3><div id="bars"></div></div>
      <div class="card"><h3>목록 (${rows.length})</h3>${table([
        { key: "check_code", label: "평가항목" }, { key: key, label: mode === "A" ? "score_A" : "score_C", num: true },
        { key: "theta_shrunk", label: "효과(축소)", num: true }, { key: "lfsr", label: "lfsr", num: true }, { key: "pi_stability", label: "π", num: true },
        { key: "margin_sigma", label: "마지널 거리σ", num: true }, { key: "path", label: "경로" },
        { key: "case", label: "CASE", html: (r) => casePill(cmap[r.check_code]) }], rows, { onRow: true })}</div>`);
    $("#gsel").onchange = (e) => { location.hash = `#grade/${e.target.value}?m=${mode}`; };
    document.querySelectorAll("[data-m]").forEach((b) => b.onclick = () => { location.hash = `#grade/${grade}?m=${b.dataset.m}`; });
    hbar($("#bars"), rows.slice(0, 15).map((r) => ({ label: r.check_code, value: r[key], row: r,
      color: r.theta_shrunk < 0 ? C.s2 : C.s1, tip: `${r.check_code}<br>${key} ${fmt(r[key])}<br>효과(축소) ${fmt(r.theta_shrunk)} (${r.theta_shrunk < 0 ? "등급군이 낮음" : "등급군이 높음"})<br>lfsr ${fmt(r.lfsr)} · π ${fmt(r.pi_stability)}` })),
    { onClick: (d) => openDetail(grade, d.row.check_code) });
    $("#bars").insertAdjacentHTML("afterbegin", legend([{ label: "등급군 값이 높음", color: C.s1 }, { label: "등급군 값이 낮음", color: C.s2 }]));
    bindRows($("#view"), rows, (r) => openDetail(grade, r.check_code));
  },

  async cases(param) {
    const tab = param || "case3";
    const t = await api.get(`/api/table/case_table?limit=2000`);
    const counts = {};
    t.rows.forEach((r) => { counts[r.case_type] = (counts[r.case_type] || 0) + 1; });
    const opp = t.rows.filter((r) => r.opposite_across_grades && r.case_type !== "case1_weak");
    const rows = tab === "opposite" ? opp : t.rows.filter((r) => r.case_type === tab);
    rows.sort((a, b) => (b.score || 0) - (a.score || 0));
    const tabs = ["case3", "case2", "case1", "case1_weak", "opposite"];
    view(`<h2>CASE 분류</h2><p class="sub">CASE1 = 해당 등급의 판정항목, CASE2 = 다른 등급의 판정항목, CASE3 = 어떤 판정에도 쓰이지 않는 항목(신규 기준 후보), CASE1 약함 = 판정항목인데 설명력이 약함(기준 재검토 후보) ${badge(t.source)}</p>
      <div class="toolbar"><div class="seg">${tabs.map((k) => `<button data-t="${k}" class="${k === tab ? "on" : ""}">${k === "opposite" ? "양방향/반대연관" : esc(CASE_LABEL[k])} (${k === "opposite" ? opp.length : counts[k] || 0})</button>`).join("")}</div></div>
      <div class="card">${table([
        { key: "group_grade", label: "등급" }, { key: "check_code", label: "평가항목" }, { key: "case_type", label: "CASE", html: (r) => casePill(r.case_type) },
        { key: "two_sided_dir", label: "방향", fmt: (v) => v === "high" ? "등급군 높음" : v === "low" ? "등급군 낮음" : "-" },
        { key: "opposite_across_grades", label: "등급 간 반대", fmt: (v) => v ? "예" : "" }, { key: "score", label: "score_A", num: true }, { key: "score_C", label: "score_C", num: true }],
      rows, { onRow: true })}</div>`);
    document.querySelectorAll("[data-t]").forEach((b) => b.onclick = () => { location.hash = "#cases/" + b.dataset.t; });
    bindRows($("#view"), rows, (r) => openDetail(r.group_grade, r.check_code));
  },

  async firstfail(param) {
    const t = await api.get(`/api/table/first_fail_share?limit=5000`);
    const grades = [...new Set(t.rows.map((r) => r.group_grade))].sort();
    const grade = param || grades[0];
    const rows = t.rows.filter((r) => r.group_grade === grade).sort((a, b) => b.share - a.share);
    view(`<h2>판정 기여율</h2><p class="sub">등급 하나에 판정항목이 여러 개일 때, 실제로 최초 불합격을 만든 항목의 비율 ${badge(t.source)}</p>
      <div class="toolbar"><label>등급</label><select id="gsel">${grades.map((g) => `<option ${g === grade ? "selected" : ""}>${esc(g)}</option>`).join("")}</select>
      <span class="note">판정항목 ${rows.length}개 · 최초 불합격 ${rows.reduce((a, r) => a + r.n_first_fail, 0).toLocaleString()}건</span></div>
      <div class="card"><div id="bars"></div></div>
      <div class="card">${table([{ key: "gate_check_code", label: "판정항목" }, { key: "n_first_fail", label: "최초 불합격 수", num: true },
        { key: "share", label: "기여율", num: true, fmt: (v) => fmt(v * 100, 1) + "%" }, { key: "trend_slope", label: "추세", num: true }], rows)}</div>`);
    $("#gsel").onchange = (e) => { location.hash = "#firstfail/" + e.target.value; };
    hbar($("#bars"), rows.map((r) => ({ label: r.gate_check_code, value: r.share * 100, sub: `${r.n_first_fail}건`, tip: `${r.gate_check_code}: ${fmt(r.share * 100, 1)}% (${r.n_first_fail}건)` })));
  },

  async proposals() {
    const [p, v] = [await api.get(`/api/table/criteria_proposal?limit=500`), await api.get(`/api/table/validation?limit=5000`)];
    const stab = {};
    v.rows.forEach((r) => { const k = r.group_grade + "|" + r.check_code; (stab[k] = stab[k] || []).push(r.recall); });
    view(`<h2>기준 제안</h2><p class="sub">등급별 상위 CASE1/CASE3 항목에 대한 합격 기준 제안과 시간 구간별 검증 ${badge(p.source)}</p>
      <div class="card">${table([
        { key: "group_grade", label: "등급" }, { key: "check_code", label: "평가항목" }, { key: "direction", label: "방향" },
        { key: "cur", label: "현행 하한/상한", html: (r) => `${fmt(r.cur_lower)} / ${fmt(r.cur_upper)}` },
        { key: "prop", label: "제안 하한/상한", html: (r) => `<b>${fmt(r.prop_lower)} / ${fmt(r.prop_upper)}</b>` },
        { key: "auc", label: "AUC", num: true }, { key: "recall", label: "검출률", num: true }, { key: "false_alarm", label: "과검률", num: true },
        { key: "target", label: "목표" },
        { key: "val", label: "검증 10구간 검출률", html: (r) => { const a = stab[r.group_grade + "|" + r.check_code] || []; return a.length ? `${fmt(Math.min(...a), 2)} ~ ${fmt(Math.max(...a), 2)}` : "-"; } },
        { key: "decision", label: "판단" }], p.rows, { onRow: true })}</div>
      <p class="note">연쇄 재판정에 따른 다른 등급의 변화는 스윗스팟 화면에서 확인합니다.</p>`);
    bindRows($("#view"), p.rows, (r) => openDetail(r.group_grade, r.check_code));
  },

  async sweetspot(param) {
    const o = await api.get("/api/overview");
    let first = await api.post("/api/sweetspot", { scenario_id: param || null, targets: o.targets });
    const sid = first.scenario_id;
    const tradeGrades = [...new Set(first.curves.map((c) => c.grade_code + "|" + c.metric))].filter((k) => !k.startsWith("good_loss"));
    const tmap = Object.fromEntries((o.targets || []).map((t) => [t.group_grade + "|" + t.type, t.value]));
    const info = first.scenario_info || {};
    view(`<h2>스윗스팟 탐색</h2><p class="sub">목표치를 입력하면 모든 목표를 동시에 만족하는 기준선 범위를 찾고, 기준 변경이 다른 등급에 미치는 영향을 보여줍니다. ${badge(first.source)}</p>
      <div class="row">
        <div class="card" style="flex:0 1 480px"><h3>시나리오와 목표</h3>
          <div class="toolbar"><label>시나리오</label><select id="ssel">${first.scenarios.map((s) => `<option value="${esc(s)}" ${s === sid ? "selected" : ""}>${esc(s)}${info[s] ? " · " + esc(info[s].title) : ""}</option>`).join("")}</select></div>
          <div class="note" style="margin-bottom:8px">조정 대상: ${esc(first.checks.join(", "))}</div>
          <div class="target-grid"><b class="note">등급 · 지표</b><b class="note">단위</b><b class="note">상한</b>
          ${tradeGrades.map((k) => { const [g, m] = k.split("|"); return `<span>${esc(g)}</span><span class="note">${m === "ratio" ? "전체 비율" : "egg당 개수"}</span><input data-k="${esc(k)}" type="number" step="any" value="${tmap[k] ?? ""}" placeholder="목표 없음">`; }).join("")}</div>
          <div class="toolbar" style="margin-top:12px"><button class="primary" id="go">탐색</button></div></div>
        <div class="card"><h3>결과</h3><div id="ss-summary"></div></div>
      </div>
      <div class="card"><h3 id="ss-chart-title">목표 대비 곡선</h3><div id="ss-chart"></div></div>
      <div class="card"><h3>등급 간 영향표</h3><div id="ss-impact"></div></div>`);
    const run = async () => {
      const targets = [...document.querySelectorAll("input[data-k]")].filter((i) => i.value !== "").map((i) => {
        const [g, m] = i.dataset.k.split("|"); return { group_grade: g, type: m, value: +i.value };
      });
      const r = await api.post("/api/sweetspot", { scenario_id: $("#ssel").value, targets });
      const conf = r.conflicts.map((p) => `${p[0].group_grade}(${p[0].type}) ↔ ${p[1].group_grade}(${p[1].type})`);
      const region = r.dims === 1 ? r.region.map(([a, b]) => `${fmt(a, 2)} ~ ${fmt(b, 2)}`).join(", ") : (r.bbox ? `t1 ${fmt(r.bbox.t1[0], 2)}~${fmt(r.bbox.t1[1], 2)}, t2 ${fmt(r.bbox.t2[0], 2)}~${fmt(r.bbox.t2[1], 2)} (${r.region.length}개 격자점)` : "-");
      $("#ss-summary").innerHTML = `<div style="margin-bottom:8px">${statusIcon(r.feasible, r.feasible ? "모든 목표 동시 달성 가능" : "동시 달성 불가")}</div>
        <div class="kv"><div><span>실현 가능 범위</span>${esc(r.feasible ? region : "없음")}</div>
        <div><span>${r.feasible ? "권장점" : "최소 위반점"}</span>${esc(Object.entries(r.best).map(([k, v]) => `${k}=${fmt(v, 2)}`).join(", "))}</div>
        <div><span>목표 초과 합</span>${fmt(r.violation_sum, 4)}</div></div>
        ${conf.length ? `<div class="msg err">서로 충돌하는 목표: ${esc(conf.join(" / "))}</div>` : ""}`;
      $("#ss-chart-title").textContent = r.dims === 1 ? "목표 대비 곡선 (1개 항목)" : "실현 가능 영역 (2개 항목)";
      if (r.dims === 1) curves1D($("#ss-chart"), r, targets); else heat2D($("#ss-chart"), r, targets);
      $("#ss-impact").innerHTML = table([
        { key: "grade_code", label: "등급", fmt: (v) => v === "good_loss" ? "정상 손실(과검)" : v }, { key: "metric", label: "지표", fmt: (v) => v === "ratio" ? "비율" : "egg당 개수" },
        { key: "cur_value", label: "현행", num: true, fmt: (v) => fmt(v, 4) }, { key: "new_value", label: "변경 후", num: true, fmt: (v) => fmt(v, 4) },
        { key: "delta", label: "증감", num: true, html: (r) => `${r.delta > 0 ? "▲" : r.delta < 0 ? "▼" : ""} ${fmt(r.delta, 4)}` },
        { key: "target_value", label: "목표", num: true },
        { key: "status", label: "상태", html: (r) => r.status === "none" ? statusIcon(null, "목표 없음") : statusIcon(r.status === "met", r.status === "met" ? "달성" : "초과") },
        { key: "side_effect", label: "이중 효과", html: (r) => r.side_effect ? `<span class="status-icon bad">⚠ 부작용 증가</span>` : "" }],
      r.impact, { rowClass: (row) => row.side_effect ? "warn" : "" });
    };
    $("#go").onclick = () => run().catch((e) => notify(e.message));
    $("#ssel").onchange = (e) => { location.hash = "#sweetspot/" + e.target.value; };
    await run();
  },

  async evidence() {
    const [m, i] = [await api.get(`/api/table/meta_assoc?limit=30&min_score=0.000001`), await api.get(`/api/table/grade_impact?limit=500`)];
    const pids = [...new Set(i.rows.map((r) => r.proposal_id))];
    view(`<h2>근거 패키지</h2><p class="sub">공유용 근거 차트 데이터를 Parquet/JSON으로 내보냅니다. 집계값만 포함하며 element 단위 값은 들어가지 않습니다. ${badge(m.source)}</p>
      <div class="row"><div class="card"><h3>발견 항목 (상위 30)</h3>${table([
        { key: "sel", label: "", html: (r, idx) => `<input type="checkbox" class="fsel" data-g="${esc(r.group_grade)}" data-c="${esc(r.check_code)}" checked>` },
        { key: "group_grade", label: "등급" }, { key: "check_code", label: "평가항목" }, { key: "score", label: "score_A", num: true }], m.rows.slice(0, 30))}</div>
      <div class="card" style="flex:0 1 320px"><h3>기준 제안 시나리오</h3>${pids.map((p) => `<label style="display:block;margin:4px 0"><input type="checkbox" class="psel" value="${esc(p)}" checked> ${esc(p)}</label>`).join("")}
        <div class="toolbar" style="margin-top:12px"><button class="primary" id="exp">내보내기</button></div><div id="exp-msg" class="msg"></div></div></div>`);
    $("#exp").onclick = async () => {
      const findings = [...document.querySelectorAll(".fsel:checked")].map((c) => ({ group_grade: c.dataset.g, check_code: c.dataset.c }));
      const proposals = [...document.querySelectorAll(".psel:checked")].map((c) => c.value);
      try {
        const r = await api.post("/api/evidence", { findings, proposals });
        $("#exp-msg").className = "msg ok"; $("#exp-msg").innerHTML = `완료: ${esc(r.dir)}<br>발견 ${r.findings.length}건, 시나리오 ${r.proposals.length}건`;
      } catch (e) { $("#exp-msg").className = "msg err"; $("#exp-msg").textContent = e.message; }
    };
  },

  async storage() {
    const s = await api.get("/api/storage");
    const GB = 1e9, tot = s.total / GB;
    const names = { state_units: "unit 결과 (S2)", state_other: "상태·로그", results: "결과 테이블", fixtures: "fixture", evidence: "근거 패키지" };
    const lvl = tot > s.max_gb * 0.9 ? [false, "상한 근접"] : tot > s.target_gb ? [null, "목표 초과"] : [true, "정상 범위"];
    view(`<h2>저장소</h2><p class="sub">목표 ${s.target_gb} GB · 상한 ${s.max_gb} GB (spec 9.3)</p>
      <div class="card"><h3>사용량 ${statusIcon(lvl[0], lvl[1])}</h3>
        <div class="bar-meter"><div style="width:${Math.min(100, (tot / s.max_gb) * 100)}%"></div><span class="mark" style="left:${(s.target_gb / s.max_gb) * 100}%"></span></div>
        <p class="note">${fmt(tot, 4)} GB 사용 · 검은 선 = 목표(${s.target_gb} GB), 막대 끝 = 상한(${s.max_gb} GB) · 디스크 여유 ${fmt(s.disk_free / GB, 1)} GB</p>
        ${table([{ key: "k", label: "구성" }, { key: "v", label: "크기 (MB)", num: true }], Object.entries(s.parts).map(([k, v]) => ({ k: names[k] || k, v: v / 1e6 })))}
        <p class="note">주 단위 병합·보존 정책·자동 정리는 M4에서 연결됩니다.</p></div>`);
  },
};

/* --------------------------------------------------------------- router */
async function route() {
  if (TIMER) { clearInterval(TIMER); TIMER = null; }
  closeDrawer();
  const h = (location.hash || "#overview").slice(1).split("?")[0];
  const [name, param] = h.split("/");
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("active", a.getAttribute("href") === "#" + name));
  const fn = VIEWS[name] || VIEWS.overview;
  view(`<div class="empty">불러오는 중…</div>`);
  try { await fn(param ? decodeURIComponent(param) : undefined); } catch (e) { errorView(e); }
}
window.addEventListener("hashchange", route);
refreshHeader().then(route);
setInterval(refreshHeader, 4000);
