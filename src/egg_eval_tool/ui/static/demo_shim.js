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

  /* Port of egg_eval_tool.methods.sweetspot.search (same rules). */
  function search(body) {
    const trade = D.tables.tradeoff.rows;
    const scenarios = [...new Set(trade.map((r) => r.scenario_id))].sort();
    const sid = body.scenario_id || scenarios[0];
    const rows = trade.filter((r) => r.scenario_id === sid);
    const dims = rows.some((r) => r.t2 !== null && r.t2 !== undefined) ? 2 : 1;
    const pts = new Map();
    const cols = new Set();
    rows.forEach((r) => {
      const k = dims === 2 ? r.t1 + "|" + r.t2 : String(r.t1);
      if (!pts.has(k)) pts.set(k, { t1: r.t1, t2: dims === 2 ? r.t2 : null, v: {} });
      pts.get(k).v[r.grade_code + "|" + r.metric] = r.value;
      cols.add(r.grade_code + "|" + r.metric);
    });
    const P = [...pts.values()].sort((a, b) => a.t1 - b.t1 || (a.t2 ?? 0) - (b.t2 ?? 0));
    const colList = [...cols].sort();
    const targets = (body.targets || []).filter((t) => t.value !== "" && t.value !== null && cols.has(t.group_grade + "|" + t.type))
      .map((t) => ({ group_grade: t.group_grade, type: t.type, value: +t.value }));
    const viol = P.map(() => 0);
    const sat = {};
    targets.forEach((t) => {
      const k = t.group_grade + "|" + t.type;
      sat[k] = P.map((p, i) => {
        const ex = Math.max(0, p.v[k] - t.value) / Math.max(t.value, 1e-12);
        viol[i] += ex;
        return ex === 0;
      });
    });
    const ok = viol.map((v) => v === 0);
    let region = [], bbox = null, bestI = 0;
    const idxOk = ok.map((f, i) => (f ? i : -1)).filter((i) => i >= 0);
    if (idxOk.length) {
      if (dims === 1) {
        let start = null, prev = null;
        P.forEach((p, i) => {
          if (ok[i] && start === null) start = p.t1;
          if (!ok[i] && start !== null) { region.push([start, prev]); start = null; }
          prev = p.t1;
        });
        if (start !== null) region.push([start, P[P.length - 1].t1]);
        const widest = region.reduce((a, r) => (r[1] - r[0] > a[1] - a[0] ? r : a), region[0]);
        const mid = (widest[0] + widest[1]) / 2;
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
    } else {
      bestI = viol.reduce((a, v, i) => (v < viol[a] ? i : a), 0);
    }
    const keys = Object.keys(sat), conflicts = [];
    for (let a = 0; a < keys.length; a++) for (let b = a + 1; b < keys.length; b++) {
      const A = sat[keys[a]], B = sat[keys[b]];
      if (A.some(Boolean) && B.some(Boolean) && !A.some((x, i) => x && B[i])) {
        const [ga, ta] = keys[a].split("|"), [gb, tb] = keys[b].split("|");
        conflicts.push([{ group_grade: ga, type: ta }, { group_grade: gb, type: tb }]);
      }
    }
    const best = dims === 2 ? { t1: P[bestI].t1, t2: P[bestI].t2 } : { t1: P[bestI].t1 };
    const tmap = Object.fromEntries(targets.map((t) => [t.group_grade + "|" + t.type, t.value]));
    const impact = colList.map((k) => {
      const [g, metric] = k.split("|");
      const cur = P[0].v[k], nw = P[bestI].v[k], tv = tmap[k];
      const status = tv === undefined ? "none" : nw <= tv ? "met" : "exceeded";
      const rel = cur ? (nw - cur) / Math.abs(cur) : 0;
      return { proposal_id: sid, changed_checks_json: JSON.stringify(best), grade_code: g, metric, cur_value: cur, new_value: nw,
        delta: nw - cur, target_type: tv === undefined ? null : metric, target_value: tv ?? null, status,
        side_effect: nw > cur && ((tv !== undefined && nw > tv) || (tv === undefined && rel > 0.1)) };
    });
    return json({ source: D.tables.tradeoff.source, scenario_id: sid, dims, feasible: idxOk.length > 0, region, bbox, best,
      violation_sum: viol[bestI], conflicts, impact, curves: rows,
      checks: [rows[0].check_1, rows[0].check_2].filter((c) => typeof c === "string" && c),
      scenarios, scenario_info: (D.status.fixture || {}).scenarios || {} });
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
      if (path === "/api/status") return json(D.status);
      if (path === "/api/storage") return json(D.storage);
      if (path === "/api/config") return json(D.config);
      if (path === "/api/overview") return json(D.overview);
      if (path.startsWith("/api/table/")) return table(path.split("/").pop(), q);
      if (path === "/api/evidence_keys") return json(D.evidence_keys);
      if (path === "/api/evidence_items") {
        const keys = (q.get("keys") || "").split(",").filter(Boolean);
        return json({ source: D.evidence_keys.source, items: keys.map((k) => ({ key: k, ...(D.details[k] || { meta: null, dist: null, trend: [] }) })) });
      }
      if (path === "/api/detail") {
        const k = q.get("grade") + "|" + q.get("check");
        if (D.details[k]) return json(D.details[k]);
        const m = D.tables.meta_assoc.rows.find((r) => r.group_grade === q.get("grade") && r.check_code === q.get("check"));
        return json({ source: D.tables.meta_assoc.source, meta: m || null, dist: null, trend: [] });
      }
    } else {
      if (path === "/api/sweetspot") return search(body);
      if (path === "/api/control" || path === "/api/fixtures") return json({ error: DEMO_MSG }, 400);
      if (path === "/api/config") return json({ ok: false, message: DEMO_MSG });
      if (path === "/api/evidence") return json({ error: DEMO_MSG }, 400);
    }
    return json({ error: "not found" }, 404);
  };

  document.addEventListener("DOMContentLoaded", () => {
    const h = document.querySelector(".top .sp");
    if (h) h.insertAdjacentHTML("afterend", `<span class="tag demo" title="${DEMO_MSG}">데모 · 합성 데이터</span>`);
  });
})();
