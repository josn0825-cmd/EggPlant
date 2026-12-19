"""Capture the screenshots of the in-app manual from the static demo (synthetic data only).

    python tools/build_static_demo.py          # the demo the captures are taken from
    python tools/build_manual_shots.py         # writes src/egg_eval_tool/ui/static/manual/*.webp
    python tools/build_static_demo.py          # again, so the demo carries the new captures

Run it after a change to a sheet that the manual shows. Needs Playwright (chromium) and Pillow; neither is needed
to run the tool itself. Each capture opens one sheet, puts it in the state a step describes, rings the places the
step talks about with a number, and saves the part of the window that holds them.
Never point this at a server with real data: the manual ships in the package.
"""
from __future__ import annotations

import argparse
import asyncio
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "src" / "egg_eval_tool" / "ui" / "static" / "manual"

# the demo hands its data over in one assignment; a capture that needs another run state edits it on the way in
TRAP = """(() => { let v; Object.defineProperty(window, "DEMO_DATA", { configurable: true, get: () => v,
  set: (x) => { v = x; try { (%s)(x); } catch (e) { console.error(e); } } }); })();"""
STATE = {
    # before the first run: nothing processed, nothing aggregated
    "idle": """(x) => { const t = x.status, s = t.status; t.worker_alive = false; t.results = null; t.basis = null; t.log = []; t.s2_units = 0; t.s1 = null;
      Object.assign(s, { state: "idle", phase: null, units_total: 0, units_done: 0, units_pending: 0, units_failed: 0, progress: null, current: [], workers_live: [],
        governor: null, stages: {}, finished: null, started: null, aggregate: null, post: null, last_unit: null, eta_seconds: null }); }""",
    # a finished run
    "done": """(x) => { const t = x.status, s = t.status; t.worker_alive = false;
      Object.assign(s, { state: "completed", phase: "done", units_done: s.units_total, units_pending: 0, current: [], workers_live: [], eta_seconds: 0 });
      if (s.stages) Object.keys(s.stages).forEach((k) => { if (s.stages[k] && typeof s.stages[k] === "object") s.stages[k].state = "completed"; });
      if (s.progress) { s.progress.done = s.units_total; s.progress.finish_at = s.progress.updated; } if (s.governor) { s.governor.busy = 0; } }""",
}

# T(selector, text): the first matching element whose text starts with the text
HELP = """window.T = (sel, txt) => [...document.querySelectorAll(sel)].find((e) => e.textContent.trim().startsWith(txt));"""

QUIET = """*, *::before, *::after { animation: none !important; transition: none !important; caret-color: transparent !important; }
#reqbar, #tooltip, #gdocktab.noshot { display: none !important; }
.top.noshot { position: static !important; }
.mk-ring { position: absolute; border: 2px solid #33302e; border-radius: 9px; box-shadow: 0 0 0 2px rgba(255, 250, 244, .95); pointer-events: none; z-index: 99990; }
.mk-no { position: absolute; width: 26px; height: 26px; border-radius: 50%; background: #33302e; color: #fff; font: 700 14px/26px "Pretendard Variable", Pretendard, sans-serif;
  text-align: center; box-shadow: 0 0 0 2px rgba(255, 250, 244, .95); pointer-events: none; z-index: 99991; }"""

# rect of one element or the union of several, in page coordinates
RECT = """(expr) => { let els = (0, eval)(expr); if (!els) return null; if (!els.length && els.getBoundingClientRect) els = [els]; els = [...els].filter(Boolean);
  if (!els.length) return null; let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
  els.forEach((e) => { const r = e.getBoundingClientRect(); if (!r.width && !r.height) return; x0 = Math.min(x0, r.left); y0 = Math.min(y0, r.top); x1 = Math.max(x1, r.right); y1 = Math.max(y1, r.bottom); });
  if (x1 < x0) return null; return { x: x0 + scrollX, y: y0 + scrollY, w: x1 - x0, h: y1 - y0 }; }"""
DRAW = """([marks]) => { marks.forEach((m) => { const g = m.grow, r = document.createElement("div"); r.className = "mk-ring";
    r.style.cssText = `left:${m.x - g}px;top:${m.y - g}px;width:${m.w + 2 * g}px;height:${m.h + 2 * g}px`; if (m.ring) document.body.appendChild(r);
    const n = document.createElement("div"); n.className = "mk-no"; n.textContent = m.n;
    const at = { tl: [m.x - g - 13, m.y - g - 13], tr: [m.x + m.w + g - 13, m.y - g - 13], l: [m.x - g - 13, m.y + m.h / 2 - 13], r: [m.x + m.w + g - 13, m.y + m.h / 2 - 13],
      t: [m.x + m.w / 2 - 13, m.y - g - 13], out: [m.x - g - 32, m.y + m.h / 2 - 13], bl: [m.x - g - 13, m.y + m.h + g - 13], br: [m.x + m.w + g - 13, m.y + m.h + g - 13] }[m.at || "tl"];
    n.style.cssText = `left:${at[0]}px;top:${at[1]}px`; document.body.appendChild(n); }); }"""

Q = "document.querySelector"
QA = "document.querySelectorAll"


async def _monitor_card(pg):
    await pg.wait_for_selector("#mlist .mrow", timeout=20000)
    await pg.locator("#mlist .mrow").first.click()
    await pg.wait_for_selector("#mroc svg", timeout=20000)
    await pg.wait_for_timeout(700)


async def _signal_detail(pg):
    await pg.wait_for_selector(".srow.one", timeout=20000)
    await pg.locator(".srow.one").nth(1).click()
    await pg.wait_for_selector("#sdefopen", timeout=20000)
    await pg.wait_for_timeout(900)


async def _dock(pg):
    await _monitor_card(pg)
    await pg.locator("#gdocktab").click()
    await pg.wait_for_selector("#gdock .gcbtn", timeout=20000)
    await pg.wait_for_timeout(900)


async def _pick_egg(pg):
    await _monitor_card(pg)
    await pg.evaluate("document.querySelector('#mscat').scrollIntoView({ block: 'start' }); scrollBy(0, -90)")
    await pg.wait_for_timeout(300)


async def _pick_many(pg):
    await _pick_egg(pg)
    bx = await pg.locator("#mscat").bounding_box()
    await pg.mouse.move(bx["x"] + bx["width"] * 0.30, bx["y"] + bx["height"] * 0.22)
    await pg.mouse.down()
    await pg.mouse.move(bx["x"] + bx["width"] * 0.52, bx["y"] + bx["height"] * 0.62, steps=6)
    await pg.mouse.up()
    await pg.wait_for_selector("#mmap .mth", timeout=20000)
    await pg.wait_for_timeout(900)


async def _period_dialog(pg):
    await pg.wait_for_selector("#periodbtn", timeout=20000)
    await pg.locator("#periodbtn").click()
    await pg.wait_for_selector(".pmodal", timeout=20000)
    await pg.locator("#pmpre button").nth(1).click()
    await pg.wait_for_timeout(300)


async def _rework_dialog(pg):
    """turn the fill-in switch on (kept in the page only), then press the run button"""
    await pg.evaluate("location.hash = '#config'")
    await pg.wait_for_selector("[data-k='analysis.screen.backfill']", timeout=20000)
    await pg.locator("[data-k='analysis.screen.backfill']").check()
    await pg.locator("[data-k='analysis.grid.backfill']").check()
    await pg.locator("#fsave").click()
    await pg.wait_for_timeout(500)
    await pg.evaluate("location.hash = '#run'")
    await pg.wait_for_selector("#run-top .rcw button", timeout=20000)
    await pg.wait_for_timeout(600)
    await pg.locator("#run-top .rcw button").first.click()
    await pg.wait_for_selector(".rwmodal", timeout=20000)
    await pg.wait_for_timeout(400)


async def _decisions(pg):
    """a few decisions, so the list of settled definitions has something to show"""
    for i, st in enumerate(["confirmed", "candidate", "confirmed", "hold"]):
        await pg.goto(pg.url.split("#")[0] + "#monitor")
        await pg.wait_for_selector("#mglist .mgr", timeout=20000)
        await pg.locator("#mglist .mgr").nth(i).click()
        await pg.wait_for_selector("#mlist .mrow", timeout=20000)
        await pg.locator("#mlist .mrow").first.click()
        await pg.wait_for_selector(f"#mdet [data-st='{st}']", timeout=20000)
        await pg.wait_for_timeout(400)
        if i == 0:
            await pg.fill("#mmemo", "주간 점검에 포함")
        await pg.locator(f"#mdet [data-st='{st}']").click()
        await pg.wait_for_timeout(500)
    await pg.evaluate("location.hash = '#decided'")
    await pg.wait_for_selector("#dpiv", timeout=20000)
    await pg.wait_for_timeout(700)


# name, window, sheet, run state, preparation, marks, what to keep in the picture, padding.
# A mark is (number, elements, where the number sits, ring growth); a fifth value False draws the number alone.
SHOTS = [
    dict(name="01_run_start", size=(1280, 820), hash="run", state="idle", marks=[
        (1, f"{Q}('#periodbtn')", "tl", 5), (2, f"{Q}('#crit').querySelectorAll('.btn')", "tl", 5), (3, f"{Q}('#run-top .rcw button')", "tl", 5)],
        clip=f"[{Q}('#run-top'), {Q}('#period'), {Q}('#crit')]", pad=14),
    dict(name="01b_run_period", size=(1280, 820), hash="run", state="idle", pre=_period_dialog, marks=[
        (1, f"[{Q}('#pmpre'), {Q}('.pmday')]", "tl", 5), (2, f"[{Q}('#pma').closest('.fld'), {Q}('#pmb').closest('.fld')]", "tl", 5), (3, f"{Q}('#pmsave')", "tr", 5)],
        clip=f"[{Q}('.pmodal')]", pad=22),
    dict(name="02_run_progress", size=(1440, 900), hash="run", marks=[
        (1, f"[...{QA}('#run-top .rcw button')].slice(1)", "tr", 5), (2, f"{Q}('#run-top .rsay, #run-top .runsay, #run-top .say')", "tl", 4),
        (3, f"{Q}('#run-rest .rail')", "tl", 6), (4, f"[{Q}('#reagg'), {Q}('#reagg').nextElementSibling]", "tl", 5)],
        clip=f"[{Q}('#run-top'), {Q}('#crit'), {Q}('#run-rest > .grid')]", pad=14),
    dict(name="03_overview", size=(1280, 900), hash="overview", marks=[
        (1, f"{Q}('.ovsteps')", "tl", 0), (2, f"{Q}('.ovc .flow')", "tl", 6), (3, f"{Q}('.finds')", "tl", 0)],
        clip=f"[{Q}('.ovsteps'), {Q}('.finds')]", pad=16),
    dict(name="04_signals_list", size=(1440, 900), hash="signals", marks=[
        (1, f"{Q}('.sigbar .pivot')", "tl", 4), (2, f"{QA}('.sigbar .fchip[class*=case], .sigbar .fchip.screened')", "t", 4),
        (3, f"[{Q}('.sigbar .seg.mini'), T('.sigbar .fchip', '마지널 구간만')]", "tr", 4), (4, f"{Q}('.sigbar .ssort')", "tr", 4), (5, f"{Q}('.srow.one')", "l", 0)],
        clip=f"[{Q}('.sigsearch'), {QA}('.srow.one')[5]]", pad=16),
    dict(name="05_signal_detail", size=(1600, 1180), hash="signals", pre=_signal_detail, marks=[
        (1, f"{Q}('#sigdetail .verdict')", "tl", 0), (2, f"{Q}('#sigdetail .g4')", "tl", 3),
        (3, f"{Q}('#sigdetail .dcard h3')", "out", 0, False), (4, f"{Q}('#sigdetail .dnav')", "tl", 4)],
        clip=f"[{Q}('#sigdetail')]", pad=10, maxh=920),
    dict(name="05b_signal_open", size=(1600, 2400), hash="signals", pre=_signal_detail, marks=[
        (1, f"{Q}('#sdefopen')", "tr", 5)],
        clip=f"[{Q}('#sigdetail .dmore'), {Q}('#sigdetail .dact')]", pad=14),
    dict(name="06_grade_dock", size=(1600, 900), hash="monitor", pre=_dock, marks=[
        (1, f"{QA}('#gdock .gcbtn')", "bl", 4), (2, f"T('#gdock .gcb2 *', '현행 판정 아이템')", "out", 0, False),
        (3, f"T('#gdock .gcb2 *', '최근 3개월 추이')", "out", 0, False), (4, f"T('#gdock .gcb2 *', '판정 순서에서의 자리')", "out", 0, False)],
        clip=f"[{Q}('#gdock')]", pad=0, extra_left=400),
    dict(name="07_monitor_pick", size=(1440, 900), hash="monitor", pre=_monitor_card, marks=[
        (1, f"{QA}('#mglist .mgr')[4]", "l", 0), (2, f"{Q}('#mgq').parentElement.querySelectorAll('.seg')", "tr", 4),
        (3, f"{Q}('#mlist .mrow.on')", "tl", 0), (4, f"{Q}('#mlist .mfamb')", "r", 3), (5, f"{QA}('#mlist .mrow')[1]", "tl", 0)],
        clip=f"[{Q}('#mgq').closest('.card'), {Q}('#mlist').closest('.card')]", pad=14, maxh=660),
    dict(name="08_monitor_line", size=(1600, 1000), hash="monitor", pre=_monitor_card, marks=[
        (1, f"{Q}('#mpsum')", "tl", 0), (2, f"{Q}('#mk')", "tr", 4), (3, f"{Q}('#munit')", "t", 4), (4, f"{Q}('#malert').closest('label, .malertw, span, div')", "tr", 4), (5, f"{Q}('#mauto')", "r", 4)],
        clip=f"[{Q}('#mdet')]", pad=10, maxh=772),
    dict(name="09_monitor_charts", size=(1600, 1500), hash="monitor", pre=_pick_egg, marks=[
        (1, f"T('#mdet h3, #mdet h4, #mdet b', 'egg별 값')", "out", 0, False), (2, f"T('#mdet h3, #mdet h4, #mdet b', 'egg 한 장에서 본 모습')", "out", 0, False),
        (3, f"T('#mdet h3, #mdet h4, #mdet b', 'Warning 곡선')", "out", 0, False)],
        clip=f"[T('#mdet h3, #mdet h4, #mdet b', 'egg별 값').parentElement, {Q}('#mscat'), {Q}('#mmap'), {Q}('#mroc'), {Q}('#mroc').parentElement, {Q}('#mmap').parentElement]", pad=10, hide=".mdbar"),
    dict(name="09b_monitor_multi", size=(1600, 1500), hash="monitor", pre=_pick_many, marks=[
        (1, f"{Q}('#mscsel')", "tl", 6), (2, f"{QA}('#mmap .mth')", "tl", 5)],
        clip=f"[T('#mdet h3, #mdet h4, #mdet b', 'egg별 값').parentElement, {Q}('#mscat'), {Q}('#mmap'), {Q}('#mmap').parentElement]", pad=10, hide=".mdbar"),
    dict(name="10_monitor_decide", size=(1600, 900), hash="monitor", pre=_monitor_card, marks=[
        (1, f"{Q}('#mmemo')", "tl", 3), (2, f"{Q}('.mdbar .mact')", "t", 4), (3, f"{Q}('#mnext')", "tr", 4)],
        clip=f"[{Q}('.mdbar')]", pad=26),
    dict(name="11_decided", size=(1440, 900), hash="monitor", pre=_decisions, marks=[
        (1, f"{Q}('.mpg')", "tl", 4), (2, f"{Q}('#dpiv')", "tl", 4), (3, f"{Q}('#view table tbody tr')", "l", 0),
        (4, f"T('#view .btn', '엑셀')", "tr", 4)],
        clip=f"[...{QA}('#view > .card')]", pad=14, maxh=640),
    dict(name="12_export", size=(1440, 820), hash="evidence", marks=[
        (1, f"T('#pa .btn, #pa button', '내보내기')", "tr", 4), (2, f"{Q}('#subnav .seg')", "bl", 4), (3, f"{Q}('#pa .pa-i.on')", "l", 0)],
        clip=f"[{Q}('#subnav'), {Q}('#pa'), {Q}('#pb')]", pad=16, maxh=560, keep_top=True),
    dict(name="12b_storage", size=(1440, 820), hash="storage", marks=[
        (1, f"{Q}('#view .card.kpi')", "tl", 0), (2, f"T('#view .card h3', '정리').parentElement", "tl", 0)],
        clip=f"[{Q}('#view > .grid')]", pad=16),
    dict(name="13b_rework_confirm", size=(1280, 820), hash="run", state="done", pre=_rework_dialog, marks=[
        (1, f"{Q}('.rwlead')", "tl", 4), (2, f"{Q}('.rwwhy')", "tl", 4), (3, f"[{Q}('#rwskip'), {Q}('#rwyes')]", "bl", 5)],
        clip=f"[{Q}('.rwmodal')]", pad=22),
    dict(name="13_config", size=(1440, 1320), hash="config", marks=[
        (1, f"T('.cfgform h3', '자주 바꾸는 설정')", "out", 0, False), (2, f"T('.cfgform *', '가비지 판정 기준')", "out", 0, False), (3, f"T('.cfgform *', '모니터링 정의')", "out", 0, False),
        (4, f"T('.cfgform *', '선택 컬럼 이름')", "out", 0, False), (5, f"{Q}('#fsave')", "tr", 4)],
        clip=f"[{Q}('.cfgform')]", pad=12, extra_left=26),
]


async def shoot(browser, demo: Path, shot: dict, out: Path, verbose: bool) -> list[str]:
    from PIL import Image

    w, h = shot["size"]
    ctx = await browser.new_context(viewport={"width": w, "height": h}, locale="ko-KR", timezone_id="Asia/Seoul")
    pg = await ctx.new_page()
    notes: list[str] = []
    pg.on("pageerror", lambda e: notes.append(f"page error: {e}"))
    if shot.get("state"):
        await pg.add_init_script(TRAP % STATE[shot["state"]])
    await pg.goto(demo.as_uri() + "#" + shot["hash"])
    await pg.add_style_tag(content=QUIET)
    await pg.wait_for_function("!document.querySelector('#view .eggload')", timeout=30000)
    await pg.wait_for_timeout(900)
    if shot.get("pre"):
        await shot["pre"](pg)
        await pg.add_style_tag(content=QUIET)
    if shot.get("hide"):
        await pg.add_style_tag(content=f"{shot['hide']} {{ display: none !important; }}")
    await pg.evaluate("document.fonts.ready")
    await pg.evaluate(HELP)
    if shot.get("clip") and not shot.get("keep_top"):
        await pg.evaluate("document.querySelector('.top').classList.add('noshot')")
    await pg.evaluate("const t = document.querySelector('#gdocktab'); if (t) t.classList.add('noshot')")
    marks = []
    for n, expr, at, grow, *rest in shot["marks"]:
        r = await pg.evaluate(RECT, expr)
        if not r:
            notes.append(f"mark {n}: nothing found for {expr}")
            continue
        marks.append({**r, "n": n, "at": at, "grow": grow, "ring": not rest or rest[0]})
    await pg.evaluate(DRAW, [marks])
    clip = None
    if shot.get("clip"):
        r = await pg.evaluate(RECT, shot["clip"])
        if r:
            p = shot.get("pad", 12)
            x0 = max(0, r["x"] - p - shot.get("extra_left", 0))
            clip = {"x": x0, "y": max(0, r["y"] - p), "width": min(w, r["x"] + r["w"] + p) - x0, "height": r["h"] + 2 * p}
            if shot.get("maxh"):
                clip["height"] = min(clip["height"], shot["maxh"])
        else:
            notes.append("clip: nothing found")
    png = await pg.screenshot(clip=clip, full_page=bool(clip))
    im = Image.open(io.BytesIO(png)).convert("RGB")
    out.mkdir(parents=True, exist_ok=True)
    dst = out / f"{shot['name']}.webp"
    im.save(dst, "WEBP", quality=84, method=6)
    if verbose:
        print(f"{shot['name']}: {im.size[0]}x{im.size[1]} · {dst.stat().st_size / 1024:.0f} KB" + ("".join(f"\n   ! {x}" for x in notes)))
    await ctx.close()
    return notes


async def run(demo: Path, out: Path, only: list[str] | None) -> int:
    from playwright.async_api import async_playwright

    bad = 0
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        for shot in SHOTS:
            if only and not any(o in shot["name"] for o in only):
                continue
            bad += len(await shoot(browser, demo, shot, out, True))
        await browser.close()
    return bad


def write_sizes() -> None:
    """the manual reserves each picture's place before it loads: keep its size table in step with the files"""
    from PIL import Image

    js = OUT.parent / "manual.js"
    text = js.read_text(encoding="utf-8")
    a, b = text.index("/* sizes:begin */"), text.index("/* sizes:end */")
    rows = ", ".join(f'"{f.stem}": [{Image.open(f).size[0]}, {Image.open(f).size[1]}]' for f in sorted(OUT.glob("*.webp")))
    js.write_text(text[:a] + "/* sizes:begin */\nconst MAN_SIZE = { " + rows + " };\n" + text[b:], encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--demo", default=str(ROOT / "demo" / "index.html"))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--only", nargs="*", help="capture only the shots whose name contains one of these")
    a = ap.parse_args()
    demo = Path(a.demo).resolve()
    if not demo.exists():
        print("demo not found · run tools/build_static_demo.py first", file=sys.stderr)
        return 2
    bad = asyncio.run(run(demo, Path(a.out), a.only))
    if Path(a.out).resolve() == OUT.resolve():
        write_sizes()
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
