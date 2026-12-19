/* Signal screens: the summary, the signal explorer (one list, three ways to look at it) and
   the evidence panel. Everything here reads result tables only. */
"use strict";

const SIG = { pivot: "check", on: new Set(["case3", "case2"]), onG: new Set(["case3", "case2", "case1"]), dir: "", marg: false,
  sort: "score", more: {}, sel: null, grade: "", ff: "", t: null, ov: null };
const SPLIT_MIN = 1180;           // narrower windows open the evidence as a drawer instead of side by side
const DISTC = new Map();          // key -> distribution | null, for the row previews
let DIST_GEN = null, SPARK_T = null, SPARK_IO = null;
const SPARK_Q = new Set();
/* classification groups in reading order: what is new first, what is expected or set aside last */
const CLS = [
  ["case3", "신규 아이템", "어느 등급의 판정 아이템도 아닌데 유의 — 새 기준 후보"],
  ["case2", "타 아이템", "다른 등급의 판정 아이템인데 이 등급과도 관련"],
  ["case1", "판정 아이템", "그 등급을 가르는 아이템이라 유의한 것이 당연"],
  ["case1_weak", "재검토", "판정 아이템인데 유의하지 않음"],
  ["screened", "가비지 후보", "유의하지만 찾으려는 신호가 아니라고 판정해 순위에서 뺌"]];
const SORTS = {
  score: ["종합 점수", (r) => (r.case_type === "screened" ? r.score_raw : r.score) || 0],
  strength: ["세기", (r) => Math.abs(r.theta_shrunk || 0)],
  margin: ["마지널 위험", (r) => r.score_C || 0],
  volume: ["물량", (r) => r.importance_volume || 0] };
/* a signal seen only in the grid-mates has its size and direction there, not in the grade's own elements */
const viaGrid = (r) => r.signal_via === "grid" && r.grid_theta != null;
const sth = (r) => (viaGrid(r) ? r.grid_theta : r.theta_shrunk);
const isUp = (r) => (sth(r) != null ? sth(r) >= 0 : r.two_sided_dir !== "low");
const sigSay = (r) => `${viaGrid(r) ? "같은 그리드의 good 원소가 " : ""}${STRENGTH_ADV[strengthOf(sth(r))]} ${isUp(r) ? "높음" : "낮음"}`;
const sel = (k) => (window.CSS && CSS.escape ? CSS.escape(k) : k.replace(/["\\]/g, "\\$&"));

async function loadSignals() {
  const t = await api.get("/api/signals");
  if (!t._rows) {
    const c = t.columns;
    t._rows = t.rows.map((a) => { const r = {}; c.forEach((k, i) => { r[k] = a[i]; }); r.key = r.group_grade + "|" + r.check_code; return r; });
    t._by = new Map(t._rows.map((r) => [r.key, r]));
  }
  const gen = ((STATUS && STATUS.results && STATUS.results.generated) || 0) + "|" + t.source;
  if (DIST_GEN !== gen) { DISTC.clear(); DIST_GEN = gen; }
  return t;
}

/* ---------- row previews: fetched in small batches as rows scroll into view ---------- */
function sparkWant(keys) {
  keys.forEach((k) => { if (DISTC.has(k)) sparkPaint(k); else SPARK_Q.add(k); });
  if (SPARK_Q.size && !SPARK_T) SPARK_T = setTimeout(sparkFlush, 40);
}
async function sparkFlush() {
  const ks = [...SPARK_Q].slice(0, 40);
  ks.forEach((k) => SPARK_Q.delete(k));
  try {
    const r = await api.get(`/api/evidence_items?cached=1&keys=${encodeURIComponent(ks.join(","))}`);
    r.items.forEach((it) => DISTC.set(it.key, it.dist || null));
  } catch (e) { /* previews are optional */ }
  ks.forEach((k) => { if (!DISTC.has(k)) DISTC.set(k, null); sparkPaint(k); });
  SPARK_T = SPARK_Q.size ? setTimeout(sparkFlush, 10) : null;
}
function sparkPaint(k) {
  const d = DISTC.get(k);
  document.querySelectorAll(`[data-spark="${sel(k)}"]`).forEach((el) => {
    el.classList.remove("wait");
    el.innerHTML = d ? miniDist(d, +el.dataset.w, +el.dataset.h, { label: el.dataset.lab === "1", stroke: el.dataset.lab === "1" ? 1.8 : 1.5 }) : `<span class="dim">–</span>`;
  });
  document.querySelectorAll(`[data-mg="${sel(k)}"]`).forEach((el) => {
    const t = distPosText(distPos(d, +el.dataset.th));
    el.innerHTML = `<b class="${t.cls}">${t.main}</b>${el.dataset.sub !== "0" && t.sub ? `<small>${t.sub}</small>` : ""}`;
  });
}
function sparkWatch(root) {
  if (SPARK_IO) SPARK_IO.disconnect();
  const els = root.querySelectorAll("[data-spark]");
  if (!("IntersectionObserver" in window)) { sparkWant([...els].map((e) => e.dataset.spark)); return; }
  SPARK_IO = new IntersectionObserver((es) => {
    const ks = [];
    es.forEach((e) => { if (e.isIntersecting) { ks.push(e.target.dataset.spark); SPARK_IO.unobserve(e.target); } });
    if (ks.length) sparkWant(ks);
  }, { rootMargin: "240px" });
  els.forEach((el) => SPARK_IO.observe(el));
}
const sparkSlot = (r, w, h, lab) => (r.cached
  ? `<span class="spk wait" data-spark="${esc(r.key)}" data-w="${w}" data-h="${h}"${lab ? ' data-lab="1"' : ""} style="width:${w}px;height:${h}px"></span>`
  : `<span class="spk none"${tip("미리보기는 점수 상위 아이템만 준비됩니다 · 눌러서 분포를 확인하세요")}>–</span>`);
function contCell(r, size = 22) {
  const c = contOf(r);
  return `<span class="cont${c.bad ? " bad" : ""}"${c.none ? tip("맵 통계 없음 · 좌표 컬럼이 없거나 이 판정 이전에 처리한 tray") : ""}>${mapGlyph(c.kind, size)}<em>${c.name}</em></span>`;
}

/* ---------- signal explorer ---------- */
/* one pair, one line: # · item · distribution · direction and strength · grade · capture/burden · distance · place · periods · verdict */
const SIG_COLS = "24px minmax(150px,1.3fr) 180px 118px 84px 124px 122px 86px 96px 56px";
/* the monitoring definition of a pair, when one was computed (the best candidates of every grade) */
const monOf = (key) => ((MON.data && MON.data.rows) || []).find((x) => mkey(x) === key);
const sigHl = (name) => { let h = wrapName(name); (SIG.q || "").toLowerCase().split(/\s+/).filter((w) => w.length > 1).forEach((w) => { const i = name.toLowerCase().indexOf(w); if (i >= 0 && !/[<>&]/.test(w)) h = h.replace(new RegExp(w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").split("_").join("_(?:<wbr>)?"), "i"), (m) => `<mark>${m}</mark>`); }); return h; };
function sigRow(r, i, compact, gp, fold) {
  const k = esc(r.key), st = strengthOf(sth(r)), on = SIG.sel === r.key ? " on" : "";
  if (compact) return `<div class="srow c${on}" data-k="${k}">${sparkSlot(r, 112, 30)}<div class="snm"><b>${wrapName(r.check_code)}</b><small>${gname(r.group_grade)}</small></div><span>${seg5(st)}</span></div>`;
  const mr = monOf(r.key), dc = ((MON.data && MON.data.decisions) || {})[r.key], up = isUp(r);
  const cap = mr && mr.capture != null ? (mr.unit === "grid" ? mr.g_capture : mr.capture) : null, bur = cap != null ? (mr.unit === "grid" ? mr.g_burden : mr.burden) : null;
  const fam = (fold && fold.n) || 0;
  return `<div class="srow one${on}${fold && fold.kid ? " kid" : ""}" data-k="${k}" style="grid-template-columns:${SIG_COLS}"><span class="no">${i + 1}</span>
    <div class="snm2"><b><span>${sigHl(r.check_code).replace(/_/g, "_<wbr>")}</span>${gp(r.check_code)}${viaGrid(r) ? `<span class="tag side gtag"${tip("fail 원소 자신이 아니라, 그 등급이 나온 그리드의 good 원소에서 보이는 신호")}>그리드</span>` : ""}</b>
      ${fam ? `<a class="sfam" data-fam="${k}"${tip("이름 앞 토큰이 같고 잡는 egg도 겹치는 아이템입니다(모니터링 정의와 같은 규칙). 누르면 펼칩니다")}>${fold.open ? "▾" : "▸"} 같은 계열 외 ${fam}개</a>` : ""}</div>
    ${sparkSlot(r, 180, 36)}
    <span class="sds"${tip(`${sigSay(r)}${r.opposite_across_grades ? "<br>다른 등급에서는 반대 방향입니다" : ""}`)}><b class="${up ? "up" : "dn"}">${up ? "▲ 높음" : "▼ 낮음"}</b>${seg5(st)}<small>${STRENGTH[st]}${r.opposite_across_grades ? " · 등급 간 반대" : ""}</small></span>
    <span>${gname(r.group_grade)}</span>
    ${cap != null ? `<span class="scb2"${tip(`모니터링 정의의 기본값으로 잰 값 (egg 단위${mr.unit === "grid" ? " · 가장 나쁜 그리드" : ""})<br>등급 나온 egg 중 <b>${mpc(cap)}</b> 주의 (Warning) · 그 외 egg 중 <b>${mpc(bur)}</b> 주의 (부담)`)}><em>${mpc(cap)}</em><i class="w" style="width:${Math.max(1, cap * 100).toFixed(1)}%"></i><em>${mpc(bur)}</em><i class="o" style="width:${Math.max(1, bur * 100).toFixed(1)}%"></i></span>` : `<span class="dim"${tip(mr ? "이 쌍은 기본 정의가 나오지 않았습니다" : "등급별 상위 후보에만 계산됩니다")}>–</span>`}
    <span class="mg" data-mg="${k}" data-th="${sth(r) || 0}">${r.cached ? "" : `<span class="dim">–</span>`}</span>${contCell(r)}<span>${piDots(r.pi_stability)}</span>
    <span>${dc ? statBadge(dc.status) : mr && mr.similar_to ? `<span class="tag tsim"${tip(`기존 판정 아이템 ${esc(mr.similar_to)}와 이름이 닮음`)}>유사</span>` : ""}</span></div>`;
}
/* rows the monitoring definitions folded under their family's representative stay folded here too, unless searched for or opened */
function sigFold(a, searching) {
  const keys = new Set(a.map((r) => r.key)), kids = new Map(), info = new Map();
  if (searching) return { show: a, info };
  SIG.famOpen = SIG.famOpen || new Set();
  a.forEach((r) => {
    const mr = monOf(r.key);
    if (!mr || !mr.family_of) return;
    const rep = r.group_grade + "|" + mr.family_of;
    if (keys.has(rep)) { if (!kids.has(rep)) kids.set(rep, []); kids.get(rep).push(r.key); }
  });
  const hidden = new Set();
  kids.forEach((ks, rep) => {
    const open = SIG.famOpen.has(rep) || ks.includes(SIG.sel);
    info.set(rep, { n: ks.length, open });
    ks.forEach((k) => { if (open) info.set(k, { kid: true }); else hidden.add(k); });
  });
  return { show: a.filter((r) => !hidden.has(r.key)), info };
}
function pivotSeg(pivot) {
  return `<div class="seg pivot">${[["check", "아이템별"], ["grade", "등급별"], ["fail", "불합격 원인"]].map(([k, n]) => `<button data-p="${k}" class="${k === pivot ? "on" : ""}">${n}</button>`).join("")}</div>`;
}
function bindPivot(root) {
  root.querySelectorAll("[data-p]").forEach((b) => b.onclick = () => {
    const p = b.dataset.p, g = p === "grade" ? SIG.grade : p === "fail" ? SIG.ff : "";
    SIG.sel = null; location.hash = "#signals/" + p + (g ? "/" + encodeURIComponent(g) : "");
  });
}
async function viewSignals() {
  const parts = location.hash.slice(1).split("?"), seg = parts[0].split("/"), q = new URLSearchParams(parts[1] || "");
  const pivot = ["check", "grade", "fail"].includes(seg[1]) ? seg[1] : "check";
  if (pivot !== SIG.pivot) SIG.sel = null;
  SIG.pivot = pivot;
  if (seg[2]) { if (pivot === "grade") SIG.grade = decodeURIComponent(seg[2]); else if (pivot === "fail") SIG.ff = decodeURIComponent(seg[2]); }
  if (q.get("c")) { const want = q.get("c").split(",").filter((k) => CLS.some((c) => c[0] === k)); if (want.length) { SIG.on = new Set(want); SIG.sel = null; } }
  if (q.get("sel")) SIG.sel = q.get("sel");
  if (pivot === "fail") return sigFail();
  const [t, ov] = await Promise.all([loadSignals(), api.get("/api/overview"), loadMonitor().catch(() => null)]);
  setSource(t.source);
  SIG.t = t; SIG.ov = ov;
  drawSignals();
}
function drawSignals() {
  const t = SIG.t, ov = SIG.ov, pivot = SIG.pivot, on = pivot === "grade" ? SIG.onG : SIG.on;
  const gp = gatePill(ov.gate_grade || {});
  const grades = ov.per_grade.slice().sort((a, b) => (b.n_first_fail || 0) - (a.n_first_fail || 0));
  if (pivot === "grade" && !grades.some((g) => g.group_grade === SIG.grade)) SIG.grade = grades[0] ? grades[0].group_grade : "";
  let rows = pivot === "grade" ? t._rows.filter((r) => r.group_grade === SIG.grade) : t._rows;
  const words = (SIG.q || "").toLowerCase().split(/\s+/).filter(Boolean), nAll = rows.length;
  if (words.length) rows = rows.filter((r) => { const h = (r.check_code + " " + r.group_grade).toLowerCase(); return words.every((w) => h.includes(w)); });
  const cnt = {}; rows.forEach((r) => { cnt[r.case_type] = (cnt[r.case_type] || 0) + 1; });
  if (SIG.dir) rows = rows.filter((r) => (isUp(r) ? "high" : "low") === SIG.dir);
  if (SIG.marg) rows = rows.filter((r) => r.score_C > 0);
  const sv = SORTS[SIG.sort][1], by = {};
  rows.forEach((r) => { (by[r.case_type] = by[r.case_type] || []).push(r); });
  Object.values(by).forEach((a) => a.sort((x, y) => sv(y) - sv(x)));
  const filtered = !!(SIG.dir || SIG.marg || words.length);
  if (SIG.sel && !(t._by.has(SIG.sel) && rows.some((r) => r.key === SIG.sel && on.has(r.case_type)))) SIG.sel = null;
  const split = !!SIG.sel && innerWidth >= SPLIT_MIN;
  const reasons = () => { const rc = {}; (by.screened || []).forEach((r) => { rc[r.screen] = (rc[r.screen] || 0) + 1; }); return Object.keys(SCREEN).filter((k) => rc[k]).map((k) => `${SCREEN[k][0]} ${rc[k]}`).join(" · "); };
  let no = 0;
  const group = ([k, name, desc]) => {
    const a = by[k] || [];
    if (!on.has(k)) return a.length ? `<button class="sfold ${k}" data-open="${k}">▸ <b>${name} ${a.length.toLocaleString()}쌍</b><span>${split ? "접어 둠" : `${k === "screened" ? reasons() + " — 순위에서 뺌" : desc} · 접어 둠`}</span></button>` : "";
    if (!a.length) return filtered && cnt[k] ? `<div class="sgrp"><div class="sgh">${caseTag(k)}<small>조건에 맞는 아이템이 없습니다</small></div></div>` : "";
    const F = sigFold(a, !!words.length || split), lim = SIG.more[k] || 100, show = F.show.slice(0, lim), folded = a.length - F.show.length;
    return `<div class="sgrp"><div class="sgh">${caseTag(k)}${split ? "" : `<small>${desc}</small>`}<span class="sp"></span><small class="mono">${a.length.toLocaleString()}쌍${folded ? ` · 같은 계열 ${folded}쌍 접음` : ""}</small></div>
      ${show.map((r) => sigRow(r, no++, split, gp, F.info.get(r.key))).join("")}${F.show.length > lim ? `<button class="btn sm smore" data-more="${k}">${(F.show.length - lim).toLocaleString()}쌍 더 보기</button>` : ""}</div>`;
  };
  const body = CLS.map(group).join("") || `<div class="empty">표시할 신호가 없습니다</div>`;
  const chips = CLS.filter(([k]) => cnt[k]).map(([k, name]) => `<button class="fchip ${k}${on.has(k) ? " on" : ""}" data-c="${k}">${name}<b>${cnt[k].toLocaleString()}</b></button>`).join("");
  const gItems = grades.map((x) => ({ g: x.group_grade, n: x.n_sig, ff: x.n_first_fail || 0 }));
  const bar = `${pivot === "grade" ? gradePicker(gItems, SIG.grade, null, { label: (x) => `유의 아이템 ${x.n} · 불합격 ${x.ff.toLocaleString()}` }) : ""}
    <div class="sigsearch"><input id="sigq" class="mgq" placeholder="아이템 · 등급 검색 — 일부만 입력, 띄어 쓰면 모두 포함" value="${esc(SIG.q || "")}">${words.length ? `<small>${rows.length.toLocaleString()}쌍 일치 (전체 ${nAll.toLocaleString()}쌍) · <a class="lnk" id="sigqx">지우기</a></small>` : ""}</div>
    <div class="bar sigbar">${pivotSeg(pivot)}${chips}
      <div class="seg mini">${[["", "방향 전체"], ["high", "높음 ▲"], ["low", "낮음 ▼"]].map(([k, n]) => `<button data-d="${k}" class="${SIG.dir === k ? "on" : ""}">${n}</button>`).join("")}</div>
      <button class="fchip${SIG.marg ? " on" : ""}" data-marg${tip("마지널 위험(마지널 점수)이 있는 쌍만 · 판정 기준 안쪽 마지널 구간에 fail 원소가 몰려 있는 아이템")}>마지널 구간만</button>
      <span class="sp"></span><label class="ssort">정렬<select data-sort>${Object.entries(SORTS).map(([k, v]) => `<option value="${k}"${SIG.sort === k ? " selected" : ""}>${v[0]}</option>`).join("")}</select></label></div>`;
  const head = `<div class="sh" style="grid-template-columns:${SIG_COLS}"><span>#</span><span>평가 아이템</span><span>분포 (good vs fail)</span><span>${term("방향 · 세기", "효과 δ")}</span><span>등급</span>
    <span${tip("모니터링 정의의 기본값으로 잰 값입니다(egg 단위).<br><b>Warning</b> 등급 나온 egg 중 주의 / <b>부담</b> 그 외 egg 중 주의<br>Warning이 길고 부담이 짧을수록 좋습니다. 등급별 상위 후보에만 계산됩니다")} class="term">Warning / 부담</span>
    <span${tip("fail 원소 중앙값이 판정 기준에서 얼마나 떨어져 있는지 (good 원소 σ 단위)")} class="term">판정 기준과 거리</span><span${tip("값이 분포와 이어지면 위치와 상관없이 마지널입니다.<br><b>영역형</b> 맵에서 한 영역으로 모임 (더 명확)<br><b>산발형</b> 맵 전체에 무작위로 흩어짐<br>그림은 유형을 나타내는 기호입니다")} class="term">위치 유형</span><span>${term("기간 일관성", "안정성 π")}</span><span>판단</span></div>`;
  const key = `<div class="skey"><span><i class="ln" style="background:${C.teal}"></i>good</span><span><i class="ln" style="background:${C.coral}"></i>fail</span><span><i class="ln" style="background:${C.amberHi}"></i>판정 기준</span><span><i style="background:${C.margin}"></i>마지널 구간</span>
    <span class="gk">${mapGlyph("smooth", 16)}영역형 ${mapGlyph("scatter", 16)}산발형 ${mapGlyph("step", 16)}계단형 ${mapGlyph("binary", 16)}급격한 이상치 · 0/1형</span><span class="sp"></span><span class="dim">행을 누르면 근거 · <kbd>↑</kbd><kbd>↓</kbd> 이동</span></div>`;
  const keep = $(".slist") ? $(".slist").scrollTop : 0;
  view(split
    ? `${bar}<div class="sigsplit"><div class="card slist">${body}<div class="skb"><kbd>↑</kbd><kbd>↓</kbd> 다음 아이템 <kbd>Esc</kbd> 목록만 보기</div></div><div class="card sdetail" id="sigdetail"></div></div>`
    : `${bar}<div class="card slist full">${head}${body}${key}</div>`);
  const root = $("#view");
  bindPivot(root);
  if (pivot === "grade") bindGradePicker(root, gItems, (x) => "#signals/grade/" + encodeURIComponent(x));
  const toggle = (k) => { if (on.has(k)) on.delete(k); else on.add(k); drawSignals(); };
  $$("[data-c]", root).forEach((b) => b.onclick = () => toggle(b.dataset.c));
  $$("[data-open]", root).forEach((b) => b.onclick = () => toggle(b.dataset.open));
  $$("[data-more]", root).forEach((b) => b.onclick = () => { SIG.more[b.dataset.more] = (SIG.more[b.dataset.more] || 100) + 200; drawSignals(); });
  $$("[data-d]", root).forEach((b) => b.onclick = () => { SIG.dir = b.dataset.d; drawSignals(); });
  const qi = $("#sigq");
  if (qi) {
    qi.oninput = () => { clearTimeout(SIG.qt); SIG.qt = setTimeout(() => { SIG.q = qi.value; SIG.more = {}; drawSignals(); const n = $("#sigq"); if (n) { n.focus(); n.setSelectionRange(n.value.length, n.value.length); } }, 220); };
    const x = $("#sigqx"); if (x) x.onclick = () => { SIG.q = ""; drawSignals(); };
  }
  $("[data-marg]", root).onclick = () => { SIG.marg = !SIG.marg; drawSignals(); };
  $("[data-sort]", root).onchange = (e) => { SIG.sort = e.target.value; drawSignals(); };
  $$(".srow", root).forEach((el) => el.onclick = () => sigSelect(el.dataset.k));
  $$(".sfam", root).forEach((el) => el.onclick = (e) => { e.stopPropagation(); const f = el.dataset.fam; SIG.famOpen.has(f) ? SIG.famOpen.delete(f) : SIG.famOpen.add(f); drawSignals(); });
  sparkWatch(root);
  if (split) {
    const r = t._by.get(SIG.sel), cur = $(".srow.on", root);
    $(".slist").scrollTop = keep;
    if (cur) cur.scrollIntoView({ block: "nearest" });
    renderDetail($("#sigdetail"), r.group_grade, r.check_code, { panel: true });
  }
}
function sigSelect(key) {
  const r = SIG.t && SIG.t._by.get(key);
  if (!r) return;
  if (innerWidth < SPLIT_MIN) { openDetail(r.group_grade, r.check_code); return; }
  const had = SIG.sel && $("#sigdetail");
  SIG.sel = key;
  if (!had) { drawSignals(); return; }
  $$(".srow").forEach((el) => el.classList.toggle("on", el.dataset.k === key));
  renderDetail($("#sigdetail"), r.group_grade, r.check_code, { panel: true });
}
function sigNav(step) {
  const rows = $$(".srow"), i = rows.findIndex((el) => el.dataset.k === SIG.sel), nx = rows[i + step];
  if (!nx) return;
  sigSelect(nx.dataset.k);
  nx.scrollIntoView({ block: "nearest" });
}
function sigClose() { SIG.sel = null; if (SIG.t && $("#sigdetail")) drawSignals(); }
addEventListener("keydown", (e) => {
  if (!SIG.sel || !$("#sigdetail") || /INPUT|SELECT|TEXTAREA/.test((document.activeElement || {}).tagName || "")) return;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); sigNav(e.key === "ArrowDown" ? 1 : -1); }
  else if (e.key === "Escape" && !$("#drawer").classList.contains("open")) sigClose();
});

/* which gate checks account for a grade's rejects */
async function sigFail() {
  const t = await api.get(`/api/table/first_fail_share?limit=100000`);
  setSource(t.source);
  const tot = {}; t.rows.forEach((r) => { tot[r.group_grade] = (tot[r.group_grade] || 0) + r.n_first_fail; });
  const grades = Object.keys(tot).sort((a, b) => tot[b] - tot[a]);
  const g = tot[SIG.ff] != null ? SIG.ff : grades[0];
  SIG.ff = g || "";
  const rows = t.rows.filter((r) => r.group_grade === g).sort((a, b) => b.share - a.share);
  const gItems = grades.map((x) => ({ g: x, n: tot[x] }));
  view(`${gradePicker(gItems, g, null, { count: (x) => x.n.toLocaleString(), label: (x) => `불합격 ${x.n.toLocaleString()}` })}
    <div class="bar sigbar">${pivotSeg("fail")}<span class="dim">등급마다 어느 판정 아이템에서 처음 불합격했는지</span></div>
    <div class="card"><h3>${g ? gname(g) : ""}<span class="sp"></span><small>판정 아이템 ${rows.length} · 불합격 ${(tot[g] || 0).toLocaleString()}</small></h3>
    ${list(rows, [{ w: "minmax(120px,1fr)", h: "판정 아이템", html: (r) => `<span class="nm">${wrapName(r.gate_check_code)}</span>` }, { w: "90px", h: "건수", r: 1, cls: "num", html: (r) => `<span class="dim">${r.n_first_fail.toLocaleString()}</span>` },
      { w: "80px", h: term("기여율"), r: 1, cls: "num", html: (r) => pct(r.share) },
      { w: "96px", h: term("주별 추세"), r: 1, html: (r) => trendTag(r) }], { fill: (r) => r.share, color: () => "var(--s3-bg)" })}</div>`);
  bindPivot($("#view"));
  bindGradePicker($("#view"), gItems, (x) => "#signals/fail/" + encodeURIComponent(x));
  bindList($("#view"), rows, (r) => openDetail(g, r.gate_check_code));
}

/* ---------- evidence: one sentence, four gauges, the chart; numbers on request ---------- */
function closeDrawer() { $("#drawer").classList.remove("open"); $("#scrim").classList.remove("on"); }
async function openDetail(grade, check) {
  $("#drawer").classList.add("open"); $("#scrim").classList.add("on");
  await renderDetail($("#drawer-body"), grade, check);
}
function verdictOf(grade, m, ctype, gate, cont) {
  const grid = m.signal_via === "grid" && m.grid_theta != null;
  const th = grid ? m.grid_theta : m.theta_shrunk, st = strengthOf(th), up = th == null || th >= 0, sig = m.score > 0;
  const screened = !!(m.screen && SCREEN[m.screen] && !m.known_here && !sig && m.score_raw > 0);
  const big = grid
    ? `${esc(grade)}가 나온 그리드의 good 원소는 이 아이템 값이 같은 egg의 다른 그리드보다 <em class="${up ? "" : "lo"}">${STRENGTH_ADV[st]} ${up ? "높습니다" : "낮습니다"}</em>`
    : sig || screened
    ? `${esc(grade)} 원소는 이 아이템 값이 good 원소보다 <em class="${up ? "" : "lo"}">${STRENGTH_ADV[st]} ${up ? "높습니다" : "낮습니다"}</em>`
    : `${esc(grade)} 원소와 good 원소 사이에 <em class="mute">뚜렷한 차이가 확인되지 않았습니다</em>`;
  const badge = screened ? ["warn", "가비지 후보", SCREEN[m.screen][0] + " · 순위에서 뺌"]
    : !sig ? ["mute", "유의하지 않음", "순위에 없음"]
      : ctype === "case3" ? ["ok", "볼 만한 신규 아이템", "판정 아이템이 아닌데 유의"]
        : ctype === "case2" ? ["s3", "타 아이템", `${gate ? esc(gate) + "의 판정 아이템 · " : ""}이 등급과도 관련`]
          : ["mute", "이미 아는 신호", "이 등급의 판정 아이템"];
  const pts = [];
  if (grid) pts.push(["ok", `그리드 신호: ${esc(grade)} 원소 자신은 차이가 없고 같은 그리드의 good 원소에서 보임 · tray ${fmt(m.grid_trays, 0)}개 중 ${fmt((m.grid_sign || 0) * 100, 0)}%가 같은 방향`]);
  else if (m.grid_score > 0) pts.push(["ok", "같은 그리드의 good 원소도 같은 쪽으로 쏠림"]);
  if (grid && !(m.n_total > 0)) pts.push(["na", `${esc(grade)} 원소는 이 아이템에서 측정되지 않음 · 아래 분포에는 good 원소만 나옵니다`]);
  if (m.pi_stability != null && !grid) pts.push([m.pi_stability >= 0.7 ? "ok" : "warn", `기간 블록의 ${fmt(m.pi_stability * 100, 0)}%에서 같은 방향`]);
  if (cont.none) pts.push(["na", "맵 통계 없음"]);
  else if (!cont.bad) pts.push(["ok", cont.pos === "region" ? "맵에서 한 영역으로 모임 (영역형)" : "위치는 무작위, 값은 분포와 이어짐 (산발형)"]);
  if (m.screen && SCREEN[m.screen]) pts.push(["warn", `${SCREEN[m.screen][0]}: ${SCREEN[m.screen][1]}${m.known_here ? " (판정 아이템이라 순위는 유지)" : ""}`]);
  else if (m.screen_basis) pts.push(["ok", "가비지 판정 통과"]);
  return { big, badge, pts };
}
async function renderDetail(el, grade, check, opts = {}) {
  gcFocus(grade);
  const tok = (el._tok = (el._tok || 0) + 1);
  el.innerHTML = `<div class="empty loading"><span class="spin"></span>불러오는 중…</div>`;
  try {
    const [d, t, ov] = await Promise.all([
      api.get(`/api/detail?grade=${encodeURIComponent(grade)}&check=${encodeURIComponent(check)}`),
      loadSignals().catch(() => null), api.get("/api/overview").catch(() => ({}))]);
    if (el._tok !== tok) return;   // a newer selection replaced this one
    const m = d.meta || {}, key = grade + "|" + check, row = t && t._by.get(key), ctype = row && row.case_type;
    if (d.dist) { DISTC.set(key, d.dist); sparkPaint(key); }
    { // the rows below the one opened are the likely next: have their data at hand
      const rs = $$(".slist .srow"), at = rs.findIndex((x) => x.dataset.k === key);
      if (at >= 0) prefetch(rs.slice(at + 1, at + 3).map((x) => { const i = x.dataset.k.indexOf("|"); return `/api/detail?grade=${encodeURIComponent(x.dataset.k.slice(0, i))}&check=${encodeURIComponent(x.dataset.k.slice(i + 1))}`; }));
    }
    const th = m.theta_shrunk, a = Math.abs(th || 0), st = strengthOf(th), up = th == null || th >= 0;
    const T = ((STATUS && STATUS.results && STATUS.results.screen) || {}).thresholds || {};
    const minEff = T.min_effect ?? 0.05, retMin = T.retention_min ?? 0.5;
    const cont = contOf(m), pos = distPos(d.dist, th || 0), pt = distPosText(pos);
    const V = verdictOf(grade, m, ctype, (ov.gate_grade || {})[check], cont);
    const col = up ? C.teal : C.coral;
    // gauge 2: periods that point the same way as the pooled effect
    const tr = d.trend || [], same = tr.filter((p) => Math.sign(p.effect) === Math.sign(th || 0)).length;
    const perDots = tr.length && tr.length <= 36 ? `<span class="dots lg">${tr.map((p) => `<i class="${Math.sign(p.effect) === Math.sign(th || 0) ? "f" : "x"}"${tip(`${esc(p.label || "")}<br>δ ${fmt(p.effect)}`)}></i>`).join("")}</span>`
      : tr.length ? gaugeTrack(same / tr.length, [1], null, C.teal) : piDots(m.pi_stability);
    const pc = (v) => fmt(v * 100, v < 0.1 ? 1 : 0) + "%";
    const gz = (title, state, cls, val, vis, cap) => `<div class="gz"><div class="gt">${title}<b class="${cls}">${state}</b></div><div class="gv">${val}</div><div class="gvis">${vis}</div><div class="gc">${cap}</div></div>`;
    const gauges = [
      gz(term("세기", "효과 δ"), th == null ? "–" : STRENGTH[st], st >= 3 ? "ok" : "", `δ ${fmt(th, 2)}`, th == null ? "" : gaugeTrack(a, [0.147, 0.33, 0.474, 1], minEff, col),
        th == null ? "효과 추정 없음" : `한 쌍씩 비교하면 ${fmt((1 + a) / 2 * 100, 0)}%에서 fail 원소 쪽이 ${up ? "큼" : "작음"} · 점선 = 최소 효과`),
      gz(term("기간 일관성", "안정성 π"), m.pi_stability == null ? "–" : m.pi_stability >= 0.7 ? "일관" : "흔들림", m.pi_stability >= 0.7 ? "ok" : "warn",
        tr.length ? `${same} / ${tr.length} 구간` : `π ${fmt(m.pi_stability, 2)}`, perDots,
        tr.length ? `같은 방향인 구간 수 · 안정성 π ${fmt(m.pi_stability, 2)}` : "구간마다 따로 계산해 같은 방향으로 유의한 비율"),
      gz("판정 기준과 거리", !pos ? "–" : pos.none ? "기준 없음" : pos.d == null ? "" : pos.d < 0 ? "판정 기준 넘음" : pos.d <= pos.k ? "마지널 구간" : "판정 기준과 멂", pos && pos.d != null && pos.d <= pos.k ? "ok" : "",
        pt.main, limitAxis(pos, m.margin_sigma),
        !pos ? "분포 데이터 없음" : pos.none ? `이 방향(${pos.name})에는 기준이 없습니다` : `fail 원소의 ${pc(pos.out)}가 ${pos.name} 밖, ${pc(pos.marg)}가 마지널 구간 · 큰 점 = fail 원소 중앙값`),
      gz("위치 유형", cont.none ? "통계 없음" : cont.name, cont.bad ? "warn" : cont.none ? "" : "ok",
        `<span class="gg">${mapGlyph(cont.kind, 28)}${cont.none ? "–" : cont.name}</span>`,
        m.retention != null ? gaugeTrack(Math.max(0, m.retention) / 1.25, [retMin / 1.25, 1], retMin / 1.25, cont.bad ? C.amber : C.teal) : "",
        cont.none ? "좌표 컬럼(position_x · position_y)이 있는 tray부터 계산됩니다"
          : cont.bad ? (SCREEN[m.screen] || ["", ""])[1]
            : m.retention != null ? `이웃과 고른 뒤 남는 효과 ${fmt(m.retention, 2)} · 점선(${fmt(retMin, 2)}) 위는 영역형, 아래는 산발형 · 어느 쪽이든 모니터링 대상` : "")].join("");
    const st1 = [["효과 δ", m.theta_shrunk], ["설명력 점수", m.score], ["마지널 점수", m.score_C], ["방향 오류 확률", m.lfsr], ["안정성 π", m.pi_stability], ["n", m.n_total], ["유효 표본 수", m.n_eff_total == null ? null : Math.round(m.n_eff_total)], ["tray 간 차이", m.tau2],
      ["마지널 σ", m.margin_sigma], ["꼬리 거리 σ", m.margin_tail_sigma]];
    const st2 = m.screen_basis ? [["몸통 효과", m.core_theta], ["꼬리 기여율", m.tail_share], ["중간값 비율", m.valley_ratio], ["평활 유지율", m.retention], ["Moran's I", m.moran], ["전이 띠", m.halo],
      ...(m.score_raw > 0 && !(m.score > 0) ? [["걸러지기 전 설명력 점수", m.score_raw]] : [])] : [];
    const stats = [...st1, ...st2].filter(([, v]) => v != null);
    const basis = m.screen_basis ? `<span class="dim">가비지 판정 근거: ${m.screen_basis === "raw" ? `tray ${m.screen_trays || 0}개의 정밀 통계` : "저장된 구간 개수 (근사)"}</span>` : "";
    el.innerHTML = `<div class="dhead"><h2>${gname(grade)} <em>×</em> <span class="dnm">${wrapName(check)}</span></h2><span class="dtags">${caseTag(ctype)} ${th != null ? dirTag(th) : ""} ${screenTag(m.screen)}</span><span class="sp"></span>
        ${opts.panel ? `<span class="dnav"><button class="btn sm" data-nav="-1">‹ 이전</button><button class="btn sm" data-nav="1">다음 ›</button><button class="btn sm" data-close>닫기</button></span>` : ""}</div>
      ${((mr, dc) => pairSummary(th, mr ? (mr.unit === "grid" ? mr.g_capture : mr.capture) : null, mr ? (mr.unit === "grid" ? mr.g_burden : mr.burden) : null, dc && dc.status))(monOf(grade + "|" + check), ((MON.data && MON.data.decisions) || {})[grade + "|" + check])}
      <div class="verdict ${V.badge[0]}"><div class="vbig">${V.big}</div><ul class="vpts">${V.pts.map(([c, x]) => `<li class="${c}">${x}</li>`).join("")}</ul>
        <div class="vbadge"><span class="stamp"><b>${V.badge[1]}</b></span><small>${V.badge[2]}</small></div></div>
      <div class="g4">${gauges}</div>
      <div class="card dcard"><h3>분포</h3><div class="d-hist"></div></div>
      <div class="card dcard"><h3>${term("기간별 효과")}</h3><div class="d-trend"></div></div>
      <details class="dmore"><summary><b>상세 수치 ${stats.length}개</b><span class="mono">${stats.slice(0, 6).map(([k]) => k).join(" · ")} …</span>${basis}</summary>
        <div class="stats compact">${stats.map(([k, v]) => `<div class="stat"><div class="k">${term(k)}</div><div class="v">${fmt(v, 3)}</div></div>`).join("")}</div></details>
      <div class="dact"><a class="btn" href="#evidence">근거 패키지</a><button class="btn pri" id="sdefopen">모니터링 정의 열기</button></div>`;
    if (d.dist) d.dist.lean = th;
    histCompare($(".d-hist", el), d.dist);
    trendChart($(".d-trend", el), d.trend);
    $$("[data-nav]", el).forEach((b) => b.onclick = () => sigNav(+b.dataset.nav));
    const cl = $("[data-close]", el); if (cl) cl.onclick = sigClose;
    const so = $("#sdefopen", el); if (so) so.onclick = () => openDefDrawer(grade + "|" + check, () => drawSignals());
  } catch (e) { if (el._tok === tok) el.innerHTML = `<div class="empty bad">${esc(e.message)}</div>`; }
}

/* ---------- summary: the conclusion first ---------- */
async function viewOverview() {
  const [t, ov] = await Promise.all([loadSignals(), api.get("/api/overview")]);
  setSource(ov.source);
  const rows = t._rows, strong = rows.filter((r) => r.score > 0 && r.case_type !== "screened"), scr = rows.filter((r) => r.case_type === "screened");
  if (!strong.length && !scr.length) {
    view(`<div class="card"><div class="empty">아직 유의한 신호가 없습니다 · <a class="lnk" href="#run">실행</a>에서 분석을 시작하거나 진행 상황을 확인하세요</div></div>`);
    return;
  }
  const n = (k) => strong.filter((r) => r.case_type === k).length, c3 = n("case3"), c2 = n("case2"), c1 = strong.length - c3 - c2;
  const rc = {}; scr.forEach((r) => { rc[r.screen] = (rc[r.screen] || 0) + 1; });
  const res = (STATUS && STATUS.results) || {};
  const box = (label, v, unit, href, cls = "") => `<a class="fl ${cls}" href="${href}"><small>${label}</small><b>${v}${unit ? `<em>${unit}</em>` : ""}</b></a>`;
  const flow = `<div class="card ovc"><h3>이번 분석의 결론<small>${res.units != null ? `tray ${res.units.toLocaleString()}개 · ` : ""}등급 ${ov.grades.length} · 등급 × 아이템 ${t.total_pairs.toLocaleString()}쌍</small><span class="sp"></span>
      <span class="legend" style="margin:0"><span><i class="ln" style="background:${C.teal}"></i>good</span><span><i class="ln" style="background:${C.coral}"></i>fail</span><span><i class="ln" style="background:${C.amberHi}"></i>판정 기준</span></span></h3>
    <div class="flow">${box("분석한 등급 × 아이템", t.total_pairs.toLocaleString(), "쌍", "#signals")}<i class="arr">›</i>
      ${box(term("통계적으로 유의", "유의 신호"), (strong.length + scr.length).toLocaleString(), "쌍", "#signals?c=case3,case2,case1,screened")}<i class="arr">›</i>
      <a class="fl cut" href="#signals?c=screened"><small>${term("가비지로 제외", "가비지 후보")}</small><b>− ${scr.length.toLocaleString()}</b><span class="why">${Object.keys(SCREEN).filter((k) => rc[k]).map((k) => `<span>${SCREEN[k][0]} ${rc[k]}</span>`).join("") || `<span>해당 없음</span>`}</span></a><i class="arr">›</i>
      <div class="fl keep"><div><small>남은 신호</small><b>${strong.length.toLocaleString()}<em>쌍</em></b></div>
        <div class="splitk"><a href="#signals?c=case1"><small>${term("판정 아이템")} · 이미 앎</small><b>${c1.toLocaleString()}</b></a><a href="#signals?c=case2"><small>${term("타 아이템")}</small><b>${c2.toLocaleString()}</b></a>
          <a class="h" href="#signals?c=case3"><small>신규 아이템 · 새로 볼 것</small><b>${c3.toLocaleString()}</b></a></div></div></div></div>`;
  // first things to look at: new candidates, then other-grade gates, then the rest
  const order = { case3: 0, case2: 1, case1: 2 };
  const picks = strong.slice().sort((a, b) => (order[a.case_type] ?? 3) - (order[b.case_type] ?? 3) || b.score - a.score).slice(0, 3);
  const find = (r) => `<a class="card find" data-k="${esc(r.key)}"><div class="fh">${gname(r.group_grade)}<span class="sp"></span>${caseTag(r.case_type)}</div><b class="fnm">${wrapName(r.check_code)}</b>
      <div class="fsay">good 원소보다 <em class="${isUp(r) ? "" : "lo"}">${sigSay(r)}</em></div>
      <div class="fspk">${r.cached ? `<span class="spk wait" data-spark="${esc(r.key)}" data-h="78" data-lab="1"></span>` : ""}</div>
      <div class="fm"><div>세기<span>${seg5(strengthOf(r.theta_shrunk), true)}</span></div><div>기간 일관성<span>${piDots(r.pi_stability)}</span></div>
        <div>판정 기준과 거리<span class="mg" data-mg="${esc(r.key)}" data-th="${sth(r) || 0}" data-sub="0"><span class="dim">–</span></span></div><div>위치 유형${contCell(r, 20)}</div></div></a>`;
  const finds = picks.length ? `<h3 class="ovh">먼저 볼 신호<small>${c3 ? `신규 아이템 ${c3}개 중 점수 상위` : "신규 아이템이 없어 점수 상위 신호를 보여 줍니다"}</small><span class="sp"></span><a class="lnk" href="#signals">신호 탐색 ›</a></h3><div class="finds">${picks.map(find).join("")}</div>` : "";
  // one line per grade: reject volume and its strongest checks
  const perGrade = ov.per_grade.filter((g) => g.n_first_fail).sort((a, b) => b.n_first_fail - a.n_first_fail);
  const gmax = Math.max(...perGrade.map((g) => g.n_first_fail), 1), byG = {};
  strong.forEach((r) => { (byG[r.group_grade] = byG[r.group_grade] || []).push(r); });
  const GSHOW = 10;
  const gline = (g) => {
    const a = (byG[g.group_grade] || []).sort((x, y) => y.score - x.score), top = a.slice(0, 3);
    return `<div class="gr"><a class="gl" href="#signals/grade/${encodeURIComponent(g.group_grade)}">${gname(g.group_grade)}</a><span class="vol"><i style="width:${(g.n_first_fail / gmax * 96).toFixed(0)}px"></i>${g.n_first_fail.toLocaleString()}</span>
      <span class="cks">${top.map((r) => `<button class="ck${r.case_type === "case3" ? " new" : ""}" data-k="${esc(r.key)}"${tip(`${esc(r.check_code)} · ${CASE[r.case_type] ? CASE[r.case_type][0] : ""} · ${sigSay(r)}`)}><span>${midName(r.check_code, 24)}</span><u>${isUp(r) ? "▲" : "▼"}</u></button>`).join("") || `<span class="dim">유의 아이템 없음</span>`}
        ${a.length > 3 ? `<a class="lnk more" href="#signals/grade/${encodeURIComponent(g.group_grade)}">+${a.length - 3}</a>` : ""}</span></div>`;
  };
  const glist = `<div class="card s8 ovc"><h3>등급별 한 줄 요약<small>불합격 많은 순 · 등급마다 강한 아이템 3개 · <span class="newk">색칠 = 신규 아이템</span></small><span class="sp"></span>
      ${perGrade.length > GSHOW ? `<a class="lnk" href="#signals/grade">전체 ${perGrade.length}개 등급 ›</a>` : ""}</h3>${perGrade.slice(0, GSHOW).map(gline).join("") || `<div class="empty">불합격 집계 없음</div>`}</div>`;
  const stop = scr.slice().sort((a, b) => (b.score_raw || 0) - (a.score_raw || 0)).slice(0, 6);
  const garb = `<div class="card s4 ovc"><h3>${term("가비지로 제외한 것", "가비지 후보")}<small>${scr.length.toLocaleString()}쌍</small><span class="sp"></span>${scr.length ? `<a class="lnk" href="#signals?c=screened">전체 보기 ›</a>` : ""}</h3>
      ${stop.map((r) => `<button class="gb" data-k="${esc(r.key)}">${mapGlyph(contOf(r).kind || "scatter", 30)}<span><b>${esc(r.group_grade)} × ${wrapName(r.check_code)}</b><small>${(SCREEN[r.screen] || ["", ""])[1]}</small></span>${screenTag(r.screen)}</button>`).join("")
        || `<div class="empty">제외한 아이템이 없습니다</div>`}</div>`;
  view(`${flow}${finds}<div class="grid">${glist}${garb}</div>`);
  const root = $("#view");
  $$("[data-k]", root).forEach((el) => el.onclick = (e) => { e.preventDefault(); const r = t._by.get(el.dataset.k); if (r) openDetail(r.group_grade, r.check_code); });
  $$(".find .spk", root).forEach((el) => { const w = Math.max(160, Math.floor(el.parentElement.clientWidth)); el.dataset.w = w; el.style.height = "78px"; });
  sparkWant(picks.map((r) => r.key));
  overviewMon(rows);
}
