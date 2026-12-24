"""Measure how much bed one supported part of a design really takes (#2332).

``design_options`` plans plates before anything is sliced and counts slicer
supports as a fixed allowance. Where that guess decides the plates, the part is
sliced here on its own and the outline of everything that prints with it
(the part, its supports and its brim) replaces the guess.

The outline is a convex hull in the part file's own X and Y, so the packer can
use it in place of the part's hull. It is for planning only: the G-code is read
and thrown away, no printer is contacted and nothing can be started from it.
"""
from __future__ import annotations

import json
import logging
import math
import re
from pathlib import Path

logger = logging.getLogger(__name__)

_TYPE = re.compile(r"^;\s*(?:TYPE|FEATURE)\s*:\s*(.*?)\s*$", re.I)
_WIDTH = re.compile(r"^;\s*(?:WIDTH|LINE_WIDTH)\s*:\s*(\d+(?:\.\d+)?)", re.I)
_MOVE = re.compile(r"^G0?([0-3])(?![\d.])([^;]*)", re.I)
_WORD = re.compile(r"([XYE])\s*(-?\d+(?:\.\d+)?|-?\.\d+)", re.I)
# Printed, but not beside the part on every plate: the skirt is counted on its
# own, and the start code's purge line and a prime tower belong to the plate.
_NOT_THE_PART = ("", "custom", "skirt", "prime tower", "wipe tower")
# The printed walls must match the part file's outline this closely, or the
# slice cannot be lined up with it (a turned part, or one missing a thin edge).
MATCH_MM = 1.0


class OutlineError(RuntimeError):
    """The sliced file does not give an outline that can be trusted."""


def _reach(points, angle):
    x, y = math.cos(angle), math.sin(angle)
    return max(px * x + py * y for px, py in points)


def _middle(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0


def printed_outline(gcode, hull):
    """The hull of all that prints for one part, in the coordinates of ``hull``.

    ``gcode`` is that part sliced alone and ``hull`` its own X and Y hull. The
    slicer puts the part where it likes on the bed, so the walls it printed are
    lined up with ``hull``. Raises :class:`OutlineError` when they do not match.
    """
    from .orca_adapter import _hull
    walls, printed, width, kind = set(), set(), 0.0, ""
    x = y = 0.0
    filament, relative, relative_e = 0.0, False, False
    for raw in gcode.splitlines():
        line = raw.strip()
        if line.startswith(";"):
            named = _TYPE.match(line)
            if named:
                kind = named.group(1).casefold()
            elif kind not in _NOT_THE_PART and (wide := _WIDTH.match(line)):
                width = max(width, float(wide.group(1)))
            continue
        code = line.split(";", 1)[0].split(None, 1)[0].upper() if line else ""
        if code in ("G90", "G91"):
            relative = code == "G91"
            continue
        if code in ("M82", "M83"):
            relative_e = code == "M83"
            continue
        if code == "G92":
            filament = next((float(v) for k, v in _WORD.findall(line) if k.upper() == "E"), filament)
            continue
        move = _MOVE.match(line)
        if not move:
            continue
        words = {k.upper(): float(v) for k, v in _WORD.findall(move.group(2))}
        before = (x, y)
        if "X" in words:
            x = x + words["X"] if relative else words["X"]
        if "Y" in words:
            y = y + words["Y"] if relative else words["Y"]
        pushed = 0.0
        if "E" in words:
            pushed = words["E"] if relative_e else words["E"] - filament
            filament = filament + pushed
        if pushed <= 0 or (x, y) == before or kind in _NOT_THE_PART:
            continue
        if move.group(1) in "23":
            raise OutlineError("the sliced file prints arcs, which are not measured here")
        ends = [(round(px, 2), round(py, 2)) for px, py in (before, (x, y))]
        printed.update(ends)
        if "wall" in kind:
            walls.update(ends)
    if not walls or not width:
        raise OutlineError("the sliced file does not show the part's walls and line widths")
    ours, theirs = _middle(hull), _middle(walls)
    shift = ours[0] - theirs[0], ours[1] - theirs[1]
    half = width / 2.0
    walls = [(px + shift[0], py + shift[1]) for px, py in walls]
    for step in range(16):
        angle = step * math.pi / 8.0
        if abs(_reach(hull, angle) - _reach(walls, angle) - half) > MATCH_MM:
            raise OutlineError("the sliced part does not match the outline of its file")
    # The nozzle's path runs along the middle of each line. An octagon around
    # half a line's width covers the round line end.
    reach = half / math.cos(math.pi / 8.0)
    ring = [(reach * math.cos((i + 0.5) * math.pi / 4.0), reach * math.sin((i + 0.5) * math.pi / 4.0))
            for i in range(8)]
    grown = [(px + shift[0] + dx, py + shift[1] + dy) for px, py in _hull(list(printed))
             for dx, dy in ring]
    return [[round(px, 3), round(py, 3)] for px, py in _hull([*grown, *map(tuple, hull)])]


def _default_state(state, printer):
    """The hardware record with the printer profile's own filament in place of any loaded one."""
    profile = json.loads((printer.templates_dir() / "filament.json").read_text(encoding="utf-8"))
    kind = profile.get("filament_type")
    material = kind[0] if isinstance(kind, list) and kind else kind
    if not isinstance(material, str) or not material.strip():
        raise OutlineError("the printer's slicer profile names no filament")
    return {**state, "spool": {"material": material.strip()}, "filament_slots": {}}


def _first_toolhead(path, state, printer):
    """The pick of toolhead 1: a toolhead printer slices with nothing it was not told to use."""
    from ..jobs.filament import configured_slots
    from .source_colors import inventory
    return {"source_sha256": inventory(path)["source_sha256"], "schema": "part_slots_v1",
            "mode": "single_color", "selection": {"slot": 1, **configured_slots(state, printer)["1"]}}


def measure_part(path, folder, printer_id=None, brim_mm=None) -> dict:
    """Slice one part file alone with supports and return the outline that prints.

    Runs in the heavy worker. ``filament`` says what it was sliced with: the
    loaded filament, or the printer profile's own when the hardware record does
    not say clearly what is loaded (``source`` is then ``default``).
    """
    from ..jobs.store import _job_adapter, _job_printer_id
    from . import orca_adapter, printer_state
    from .geometry_layout import _xy_hull
    from .slice_refusal import SliceRefusal
    path, folder = Path(path), Path(folder)
    job = {"printer_id": printer_id} if printer_id else {}
    printer, state = _job_adapter(job), printer_state.load(_job_printer_id(job))
    tools = bool(getattr(printer, "tool_based", False))

    def run(record, name, **filament):
        out, _provenance, _configs = orca_adapter.slice_model(
            path, folder / name, record, None if brim_mm is None else f"{float(brim_mm):g}",
            supports=True, adapter=printer, **filament)
        return out

    material = (state.get("spool") or {}).get("material")
    slot = None if material else orca_adapter.implied_toolhead(state, printer)
    out, source = None, "loaded"
    if material or slot:
        try:
            # A toolhead printer works out the toolhead from the same record itself.
            out = run(state, "loaded", **({} if tools or not slot else {"filament_slot": slot}))
            material = material or state["filament_slots"][str(slot)]["material"]
        except SliceRefusal as exc:
            logger.info("the loaded filament is not clear enough to measure with: %s", exc)
    if out is None:
        source, state = "default", _default_state(state, printer)
        material = state["spool"]["material"]
        out = run(state, "default", **({"color_decisions": _first_toolhead(path, state, printer)}
                                       if tools else {}))
    hull = _xy_hull(orca_adapter.read_stl_triangles(path))
    return {"hull": printed_outline(Path(out).read_text(errors="replace"), hull),
            "filament": {"material": str(material), "source": source}}


__all__ = ["OutlineError", "measure_part", "printed_outline"]
