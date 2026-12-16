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
/* glossary: short explanations shown on hover (cursor: help) — only for terms that need it */
const GLOSS = {
  "효과 δ": "등급군과 정상군의 값 분포 차이 (2·AUC − 1). −1 ~ 1, 부호는 방향, 크기는 강도. 기간별 값을 합친 뒤 축소한 추정치",
  "δ": "효과 δ: 등급군과 정상군의 값 분포 차이 (−1 ~ 1). 부호는 방향, 크기는 강도",
  "score A": "설명력 점수 = |δ| × 안정성 π. lfsr ≥ 0.05 이거나 π < 0.6 이면 0",
  "가비지 후보": "유의하게 나왔지만 찾으려는 신호가 아니라고 판정한 등급 × 평가항목. 0/1처럼 한 값에 몰린 항목, 효과가 분포와 끊긴 극단값에서만 나오는 항목(급격한 이상치 · 계단형), 효과가 너무 작은 항목. 값이 분포와 이어져 있으면 맵에서 무작위 위치에 흩어져 있어도 빼지 않습니다. 순위에서 빼고 따로 보여 줍니다. 해당 등급의 판정항목은 빼지 않고 표시만 합니다",
  "몸통 효과": "정상 분포의 몸통(중앙값 ± 4 강건 σ) 안에 있는 부품끼리만 비교한 효과 크기. 극단값을 빼고도 차이가 남는지 봅니다",
  "꼬리 기여율": "전체 효과 중 몸통 밖 값이 만든 비율. 1에 가까우면 효과가 극단값에서만 나옵니다",
  "중간값 비율": "몸통과 극단 사이(4~6 강건 σ)에 있는 부품 수 ÷ 극단(6 σ 밖) 부품 수. 0에 가까우면 몸통과 극단 사이가 비어 있는 0/1형입니다",
  "평활 유지율": "각 부품 값을 맵에서 이웃 8개와의 중앙값으로 바꾼 뒤 다시 계산한 효과 ÷ 원래 효과. 무작위 위치에 흩어진 신호(산발형)는 0에 가깝고, 한 영역으로 모인 신호(영역형)는 1 안팎입니다. 유형 표시에만 쓰고 걸러내는 데는 쓰지 않습니다",
  "Moran's I": "맵에서 이웃한 부품끼리 값이 얼마나 비슷한지. 0이면 위치와 무관, 1에 가까울수록 연속적입니다 (참고용)",
  "전이 띠": "극단값 부품에 맞닿은 일반 부품들의 값이 극단 쪽으로 얼마나 치우쳐 있는지 (강건 σ 단위). 0이면 경계가 칼로 자른 듯하고, 클수록 주변에 연속적인 흐름이 있습니다",
  "최소 효과": "효과 크기가 이 값보다 확실히 커야 유의로 봅니다 (효과 − 1.645 × 표준오차 > 최소 효과). 데이터가 아주 많으면 의미 없이 작은 효과도 0과는 구별되기 때문에 둡니다",
  "score C": "마지널 점수: 등급 원소가 기준선 바로 안쪽(마지널 구간)에 정상보다 몇 배 더 몰려 있는지. 기준선에 가까울수록 크게 반영. 구간 안 등급 원소가 10개 미만이면 0",
  "설명력 A": "이 등급을 얼마나 잘 설명하는지 (score A) 순으로 정렬",
  "마지널 위험 C": "등급 원소가 기준선 바로 안쪽에 정상보다 더 몰려 있는 정도(score C) 순으로 정렬",
  "lfsr": "효과 방향이 틀렸을 확률. 작을수록 확실하며 0.05 미만이면 유의",
  "안정성 π": "기간 블록 중 같은 방향의 효과가 나온 비율. 0.6 이상이면 안정",
  "π": "안정성 π: 기간 블록 중 같은 방향의 효과가 나온 비율 (0.6 이상 안정)",
  "n_eff": "달걀 단위로 묶인 상관을 감안한 유효 표본 수",
  "τ²": "tray 간 효과 차이(이질성). 클수록 tray마다 효과가 다름",
  "마지널 σ": "정상군 평균에서 현재 기준선까지의 거리 (정상군 표준편차 단위). 평균 기준이라 꼬리는 더 가까울 수 있음",
  "마지널": "현재 기준선 안쪽으로 정상군 표준편차의 2배 이내 구간. 기준을 조금만 바꿔도 판정이 뒤집히는 영역",
  "기간별 효과": "기간(주) 단위로 계산한 효과 δ 추이. 한 방향으로 꾸준하면 안정적인 신호",
  "유의 항목": "이 등급에서 score A > 0 인 평가항목 수",
  "판정항목": "이 등급을 실제로 판정하는 항목이며 신호도 강함",
  "타 등급 판정": "다른 등급의 판정항목이지만 이 등급과도 강하게 연관됨",
  "신규 후보": "판정항목이 아닌데 신호가 강함 → 새 기준 후보",
  "재검토": "판정항목인데 신호가 약함 → 기준 유지 여부 검토",
  "등급 간 반대": "같은 항목이 등급에 따라 반대 방향으로 작용",
  "높음 ▲": "등급군의 값이 정상군보다 높음",
  "낮음 ▼": "등급군의 값이 정상군보다 낮음",
  "유의 신호": "score A > 0 인 (등급 × 평가항목) 쌍의 수",
  "물량 기준": "신호 강도 × 해당 등급 발생량을 합친 순위. 실제 영향이 큰 항목",
  "강한 신호": "가장 강한 단일 신호 기준 순위. 발생량이 적어도 뚜렷한 항목",
  "기여율": "이 등급 불합격 중 해당 판정항목에서 처음 걸린 비율",
  "AUC": "기준값 하나로 등급군과 정상군을 가르는 능력. 0.5 = 무작위, 1 = 완전 분리",
  "검출": "등급 원소 중 제안 기준에 걸리는 비율",
  "과검": "정상 원소 중 제안 기준에 잘못 걸리는 비율",
  "검증 10구간": "기간을 10구간으로 나눠 다시 계산한 검출률의 최소 ~ 최대",
  "권장점": "모든 목표를 만족하는 구간 안에서 권장점 기준에 따라 고른 기준값",
  "최소 위반점": "목표를 동시에 만족할 수 없을 때 목표 초과량이 가장 작은 기준값",
  "달성 구간": "모든 목표(입력 + 현상 유지)를 동시에 만족하는 기준값 범위",
  "충돌": "각자는 달성할 수 있지만 함께는 달성할 수 없는 목표 쌍",
  "권장점 기준": "달성 구간 안에서 권장점을 고르는 방법. 양품 최대 = 양품률이 가장 높은 점",
  "입력 안 한 등급": "목표를 넣지 않은 등급은 현행 값 × (1 + 허용폭) 이하로 유지하는 것이 자동 목표",
  "영향 등급": "기준을 범위 안에서 움직일 때 0.1% 넘게 변하는 등급 수",
  "주의 등급": "목표를 초과했거나 부작용이 생긴 등급 수",
  "기준 범위 내 변화": "기준값을 범위 끝에서 끝까지 움직였을 때 이 등급의 최대 감소 ~ 최대 증가 (현행 대비)",
  "기준 범위 내": "기준값을 범위 끝에서 끝까지 움직였을 때의 최저 ~ 최고",
  "변화율": "권장점에서의 값 ÷ 현행 − 1",
  "부작용": "현행보다 0.1% 넘게 늘어난 등급",
  "정상 손실": "기준 변경으로 새로 불량 판정되는 정상 원소의 비율",
  "워커": "tray를 병렬로 처리하는 프로세스. 최대 개수(설정) 안에서 메모리 상황에 따라 자동으로 늘거나 줄어듦",
  "메모리": "PC 전체 메모리 사용률. 표시선: 85% 신규 투입 보류 · 90% 워커 축소 · 95% 가장 큰 작업 정지 후 재대기",
  "단위당 예상": "tray 하나를 처리할 때 워커가 쓰는 메모리의 최근 상위값. 여유 메모리가 이보다 커야 새 tray를 시작",
  "DB 동시 조회": "동시에 DB를 조회하는 워커 수 / 상한. 상한을 두면 DB 부하가 일정하게 유지됨",
  "자동 재개": "실행 프로세스가 비정상 종료됐을 때 화면 서버가 자동으로 다시 시작한 횟수 (완료된 tray는 건너뜀)",
  "정상": "메모리 여유가 있어 새 tray를 계속 투입 중",
  "신규 투입 보류": "메모리 사용률이 보류선을 넘어 새 tray 시작을 멈춤. 진행 중인 작업은 계속",
  "워커 축소": "메모리 사용률이 축소선을 넘어 목표 워커 수를 1개 줄임. 다음에 비는 워커부터 정리",
  "긴급 정지": "메모리 사용률이 위험선을 넘어 메모리를 가장 많이 쓰는 작업을 멈추고 다시 대기열에 넣음",
  "판정 등급": "이 평가항목이 판정항목으로 쓰이는 등급",
  "조임": "제안 기준이 현행보다 좁아짐 → 더 많이 걸러냄",
  "완화": "제안 기준이 현행보다 넓어짐 → 덜 걸러냄",
  "변경": "한쪽은 좁아지고 다른 쪽은 넓어짐 (범위 이동)",
  "현행 기준표": "평가환경별 등급 × 아이템 기준(하한·상한). 저장하면 판정 재현 · 마진 · 기준 제안의 ‘현행’ 값으로 쓰임",
  "제안 판정": "채택 권장 = 시간 구간 검증에서 대부분 통과 · 제안 = 목표 충족, 검증 전 · 검토 = 목표 미달이나 다른 등급 상승 · 유지 = 바꿀 필요 없음",
  "보존 기간": "집계 대상 기간(최근 tray 기준). 지난 주차는 월 요약으로 줄이고 tray 결과는 지움",
  "유지": "이 항목 하나만 움직여서는 목표를 맞출 수 없어 현행 기준 그대로 둠 · 스윗스팟에서 다른 항목과 함께 조정해 보세요",
  "처리 속도": "최근 5분 동안 완료된 tray로 계산한 분당 처리 수. 워커 수 · 조회 속도 변화가 5분 안에 반영됨 (tray가 아주 느려 5분에 3개 미만이면 최근 완료 40개 간격으로 계산)",
  "tray당 조회": "tray 1개를 데이터 소스에서 받아오는 시간(최근 값 쪽에 무게를 둔 평균)",
  "꼬리 거리 σ": "정상군 상·하위 0.1% 꼬리에서 기준선까지의 거리 (정상군 σ 단위). 평균 거리(마지널 σ)보다 작으면 꼬리가 기준선에 붙어 있음",
  "주별 추세": "주별 기여율 변화. 불합격이 적은 주는 빼고 건수로 가중해 계산하며, 잡음보다 뚜렷할 때만 증가·감소로 표시",
  "환경 덮어쓰기": "환경1에서 양품 판정인 원소만 환경2 결과로 덮어씀. 환경1의 다른 등급은 그대로 최종",
  "최종 양품률": "양품 등급의 최종 비율. 높을수록 좋으며 목표·유지 대상이 아님",
};
function term(label, key) {
  const t = GLOSS[key || label];
  return t ? `<span class="term" data-tip="<b>${esc(key || label)}</b><br>${esc(t)}">${label}</span>` : label;
}

function tip(html) { return ` data-tip="${esc(html)}"`; }
function legend(items) {
  return `<div class="legend">${items.map((i) => `<span><i class="${i.line ? "ln" : ""}" style="background:${i.color}"></i>${i.term ? term(esc(i.label), i.term) : esc(i.label)}</span>`).join("")}</div>`;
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

let HISTMODE = "core", HISTVIEW = "dens";
function histCore(e, groups, cnt, tot, dist, k, sd) {
  // core = good 0.5–99.5% ∪ grade 5–95% ∪ limits and margin bands; a rare grade's tail never sets the axis
  const n = e.length, span = (g, a, b) => {
    let c = 0, lo = e[0], hi = e[n - 1], fl = false;
    for (let i = 0; i <= n; i++) {
      const prev = c; c += (cnt[g][i] || 0) / tot[g];
      if (!fl && c > a) { lo = e[Math.max(i - 1, 0)]; fl = true; }
      if (prev < b && c >= b) { hi = e[Math.min(i, n - 1)]; break; }
    }
    return [lo, hi];
  };
  const [a0, a1] = span(groups[0], 0.005, 0.995), [b0, b1] = span(groups[1], 0.05, 0.95);
  let lo = Math.min(a0, b0), hi = Math.max(a1, b1);
  const keep = [];
  if (dist.lower != null) keep.push(dist.lower, sd ? dist.lower + k * sd : dist.lower);
  if (dist.upper != null) keep.push(dist.upper, sd ? dist.upper - k * sd : dist.upper);
  keep.forEach((v) => { lo = Math.min(lo, v); hi = Math.max(hi, v); });
  const pad = (hi - lo) * 0.04 || 1e-9;
  return [Math.max(e[0], lo - pad), Math.min(e[n - 1], hi + pad)];
}
function histCompare(el, dist) {
  if (!dist) { el.innerHTML = `<div class="empty">분포 데이터 없음</div>`; return; }
  const e = dist.edges, n = e.length, groups = [dist.good_grade, dist.grade], k = dist.k_sigma || 2, sd = dist.sigma_good;
  const cnt = {}, tot = {};
  groups.forEach((g) => { cnt[g] = dist.counts[g] || []; tot[g] = cnt[g].reduce((a, b) => a + b, 0) || 1; });
  const [clo, chi] = histCore(e, groups, cnt, tot, dist, k, sd);
  const zoomable = (e[n - 1] - e[0]) > 3 * (chi - clo);
  const core = zoomable && HISTMODE === "core";
  const vlo = core ? clo : e[0], vhi = core ? chi : e[n - 1];
  // split bins into in-view (clipped) and outside (gathered per side); counts[0] / counts[n] lie beyond the edges
  const dens = {}, out = { l: { n: {}, lo: Infinity, hi: -Infinity }, r: { n: {}, lo: Infinity, hi: -Infinity } };
  let ymax = 0;
  groups.forEach((g) => {
    dens[g] = []; out.l.n[g] = cnt[g][0] || 0; out.r.n[g] = cnt[g][n] || 0;
    for (let i = 1; i < n; i++) {
      const c = cnt[g][i] || 0, w = e[i] - e[i - 1] || 1e-9, d = c / tot[g] / w;
      if (e[i] <= vlo) { out.l.n[g] += c; if (c) { out.l.lo = Math.min(out.l.lo, e[i - 1]); out.l.hi = Math.max(out.l.hi, e[i]); } continue; }
      if (e[i - 1] >= vhi) { out.r.n[g] += c; if (c) { out.r.lo = Math.min(out.r.lo, e[i - 1]); out.r.hi = Math.max(out.r.hi, e[i]); } continue; }
      dens[g].push({ i, lo: Math.max(e[i - 1], vlo), hi: Math.min(e[i], vhi), rlo: e[i - 1], rhi: e[i], d, n: c, share: c / tot[g] });
      ymax = Math.max(ymax, d);
    }
  });
  const has = (side) => groups.some((g) => out[side].n[g] > 0);
  const view = HISTVIEW, G = dist.grade, O = dist.good_grade;
  const W = el.clientWidth || 640, Hp = 250, mapH = core ? 22 : 0, H = Hp + mapH, T = 14, B = 28;
  const L = 44 + (has("l") ? 26 : 0), R = 10 + (has("r") ? 26 : 0);
  const x = scale(vlo, vhi, L, W - R);
  // rate view: share of grade elements among (good + grade) per bin, Wilson 95% band
  const gbin = {}; dens[O].forEach((b) => { gbin[b.i] = b; });
  const rate = dens[G].map((b) => {
    const n0 = (gbin[b.i] || { n: 0 }).n, m = b.n + n0, z = 1.96;
    if (!m) return { ...b, m, p: null };
    const p = b.n / m, den = 1 + z * z / m, c = (p + z * z / (2 * m)) / den, h = z * Math.sqrt(p * (1 - p) / m + z * z / (4 * m * m)) / den;
    return { ...b, m, p, plo: Math.max(0, c - h), phi: Math.min(1, c + h) };
  });
  const totG = cnt[G].reduce((a, b) => a + b, 0), totO = cnt[O].reduce((a, b) => a + b, 0), base = totG / ((totG + totO) || 1);
  let y, yt;
  if (view === "log") {
    const pos = groups.flatMap((g) => dens[g].map((b) => b.d)).filter((d) => d > 0);
    const lo = Math.max(Math.min(...pos, ymax || 1) * 0.8, (ymax || 1) * 1e-6), l0 = Math.log10(lo), l1 = Math.log10((ymax || 1) * 1.5);
    const sy = scale(l0, l1, Hp - B, T);
    y = (v) => sy(Math.log10(Math.max(v, lo)));
    yt = []; for (let e10 = Math.ceil(l0); e10 <= Math.floor(l1); e10++) yt.push(10 ** e10);
    if (yt.length > 6) yt = yt.filter((_, i) => i % Math.ceil(yt.length / 6) === 0);
  } else if (view === "rate") {
    const top = Math.min(1, Math.max(base * 2, ...rate.filter((r) => r.p != null && r.m >= 20).map((r) => r.phi), 0.01) * 1.1);
    y = scale(0, top, Hp - B, T); yt = niceTicks(0, top, 4);
  } else { y = scale(0, ymax * 1.1 || 1, Hp - B, T); yt = niceTicks(0, ymax, 4); }
  const yl = (t) => view === "rate" ? fmt(t * 100, t < 0.1 ? 1 : 0) + "%" : view === "log" ? (t >= 1 ? fmt(t, 0) : t.toExponential(0)) : fmt(t, 2);
  let s = `<svg width="${W}" height="${H}" role="img" aria-label="분포 비교"><defs>
    <linearGradient id="ga" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${C.teal}" stop-opacity=".45"/><stop offset="1" stop-color="${C.teal}" stop-opacity="0"/></linearGradient>
    <linearGradient id="gb" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${C.coral}" stop-opacity=".45"/><stop offset="1" stop-color="${C.coral}" stop-opacity="0"/></linearGradient></defs>`;
  const zone = (a, b) => { const lo = Math.max(Math.min(a, b), vlo), hi = Math.min(Math.max(a, b), vhi); if (hi > lo) s += `<rect x="${x(lo)}" y="${T}" width="${x(hi) - x(lo)}" height="${Hp - B - T}" fill="${C.margin}"/>`; };
  if (sd && dist.lower != null) zone(dist.lower, dist.lower + k * sd);
  if (sd && dist.upper != null) zone(dist.upper - k * sd, dist.upper);
  yt.forEach((t) => { s += `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}" stroke="${C.grid}"/><text x="${44 - 8}" y="${y(t) + 4}" text-anchor="end">${yl(t)}</text>`; });
  niceTicks(vlo, vhi, 6).filter((t) => t >= vlo && t <= vhi).forEach((t) => { s += `<text x="${x(t)}" y="${Hp - 8}" text-anchor="middle">${fmt(t, 2)}</text>`; });
  if (view === "rate") {
    s += `<line x1="${L}" x2="${W - R}" y1="${y(base)}" y2="${y(base)}" stroke="${C.ink3 || C.axis}" stroke-dasharray="3 3"/><text class="lab" x="${L + 4}" y="${y(base) - 5}">전체 평균 ${fmt(base * 100, 2)}%</text>`;
    rate.forEach((r) => {
      if (r.p == null) return;
      const op = r.m >= 20 ? 1 : 0.35;
      s += `<rect x="${x(r.lo)}" y="${y(r.phi)}" width="${Math.max(x(r.hi) - x(r.lo), 1)}" height="${Math.max(y(r.plo) - y(r.phi), 0)}" fill="${C.coral}" fill-opacity="${0.18 * op}"/>`;
      s += `<line x1="${x(r.lo)}" x2="${x(r.hi)}" y1="${y(r.p)}" y2="${y(r.p)}" stroke="${C.coral}" stroke-width="2.2" stroke-opacity="${op}"/>`;
    });
  } else {
    [[O, C.teal, "ga"], [G, C.coral, "gb"]].forEach(([g, col, gid]) => {
      if (!dens[g].length) return;
      let p = "";
      dens[g].forEach((b, i) => { p += `${i ? "L" : "M"}${x(b.lo)},${y(b.d)}L${x(b.hi)},${y(b.d)}`; });
      const last = dens[g][dens[g].length - 1], first = dens[g][0];
      s += `<path d="${p}L${x(last.hi)},${Hp - B}L${x(first.lo)},${Hp - B}Z" fill="url(#${gid})"/>`;
      s += `<path d="${p}" fill="none" stroke="${col}" stroke-width="2" stroke-linejoin="round"/>`;
    });
    // name each curve at its peak instead of sending the eye to a legend
    const peak = (g) => dens[g].reduce((m, b) => (b.d > (m ? m.d : -1) ? b : m), null);
    const pk = [[O, "정상", C.tealHi], [G, G, C.coralHi]].map(([g, nm, col]) => { const b = peak(g); return b && b.d > 0 ? { nm, col, x: (x(b.lo) + x(b.hi)) / 2, y: y(b.d) - 7 } : null; }).filter(Boolean);
    if (pk.length === 2 && Math.abs(pk[0].x - pk[1].x) < 64 && Math.abs(pk[0].y - pk[1].y) < 15) pk[1].x += pk[1].x >= pk[0].x ? 40 : -40;
    const lims = [dist.lower, dist.upper].filter((v) => v != null && v >= vlo && v <= vhi).map((v) => x(v));
    pk.forEach((q) => {
      let py = Math.max(T + 10, q.y);
      if (py < T + 28 && lims.some((lx) => q.x > lx - 46 && q.x < lx + 62)) py = T + 28;   // keep clear of the limit's own label
      s += `<text class="lab pk" x="${Math.max(L + 18, Math.min(W - R - 18, q.x))}" y="${py}" text-anchor="middle" style="fill:${q.col};paint-order:stroke;stroke:${C.panel};stroke-width:3px">${esc(q.nm)}</text>`;
    });
  }
  rate.forEach((r) => {
    const g0 = gbin[r.i] || { share: 0, n: 0 };
    s += `<rect x="${x(r.lo)}" y="${T}" width="${Math.max(x(r.hi) - x(r.lo), 1)}" height="${Hp - B - T}" fill="transparent"${tip(
      `${fmt(r.rlo, 3)} ~ ${fmt(r.rhi, 3)}<br>정상 ${g0.n.toLocaleString()}개 (${fmt(g0.share * 100, 2)}%)<br>${esc(G)} ${r.n.toLocaleString()}개 (${fmt(r.share * 100, 2)}%)` +
      (r.p != null ? `<br>등급 비율 ${fmt(r.p * 100, 2)}% (${fmt(r.plo * 100, 1)}~${fmt(r.phi * 100, 1)}%)${r.m < 20 ? " · 표본 적음" : ""}` : ""))}/>`;
  });
  [["하한", dist.lower], ["상한", dist.upper]].forEach(([lab, v]) => {
    if (v == null || v < vlo || v > vhi) return;
    s += `<line x1="${x(v)}" x2="${x(v)}" y1="${T}" y2="${Hp - B}" stroke="${C.amberHi}" stroke-dasharray="4 4" stroke-width="1.5"/><text class="lab" x="${x(v) + 6}" y="${T + 12}" style="fill:${C.amberHi}">${lab}</text>`;
  });
  // edge bars: values outside the view, by group, height by share
  ["l", "r"].forEach((side) => {
    if (!has(side)) return;
    const o = out[side], x0 = side === "l" ? 44 + 2 : W - R + 6, sep = side === "l" ? L - 4 : W - R + 2, base = Hp - B;
    s += `<line x1="${sep}" x2="${sep}" y1="${T}" y2="${base}" stroke="${C.axis}" stroke-dasharray="2 3"/>`;
    const range = isFinite(o.lo) ? `${fmt(o.lo, 3)} ~ ${fmt(o.hi, 3)}` : "";
    const beyond = groups.some((g) => (side === "l" ? cnt[g][0] : cnt[g][n]) > 0) ? `<br>${side === "l" ? fmt(e[0], 3) + " 미만" : fmt(e[n - 1], 3) + " 초과"} 포함` : "";
    let total = 0, tipTxt = `${side === "l" ? "◀ 보이는 구간보다 작은 값" : "보이는 구간보다 큰 값 ▶"}${range ? "<br>" + range : ""}${beyond}`;
    groups.forEach((g, j) => {
      const c = o.n[g], sh = c / tot[g], h = c ? Math.max(3, Math.min(1, Math.sqrt(sh / 0.05)) * (base - T) * 0.8) : 0; // full height at 5% of the group
      total += c; tipTxt += `<br>${j ? esc(dist.grade) : "정상"} ${c.toLocaleString()}개 (${fmt(sh * 100, 2)}%)`;
      if (h) s += `<rect x="${x0 + j * 9}" y="${base - h}" width="8" height="${h}" rx="2" fill="${j ? C.coral : C.teal}" fill-opacity=".75"/>`;
    });
    s += `<text x="${x0 + 8.5}" y="${Hp - 8}" text-anchor="middle">${side === "l" ? "◀" : "▶"}</text>`;
    s += `<text class="lab" x="${x0 + 8.5}" y="${T + 10}" text-anchor="middle">${total.toLocaleString()}</text>`;
    s += `<rect x="${x0 - 2}" y="${T}" width="22" height="${base - T}" fill="transparent"${tip(tipTxt)}/>`;
  });
  // mini map: full range, visible window, positions of the outside values
  if (core) {
    const mx = scale(e[0], e[n - 1], L, W - R), my = Hp + 4;
    s += `<rect x="${L}" y="${my + 3}" width="${W - R - L}" height="6" rx="3" fill="${C.grid}"/>`;
    for (let i = 1; i < n; i++) {
      if (e[i] > vlo && e[i - 1] < vhi) continue;
      const cg = cnt[dist.grade][i] || 0, c0 = cnt[dist.good_grade][i] || 0;
      if (cg + c0) s += `<rect x="${mx((e[i - 1] + e[i]) / 2) - 1}" y="${my + 1}" width="2" height="10" fill="${cg ? C.coral : C.teal}"/>`;
    }
    s += `<rect x="${mx(vlo)}" y="${my}" width="${Math.max(mx(vhi) - mx(vlo), 3)}" height="12" rx="3" fill="none" stroke="${C.teal}" stroke-width="1.5"${tip(`전체 ${fmt(e[0], 3)} ~ ${fmt(e[n - 1], 3)}<br>보이는 구간 ${fmt(vlo, 3)} ~ ${fmt(vhi, 3)}`)}/>`;
  }
  const toggle = zoomable ? `<div class="seg mini histmode"><button data-hm="core" class="${core ? "on" : ""}">핵심 구간</button><button data-hm="full" class="${core ? "" : "on"}">전체 범위</button></div>` : "";
  const vbtn = (k2, lab) => `<button data-hv="${k2}" class="${view === k2 ? "on" : ""}">${lab}</button>`;
  const views = `<div class="seg mini histmode">${vbtn("dens", "분포")}${vbtn("log", "로그")}${vbtn("rate", "등급 비율")}</div>`;
  const leg = view === "rate"
    ? legend([{ label: `${G} 비율 (정상+${G} 중)`, color: C.coral, line: true }, { label: "95% 범위", color: C.coral }, { label: `마지널 ±${k}σ`, color: C.amberHi }])
    : legend([{ label: `마지널 구간 (기준선 안쪽 ${k}σ)`, color: C.amberHi }]);
  el.innerHTML = `<div class="histhead">${leg}${views}${toggle}</div>` + s + "</svg>" + zoneStrip(e, cnt, dist, k, sd);
  el.querySelectorAll("[data-hm]").forEach((b) => b.onclick = () => { HISTMODE = b.dataset.hm; histCompare(el, dist); });
  el.querySelectorAll("[data-hv]").forEach((b) => b.onclick = () => { HISTVIEW = b.dataset.hv; histCompare(el, dist); });
}
/* counts per zone: below lower / lower margin / inside / upper margin / above upper */
function zoneStrip(e, cnt, dist, k, sd) {
  const n = e.length, lo = dist.lower, hi = dist.upper, m = sd ? k * sd : 0;
  if (lo == null && hi == null) return "";
  const Z = [];
  if (lo != null) Z.push(["하한 밖", -Infinity, lo, "out"]);
  if (lo != null && m) Z.push(["하한 마지널", lo, lo + m, "mg"]);
  Z.push(["안쪽", lo != null ? lo + m : -Infinity, hi != null ? hi - m : Infinity, "in"]);
  if (hi != null && m) Z.push(["상한 마지널", hi - m, hi, "mg"]);
  if (hi != null) Z.push(["상한 밖", hi, Infinity, "out"]);
  const pick = (v) => Z.findIndex((z) => v >= z[1] && v < z[2]);
  const G = dist.grade, O = dist.good_grade, tab = { [O]: Z.map(() => 0), [G]: Z.map(() => 0) };
  [O, G].forEach((g) => {
    const c = cnt[g];
    const add = (v, x) => { const j = pick(v); if (j >= 0) tab[g][j] += x; };
    add(e[0] - 1e-12, c[0] || 0); add(e[n - 1] + 1e-12 * Math.max(1, Math.abs(e[n - 1])), c[n] || 0);
    for (let i = 1; i < n; i++) add((e[i - 1] + e[i]) / 2, c[i] || 0);
  });
  const tot = (g) => tab[g].reduce((a, b) => a + b, 0) || 1;
  const rate = (j) => { const a = tab[G][j], b = tab[O][j]; return a + b ? fmt(a / (a + b) * 100, 2) + "%" : "–"; };
  const sh = (g, j) => tab[g][j] / tot(g), ps = (v) => fmt(v * 100, v && v < 0.001 ? 3 : v < 0.1 ? 2 : 1) + "%";
  // one 100% bar per group; every segment keeps its true width (2px floor so a non-empty zone stays visible)
  const bar = (g, name) => `<div class="zb-l${g === G ? " g" : ""}">${name}</div><div class="zb-b">${Z.map((z, j) => tab[g][j] ? `<span class="${z[3]}" style="flex:${sh(g, j).toFixed(5)} 1 0"${tip(
    `<b>${name} · ${z[0]}</b><br>${tab[g][j].toLocaleString()}개 (${ps(sh(g, j))})<br>이 구간의 등급 비율 ${rate(j)}`)}>${sh(g, j) >= 0.14 ? `${z[0]} ${ps(sh(g, j))}` : ""}</span>` : "").join("")}</div>`;
  const small = (g) => Z.map((z, j) => (z[3] !== "in" && tab[g][j] && sh(g, j) < 0.14 ? `${z[0]} ${ps(sh(g, j))}` : "")).filter(Boolean).join(" · ");
  const notes = [[O, "정상"], [G, G]].map(([g, nm]) => (small(g) ? `${esc(nm)}: ${small(g)}` : "")).filter(Boolean).join("　");
  return `<div class="zbars">${bar(O, "정상")}${bar(G, esc(G))}</div>
    <div class="zkey"><span><i class="in"></i>기준 안쪽</span><span><i class="mg"></i>마지널 구간</span><span><i class="out"></i>기준 밖</span>${notes ? `<span class="zn">${notes}</span>` : ""}</div>`;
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
    if (res.feasible) s += `<g transform="translate(${bx} ${T + 9})"><g transform="translate(0 -6) scale(5.2)">${eggArt("gold", "sw")}</g><path d="M-14 -1q14 8 28 0l-3 6.5q-11 5-22 0z" fill="#c99a62" stroke="#9a6f3e" stroke-width=".8" stroke-linejoin="round"/></g>`;
    s += `<text class="lab" x="${bx + (res.feasible ? 20 : 8)}" y="${T + 14}">${res.feasible ? "권장점" : "최소 위반"}</text>`;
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

/* ---------------------------------------------------------------- eggs -- */
/* unit egg (width 2, height ~2.55) drawn inside <g transform="translate(cx cy) scale(r)"> */
const EGG_D = "M0,-1.3C0.66,-1.3 1,-0.4 1,0.3C1,0.9 0.56,1.25 0,1.25C-0.56,1.25 -1,0.9 -1,0.3C-1,-0.4 -0.66,-1.3 0,-1.3Z";
const EGG_KINDS = [
  ["plain", "기본 달걀", 14], ["brown", "갈색 달걀", 10], ["speckle", "점박이 달걀", 8], ["stripe", "줄무늬 달걀", 7],
  ["polka", "물방울 달걀", 6], ["face", "웃는 달걀", 7], ["sleepy", "졸린 달걀", 5], ["cat", "고양이 달걀", 6],
  ["bunny", "토끼 달걀", 6], ["bear", "곰 달걀", 6], ["chick", "병아리 달걀", 6], ["dino", "공룡 달걀", 5],
  ["night", "별밤 달걀", 4], ["rainbow", "무지개 달걀", 4], ["cracked", "금간 달걀 (불량)", 5], ["gold", "황금 달걀", 1]];
const EGG_W = EGG_KINDS.reduce((a, k) => a + k[2], 0);
function eggKind(i) {
  let h = (i + 1) * 2654435761 % 4294967296; h = ((h ^ (h >>> 15)) * 2246822519) % 4294967296;
  let r = h % EGG_W; for (const k of EGG_KINDS) { if (r < k[2]) return k; r -= k[2]; }
  return EGG_KINDS[0];
}
const eyes = (y = -0.05, c = "#3b2f2a") => `<circle cx="-0.32" cy="${y}" r="0.11" fill="${c}"/><circle cx="0.32" cy="${y}" r="0.11" fill="${c}"/>`;
const blush = `<ellipse cx="-0.55" cy="0.22" rx="0.16" ry="0.09" fill="#ff9aa8" opacity=".75"/><ellipse cx="0.55" cy="0.22" rx="0.16" ry="0.09" fill="#ff9aa8" opacity=".75"/>`;
const smile = `<path d="M-0.16,0.2Q0,0.36 0.16,0.2" fill="none" stroke="#3b2f2a" stroke-width="0.08" stroke-linecap="round"/>`;
function eggArt(kind, id) {
  const body = (fill, stroke = "#0000004d") => `<path d="${EGG_D}" fill="${fill}" stroke="${stroke}" stroke-width="0.08"/>`;
  const clip = `<clipPath id="ec${id}"><path d="${EGG_D}"/></clipPath>`;
  const shine = `<ellipse cx="-0.42" cy="-0.6" rx="0.16" ry="0.3" fill="#fff" opacity=".55" transform="rotate(20 -0.42 -0.6)"/>`;
  switch (kind) {
    case "brown": return body("#e8bf8f") + shine;
    case "speckle": return body("#f3e6cf") + `<g fill="#a98a66">${[[-.4, -.5], [.3, -.8], [.5, .1], [-.2, .5], [.1, .9], [-.6, .2], [.2, -.2]].map(([x, y]) => `<circle cx="${x}" cy="${y}" r="0.09"/>`).join("")}</g>` + shine;
    case "stripe": return `<defs>${clip}</defs>` + body("#cfe8ff") + `<g clip-path="url(#ec${id})"><rect x="-1" y="-0.55" width="2" height="0.32" fill="#ffb3c7"/><rect x="-1" y="0.15" width="2" height="0.32" fill="#ffe08a"/><path d="M-1,0.82l0.25,-0.18l0.25,0.18l0.25,-0.18l0.25,0.18l0.25,-0.18l0.25,0.18l0.25,-0.18l0.25,0.18" fill="none" stroke="#8fd3b5" stroke-width="0.14"/></g>` + shine;
    case "polka": return body("#ffc9dc") + `<g fill="#fff">${[[-.4, -.6], [.35, -.35], [-.5, .3], [.45, .55], [0, .05], [-.05, .85]].map(([x, y]) => `<circle cx="${x}" cy="${y}" r="0.13"/>`).join("")}</g>`;
    case "face": return body("#fff6df") + eyes() + blush + smile;
    case "sleepy": return body("#e9e3ff") + `<path d="M-0.45,-0.05h0.26M0.19,-0.05h0.26" stroke="#3b2f2a" stroke-width="0.09" stroke-linecap="round"/>` + `<path d="M0.4,-0.95h0.3l-0.3,0.32h0.3M0.75,-1.25h0.2l-0.2,0.22h0.2" fill="none" stroke="#8a78f0" stroke-width="0.08" stroke-linecap="round" stroke-linejoin="round"/>`;
    case "cat": return `<path d="M-0.75,-0.55L-0.62,-1.25L-0.2,-0.95Z M0.75,-0.55L0.62,-1.25L0.2,-0.95Z" fill="#f2b880" stroke="#00000026" stroke-width="0.06"/>` + body("#f6cd9c") + eyes(0) + `<path d="M-0.08,0.2L0.08,0.2L0,0.3Z" fill="#e07a8f"/><path d="M-0.9,0.22h0.45M-0.88,0.38l0.42,-0.08M0.9,0.22h-0.45M0.88,0.38l-0.42,-0.08" stroke="#3b2f2a" stroke-width="0.05"/>`;
    case "bunny": return `<ellipse cx="-0.35" cy="-1.45" rx="0.2" ry="0.55" fill="#fff" stroke="#00000026" stroke-width="0.06"/><ellipse cx="0.35" cy="-1.45" rx="0.2" ry="0.55" fill="#fff" stroke="#00000026" stroke-width="0.06"/><ellipse cx="-0.35" cy="-1.42" rx="0.09" ry="0.36" fill="#ffc2d1"/><ellipse cx="0.35" cy="-1.42" rx="0.09" ry="0.36" fill="#ffc2d1"/>` + body("#ffffff") + eyes(0) + blush + `<path d="M-0.1,0.2L0.1,0.2L0,0.3Z" fill="#ff9aa8"/>`;
    case "bear": return `<circle cx="-0.68" cy="-0.98" r="0.3" fill="#b98157"/><circle cx="0.68" cy="-0.98" r="0.3" fill="#b98157"/>` + body("#c99268") + `<ellipse cx="0" cy="0.3" rx="0.36" ry="0.26" fill="#f1d5bb"/>` + eyes(-0.12) + `<ellipse cx="0" cy="0.2" rx="0.1" ry="0.07" fill="#3b2f2a"/>`;
    case "chick": return `<path d="M-1,0.05L-0.7,-0.2L-0.4,0.08L-0.1,-0.22L0.2,0.08L0.5,-0.2L0.8,0.06L1,-0.1" fill="none"/>` +
      `<circle cx="0" cy="-0.35" r="0.72" fill="#ffd84d" stroke="#00000026" stroke-width="0.06"/><path d="M-0.1,-1.02q0.1,-0.25 0.2,0" fill="none" stroke="#f2b600" stroke-width="0.1" stroke-linecap="round"/>` + eyes(-0.45) + `<path d="M-0.12,-0.25L0.12,-0.25L0,-0.1Z" fill="#ff9a3d"/>` +
      `<path d="M-1,0.05L-0.7,-0.2L-0.4,0.08L-0.1,-0.22L0.2,0.08L0.5,-0.2L0.8,0.06L1,0.0C1,0.9 0.56,1.25 0,1.25C-0.56,1.25 -1,0.9 -1,0.3Z" fill="#fff6df" stroke="#00000026" stroke-width="0.07"/>`;
    case "dino": return `<path d="M-0.15,-1.25l0.15,-0.3l0.15,0.3M0.45,-1.05l0.22,-0.24l0.08,0.3M-0.7,-0.85l-0.08,-0.3l0.3,0.1" fill="#7cc48a" stroke="#00000026" stroke-width="0.05"/>` + body("#a6dca8") + `<g fill="#6bb57a">${[[-.45, -.45], [.4, -.2], [-.2, .6], [.5, .7], [.05, .15]].map(([x, y]) => `<ellipse cx="${x}" cy="${y}" rx="0.17" ry="0.12"/>`).join("")}</g>`;
    case "night": return body("#2f3a6b", "#00000040") + `<g fill="#ffe08a">${[[-.4, -.6, .1], [.35, -.2, .07], [-.2, .4, .08], [.45, .6, .06], [-.6, .1, .05], [.1, -.85, .05]].map(([x, y, r]) => `<circle cx="${x}" cy="${y}" r="${r}"/>`).join("")}</g><path d="M0.3,0.1a0.3,0.3 0 1 0 0.3,0.3a0.24,0.24 0 1 1 -0.3,-0.3z" fill="#ffe08a"/>`;
    case "rainbow": return `<defs>${clip}</defs><g clip-path="url(#ec${id})">${["#ff8a8a", "#ffb86b", "#ffe36e", "#8fe0a0", "#7cc4ff", "#b49cff"].map((c, j) => `<rect x="-1" y="${-1.3 + j * 0.43}" width="2" height="0.45" fill="${c}"/>`).join("")}</g><path d="${EGG_D}" fill="none" stroke="#00000026" stroke-width="0.07"/>` + shine;
    case "cracked": return body("#ece6da") + `<path d="M-0.95,-0.1L-0.55,0.1L-0.35,-0.2L-0.05,0.15L0.2,-0.15L0.5,0.1L0.95,-0.05" fill="none" stroke="#7a6a58" stroke-width="0.08" stroke-linejoin="round"/>` +
      `<path d="M-0.3,-0.55l0.18,0.12M-0.12,-0.55l-0.18,0.12" stroke="#3b2f2a" stroke-width="0.08" stroke-linecap="round"/><path d="M0.12,-0.55l0.18,0.12M0.3,-0.55l-0.18,0.12" stroke="#3b2f2a" stroke-width="0.08" stroke-linecap="round"/>` +
      `<rect x="0.2" y="0.45" width="0.6" height="0.22" rx="0.08" fill="#f6d7b0" transform="rotate(-25 0.5 0.56)"/>`;
    case "gold": return body("#ffcf3f", "#c99400") + `<ellipse cx="-0.4" cy="-0.55" rx="0.18" ry="0.34" fill="#fff6c2" opacity=".85" transform="rotate(20 -0.4 -0.55)"/>` +
      `<path d="M0.55,-0.95l0.08,0.2l0.2,0.08l-0.2,0.08l-0.08,0.2l-0.08,-0.2l-0.2,-0.08l0.2,-0.08z M-0.75,0.55l0.06,0.14l0.14,0.06l-0.14,0.06l-0.06,0.14l-0.06,-0.14l-0.14,-0.06l0.14,-0.06z" fill="#fff"/>`;
    default: return body("#fff8ec") + shine;
  }
}
/* the run page's progress: one tray of 25 cells (4% each) filled in reading order.
   Plain eggs only; the last cell of each row (every 20%) holds a keepsake egg. */
let EGG_SHOWN = null;
let EGG_PARTY = false;
const CARTON_BASE = ["plain", "face", "brown"], CARTON_PRIZE = ["stripe", "polka", "night", "rainbow", "gold"];
function eggPile(pct, label, sub, total, done) {
  const N = 25, p = Math.max(0, Math.min(1, pct || 0)), filled = Math.floor(p * N + 1e-9);
  const W = 236, pad = 13, c = (W - 2 * pad) / 5, r = c * 0.3, top = done ? 30 : 0, H = W + top;
  const fresh = EGG_SHOWN != null && filled > EGG_SHOWN ? EGG_SHOWN : filled; EGG_SHOWN = filled;
  const nameOf = (k) => (EGG_KINDS.find((e) => e[0] === k) || ["", ""])[1];
  let s = `<svg class="pile" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="진행 ${Math.round(p * 100)}%">`;
  s += `<rect x="1.5" y="${top + 1.5}" width="${W - 3}" height="${W - 3}" rx="24" fill="#ead9bd" stroke="#cdb48d" stroke-width="2"/>`;
  for (let k = 0; k < N; k++) {
    const row = Math.floor(k / 5), cx = pad + (k % 5 + 0.5) * c, cy = top + pad + (row + 0.5) * c, per = total ? total / N : 0;
    const span = total ? `${(Math.floor(k * per) + 1).toLocaleString()}~${Math.floor((k + 1) * per).toLocaleString()} tray` : `${k * 4}~${k * 4 + 4}%`;
    s += `<circle cx="${cx}" cy="${cy}" r="${c * 0.41}" fill="#dcc7a4"/><circle cx="${cx}" cy="${cy + 1.5}" r="${c * 0.35}" fill="#d1b98f" opacity=".55"/>`;
    if (k < filled) {
      const prize = k % 5 === 4, kind = prize ? CARTON_PRIZE[row] : CARTON_BASE[(k * 2 + row) % 3];
      s += `<g class="egg${k >= fresh ? " drop" : ""}" style="--d:${(k - fresh) * 70}ms" transform="translate(${cx} ${cy - 1})"${tip(`${nameOf(kind)}${prize ? ` · ${(row + 1) * 20}% 기념` : ""}<br>${span}`)}><g class="an"><g transform="scale(${r})">${eggArt(kind, "c" + k)}</g></g></g>`;
    } else if (k === filled && p > 0 && p < 1) {
      s += `<g class="egg next" transform="translate(${cx} ${cy - 1})"${tip(`품는 중… ${span}`)}><g class="an"><g transform="scale(${r})"><path d="${EGG_D}" fill="#fff8ec" fill-opacity=".6" stroke="#a35500" stroke-width="0.1" stroke-dasharray="0.22 0.2"/></g></g></g>`;
    }
  }
  if (done) {
    const party = !EGG_PARTY; EGG_PARTY = true;
    s += `<g class="hatch${party ? " party" : ""}" transform="translate(${W / 2} ${top - 4})"><g class="an"><g transform="scale(${r * 1.7})">${eggArt("chick", "top")}</g></g></g>`;
    if (party) s += [...Array(14)].map((_, i) => `<circle class="conf" cx="${W / 2}" cy="${top}" r="2.4" fill="${GRADE_HUES[i % 12]}" style="--a:${i * 360 / 14}deg;--dl:${(i % 4) * 40}ms"/>`).join("");
  } else EGG_PARTY = false;
  return `<div class="eggpile${done ? " done" : ""}">${s}</svg><div class="ep"><b>${esc(label)}</b><span>${esc(sub)}</span></div></div>`;
}
/* step icons: one small egg per pipeline step */
const STEP_EGG = {
  S0: `<path d="M8.5 12.5l2.4 2.4 4.6-5"/>`,
  S1: `<path d="M9 16v-3M12 16v-6M15 16v-4"/>`,
  S2: `<path d="M3.5 15.5h17l-2 4.5h-13z" class="fill"/>`,
  S3: `<circle cx="9" cy="14.5" r="1.3" class="dot"/><circle cx="12" cy="11.5" r="1.3" class="dot"/><circle cx="15" cy="14.5" r="1.3" class="dot"/>`,
  S7: `<path d="M8.5 11h7M8.5 15h7"/><circle cx="10.5" cy="11" r="1.2" class="dot"/><circle cx="14" cy="15" r="1.2" class="dot"/>`,
  S8: `<path d="M9.5 15.5l5-5M11 10.5h3.5V14"/>`,
};
function stepEgg(code) {
  const g = STEP_EGG[code] || "";
  const shell = code === "S2" ? `<path d="M12 3.5c3.4 0 5.6 4.6 5.6 8.2a5.6 5.6 0 0 1-11.2 0C6.4 8.1 8.6 3.5 12 3.5z" class="shell"/>` :
    `<path d="M12 2.5c4 0 6.8 5.5 6.8 9.9a6.8 6.8 0 0 1-13.6 0C5.2 8 8 2.5 12 2.5z" class="shell"/>`;
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${shell}${g}</svg>`;
}
/* a single egg as an inline icon */
let EGG_UID = 0;
function eggIcon(kind, h = 16, cls = "") {
  return `<svg class="eggi ${cls}" width="${(h * 0.8).toFixed(1)}" height="${h}" viewBox="-1.1 -1.42 2.2 2.75" aria-hidden="true">${eggArt(kind, "i" + EGG_UID++)}</svg>`;
}
/* one color per grade, the same everywhere (numeric part picks the hue so neighbours differ) */
const GRADE_HUES = ["#ff8a8a", "#ffad5c", "#eec53a", "#8fd26a", "#4fc9a5", "#5bbcf0", "#7d9cff", "#b08cff", "#f08ccf", "#c99268", "#5fcfcf", "#e09a9a"];
function gradeColor(g) {
  const m = String(g || "").match(/\d+/);
  let n = m ? +m[0] : [...String(g)].reduce((a, c) => a * 31 + c.charCodeAt(0), 7);
  return GRADE_HUES[Math.abs(n) % GRADE_HUES.length];
}
const gdot = (g) => `<i class="gdot" style="--gc:${gradeColor(g)}"></i>`;
const gname = (g) => `<span class="gn">${gdot(g)}${esc(g)}</span>`;
/* worker indicator: an egg inside a three-part ring (load, compute, write). The colour is the
   state: working, waiting, starting, waiting to restart, off. */
const WK_EGG = "M24 13.4c4.6 0 7 6.2 7 11.2a7 7 0 0 1-14 0c0-5 2.4-11.2 7-11.2z";
function workerEgg(state, phase = 0, size = 40) {
  const col = { busy: "var(--hi)", idle: "var(--ink-3)", start: "var(--s3)", bad: "var(--lo)", off: "var(--line-2)" }[state] || "var(--ink-3)";
  const open = `<svg class="wkegg ${state}" width="${size}" height="${size}" viewBox="0 0 48 48" aria-hidden="true">`;
  if (state === "off") return `${open}<path d="${WK_EGG}" fill="none" stroke="${col}" stroke-width="1.8" stroke-dasharray="2.6 3"/></svg>`;
  const pt = (a) => `${(24 + 20 * Math.sin(a * Math.PI / 180)).toFixed(2)} ${(23.5 - 20 * Math.cos(a * Math.PI / 180)).toFixed(2)}`;
  const ring = [0, 1, 2].map((i) => {
    const on = state === "busy" && i < phase, cur = state === "busy" && i === phase - 1;
    return `<path class="${cur ? "cur" : ""}" d="M${pt(8 + i * 120)}A20 20 0 0 1 ${pt(112 + i * 120)}" fill="none" stroke="${on || state === "bad" ? col : "var(--line)"}" stroke-width="3.6" stroke-linecap="round"${state === "bad" ? ' stroke-dasharray="2 5"' : ""}/>`;
  }).join("");
  const inner = state === "idle" ? `<path d="M21 24.4h6" stroke="${col}" stroke-width="1.8" stroke-linecap="round"/>`
    : state === "bad" ? `<path d="M17.6 22.4l2.6 1.6 1.9-2.2 2.4 2.2 2.2-2.3 2.6 2" fill="none" stroke="${col}" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"/>`
      : state === "start" ? `<circle cx="24" cy="24.6" r="1.6" fill="${col}"/>` : "";
  return `${open}${ring}<path d="${WK_EGG}" fill="${state === "busy" ? col : "var(--panel)"}" fill-opacity="${state === "busy" ? 0.16 : 1}" stroke="${col}" stroke-width="2"/>${inner}</svg>`;
}
/* an egg that fills from the bottom: progress wherever there is no room for a bar */
let GAUGE_UID = 0;
function eggGauge(p, h = 20, color = "var(--hi)") {
  const id = "eg" + GAUGE_UID++, v = Math.max(0, Math.min(1, p || 0));
  return `<svg class="eggg" width="${(h * 0.8).toFixed(1)}" height="${h}" viewBox="-1.1 -1.42 2.2 2.75" aria-hidden="true"><defs><clipPath id="${id}"><path d="${EGG_D}"/></clipPath></defs>
    <path d="${EGG_D}" fill="var(--panel)"/><rect clip-path="url(#${id})" x="-1" y="${(1.25 - 2.55 * v).toFixed(3)}" width="2" height="3" fill="${color}" opacity=".88"/><path d="${EGG_D}" fill="none" stroke="#0000004d" stroke-width="0.09"/></svg>`;
}
/* storage basket: 18 egg slots filled by used/max, dashed line at target */
function eggBasket(ratio, target, level) {
  // eggs stack in rows of 6/5/6 above the rim; the front of the basket hides their lower half
  const rowsN = [6, 5, 6], n = 17, filled = Math.min(n, Math.ceil(Math.max(0, ratio) * n - 1e-9)), W = 200, H = 122;
  let s = `<svg class="basket ${level}" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="저장 사용량 ${Math.round(ratio * 100)}%">`;
  s += `<path d="M34 74Q100 -14 166 74" fill="none" stroke="#b5834c" stroke-width="5" stroke-linecap="round"/>`;
  let k = 0;
  rowsN.forEach((m, r) => {
    const cy = 70 - r * 19, x0 = 100 - (m - 1) * 11.5;
    for (let c = 0; c < m; c++, k++) {
      const cx = x0 + c * 23;
      s += k < filled ? `<g transform="translate(${cx} ${cy}) scale(9.2)">${eggArt(eggKind(k + 7)[0], "b" + k)}</g>`
        : `<g transform="translate(${cx} ${cy}) scale(9.2)"><path d="${EGG_D}" fill="none" stroke="var(--line-2)" stroke-width="0.08" stroke-dasharray="0.18 0.22" opacity=".55"/></g>`;
    }
  });
  s += `<path d="M18 74h164l-14 42q-68 8 -136 0z" fill="#d9a66b" stroke="#a87440" stroke-width="1.5"/>`;
  s += `<path d="M22 86h156M26 98h148M30 109h140" stroke="#b5834c" stroke-width="1.3" opacity=".8"/><path d="M44 75l4 40M70 75l2 43M100 75v44M130 75l-2 43M156 75l-4 40" stroke="#b5834c" stroke-width="1.1" opacity=".6"/>`;
  if (target > 0 && target < 1) {
    const rowAt = target * 3, y = 80 - rowAt * 19;
    s += `<path d="M6 ${y}h188" stroke="var(--s4-ink)" stroke-width="1.3" stroke-dasharray="4 3"/><text x="194" y="${y - 4}" text-anchor="end" style="font-size:10px;fill:var(--s4-ink)">목표</text>`;
  }
  return s + "</svg>";
}

/* ---------- small visual vocabulary of the signal screens ---------- */
/* strength of |δ| (Cliff's delta); the usual cut points 0.147 / 0.33 / 0.474 for small / medium / large */
const STRENGTH = ["", "미미", "약", "보통", "강", "매우 강"];
const STRENGTH_ADV = ["", "아주 조금", "조금", "어느 정도", "뚜렷하게", "매우 뚜렷하게"];
function strengthOf(theta) { const a = Math.abs(theta || 0); return a < 0.147 ? 1 : a < 0.33 ? 2 : a < 0.474 ? 3 : a < 0.75 ? 4 : 5; }
function seg5(k, label) {
  return `<span class="seg5"${tip("효과 크기 |δ| 기준 · 미미 &lt; 0.147 ≤ 약 &lt; 0.33 ≤ 보통 &lt; 0.474 ≤ 강 &lt; 0.75 ≤ 매우 강")}>${[1, 2, 3, 4, 5].map((i) => `<i class="${i <= k ? "f" : ""}"></i>`).join("")}</span>${label ? `<em class="seg5l">${STRENGTH[k]}</em>` : ""}`;
}
function piDots(pi) {
  if (pi == null) return `<span class="dim">–</span>`;
  const k = Math.round(Math.max(0, Math.min(1, pi)) * 10);
  return `<span class="dots"${tip(`<b>안정성 π ${fmt(pi, 2)}</b><br>기간을 블록으로 나눠 따로 계산했을 때 같은 방향으로 유의한 블록의 비율`)}>${Array.from({ length: 10 }, (_, i) => `<i class="${i < k ? "f" : ""}"></i>`).join("")}</span>`;
}
/* 5x5 pictogram of how values sit next to each other on the map (a symbol, not the data) */
function mapGlyph(kind, size = 24) {
  if (!kind) return "";
  const c = size / 5, pts = { scatter: ["0,1", "3,0", "4,3", "1,4", "2,2"], binary: ["1,1", "3,3", "4,0"] };
  let s = `<svg class="glyph" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" aria-hidden="true">`;
  for (let yy = 0; yy < 5; yy++) for (let xx = 0; xx < 5; xx++) {
    let v;
    if (kind === "smooth") v = Math.max(0, (xx + yy * 0.5 - 1.5) / 5);
    else if (kind === "halo") { const d = Math.hypot(xx - 3.2, yy - 1.6); v = d < 1.2 ? 1 : d < 2.2 ? 0.5 : d < 3 ? 0.2 : 0.03; }
    else if (kind === "step") v = xx >= 2 && yy <= 2 ? 1 : 0.03;
    else v = pts[kind].includes(xx + "," + yy) ? 1 : 0.03;
    const fill = kind === "binary" ? (v === 1 ? C.ink : C.grid) : C.coral, op = kind === "binary" ? 1 : 0.08 + 0.85 * Math.min(1, v);
    s += `<rect x="${(xx * c + 0.6).toFixed(1)}" y="${(yy * c + 0.6).toFixed(1)}" width="${(c - 1.2).toFixed(1)}" height="${(c - 1.2).toFixed(1)}" rx="1.2" fill="${fill}" fill-opacity="${op.toFixed(2)}"/>`;
  }
  return s + "</svg>";
}
/* what kind of signal a pair is. Value continuity decides (abrupt outliers, 0/1 and sharp steps are
   set aside); position is only a type: one region on the map, or anywhere on it. */
function contOf(m) {
  const R = { discrete: ["binary", "0/1형"], step: ["step", "계단형"], tail: ["binary", "급격한 이상치"], small: [null, "효과 작음"] }[m.screen];
  if (R) return { kind: R[0], name: R[1], bad: true };
  const pos = m.screen === "scatter" ? "random" : m.position || (m.retention == null ? "" : m.retention >= 0.5 ? "region" : "random");
  if (!pos) return { kind: null, name: "–", none: true };
  return pos === "region" ? { kind: m.tail_share > 0.5 ? "halo" : "smooth", name: "영역형", pos } : { kind: "scatter", name: "산발형", pos };
}
/* where the grade group sits relative to the limit on the side it leans to */
function distPos(dist, theta) {
  if (!dist || !dist.edges || !dist.edges.length) return null;
  const up = theta >= 0, L = up ? dist.upper : dist.lower, name = up ? "상한" : "하한";
  if (L == null) return { name, none: true };
  const e = dist.edges, n = e.length, c = dist.counts[dist.grade] || [], tot = c.reduce((a, b) => a + b, 0);
  if (!tot) return null;
  const sd = dist.sigma_good, k = dist.k_sigma || 2, m = sd ? k * sd : 0;
  let out = 0, marg = 0, cum = 0, med = null, open = false;
  const mid = (i) => (i === 0 ? e[0] - 1e-12 : i === n ? e[n - 1] + 1e-12 * Math.max(1, Math.abs(e[n - 1])) : (e[i - 1] + e[i]) / 2);
  for (let i = 0; i <= n; i++) {
    const v = mid(i), x = c[i] || 0;
    if (up ? v >= L : v < L) out += x; else if (m && (up ? v >= L - m : v < L + m)) marg += x;
    if (med == null && cum + x >= tot / 2 && x) {
      if (i === 0 || i === n) { med = i === 0 ? e[0] : e[n - 1]; open = true; } else med = e[i - 1] + (e[i] - e[i - 1]) * ((tot / 2 - cum) / x);
    }
    cum += x;
  }
  const d = sd ? (up ? L - med : med - L) / sd : null;   // > 0: inside the limit
  return { name, up, d, out: out / tot, marg: marg / tot, open, k, sd };
}
function distPosText(p) {
  if (!p) return { main: "–", sub: "", cls: "" };
  if (p.none) return { main: "기준선 없음", sub: `${p.name} 미설정`, cls: "dim" };
  const pc = (v) => fmt(v * 100, v < 0.1 ? 1 : 0) + "%";
  const sub = p.out >= 0.5 ? `${pc(p.out)}가 ${p.name} 밖` : p.out + p.marg >= 0.005 ? `마지널 ${pc(p.marg)} · 밖 ${pc(p.out)}` : "마지널 구간 밖";
  if (p.d == null) return { main: `${p.name} 밖 ${pc(p.out)}`, sub: "", cls: "" };
  const far = p.d > p.k;
  const sg = (v) => (v > 20 ? "20σ 이상" : `${fmt(v, 1)}σ`);   // a near-constant good group makes sigma tiny: cap the read-out
  return { main: p.d < 0 ? `${p.name} 밖 ${p.open && -p.d <= 20 ? "≥ " : ""}${sg(-p.d)}` : `${p.name} 안쪽 ${sg(p.d)}`, sub, cls: p.d < 0 ? "over" : far ? "far" : "near" };
}
/* mini distribution for a list row or a card: good vs grade as step areas, limits, marginal bands */
function miniDist(dist, w, h, opts = {}) {
  if (!dist || !dist.edges || !dist.edges.length) return "";
  const e = dist.edges, n = e.length, groups = [dist.good_grade, dist.grade], k = dist.k_sigma || 2, sd = dist.sigma_good;
  const cnt = {}, tot = {};
  groups.forEach((g) => { cnt[g] = dist.counts[g] || []; tot[g] = cnt[g].reduce((a, b) => a + b, 0) || 1; });
  const [vlo, vhi] = histCore(e, groups, cnt, tot, dist, k, sd);
  const lab = !!opts.label, T = lab ? 15 : 3, base = h - 1.5, x = scale(vlo, vhi, 1, w - 1);
  let s = `<svg class="mini" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" role="img" aria-label="정상과 ${esc(dist.grade)} 분포">`;
  const zone = (a, b) => { const lo = Math.max(Math.min(a, b), vlo), hi = Math.min(Math.max(a, b), vhi); if (hi > lo) s += `<rect x="${x(lo).toFixed(1)}" y="${T - 2}" width="${(x(hi) - x(lo)).toFixed(1)}" height="${(base - T + 2).toFixed(1)}" fill="${C.margin}"/>`; };
  if (sd && dist.lower != null) zone(dist.lower, dist.lower + k * sd);
  if (sd && dist.upper != null) zone(dist.upper - k * sd, dist.upper);
  const paths = groups.map((g) => {
    const bins = []; let mx = 0;
    for (let i = 1; i < n; i++) { if (e[i] <= vlo || e[i - 1] >= vhi) continue; const d = (cnt[g][i] || 0) / tot[g] / ((e[i] - e[i - 1]) || 1e-9); bins.push([Math.max(e[i - 1], vlo), Math.min(e[i], vhi), d]); mx = Math.max(mx, d); }
    return { bins, mx };
  });
  paths.forEach(({ bins, mx }, gi) => {   // each group to its own peak: shapes are compared, not heights
    if (!bins.length || !mx) return;
    const y = (d) => base - (d / mx) * (base - T - 1), col = gi ? C.coral : C.teal;
    let p = ""; bins.forEach((b, i) => { p += `${i ? "L" : "M"}${x(b[0]).toFixed(1)},${y(b[2]).toFixed(1)}L${x(b[1]).toFixed(1)},${y(b[2]).toFixed(1)}`; });
    s += `<path d="${p}L${x(bins[bins.length - 1][1]).toFixed(1)},${base}L${x(bins[0][0]).toFixed(1)},${base}Z" fill="${col}" fill-opacity=".15"/><path d="${p}" fill="none" stroke="${col}" stroke-width="${opts.stroke || 1.5}" stroke-linejoin="round"/>`;
  });
  [["하한", dist.lower], ["상한", dist.upper]].forEach(([nm, v]) => {
    if (v == null || v < vlo || v > vhi) return;
    s += `<line x1="${x(v).toFixed(1)}" x2="${x(v).toFixed(1)}" y1="${T - 3}" y2="${base}" stroke="${C.amberHi}" stroke-width="1.3" stroke-dasharray="3 2.5"/>`;
    if (lab) s += `<text x="${Math.max(14, Math.min(w - 14, x(v))).toFixed(1)}" y="10" text-anchor="middle" style="fill:${C.amberHi};font-weight:650;font-size:10.5px">${nm}</text>`;
  });
  return s + `<line x1="1" x2="${w - 1}" y1="${base}" y2="${base}" stroke="${C.axis}"/></svg>`;
}
/* a value on a 0..1 track with shaded bands and one dashed reference line */
function gaugeTrack(v, stops, ref, color) {
  const w = 150; let s = `<svg class="gtrack" width="100%" height="22" viewBox="0 0 ${w} 22" preserveAspectRatio="none">`, x0 = 0;
  const shade = [C.grid, C.axis, mixHex(C.axis, C.ink3, 0.45), mixHex(C.axis, C.ink3, 0.9)];
  stops.forEach((to, i) => { s += `<rect x="${x0 * w + (i ? 1 : 0)}" y="8" width="${Math.max((to - x0) * w - (i ? 1 : 0), 0)}" height="6" rx="2" fill="${shade[Math.min(i, 3)]}"/>`; x0 = to; });
  if (ref != null) s += `<line x1="${ref * w}" x2="${ref * w}" y1="2" y2="20" stroke="${C.ink}" stroke-width="1.4" stroke-dasharray="2 2"/>`;
  return s + `<circle cx="${Math.max(0.04, Math.min(0.96, v)) * w}" cy="11" r="6" fill="${color || C.teal}" stroke="${C.panel}" stroke-width="2"/></svg>`;
}
/* the limit, the marginal band inside it, the good mean and the grade median on one sigma axis */
function limitAxis(p, goodSigma) {
  if (!p || p.none || p.d == null) return "";
  const w = 150, u = 15, xl = p.up ? 104 : 46, dir = p.up ? -1 : 1, X = (sig) => Math.max(6, Math.min(w - 6, xl + dir * sig * u));
  let s = `<svg class="gtrack" width="100%" height="26" viewBox="0 0 ${w} 26" preserveAspectRatio="xMidYMid meet"><line x1="4" x2="${w - 4}" y1="13" y2="13" stroke="${C.axis}" stroke-width="2"/>`;
  const a = X(0), b = X(p.k);
  s += `<rect x="${Math.min(a, b)}" y="7" width="${Math.abs(b - a)}" height="12" fill="${C.margin}"/><line x1="${xl}" x2="${xl}" y1="2" y2="24" stroke="${C.amberHi}" stroke-width="1.6" stroke-dasharray="3 2"/>`;
  if (goodSigma != null) s += `<circle cx="${X(goodSigma)}" cy="13" r="5" fill="${C.teal}" stroke="${C.panel}" stroke-width="2"/>`;
  return s + `<circle cx="${X(p.d)}" cy="13" r="6" fill="${C.coral}" stroke="${C.panel}" stroke-width="2"/></svg>`;
}
