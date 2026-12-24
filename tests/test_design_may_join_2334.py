"""Joining parts a design allows to be one: the ``// May join:`` line (#2334).

The selection tests drive the production entry point, one design message
through ``design_dispatch``, a rendered turn and Slice it, with the scripted
design model and box-writing renderer of
tests/test_design_assembly_review_2230.py. The union is a stand-in for
OpenSCAD there; the tests marked ``needs_openscad`` run the real one. The run
into the real prepared intake is in
tests/pipeline/test_design_may_join_pipeline_2334.py.
"""
import asyncio
import functools
import hashlib
import shutil
from pathlib import Path
from types import SimpleNamespace as S
from unittest import mock

import pytest

from print_handy.core import design, design_join, design_options
from print_handy.core.geometry_layout import describe_triangles, write_binary_stl
from print_handy.core.orca_adapter import read_stl_triangles

from tests import test_design_assembly_review_2230 as review_tests
from tests.test_design_assembly_review_2230 import _box, handed_names, multi, runner, slice_it
from tests.test_design_options_2230 import TWO_WAYS, declare, plan_post, saved_plan

design_env = review_tests.design_env
needs_openscad = pytest.mark.skipif(not shutil.which("openscad"), reason="openscad not installed")

# A 100 x 40 x 10 mm strip as base + two blocks that touch.
STRIP = multi([("base plate", (60, 40, 10)), ("inner block", (20, 40, 10)),
               ("outer block", (20, 40, 10))],
              assembly=[(1, "translate=[0, 0, 0]"), (2, "translate=[60, 0, 0]"),
                        (3, "translate=[80, 0, 0]")])
MAY_JOIN = declare(STRIP, "// May join: [2, 3]")
CHOSEN = declare(MAY_JOIN, "// Use option: 2")
SAFE = ["base-plate.stl", "inner-block.stl", "outer-block.stl"]
JOINED = ["base-plate.stl", "joined-part.stl"]


def bounds(triangles):
    points = [p for tri in triangles for p in tri]
    return ([min(p[i] for p in points) for i in range(3)],
            [max(p[i] for p in points) for i in range(3)])


def shifted_box(lo, hi):
    return [[tuple(p[i] + lo[i] for i in range(3)) for p in tri]
            for tri in _box(*(hi[i] - lo[i] for i in range(3)))]


def union_of_boxes(meshes):
    """What a union gives for boxes that fill their common outline, else the loose boxes."""
    boxes = [bounds(mesh) for mesh in meshes]
    lo = [min(b[0][i] for b in boxes) for i in range(3)]
    hi = [max(b[1][i] for b in boxes) for i in range(3)]

    def size(a, b):
        return (b[0] - a[0]) * (b[1] - a[1]) * (b[2] - a[2])
    if abs(sum(size(*b) for b in boxes) - size(lo, hi)) < 1e-6:
        return shifted_box(lo, hi)
    return [tri for mesh in meshes for tri in mesh]


@pytest.fixture
def union():
    """Stands in for OpenSCAD's union. ``run`` may be replaced by a test; ``calls`` counts."""
    state = S(calls=[], run=union_of_boxes, answer=None)
    real = design.render_scad

    def render(scad_path, stl_path, **kwargs):
        if Path(scad_path).name != "join.scad":
            return real(scad_path, stl_path, **kwargs)
        folder = Path(scad_path).parent
        state.calls.append(S(program=Path(scad_path).read_text(encoding="utf-8"), **kwargs))
        if state.answer is not None:
            return state.answer()
        write_binary_stl(state.run([read_stl_triangles(p)
                                    for p in sorted(folder.glob("part-*.stl"))]), stl_path)
        return True, ""
    with mock.patch.object(design, "render_scad", render):
        yield state


# ------------------------------------------------ the header line

@pytest.mark.parametrize("line,needle", [
    ("// May join: 2, 3", "is not readable; write it as '// May join: [2, 3]'"),
    ("// May join [2, 3]", "is not readable"),
    ("// May join: [2, 3] and the lid", "is not readable"),
    ("// May join 2 and 3", "is not readable"),
    ("// May be joined: [2, 3]", "is not readable"),
    ("// May join parts 2 and 3", "is not readable"),
    ("// May join: [inner, outer]", "needs part numbers like [1, 2]"),
    ("// May join: []", "needs part numbers like [1, 2]"),
    ("// May join: [2, 9]", "names part 9, but the Parts line declares parts 1 to 3"),
    ("// May join: [2, 2]", "names a part twice"),
    ("// May join: [2]", "names only part 2; name at least two parts"),
    ("// May join: [1, 2]\n// May join: [2, 3]", "appears twice"),
    ("// May join: [2, 3]\n// Use option: 3", "name one of the 2 options"),
])
def test_a_malformed_may_join_line_goes_back_to_the_model(line, needle):
    source = declare(STRIP, *line.split("\n"))
    assert needle in design._parts_problem(source, design.design_parts(source))


def test_may_join_names_only_parts_of_option_1_and_leaves_room_for_its_option():
    source = declare(TWO_WAYS, "// May join: [2, 4]")
    assert "names part 4, which Option 1 does not print" in design._parts_problem(
        source, design.design_parts(source))
    source = declare(STRIP, "// Option 1: parts=[1, 2, 3]", "// Option 2: parts=[1, 2]",
                     "// Option 3: parts=[1, 3]", "// Option 4: parts=[2, 3]",
                     "// May join: [2, 3]")
    assert "at most 4 options are compared" in design._parts_problem(
        source, design.design_parts(source))


def test_the_reason_reaches_the_model_and_its_repaired_file_is_used(tmp_path):
    asked = []

    def complete(messages):
        asked.append(messages)
        return declare(STRIP, "// May join: [2]") if len(asked) == 1 else MAY_JOIN
    engine = design.DesignEngine(tmp_path / "cache", complete, runner=runner,
                                 preview=lambda stl: None,
                                 cfg={"printer": {"bed_mm": [220, 220]},
                                      "design": {"repair_attempts": 1}})
    result = asyncio.run(engine.run_turn(engine.start_session("o", "c", "a strip"), "a strip"))
    assert "names only part 2; name at least two parts" in asked[1][-1]["content"]
    assert "// May join: [2, 3]" in result["scad"]


def test_prose_about_joining_is_not_a_declaration():
    source = declare(STRIP, "// May join with 4 screws", "// These may be joined with glue",
                     "// Maybe join them later")
    names = design.design_parts(source)
    assert design._parts_problem(source, names) == ""
    assert design_options.read_options(source, names)["may_join"] is None


def test_the_design_model_is_told_about_the_line_and_its_limits():
    prompt = design._SYSTEM_PROMPT
    assert "'// May join: [2, 3]'" in prompt
    assert "Never name a hinge, a lid, or a part that moves or must come off" in prompt


# ------------------------------------------------ no line, no joined part

def test_without_the_line_no_joined_part_is_ever_made(design_env, union):
    run = slice_it(STRIP)
    assert handed_names(run) == SAFE
    assert not union.calls and not list(run.folder.rglob("joined-part*"))
    assert [o["number"] for o in saved_plan(run)["options"]] == [1]
    assert design_options.choose_option(STRIP, design.design_parts(STRIP), "use option 2") is None


# ------------------------------------------------ one more option, never picked on its own

def test_touching_parts_become_one_more_option_that_only_the_person_picks(design_env, union):
    run = slice_it(MAY_JOIN)
    assert handed_names(run) == SAFE
    plan = saved_plan(run)
    ours, joined = plan["options"]
    # It wins on parts and ties on plates, every check passed, and it is still not used.
    assert (joined["printed_parts"], len(joined["plates"])) == (2, 1)
    assert (ours["printed_parts"], len(ours["plates"])) == (3, 1)
    assert joined["rejected"] == [] and joined["needs_decision"] == []
    assert joined["solid_volume_cm3"] == ours["solid_volume_cm3"]
    assert (plan["chosen"], plan["chosen_by"]) == (1, "pass")
    post = plan_post(run)
    assert "Option 2 joins inner block and outer block: 2 printed parts on 1 plate" in post
    assert "Not used on its own: Print Handy never picks a part it joined itself. It is yours to " \
           'choose: say "use option 2"' in post
    assert "Not checked: strength, heat, airflow, fastener fit, snaps." in post
    assert "Any screw holes in the joined parts are not looked for and stay open." in post
    assert "Option 1 is kept, as designed." in post


def test_a_joined_part_that_saves_a_plate_as_well_is_still_not_picked(design_env, union):
    source = declare(multi(
        [("tray", (206, 95, 10)), ("left rail", (103, 105, 10)), ("right rail", (103, 105, 10))],
        assembly=[(1, "translate=[0, 0, 0]"), (2, "translate=[0, 95, 0]"),
                  (3, "translate=[103, 95, 0]")]), "// May join: [2, 3]")
    # The rails fit the 220 mm bed beside each other only when they are one part.
    design_env["layout"] = {"merge_spacing_mm": 8, "merge_edge_margin_mm": 5,
                            "single_copy_edge_mm": 5}
    run = slice_it(source)
    assert handed_names(run) == ["tray.stl", "left-rail.stl", "right-rail.stl"]
    ours, joined = saved_plan(run)["options"]
    assert len(joined["plates"]) < len(ours["plates"])
    assert joined["printed_parts"] < ours["printed_parts"]
    assert joined["rejected"] == [] and joined["needs_decision"] == []
    assert "Option 1 is kept, as designed." in run.text


def test_the_files_of_option_1_do_not_change(design_env, union):
    def digests(run):
        return {name: hashlib.sha256((run.folder / "handoff-turn-1" / name).read_bytes())
                .hexdigest() for name in SAFE}
    run = slice_it(STRIP)
    plain = digests(run)
    shutil.rmtree(run.folder)
    run = slice_it(MAY_JOIN)
    assert union.calls and digests(run) == plain
    assert [hashlib.sha256((run.folder / f"turn-1.part{n}.stl").read_bytes()).hexdigest()
            for n in (1, 2, 3)] == list(plain.values())


def test_the_person_can_choose_the_joined_option(design_env, union):
    chosen, changes = design.deterministic_param_edit(MAY_JOIN, "use option 2")
    assert changes == [("option", None, 2)]
    assert design.deterministic_param_edit(MAY_JOIN, "use option 3") is None
    run = slice_it(chosen)
    assert handed_names(run) == JOINED
    assert "Option 2 is used because you chose it." in run.text
    assert "Not checked: strength, heat, airflow, fastener fit, snaps." in run.text
    record = run.handed.metadata["design_handoff"]
    assert "design_options" not in record
    row = record["parts"][1]
    assert (row["file"], row["part"], row["role"]) == ("joined-part.stl",
                                                       "inner block + outer block", "structural")
    assert row["assembly_transform"]["translate_mm"] == [60.0, 0.0, 0.0]
    # Reviewed again as the file handed over, in its place.
    assert [str(p) for p in run.review.call_args.args[0]] == run.handed.media_urls
    assert saved_plan(run)["options"][1]["assembled_preview"] == "part-plan-turn-1-option-2.png"


def test_the_design_reply_names_the_joined_option_before_it_is_made():
    line, = design._option_lines(MAY_JOIN)
    assert "option 1: base plate, inner block, outer block; option 2: option 1 with inner block " \
           "and outer block joined into one part" in line
    assert "Option 2 is made then, and used only when you choose it." in line
    assert "Option 2 is chosen" in design._option_lines(CHOSEN)[0]
    both, = design._option_lines(declare(TWO_WAYS, "// May join: [2, 3]"))
    assert "option 2: base plate, joined block; option 3: option 1 with" in both


def test_a_declared_print_line_rides_along_and_declared_hardware_is_named(design_env, union):
    source = declare(MAY_JOIN, "// Option 1: parts=[1, 2, 3]; joints=2; hardware=4 M4 screws",
                     "// Print 2: color=red; material=PETG; supports=slicer; brim=3",
                     "// Print 3: color=red; material=PETG; brim=5")
    run = slice_it(source)
    joined = saved_plan(run)["options"][1]
    assert joined["rejected"] == []
    assert joined["measured"][1]["print"] == {"colors": ["red"], "material": "PETG",
                                              "supports": "slicer", "brim_mm": 5.0}
    assert "Option 1 declares hardware (4 M4 screws); any holes for it in the joined parts are " \
           "not looked for and stay open." in run.text


def test_the_joined_part_keeps_the_print_orientation_of_the_first_part(design_env, union):
    source = declare(multi([("base plate", (60, 40, 10)), ("post", (10, 40, 30)),
                            ("cap", (10, 40, 30))],
                           assembly=[(1, "translate=[0, 0, 0]"),
                                     (2, "translate=[60, 0, 10]; rotate=[0, 90, 0]"),
                                     (3, "translate=[90, 0, 10]; rotate=[0, 90, 0]")]),
                     "// May join: [2, 3]", "// Use option: 2")
    run = slice_it(source)
    assert handed_names(run) == JOINED
    # Each lies on its side in the assembly and prints standing: so does the joined part.
    part = run.folder / "handoff-turn-1" / "joined-part.stl"
    lo, hi = bounds(read_stl_triangles(part))
    assert lo == pytest.approx([0, 0, 0]) and hi == pytest.approx([10, 40, 60])
    options = saved_plan(run)["options"]
    for ours, theirs in zip(options[0]["assembled_mm"], options[1]["assembled_mm"], strict=True):
        assert ours == pytest.approx(theirs)


# ------------------------------------------------ what a joined part must pass

def test_a_gap_is_refused_with_that_reason_and_not_filled(design_env, union):
    source = MAY_JOIN.replace("3: translate=[80, 0, 0]", "3: translate=[80.2, 0, 0]")
    run = slice_it(source)
    assert handed_names(run) == SAFE
    post = plan_post(run)
    assert "Option 2 joins inner block and outer block: not made." in post
    assert "Not used: inner block and outer block do not touch where they are placed, so joined " \
           "they would still be 2 separate pieces; a gap is not filled." in post
    assert not list(run.folder.rglob("joined-part*"))
    shutil.rmtree(run.folder)
    # Choosing it anyway hands nothing over, as for any chosen option that fails.
    run = slice_it(declare(source, "// Use option: 2"))
    assert run.handed is None and run.out["reason"] == "design part plan failed"


def grown(lo=(0, 0, 0), hi=(0, 0, 0)):
    """A union that comes back larger or smaller than the parts it was given."""
    def run(meshes):
        a, b = bounds(union_of_boxes(meshes))
        return shifted_box([a[i] + lo[i] for i in range(3)], [b[i] + hi[i] for i in range(3)])
    return run


@pytest.mark.parametrize("change,result,reason", [
    (None, lambda meshes: union_of_boxes(meshes)[:-1], "does not give one closed solid"),
    (lambda s: s.replace("w2 = 20;", "w2 = 150;").replace("w3 = 20;", "w3 = 150;")
     .replace("3: translate=[80, 0, 0]", "3: translate=[210, 0, 0]"), None,
     "does not fit the bed on its own"),
    (lambda s: s.replace("w2 = 20;", "w2 = 110;").replace("w3 = 20;", "w3 = 109;")
     .replace("3: translate=[80, 0, 0]", "3: translate=[170, 0, 0]"), None,
     "fits the bed only without its margin"),
    (None, grown(hi=(2, 0, 0)), "assembled outline differs from Option 1 by 2.0 mm"),
    (lambda s: declare(s, "// Keep clear strap: [65, 10, 10.2] to [95, 30, 10.8]"),
     grown(hi=(0, 0, 0.9)), "blocks the keep-clear zone 'strap'"),
    (None, grown(hi=(0, 0, -4)), "clearly less material than Option 1"),
    (lambda s: declare(s, "// Print 2: color=red", "// Print 3: color=blue"), None,
     "joins parts of different declared color or material"),
    (lambda s: declare(s, "// Print 2: material=PLA", "// Print 3: material=PETG"), None,
     "joins parts of different declared color or material"),
    (lambda s: declare(s, "// Print 3: after=[2]"), None, "has a declared print order"),
    (None, grown(lo=(-0.9, 0, 0)), "interpenetrate"),
    (lambda s: s.replace("[2, 3]", "[1, 2, 3]"), None, "needs at least 2"),
    (lambda s: s.replace("// Assembly 3: ", "// Assembly 3: role=coupon; "), None,
     "leaves out outer block (coupon)"),
    (lambda s: s.replace("// Assembly 3: translate=[80, 0, 0]\n", ""), None,
     "outer block has no declared place in the assembly"),
], ids=["open mesh", "bed", "bed margin", "outline", "keep clear", "material left", "color",
        "material", "print order", "assembly review: overlap", "assembly review: too few parts",
        "coupon", "no declared place"])
def test_a_joined_part_that_fails_a_check_is_refused(design_env, union, change, result, reason):
    union.run = result or union.run
    source = change(MAY_JOIN) if change else MAY_JOIN
    run = slice_it(source)
    joined = saved_plan(run)["options"][1]
    assert any(reason in r for r in joined["rejected"]), joined["rejected"]
    assert saved_plan(run)["chosen"] == 1
    if run.handed is not None:
        assert handed_names(run) == SAFE
    shutil.rmtree(run.folder)
    run = slice_it(declare(source, "// Use option: 2"))
    assert run.handed is None and saved_plan(run)["blocked"] is True


def test_a_rack_ear_and_an_unmeasured_requirement_stay_named(design_env, union):
    source = declare(MAY_JOIN.replace("// Assembly 3: ", "// Assembly 3: role=rack_ear; "),
                     "// Requires: load path")
    run = slice_it(source)
    joined = saved_plan(run)["options"][1]
    assert joined["measured"][1]["role"] == "rack_ear" and joined["rejected"] == []
    assert "geometry cannot show that it keeps: load path, rack load path" in run.text


def test_too_many_faces_are_not_joined(design_env, union):
    with mock.patch.object(design_options, "MAX_OPTION_FACES", 20):
        run = slice_it(MAY_JOIN)
    assert handed_names(run) == SAFE and not union.calls
    assert "too many to join here" in run.text


# ------------------------------------------------ OpenSCAD failing, and its limits

def broken():
    raise FileNotFoundError("openscad")


@pytest.mark.parametrize("answer,reason", [
    (lambda: (False, "ERROR: CGAL error"), "OpenSCAD could not join inner block and outer block"),
    (lambda: (False, "OpenSCAD did not finish within 29 seconds (timeout)"),
     "OpenSCAD ran out of time joining inner block and outer block"),
    (broken, "OpenSCAD could not be run to join inner block and outer block"),
])
def test_openscad_failing_leaves_the_design_as_it_was_and_says_so(design_env, union, answer,
                                                                   reason):
    union.answer = answer
    run = slice_it(MAY_JOIN)
    assert handed_names(run) == SAFE
    assert f"Not used: {reason}." in plan_post(run)
    assert "Option 1 is kept, as designed." in run.text
    assert not list(run.folder.rglob("joined-part*"))


def test_the_union_gets_only_what_is_left_of_the_time_limit(design_env, union):
    """A union that eats the rest of the time costs its own option, not the one the design drew."""
    now = [0.0]

    def slow():
        now[0] += union.calls[-1].timeout_s
        return False, "OpenSCAD did not finish within 25 seconds (timeout)"

    def review(paths, record):
        now[0] += 5.0
        return {"blocked": False, "failures": []}
    union.answer = slow
    real = design_options.minimize

    def timed(*args, **kwargs):
        return real(*args, **dict(kwargs, review=review, clock=lambda: now[0]))
    with mock.patch.object(design_options, "minimize", functools.wraps(real)(timed)):
        run = slice_it(declare(TWO_WAYS, "// May join: [2, 3]"))
    assert [call.timeout_s for call in union.calls] == [25.0]
    assert now[0] == design_options.TIME_LIMIT_S
    assert "Option 3 joins inner block and outer block: not made." in run.text
    assert saved_plan(run)["chosen"] == 2 and handed_names(run)[1] == "joined-block.stl"


def test_no_union_starts_when_the_time_is_already_up(design_env, union):
    with mock.patch.object(design_options, "TIME_LIMIT_S", -1.0):
        run = slice_it(MAY_JOIN)
    assert handed_names(run) == SAFE and not union.calls
    assert "the time limit for comparing options ran out" in run.text


def test_the_program_holds_nothing_from_the_design(design_env, union):
    slice_it(MAY_JOIN)
    call, = union.calls
    assert call.program == design_join._PROGRAM_HEADER + (
        'union() {\n  import("part-1.stl", convexity = 20);\n'
        '  import("part-2.stl", convexity = 20);\n}\n')
    assert 0 < call.timeout_s <= design_options.TIME_LIMIT_S


def test_the_same_files_join_to_the_same_plan(design_env, union):
    run = slice_it(MAY_JOIN)
    plan = saved_plan(run)
    shutil.rmtree(run.folder)
    assert saved_plan(slice_it(MAY_JOIN)) == plan


def test_faces_drawn_to_touch_do_not_drift_apart_in_the_placed_copies(tmp_path, union):
    """40.1 is not a number a binary STL can hold; the placed copies still meet exactly."""
    files = [("a", write_binary_stl(_box(40.1, 20, 10), tmp_path / "a.stl")),
             ("b", write_binary_stl(_box(33.3, 20, 10), tmp_path / "b.stl"))]
    turn = [0, 0, 30.0]
    # 40.1 mm along the first part's own X, seen from the assembly.
    along = [40.1 * 0.8660254037844386, 40.1 * 0.5, 0.0]
    placed, transform = design_join._place([
        (*files[0], {"translate_mm": [0, 0, 0], "rotate_deg": turn}),
        (*files[1], {"translate_mm": along, "rotate_deg": turn})])
    assert bounds(placed[0])[1][0] == bounds(placed[1])[0][0] == 40.1
    assert transform["rotate_deg"] == turn


# ------------------------------------------------ the real OpenSCAD

def real_join(tmp_path, *boxes, timeout_s=60):
    parts = [(f"block {n}", write_binary_stl(_box(*size), tmp_path / f"{n}.stl"),
              {"translate_mm": list(at), "rotate_deg": list(turn)})
             for n, (size, at, turn) in enumerate(boxes, 1)]
    before = [path.read_bytes() for _name, path, _transform in parts]
    target = tmp_path / "joined-part.stl"
    try:
        return target, design_join.join(parts, target, timeout_s=timeout_s)
    finally:
        assert [path.read_bytes() for _name, path, _transform in parts] == before


@needs_openscad
@pytest.mark.parametrize("first,second,size", [
    (((20, 40, 10), (60, 0, 0), (0, 0, 0)), ((20, 40, 10), (80, 0, 0), (0, 0, 0)), (40, 40, 10)),
    (((40.1, 20, 10), (0, 0, 0), (0, 0, 0)), ((33.3, 20, 10), (40.1, 0, 0), (0, 0, 0)),
     (73.4, 20, 10)),
    (((10, 40, 30), (60, 0, 10), (0, 90, 0)), ((10, 40, 30), (90, 0, 10), (0, 90, 0)),
     (10, 40, 60)),
], ids=["side by side", "sizes a binary STL cannot hold", "turned in the assembly"])
def test_real_openscad_makes_one_solid_of_two_touching_parts(tmp_path, first, second, size):
    target, transform = real_join(tmp_path, first, second)
    info = describe_triangles(read_stl_triangles(target))
    assert info["watertight"] and info["manifold"] and info["shell_count"] == 1
    assert info["dimensions_mm"] == pytest.approx(size, abs=1e-3)
    assert info["bounds_min_mm"][2] == pytest.approx(0, abs=1e-4)
    assert info["abs_volume_mm3"] == pytest.approx(size[0] * size[1] * size[2], rel=1e-4)
    assert transform["rotate_deg"] == list(first[2])


@needs_openscad
def test_real_openscad_leaves_a_gap_open_and_it_is_refused(tmp_path):
    with pytest.raises(design_join.JoinRefused, match="do not touch.*2 separate pieces"):
        real_join(tmp_path, ((20, 40, 10), (0, 0, 0), (0, 0, 0)),
                  ((20, 40, 10), (20.2, 0, 0), (0, 0, 0)))
    assert not (tmp_path / "joined-part.stl").exists()


@needs_openscad
def test_real_openscad_joins_the_design_the_person_chose(design_env):
    run = slice_it(CHOSEN)
    assert handed_names(run) == JOINED, run.text
    joined = saved_plan(run)["options"][1]
    assert joined["rejected"] == [] and joined["printed_parts"] == 2
    assert joined["measured"][1]["dimensions_mm"] == pytest.approx([40, 40, 10], abs=1e-3)
    assert [hashlib.sha256((run.folder / f"turn-1.part{n}.stl").read_bytes()).hexdigest()
            for n in (1, 2, 3)] == [p["sha256"] for p in saved_plan(run)["options"][0]["measured"]]
