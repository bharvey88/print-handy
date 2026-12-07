from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from print_handy.split_assignment import (
    CompatibilityProof,
    CommissioningProof,
    FitProof,
    PlateRequirement,
    PrinterTarget,
    ReadinessProof,
    plan_two_printer_assignment,
)


NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
PLATES = (
    PlateRequirement("plate-a", (100.0, 90.0, 20.0), "profile-04", "PLA", "tool-0"),
    PlateRequirement("plate-b", (180.0, 160.0, 40.0), "profile-06", "PETG", "tool-1"),
)
PRINTERS = (PrinterTarget("printer-a"), PrinterTarget("printer-b"))


def evidence(plates=PLATES, printers=PRINTERS):
    fits = []
    compatibility = []
    for plate in plates:
        for printer in printers:
            fits.append(FitProof(plate.plate_id, printer.printer_id, plate.measured_size_mm, True))
            compatibility.append(CompatibilityProof(
                plate.plate_id, printer.printer_id, plate.nozzle_profile,
                plate.material, plate.tool, True,
            ))
    commissioned = [CommissioningProof(p.printer_id, True, NOW) for p in printers]
    readiness = [ReadinessProof(p.printer_id, "idle", NOW) for p in printers]
    return fits, compatibility, commissioned, readiness


def plan(plates=PLATES, printers=PRINTERS, *, now=NOW, age=30, overrides=None):
    fits, compatibility, commissioned, readiness = evidence(plates, printers)
    overrides = overrides or {}
    return plan_two_printer_assignment(
        plates, printers,
        overrides.get("fits", fits), overrides.get("compatibility", compatibility),
        overrides.get("commissioned", commissioned), overrides.get("readiness", readiness),
        now=now, max_evidence_age_seconds=age,
    )


def test_assigns_each_required_plate_once_to_both_printers_deterministically():
    expected = {"plate-a": "printer-a", "plate-b": "printer-b"}
    assert plan() == expected
    assert plan() == expected
    assert set(plan().values()) == {p.printer_id for p in PRINTERS}


def test_backtracks_when_greedy_first_choice_would_leave_no_assignment():
    plates = (
        PlateRequirement("a-flexible", (1.0, 2.0, 3.0), "n", "PLA", "t"),
        PlateRequirement("b-only-a", (2.0, 3.0, 4.0), "n", "PLA", "t"),
    )
    fits, compat, commissioned, readiness = evidence(plates)
    fits = [replace(row, fits=(row.plate_id == "a-flexible" or row.printer_id == "printer-a"))
            for row in fits]
    compat = [replace(row, compatible=(row.plate_id == "a-flexible" or row.printer_id == "printer-a"))
              for row in compat]
    result = plan_two_printer_assignment(
        plates, PRINTERS, fits, compat, commissioned, readiness, now=NOW,
    )
    assert result == {"a-flexible": "printer-b", "b-only-a": "printer-a"}


def test_single_plate_does_not_force_a_split_for_existing_one_plate_flow():
    assert plan(PLATES[:1]) is None


def test_rejects_duplicate_plate_ids():
    assert plan((PLATES[0], replace(PLATES[1], plate_id=PLATES[0].plate_id))) is None


def test_rejects_unknown_or_missing_pair_proofs():
    fits, compatibility, commissioned, readiness = evidence()
    unknown = FitProof("not-a-required-plate", "printer-a", (1.0, 1.0, 1.0), True)
    assert plan(overrides={"fits": fits + [unknown]}) is None
    assert plan(overrides={"compatibility": compatibility[:-1]}) is None


@pytest.mark.parametrize("proof_change", [
    lambda row: replace(row, measured_size_mm=(row.measured_size_mm[0] + 1, *row.measured_size_mm[1:])),
    lambda row: replace(row, fits=False),
])
def test_requires_positive_fit_for_exact_measured_plate(proof_change):
    fits, compatibility, commissioned, readiness = evidence()
    fits = [proof_change(row) if row.plate_id == "plate-a" else row for row in fits]
    assert plan(overrides={"fits": fits}) is None


@pytest.mark.parametrize("field,value", [
    ("nozzle_profile", "unknown-nozzle-profile"),
    ("material", "ABS"),
    ("tool", "tool-9"),
])
def test_rejects_unsuitable_nozzle_material_or_tool(field, value):
    fits, compatibility, commissioned, readiness = evidence()
    compatibility = [replace(row, **{field: value}) if row.plate_id == "plate-a" else row
                     for row in compatibility]
    assert plan(overrides={"compatibility": compatibility}) is None


def test_rejects_negative_compatibility_evidence():
    fits, compatibility, commissioned, readiness = evidence()
    compatibility = [replace(row, compatible=False) if row.plate_id == "plate-a" else row
                     for row in compatibility]
    assert plan(overrides={"compatibility": compatibility}) is None


@pytest.mark.parametrize("timestamp", [
    NOW - timedelta(seconds=31),
    NOW + timedelta(seconds=1),
    None,
    datetime(2026, 12, 7, 12, 0),
])
def test_rejects_stale_future_or_invalid_readiness_timestamp(timestamp):
    fits, compatibility, commissioned, readiness = evidence()
    readiness[0] = replace(readiness[0], observed_at=timestamp)
    assert plan(overrides={"readiness": readiness}) is None


@pytest.mark.parametrize("state", ["printing", "paused", "unknown", "", None])
def test_rejects_busy_or_invalid_actual_readiness_state(state):
    fits, compatibility, commissioned, readiness = evidence()
    readiness[0] = replace(readiness[0], state=state)
    assert plan(overrides={"readiness": readiness}) is None


def test_rejects_uncommissioned_or_missing_commissioning_evidence():
    fits, compatibility, commissioned, readiness = evidence()
    commissioned[0] = replace(commissioned[0], commissioned=False)
    assert plan(overrides={"commissioned": commissioned}) is None
    assert plan(overrides={"commissioned": commissioned[1:]}) is None


def test_rejects_when_no_safe_mapping_exists():
    fits, compatibility, commissioned, readiness = evidence()
    fits = [replace(row, fits=False) if row.plate_id == "plate-b" else row for row in fits]
    assert plan(overrides={"fits": fits}) is None


def test_rejects_duplicate_printer_targets_and_incomplete_requirements():
    assert plan(printers=(PRINTERS[0], PRINTERS[0])) is None
    incomplete = (replace(PLATES[0], material=""), PLATES[1])
    assert plan(incomplete) is None
