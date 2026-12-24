"""Join parts of a multi-part design that its author allows to be one part (#2334).

A design says ``// May join: [2, 3]``. :mod:`.design_options` then asks this
module for the union of those parts' exported files in their declared places,
and compares the result as one more option. The person decides; nothing here
is ever picked on its own.

The program OpenSCAD runs is fixed: it imports numbered files this module wrote
and unions them. No text from the design model, no part name and no number from
the design is in it. The exported part files are only read.

Nothing is repaired or filled. Parts drawn with clearance do not touch, so
their union is separate pieces, and that is refused with the reason.
"""
from __future__ import annotations

import logging
import os
import subprocess
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

# Placed corners are rounded to this many decimals of a millimeter. An STL
# stores 40.1 as 40.0999985, so without it two faces drawn to touch would sit
# a millionth of a millimeter apart and never join.
PLACED_DECIMALS = 4

_PROGRAM_HEADER = (
    "// Print Handy: composed by the engine, not written by the model.\n"
    "// It joins numbered copies of exported parts, already in place.\n")


class JoinRefused(ValueError):
    """Why the parts were not joined, in words for the chat."""


def _names(parts):
    names = [name for name, _path, _transform in parts]
    return ", ".join(names[:-1]) + f" and {names[-1]}"


def _place(parts):
    """([triangles of each part], the joined part's assembly_transform).

    The joined part prints the way up the first part does: every other part is
    brought into the first one's frame, and the whole is moved so that it rests
    on Z=0. The transform takes the result back to its place in the assembly.
    """
    from .assembly_check import _rotation_rows, apply_transform
    from .orca_adapter import read_stl_triangles
    home = parts[0][2]
    rows, origin = _rotation_rows(home["rotate_deg"]), home["translate_mm"]

    def into_first(transform, point):
        away = [a - b for a, b in zip(apply_transform(transform, point), origin, strict=True)]
        return tuple(sum(rows[k][i] * away[k] for k in range(3)) for i in range(3))

    placed = []
    for _name, path, transform in parts:
        seen, triangles = {}, []
        for triangle in read_stl_triangles(path):
            corners = [tuple(float(v) for v in p) for p in triangle]
            for p in corners:
                if p not in seen:
                    seen[p] = into_first(transform, p)
            triangles.append([seen[p] for p in corners])
        placed.append(triangles)
    low = [round(min(p[i] for tris in placed for tri in tris for p in tri), PLACED_DECIMALS)
           for i in range(3)]
    moved = []
    for triangles in placed:
        rounded = [[tuple(round(p[i] - low[i], PLACED_DECIMALS) + 0.0 for i in range(3))
                    for p in tri] for tri in triangles]
        # A triangle thinner than the rounding collapses to a line. Its
        # neighbors share the rounded corners, so the surface stays closed.
        moved.append([tri for tri in rounded if len(set(tri)) == 3])
    return moved, {"translate_mm": list(apply_transform(home, low)),
                   "rotate_deg": list(home["rotate_deg"])}


def _write_text_stl(triangles, path):
    """An ASCII STL: OpenSCAD reads its numbers exactly, where a binary one rounds them."""
    lines = ["solid part"]
    for tri in triangles:
        lines += ["facet normal 0 0 0", "outer loop",
                  *(f"vertex {x:.4f} {y:.4f} {z:.4f}" for x, y, z in tri), "endloop", "endfacet"]
    path.write_text("\n".join([*lines, "endsolid part", ""]), encoding="ascii")


def _check(path, parts):
    """Refuse a union that is not one closed solid."""
    from .geometry_layout import describe_triangles, split_disconnected_shells
    from .mesh_fast import bounds_and_volume
    from .orca_adapter import read_stl_triangles
    triangles = read_stl_triangles(path)
    info = describe_triangles(triangles) if len(triangles) else {}
    if not (info.get("watertight") and info.get("manifold") and info.get("winding_consistent")):
        raise JoinRefused(f"joining {_names(parts)} does not give one closed solid")
    if info["shell_count"] == 1:
        return
    # The surface of a hollow space inside a body is a shell too, turned inward.
    pieces = sum(bounds_and_volume(shell)[2] > 0 for shell in split_disconnected_shells(triangles))
    if pieces > 1:
        raise JoinRefused(f"{_names(parts)} do not touch where they are placed, so joined they "
                          f"would still be {pieces} separate pieces; a gap is not filled")
    raise JoinRefused(f"joining {_names(parts)} would close in a hollow space")


def join(parts, target, *, timeout_s) -> dict:
    """Write the union of ``parts`` to ``target`` and return its assembly_transform.

    ``parts`` is ``[(name, exported STL, assembly_transform)]``. Raises
    :class:`JoinRefused`, and leaves no ``target``, when OpenSCAD fails, needs
    longer than ``timeout_s``, or the result is not one closed solid.
    """
    from . import design
    target = Path(target)
    target.unlink(missing_ok=True)  # one from an earlier comparison of this turn
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        placed, transform = _place(parts)
        for number, triangles in enumerate(placed, 1):
            _write_text_stl(triangles, folder / f"part-{number}.stl")
        program, made = folder / "join.scad", folder / "joined.stl"
        program.write_text(
            _PROGRAM_HEADER + "union() {\n"
            + "".join(f'  import("part-{n}.stl", convexity = 20);\n'
                      for n in range(1, len(placed) + 1)) + "}\n", encoding="utf-8")
        try:
            ok, error = design.render_scad(program, made, timeout_s=timeout_s)
        except (OSError, subprocess.SubprocessError, design.DesignError) as exc:
            logger.warning("OpenSCAD could not be run to join design parts: %r", exc)
            raise JoinRefused("OpenSCAD could not be run to join "
                              + _names(parts)) from None
        if not ok:
            logger.info("joining design parts failed: %s", error)
            raise JoinRefused(f"OpenSCAD ran out of time joining {_names(parts)}"
                              if "(timeout)" in error else
                              f"OpenSCAD could not join {_names(parts)}")
        _check(made, parts)
        # Written beside the target first, so a half-copied file is never compared.
        partial = target.with_name(target.name + ".part")
        partial.write_bytes(made.read_bytes())
        os.replace(partial, target)
    return transform


__all__ = ["JoinRefused", "join"]
