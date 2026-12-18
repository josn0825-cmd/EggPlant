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
  few_eggs: "비교할 egg 수가 부족합니다", no_margin: "선을 둘 구간(기준 안쪽 3σ)에 값이 없습니다", no_split: "기준 근처 값이 등급 유무로 갈리지 않습니다" };
/* a candidate without a default definition that can still be looked at: its values, and why no line works */
const monOpen = (r) => r.capture == null && (r.note === "no_margin" || r.note === "no_split");
const monWhy = (r) => (r.note === "no_margin"
  ? `<b>기본 정의를 만들지 못했습니다.</b> 모니터링 선을 둘 수 있는 구간(판정 기준 안쪽 3σ까지)에 값이 거의 없습니다.${r.gap_sigma != null ? ` 이 등급 원소의 값은 기준에 가장 가까운 쪽(상위 5%)도 기준에서 <b>${r.gap_sigma >= 0 ? `${(+r.gap_sigma).toFixed(1)}σ 안쪽` : `${Math.abs(r.gap_sigma).toFixed(1)}σ 바깥`}</b>에 있습니다.` : ""} 신호는 분포 몸통 안에서 나는 차이이거나, 기준이 분포에서 먼 항목입니다. 아래 분포에서 확인하세요.`
  : `<b>기본 정의를 만들지 못했습니다.</b> 기준 근처에 값은 있지만, 등급이 나온 egg와 그 외 egg의 마지널 비율이 비슷해 주의 기준을 잡을 수 없습니다. 아래에서 선과 주의 기준을 직접 바꿔 볼 수 있습니다.`);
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
  try { MON.space = MON.space || await api.get("/api/grade_space"); } catch (e) { /* the background is optional */ }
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

const monDots = (r) => (r.theta != null && isFinite(r.theta) ? seg5(strengthOf(r.theta)) : "");
const monStatusOf = (g) => {
  const dec = (MON.data.decisions || {}), ks = Object.keys(dec).filter((k) => k.startsWith(g + "|"));
  const ok = ks.filter((k) => dec[k].status === "confirmed").length, ca = ks.filter((k) => dec[k].status === "candidate").length;
  return { ok, ca, cls: ok ? "st-ok" : ca ? "st-c" : "st-h", text: ok ? `확정 ${ok}` : ca ? `후보 ${ca}` : "정의 없음" };
};
/* the candidate to start from: the best one that is not merely alike an existing gate item */
/* rows folded under their name family's representative are not candidates of their own */
const monPick = (rows) => { rows = rows.filter((r) => !r.family_of); return monBest(rows.filter((r) => !r.similar_to)) || monBest(rows); };

function monGradeList() {
  const d = MON.data, sp = MON.space || {}, q = (MON.gq || "").trim().toLowerCase();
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
  gcFocus(MON.grade);
  const all = [...new Set(d.rows.map((r) => r.group_grade))], nOk = all.filter((g) => monStatusOf(g).ok).length, nCa = all.filter((g) => !monStatusOf(g).ok && monStatusOf(g).ca).length;
  const mine = d.rows.filter((r) => r.group_grade === MON.grade);
  const top = Math.max(0.0001, ...mine.filter((r) => r.type !== "mix").map((r) => Math.max(r.share_with || 0, r.share_without || 0)));
  const rec = monPick(mine);
  const row = (r) => {
    const k = mkey(r), off = r.capture == null, mix = r.type === "mix", ug = r.unit === "grid";
    const cap = ug ? r.g_capture : r.capture, bur = ug ? r.g_burden : r.burden;
    const bars = off ? `<span class="mrn">${esc(r.note === "no_margin" ? "기준 근처에 값 없음" : r.note === "no_split" ? "egg로 갈리지 않음" : MNOTE[r.note] || "계산할 수 없음")}${monOpen(r) ? " · 분포 보기" : ""}</span>`
      : `<span class="mshr"${tip(`주의로 잡히는 egg의 비율 (egg 단위${ug ? " · 가장 나쁜 그리드 기준" : ""})<br>등급 나온 egg 중 <b>${mpc(cap)}</b> (Warning) · 그 외 egg 중 <b>${mpc(bur)}</b> (부담)${mix ? "" : `<br>egg별 마지널 비율: 등급 나온 egg ${mpc1(r.share_with)} · 그 외 ${mpc1(r.share_without)}`}`)}><em>${mpc(cap)}</em><i class="w" style="width:${Math.max(1, cap * 100).toFixed(1)}%"></i></span>
         <span class="mshr"><em>${mpc(bur)}</em><i class="o" style="width:${Math.max(1, bur * 100).toFixed(1)}%"></i></span>`;
    const famTag = r.family_of ? `<span class="tag tfam"${tip(`대표 <b>${esc(r.family_of)}</b>와 같은 계열이고, 이 항목만 새로 잡는 등급 egg가 ${r.family_new != null ? mpc(r.family_new) : "확인되지 않아"}${r.family_new != null ? "뿐이라" : ""} 대표 아래로 접었습니다`)}>같은 egg</span>`
      : r.family_new != null ? `<span class="tag tfam2"${tip(`같은 계열(<b>${esc(r.family)}</b>)이지만 대표가 못 잡는 등급 egg를 ${mpc(r.family_new)} 더 잡아 별도 후보로 둡니다`)}>같은 계열 · 다른 egg +${mpc(r.family_new)}</span>` : "";
    const tags = `${famTag}${rec && mkey(rec) === k && !off ? `<span class="tag trec">추천</span>` : ""}${r.similar_to ? `<span class="tag tsim"${tip(`이 등급의 기존 판정항목 <b>${esc(r.similar_to)}</b>와 이름 토큰이 ${(r.similar * 100).toFixed(0)}% 겹칩니다. 후보로 나오는 것이 당연한 항목이라 추천에서 뒤로 둡니다`)}>기존판정 유사 ${(+r.similar).toFixed(2)}</span>` : ""}${GTYPE[r.grid_type] ? `<span class="tag side">${GTYPE[r.grid_type]}</span>` : posName(r) ? `<span class="tag tpos">${posName(r)}</span>` : ""}${r.via === "grid" ? `<span class="tag side">그리드 신호</span>` : ""}${statBadge((dec[k] || {}).status)}`;
    const sub = off ? "" : mix ? `항목 ${r.check_code.split(" + ").length}개의 가중 합` : `${monDots(r)}${ug ? "<span>그리드 단위</span>" : ""}`;
    return `<button class="mrow ${k === MON.key ? "on" : ""} ${off ? "off" : ""} ${r.similar_to ? "sim" : ""} ${r.family_of ? "fam" : ""}" data-k="${esc(k)}">
      <span class="mn"><b class="mono">${mix ? r.check_code.split(" + ").map(wrapName).join(" +<br>") : wrapName(r.check_code)}</b><span class="mtags">${tags}</span><small>${sub}</small></span>
      <span class="mbars">${bars}</span></button>`;
  };
  const byGain = (a, b) => monGain(b) - monGain(a);
  /* a representative, then one line for the rest of its name family: folded members open in place */
  MON.famOpen = MON.famOpen || new Set();
  const cur = mine.find((r) => mkey(r) === MON.key);
  if (cur && cur.family_of) MON.famOpen.add(`${cur.group_grade}|${cur.type}|${cur.family}`);
  const rowFam = (r) => {
    if (r.type === "mix" || !(r.family_n > 1)) return row(r);
    const kin = mine.filter((x) => x.type === r.type && x.family === r.family);
    const anyFold = kin.some((x) => x.family_of), mineFold = kin.some((x) => x.family_of === r.check_code);
    if (anyFold ? !mineFold : kin.filter((x) => !x.family_of).sort(byGain)[0] !== r) return row(r);   // a split-out member
    const fold = kin.filter((x) => x.family_of === r.check_code).sort(byGain), fk = `${r.group_grade}|${r.type}|${r.family}`;
    const rest = Math.max(0, r.family_n - kin.length), open = MON.famOpen.has(fk);
    if (!fold.length && !rest) return row(r);
    return `${row(r)}<div class="mfam ${open ? "open" : ""}"><button class="mfamb" data-f="${esc(fk)}" ${fold.length ? "" : "disabled"}${tip(`이름 앞 ${(d.info || {}).family_tokens || 3}토큰(<b>${esc(r.family)}</b>)이 같은 항목입니다. 잡는 egg가 대표와 겹치는 것은 접고, 다른 egg를 잡는 것만 별도 후보로 둡니다`)}>
        <i>${fold.length ? (open ? "▾" : "▸") : "·"}</i>같은 계열 외 <b>${fold.length + rest}</b>개${rest ? `<small>${fold.length ? `그중 ${rest}개는` : ""} 점수가 낮아 표본에 없음</small>` : ""}</button>
      ${open ? fold.map(row).join("") : ""}</div>`;
  };
  const groups = Object.keys(MTYPE).map((t) => {
    const rs = mine.filter((r) => r.type === t && !r.similar_to && !r.family_of).sort(byGain);
    return `<div class="mgrp"><h4>${MTYPE[t][0]}<small>${MTYPE[t][1]}</small></h4>${rs.length ? rs.map(rowFam).join("") : `<div class="mnone">후보 없음</div>`}</div>`;
  }).join("");
  const sims = mine.filter((r) => r.similar_to && !r.family_of).sort(byGain);
  const simBox = sims.length ? `<div class="mgrp msim"><h4>기존 판정과 유사 ${sims.length}개<small>이름이 닮아 당연한 후보 · 추천에서 뒤로</small></h4>${sims.map(rowFam).join("")}</div>` : "";
  const seg = (key, cur, opts) => `<span class="seg mini" data-seg="${key}">${opts.map(([v, l]) => `<button class="${cur === v ? "on" : ""}" data-v="${v}">${l}</button>`).join("")}</span>`;
  view(`<div class="mon3">
      <div class="card mgpanel"><div class="mgph"><b>등급 ${all.length}개</b><span class="mgpn">확정 ${nOk} / ${all.length}</span>
          <div class="mprog"${tip(`확정한 등급 ${nOk}개 · 후보만 담은 등급 ${nCa}개 · 나머지 ${all.length - nOk - nCa}개`)}><i class="ok" style="width:${(nOk / all.length * 100).toFixed(1)}%"></i><i class="ca" style="width:${(nCa / all.length * 100).toFixed(1)}%"></i></div>
          <input id="mgq" class="mgq" placeholder="등급 검색" value="${esc(MON.gq || "")}">
          ${seg("gsort", MON.gsort || "rec", [["rec", "추천순"], ["rank", "발생 많은 순"], ["name", "이름순"]])}
          ${seg("gfilter", MON.gfilter || "all", [["all", "전체"], ["open", "미확정"], ["done", "확정"]])}</div>
        <div class="mglist" id="mglist" tabindex="0">${monGradeList()}</div></div>
      <div class="card mlist" id="mlist"><div id="mgates"></div>
        <div class="mlh"><span>${esc(MON.grade)}의 후보</span><span${tip("주의로 잡히는 egg의 비율입니다. Warning은 등급이 나온 egg 중, 부담은 그 외 egg 중. Warning이 길고 부담이 짧을수록 좋은 후보입니다")}><b class="w">▬ Warning</b> <b class="o">▬ 부담</b> (egg)</span></div>${groups}${simBox}<div class="mgrp mreuse" id="mreuse"></div>
        <div class="mfoot">표본 tray ${d.trays}개의 원본 값 기준 · 판정 기준은 바꾸지 않습니다 · 등급마다 기준을 통과한 쌍 중 종합 점수 상위 ${(d.info || {}).per_grade || 15}개 ${(d.info || {}).family_tokens === 0 ? "쌍" : "계열(이름 앞 " + ((d.info || {}).family_tokens || 3) + "토큰이 같은 항목은 한 계열)"}까지
          ${(d.info || {}).cut_by_budget ? `<br><b class="warn-t">항목 수 상한(${d.info.max_checks}개) 때문에 점수가 낮은 ${d.info.cut_by_budget}쌍이 빠졌습니다</b> · 설정 파일의 analysis.monitor.max_checks를 올리면 포함됩니다(표본 캐시가 그만큼 커집니다)` : ""}</div></div>
      <div class="mdcol">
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
  $$(".mfamb").forEach((b) => b.onclick = () => { const f = b.dataset.f; MON.famOpen.has(f) ? MON.famOpen.delete(f) : MON.famOpen.add(f); MON.lscroll = ml.scrollTop; MON.lkeep = true; MON.gscroll = gl.scrollTop; drawMonitor(); });
  // another candidate of the same grade: only the card changes, the lists stay as they are
  $$(".mrow").forEach((b) => b.onclick = () => {
    if (b.dataset.k === MON.key) return;
    MON.key = b.dataset.k; MON.k = MON.alert = null;
    $$("#mlist .mrow").forEach((x) => x.classList.toggle("on", x === b));
    loadMonDetail();
  });
  drawGradeInfo();
  loadMonDetail();
}

/* what is known about the grade itself: how often it occurs, its gate items, the grades alike it */
async function drawGradeInfo() {
  const g = MON.grade;
  MON.ginfo = MON.ginfo || {};
  let info = MON.ginfo[g];
  if (!info) { try { info = MON.ginfo[g] = await api.get("/api/grade_info?grade=" + encodeURIComponent(g)); } catch (e) { info = { grade: g, gates: [], alike: [], rate: [] }; } }
  if (MON.grade !== g || !$("#mgates")) return;
  const fmtLim = (x) => [x.lower != null ? `하한 ${fmt(x.lower, 3)}` : "", x.upper != null ? `상한 ${fmt(x.upper, 3)}` : ""].filter(Boolean).join(" · ");
  const gates = info.gates || [];
  // occurrence, trend and the alike grades live in the grade card (dock); here only what the list is read against
  $("#mgates").innerHTML = `<div class="mgatebox"><b>${esc(g)}의 현행 판정항목 ${gates.length}개</b><a class="lnk mgmore" id="mgmore">등급 배경 ›</a>
    ${gates.length ? gates.map((x) => `<div><span class="mono">${wrapName(x.check)}</span><em>${fmtLim(x)}${x.share != null ? ` · 판정의 ${mpc(x.share)}` : ""}</em></div>`).join("") : `<div><em>기준표에 이 등급의 판정항목이 없습니다</em></div>`}</div>`;
  $("#mgmore").onclick = () => gcOpen(true);
  drawReuse(info);
}

/* Definitions already settled for the grades most alike this one, tried on this grade: alike grades react to
   the same items, so a line that works there is the first thing to check here */
async function drawReuse(info) {
  const g = info.grade, box = $("#mreuse"), d = MON.data, dec = d.decisions || {};
  if (!box) return;
  const alike = (info.alike || []).slice(0, 8).filter(([, s]) => s >= 0.15);        // below that two grades hardly react alike
  const found = [];
  alike.forEach(([o, sim]) => Object.keys(dec).forEach((k) => {
    const v = dec[k];
    if (!k.startsWith(o + "|") || !["confirmed", "candidate"].includes(v.status)) return;
    const check = k.slice(o.length + 1);
    if (check.includes(" + ")) return;                                  // a mixed index belongs to its own grade
    const src = d.rows.find((x) => mkey(x) === k) || {};
    found.push({ o, sim, check, v, side: v.side || src.side || "upper" });
  }));
  const head = `<h4>닮은 등급에서 정한 것<small>${alike.length ? alike.slice(0, 3).map(([o]) => esc(o)).join(" · ") + (alike.length > 3 ? " 등" : "") + " · 같은 항목이 여기서도 통하는지" : "뚜렷이 닮은 등급 없음"}</small></h4>`;
  if (!found.length) {
    box.innerHTML = head + `<div class="mnone">${alike.length ? "닮은 등급에 확정 · 후보로 정한 정의가 아직 없습니다" : "항목 연관이 닮은 정도 0.15 이상인 등급이 없습니다"}</div>`;
    return;
  }
  found.sort((a, b) => (a.v.status === "confirmed" ? 0 : 1) - (b.v.status === "confirmed" ? 0 : 1) || b.sim - a.sim);
  MON.tries = MON.tries || {};
  const figs = await Promise.all(found.slice(0, 8).map(async (f) => {
    const own = d.rows.find((x) => x.group_grade === g && x.check_code === f.check);
    if (own) return { ...f, own, r: own };
    const tk = `${g}|${f.check}|${f.side}`;
    if (!MON.tries[tk]) { try { MON.tries[tk] = await api.get(`/api/monitor_try?grade=${encodeURIComponent(g)}&check=${encodeURIComponent(f.check)}&side=${f.side}`); } catch (e) { MON.tries[tk] = { error: e.message }; } }
    return { ...f, r: MON.tries[tk] };
  }));
  if (MON.grade !== g || !box.isConnected) return;
  box.innerHTML = head + figs.map((f) => {
    const r = f.r || {}, ok = r.capture != null, gain = ok ? r.capture - r.burden : null;
    const verdict = r.error ? ["확인 불가", "st-h", r.error] : !ok ? ["선 없음", "st-h", MNOTE[r.note] || "이 등급에서는 기본 정의가 나오지 않습니다"]
      : gain >= 0.1 ? ["통함", "st-ok", "Warning률이 부담률보다 10%p 이상 높습니다"] : gain > 0 ? ["약함", "st-c", "Warning률이 부담률보다 조금 높습니다"] : ["안 통함", "st-x", "Warning률이 부담률보다 높지 않습니다"];
    const line = f.v.line_k != null ? `${f.side === "lower" ? "하한 +" : "상한 −"}${f.v.line_k}σ` : "";
    return `<div class="mru ${f.own ? "go" : ""}" ${f.own ? `data-k="${esc(mkey(f.own))}"` : ""}>
      <div class="mru1"><span class="gn" data-gp="${esc(f.o)}">${gdot(f.o)}${esc(f.o)}</span><span class="mst ${MSTAT[f.v.status][1]}">${MSTAT[f.v.status][0]}</span><small>닮음 ${(+f.sim).toFixed(2)}${line ? " · " + line : ""}</small></div>
      <b class="mono">${wrapName(f.check)}</b>
      <div class="mru2"><span class="mst ${verdict[1]}"${tip(verdict[2])}>${esc(g)}에서 ${verdict[0]}</span>${ok ? `<span>Warning <b>${mpc(r.capture)}</b> · 부담 ${mpc(r.burden)}${r.line_k != null ? ` · ${r.side === "lower" ? "하한 +" : "상한 −"}${r.line_k}σ` : ""}</span>` : ""}
        ${f.own ? `<em>후보 열기 →</em>` : `<em${tip("이 등급의 후보(점수 상위 계열)에는 들지 않은 항목이라 수치만 보여 줍니다")}>후보 순위 밖</em>`}</div></div>`;
  }).join("") + (found.length > 8 ? `<div class="mnone">외 ${found.length - 8}건</div>` : "");
  $$("#mreuse .mru.go").forEach((el) => el.onclick = () => { MON.key = el.dataset.k; MON.k = MON.alert = null; drawMonitor(); });
}

/* the other grades the item gives a passing signal for: can one item be watched for several grades */
async function drawOtherGrades(r) {
  const box = $("#mother");
  if (!box || r.type === "mix") return;
  MON.itemGrades = MON.itemGrades || {};
  const c = r.check_code;
  if (!MON.itemGrades[c]) { try { MON.itemGrades[c] = (await api.get("/api/item_grades?check=" + encodeURIComponent(c))).grades || []; } catch (e) { MON.itemGrades[c] = []; } }
  if (!box.isConnected || MON.key !== mkey(r)) return;
  const dec = MON.data.decisions || {}, mine = Math.sign(r.theta || 0);
  const gs = MON.itemGrades[c].filter((x) => x.grade !== r.group_grade);
  box.innerHTML = `<div class="moth"><small class="term"${tip("이 항목이 유의하게 반응하는 다른 등급입니다(가비지 후보 · 재검토 제외). 같은 쪽으로 반응하는 등급이 여럿이면 한 항목의 선 하나로 함께 볼 수 있습니다. 누르면 그 등급의 정의로 갑니다")}>이 항목이 통하는 다른 등급</small>
    ${gs.length ? gs.slice(0, 10).map((x) => {
      const k = x.grade + "|" + c, row = MON.data.rows.find((y) => mkey(y) === k), same = Math.sign(x.theta || 0) === mine, st = (dec[k] || {}).status;
      return `<a class="mog ${same ? "" : "opp"}" data-k="${esc(k)}" data-row="${row ? 1 : 0}"${tip(`${esc(x.grade)}: ${STRENGTH[strengthOf(x.theta)]} · ${x.theta >= 0 ? "높음" : "낮음"}${same ? " (같은 방향)" : " (반대 방향 · 같은 선으로는 볼 수 없음)"}${row && row.capture != null ? `<br>Warning ${mpc(row.capture)} · 부담 ${mpc(row.burden)}` : row ? "<br>기본 정의 없음" : "<br>이 등급의 후보 순위 밖 · 신호 탐색에서 열립니다"}`)}>
        <span class="gn" data-gp="${esc(x.grade)}">${gdot(x.grade)}${esc(x.grade)}</span>${seg5(strengthOf(x.theta))}<i>${x.theta >= 0 ? "▲" : "▼"}</i>${row && row.capture != null ? `<em>${mpc(row.capture)}</em>` : ""}${st ? `<span class="mst ${MSTAT[st][1]}">${MSTAT[st][0]}</span>` : ""}</a>`;
    }).join("") + (gs.length > 10 ? `<span class="mnone">외 ${gs.length - 10}</span>` : "") : `<span class="mnone">없음 · 이 등급에서만 보이는 신호입니다</span>`}</div>`;
  $$("#mother .mog").forEach((a) => a.onclick = () => { location.hash = a.dataset.row === "1" ? "#monitor/" + encodeURIComponent(a.dataset.k) : "#signals?sel=" + encodeURIComponent(a.dataset.k); });
}

/* the same line on every screen: element-level strength first, then the egg-level figures, then the decision */
function pairSummary(theta, cap, bur, status, extra) {
  const st = theta != null && isFinite(theta) ? strengthOf(theta) : 0;
  return `<div class="psum"><div><small>신호 세기 (원소 단위)</small><span>${st ? seg5(st) : ""}<b>${st ? `${STRENGTH[st]} · ${theta >= 0 ? "높음" : "낮음"}` : "–"}</b></span></div>
    <div><small>Warning (egg 단위)</small><b class="mono big">${mpc(cap)}</b></div><div><small>부담</small><b class="mono big">${mpc(bur)}</b></div>
    <div><small>정의 상태</small>${status && MSTAT[status] ? `<span class="mst ${MSTAT[status][1]}" style="margin:0">${MSTAT[status][0]}</span>` : `<span class="mst st-h" style="margin:0">없음</span>`}</div>${extra || ""}</div>`;
}

const monDetUrl = (key) => { const i = key.indexOf("|"); return `/api/monitor_detail?grade=${encodeURIComponent(key.slice(0, i))}&check=${encodeURIComponent(key.slice(i + 1))}`; };
async function loadMonDetail() {
  const gen = ++MON.gen;
  const r = MON.data.rows.find((x) => mkey(x) === MON.key), el = $("#mdet");
  el.classList.remove("busy");
  if (r.capture == null && !monOpen(r)) { el.innerHTML = monHead(r) + `<div class="empty">${esc(MNOTE[r.note] || "계산할 수 없습니다")}</div>` + monBar(r); bindMonHead(r); return; }
  let det;
  // the card on screen stays (dimmed, with the new name on top) until the next one can be drawn in one go
  const wait = setTimeout(() => {
    if (gen !== MON.gen || !el.isConnected || !el.querySelector(".mhd")) return;
    el.classList.add("busy");
    el.insertAdjacentHTML("afterbegin", `<div class="mload"><span class="spin"></span><b class="mono">${esc(r.group_grade)} × ${esc(r.check_code)}</b> 불러오는 중…</div>`);
  }, 90);
  try { det = await api.get(monDetUrl(MON.key)); }
  catch (e) { clearTimeout(wait); if (gen === MON.gen) { el.classList.remove("busy"); el.innerHTML = `<div class="bad-t">${esc(e.message)}</div>`; } return; }
  clearTimeout(wait);
  if (gen !== MON.gen || !$("#mdet")) return;
  el.classList.remove("busy");
  MON.det = det; MON.egg = null; MON.sel = null;
  const saved = (MON.data.decisions || {})[MON.key] || {};
  const hasGrid = !det.mix && det.eggs.gshares && Object.keys(det.eggs.gshares).length > 0;
  if (MON.k == null && monOpen(r) && saved.line_k == null) {      // no default: start from the widest line
    MON.unit = "egg"; MON.k = Math.max(...det.lines);
    const a = monAlert(det.eggs.shares[String(MON.k)] || det.eggs.shares[MON.k.toFixed(1)], det.eggs.with, det.burden_target);
    MON.alert = a != null ? a : 1;
  }
  if (MON.k == null) {
    MON.unit = hasGrid && (saved.unit || r.unit) === "grid" ? "grid" : "egg";
    const g = MON.unit === "grid";
    MON.k = det.mix ? 0 : (saved.line_k != null ? +saved.line_k : +(g ? r.g_line_k : r.line_k));
    MON.alert = saved.alert != null ? +saved.alert : +(g ? r.g_alert : r.alert);
  }
  paintMon();
  if (!MON.drawer) {
    // tell the server the order the candidates are listed in (from the one after this card, then around):
    // it prepares them in that order; the next two are also brought into this page
    const rows = $$("#mlist .mrow").filter((b) => !b.classList.contains("off") || monOpen(MON.data.rows.find((x) => mkey(x) === b.dataset.k) || {}));
    const at = rows.findIndex((b) => b.dataset.k === MON.key), g = MON.grade;
    const order = rows.slice(at + 1).concat(rows.slice(0, Math.max(at, 0))).map((b) => b.dataset.k).filter((k) => !api.has(monDetUrl(k)));
    if (order.length && MON.warmed !== g + "|" + MON.key) {
      MON.warmed = g + "|" + MON.key;
      fetch(`/api/monitor_warm?grade=${encodeURIComponent(g)}&checks=${encodeURIComponent(order.map((k) => k.slice(g.length + 1)).join("\x1f"))}`).catch(() => {});
    }
    prefetch(order.slice(0, 2).map(monDetUrl));
  }
}

function monHead(r) {
  const t = MTYPE[r.type] || ["", "", ""];
  const side = r.side === "upper" ? "판정 상한 쪽" : r.side === "lower" ? "판정 하한 쪽" : "";
  return `<div class="mhd"><div class="mtt">${gdot(r.group_grade)}<b class="mono">${esc(r.group_grade)}</b><i>×</i><b class="mono mtn">${r.type === "mix" ? r.check_code.split(" + ").map(wrapName).join(" +<br>") : wrapName(r.check_code)}</b>
      <span class="tag ${t[2]}">${t[0]}</span>${side ? `<span class="tag side">${side}</span>` : ""}</div></div>
    <div id="mpsum"></div><div id="mother"></div>`;
}
/* the decision comes last and stays in reach: memo, the four verdicts, on to the next candidate */
function monBar(r) {
  const dec = (MON.data.decisions || {})[MON.key] || {};
  const btn = (s) => `<button class="btn sm ${dec.status === s ? "pri" : ""}" data-st="${s}">${MSTAT[s][0]}</button>`;
  return `<div class="mdbar"><b>판단</b><input class="mmemo" id="mmemo" maxlength="300" placeholder="메모 (판단과 함께 저장됩니다)" value="${esc(dec.memo || "")}">
    <div class="mact">${["candidate", "confirmed", "hold", "excluded"].map(btn).join("")}${dec.status ? `<button class="btn sm ghost" data-st="">지우기</button>` : ""}</div>
    ${MON.drawer ? "" : `<a class="lnk mnext" id="mnext"${tip("목록의 다음 후보로 넘어갑니다. 이 등급의 후보를 다 보면 다음 등급으로 갑니다")}>다음 후보 →</a>`}</div>`;
}
function monNext() {
  const rows = $$("#mlist .mrow"), i = rows.findIndex((b) => b.dataset.k === MON.key);
  if (rows[i + 1]) { rows[i + 1].click(); return; }
  const gs = $$("#mglist .mgr"), j = gs.findIndex((b) => b.dataset.g === MON.grade);
  if (gs[j + 1]) MON.pickGrade(gs[j + 1].dataset.g); else notify("마지막 후보입니다", false);
}
function bindMonHead(r, cur) {
  drawOtherGrades(r);
  if ($("#mnext")) $("#mnext").onclick = monNext;
  $$("#mdet [data-st]").forEach((b) => b.onclick = async () => {
    const body = { key: MON.key, status: b.dataset.st, memo: $("#mmemo").value, type: r.type, side: r.side || null, parts: r.parts || null, ...(cur || {}) };
    try {
      const out = await api.post("/api/decision", body);
      MON.data.decisions = out.decisions;
      notify(b.dataset.st ? `${MSTAT[b.dataset.st][0]}(으)로 담았습니다` : "판단을 지웠습니다", false);
      if (MON.drawer) { paintMon(); if (MON.onDrawer) MON.onDrawer(); } else drawMonitor();
      navCount();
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
    : `<div class="mctl"><label>모니터링 선 <small>${det.side === "upper" ? "상한에서 안쪽으로" : "하한에서 안쪽으로"}</small><span class="seg mini" id="mk">${det.lines.map((k) => `<button class="${k === MON.k ? "on" : ""}" data-k="${k}">${k}σ</button>`).join("")}</span></label>
        ${hasGrid ? `<label>세는 단위 <span class="seg mini" id="munit"><button class="${byGrid ? "" : "on"}" data-u="egg">egg 전체</button><button class="${byGrid ? "on" : ""}" data-u="grid">가장 나쁜 그리드</button></span></label>` : ""}
        <label>egg 주의 기준 <span class="mnum">${byGrid ? "그 그리드의 " : ""}마지널 비율 ≥ <input id="malert" type="number" step="0.1" min="0" value="${shown}">%</span></label>
        <button class="btn sm ghost" id="mauto">부담 ${mpc(det.burden_target)}에 맞추기</button></div>`;
  const rule = det.with_rule === "above_median" ? "이 등급이 평소보다 많이 나온 egg" : `${esc(det.grade)} 나온 egg`;
  const tiles = [
    ["Warning률", mpc(all.cap), `${rule} ${all.a}개 중 ${all.fa}개 주의${hasVal ? ` · 뒤 기간 ${mpc(val.cap)}` : ""}`],
    ["부담률", mpc(all.bur), `그 외 egg ${all.b}개 중 ${all.fb}개 주의${hasVal ? ` · 뒤 기간 ${mpc(val.bur)}` : ""}`],
    ["농축 배수", isFinite(all.lift) ? all.lift.toFixed(1) + "×" : "–", "주의 egg에서 이 등급이 나오는 비율 ÷ 전체에서의 비율"],
    det.mix ? ["구성", det.parts.length + "개 항목", "각 항목의 마지널 비율을 그 외 egg 기준으로 맞춰 가중 합"]
      : ["값 연속성", det.cut_off >= 0.00005 ? "끊김 " + mpc1(det.cut_off) : "모두 이어짐", `egg 분포와 끊긴 값만 제외 · 흩어진 점은 포함${posName(r) ? " · " + posName(r) : ""}`],
  ].map(([k, v, s]) => `<div class="mtile"><small>${k}</small><b>${v}</b><span>${s}</span></div>`).join("");
  const partsTbl = det.mix ? `<div class="mbox"><h4>혼합 구성<small>가중치는 각 항목이 등급 나온 egg를 가르는 정도에 비례</small></h4>
      <div class="mparts">${det.parts.map((p) => `<div><b class="mono">${wrapName(p.check)}</b><span class="tag ${MTYPE[p.type][2]}">${MTYPE[p.type][0]}</span>
        <span>${p.side === "upper" ? "상한 −" : "하한 +"}${p.line_k}σ 선</span><span class="mwt"><i style="width:${(p.weight * 100).toFixed(0)}%"></i></span><em class="mono">× ${p.weight.toFixed(2)}</em></div>`).join("")}</div></div>` : "";
  const hasQ = !det.mix && E.q && E.rate, both = !det.mix && det.dist.lower != null && det.dist.upper != null;
  const curveBox = `<div class="mbox qb"><h4>Warning 곡선<small>주의 기준을 옮길 때의 득실 · 곡선을 누르면 그 기준으로</small></h4><div id="mroc"></div></div>`;
  const mapBox = det.map ? `<div class="mbox qd"><h4>egg 한 장에서 본 모습<span class="megg" id="megg"></span></h4><div id="mmap"></div></div>` : "";
  const scBox = hasQ ? `<div class="mbox qc"><h4>egg별 값과 등급 비율<small>점 = egg${det.map ? " · 누르면 맵 · 끌거나 Shift+클릭으로 여러 개" : ""}</small>
      <span class="seg mini mxm" id="mxm"><button class="${MON_XMODE === "tail" ? "on" : ""}" data-m="tail"${tip(both ? "egg의 중앙값을 점으로, 양쪽 꼬리(p5 · p95)까지를 띠로 그리고<br>꼬리값으로 본 반응 곡선을 양쪽에 그립니다" : "egg 값의 한계 쪽 꼬리(상위 또는 하위 5%)를 점으로 그립니다.<br>일부 구역만 한계로 밀린 egg도 드러납니다")}>${both ? "양쪽 꼬리" : "꼬리값"}</button><button class="${MON_XMODE === "med" ? "on" : ""}" data-m="med"${tip("egg 값의 중앙값을 점으로 그립니다. egg 전체가 밀린 경우만 드러납니다")}>중앙값</button></span></h4>
      <div id="mscat"></div></div>` : "";
  el.innerHTML = monHead(r) + (monOpen(r) ? `<div class="mwhy">${monWhy(r)}</div>` : "") + ctl + (det.mix ? partsTbl + curveBox : `<div class="mquad ${mapBox ? "" : "nomap"} ${scBox ? "" : "nosc"}">
      <div class="mbox qa"><h4>모니터링 선<small>판정 기준은 그대로 두고 안쪽에 선을 더함 · 정상 원소와 비교</small></h4><div id="mhist" class="d-hist mhistc"></div></div>
      ${curveBox}${scBox}${mapBox}</div>`)
    + `${det.grid ? `<div class="mbox"><h4>그리드로 본 모습<small>기본 선(${det.side === "upper" ? "상한 −" : "하한 +"}${det.grid.k}σ) 기준 · 표본 egg 전체를 겹침</small></h4><div id="mgrid"></div></div>` : ""}
    <div class="mbox"><h4>egg별 ${det.mix ? "혼합 지수" : byGrid ? "가장 나쁜 그리드의 마지널 비율" : "마지널 비율"}<small>egg 하나가 점 하나 · 주의 기준을 넘으면 오른쪽</small></h4><div id="mdots"></div></div>
    <div class="mtiles">${tiles}</div>
    <div class="mfoot">${hasVal ? "선과 주의 기준의 기본값은 앞 기간 egg로 정했고, '뒤 기간' 값은 나머지 egg에서 다시 잰 것입니다 · " : ""}egg ${x.length.toLocaleString()}개</div>` + monBar(r);
  bindMonHead(r, cur);
  $("#mpsum").innerHTML = pairSummary(r.theta, all.cap, all.bur, ((MON.data.decisions || {})[MON.key] || {}).status);
  MON.line = line; MON.share = x;
  if (!det.mix) { if (det.map) drawMonMap(det, line); drawMonHist(det, line); if (det.grid) drawMonGrid(det); if (hasQ) drawMonScatter(det, line, x); }
  drawMonRoc(det, x, w, all);
  $$("#mxm button").forEach((b) => b.onclick = () => { if (b.dataset.m !== MON_XMODE) { MON_XMODE = b.dataset.m; paintMon(); } });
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
/* one egg as map cells: {svg, nm (marginal), nv (measured)}. ``W`` is the drawn width; small maps skip the grid lines' weight */
function monMapSvg(det, m, line, W) {
  const n = m.x.length, up = det.side === "upper";
  const xs = [...new Set(m.x)].sort((a, b) => a - b), ys = [...new Set(m.y)].sort((a, b) => a - b);
  const step = (a) => { let s = Infinity; for (let i = 1; i < a.length; i++) s = Math.min(s, a[i] - a[i - 1]); return isFinite(s) && s > 0 ? s : 1; };
  const sx = step(xs), sy = step(ys), nx = Math.round((xs[xs.length - 1] - xs[0]) / sx) + 1, ny = Math.round((ys[ys.length - 1] - ys[0]) / sy) + 1;
  const c = Math.max(2, Math.min(300 / nx, 300 / ny)), pad = c > 4 ? 1 : 0.4;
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
  const at = (i) => `x="${((m.x[i] - xs[0]) / sx * c).toFixed(1)}" y="${((ys[ys.length - 1] - m.y[i]) / sy * c).toFixed(1)}" width="${(c - pad).toFixed(1)}" height="${(c - pad).toFixed(1)}" rx="${c > 5 ? 1.5 : 0}"`;
  if (m.marg) {     // several eggs laid over one another: how often each place was marginal, and where the grade keeps turning up
    const mg = m.marg[String(MON.k)] || m.marg[(+MON.k).toFixed(1)] || [], gmin = Math.max(2, Math.ceil(m.n * 0.05)), gmax = Math.max(...m.grade, 1);
    let dots = "";
    for (let i = 0; i < n; i++) {
      const ms = m.meas[i], sh = ms ? mg[i] / ms : 0;
      const t = `<b>이 자리</b> · 선택한 egg ${m.n}개 중<br>마지널 ${mg[i] || 0}개 (${mpc(sh)})${m.grade[i] ? ` · ${esc(det.grade)} ${m.grade[i]}개` : ""}${m.beyond[i] ? ` · 기준 밖 ${m.beyond[i]}개` : ""}${m.cut[i] ? ` · 끊긴 값 ${m.cut[i]}개` : ""}${ms < m.n ? `<br>측정 ${ms}개` : ""}`;
      cells += ms ? `<rect class="o0" ${at(i)}/><rect class="o1" ${at(i)} fill-opacity="${Math.pow(sh, 0.75).toFixed(3)}"${tip(t)}/>` : `<rect class="n" ${at(i)}/>`;
      if (m.grade[i] >= gmin) dots += `<circle class="og" cx="${((m.x[i] - xs[0]) / sx * c + (c - pad) / 2).toFixed(1)}" cy="${((ys[ys.length - 1] - m.y[i]) / sy * c + (c - pad) / 2).toFixed(1)}" r="${(c * (0.16 + 0.26 * Math.sqrt(m.grade[i] / gmax))).toFixed(2)}"/>`;
      nm += mg[i] || 0; nv += ms;
    }
    cells += dots;
  } else for (let i = 0; i < n; i++) {
    const v = m.v[i];
    if (v == null) { cells += `<rect class="${m.grade[i] ? "g" : "n"}" ${at(i)}/>`; continue; } nv++;
    const beyond = up ? v >= det.limit : v <= det.limit, marg = !beyond && !m.cut[i] && (up ? v >= line : v <= line);
    if (marg) nm++;
    cells += `<rect class="${m.grade[i] ? "g" : beyond ? "b" : m.cut[i] ? "x" : marg ? "m" : "s"}" ${at(i)}/>`;
  }
  return { svg: `<svg class="mmap" viewBox="0 0 ${(nx * c).toFixed(0)} ${(ny * c).toFixed(0)}" style="max-width:${W}px">${cells}${edges ? `<path class="ge" d="${edges}"/>` : ""}</svg>`, nm, nv };
}
function drawMonMap(det, line) {
  const S = MON.sel;
  if (S && S.data) return drawMonMulti(det, line);
  const m = (MON.egg && MON.egg.map) || det.map, r = monMapSvg(det, m, line, 300);
  $("#mmap").innerHTML = `${r.svg}
    <div class="mleg"><span><i class="s"></i>안정범위</span><span><i class="m"></i>마지널</span><span><i class="g"></i>${esc(det.grade)} 원소</span><span><i class="b"></i>기준 밖</span><span><i class="x"></i>끊긴 값</span><span><i class="n"></i>측정 안 함</span>${m.grid ? `<span><i class="gb"></i>그리드 경계</span>` : ""}</div>
    <div class="mcap2">이 egg의 마지널 비율 <b>${mpc1(r.nm / Math.max(r.nv, 1))}</b> · 위치가 모여 있든 흩어져 있든 모두 셉니다</div>`;
  drawMonEggNav(det);
}

/* ---- several eggs picked in the scatter: laid over one another on the big map, a few of them as small maps below.
   A small map (or "겹침") puts that one on the big map; the selection stays until it is cleared. ---- */
function drawMonMulti(det, line) {
  const S = MON.sel, D = S.data, E = det.eggs, one = S.view !== "all" ? D.maps.find((m) => m.egg === E.id[S.view]) : null;
  const big = monMapSvg(det, one || D, line, 300);
  // how much of the marginal count sits in the tenth of the places that have most of it (10% = spread evenly)
  const mg = (D.marg[String(MON.k)] || D.marg[(+MON.k).toFixed(1)] || []).slice().sort((a, b) => b - a), tot = mg.reduce((a, b) => a + b, 0);
  const top = mg.slice(0, Math.max(1, Math.round(mg.length * 0.1))).reduce((a, b) => a + b, 0);
  let ry = 0, nf = 0; S.ids.forEach((i) => { ry += E.rate[i]; if (MON.share && MON.share[i] != null && MON.share[i] >= MON.alert) nf++; });
  const tiles = `<button class="mth all ${one ? "" : "on"}" data-v="all"${tip("선택한 egg를 모두 겹쳐 보기")}><span>겹침</span><em>${S.ids.length}개</em></button>`
    + D.maps.map((m) => { const i = E.id.indexOf(m.egg); return `<button class="mth ${S.view === i ? "on" : ""}" data-v="${i}"${tip(`${m.tray ? esc(m.tray) + " · " : ""}egg ${m.no}<br>${esc(det.grade)} 비율 ${mpc1(E.rate[i])}`)}>${monMapSvg(det, m, line, 44).svg}</button>`; }).join("")
    + (S.ids.length > D.maps.length ? `<span class="mthm">외 ${(S.ids.length - D.maps.length).toLocaleString()}개</span>` : "");
  $("#mmap").innerHTML = `${big.svg}
    ${one ? `<div class="mleg"><span><i class="s"></i>안정범위</span><span><i class="m"></i>마지널</span><span><i class="g"></i>${esc(det.grade)} 원소</span><span><i class="b"></i>기준 밖</span><span><i class="x"></i>끊긴 값</span></div>
      <div class="mcap2">이 egg의 마지널 비율 <b>${mpc1(big.nm / Math.max(big.nv, 1))}</b></div>`
    : `<div class="mleg"><span class="oramp"><i></i>마지널이었던 egg 비율 0 → 100%</span><span><i class="og"></i>${esc(det.grade)}가 여러 egg에서 나온 자리</span></div>
      <div class="mcap2">선택 <b>${S.ids.length.toLocaleString()}개</b> · ${esc(det.grade)} 비율 평균 <b>${mpc1(ry / S.ids.length)}</b> · 주의 <b>${nf.toLocaleString()}개</b><br>마지널의 <b>${tot ? mpc(top / tot) : "–"}</b>가 상위 10% 자리에 있음 <small>(고르게 퍼지면 10%)</small></div>`}
    <div class="mths">${tiles}</div>`;
  $$("#mmap .mth").forEach((b) => b.onclick = () => { S.view = b.dataset.v === "all" ? "all" : +b.dataset.v; drawMonMap(det, MON.line); monScatterMark(det); });
  const box = $("#megg");
  if (box) {
    box.innerHTML = `<small class="mono">${one ? `${one.tray ? esc(one.tray) + " · " : ""}egg ${one.no}` : `선택 ${S.ids.length.toLocaleString()}개 겹침`}</small><button class="mclr"${tip("선택을 풀고 egg 한 장 보기로")}>선택 해제</button>`;
    box.querySelector(".mclr").onclick = () => monClearSel();
  }
}
function monClearSel() { if (!MON.sel) return; MON.sel = null; const det = MON.det; drawMonMap(det, MON.line); monScatterMark(det); }
/* a set of eggs (places in the card's egg lists): nearest to the limit first, the first few also as single maps */
async function monPickEggs(list) {
  const det = MON.det, key = MON.key, E = det.eggs; if (!det || !E.id) return;
  const t = monTail(det), up = det.side === "upper";
  const ids = [...new Set(list)].filter((i) => t[i] != null).sort((a, b) => (up ? t[b] - t[a] : t[a] - t[b]));
  if (ids.length < 2) { MON.sel = null; if (ids.length) return monPickEgg(ids[0], true); drawMonMap(det, MON.line); return monScatterMark(det); }
  const at = key.indexOf("|"), box = $("#mmap"); if (box) box.classList.add("wait");
  MON.sel = { ids, data: MON.sel && MON.sel.data, view: "all" }; monScatterMark(det);
  try {
    const data = await api.post("/api/monitor_eggs", { grade: key.slice(0, at), check: key.slice(at + 1), eggs: ids.map((i) => E.id[i]), maps: ids.slice(0, 8).map((i) => E.id[i]) });
    if (MON.key !== key || MON.det !== det || !MON.sel || MON.sel.ids !== ids) return;
    MON.sel.data = data;
    drawMonMap(det, MON.line); monScatterMark(det);
  } catch (e) { MON.sel = null; notify(e.message); drawMonMap(det, MON.line); monScatterMark(det); }
  finally { if (box) box.classList.remove("wait"); }
}

/* ---- which egg is on the map: its name, and a step to the next egg toward (or away from) the limit ---- */
const monEggAt = (det) => (MON.sel ? (MON.sel.view === "all" ? -1 : MON.sel.view) : MON.egg ? MON.egg.i : det.map && det.map.i != null ? det.map.i : -1);
/* the limit-side tail of every egg: what the eggs are ordered by, and what "beyond the line" is read from */
function monTail(det) { const q = det.eggs.q; return det.side === "upper" ? q.p95 : q.p5; }
function monEggOrder(det) {
  if (det._order) return det._order;
  const t = monTail(det), up = det.side === "upper", has = det.map_eggs ? new Set(det.map_eggs) : null;
  const o = []; for (let i = 0; i < t.length; i++) if (t[i] != null && (!has || has.has(i))) o.push(i);
  o.sort((a, b) => (up ? t[a] - t[b] : t[b] - t[a]));            // last = nearest to the limit
  return (det._order = o);
}
function drawMonEggNav(det) {
  const box = $("#megg"); if (!box) return;
  const m = (MON.egg && MON.egg.map) || det.map, i = monEggAt(det);
  if (!det.eggs.q || i < 0) { box.innerHTML = `<small>표본 중 이 등급이 나온 egg 하나</small>`; return; }
  const o = monEggOrder(det), at = o.indexOf(i), n = o.length;
  box.innerHTML = `<small class="mono">${m.tray ? esc(m.tray) + " · " : ""}egg ${m.no != null ? m.no : ""}</small>
    <span class="mstep"><button data-d="-1" ${at <= 0 ? "disabled" : ""}${tip("한계에서 더 먼 egg")} aria-label="한계에서 더 먼 egg">‹</button><em class="mono"${tip(`한계 쪽 꼬리값 순서 (${n}이 한계에 가장 가까움)${det.map_eggs ? "<br>데모에는 일부 egg의 맵만 들어 있습니다" : ""}`)}>${at + 1}/${n}</em><button data-d="1" ${at < 0 || at >= n - 1 ? "disabled" : ""}${tip("한계에 더 가까운 egg")} aria-label="한계에 더 가까운 egg">›</button></span>`;
  $$("#megg button").forEach((b) => b.onclick = () => { const k = o[(at < 0 ? 0 : at) + +b.dataset.d]; if (k != null) monPickEgg(k); });
}
/* another egg on the map: asked for once, then the map and the ring in the scatter move together */
async function monPickEgg(i, redraw) {
  const det = MON.det, key = MON.key; if (!det || !det.eggs.id) return;
  const had = !!MON.sel; MON.sel = null;
  if (i === monEggAt(det)) { if (had || redraw) { drawMonMap(det, MON.line); monScatterMark(det); } return; }
  if (det.map && det.map.i === i) { MON.egg = null; drawMonMap(det, MON.line); monScatterMark(det); return; }
  const at = key.indexOf("|"), box = $("#mmap"); if (box) box.classList.add("wait");
  try {
    const map = await api.get(`/api/monitor_egg?grade=${encodeURIComponent(key.slice(0, at))}&check=${encodeURIComponent(key.slice(at + 1))}&egg=${det.eggs.id[i]}`);
    if (MON.key !== key || MON.det !== det) return;
    MON.egg = { i, map };
    drawMonMap(det, MON.line); monScatterMark(det);
  } catch (e) { notify(e.message); }
  finally { if (box) box.classList.remove("wait"); }
}

/* ---- every egg of the sample as one point: where its values sit (median and tails) against the share of it that has the grade ----
   One limit: the point is the limit-side tail, the band runs back to the median. Both limits: the point is the
   median, the band runs to both tails and each tail has its own curve. The curve is the mean share over value bins. */
let MON_XMODE = "tail";
function monBinned(xv, yv, idx) {
  const o = idx.slice().sort((a, b) => xv[a] - xv[b]), n = o.length, nb = Math.max(3, Math.min(14, Math.floor(n / 20))), out = [];
  for (let b = 0; b < nb; b++) {
    const s = Math.floor(b * n / nb), e = Math.floor((b + 1) * n / nb); if (e - s < 3) continue;
    let sx = 0, sy = 0, sy2 = 0; for (let k = s; k < e; k++) { sx += xv[o[k]]; sy += yv[o[k]]; sy2 += yv[o[k]] * yv[o[k]]; }
    const m = e - s, my = sy / m;
    out.push({ x: xv[o[s + (m >> 1)]], y: my, se: Math.sqrt(Math.max(sy2 / m - my * my, 0) / m) });
  }
  return out;
}
function drawMonScatter(det, line, share) {
  const E = det.eggs, Q = E.q, y = E.rate, n = y.length, D = det.dist, up = det.side === "upper";
  const both = D.lower != null && D.upper != null, tailMode = MON_XMODE === "tail";
  const idx = []; for (let i = 0; i < n; i++) if (Q.p50[i] != null && Q.p5[i] != null && Q.p95[i] != null) idx.push(i);
  const box = $("#mscat");
  if (idx.length < 5) { box.innerHTML = `<div class="empty">egg가 너무 적어 그릴 수 없습니다</div>`; return; }
  const tail = up ? Q.p95 : Q.p5;
  // what the point is, and where its band runs
  const px = tailMode && !both ? tail : Q.p50;
  const b0 = tailMode && !both ? (up ? Q.p50 : Q.p5) : Q.p5, b1 = tailMode && !both ? (up ? Q.p95 : Q.p50) : Q.p95;
  const W = 620, H = 340, L = 50, R = 14, T = 20, B = 40;
  const srt = (a) => idx.map((i) => a[i]).sort((p, q) => p - q), qt = (s, f) => s[Math.min(s.length - 1, Math.max(0, Math.round(f * (s.length - 1))))];
  let lo = qt(srt(b0), 0.01), hi = qt(srt(b1), 0.99);
  // the line and the limit it belongs to are always in view; the limit on the far side only when it is near the eggs
  // (otherwise it would squeeze them into a corner: it is then named at the edge instead)
  const span0 = hi - lo || 1, far = up ? D.lower : D.upper, farIn = both && far != null && (up ? lo - far : far - hi) <= 0.6 * span0;
  [line, up ? D.upper : D.lower, farIn ? far : null].forEach((v) => { if (v != null) { lo = Math.min(lo, v); hi = Math.max(hi, v); } });
  const pad = (hi - lo || 1) * 0.05; lo -= pad; hi += pad;
  const ys = srt(y), ymax = Math.max(qt(ys, 0.995) * 1.12, 0.004);
  const X = scale(lo, hi, L, W - R), Y = (p) => T + (H - T - B - 7) * (1 - Math.sqrt(Math.max(Math.min(p, ymax), 0) / ymax));
  // marks on a canvas (there may be thousands), everything that is read or pressed on the layer above
  const cv = document.createElement("canvas"), sc = 2; cv.width = W * sc; cv.height = H * sc;
  const g = cv.getContext("2d"); g.scale(sc, sc); g.save(); g.beginPath(); g.rect(L, T, W - L - R, H - T - B); g.clip();
  // the cloud: where the eggs are. Every egg adds one soft blob, so it is dense where they gather and thins out in
  // every direction. (The spread inside an egg is drawn only for the egg under the pointer or on the map.)
  const blob = document.createElement("canvas"), br = 18; blob.width = blob.height = br * 2 * sc;
  const bg = blob.getContext("2d"), grd = bg.createRadialGradient(br * sc, br * sc, 0, br * sc, br * sc, br * sc);
  grd.addColorStop(0, "rgba(102,96,92,1)"); grd.addColorStop(0.55, "rgba(102,96,92,.42)"); grd.addColorStop(1, "rgba(102,96,92,0)");
  bg.fillStyle = grd; bg.fillRect(0, 0, br * 2 * sc, br * 2 * sc);
  g.globalAlpha = Math.max(0.02, Math.min(0.15, 1.9 / Math.sqrt(idx.length)));
  idx.forEach((i) => g.drawImage(blob, X(px[i]) - br, Y(y[i]) - br, br * 2, br * 2));
  g.globalAlpha = 1;
  if (both && tailMode) {      // both limits: the two tails as their own faint points, so each side has its cloud and curve
    g.fillStyle = `rgba(0,145,156,${Math.max(0.14, Math.min(0.34, 90 / idx.length)).toFixed(2)})`;
    idx.forEach((i) => { [Q.p5[i], Q.p95[i]].forEach((v) => { g.beginPath(); g.arc(X(v), Y(y[i]), 1.5, 0, 6.3); g.fill(); }); });
  }
  // eggs at or over the alert level (the ones that get a warning) in the line's colour, the rest grey
  const flag = (i) => share && share[i] != null && share[i] >= MON.alert, al = Math.max(0.4, Math.min(0.75, 260 / idx.length));
  g.fillStyle = `rgba(102,96,92,${al.toFixed(2)})`;
  idx.forEach((i) => { if (!flag(i)) { g.beginPath(); g.arc(X(px[i]), Y(y[i]), 2.3, 0, 6.3); g.fill(); } });
  g.fillStyle = `rgba(200,106,0,${Math.min(al + 0.2, 0.9).toFixed(2)})`;
  idx.forEach((i) => { if (flag(i)) { g.beginPath(); g.arc(X(px[i]), Y(y[i]), 2.6, 0, 6.3); g.fill(); } });
  g.restore();
  // response curves
  const curve = (xv, cls, label, anchorEnd) => {
    const b = monBinned(xv, y, idx); if (b.length < 3) return "";
    const upb = b.map((p) => `${X(p.x).toFixed(1)},${Y(p.y + 1.96 * p.se).toFixed(1)}`), dn = b.slice().reverse().map((p) => `${X(p.x).toFixed(1)},${Y(Math.max(p.y - 1.96 * p.se, 0)).toFixed(1)}`);
    const e = anchorEnd ? b[b.length - 1] : b[0];
    return `<polygon class="band ${cls}" points="${upb.concat(dn).join(" ")}"/><polyline class="rc ${cls}" points="${b.map((p) => `${X(p.x).toFixed(1)},${Y(p.y).toFixed(1)}`).join(" ")}"/>
      ${label ? `<text class="cl ${cls}" x="${(X(e.x) + (anchorEnd ? -6 : 6)).toFixed(1)}" y="${Math.max(Y(e.y) - 9, T + 24).toFixed(1)}" text-anchor="${anchorEnd ? "end" : "start"}">${label}</text>` : ""}`;
  };
  const curves = !tailMode ? curve(Q.p50, "", "구간 평균", up)
    : both ? curve(Q.p5, up ? "sub" : "", "하한 쪽 꼬리 p5", false) + curve(Q.p95, up ? "" : "sub", "상한 쪽 꼬리 p95", true)
      : curve(tail, "", "구간 평균", up);
  const yt = [0, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.4, 0.7, 1].filter((p) => p <= ymax), keep = [];
  yt.forEach((p) => { if (!keep.length || Y(keep[keep.length - 1]) - Y(p) >= 22) keep.push(p); });
  const grid = keep.map((p) => `<line class="gr" x1="${L}" x2="${W - R}" y1="${Y(p).toFixed(1)}" y2="${Y(p).toFixed(1)}"/><text class="ax" x="${L - 6}" y="${(Y(p) + 3.5).toFixed(1)}" text-anchor="end">${(p * 100).toFixed(p && p < 0.01 ? 1 : 0)}%</text>`).join("");
  const xt = niceTicks(lo, hi, 6).filter((t) => t >= lo && t <= hi).map((t) => `<text class="ax" x="${X(t).toFixed(1)}" y="${H - B + 14}" text-anchor="middle">${fmt(t, 3)}</text>`).join("");
  const vl = (v, cls, label, dy) => (v == null || v < lo || v > hi ? "" : `<line class="${cls}" x1="${X(v).toFixed(1)}" x2="${X(v).toFixed(1)}" y1="${T}" y2="${H - B}"/><text class="vl ${cls}" x="${(X(v) + (X(v) > W * 0.7 ? -5 : 5)).toFixed(1)}" y="${T + 12 + dy}" text-anchor="${X(v) > W * 0.7 ? "end" : "start"}">${label}</text>`);
  const edge = both && !farIn ? `<text class="vl lim" x="${up ? L + 5 : W - R - 5}" y="${T + 12}" text-anchor="${up ? "start" : "end"}">${up ? `← 판정 하한 ${fmt(far, 4)}` : `판정 상한 ${fmt(far, 4)} →`}</text>` : "";
  const lims = (up || both ? vl(D.upper, "lim", "판정 상한", 0) : "") + (!up || both ? vl(D.lower, "lim", "판정 하한", 0) : "") + edge;
  const xl = tailMode ? (both ? "egg의 값 · 점 = 중앙값, 옅은 점 = 양쪽 꼬리 (p5 · p95)" : `egg의 값 · 점 = ${up ? "상위 5% 꼬리 (p95)" : "하위 5% 꼬리 (p5)"}`) : "egg의 값 · 점 = 중앙값";
  box.innerHTML = `<div class="mscw"><svg class="mscat" viewBox="0 0 ${W} ${H}">
      <rect class="pl" x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}"/>${grid}${xt}
      <text class="at" x="${(L + W - R) / 2}" y="${H - 6}" text-anchor="middle">${xl}</text>
      <text class="at" x="12" y="${(T + H - B) / 2}" text-anchor="middle" transform="rotate(-90 12 ${(T + H - B) / 2})">egg의 ${esc(det.grade)} 비율</text>
      <g id="mscurve">${curves}</g>${lims}${vl(line, "mon", "모니터링선", 15)}<g id="mschov"></g><g id="mscsel"></g><rect id="mscrub" class="rub" style="display:none"/>
      <rect class="hit" x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}"/></svg></div><div class="mcap2" id="msccap"></div>`;
  box.querySelector(".mscw").prepend(cv);
  // the two groups the definition makes: eggs that get a warning and the rest
  let no = 0, so = 0, ni = 0, si = 0;
  idx.forEach((i) => { if (flag(i)) { no++; so += y[i]; } else { ni++; si += y[i]; } });
  $("#msccap").innerHTML = `<span class="mleg scl"><span><i class="f"></i>주의 egg <b>${no.toLocaleString()}개</b>${no ? ` · ${esc(det.grade)} 비율 평균 <b>${mpc1(so / no)}</b>` : ""}</span><span><i class="u"></i>그 외 <b>${ni.toLocaleString()}개</b>${ni ? ` · 평균 <b>${mpc1(si / ni)}</b>` : ""}</span></span>`;
  // nearest egg under the pointer: named on hover, put on the map on a press
  const svg = box.querySelector("svg"), hit = box.querySelector(".hit"), T0 = $("#tooltip");
  const near = (ev) => {
    const r = svg.getBoundingClientRect(), mx = (ev.clientX - r.left) / r.width * W, my = (ev.clientY - r.top) / r.height * H;
    const pick = (list) => { let best = -1, bd = 14 * 14; for (const i of list) { if (px[i] == null) continue; const dx = X(px[i]) - mx, dy = Y(y[i]) - my, d = dx * dx + dy * dy; if (d < bd) { bd = d; best = i; } } return best; };
    const m = det.map_eggs ? pick(det.map_eggs) : -1;          // demo: an egg that has a map wins over its neighbours
    return m >= 0 ? m : pick(idx);
  };
  const can = (i) => !det.map_eggs || det.map_eggs.includes(i);        // demo: only the eggs whose map the page carries
  const base = () => (MON.sel ? MON.sel.ids.slice() : monEggAt(det) >= 0 ? [monEggAt(det)] : []);
  let drag = null;
  const pt = (ev) => { const r = svg.getBoundingClientRect(); return [(ev.clientX - r.left) / r.width * W, (ev.clientY - r.top) / r.height * H]; };
  hit.onmousemove = (ev) => {
    if (drag) return;
    const i = near(ev); hit.style.cursor = i >= 0 ? "pointer" : "crosshair";
    $("#mschov").innerHTML = i < 0 ? "" : `<line class="hovb" x1="${X(b0[i]).toFixed(1)}" x2="${X(b1[i]).toFixed(1)}" y1="${Y(y[i]).toFixed(1)}" y2="${Y(y[i]).toFixed(1)}"/><circle class="hovc" cx="${X(px[i]).toFixed(1)}" cy="${Y(y[i]).toFixed(1)}" r="5"/>`;
    if (i < 0) { if (T0) T0.style.display = "none"; return; }
    if (T0) {
      T0.innerHTML = `<b>${esc(det.grade)} 비율 ${mpc1(y[i])}</b>${flag(i) ? ` · <b>주의</b>` : ""}${share && share[i] != null ? `<br>마지널 비율 ${mpc1(share[i])}` : ""}<br>중앙값 ${fmt(Q.p50[i], 4)} · p5 ${fmt(Q.p5[i], 4)} · p95 ${fmt(Q.p95[i], 4)}${det.map ? (can(i) ? "<br><small>누르면 이 egg의 맵 · Shift+클릭으로 함께 선택</small>" : "<br><small>데모에는 이 egg의 맵이 없습니다</small>") : ""}`;
      T0.style.display = "block"; T0.style.left = Math.min(ev.clientX + 16, innerWidth - T0.offsetWidth - 10) + "px"; T0.style.top = Math.min(ev.clientY + 16, innerHeight - T0.offsetHeight - 10) + "px";
    }
  };
  hit.onmouseleave = () => { if (T0) T0.style.display = "none"; $("#mschov").innerHTML = ""; };
  hit.onmousedown = (ev) => {
    if (!det.map || ev.button !== 0) return;
    const p0 = pt(ev), rb = $("#mscrub"); drag = { p0, moved: false }; ev.preventDefault();
    const move = (e) => {
      const p = pt(e); if (!drag.moved && Math.hypot(p[0] - p0[0], p[1] - p0[1]) < 5) return;
      drag.moved = true; if (T0) T0.style.display = "none"; $("#mschov").innerHTML = "";
      const x0 = Math.max(L, Math.min(p0[0], p[0])), x1 = Math.min(W - R, Math.max(p0[0], p[0])), y0 = Math.max(T, Math.min(p0[1], p[1])), y1 = Math.min(H - B, Math.max(p0[1], p[1]));
      drag.box = [x0, y0, x1, y1]; rb.setAttribute("x", x0); rb.setAttribute("y", y0); rb.setAttribute("width", Math.max(x1 - x0, 0)); rb.setAttribute("height", Math.max(y1 - y0, 0)); rb.style.display = "block";
    };
    const up = (e) => {
      window.removeEventListener("mousemove", move); window.removeEventListener("mouseup", up); rb.style.display = "none";
      const d = drag; drag = null;
      if (d.moved && d.box) {                                           // everything inside the box
        const [x0, y0, x1, y1] = d.box, inside = idx.filter((i) => { const cx = X(px[i]), cy = Y(y[i]); return cx >= x0 && cx <= x1 && cy >= y0 && cy <= y1; });
        const ok = inside.filter(can);
        if (!ok.length) return inside.length ? notify("데모에는 이 egg들의 맵이 들어 있지 않습니다 (고리로 표시된 egg만)", false) : (e.shiftKey ? null : monClearSel());
        return monPickEggs(e.shiftKey ? base().concat(ok) : ok);
      }
      const i = near(e);
      if (i < 0) return e.shiftKey ? null : monClearSel();
      if (!can(i)) return notify("데모에는 이 egg의 맵이 들어 있지 않습니다 (고리로 표시된 egg만)", false);
      if (!e.shiftKey) return monPickEgg(i);
      const cur = base(), at = cur.indexOf(i);                           // shift: in or out of the selection
      if (at >= 0) cur.splice(at, 1); else cur.push(i);
      return monPickEggs(cur);
    };
    window.addEventListener("mousemove", move); window.addEventListener("mouseup", up);
  };
  det._sc = { X, Y, px, b0, b1, y };
  monScatterMark(det);
}
/* the ring on the egg that is on the map (and, in the demo, a faint ring on the eggs that have a map) */
/* the marks on top of the points: rings on the picked eggs, and for the egg on the map its own spread */
function monScatterMark(det) {
  const g = $("#mscsel"), s = det._sc; if (!g || !s) return;
  const i = monEggAt(det), at = (k) => `cx="${s.X(s.px[k]).toFixed(1)}" cy="${s.Y(s.y[k]).toFixed(1)}"`;
  const picked = MON.sel ? MON.sel.ids.filter((k) => k !== i && s.px[k] != null) : [], inSel = new Set(picked);
  const have = det.map_eggs ? det.map_eggs.filter((k) => k !== i && !inSel.has(k) && s.px[k] != null).map((k) => `<circle class="has" ${at(k)} r="4.5"/>`).join("") : "";
  // the egg on the map: its ring, and the spread of its values (the same band the pointer shows for any egg)
  const own = i < 0 || s.px[i] == null ? "" : `<line class="selb" x1="${s.X(s.b0[i]).toFixed(1)}" x2="${s.X(s.b1[i]).toFixed(1)}" y1="${s.Y(s.y[i]).toFixed(1)}" y2="${s.Y(s.y[i]).toFixed(1)}"/>
    <circle class="sel" ${at(i)} r="6.5"/><circle class="seld" ${at(i)} r="2.6"/>`;
  g.innerHTML = have + picked.map((k) => `<circle class="pk" ${at(k)} r="4.8"/>`).join("") + own;
}

/* ---- Warning curve: every alert level of the line in use, as (burden, Warning rate). The orange point is the level
   in use; the faint curves are the other lines; the dotted one ranks the eggs by their median alone. ---- */
function monRoc(x, w) {
  const o = []; let a = 0, b = 0;
  for (let i = 0; i < x.length; i++) { if (x[i] == null || !isFinite(x[i])) continue; o.push(i); if (w[i]) a++; else b++; }
  if (!a || !b) return null;
  o.sort((p, q) => x[q] - x[p]);
  const pts = [{ t: Infinity, bur: 0, cap: 0 }]; let fa = 0, fb = 0;
  for (let k = 0; k < o.length; k++) {
    if (w[o[k]]) fa++; else fb++;
    if (k === o.length - 1 || x[o[k + 1]] !== x[o[k]]) pts.push({ t: x[o[k]], bur: fb / b, cap: fa / a });
  }
  return pts;
}
function drawMonRoc(det, x, w, cur) {
  const box = $("#mroc"); if (!box) return;
  const main = monRoc(x, w);
  if (!main) { box.innerHTML = `<div class="empty">두 집단 중 한쪽에 egg가 없어 그릴 수 없습니다</div>`; return; }
  const E = det.eggs, W = 300, H = 290, L = 40, R = 12, T = 14, B = 38;
  const xmax = Math.min(1, Math.max(0.3, Math.ceil(((isFinite(cur.bur) ? cur.bur : 0) * 1.6) * 10) / 10));
  const X = scale(0, xmax, L, W - R), Y = scale(0, 1, H - B, T);
  // a step curve: the Warning rate reached at each burden
  const path = (pts) => { let d = "", last = null; for (const p of pts) { if (p.bur > xmax) { if (last) d += `L${X(xmax).toFixed(1)},${Y(last.cap + (p.cap - last.cap) * (xmax - last.bur) / ((p.bur - last.bur) || 1)).toFixed(1)}`; break; } d += `${d ? "L" : "M"}${X(p.bur).toFixed(1)},${Y(p.cap).toFixed(1)}`; last = p; } return d; };
  let others = "", med = "";
  if (!det.mix) {
    const S = MON.unit === "grid" ? E.gshares : E.shares;
    det.lines.forEach((k) => { if (k === MON.k) return; const s = S[String(k)] || S[(+k).toFixed(1)], r = s && monRoc(s, w); if (r) others += `<path class="oth" d="${path(r)}"><title>${k}σ 선</title></path>`; });
    if (E.q) { const m = monRoc(E.q.p50.map((v) => (v == null ? null : det.side === "upper" ? v : -v)), w); if (m) med = `<path class="med" d="${path(m)}"/>`; }
  }
  const tx = niceTicks(0, xmax, 4).filter((t) => t >= 0 && t <= xmax + 1e-9);
  const gx = tx.map((t) => `<text class="ax" x="${X(t).toFixed(1)}" y="${H - B + 14}" text-anchor="middle">${(t * 100).toFixed(0)}%</text>`).join("");
  const gy = [0, 0.25, 0.5, 0.75, 1].map((t) => `<line class="gr" x1="${L}" x2="${W - R}" y1="${Y(t).toFixed(1)}" y2="${Y(t).toFixed(1)}"/><text class="ax" x="${L - 6}" y="${(Y(t) + 3.5).toFixed(1)}" text-anchor="end">${t * 100}%</text>`).join("");
  const ok = isFinite(cur.bur) && isFinite(cur.cap), cx = ok ? X(Math.min(cur.bur, xmax)) : 0, cy = ok ? Y(cur.cap) : 0;
  const tg = det.burden_target, tgl = tg != null && tg <= xmax ? `<line class="tg" x1="${X(tg).toFixed(1)}" x2="${X(tg).toFixed(1)}" y1="${T}" y2="${H - B}"/><text class="ax" x="${(X(tg) + 4).toFixed(1)}" y="${H - B - 5}">부담 목표</text>` : "";
  box.innerHTML = `<svg class="mroc" viewBox="0 0 ${W} ${H}"><rect class="pl" x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}"/>${gy}${gx}${tgl}
      <line class="rnd" x1="${X(0)}" y1="${Y(0)}" x2="${X(xmax)}" y2="${Y(xmax)}"/>
      ${others}${med}<path class="cur" d="${path(main)}"/>
      ${ok ? `<circle class="now" cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="5.5"/>` : ""}
      <text class="at" x="${(L + W - R) / 2}" y="${H - 6}" text-anchor="middle">부담률 (그 외 egg 중 주의)</text>
      <text class="at" x="11" y="${(T + H - B) / 2}" text-anchor="middle" transform="rotate(-90 11 ${(T + H - B) / 2})">Warning률</text>
      <rect class="hit" x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}"/></svg>
    <div class="mcap2">${ok ? `지금 기준 · 부담 <b>${mpc(cur.bur, cur.bur < 0.1 ? 1 : 0)}</b> → Warning <b>${mpc(cur.cap)}</b>` : ""}</div>
    <div class="mleg rocl"><span><i class="c"></i>${det.mix ? "혼합 지수" : `${MON.k}σ 선`}</span>${others ? `<span><i class="o"></i>다른 선</span>` : ""}${med ? `<span><i class="d"></i>중앙값만으로</span>` : ""}<span><i class="r"></i>무작위</span></div>`;
  // a press on the plot: the alert level whose burden is nearest to where it was pressed
  const svg = box.querySelector("svg"), hit = box.querySelector(".hit");
  hit.onclick = (ev) => {
    const r = svg.getBoundingClientRect(), bx = Math.max(0, ((ev.clientX - r.left) / r.width * W - L) / (W - R - L) * xmax);
    let best = null; for (const p of main) if (isFinite(p.t) && (!best || Math.abs(p.bur - bx) < Math.abs(best.bur - bx))) best = p;
    if (best && best.t !== MON.alert) { MON.alert = best.t; paintMon(); }
  };
}

function drawMonHist(det, line) {
  // the same chart and the same views as the signal explorer; the band runs from the monitoring line to the limit
  const D = det.dist, good = D.good || "정상";
  histCompare($("#mhist"), { edges: D.edges, counts: { [good]: D.good_counts, [det.grade]: D.grade_counts }, good_grade: good, grade: det.grade,
    lower: D.lower, upper: D.upper, sigma_good: det.sigma, k_sigma: MON.k, side: det.side, mline: line });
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

/* where the definitions stand, as one bar: grades confirmed, with candidates only, on hold, untouched.
   The grades themselves open on demand (the ones still to do first) */
function monProgress(d) {
  const dec = d.decisions || {}, keys = Object.keys(dec), grades = [...new Set((d.rows || []).map((r) => r.group_grade))];
  const kind = (g) => { const ss = keys.filter((k) => k.startsWith(g + "|")).map((k) => dec[k].status); return ss.includes("confirmed") ? "ok" : ss.includes("candidate") ? "ca" : ss.includes("hold") ? "ho" : "no"; };
  const by = { ok: [], ca: [], ho: [], no: [] };
  grades.forEach((g) => by[kind(g)].push(g));
  const name = { ok: "확정", ca: "후보만", ho: "보류만", no: "정의 없음" }, n = grades.length || 1;
  const chip = (g, k) => `<a class="mgs ${k === "ok" ? "ok" : k === "ca" ? "ca" : ""}" href="#monitor/${encodeURIComponent(g)}">${gdot(g)}<b class="mono">${esc(g)}</b></a>`;
  const next = by.ca[0] || by.no[0] || by.ho[0] || null;
  return { grades, by, next, done: by.ok.length,
    html: `<div class="mpg"><div class="mpgbar">${["ok", "ca", "ho"].map((k) => `<i class="${k}" style="width:${(by[k].length / n * 100).toFixed(1)}%"></i>`).join("")}</div>
      <div class="mpgk">${["ok", "ca", "ho", "no"].map((k) => `<span><i class="${k}"></i>${name[k]} <b>${by[k].length}</b></span>`).join("")}
        <details class="mpgd"><summary>등급 보기</summary>${["no", "ca", "ho", "ok"].filter((k) => by[k].length).map((k) => `<div><small>${name[k]}</small><div class="mgsw">${by[k].map((g) => chip(g, k)).join("")}</div></div>`).join("")}</details></div></div>` };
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
      ${miss.length ? `<small>못 잡은 예: ${miss.map((r) => `<a class="lnk mono" href="#signals?c=case1_weak">${esc(r.group_grade)}×${midName(r.check_code, 26)}</a>`).join(" · ")}${own.length - hit.length > miss.length ? " …" : ""}</small>` : ""}</div>` : "";
  if (d && d.available && (d.rows || []).length) {      // the work as four steps, the one to continue marked
    const P = monProgress(d), strong = rows.filter((r) => r.score > 0 && r.case_type !== "screened"), res = (STATUS && STATUS.results) || {};
    const nConf = Object.values(d.decisions || {}).filter((v) => v.status === "confirmed").length, left = P.grades.length - P.done;
    const top = document.createElement("div");
    top.className = "card ovsteps";
    top.innerHTML = `<a href="#run"><small>① 분석</small><b>${res.units != null ? "집계됨" : "–"}</b><span>${res.units != null ? `tray ${res.units.toLocaleString()}개` : "실행에서 시작"}</span></a>
      <a href="#signals"><small>② 신호 확인</small><b>${strong.length.toLocaleString()}<em>쌍</em></b><span>신규 아이템 ${strong.filter((r) => r.case_type === "case3").length} · 가비지 제외 ${rows.filter((r) => r.case_type === "screened").length}</span></a>
      <a class="${left ? "go" : ""}" href="#monitor${P.next ? "/" + encodeURIComponent(P.next) : ""}"><small>③ 모니터링 정의</small><b>${P.done}<em>/ ${P.grades.length} 등급 확정</em></b>
        <div class="mpgbar">${["ok", "ca", "ho"].map((k) => `<i class="${k}" style="width:${(P.by[k].length / (P.grades.length || 1) * 100).toFixed(1)}%"></i>`).join("")}</div><span class="nx">${left && P.next ? `이어서 하기 → ${esc(P.next)}` : "모든 등급 확정"}</span></a>
      <a href="#decided"><small>④ 내보내기</small><b>${nConf}<em>건 확정</em></b><span>확정 목록 · 엑셀 · 근거 패키지</span></a>`;
    $("#view").prepend(top);
  }
  const body = "";
  if (!self) return;
  const el = document.createElement("div");
  el.className = "card ovmon";
  el.innerHTML = body + self;
  $("#view").appendChild(el);
}

/* ------------------------------------------------------------ decided list */
/* ---- the definition card as a panel on the right of whatever screen is open (no change of screen) ---- */
function closeDefDrawer() { const el = $("#defdrawer"); if (el) el.remove(); MON.drawer = false; MON.onDrawer = null; }
async function openDefDrawer(key, onChange) {
  const d = MON.data || await loadMonitor(), r = (d.rows || []).find((x) => mkey(x) === key);
  if (!r) { notify("이 쌍은 모니터링 후보로 계산되지 않았습니다 (등급별 상위 후보만 계산합니다)", false); return; }
  closeDefDrawer();
  const el = document.createElement("div");
  el.id = "defdrawer"; el.className = "defdrawer";
  el.innerHTML = `<div class="ddbar"><b>모니터링 정의</b><button class="btn sm ghost" id="ddclose">닫기 ✕</button></div><div class="mdet" id="mdet"><div class="empty loading"><span class="spin"></span>불러오는 중…</div></div>`;
  document.body.appendChild(el);
  $("#ddclose").onclick = closeDefDrawer;
  MON.drawer = true; MON.onDrawer = onChange || null; MON.grade = r.group_grade; MON.key = key; MON.k = MON.alert = null;
  loadMonDetail();
}
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("#defdrawer")) closeDefDrawer(); });
window.addEventListener("hashchange", () => closeDefDrawer());

/* names alike by their '_' tokens (the rule of the pipeline) */
const nameAlike = (a, b) => { const A = new Set(a.toLowerCase().split("_").filter(Boolean)), B = new Set(b.toLowerCase().split("_").filter(Boolean)); let c = 0; A.forEach((t) => { if (B.has(t)) c++; }); const u = A.size + B.size - c; return u ? c / u : 0; };

/* ------------------------------------------------------------ decided list */
async function viewDecided() {
  const d = await loadMonitor(), dec = d.decisions || {}, keys = Object.keys(dec);
  const { grades, state, done } = monState(d);
  const order = ["confirmed", "candidate", "hold", "excluded"];
  const defText = (v) => (v.type === "mix" ? `혼합 지수 ≥ ${(+v.alert).toFixed(2)}` : v.line_k != null ? `${v.side === "upper" ? "상한 −" : "하한 +"}${v.line_k}σ (${fmt(v.line, 3)}) · ${v.unit === "grid" ? "가장 나쁜 그리드의 " : ""}마지널 비율 ≥ ${mpc1(v.alert)}` : "–");
  const tr = (k, s) => {
    const v = dec[k], [g, c] = k.split("|"), t = MTYPE[v.type] || ["", "", ""];
    return `<tr data-k="${esc(k)}"><td>${gdot(g)}<span class="mono">${esc(g)}</span></td><td><a class="lnk mono dopen">${v.type === "mix" ? c.split(" + ").map(wrapName).join(" +<br>") : wrapName(c)}</a></td>
      <td><span class="tag ${t[2]}">${t[0]}</span></td><td>${defText(v)}</td><td class="num">${mpc(v.capture)}${v.val_capture != null ? `<small> · ${mpc(v.val_capture)}</small>` : ""}</td>
      <td class="num">${mpc(v.burden)}${v.val_burden != null ? `<small> · ${mpc(v.val_burden)}</small>` : ""}</td><td class="memo">${esc(v.memo || "")}</td>
      <td><select class="dsel">${order.map((o) => `<option value="${o}" ${o === s ? "selected" : ""}>${MSTAT[o][0]}</option>`).join("")}<option value="">지우기</option></select></td></tr>`;
  };
  const table = (rows) => `<table class="dtbl"><colgroup><col style="width:84px"><col style="width:27%"><col style="width:112px"><col style="width:24%"><col style="width:104px"><col style="width:104px"><col><col style="width:92px"></colgroup><thead><tr><th>등급</th><th>항목</th><th>유형</th><th>정의</th><th class="num">Warning률<small> · 뒤 기간</small></th><th class="num">부담률<small> · 뒤 기간</small></th><th>메모</th><th>판단</th></tr></thead><tbody>${rows}</tbody></table>`;
  let body = "";
  if (!keys.length) body = `<div class="empty">아직 담은 정의가 없습니다 · <a class="lnk" href="#monitor">모니터링 정의</a>에서 후보를 보고 후보 · 확정 · 보류 · 제외로 담으세요</div>`;
  else if (MON.dpivot === "item") {
    // one block per item; items with alike names share a block
    const live = keys.filter((k) => dec[k].status === "confirmed" || dec[k].status === "candidate"), items = [...new Set(live.map((k) => k.split("|")[1]))].sort();
    const groups = [];
    items.forEach((c) => { const gr = groups.find((G) => G.some((o) => nameAlike(o, c) >= 0.6)); if (gr) gr.push(c); else groups.push([c]); });
    groups.sort((a, b) => live.filter((k) => b.includes(k.split("|")[1])).length - live.filter((k) => a.includes(k.split("|")[1])).length);
    body = groups.map((G, gi) => {
      const ks = live.filter((k) => G.includes(k.split("|")[1])).sort(), gs = [...new Set(ks.map((k) => k.split("|")[0]))];
      return `<div class="ditem" data-gi="${gi}"><div class="dih"><b class="mono">${G[0].split(" + ").map(wrapName).join(" + ")}</b>${G.length > 1 ? `<small>외 유사 ${G.length - 1}개: ${G.slice(1).map(wrapName).join(", ")}</small>` : ""}
          <span class="sp"></span>${gs.map((g) => `<span class="gn">${gdot(g)}<span class="mono">${esc(g)}</span></span>`).join("")}
          ${((own) => {      // the ladder runs towards one limit: the grades monitored on that side of this item
            const bySide = {}; own.forEach((k) => { const sd = dec[k].side; if (sd) (bySide[sd] = bySide[sd] || []).push(k.split("|")[0]); });
            const side = Object.keys(bySide).sort((p, q) => bySide[q].length - bySide[p].length)[0], on = side ? [...new Set(bySide[side])] : [];
            const rest = gs.filter((g) => !on.includes(g));
            return on.length > 1 ? `<button class="btn sm dlad" data-c="${esc(G[0])}" data-side="${side}" data-g="${esc(on.join(","))}">값 구간별 등급 보기</button>${rest.length ? `<small>${rest.map(esc).join(", ")}: 반대쪽 기준이라 제외</small>` : ""}` : "";
          })(ks.filter((k) => k.split("|")[1] === G[0] && dec[k].type !== "mix"))}</div>
        <div class="dladbox"></div>${table(ks.map((k) => tr(k, dec[k].status)).join(""))}</div>`;
    }).join("") || `<div class="empty">확정 · 후보로 담은 정의가 없습니다</div>`;
  } else {
    body = order.map((s) => { const ks = keys.filter((k) => dec[k].status === s).sort(); return ks.length ? `<h4 class="dh"><span class="mst ${MSTAT[s][1]}">${MSTAT[s][0]}</span>${ks.length}건</h4>${table(ks.map((k) => tr(k, s)).join(""))}` : ""; }).join("");
  }
  view(`<div class="card"><h3>등급별 정의 현황<small>${grades.length ? `${grades.length}개 등급 중 ${done}개 확정` : ""}</small><span class="sp"></span>
      <button class="btn sm" id="dxl">엑셀로 내보내기</button></h3>${grades.length ? monProgress(d).html : `<span class="mnone">아직 후보가 계산되지 않았습니다</span>`}<div id="dmsg"></div></div>
    <div class="card"><div class="bar" style="margin-bottom:10px"><span class="seg mini" id="dpiv"><button class="${MON.dpivot === "item" ? "" : "on"}" data-v="status">판단별</button><button class="${MON.dpivot === "item" ? "on" : ""}" data-v="item">항목별</button></span>
      <span class="dim" style="font-size:12px">항목을 누르면 이 화면 오른쪽에 정의가 열립니다</span></div>${body}</div>`);
  $$("#dpiv button").forEach((b) => b.onclick = () => { MON.dpivot = b.dataset.v; viewDecided(); });
  $$(".mgs").forEach((a) => { a.removeAttribute("href"); a.style.cursor = "pointer"; a.onclick = () => { const rows = d.rows.filter((r) => r.group_grade === a.querySelector(".mono").textContent), b = monPick(rows); if (b) openDefDrawer(mkey(b), viewDecided); }; });
  $$(".dopen").forEach((a) => a.onclick = () => openDefDrawer(a.closest("tr").dataset.k, viewDecided));
  $$(".dsel").forEach((s) => s.onchange = async () => {
    const k = s.closest("tr").dataset.k;
    try { const out = await api.post("/api/decision", { ...dec[k], key: k, status: s.value }); MON.data.decisions = out.decisions; navCount(); viewDecided(); } catch (e) { notify(e.message); }
  });
  $$(".dlad").forEach((b) => b.onclick = async () => {
    const box = b.closest(".ditem").querySelector(".dladbox");
    if (box.innerHTML) { box.innerHTML = ""; return; }
    box.innerHTML = `<div class="empty loading"><span class="spin"></span>계산 중…</div>`;
    try { drawLadder(box, await api.get(`/api/item_ladder?check=${encodeURIComponent(b.dataset.c)}&side=${b.dataset.side}&grades=${encodeURIComponent(b.dataset.g)}`), dec); }
    catch (e) { box.innerHTML = `<div class="bad-t">${esc(e.message)}</div>`; }
  });
  $("#dxl").onclick = async () => {
    try {
      const r = await api.post("/api/export_excel");
      $("#dmsg").innerHTML = r.ok === false ? `<span class="bad-t">${esc(r.message || "")}</span>` : `<span class="ok-t">내보냈습니다</span> <a class="lnk" href="/download/${encodeURIComponent(r.name || "")}">${esc(r.name || "")}</a> · '모니터링 정의'와 '확정 목록' 시트`;
    } catch (e) { notify(e.message); }
  };
}

/* one item over several grades: the bands of its values towards the limit, the share of eggs with
   each grade per band, and where the kept monitoring lines sit */
function drawLadder(box, L, dec) {
  if (L.note) { box.innerHTML = `<div class="mnone">${esc(MNOTE[L.note] || "계산할 수 없습니다")}</div>`; return; }
  const gs = Object.keys(L.grades), up = L.side === "upper", W = 560, H = 96, e = L.dist.edges, a = L.dist.all, ma = Math.max(1, ...a);
  const X = scale(e[0], e[e.length - 1], 0, W), sx = (k) => X(up ? L.limit - k * L.sigma : L.limit + k * L.sigma);
  const bars = a.map((v, i) => `<rect x="${X(e[i]).toFixed(1)}" y="${(H - 16 - v / ma * (H - 30)).toFixed(1)}" width="${Math.max(1, X(e[i + 1]) - X(e[i]) - 0.6).toFixed(1)}" height="${(v / ma * (H - 30)).toFixed(1)}" fill="#cfe6e3"/>`).join("");
  const cl = (k) => Math.max(-1, Math.min(6, k));      // where each egg group's nearest values (95th percentile) lie
  const zone = L.cuts.slice(0, -1).map((k0, i) => `<rect x="${Math.min(sx(cl(k0)), sx(cl(L.cuts[i + 1]))).toFixed(1)}" y="6" width="${Math.max(1, Math.abs(sx(cl(L.cuts[i + 1])) - sx(cl(k0)))).toFixed(1)}" height="${H - 22}" fill="#c86a00" opacity="${(0.1 + 0.16 * i).toFixed(2)}"/>`).join("");
  const lines = gs.map((g) => { const v = dec[g + "|" + L.check]; if (!v || v.line_k == null) return ""; const x = sx(+v.line_k).toFixed(1); return `<line x1="${x}" x2="${x}" y1="10" y2="${H - 16}" stroke="${gradeColor(g)}" stroke-width="2.2"/><circle cx="${x}" cy="10" r="3.5" fill="${gradeColor(g)}"/>`; }).join("");
  const top = Math.max(0.01, ...gs.flatMap((g) => L.grades[g].filter((v) => v != null)));
  const cell = (g, v) => (v == null ? `<td class="na">–</td>` : `<td><i style="height:${Math.max(2, v / top * 34).toFixed(0)}px;background:${gradeColor(g)};opacity:${(0.35 + 0.65 * v / top).toFixed(2)}"></i><em>${mpc(v)}</em></td>`);
  // a grade "sets in" at the first group where it reaches the middle of its rise; a grade that is as frequent in every group has no place in the order
  const rise = gs.map((g) => { const v = L.grades[g].filter((x) => x != null), lo = Math.min(...v), hi = Math.max(...v); return [g, hi - lo >= 0.2 && L.grades[g][L.grades[g].length - 1] > L.grades[g][0] ? L.grades[g].findIndex((x) => x != null && x >= lo + (hi - lo) / 2) : -1]; });
  const first = rise.filter((x) => x[1] >= 0).sort((p, q) => p[1] - q[1]), flat = rise.filter((x) => x[1] < 0).map((x) => x[0]);
  box.innerHTML = `<div class="dlad2"><svg viewBox="0 0 ${W} ${H}" style="width:100%;max-width:${W}px">${zone}${bars}${lines}
      <line x1="${sx(0).toFixed(1)}" x2="${sx(0).toFixed(1)}" y1="2" y2="${H - 16}" stroke="var(--s4-ink)" stroke-width="1.6" stroke-dasharray="4 3"/>
      <text x="${sx(0).toFixed(1)}" y="${H - 3}" text-anchor="${up ? "end" : "start"}" font-size="11" font-weight="700" fill="var(--s4-ink)">판정 ${up ? "상한" : "하한"}</text></svg>
    <table class="dladt"><thead><tr><th></th>${L.bands.map((b, i) => `<th>${["가장 먼 무리", "", "", "가장 가까운 무리"][i] || "&nbsp;"}<small>${esc(b)} · egg ${L.eggs[i]}개</small></th>`).join("")}</tr></thead>
      <tbody>${gs.map((g) => `<tr><th>${gdot(g)}<span class="mono">${esc(g)}</span></th>${L.grades[g].map((v) => cell(g, v)).join("")}</tr>`).join("")}</tbody></table>
    <div class="mcap2">${first.length > 1 ? `값이 기준에 가까워질수록 <b>${first.map((x) => esc(x[0])).join(" → ")}</b> 순으로 나타납니다 (각 등급의 비율이 오르는 폭의 절반에 처음 이르는 무리 기준)${flat.length ? ` · ${flat.map(esc).join(", ")}: 무리에 따른 차이 없음` : ""}` : first.length === 1 ? `<b>${esc(first[0][0])}</b>는 값이 기준에 가까운 무리에서 늘어납니다${flat.length ? ` · ${flat.map(esc).join(", ")}: 무리에 따른 차이 없음` : ""} · egg마다 값이 기준에 가장 가까이 간 정도(원소의 95번째 백분위)로 네 무리로 나눈 것입니다` : "egg마다 값이 기준에 가장 가까이 간 정도(원소의 95번째 백분위)로 네 무리로 나누고, 무리마다 각 등급이 나온 egg의 비율을 잰 것입니다"} · 색 선 = 담아 둔 모니터링 선</div></div>`;
}

/* confirmed count next to the menu entry */
async function navCount() {
  try {
    const d = MON.data || await loadMonitor(), n = Object.values(d.decisions || {}).filter((v) => v.status === "confirmed").length;
    const badge = (href, text, cls) => {
      const a = $(`#nav a[href="${href}"]`); if (!a) return;
      let b = a.querySelector(".nc"); if (!b) { b = document.createElement("span"); a.appendChild(b); }
      b.className = "nc " + (cls || ""); b.textContent = text;
    };
    badge("#decided", n || "", n ? "ok" : "");
    if ((d.rows || []).length) { const P = monProgress(d), left = P.grades.length - P.done; badge("#monitor", left ? `${left} 남음` : "완료", left ? "todo" : "ok"); }
  } catch (e) { /* the list is optional */ }
}
