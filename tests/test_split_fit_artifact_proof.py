from print_handy import settings
from print_handy.core import printer_state, slice_recipe
from print_handy.gcode.artifact import file_sha256
from print_handy.jobs import slice as jobs_slice
from print_handy.jobs import store as jobs_store
from print_handy.split_geometry_evidence import fit_proof_from_verified_plate_artifact


def _fixture(tmp_path, monkeypatch):
    from tests.pipeline.test_plate_merge import _source

    source = tmp_path / "two-plates.3mf"
    _source(source, {"1": (20, 10, 5), "2": (8, 7, 3)}, [["1"], ["2"]])
    layout = jobs_slice.plate_manifest(source)
    gcode = tmp_path / "plate.gcode"
    gcode.write_text("; offline guarded target artifact\n")
    digest = file_sha256(gcode)
    monkeypatch.setattr(settings, "by_id", lambda target: {"id": target, "model": "vendor.test"})
    monkeypatch.setattr(jobs_store, "_job_adapter", lambda _job: type("Adapter", (), {"key": "vendor.test"})())
    recipe = {"recipe_version": slice_recipe.RECIPE_VERSION,
              "source_sha256": layout["source_sha256"], "printer_model": "vendor.test", "overrides": {}}
    recorded = slice_recipe.record(recipe)
    current = {**recipe}
    monkeypatch.setattr(printer_state, "load", lambda target: {"printer_id": target})
    monkeypatch.setattr(slice_recipe, "slice_recipe", lambda *_args, **_kw: current)
    from print_handy.core.source_colors import inventory
    key = inventory(source)["parts"][0]["key"]
    job = {
        "printer_id": "target-a",
        "gcode_verified": True,
        "slice_recipe": recorded,
        "artifact_binding": {"recipe_version": slice_recipe.RECIPE_VERSION,
                             "recipe_sha256": recorded["sha256"],
                             "gcode_sha256": {"1:single": digest}},
        "derived_plates": [{
            "plate_id": 1, "binding_key": "1:single", "gcode": str(gcode),
            "part_keys": [key], "offline_check": {"offline": True},
            "provenance": {"geometry": {"parts": [{
                "part_key": key, "bounds_mm": [[5, 25], [5, 15], [0, 5]],
            }]}},
        }],
    }
    return source, layout, job, gcode


def _collect(source, layout, job, target="target-a"):
    return fit_proof_from_verified_plate_artifact(
        source, "1", target, job, expected_layout=layout, measured_size_mm=(20, 10, 5))


def test_proves_exact_target_plate_from_hash_bound_guarded_artifact(tmp_path, monkeypatch):
    source, layout, job, _gcode = _fixture(tmp_path, monkeypatch)
    proof = _collect(source, layout, job)
    assert proof is not None
    assert (proof.plate_id, proof.printer_id, proof.measured_size_mm, proof.fits) == (
        "1", "target-a", (20.0, 10.0, 5.0), True)


def test_refuses_wrong_target_and_stale_recipe(tmp_path, monkeypatch):
    source, layout, job, _gcode = _fixture(tmp_path, monkeypatch)
    assert _collect(source, layout, job, target="target-b") is None
    job["slice_recipe"]["recipe"]["printer_model"] = "tampered"
    assert _collect(source, layout, job) is None


def test_refuses_intact_artifact_when_current_recipe_has_changed(tmp_path, monkeypatch):
    source, layout, job, _gcode = _fixture(tmp_path, monkeypatch)
    current = {**job["slice_recipe"]["recipe"], "filament": {"nozzle": {"diameter_mm": 0.6}}}
    monkeypatch.setattr(slice_recipe, "slice_recipe", lambda *_args, **_kw: current)
    assert jobs_store.unverified_artifact(job) is None
    assert _collect(source, layout, job) is None


def test_refuses_changed_artifact_hash(tmp_path, monkeypatch):
    source, layout, job, gcode = _fixture(tmp_path, monkeypatch)
    gcode.write_text("changed after guard\n")
    assert jobs_store.unverified_artifact(job) == 'its G-code changed after it was verified'
    assert _collect(source, layout, job) is None


def test_refuses_stale_source_layout_and_wrong_plate(tmp_path, monkeypatch):
    source, layout, job, _gcode = _fixture(tmp_path, monkeypatch)
    stale = {**layout, "source_sha256": "not-the-current-source"}
    assert fit_proof_from_verified_plate_artifact(
        source, "1", "target-a", job, expected_layout=stale,
        measured_size_mm=(20, 10, 5)) is None
    assert fit_proof_from_verified_plate_artifact(
        source, "missing", "target-a", job, expected_layout=layout,
        measured_size_mm=(20, 10, 5)) is None


def test_refuses_unsupported_or_incomplete_geometry(tmp_path, monkeypatch):
    source, layout, job, _gcode = _fixture(tmp_path, monkeypatch)
    job["derived_plates"][0]["provenance"]["geometry"]["parts"][0]["bounds_mm"] = None
    assert _collect(source, layout, job) is None
