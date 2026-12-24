"""#2332 with the real OrcaSlicer: the plate plan uses the outline that prints, supports and brim included.

The offline half is in tests/test_design_plate_room_2332.py. Skipped unless PRINT_HANDY_REAL_SLICER=1
(CI's Slicer test jobs).
"""
import json
import os
import re
import tempfile
from pathlib import Path

import pytest

from print_handy import settings
from print_handy.core import design_options, design_plate_room, printer_state, spoolman_client
from print_handy.core.geometry_layout import write_binary_stl

REAL = os.environ.get("PRINT_HANDY_REAL_SLICER") == "1"
WORK = settings.ROOT / ".slicer-work"
STATE = Path(__file__).resolve().parents[1] / "pipeline" / "fixtures" / "printer_hardware.json"
pytestmark = pytest.mark.skipif(not REAL, reason="set PRINT_HANDY_REAL_SLICER=1 to slice with the real Orca CLI")

BRIM_MM = 6.0


def write_shelf(path, length, depth, foot, height=15.0, top=4.0):
    """One solid: a foot ``foot`` mm long under a shelf ``length`` mm long that hangs over on one side."""
    profile = [(0, 0), (foot, 0), (foot, height), (length, height), (length, height + top), (0, height + top)]
    faces = [(0, 1, 2), (0, 2, 5), (2, 3, 4), (2, 4, 5)]
    triangles = []
    for a, b, c in faces:
        triangles.append([(profile[i][0], 0.0, profile[i][1]) for i in (a, b, c)])
        triangles.append([(profile[i][0], depth, profile[i][1]) for i in (c, b, a)])
    for i, (x0, z0) in enumerate(profile):
        x1, z1 = profile[(i + 1) % len(profile)]
        triangles += [[(x0, 0.0, z0), (x0, depth, z0), (x1, depth, z1)],
                      [(x0, 0.0, z0), (x1, depth, z1), (x1, 0.0, z1)]]
    write_binary_stl(triangles, path)
    return path


def printed(gcode):
    """{feature: (x0, y0, x1, y1)} of the nozzle's path, read apart from the code under test."""
    kind, x, y, out = "", 0.0, 0.0, {}
    for line in gcode.splitlines():
        if line.startswith(";TYPE:"):
            kind = line[6:].strip()
        if not line.startswith("G1 "):
            continue
        words = dict(re.findall(r"([XYE])(-?[\d.]+)", line.split(";")[0]))
        ends = [(x, y)]
        x, y = float(words.get("X", x)), float(words.get("Y", y))
        if float(words.get("E", 0)) > 0 and ("X" in words or "Y" in words):
            for px, py in [*ends, (x, y)]:
                box = out.get(kind, (px, py, px, py))
                out[kind] = (min(box[0], px), min(box[1], py), max(box[2], px), max(box[3], py))
    return out


@pytest.fixture
def loaded(monkeypatch):
    monkeypatch.setattr(spoolman_client, "get_spool", lambda *a, **k: None)
    monkeypatch.setattr(printer_state, "load", lambda *a, **k: json.loads(STATE.read_text()))
    WORK.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        yield Path(tmp)


def test_real_orca_supports_and_brim_are_in_the_measured_outline(loaded):
    part = write_shelf(loaded / "shelf.stl", length=60.0, depth=30.0, foot=20.0)
    out = design_plate_room.measure_part(part, loaded / "work", brim_mm=BRIM_MM)
    assert out["filament"] == {"material": json.loads(STATE.read_text())["spool"]["material"], "source": "loaded"}
    (gcode,) = (loaded / "work").rglob("*.gcode")
    features = printed(gcode.read_text(errors="replace"))
    assert any(kind.startswith("Support") for kind in features) and "Brim" in features
    kept = [box for kind, box in features.items() if kind not in ("", "Custom", "Skirt", "Prime tower")]
    low = [min(box[i] for box in kept) for i in (0, 1)]
    high = [max(box[i] for box in kept) for i in (2, 3)]
    xs, ys = ([p[i] for p in out["hull"]] for i in (0, 1))
    for spread, a, b in ((xs, low[0], high[0]), (ys, low[1], high[1])):
        # The outline adds half a line on each side of the nozzle's path, and nothing more.
        assert b - a < max(spread) - min(spread) < b - a + 1.5
    # In the part's own coordinates: the brim stands out past the foot's outer side.
    assert -BRIM_MM - 1.5 < min(xs) < -BRIM_MM + 1.5


def test_real_orca_decides_the_plates_of_a_design(loaded, monkeypatch):
    from print_handy.core import split_fit
    monkeypatch.setattr(split_fit, "_declared_exclusions", lambda *a, **k: [])
    names, paths = ("left shelf", "right shelf"), []
    for name in names:
        paths.append(write_shelf(loaded / f"{name.replace(' ', '-')}.stl", length=100.0, depth=90.0, foot=60.0))
    record = {"parts": [{"file": p.name, "part": n, "index": i, "role": "structural"}
                        for i, (p, n) in enumerate(zip(paths, names, strict=True), 1)],
              "design_options": {
                  "options": [{"number": 1, "parts": [1, 2], "joints": None, "hardware": None}], "use": None,
                  "print": {1: {"supports": "slicer"}}, "keep_clear": [], "requires": []}}
    seen = {}

    def measure(parts, seconds):
        assert [p["index"] for p in parts] == [1] and seconds > 0
        seen.update(design_plate_room.measure_part(parts[0]["path"], loaded / "work"))
        return {1: seen["hull"]}, seen["filament"]
    cfg = {"printer": {"bed_mm": [220, 220], "max_print_height_mm": 220}}
    # The limit is for a person waiting; a busy CI runner may need longer for one slice.
    monkeypatch.setattr(design_options, "TIME_LIMIT_S", 600.0)
    plan = design_options.minimize(paths, record, cfg=cfg, review=lambda *a: None, measure=measure)
    supports = plan["plan"]["footprints"]["supports"]
    assert supports["room"] == "measured" and supports["outlines_mm"]["1"] == [tuple(p) for p in seen["hull"]]
    assert plan["plan"]["provisional"] is True
    assert any(line.startswith("Supports are measured for left shelf") for line in plan["lines"])
