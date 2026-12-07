from pathlib import Path

from print_handy import settings
from print_handy.core import color_geometry
from print_handy.jobs import slice as jobs_slice
from print_handy.split_geometry_evidence import collect_split_geometry_evidence


MANIFEST = {
    "source_file": "/offline/model.3mf",
    "source_sha256": "source-hash",
    "plates": [
        {"id": 1, "object_ids": [11]},
        {"id": 2, "object_ids": [22]},
    ],
}


def _setup(monkeypatch):
    monkeypatch.setattr(jobs_slice, "plate_manifest", lambda _source: MANIFEST)
    volumes = {
        "large": ([220.0, 220.0], 250.0),
        "small": ([150.0, 160.0], 100.0),
    }

    def by_id(target_id, _data=None):
        return {"id": target_id, "model": f"vendor.{target_id}"}

    def view_for(target_id, _data=None):
        bed, height = volumes[target_id]
        return {"printer": {"bed_mm": bed, "max_print_height_mm": height},
                "layout": {}, "prime_tower": {}, "orca": {}}

    monkeypatch.setattr(settings, "by_id", by_id)
    monkeypatch.setattr(settings, "view_for", view_for)
    monkeypatch.setattr(color_geometry, "export_color_geometry", lambda *_a, **_kw: (
        {"tool": 1}, {"build_bounds_mm": [[0, 200], [0, 155], [0, 30]],
                       "measure_only": True, "source_sha256": "source-hash"}))
    return volumes


def test_measures_exact_layout_against_heterogeneous_build_volumes(monkeypatch):
    _setup(monkeypatch)
    measured = collect_split_geometry_evidence(
        Path("model.3mf"), {"mode": "per_part", "source_sha256": "source-hash"}, ["large", "small"])
    assert measured["status"] == "measured"
    rows = {(row["plate_id"], row["printer_id"]): row for row in measured["evidence"]}
    assert len(rows) == 4
    assert rows[("1", "large")]["within_build_volume_dimensions"] is True
    assert rows[("1", "small")]["within_build_volume_dimensions"] is False
    assert rows[("1", "large")]["measured_size_mm"] == [200.0, 155.0, 30.0]
    assert rows[("1", "large")]["layout_sha256"]
    assert rows[("1", "large")]["target_config_sha256"]
    assert rows[("1", "large")]["layout_sha256"] == rows[("1", "small")]["layout_sha256"]
    assert rows[("1", "large")]["target_config_sha256"] != rows[("1", "small")]["target_config_sha256"]


def test_real_plate_inventory_and_geometry_on_two_build_volumes(tmp_path, monkeypatch):
    from print_handy.core import source_colors
    from tests.pipeline.test_plate_merge import _source

    source = tmp_path / 'two-plates.3mf'
    _source(source, {'1': (200, 100, 30), '2': (80, 70, 10)}, [['1'], ['2']])
    manifest = jobs_slice.plate_manifest(source)
    inventory = source_colors.inventory(source)
    decisions = {'mode': 'single_color', 'source_sha256': inventory['source_sha256'],
                 'selection': {'slot': 1, 'material': 'PLA', 'color': 'white'}}
    sizes = {'large': [220, 220], 'small': [150, 160]}
    monkeypatch.setattr(settings, 'by_id', lambda target, _data=None: {'id': target, 'model': target})
    monkeypatch.setattr(settings, 'view_for', lambda target, _data=None: {
        'printer': {'bed_mm': sizes[target], 'max_print_height_mm': 100}})

    result = collect_split_geometry_evidence(source, decisions, sizes, expected_layout=manifest)
    assert result['status'] == 'measured', result
    rows = {(r['plate_id'], r['printer_id']): r for r in result['evidence']}
    assert rows['1', 'large']['within_build_volume_dimensions'] is True, rows['1', 'large']['geometry']
    assert rows['1', 'small']['within_build_volume_dimensions'] is False
    assert rows['2', 'small']['within_build_volume_dimensions'] is True
    assert {p['part_key'] for p in rows['2', 'small']['geometry']['parts']} == {'2:1'}


def test_single_plate_never_enters_two_printer_geometry_screen(tmp_path):
    from tests.pipeline.test_plate_merge import _source

    source = tmp_path / 'one-plate.3mf'
    _source(source, {'1': (100, 100, 5)}, [['1']])
    manifest = jobs_slice.plate_manifest(source)
    decision = {'mode': 'per_part', 'source_sha256': manifest['source_sha256']}
    assert collect_split_geometry_evidence(source, decision, ['large', 'small']) == {
        'status': 'refused', 'reason': 'multiple_plates_required',
    }


def test_refuses_wrong_or_stale_layout_before_geometry_measurement(monkeypatch):
    _setup(monkeypatch)
    called = []
    monkeypatch.setattr(color_geometry, "export_color_geometry",
                        lambda *_a, **_kw: called.append(True))
    stale = {"source_sha256": "old-hash", "plates": MANIFEST["plates"]}
    result = collect_split_geometry_evidence(
        Path("model.3mf"), {"mode": "per_part", "source_sha256": "source-hash"}, ["large", "small"],
        expected_layout=stale)
    assert result == {"status": "refused", "reason": "layout_mismatch"}
    wrong = {"source_sha256": "source-hash", "plates": [{"id": 1, "object_ids": [99]}]}
    result = collect_split_geometry_evidence(
        Path("model.3mf"), {"mode": "per_part", "source_sha256": "source-hash"}, ["large", "small"],
        expected_layout=wrong)
    assert result == {"status": "refused", "reason": "layout_mismatch"}
    assert called == []


def test_refuses_missing_geometry_or_build_volume(monkeypatch):
    _setup(monkeypatch)
    monkeypatch.setattr(color_geometry, "export_color_geometry", lambda *_a, **_kw: (None, {}))
    result = collect_split_geometry_evidence(
        Path("model.3mf"), {"mode": "per_part", "source_sha256": "source-hash"}, ["large", "small"])
    assert result["status"] == "refused"

    monkeypatch.setattr(color_geometry, "export_color_geometry", lambda *_a, **_kw: (
        {"tool": 1}, {"build_bounds_mm": [[0, 1], [0, 1], [0, 1]]}))
    original = settings.view_for
    monkeypatch.setattr(settings, "view_for", lambda target, data=None:
                        {"printer": {"bed_mm": [220, 220]}, "layout": {}, "prime_tower": {}, "orca": {}}
                        if target == "large" else original(target, data))
    assert collect_split_geometry_evidence(
        Path("model.3mf"), {"mode": "per_part", "source_sha256": "source-hash"}, ["large", "small"])["status"] == "refused"
