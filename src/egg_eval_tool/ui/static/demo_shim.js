/* Static demo shim: answers /api/* from embedded data so the UI runs without the local server.
   Loaded only by the static demo build (tools/build_static_demo.py), never by the real UI. */
"use strict";
(function () {
  const D = window.DEMO_DATA;
  /* egg maps travel packed: the layout (positions, grids) once per shape, the grade and cut-off elements as index lists */
  const unpackMap = (m) => {
    if (!m.layout) return m;
    const lay = (D.map_layouts || {})[m.layout] || {}, n = m.v.length, flags = (ix) => { const a = new Array(n).fill(0); (ix || []).forEach((i) => { a[i] = 1; }); return a; };
    const { layout, grade_i, cut_i, ...rest } = m;
    return { ...rest, ...lay, grade: flags(grade_i), cut: flags(cut_i) };
  };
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

  Object.values(D.tables).forEach((t) => {  // columnar tables -> rows
    if (!t.cols) return;
    t.rows = Array.from({ length: t.n }, (_, i) => Object.fromEntries(t.columns.map((c) => {
      const col = t.cols[c]; return [c, Array.isArray(col) ? col[i] : col.idx[i] < 0 ? null : col.dict[col.idx[i]]];
    })));
    delete t.cols;
  });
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
      if (path === "/api/config") return json(D.config);
      if (path === "/api/overview") return json(D.overview);
      if (path.startsWith("/api/table/")) return table(path.split("/").pop(), q);
      if (path === "/api/evidence_keys") return json(D.evidence_keys);
      if (path === "/api/signals") return json(D.signals);
      if (path === "/api/criteria" && method === "GET") return json(critStatus());
      if (path === "/api/evidence_items") {
        const keys = (q.get("keys") || "").split(",").filter(Boolean);
        return json({ source: D.evidence_keys.source, items: keys.map((k) => ({ key: k, ...(D.details[k] || { meta: null, dist: null, trend: [] }) })) });
      }
      if (path === "/api/item_ladder") {
        const L = (D.ladders || {})[q.get("check")];
        if (!L) return json({ error: "데모에 없는 아이템입니다" }, 404);
        const want = (q.get("grades") || "").split(","), grades = {};
        want.forEach((g) => { if (L.grades[g]) grades[g] = L.grades[g]; });
        return json({ ...L, grades });
      }
      if (path === "/api/grade_space") return json(D.grade_space || {});
      if (path === "/api/monitor_try") {
        const t = (D.monitor_tries || {})[q.get("grade") + "|" + q.get("check") + "|" + (q.get("side") || "upper")];
        return t ? json(t) : json({ error: "데모에 없는 조합입니다" }, 404);
      }
      if (path === "/api/item_grades") return json({ check: q.get("check"), grades: (D.item_grades || {})[q.get("check")] || [] });
      if (path === "/api/grade_info") return json(D.grade_info[q.get("grade")] || { grade: q.get("grade"), gates: [], alike: [], rate: [] });
      if (path === "/api/monitor") return json({ ...D.monitor, decisions: loadDec() });
      if (path === "/api/monitor_warm") return json({ queued: 0 });
      if (path === "/api/monitor_detail") {
        const k = q.get("grade") + "|" + q.get("check"), det = D.monitor_details[k];
        if (det && det.map) det.map = unpackMap(det.map);
        return det ? json(det) : json({ error: "데모에 없는 아이템입니다" }, 404);
      }
      if (path === "/api/monitor_egg") {
        const m = (D.monitor_eggs || {})[q.get("grade") + "|" + q.get("check") + "|" + q.get("egg")];
        return m ? json(unpackMap(m)) : json({ error: "데모에는 이 egg의 맵이 들어 있지 않습니다" }, 404);
      }
      if (path === "/api/detail") {
        const k = q.get("grade") + "|" + q.get("check");
        if (D.details[k]) return json(D.details[k]);
        const m = D.tables.meta_assoc.rows.find((r) => r.group_grade === q.get("grade") && r.check_code === q.get("check"));
        return json({ source: D.tables.meta_assoc.source, meta: m || null, dist: null, trend: [] });
      }
    } else {
      if (path === "/api/monitor_eggs") {   // demo: laid over one another here, from the egg maps the page carries
        const key = body.grade + "|" + body.check, det = D.monitor_details[key];
        if (!det || !det.map) return json({ error: "데모에 없는 아이템입니다" }, 404);
        det.map = unpackMap(det.map);
        const one = (id) => (det.map.egg === id ? det.map : (D.monitor_eggs || {})[key + "|" + id] ? unpackMap(D.monitor_eggs[key + "|" + id]) : null);
        const ms = (body.eggs || []).map(one);
        if (!ms.length || ms.some((m) => !m)) return json({ error: "데모에는 이 egg의 맵이 들어 있지 않습니다" }, 400);
        const up = det.side === "upper", at = new Map(), out = { n: ms.length, x: [], y: [], meas: [], grade: [], beyond: [], cut: [], marg: {}, maps: [] };
        det.lines.forEach((k) => { out.marg[k.toFixed(1)] = []; });
        if (det.map.grid) out.grid = [];
        ms.forEach((m) => m.x.forEach((x, i) => {
          const id = x + "," + m.y[i]; let p = at.get(id);
          if (p == null) { p = out.x.length; at.set(id, p); out.x.push(x); out.y.push(m.y[i]); ["meas", "grade", "beyond", "cut"].forEach((f) => out[f].push(0)); Object.values(out.marg).forEach((a) => a.push(0)); if (out.grid) out.grid.push(m.grid ? m.grid[i] : 0); }
          if (m.grade[i]) out.grade[p]++;
          const v = m.v[i]; if (v == null) return;
          out.meas[p]++;
          const beyond = up ? v >= det.limit : v <= det.limit;
          if (beyond) { out.beyond[p]++; return; }
          if (m.cut[i]) { out.cut[p]++; return; }
          det.lines.forEach((k) => { const line = up ? det.limit - k * det.sigma : det.limit + k * det.sigma; if (up ? v >= line : v <= line) out.marg[k.toFixed(1)][p]++; });
        }));
        out.maps = (body.maps || []).slice(0, 8).map(one).filter(Boolean);
        return json(out);
      }
      if (path === "/api/decision") {   // demo: decisions live in this page only
        const d = loadDec();
        if (!body.status) delete d[body.key]; else { const { key, ...rest } = body; d[key] = { ...rest, updated: Date.now() / 1000 }; }
        DEC = d;
        return json({ ok: true, decisions: d });
      }
      if (path === "/api/config_probe") return json({ ok: false, message: DEMO_MSG });
      if (["/api/aggregate", "/api/export_excel", "/api/storage/cleanup", "/api/storage/retire"].includes(path)) return json({ ok: false, message: DEMO_MSG });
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
      if (path === "/api/control") {   // demo: the question before trays already processed are processed again
        const f = D.config.form || {}, on = { screen: !!f["analysis.screen.backfill"], grid: !!f["analysis.grid.backfill"] };
        if (body.skip_backfill) { f["analysis.screen.backfill"] = false; f["analysis.grid.backfill"] = false; }
        else if (!body.confirm_rework && (on.screen || on.grid) && ["start", "resume"].includes(body.command)) {
          const n = (D.status.status || {}).units_done || 0;
          const reasons = [on.screen && { key: "screen", trays: Math.round(n * 0.62) }, on.grid && { key: "grid", trays: Math.round(n * 0.88) }].filter(Boolean);
          return json({ ok: false, need_confirm: true, rework: { committed: n, redo: Math.max(...reasons.map((r) => r.trays)), reasons, flags: on, edges: false } });
        }
        return json({ error: DEMO_MSG }, 400);
      }
      if (path === "/api/fixtures") return json({ error: DEMO_MSG }, 400);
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
  const ALI = { grade: ["grade", "gradecode", "등급", "그레이드", "판정등급"], item: ["item", "check", "checkcode", "아이템", "아이템", "평가 아이템", "테스트", "test"],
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
