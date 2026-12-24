"""Room for slicer supports in the plate plan of a multi-part design (#2332).

The plan tests drive the production entry point like tests/test_design_options_2230.py: one design
message, one rendered turn, Slice it. ``measure_part``, the step that runs the slicer, is replaced
there. Its own tests below run it with a stand-in for the slicer program, and
tests/slicer/test_design_plate_room_real.py runs it with the real OrcaSlicer.
"""
import asyncio
import json
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace as S
from unittest import mock

import pytest

from print_handy.core import (design_options, design_plate_room, heavy_worker, orca_adapter,
                              owned_worker, printer_state)
from print_handy.core.geometry_layout import write_binary_stl
from print_handy.intake import worker as intake_worker

from tests import test_design_assembly_review_2230 as review_tests
from tests.handler_namespace import plugin
from tests.pipeline import test_u1_per_tool_path_2230 as u1_tests
from tests.test_design_assembly_review_2230 import _box, handed_names, multi, slice_it
from tests.test_design_options_2230 import OPTIONS, declare, plan_post, plates_of, saved_plan

design_env = review_tests.design_env
u1 = u1_tests.u1

# Two 100 x 90 mm parts: on one 220 mm plate with little support room, on two with more.
TIGHT = declare(multi([("front half", (100, 90, 10)), ("back half", (100, 90, 10))]),
                "// Print 1: supports=slicer")
# Option 2 joins the two blocks. How many plates each option needs depends on the support room.
BLOCKS = multi([("base plate", (200, 95, 10)), ("inner block", (100, 95, 10)),
                ("outer block", (100, 95, 10)), ("joined block", (200, 95, 10))],
               assembly=[(1, "translate=[0, 0, 0]"), (2, "translate=[0, 95, 0]"),
                         (3, "translate=[100, 95, 0]"), (4, "translate=[0, 95, 0]")])
TWO_WAYS = declare(BLOCKS, *OPTIONS, *(f"// Print {n}: supports=slicer" for n in (2, 3, 4)))
SAFE = ["base-plate.stl", "inner-block.stl", "outer-block.stl"]
JOINED = ["base-plate.stl", "joined-block.stl"]


def outline(path, room):
    points = [p for tri in orca_adapter.read_stl_triangles(path) for p in tri]
    (x0, x1), (y0, y1) = ((min(p[i] for p in points) - room, max(p[i] for p in points) + room)
                          for i in (0, 1))
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


@pytest.fixture
def measured():
    """``measure_part`` replaced: ``room`` mm prints around a part, or ``act`` runs instead."""
    rig = S(calls=[], room=1.0, act=None, filament={"material": "PLA", "source": "loaded"})

    def fake(path, folder, printer_id=None, brim_mm=None):
        rig.calls.append((Path(path).name, brim_mm))
        if rig.act:
            rig.act()
        return {"hull": outline(path, rig.room), "filament": dict(rig.filament)}
    with mock.patch.object(design_plate_room, "measure_part", fake):
        yield rig


def room_of(run):
    return saved_plan(run)["footprints"]["supports"]


# ------------------------------------------------ when a part is sliced, and what for

def test_nothing_is_sliced_when_the_plates_are_the_same_with_any_room(design_env, measured):
    run = slice_it(declare(multi([("front half", (60, 60, 10)), ("back half", (60, 60, 10))]),
                           "// Print 1: supports=slicer"))
    assert measured.calls == []
    assert len(run.handed.media_urls) == 2
    assert ("Supports are counted as a fixed 5 mm around front half, assumed, not measured; any "
            "room from 0 to 15 mm that was tried gives the same plates.") in plan_post(run)
    assert (room_of(run)["room"], room_of(run)["matters"]) == ("assumed", False)
    assert "nothing is sliced yet" in plan_post(run)


def test_nothing_is_sliced_for_a_design_without_slicer_supports(design_env, measured):
    plates_of()
    assert measured.calls == []


def test_only_parts_with_slicer_supports_are_sliced_and_equal_files_once(design_env, measured):
    slice_it(TWO_WAYS)
    # The base plate declares no supports. Both blocks are the same file.
    assert measured.calls == [("inner-block.stl", None), ("joined-block.stl", None)]


def test_an_option_that_is_out_for_another_reason_is_not_sliced(design_env, measured):
    # The joined block is 10 mm too low, so Option 2 is refused whatever its plates are.
    run = slice_it(TWO_WAYS.replace("h4 = 10;", "h4 = 30;"))
    assert handed_names(run) == SAFE
    assert "joined-block.stl" not in [name for name, _brim in measured.calls]


@pytest.mark.parametrize("room,plates", [(1.0, 1), (15.0, 2)])
def test_the_plates_follow_the_outline_that_prints(design_env, measured, room, plates):
    measured.room = room
    run = slice_it(declare(TIGHT, "// Print 2: brim=2"))
    plan = saved_plan(run)
    assert len(plan["options"][0]["plates"]) == plates
    assert plan["provisional"] is True and plan["footprints"]["sliced"] is True
    assert room_of(run)["parts"] == [1]
    xs = [p[0] for p in room_of(run)["outlines_mm"]["1"]]
    assert max(xs) - min(xs) == pytest.approx(100 + 2 * room)


def test_the_declared_brim_is_sliced_and_not_added_again(design_env, measured):
    measured.room = 5.0  # what prints around the part, its 3 mm brim included
    run = slice_it(TIGHT.replace("supports=slicer", "supports=slicer; brim=3"))
    assert measured.calls == [("front-half.stl", 3.0)]
    # With the brim added once more the parts would need two plates.
    assert len(saved_plan(run)["options"][0]["plates"]) == 1


def test_a_place_on_the_plate_still_means_the_parts_own_corner(design_env, measured):
    measured.room = 4.0
    run = slice_it(TIGHT)
    (plate,) = saved_plan(run)["options"][0]["plates"]
    rows = {row["index"]: row for row in plate["parts"]}
    size = {i: (100, 90) if rows[i]["yaw_deg"] % 180 == 0 else (90, 100) for i in rows}
    (ax, ay), (bx, by) = rows[1]["corner_mm"], rows[2]["corner_mm"]
    # Part 1 prints 4 mm past its corner on every side, so part 2 stays at least that far off.
    apart = max(bx - (ax + size[1][0]), ax - (bx + size[2][0]),
                by - (ay + size[1][1]), ay - (by + size[2][1]))
    bed, _why = design_options._bed(design_env)
    assert apart >= bed["spacing"] + 4.0
    # What prints starts at the bed's margin, so the part itself starts 4 mm further in.
    assert min(ax, ay) >= bed["edge"] + 4.0


@pytest.mark.parametrize("room,handed", [(1.0, JOINED), (12.0, SAFE)])
def test_the_measured_room_decides_the_option(design_env, measured, room, handed):
    measured.room = room
    run = slice_it(TWO_WAYS)
    assert handed_names(run) == handed
    refused = "joined block fits the bed only without its margin, brim, skirt or tower"
    assert (refused in plan_post(run)) is (handed == SAFE)


def test_the_same_files_and_settings_give_the_same_plan(design_env, measured):
    first = slice_it(TWO_WAYS)
    plan = saved_plan(first)
    shutil.rmtree(first.folder)
    assert saved_plan(slice_it(TWO_WAYS)) == plan
    assert plan["footprints"]["supports"]["room"] == "measured"


def test_the_scratch_slices_are_removed(design_env, measured):
    run = slice_it(TWO_WAYS)
    assert not list(run.folder.rglob("plate-room-*"))


# ------------------------------------------------ a slice that fails, or takes too long

def fails():
    raise RuntimeError("Orca exited with 1")


def test_a_failed_slice_keeps_option_1_and_the_allowance(design_env, measured):
    measured.act = fails
    run = slice_it(TWO_WAYS)
    assert handed_names(run) == SAFE
    post = plan_post(run)
    assert "Option 1 is kept, as designed." in post and "Provisional" in post
    assert ("Supports are counted as a fixed 5 mm around inner block, outer block, assumed, not "
            "measured: a test slice did not work.") in post
    assert "the room its supports need decides the plates and was not measured" in post
    assert "Orca exited" not in run.text
    plan = saved_plan(run)
    assert plan["provisional"] is True and plan["footprints"]["sliced"] is False
    assert (room_of(run)["room"], room_of(run)["outlines_mm"]) == ("assumed", {})


def test_a_slice_that_takes_too_long_keeps_option_1_and_the_allowance(design_env, measured):
    measured.act = lambda: time.sleep(4)
    with mock.patch.object(design_options, "TIME_LIMIT_S", 2.0):
        run = slice_it(TWO_WAYS)
    assert measured.calls and handed_names(run) == SAFE
    post = plan_post(run)
    assert "assumed, not measured: the time limit ran out." in post and "Provisional" in post
    assert saved_plan(run)["provisional"] is True


def test_a_person_can_still_choose_when_nothing_was_measured(design_env, measured):
    measured.act = fails
    run = slice_it(declare(TWO_WAYS, "// Use option: 2"))
    assert handed_names(run) == JOINED
    assert "assumed, not measured: a test slice did not work" in plan_post(run)


def test_behind_another_slice_it_gives_up_at_the_same_limit_and_starts_nothing(design_env):
    """The real slicer lane, held by another printer's slice for the whole comparison."""
    real, seen = plugin.design_dispatch, {}

    async def watch(state):
        while True:
            for key in ("spec_waiting", "normal_waiting", "queued"):
                seen[key] = max(seen.get(key, 0), state[key])
            await asyncio.sleep(0.02)

    async def while_another_slices(event, gateway):
        async with owned_worker.SLICER.slot():
            watcher = asyncio.create_task(
                watch(owned_worker.SLICER._state[asyncio.get_running_loop()]))
            began = time.monotonic()
            out = await real(event, gateway)
            seen["took"] = time.monotonic() - began
            watcher.cancel()
        # The next slice gets the lane at once: no measurement is left waiting for it or in it.
        async with owned_worker.SLICER.slot():
            seen["left"] = owned_worker.SLICER._state[asyncio.get_running_loop()]["spec_waiting"]
        return out
    with mock.patch.object(plugin, "design_dispatch", while_another_slices), \
            mock.patch.object(design_options, "TIME_LIMIT_S", 2.0), \
            mock.patch.object(owned_worker, "_spawn", side_effect=AssertionError("started")) as spawn:
        run = slice_it(TWO_WAYS)
    assert handed_names(run) == SAFE
    assert "assumed, not measured: the time limit ran out." in plan_post(run)
    spawn.assert_not_called()
    assert seen["took"] < 20 and seen["left"] == 0
    # It waited behind every real slice, and never took one of their waiting places.
    assert (seen["spec_waiting"], seen["normal_waiting"], seen["queued"]) == (1, 0, 0)


def test_a_slicer_still_running_at_the_limit_is_stopped(design_env, monkeypatch):
    """A real child process in the real lane, stopped when the comparison's time is over."""
    real, seen = plugin.design_dispatch, {}
    monkeypatch.setattr(intake_worker, "_worker_argv", lambda warm=False: [
        sys.executable, "-c", "import time; time.sleep(120)"])

    async def then_slice(event, gateway):
        out = await real(event, gateway)
        async with owned_worker.SLICER.slot():
            seen["live"] = [p for p in owned_worker._LIVE.values() if p.returncode is None]
        return out
    began = time.monotonic()
    with mock.patch.object(plugin, "design_dispatch", then_slice), \
            mock.patch.object(design_options, "TIME_LIMIT_S", 2.0):
        run = slice_it(TWO_WAYS)
    assert handed_names(run) == SAFE and "the time limit ran out" in plan_post(run)
    assert seen["live"] == [] and time.monotonic() - began < 60
    assert not list(run.folder.rglob("plate-room-*"))


# ------------------------------------------------ what the reply says

@pytest.mark.parametrize("filament,words", [
    ({"material": "PETG", "source": "loaded"}, "with the loaded PETG, and planned"),
    ({"material": "PLA", "source": "default"},
     "with the printer profile's own PLA, because it is not clear which filament is loaded"),
])
def test_the_reply_says_the_supports_are_measured_and_with_what(design_env, measured, filament,
                                                                words):
    measured.filament = filament
    run = slice_it(TIGHT)
    post = plan_post(run)
    assert "Supports are measured for front half: sliced one part at a time " + words in post
    assert "assumed" not in post
    assert "Provisional: parts were sliced only to measure their supports" in post


@pytest.mark.parametrize("works", [True, False])
def test_the_reply_says_the_prime_tower_is_assumed(design_env, measured, works):
    measured.act = None if works else fails
    run = slice_it(declare(multi([("front half", (100, 70, 10)), ("back half", (100, 70, 10))]),
                           "// Print 1: color=red, blue; supports=slicer",
                           "// Print 2: color=red, blue"))
    post = plan_post(run)
    assert "The prime tower is counted at its configured" in post
    assert "mm, assumed, not measured: a part sliced on its own prints none." in post
    assert saved_plan(run)["footprints"]["prime_tower"]["room"] == "assumed"


# ------------------------------------------------ reading the outline from the sliced file

SQUARE = [(0.0, 0.0), (40.0, 0.0), (40.0, 40.0), (0.0, 40.0)]


def loop(x0, y0, x1, y1, kind, *, width=0.4, relative=True, dialect=";TYPE:", start=0.0):
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    lines = [dialect + kind, (";WIDTH:" if dialect == ";TYPE:" else "; LINE_WIDTH: ") + str(width),
             f"G1 X{x0} Y{y0} F3000"]
    for n, (x, y) in enumerate(corners[1:], 1):
        lines.append(f"G1 X{x} Y{y} E{1.0 if relative else start + n}")
    return lines


def sizes(hull):
    return [round(v, 1) for v in (min(p[0] for p in hull), min(p[1] for p in hull),
                                  max(p[0] for p in hull), max(p[1] for p in hull))]


WALL = loop(100.2, 100.2, 139.8, 139.8, "Outer wall")


@pytest.mark.parametrize("extra,expected", [
    ([], [0, 0, 40, 40]),
    (loop(130, 110, 150, 120, "Support"), [0, 0, 50.2, 40]),
    (loop(95.2, 95.2, 144.8, 144.8, "Brim"), [-5, -5, 45, 45]),
    (loop(80, 80, 160, 160, "Skirt"), [0, 0, 40, 40]),
    (loop(10, 10, 30, 30, "Prime tower"), [0, 0, 40, 40]),
    (loop(0, 0, 200, 1, "Custom"), [0, 0, 40, 40]),
    (["G1 X10 Y10 F9000", "G1 X200 Y200 E-0.5"], [0, 0, 40, 40]),
])
def test_the_outline_holds_supports_and_brim_and_nothing_of_the_plate(extra, expected):
    text = "\n".join(["G90", "M83", *WALL, *extra])
    assert sizes(design_plate_room.printed_outline(text, SQUARE)) == pytest.approx(expected, abs=0.1)


def test_the_outline_reads_the_other_comment_style_and_absolute_extrusion():
    text = "\n".join(["G90", "M82", "G92 E0",
                      *loop(100.2, 100.2, 139.8, 139.8, "Outer wall", relative=False,
                            dialect="; FEATURE: "),
                      *loop(130, 110, 150, 120, "Support", relative=False, dialect="; FEATURE: ",
                            start=4.0)])
    assert sizes(design_plate_room.printed_outline(text, SQUARE)) == pytest.approx(
        [0, 0, 50.2, 40], abs=0.1)


@pytest.mark.parametrize("lines,why", [
    ([], "walls and line widths"),
    ([line for line in WALL if "WIDTH" not in line], "walls and line widths"),
    (loop(100.2, 100.2, 149.8, 139.8, "Outer wall"), "does not match the outline"),
    ([*WALL, ";TYPE:Support", "G2 X150 Y150 I5 J5 E1"], "arcs"),
])
def test_a_file_that_cannot_be_lined_up_is_refused(lines, why):
    with pytest.raises(design_plate_room.OutlineError, match=why):
        design_plate_room.printed_outline("\n".join(["G90", "M83", *lines]), SQUARE)


# ------------------------------------------------ which filament the part is sliced with

def square_part(tmp_path):
    # The stand-in slicer prints a 40 mm wall loop, 0.42 mm wide, for any part.
    path = tmp_path / "part.stl"
    write_binary_stl(_box(40.42, 40.42, 8), path)
    return path


@pytest.mark.parametrize("state,filament,tool", [
    (u1_tests.u1_state(("PLA", "PLA", "PETG", "PLA"), active=3),
     {"material": "PETG", "source": "loaded"}, 2),
    (u1_tests.u1_state((None, "PETG", None, None)), {"material": "PETG", "source": "loaded"}, 1),
    (u1_tests.u1_state(("PETG", "PETG", "PETG", "PETG")),
     {"material": "PLA", "source": "default"}, 0),
    (u1_tests.u1_state((None, None, None, None)), {"material": "PLA", "source": "default"}, 0),
])
def test_the_loaded_filament_is_used_or_the_printers_own_when_unclear(u1, monkeypatch, tmp_path,
                                                                     state, filament, tool):
    monkeypatch.setattr(printer_state, "load", lambda *a, **k: json.loads(json.dumps(state)))
    out = design_plate_room.measure_part(square_part(tmp_path), tmp_path / "work", brim_mm=3)
    assert out["filament"] == filament
    assert sizes(out["hull"]) == pytest.approx([0, 0, 40.4, 40.4], abs=0.1)
    (call,) = u1.calls  # an unclear record is refused before the slicer starts
    assert call.tools == [tool]
    assert call.filaments[min(tool, len(call.filaments) - 1)]["filament_type"] == [
        filament["material"]]


def test_the_part_is_sliced_alone_with_supports_and_its_brim(u1, monkeypatch, tmp_path):
    state = u1_tests.u1_state(active=1)
    monkeypatch.setattr(printer_state, "load", lambda *a, **k: json.loads(json.dumps(state)))
    with mock.patch.object(orca_adapter, "slice_model", wraps=orca_adapter.slice_model) as run:
        design_plate_room.measure_part(square_part(tmp_path), tmp_path / "work", brim_mm=3.0)
    (args, kwargs), = run.call_args_list
    assert (args[0].name, args[3], kwargs["supports"]) == ("part.stl", "3", True)


def test_a_slice_that_fails_is_not_tried_again_with_another_filament(u1, monkeypatch, tmp_path):
    state = u1_tests.u1_state(active=1)
    monkeypatch.setattr(printer_state, "load", lambda *a, **k: json.loads(json.dumps(state)))
    with mock.patch.object(orca_adapter, "slice_model", side_effect=RuntimeError("no")) as run, \
            pytest.raises(RuntimeError, match="no"):
        design_plate_room.measure_part(square_part(tmp_path), tmp_path / "work")
    assert run.call_count == 1


def test_the_step_runs_in_the_heavy_worker_on_the_slicer_lane():
    entry = ("design_plate_room", "measure_part")
    assert entry in heavy_worker.ALLOWED
    assert entry in intake_worker._OFFLOAD and entry in intake_worker._SLICER_STEPS
