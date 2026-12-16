/* Static demo shim: answers /api/* from embedded data so the UI runs without the local server.
   Loaded only by the static demo build (tools/build_static_demo.py), never by the real UI. */
"use strict";
(function () {
  const D = window.DEMO_DATA;
  const json = (obj, status = 200) => new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json" } });
  const DEMO_MSG = "데모 페이지에서는 실행·저장 기능이 동작하지 않습니다. 로컬 서버(python -m egg_eval_tool ui)에서 사용하세요.";

  function table(name, q) {
    const t = D.tables[name];
    if (!t) return json({ error: "unknown table" }, 404);
    let rows = t.rows;
    for (const col of ["group_grade", "check_code", "case_type", "scenario_id", "proposal_id", "grade_code"]) {
      if (q.get(col) && t.columns.includes(col)) rows = rows.filter((r) => r[col] === q.get(col));
    }
    if (q.get("min_score") && t.columns.includes("score")) rows = rows.filter((r) => (r.score ?? -Infinity) >= +q.get("min_score"));
    const sort = q.get("sort");
    if (sort && t.columns.includes(sort)) {
      const asc = q.get("asc") === "1";
      rows = rows.slice().sort((a, b) => {
        const x = a[sort], y = b[sort];
        if (x === null || x === undefined) return 1;
        if (y === null || y === undefined) return -1;
        return asc ? (x > y ? 1 : x < y ? -1 : 0) : (x < y ? 1 : x > y ? -1 : 0);
      });
    }
    const limit = +(q.get("limit") || 500);
    return json({ table: name, source: t.source, total: rows.length, rows: rows.slice(0, limit), columns: t.columns });
  }

  /* Port of egg_eval_tool.methods.sweetspot.search (same rules, incl. hold-current targets). */
  const NON_GRADE = new Set(["good_loss"]);
  /* demo only: target sets live in this browser (localStorage may be unavailable -> memory) */
  let memSets = [];
  const seedSets = () => {  // two example presets so the demo shows the list
    const t = (D.overview.targets || []).filter((x) => x.group_grade !== D.overview.good_grade);
    const tight = t.map((x) => ({ ...x, value: +(x.value * 0.85).toPrecision(4) }));
    return [{ name: "품질 우선", targets: tight, tolerance: 0.001, objective: "max_good", saved_at: 0 },
            { name: "손실 최소", targets: t.slice(0, 1).concat([{ group_grade: "good_loss", type: "ratio", value: 0.004 }]), tolerance: 0.005, objective: "max_good", saved_at: 0 }];
  };
  memSets = seedSets();
  const loadSets = () => { try { const v = localStorage.getItem("egg-target-sets"); return v === null ? memSets : JSON.parse(v); } catch (e) { return memSets; } };
  const saveSets = (v) => { memSets = v; try { localStorage.setItem("egg-target-sets", JSON.stringify(v)); } catch (e) { /* memory only */ } };
  Object.values(D.tables).forEach((t) => {  // columnar tables -> rows
    if (!t.cols) return;
    t.rows = Array.from({ length: t.n }, (_, i) => Object.fromEntries(t.columns.map((c) => {
      const col = t.cols[c]; return [c, Array.isArray(col) ? col[i] : col.idx[i] < 0 ? null : col.dict[col.idx[i]]];
    })));
    delete t.cols;
  });
  const scenInfo = () => (D.tables.tradeoff.source === "result" ? ((D.status.results || {}).scenarios) : (D.status.fixture || {}).scenarios) || {};
  function search(body) {
    const trade = D.tables.tradeoff.rows;
    const scenarios = [...new Set(trade.map((r) => r.scenario_id))].sort();
    const sid = body.scenario_id || scenarios[0];
    const rows = trade.filter((r) => r.scenario_id === sid);
    const dims = rows.some((r) => r.t2 !== null && r.t2 !== undefined) ? 2 : 1;
    const pts = new Map(), cols = new Set();
    rows.forEach((r) => {
      const k = dims === 2 ? r.t1 + "|" + r.t2 : String(r.t1);
      if (!pts.has(k)) pts.set(k, { t1: r.t1, t2: dims === 2 ? r.t2 : null, v: {} });
      pts.get(k).v[r.grade_code + "|" + r.metric] = r.value;
      cols.add(r.grade_code + "|" + r.metric);
    });
    const P = [...pts.values()].sort((a, b) => a.t1 - b.t1 || (a.t2 ?? 0) - (b.t2 ?? 0));
    const colList = [...cols].sort();
    const SINFO = scenInfo()[sid] || {}, B = SINFO.base;   // real grids are centred on the current limits
    const base = !B ? 0 : P.reduce((a, p, i) => { const d = (q) => (q.t1 - B.t1) ** 2 + (dims === 2 ? (q.t2 - B.t2) ** 2 : 0); return d(p) < d(P[a]) ? i : a; }, 0);
    const hold = body.hold === undefined ? { tolerance: 0.001 } : body.hold;
    const SER = body.side_effect_rel ?? 0.001;
    const GOOD = D.overview.good_grade, SKIP = new Set(GOOD ? [GOOD] : []);
    const tg = (body.targets || []).filter((t) => !SKIP.has(t.group_grade)).filter((t) => t.value !== "" && t.value !== null && cols.has(t.group_grade + "|" + t.type))
      .map((t) => ({ group_grade: t.group_grade, type: t.type, value: +t.value, hold: false }));
    if (hold && hold.enabled !== false) {
      const done = new Set(tg.map((t) => t.group_grade)), pref = hold.metric || "ratio", tol = +(hold.tolerance || 0);
      [...new Set(colList.map((k) => k.split("|")[0]))].filter((g) => !NON_GRADE.has(g) && !done.has(g) && !SKIP.has(g)).sort().forEach((g) => {
        const metric = cols.has(g + "|" + pref) ? pref : colList.find((k) => k.startsWith(g + "|")).split("|")[1];
        tg.push({ group_grade: g, type: metric, value: P[base].v[g + "|" + metric] * (1 + tol), hold: true });
      });
    }
    const viol = P.map(() => 0), sat = {};
    tg.forEach((t) => {
      const k = t.group_grade + "|" + t.type, den = Math.max(t.value, 1e-9, Math.abs(t.value) * 1e-6);
      sat[k] = P.map((p, i) => { const ex = Math.max(0, p.v[k] - t.value) / den; viol[i] += ex; return ex === 0; });
    });
    const ok = viol.map((v) => v === 0), idxOk = ok.map((f, i) => (f ? i : -1)).filter((i) => i >= 0);
    let region = [], bbox = null, bestI = 0;
    if (idxOk.length) {
      if (dims === 1) {
        let start = null, prev = null;
        P.forEach((p, i) => { if (ok[i] && start === null) start = p.t1; if (!ok[i] && start !== null) { region.push([start, prev]); start = null; } prev = p.t1; });
        if (start !== null) region.push([start, P[P.length - 1].t1]);
        const widest = region.reduce((a, r) => (r[1] - r[0] > a[1] - a[0] ? r : a), region[0]), mid = (widest[0] + widest[1]) / 2;
        bestI = idxOk.reduce((a, i) => (Math.abs(P[i].t1 - mid) < Math.abs(P[a].t1 - mid) ? i : a), idxOk[0]);
        bbox = { t1: [region[0][0], region[region.length - 1][1]] };
      } else {
        region = idxOk.map((i) => [P[i].t1, P[i].t2]);
        const c1 = idxOk.reduce((a, i) => a + P[i].t1, 0) / idxOk.length, c2 = idxOk.reduce((a, i) => a + P[i].t2, 0) / idxOk.length;
        const d = (i) => (P[i].t1 - c1) ** 2 + (P[i].t2 - c2) ** 2;
        bestI = idxOk.reduce((a, i) => (d(i) < d(a) ? i : a), idxOk[0]);
        const t1s = idxOk.map((i) => P[i].t1), t2s = idxOk.map((i) => P[i].t2);
        bbox = { t1: [Math.min(...t1s), Math.max(...t1s)], t2: [Math.min(...t2s), Math.max(...t2s)] };
      }
    } else bestI = viol.reduce((a, v, i) => (v < viol[a] ? i : a), 0);
    const OBJ = body.objective || "max_good", GK = GOOD + "|ratio";
    if (OBJ === "max_good" && cols.has(GK)) {
      const vmin = Math.min(...viol), cand = idxOk.length ? idxOk : viol.map((v, i) => (v <= vmin + 1e-12 ? i : -1)).filter((i) => i >= 0);
      const top = Math.max(...cand.map((i) => P[i].v[GK])), keep = cand.filter((i) => P[i].v[GK] >= top - Math.max(Math.abs(top), 1e-12) * 1e-9);
      if (!keep.includes(bestI)) {
        const d = (i) => (P[i].t1 - P[bestI].t1) ** 2 + (dims === 2 ? (P[i].t2 - P[bestI].t2) ** 2 : 0);
        bestI = keep.reduce((a, i) => (d(i) < d(a) ? i : a), keep[0]);
      }
    }
    const hmap = Object.fromEntries(tg.map((t) => [t.group_grade + "|" + t.type, t.hold]));
    const keys = Object.keys(sat), conflicts = [];
    for (let a = 0; a < keys.length; a++) for (let b = a + 1; b < keys.length; b++) {
      const A = sat[keys[a]], B = sat[keys[b]];
      if (A.some(Boolean) && B.some(Boolean) && !A.some((x, i) => x && B[i])) {
        const [ga, ta] = keys[a].split("|"), [gb, tb] = keys[b].split("|");
        conflicts.push([{ group_grade: ga, type: ta, hold: hmap[keys[a]] }, { group_grade: gb, type: tb, hold: hmap[keys[b]] }]);
      }
    }
    const best = dims === 2 ? { t1: P[bestI].t1, t2: P[bestI].t2 } : { t1: P[bestI].t1 };
    const tmap = Object.fromEntries(tg.map((t) => [t.group_grade + "|" + t.type, t.value]));
    const tgGrades = new Set(tg.map((t) => t.group_grade));
    const impact = colList.map((k) => {
      const [g, metric] = k.split("|"), cur = P[base].v[k], nw = P[bestI].v[k], tv = tmap[k];
      const status = tv === undefined ? "none" : nw <= tv ? "met" : "exceeded", rel = cur ? (nw - cur) / Math.abs(cur) : 0;
      return { proposal_id: sid, changed_checks_json: JSON.stringify(best), grade_code: g, metric, cur_value: cur, new_value: nw, delta: nw - cur,
        target_type: tv === undefined ? null : (hmap[k] ? "hold" : metric), target_value: tv ?? null, status,
        side_effect: nw > cur && (cur ? rel > SER : nw > 0) };
    }).filter((r) => !SKIP.has(r.grade_code)).filter((r) => tmap[r.grade_code + "|" + r.metric] !== undefined || (!tgGrades.has(r.grade_code) && (r.metric === "ratio" || NON_GRADE.has(r.grade_code))));
    const rank = (t) => { const k = t.group_grade + "|" + t.type, den = Math.max(t.value, 1e-12);
      return [P[bestI].v[k] / den, Math.max(...P.map((p) => p.v[k])) / den]; };
    const worst = tg.filter((t) => t.hold).map((t) => [t, rank(t)]).filter(([, r]) => r[1] > 1)
      .sort((a, b) => b[1][0] - a[1][0] || b[1][1] - a[1][1]).slice(0, 5).map(([t]) => t);
    const focus = tg.filter((t) => !t.hold).concat(worst).map((t) => [t.group_grade, t.type]);
    const fset = new Set(focus.map((f) => f.join("|")));
    const gk = GOOD + "|ratio", good = cols.has(gk) ? { grade_code: GOOD, cur: P[base].v[gk], new: P[bestI].v[gk],
      min: Math.min(...P.map((p) => p.v[gk])), max: Math.max(...P.map((p) => p.v[gk])) } : null;
    const gradeInfo = [...new Set(colList.map((k) => k.split("|")[0]))].filter((g) => !SKIP.has(g)).sort().map((g) => {
      const metric = cols.has(g + "|ratio") ? "ratio" : colList.find((k) => k.startsWith(g + "|")).split("|")[1], k = g + "|" + metric, cur = P[base].v[k];
      const rel = P.map((p) => (cur ? (p.v[k] - cur) / Math.abs(cur) : p.v[k] > 0 ? 1e9 : 0)), up = Math.max(...rel), down = Math.min(...rel);
      return { grade_code: g, metric, cur_ratio: metric === "ratio" ? cur : null, cur_count: cols.has(g + "|count") ? P[base].v[g + "|count"] : null,
        max_up: up, max_down: down, moving: Math.max(up, -down) > SER };
    });
    return json({ grade_info: gradeInfo, good, grades: [...new Set(colList.map((k) => k.split("|")[0]))].filter((g) => !NON_GRADE.has(g) && !SKIP.has(g)).sort(),
      point_viol: P.map((p, i) => [p.t1, dims === 2 ? p.t2 : null, viol[i]]), focus, hold_total: tg.filter((t) => t.hold).length,
      objective: OBJ, source: D.tables.tradeoff.source, scenario_id: sid, dims, feasible: idxOk.length > 0, targets: tg, hold, side_effect_rel: SER, region, bbox, best,
      violation_sum: viol[bestI], conflicts, impact, curves: rows.filter((r) => fset.has(r.grade_code + "|" + r.metric)),
      checks: [rows[0].check_1, rows[0].check_2].filter((c) => typeof c === "string" && c),
      scenarios, scenario_info: scenInfo() });
  }

  const realFetch = window.fetch.bind(window);
  window.fetch = async function (input, init) {
    const url = new URL(typeof input === "string" ? input : input.url, location.href);
    if (!url.pathname.startsWith("/api/") && !url.pathname.includes("/api/")) return realFetch(input, init);
    const path = url.pathname.slice(url.pathname.indexOf("/api/"));
    const q = url.searchParams;
    const method = ((init && init.method) || "GET").toUpperCase();
    const body = init && init.body ? JSON.parse(init.body) : {};
    if (method === "GET" && path === "/api/evidence_bundle") {
      const b = atob(D.evidence_bundle_b64), u = new Uint8Array(b.length);
      for (let i = 0; i < b.length; i++) u[i] = b.charCodeAt(i);
      return new Response(u.buffer, { headers: { "Content-Type": "application/octet-stream" } });
    }
    if (method === "GET") {
      if (path === "/api/status") {   // demo: keep the frozen running snapshot "now"
        const st = JSON.parse(JSON.stringify(D.status)), P = st.status && st.status.progress;
        if (P) { const d = Date.now() / 1000 - P.updated; ["started", "updated", "finish_at"].forEach((k) => { if (P[k]) P[k] += d; });
          P.history.forEach((h) => { h[0] += d; }); }
        return json(st);
      }
      if (path === "/api/storage") return json(D.storage);
      if (path === "/api/replay_candidates") return json({ available: false, candidates: [] });   // demo: no replay cache
      if (path === "/api/config") return json(D.config);
      if (path === "/api/overview") return json(D.overview);
      if (path.startsWith("/api/table/")) return table(path.split("/").pop(), q);
      if (path === "/api/evidence_keys") return json(D.evidence_keys);
      if (path === "/api/signals") return json(D.signals);
      if (path === "/api/target_sets" && method === "GET") return json({ sets: loadSets() });
      if (path === "/api/criteria" && method === "GET") return json(critStatus());
      if (path === "/api/evidence_items") {
        const keys = (q.get("keys") || "").split(",").filter(Boolean);
        return json({ source: D.evidence_keys.source, items: keys.map((k) => ({ key: k, ...(D.details[k] || { meta: null, dist: null, trend: [] }) })) });
      }
      if (path === "/api/monitor") return json({ ...D.monitor, decisions: loadDec() });
      if (path === "/api/monitor_detail") {
        const k = q.get("grade") + "|" + q.get("check");
        return D.monitor_details[k] ? json(D.monitor_details[k]) : json({ error: "데모에 없는 항목입니다" }, 404);
      }
      if (path === "/api/detail") {
        const k = q.get("grade") + "|" + q.get("check");
        if (D.details[k]) return json(D.details[k]);
        const m = D.tables.meta_assoc.rows.find((r) => r.group_grade === q.get("grade") && r.check_code === q.get("check"));
        return json({ source: D.tables.meta_assoc.source, meta: m || null, dist: null, trend: [] });
      }
    } else {
      if (path === "/api/decision") {   // demo: decisions live in this page only
        const d = loadDec();
        if (!body.status) delete d[body.key]; else { const { key, ...rest } = body; d[key] = { ...rest, updated: Date.now() / 1000 }; }
        DEC = d;
        return json({ ok: true, decisions: d });
      }
      if (path === "/api/config_probe") return json({ ok: false, message: DEMO_MSG });
      if (["/api/aggregate", "/api/export_excel", "/api/storage/cleanup", "/api/storage/retire"].includes(path)) return json({ ok: false, message: DEMO_MSG });
      if (path === "/api/sweetspot") return body.checks ? json({ error: "데모에서는 항목 조합을 새로 계산하지 않습니다" }, 400) : search(body);
      if (path === "/api/criteria/parse") {
        if (body.excel_b64) return json({ envs: [], error: "데모에서는 엑셀 불러오기를 읽지 않습니다 · 로컬 도구에서 동작합니다. ‘표 붙여넣기’로 확인해 보세요" });
        return json({ envs: parseEnvs(body).map(({ _rows, ...e }) => e) });
      }
      if (path === "/api/criteria/save") {
        if (body.excel_b64) return json({ ok: false, message: "데모에서는 엑셀 저장을 지원하지 않습니다" });
        const envs = parseEnvs(body), bad = envs.flatMap((e) => e.errors.map((m) => `${e.name}: ${m}`));
        if (bad.length) return json({ ok: false, message: bad.slice(0, 6).join(" / ") });
        const now = Math.floor(Date.now() / 1000);
        CR.envs = envs.filter((e) => e.rows).map(({ _rows, preview, errors, warnings, ...e }) => ({ ...e, source: "paste", saved_at: now, path: `criteria/${e.id.toLowerCase()}.csv` }));
        if (!CR.envs.length) return json({ ok: false, message: "저장할 기준이 없습니다" });
        return json({ ok: true, ...critStatus() });
      }
      if (path === "/api/criteria/clear") { CR.envs = []; return json({ ok: true, ...critStatus() }); }
      if (path === "/api/proposal_targets") {   // demo: kept in memory for this page
        D.overview.targets = (body.targets || []).filter((t) => t.group_grade && t.value !== "" && t.value != null);
        return json({ ok: true, targets: D.overview.targets, demo: true });
      }
      if (path === "/api/target_sets") {
        const name = String(body.name || "").trim().slice(0, 60);
        if (!name) return json({ error: "이름이 필요합니다" }, 400);
        const sets = loadSets().filter((x) => x.name !== name);
        if (!body.delete) sets.push({ name, targets: body.targets || [], tolerance: +body.tolerance || 0, objective: body.objective || "max_good", saved_at: Math.floor(Date.now() / 1000) });
        saveSets(sets); return json({ sets });
      }
      if (path === "/api/control" || path === "/api/fixtures") return json({ error: DEMO_MSG }, 400);
      if (path === "/api/config_form") {   // demo: show the saved message, keep values in this page only
        const f = D.config.form || {}, ch = Object.entries(body.values || {}).filter(([k, v]) => (f[k] ?? null) !== v).map(([k]) => k);
        Object.assign(f, body.values || {});
        return json({ ok: true, saved_at: Date.now() / 1000, changed: ch, running: false, demo: true });
      }
      if (path === "/api/config") return json({ ok: false, message: DEMO_MSG });
      if (path === "/api/evidence") return json({ error: DEMO_MSG }, 400);
    }
    return json({ error: "not found" }, 404);
  };

  window.DEMO_MODE = DEMO_MSG;

  /* demo: environment criteria tables live in memory (same rules as the server parser) */
  const CR = { envs: [] };
  let DEC = null;
  const loadDec = () => DEC || (DEC = {});
  const ALI = { grade: ["grade", "gradecode", "등급", "그레이드", "판정등급"], item: ["item", "check", "checkcode", "아이템", "항목", "평가항목", "테스트", "test"],
    lower: ["lower", "lsl", "low", "min", "하한", "하한값", "최소"], upper: ["upper", "usl", "high", "max", "상한", "상한값", "최대"], unit: ["unit", "단위"] };
  const aliasOf = (c) => { const k = String(c || "").trim().replace(/[\s_]/g, "").toLowerCase(); return Object.keys(ALI).find((a) => ALI[a].includes(k)); };
  const num = (v) => { const t = String(v ?? "").trim().replace(/,/g, ""); if (["", "-", "–", "nan", "None"].includes(t)) return null; const x = Number(t); if (Number.isNaN(x)) throw new Error("nan"); return x; };
  function parseText(text) {
    const lines = String(text || "").replace(/\r\n?/g, "\n").split("\n").filter((l) => l.trim());
    if (!lines.length) return { rows: [], errors: ["표가 비어 있습니다"], warnings: [] };
    const sep = lines[0].includes("\t") ? "\t" : lines[0].includes(",") ? "," : /\s+/;
    const cells = lines.map((l) => l.split(sep));
    let hm = {}; cells[0].forEach((c, i) => { const k = aliasOf(c); if (k && !(k in hm)) hm[k] = i; });
    let start = 1; const errors = [], warnings = [];
    if (!("grade" in hm && "item" in hm)) { hm = { grade: 0, item: 1, lower: 2, upper: 3, unit: 4 }; start = 0; warnings.push("머리글이 없어 열 순서를 등급 · 아이템 · 하한 · 상한 · 단위로 읽었습니다"); }
    const rows = [], seen = {};
    cells.slice(start).forEach((r, j) => {
      const n = j + start + 1, get = (k) => (k in hm ? (r[hm[k]] ?? "").trim() : "");
      const g = get("grade"), it = get("item"); if (!g && !it) return;
      if (it) seen[it] = (seen[it] || 0) + 1;
      let lo, hi; try { lo = num(get("lower")); hi = num(get("upper")); } catch (e) { errors.push(`${n}행: 하한/상한이 숫자가 아닙니다`); return; }
      if (!g || !it) return errors.push(`${n}행: 등급과 아이템이 모두 필요합니다`);
      if (lo == null && hi == null) return errors.push(`${n}행 ${it}: 하한과 상한이 모두 비어 있습니다`);
      if (lo != null && hi != null && lo > hi) return errors.push(`${n}행 ${it}: 하한(${lo})이 상한(${hi})보다 큽니다`);
      rows.push({ grade: g, item: it, lower: lo, upper: hi, unit: get("unit") || null });
    });
    const dup = Object.keys(seen).filter((k) => seen[k] > 1);
    if (dup.length) errors.push(`같은 환경에 같은 아이템이 두 번 이상 있습니다: ${dup.slice(0, 8).join(", ")}`);
    return { rows, errors, warnings };
  }
  const parseEnvs = (body) => (body.envs || []).slice(0, 2).map((e, i, all) => {
    const p = String(e.text || "").trim() ? parseText(e.text) : { rows: [], errors: i === 0 && all[1] && String(all[1].text || "").trim() ? ["환경1 표가 비어 있습니다 (환경2만 넣을 수 없습니다)"] : [], warnings: [] };
    return { id: `E${i + 1}`, name: (e.name || `환경${i + 1}`).trim(), errors: p.errors, warnings: p.warnings, rows: p.rows.length,
      grades: new Set(p.rows.map((r) => r.grade)).size, items: new Set(p.rows.map((r) => r.item)).size, preview: p.rows.slice(0, 8), _rows: p.rows }; });
  const critStatus = () => ({ envs: CR.envs, good_grade: D.overview.good_grade,
    merged: CR.envs.length ? { ok: true, gate: CR.envs.reduce((a, e) => a + e.rows, 0), checks: (D.criteria && D.criteria.merged.checks) || 0 } : (D.criteria ? D.criteria.merged : { ok: true, gate: 0, checks: 0 }) });
  window.__critDemo = { parseEnvs, critStatus, CR };  // the header source chip says "demo"
})();
