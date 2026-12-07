"""Pure, fail-closed planning for an explicitly evidenced two-printer split.

This module does not discover printers or obtain evidence. Callers must bind every
proof to the exact measured plate and printer before invoking the planner.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable


@dataclass(frozen=True)
class PlateRequirement:
    plate_id: str
    measured_size_mm: tuple[float, float, float]
    nozzle_profile: str
    material: str
    tool: str


@dataclass(frozen=True)
class PrinterTarget:
    printer_id: str


@dataclass(frozen=True)
class FitProof:
    plate_id: str
    printer_id: str
    measured_size_mm: tuple[float, float, float]
    fits: bool


@dataclass(frozen=True)
class CompatibilityProof:
    plate_id: str
    printer_id: str
    nozzle_profile: str
    material: str
    tool: str
    compatible: bool


@dataclass(frozen=True)
class CommissioningProof:
    printer_id: str
    commissioned: bool
    observed_at: datetime


@dataclass(frozen=True)
class ReadinessProof:
    printer_id: str
    state: str
    observed_at: datetime


def plan_two_printer_assignment(
    plates: Iterable[PlateRequirement],
    printers: Iterable[PrinterTarget],
    fit_proofs: Iterable[FitProof],
    compatibility_proofs: Iterable[CompatibilityProof],
    commissioning_proofs: Iterable[CommissioningProof],
    readiness_proofs: Iterable[ReadinessProof],
    *,
    now: datetime,
    max_evidence_age_seconds: float = 30.0,
) -> dict[str, str] | None:
    """Return a complete deterministic assignment, or ``None`` if proof is unsafe.

    A split is considered only for at least two distinct, fully specified plates
    and exactly two explicit printer targets. Every plate must be assigned once,
    and each target must receive at least one compatible plate. Prefer the first
    target by ID, but move one eligible plate if that would leave the other idle.
    """
    try:
        plate_rows = tuple(plates)
        printer_rows = tuple(printers)
        fit_rows = tuple(fit_proofs)
        compat_rows = tuple(compatibility_proofs)
        commissioned_rows = tuple(commissioning_proofs)
        readiness_rows = tuple(readiness_proofs)
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            return None
        now_utc = now.astimezone(timezone.utc)
        age_limit = float(max_evidence_age_seconds)
        if age_limit < 0 or not age_limit < float("inf"):
            return None
        if len(plate_rows) < 2 or len(printer_rows) != 2:
            return None
        plate_ids = [p.plate_id for p in plate_rows]
        printer_ids = [p.printer_id for p in printer_rows]
        if (any(not isinstance(value, str) or not value.strip() for value in (*plate_ids, *printer_ids))
                or len(plate_ids) != len(set(plate_ids))
                or len(printer_ids) != len(set(printer_ids))):
            return None
        for plate in plate_rows:
            if (len(plate.measured_size_mm) != 3
                    or any(not isinstance(v, (int, float)) or isinstance(v, bool)
                           or not 0 < float(v) < float("inf") for v in plate.measured_size_mm)
                    or any(not isinstance(v, str) or not v.strip()
                           for v in (plate.nozzle_profile, plate.material, plate.tool))):
                return None

        expected_pairs = {(plate_id, printer_id) for plate_id in plate_ids for printer_id in printer_ids}
        fit_map = {(row.plate_id, row.printer_id): row for row in fit_rows}
        compat_map = {(row.plate_id, row.printer_id): row for row in compat_rows}
        commissioned_map = {row.printer_id: row for row in commissioned_rows}
        readiness_map = {row.printer_id: row for row in readiness_rows}
        if (len(fit_map) != len(fit_rows) or len(compat_map) != len(compat_rows)
                or len(commissioned_map) != len(commissioned_rows)
                or len(readiness_map) != len(readiness_rows)
                or set(fit_map) != expected_pairs or set(compat_map) != expected_pairs
                or set(commissioned_map) != set(printer_ids)
                or set(readiness_map) != set(printer_ids)):
            return None

        def fresh(timestamp: datetime) -> bool:
            if not isinstance(timestamp, datetime) or timestamp.tzinfo is None or timestamp.utcoffset() is None:
                return False
            age = (now_utc - timestamp.astimezone(timezone.utc)).total_seconds()
            return 0 <= age <= age_limit

        for printer_id in printer_ids:
            commissioned = commissioned_map[printer_id]
            readiness = readiness_map[printer_id]
            if commissioned.commissioned is not True or not fresh(commissioned.observed_at):
                return None
            if readiness.state != "idle" or not fresh(readiness.observed_at):
                return None

        eligible: dict[str, tuple[str, ...]] = {}
        for plate in plate_rows:
            candidates = []
            for printer_id in sorted(printer_ids):
                fit = fit_map[(plate.plate_id, printer_id)]
                compat = compat_map[(plate.plate_id, printer_id)]
                if (fit.fits is True and fit.measured_size_mm == plate.measured_size_mm
                        and compat.compatible is True
                        and compat.nozzle_profile == plate.nozzle_profile
                        and compat.material == plate.material
                        and compat.tool == plate.tool):
                    candidates.append(printer_id)
            if not candidates:
                return None
            eligible[plate.plate_id] = tuple(candidates)

        ordered_ids = sorted(plate_ids)
        assignment = {plate_id: eligible[plate_id][0] for plate_id in ordered_ids}
        for printer_id in printer_ids:
            if printer_id in assignment.values():
                continue
            for plate_id in reversed(ordered_ids):
                if printer_id in eligible[plate_id]:
                    assignment[plate_id] = printer_id
                    break
            else:
                return None
        return assignment
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None
