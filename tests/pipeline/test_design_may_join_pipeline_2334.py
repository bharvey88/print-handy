"""A joined part the person chose, from the design into the real intake (#2334).

The same run as test_design_options_pipeline_2230.py: the plugin's real handoff
into the real prepared intake with a fake slicer. The union stands in for
OpenSCAD; tests/test_design_may_join_2334.py runs the real one.
"""
from pathlib import Path

from tests import test_design_may_join_2334 as may_join

from . import test_prepared_intake as intake
from .test_design_options_pipeline_2230 import _designed
from .test_design_project_handoff_1204 import _hand_off

env = intake.env
ask_which_parts = intake.ask_which_parts
union = may_join.union


def test_a_chosen_joined_part_becomes_the_projects_part(env, tmp_path, union, ask_which_parts):
    cfg, result = _designed(tmp_path, may_join.CHOSEN)
    adapter, _out, job, _jobs = _hand_off(env, cfg, result, [0, 1, 0, 3])
    assert [(c["design_part"], c["assembly_transform"]["translate_mm"])
            for c in job["project"]["components"]] == [
        ("base plate", [0.0, 0.0, 0.0]), ("inner block + outer block", [60.0, 0.0, 0.0])]
    assert [Path(s["downloaded_file"]).is_file() for s in job["selected_sources"]] == [True, True]
    assert any("Option 2 is used because you chose it." in (m or "") for m in adapter.sent)
    assert adapter.questions[-1]["question"].startswith("Ready to slice")
    assert not env.starts
