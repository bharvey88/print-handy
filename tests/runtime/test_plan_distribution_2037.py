"""#2037 slices 2 and 3: a distribution proposal built from real state and kept on the plan.

Every test goes through the operator entry point, ``model_job distribution-plan``
(print_handy.jobs.cli). The plan is written by the real split-plan writer,
the printers come from a real roster, their adapters and their hardware
records, and their availability from the next-plate start's own idle check,
replaced here so no printer is contacted. A proposal never slices, uploads,
starts or approves: only the plan record may change, and only with --record.
"""
import copy
import json
import sys
from urllib.error import URLError

import pytest

from print_handy import settings
from print_handy.core import printer_state
from print_handy.intake import fit_flow
from print_handy.jobs import cli as jobs_cli
from print_handy.runtime import plan_distribution, print_next, print_records

PLAN_ID = "intake-coffee"
HEADER = 'discord:\n  chat_id: "111"\nprinters:\n'
ENTRIES = {
    "u1-a": "  - id: u1-a\n    name: U1 A\n    model: snapmaker.u1\n    moonraker_url: http://192.0.2.11:7125\n",
    "u1-b": "  - id: u1-b\n    name: U1 B\n    model: snapmaker.u1\n    moonraker_url: http://192.0.2.12:7125\n",
    "u1-c": "  - id: u1-c\n    name: U1 C\n    model: snapmaker.u1\n    moonraker_url: http://192.0.2.13:7125\n",
    "ad5x-a": "  - id: ad5x-a\n    name: AD5X A\n    model: flashforge.ad5x\n    moonraker_url: http://192.0.2.21:7125\n",
    "ad5x-b": "  - id: ad5x-b\n    name: AD5X B\n    model: flashforge.ad5x\n    moonraker_url: http://192.0.2.22:7125\n",
    "octo": "  - id: octo\n    name: Bench Marlin\n    model: octoprint.marlin\n    octoprint_url: http://192.0.2.31:5000\n",
}


def _record(bed, material="PLA", color="white"):
    return {"bed_mm": [bed, bed], "max_print_height_mm": bed, "nozzle": {"diameter_mm": 0.4},
            "filament_slots": {"1": {"material": material, "color": color},
                               "2": {"material": "PETG", "color": "black"}}}


RECORDS = {"u1-a": _record(270), "u1-b": _record(270), "u1-c": _record(270),
           "ad5x-a": _record(220), "ad5x-b": _record(220), "octo": _record(220)}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A roster, per-printer hardware records, a live idle check stub and a vault for plans."""
    plans = tmp_path / "Plans"
    monkeypatch.setattr(print_records, "PLANS_DIR", plans)
    records = copy.deepcopy(RECORDS)
    live = {}
    calls = []

    def roster(*ids):
        local = tmp_path / "local.yaml"
        local.write_text(HEADER + "".join(ENTRIES[i] for i in ids))
        data = settings.load(home=settings.HOME, local=local, environ={})
        monkeypatch.setattr(settings, "current", lambda: data)

    def load(printer_id=None):
        if printer_id not in records:
            raise FileNotFoundError(f"no hardware record for {printer_id}")
        return copy.deepcopy(records[printer_id])

    def idle_check(printer_id=None):
        calls.append(printer_id)
        problem = live.get(printer_id)
        if problem is not None:
            raise problem

    monkeypatch.setattr(printer_state, "load", load)
    monkeypatch.setattr(print_next, "live_idle_check", idle_check)
    return type("World", (), {"tmp": tmp_path, "plans": plans, "roster": staticmethod(roster),
                              "records": records, "live": live, "calls": calls})


def _gcode(path, duration):
    path.write_text(f"; estimated printing time (normal mode) = {duration}\nG1 X1\n")
    return path


def _split_plan(tmp_path, printer_id, groups=(("a", "b"), ("c",), ("d",)), durations=("1h 30m", "45m", "2h"),
                full_size=True):
    """A sliced full-size split job and its plan, written by the production split-plan writer."""
    folder = tmp_path / "archive" / f"coffee-{printer_id}"
    (folder / "derived").mkdir(parents=True)
    gcodes = [_gcode(folder / "derived" / f"full_size_split_{n}.gcode", d) for n, d in enumerate(durations, 1)]
    names = {"a": "Clip.stl", "b": "Hook.stl", "c": "Base.stl", "d": "Lid.stl", "e": "Cap.stl"}
    keys = [k for group in groups for k in group]
    manifest = {"parts": [{"key": k, "name": names[k], "source_extruder": 1} for k in keys]}
    job = {"title": "Coffee clip", "printer_id": printer_id, "scale": 1.0,
           "color_decisions": {"mode": "single_color", "selection": {"slot": 1, "material": "PLA", "color": "white"}},
           "derived_plates": [{"gcode": str(g), "slot": 1, "part_keys": list(group)}
                              for g, group in zip(gcodes, groups, strict=True)]}
    if full_size:
        job["full_size_split_plan"] = {"plates": [list(group) for group in groups]}
    job_path = folder / "JOB.json"
    job_path.write_text(json.dumps(job))
    fit_flow.write_split_plan(job_path, job, manifest, [str(g) for g in gcodes], PLAN_ID)
    return job_path


def _run(monkeypatch, capsys, *args):
    monkeypatch.setattr(sys, "argv", ["model_job", "distribution-plan", PLAN_ID, *args])
    jobs_cli.main()
    return capsys.readouterr().out


def _tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _plan():
    return json.loads((print_records.PLANS_DIR / f"{PLAN_ID}.json").read_text())


def test_one_printer_roster_is_not_distributed(world, monkeypatch, capsys):
    world.roster("u1-a")
    _split_plan(world.tmp, "u1-a")
    out = _run(monkeypatch, capsys)
    assert "Not offered: Distribution needs at least two available printers; 1 is available." in out
    assert "One printer in sequence: possible on U1 A" in out
    assert "nothing is sliced, uploaded or started, and no approval is given" in out


@pytest.mark.parametrize("ids, expected", [
    (("u1-a", "u1-b"), {"plate1": "u1-b", "plate2": "u1-b", "plate3": "u1-a"}),
    (("u1-a", "u1-b", "u1-c"), {"plate1": "u1-b", "plate2": "u1-c", "plate3": "u1-a"}),
])
def test_two_and_three_compatible_printers_share_the_plates(world, monkeypatch, capsys, ids, expected):
    world.roster(*ids)
    _split_plan(world.tmp, "u1-a")
    out = json.loads(_run(monkeypatch, capsys, "--json"))
    proposal = out["distribution"]["proposal"]
    assert proposal["offered"] is True and out["recorded"] is False
    assert {a["plate_id"]: a["printer_id"] for a in proposal["assignments"]} == expected
    # Each plate keeps its exact parts at 100%, and names the printer, profile, material and tool.
    assert [a["part_keys"] for a in proposal["assignments"]] == [["a", "b"], ["c"], ["d"]]
    for row in proposal["assignments"]:
        assert row["scale"] == 100.0 and row["approval"] == "pending"
        assert (row["printer_model"], row["profile"], row["material"], row["color"], row["tool"]) == (
            "snapmaker.u1", "snapmaker_u1 0.4 mm nozzle", "PLA", "white", 1)


def test_mixed_roster_of_four_proposes_without_writing_and_records_only_the_plan(world, monkeypatch, capsys):
    world.roster("u1-a", "u1-b", "ad5x-a", "octo")
    _split_plan(world.tmp, "u1-a")
    before = _tree(world.tmp)
    out = _run(monkeypatch, capsys)
    # Opt-in display: without --record nothing on disk changes.
    assert _tree(world.tmp) == before
    assert "Not recorded. Add --record to keep it on the plan." in out
    assert "Plates across 2 printers:" in out
    assert ("- plate3, Lid (slot 1): parts d at 100%, PLA white. Goes to U1 A (snapmaker.u1), tool 1, "
            "profile snapmaker_u1 0.4 mm nozzle. Plate planned, approval pending.") in out
    # A smaller bed never takes a plate laid out on a larger one; a generic printer cannot print split plates.
    assert "cannot take plate1: plate1 needs a bed of at least 270 x 270 mm; AD5X A has 220 x 220 mm" in out
    assert "- Bench Marlin (octoprint.marlin): not available: cannot print full-size split plates" in out

    out = _run(monkeypatch, capsys, "--record")
    after = _tree(world.tmp)
    changed = {name for name in after if after[name] != before.get(name)} | (set(before) - set(after))
    assert changed == {f"Plans/{PLAN_ID}.json"}
    assert "Recorded on the plan at" in out
    plan = _plan()
    block = plan["distribution"]
    assert block["schema"] == plan_distribution.RECORD_SCHEMA and block["status"] == "proposed"
    assert block["fit_rule"] == plan_distribution.FIT_RULE
    assigned = {p["id"]: p[plan_distribution.ASSIGNMENT_KEY] for p in plan["parts"]}
    assert {pid: row["printer_id"] for pid, row in assigned.items()} == {
        "plate1": "u1-b", "plate2": "u1-b", "plate3": "u1-a"}
    assert all(row["approval"] == "pending" and row["state"] == "proposed" for row in assigned.values())
    assert all(row["assignment_digest"] == block["proposal"]["assignment_digest"] for row in assigned.values())
    # The start target of every plate is untouched: the proposal moves no plate to another job.
    assert {p["id"]: p["job_json"] for p in plan["parts"]} == {
        p["id"]: p["job_json"] for p in json.loads(before[f"Plans/{PLAN_ID}.json"])["parts"]}


def test_a_plate_from_a_small_bed_can_go_to_a_larger_bed(world, monkeypatch, capsys):
    world.roster("ad5x-a", "u1-a")
    _split_plan(world.tmp, "ad5x-a", groups=(("a", "b"), ("c",)), durations=("1h", "1h"))
    proposal = json.loads(_run(monkeypatch, capsys, "--json"))["distribution"]["proposal"]
    assert proposal["offered"] is True
    assert {a["plate_id"]: (a["printer_id"], a["profile"]) for a in proposal["assignments"]} == {
        "plate1": ("ad5x-a", "flashforge_ad5x 0.4 mm nozzle"), "plate2": ("u1-a", "snapmaker_u1 0.4 mm nozzle")}


def test_busy_unreachable_mismatched_and_unrecorded_printers_get_nothing(world, monkeypatch, capsys):
    world.roster("u1-a", "u1-b", "u1-c", "ad5x-a", "ad5x-b")
    _split_plan(world.tmp, "ad5x-a")
    world.live["u1-a"] = RuntimeError("printer is not idle (printing, other.gcode, Moonraker reports active execution)")
    world.live["u1-b"] = URLError("timed out")
    world.records["u1-c"] = _record(270, material="PETG", color="black")
    del world.records["ad5x-b"]
    out = _run(monkeypatch, capsys)
    assert "Not offered: Only AD5X A can take these plates, so they stay on one printer in sequence." in out
    assert "- U1 A (snapmaker.u1): not available: is busy (printing, other.gcode" in out
    assert "- U1 B (snapmaker.u1): not available: has an unknown busy state; is not ready: could not be reached" in out
    assert "- AD5X B (flashforge.ad5x): not available: is not ready: has no readable hardware record" in out
    assert "cannot take plate1: has no PLA (white) loaded; it has PETG (black) on tool 1, PETG (black) on tool 2" in out
    assert "One printer in sequence: possible on AD5X A" in out
    # The availability read is the start's own idle check, once per roster printer, never a start.
    assert sorted(world.calls) == ["ad5x-a", "ad5x-b", "u1-a", "u1-b", "u1-c"]


def test_a_plate_that_fits_no_available_printer_is_reported_and_never_rescaled(world, monkeypatch, capsys):
    world.roster("u1-a", "ad5x-a", "ad5x-b")
    _split_plan(world.tmp, "u1-a")
    world.live["u1-a"] = RuntimeError("printer is not idle (printing, other.gcode, Moonraker reports active execution)")
    out = json.loads(_run(monkeypatch, capsys, "--json", "--record"))
    proposal = out["distribution"]["proposal"]
    assert proposal["offered"] is False and proposal["assignments"] == []
    assert proposal["reason"].startswith("No compatible split across printers: plate1 fits no available printer")
    assert [u["plate_id"] for u in proposal["unassigned"]] == ["plate1", "plate2", "plate3"]
    assert "AD5X A: plate1 needs a bed of at least 270 x 270 mm; AD5X A has 220 x 220 mm" in \
        proposal["unassigned"][0]["reasons"]
    assert proposal["sequential"]["feasible"] is False
    plan = _plan()
    assert [p["scale"] for p in plan["distribution"]["plates"]] == [100.0, 100.0, 100.0]
    assert not any(plan_distribution.ASSIGNMENT_KEY in p for p in plan["parts"])


def test_the_record_survives_a_plate_completion_and_a_restart(world, monkeypatch, capsys):
    world.roster("u1-a", "u1-b")
    _split_plan(world.tmp, "u1-a")
    _run(monkeypatch, capsys, "--record")
    recorded = _plan()
    # Plate 1 finishes: the listener's completion update rewrites the plan record.
    print_records.update_multipart_plan({
        "multipart_plan_id": PLAN_ID, "part_id": "plate1", "success": True,
        "gcode_file": "full_size_split_1.gcode", "started_at": "2026-12-08T10:00:00Z",
        "completed_at": "2026-12-08T11:30:00Z"})
    plan = _plan()
    assert plan["parts"][0]["status"] == "completed"
    assert plan["distribution"] == recorded["distribution"]
    assert [p[plan_distribution.ASSIGNMENT_KEY] for p in plan["parts"]] == [
        p[plan_distribution.ASSIGNMENT_KEY] for p in recorded["parts"]]

    # After a restart the kept proposal is read from disk alone: no printer is read.
    def no_printer(printer_id=None):
        raise AssertionError("a recorded proposal must not read a printer")

    monkeypatch.setattr(print_next, "live_idle_check", no_printer)
    out = _run(monkeypatch, capsys, "--recorded")
    assert "Recorded on the plan at" in out and "Warning" not in out
    assert "- plate1, Clip, Hook (slot 1): parts a, b at 100%, PLA white. Goes to U1 B" in out
    assert "Plate completed, approval pending." in out
    assert "- plate3, Lid (slot 1): parts d at 100%, PLA white. Goes to U1 A" in out and "Plate planned" in out


def test_a_plate_that_completes_while_the_proposal_is_made_is_never_assigned(world, monkeypatch, capsys):
    world.roster("u1-a", "u1-b")
    _split_plan(world.tmp, "u1-a")
    made = plan_distribution.propose

    def propose_then_complete(plan, read=None):
        # The printers were read and the proposal built; plate 1 finishes before --record takes the lock.
        fresh = made(plan, read)
        print_records.update_multipart_plan({
            "multipart_plan_id": PLAN_ID, "part_id": "plate1", "success": True,
            "gcode_file": "full_size_split_1.gcode", "started_at": "2026-12-08T10:00:00Z",
            "completed_at": "2026-12-08T11:30:00Z"})
        return fresh

    monkeypatch.setattr(plan_distribution, "propose", propose_then_complete)
    with pytest.raises(SystemExit) as refused:
        _run(monkeypatch, capsys, "--record")
    assert str(refused.value) == (
        f"REFUSED: plan {PLAN_ID} changed while the proposal was made: plate1 is no longer left to print; "
        "ask for a fresh proposal. Nothing recorded, sliced, uploaded or started.")
    plan = _plan()
    assert plan["parts"][0]["status"] == "completed"
    assert "distribution" not in plan
    assert not any(plan_distribution.ASSIGNMENT_KEY in p for p in plan["parts"])


NAN, INF = float("nan"), float("inf")
NO_SOURCE_HEIGHT = ("plate1 was laid out on u1-a, whose print height is not known, "
                    "so its fit on another printer cannot be checked")
NO_SOURCE_BED = ("plate1 was laid out on u1-a, whose bed size is not known, "
                 "so its fit on another printer cannot be checked")


@pytest.mark.parametrize("printer_id, field, value, reason", [
    ("u1-b", "max_print_height_mm", NAN, "U1 B reports no print height"),
    ("u1-b", "max_print_height_mm", INF, "U1 B reports no print height"),
    ("u1-b", "max_print_height_mm", -5, "U1 B reports no print height"),
    ("u1-b", "bed_mm", [NAN, 270], "U1 B reports no bed size"),
    ("u1-b", "bed_mm", [INF, INF], "U1 B reports no bed size"),
    ("u1-b", "bed_mm", ["wide", 270], "U1 B reports no bed size"),
    ("u1-a", "max_print_height_mm", NAN, NO_SOURCE_HEIGHT),
    ("u1-a", "max_print_height_mm", INF, NO_SOURCE_HEIGHT),
    ("u1-a", "bed_mm", [NAN, 270], NO_SOURCE_BED),
    ("u1-a", "bed_mm", [270, INF], NO_SOURCE_BED),
])
def test_a_size_that_is_not_a_finite_number_proves_no_fit(world, monkeypatch, capsys, printer_id, field, value,
                                                          reason):
    world.roster("u1-a", "u1-b")
    world.records[printer_id][field] = value
    _split_plan(world.tmp, "u1-a")
    proposal = json.loads(_run(monkeypatch, capsys, "--json"))["distribution"]["proposal"]
    cell = next(c for c in proposal["compatibility"] if (c["plate_id"], c["printer_id"]) == ("plate1", "u1-b"))
    assert cell["ok"] is False and cell["reason"] == reason
    assert proposal["offered"] is False and proposal["assignments"] == []


def test_a_nozzle_or_scale_that_is_not_a_finite_number_is_not_used(world, monkeypatch, capsys):
    world.roster("u1-a", "u1-b")
    world.records["u1-b"]["nozzle"]["diameter_mm"] = NAN
    job_path = _split_plan(world.tmp, "u1-a")
    out = json.loads(_run(monkeypatch, capsys, "--json"))["distribution"]
    assert {p["id"]: p["profile"] for p in out["printers"]} == {
        "u1-a": "snapmaker_u1 0.4 mm nozzle", "u1-b": "snapmaker_u1"}
    job = json.loads(job_path.read_text())
    job["scale"] = INF
    job_path.write_text(json.dumps(job))
    with pytest.raises(SystemExit) as refused:
        _run(monkeypatch, capsys)
    assert str(refused.value) == ("REFUSED: the scale of plate1 is not a finite number above zero. "
                                  "Nothing recorded, sliced, uploaded or started.")


def test_recorded_without_a_record_and_a_non_split_plan_are_refused_or_not_offered(world, monkeypatch, capsys):
    world.roster("u1-a", "u1-b")
    _split_plan(world.tmp, "u1-a", full_size=False)
    with pytest.raises(SystemExit) as refused:
        _run(monkeypatch, capsys, "--recorded")
    assert str(refused.value) == (f"REFUSED: plan {PLAN_ID} has no recorded distribution proposal. "
                                  "Nothing recorded, sliced, uploaded or started.")
    out = _run(monkeypatch, capsys)
    assert "Not offered: Distribution is only offered for full-size splits for now" in out


def test_availability_reads_the_start_idle_check_and_fails_closed(monkeypatch):
    errors = {"busy": RuntimeError("printer is not idle (printing, x.gcode, Printing)"),
              "gone": ConnectionError("refused"), "odd": ValueError("bad reply")}

    def idle_check(printer_id=None):
        if printer_id in errors:
            raise errors[printer_id]

    monkeypatch.setattr(print_next, "live_idle_check", idle_check)
    assert plan_distribution.read_printer("ready") == {"ready": True, "problems": [], "busy": False}
    assert plan_distribution.read_printer("busy") == {"ready": True, "problems": [], "busy": True,
                                                      "busy_reason": "is busy (printing, x.gcode, Printing)"}
    assert plan_distribution.read_printer("gone") == {"ready": False, "problems": ["could not be reached (refused)"],
                                                      "busy": None}
    assert plan_distribution.read_printer("odd") == {"ready": False, "problems": ["bad reply"], "busy": None}
