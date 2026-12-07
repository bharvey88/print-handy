"""Offline, target-bound geometry evidence for explicit split preparation.

This is preparation only: it does not commission, check readiness, offer work,
write a slice, or control a printer.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Iterable


def _digest(value) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False,
                         default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


def _valid_bounds(bounds) -> bool:
    return (isinstance(bounds, (list, tuple)) and len(bounds) == 3
            and all(isinstance(axis, (list, tuple)) and len(axis) == 2
                    and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                            and math.isfinite(float(v)) for v in axis)
                    and float(axis[0]) <= float(axis[1]) for axis in bounds))


def collect_split_geometry_evidence(source, decisions, target_ids: Iterable[str], *,
                                    expected_layout=None, settings_data=None) -> dict:
    """Measure each canonical 3MF plate on each explicit target, or fail closed.

    ``expected_layout`` is an optional previously observed manifest. When given,
    its plate IDs/object assignments and source hash must still match the live
    source manifest. Geometry is measured without writing a package or G-code.
    """
    from . import settings
    from .core.color_geometry import export_color_geometry
    from .core.source_colors import inventory
    from .jobs.slice import _per_part_view, plate_manifest

    try:
        source = Path(source)
        manifest = plate_manifest(source)
        if len(manifest['plates']) < 2:
            return {"status": "refused", "reason": "multiple_plates_required"}
        if expected_layout is not None:
            if (expected_layout.get("source_sha256") != manifest["source_sha256"]
                    or _canonical_layout(expected_layout.get("plates")) !=
                    _canonical_layout(manifest["plates"])):
                return {"status": "refused", "reason": "layout_mismatch"}
        targets = tuple(target_ids)
        if len(targets) != 2 or any(not isinstance(t, str) or not t.strip() for t in targets) \
                or len(set(targets)) != len(targets):
            return {"status": "refused", "reason": "invalid_targets"}
        if not isinstance(decisions, dict) or decisions.get('mode') not in ('single_color', 'per_part'):
            return {"status": "refused", "reason": "missing_geometry_decisions"}
        if decisions.get('source_sha256') != manifest['source_sha256']:
            return {"status": "refused", "reason": "decisions_source_mismatch"}
        if decisions['mode'] == 'single_color':
            decisions = _per_part_view(inventory(source), decisions)

        result = []
        for target_id in sorted(targets):
            entry = settings.by_id(target_id, settings_data)
            view = settings.view_for(target_id, settings_data)
            printer = view.get("printer") or {}
            bed = printer.get("bed_mm")
            height = printer.get("max_print_height_mm")
            if (not isinstance(bed, (list, tuple)) or len(bed) != 2
                    or any(not isinstance(v, (int, float)) or isinstance(v, bool)
                           or not math.isfinite(float(v)) or float(v) <= 0 for v in bed)
                    or not isinstance(height, (int, float)) or isinstance(height, bool)
                    or not math.isfinite(float(height)) or float(height) <= 0):
                return {"status": "refused", "reason": "missing_build_volume"}
            target_config = {"id": target_id, "model": entry.get("model"),
                             "printer": printer, "layout": view.get("layout"),
                             "prime_tower": view.get("prime_tower"),
                             "orca": view.get("orca")}
            config_hash = _digest(target_config)
            for plate in manifest["plates"]:
                mapping, geometry = export_color_geometry(
                    source, None, decisions, object_ids=set(map(str, plate["object_ids"])),
                    tower_mm=None,
                )
                geometry = geometry or {}
                bounds = geometry.get("build_bounds_mm")
                if (mapping is None or geometry.get("measure_only") is not True
                        or geometry.get("source_sha256") != manifest["source_sha256"]
                        or not _valid_bounds(bounds)):
                    return {"status": "refused", "reason": "geometry_measurement_failed"}
                # The exporter uses the default bed's coordinates. Dimensions
                # can rule a target out, but cannot prove its placement, margins
                # or exclusions. Do not turn this result into a positive FitProof.
                size = [float(axis[1]) - float(axis[0]) for axis in bounds]
                within_dimensions = all(0 < extent <= limit for extent, limit
                                        in zip(size, [*bed, height], strict=True))
                layout_binding = {"source_sha256": manifest["source_sha256"],
                                  "plate_id": plate["id"],
                                  "object_ids": sorted(map(str, plate["object_ids"]))}
                result.append({
                    "plate_id": str(plate["id"]), "printer_id": target_id,
                    "source_sha256": manifest["source_sha256"],
                    "layout_sha256": _digest(layout_binding),
                    "target_config_sha256": config_hash,
                    "measured_size_mm": size,
                    "build_volume_mm": [float(bed[0]), float(bed[1]), float(height)],
                    "within_build_volume_dimensions": within_dimensions,
                    "geometry": geometry,
                })
        return {"status": "measured", "evidence": result}
    except Exception:
        # Evidence collection is an eligibility input. Any unrecognized or
        # incomplete prerequisite means no evidence, never a permissive result.
        return {"status": "refused", "reason": "evidence_prerequisite_failed"}


def _canonical_layout(plates):
    if not isinstance(plates, (list, tuple)):
        return None
    try:
        rows = [{"id": int(row["id"]),
                 "object_ids": sorted(int(value) for value in row["object_ids"])}
                for row in plates]
        return sorted(rows, key=lambda row: row["id"])
    except (KeyError, TypeError, ValueError):
        return None
