"""The in-app manual: every picture it names is there, in the size it reserves, and every step points at a real sheet."""
import re
import struct
import threading
import urllib.request
from pathlib import Path

from egg_eval_tool.ui.server import make_server

from conftest import write_config

ROOT = Path(__file__).parent.parent
STATIC = ROOT / "src" / "egg_eval_tool" / "ui" / "static"


def _webp_size(path: Path) -> tuple[int, int]:
    b = path.read_bytes()[:40]
    assert b[:4] == b"RIFF" and b[8:12] == b"WEBP", path.name
    kind = b[12:16]
    if kind == b"VP8 ":                                     # lossy: 14-bit width and height after the start code
        assert b[23:26] == b"\x9d\x01\x2a", path.name
        w, h = struct.unpack("<HH", b[26:30])
        return w & 0x3FFF, h & 0x3FFF
    if kind == b"VP8L":
        n = struct.unpack("<I", b[21:25])[0]
        return (n & 0x3FFF) + 1, ((n >> 14) & 0x3FFF) + 1
    assert kind == b"VP8X", path.name
    return int.from_bytes(b[24:27], "little") + 1, int.from_bytes(b[27:30], "little") + 1


def test_every_picture_is_there_and_none_is_left_over():
    js = (STATIC / "manual.js").read_text(encoding="utf-8")
    named = re.findall(r'shot: "([^"]+)"', js)
    files = {f.stem for f in (STATIC / "manual").glob("*.webp")}
    assert named and len(named) == len(set(named))
    assert set(named) == files, (set(named) - files, files - set(named))


def test_reserved_sizes_match_the_files():
    js = (STATIC / "manual.js").read_text(encoding="utf-8")
    table = js[js.index("/* sizes:begin */"):js.index("/* sizes:end */")]
    sizes = {n: (int(w), int(h)) for n, w, h in re.findall(r'"([^"]+)": \[(\d+), (\d+)\]', table)}
    for f in (STATIC / "manual").glob("*.webp"):
        assert sizes.get(f.stem) == _webp_size(f), f"{f.name}: run tools/build_manual_shots.py"


def test_steps_point_at_sheets_that_exist_and_the_sheet_is_wired():
    js = (STATIC / "manual.js").read_text(encoding="utf-8")
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    titles = app[app.index("const TITLES = {"):app.index("};", app.index("const TITLES = {"))]
    known = set(re.findall(r"(\w+): \"", titles))
    sheets = set(re.findall(r'sheet: "(\w+)"', js))
    assert sheets and sheets <= known and "manual" in known
    assert "manual: (p) => viewManual(p)" in app
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'href="#manual"' in html and "/static/manual.js" in html
    # the list under a picture has one entry for each number drawn on it
    tool = (ROOT / "tools" / "build_manual_shots.py").read_text(encoding="utf-8")
    for name, items in re.findall(r'shot: "([^"]+)", alt: "[^"]*", items: \[(.*?)\] \}', js, re.S):
        block = tool[tool.index(f'name="{name}"'):]
        block = block[:block.index("clip=")]
        marks = len(re.findall(r"\(\d+, f?\"", block))
        assert marks == len(re.findall(r'^\s*"', items, re.M)), name


def test_the_server_hands_out_the_pictures(job_dir):
    d, _ = job_dir
    srv, _app = make_server(str(write_config(d)), port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        first = sorted((STATIC / "manual").glob("*.webp"))[0]
        with urllib.request.urlopen(f"{url}/static/manual/{first.name}", timeout=10) as r:
            assert r.headers["Content-Type"] == "image/webp" and r.read() == first.read_bytes()
        with urllib.request.urlopen(f"{url}/static/manual.js", timeout=10) as r:
            assert b"function viewManual" in r.read()
    finally:
        srv.shutdown()
