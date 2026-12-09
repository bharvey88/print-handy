"""reconcile-launch names its printer, and a removed printer's held start stays reachable (#2036).

A three printer roster takes two uncertain starts, then one of those printers is removed from
the config. Before this, the command acted on the default printer only, so the other roster
printer's lease could not be settled from the command line, and the removed printer's lease
was listed nowhere. Driven through the real command line entry point (model_job main) on the
per-printer state layout. Offline: nothing contacts a printer, and settling never resends.
"""
import json
import tempfile
from pathlib import Path

import pytest

from print_handy import settings
from print_handy.core import launch_state
from print_handy.jobs import cli as jobs_cli

ROSTER = """
discord:
  chat_id: "111"
printers:
  - id: front-ad5x
    model: flashforge.ad5x
    moonraker_url: http://192.0.2.10:7125
  - id: back-ad5x
    model: flashforge.ad5x
    moonraker_url: http://192.0.2.11:7125
  - id: garage-a1
    model: bambulab.a1
    lan_host: 192.0.2.12
    lan_serial: "00M00A000000000"
"""

DEFAULT, REMOVED, OTHER = "front-ad5x", "back-ad5x", "garage-a1"


def load(text):
    with tempfile.TemporaryDirectory() as td:
        path = Path(td, "local.yaml")
        path.write_text(text)
        return settings.load(home=settings.HOME, local=path, environ={})


def without(printer_id):
    """The roster text with one printer's entry taken out, as an operator removes it."""
    lines, skip = [], False
    for line in ROSTER.splitlines():
        if line.startswith("  - id: "):
            skip = line == f"  - id: {printer_id}"
        if not skip:
            lines.append(line)
    return "\n".join(lines) + "\n"


def hold_uncertain(printer_id, remote):
    lease = launch_state.acquire(printer_id, job_json=f"/jobs/{printer_id}/JOB.json", remote=remote)
    lease.submitting()
    lease.uncertain("the printer never confirmed the start")
    launch_state.reset_submitted()  # submitting() sets a process global; do not leak it


@pytest.fixture
def fleet(tmp_path, monkeypatch):
    """Uncertain starts held on back-ad5x and garage-a1, then back-ad5x removed from the roster."""
    monkeypatch.delenv("PRINT_HANDY_LAUNCH_DB", raising=False)
    monkeypatch.setattr(settings, "state_dir", lambda data=None: tmp_path)
    three = load(ROSTER)
    assert [entry["id"] for entry in settings.printers(three)] == [DEFAULT, REMOVED, OTHER]
    monkeypatch.setattr(settings, "current", lambda: three)
    hold_uncertain(REMOVED, "back_bracket.gcode")
    hold_uncertain(OTHER, "garage_hook.gcode.3mf")
    two = load(without(REMOVED))
    assert [entry["id"] for entry in settings.printers(two)] == [DEFAULT, OTHER]
    monkeypatch.setattr(settings, "current", lambda: two)
    return tmp_path


def reconcile(monkeypatch, capsys, *args):
    monkeypatch.setattr("sys.argv", ["model_job", "reconcile-launch", *args])
    jobs_cli.main()
    return capsys.readouterr().out


def held_files(printer_id):
    with launch_state.transaction(printer_id) as con:
        return [row["remote"] for row in con.execute("SELECT remote FROM leases")]


def test_reconcile_launch_settles_the_named_roster_printer_and_leaves_the_others(fleet, monkeypatch, capsys):
    [shown] = json.loads(reconcile(monkeypatch, capsys, "--printer", OTHER))
    assert shown["printer"] == OTHER and shown["phase"] == "uncertain"
    assert "removed_from_roster" not in shown
    assert held_files(OTHER) == ["garage_hook.gcode.3mf"]  # showing changes nothing

    out = reconcile(monkeypatch, capsys, "--printer", OTHER, "--not-started")
    assert out.startswith("LAUNCH RECONCILED ") and "garage_hook.gcode.3mf" in out
    assert held_files(OTHER) == []
    assert held_files(REMOVED) == ["back_bracket.gcode"]

    # Without --printer the command still acts on the default printer, which holds nothing.
    with pytest.raises(SystemExit, match="No launch is pending on this printer"):
        reconcile(monkeypatch, capsys, "--started")
    assert held_files(REMOVED) == ["back_bracket.gcode"]


def test_reconcile_launch_refuses_an_unknown_printer_by_name(fleet, monkeypatch, capsys):
    with pytest.raises(SystemExit, match="no printer with id 'garage-mk4' is configured"):
        reconcile(monkeypatch, capsys, "--printer", "garage-mk4", "--not-started")
    with pytest.raises(SystemExit, match="'garage-mk4'"):
        reconcile(monkeypatch, capsys, "--printer", "garage-mk4")
    assert not (fleet / "printers" / "garage-mk4").exists()  # no database was created for it
    assert held_files(OTHER) == ["garage_hook.gcode.3mf"]
    assert held_files(REMOVED) == ["back_bracket.gcode"]


def test_a_removed_printers_held_start_is_listed_marked_and_settled_by_id(fleet, monkeypatch, capsys):
    # The default listing names it, marked, after the default printer's own (none here).
    [listed] = json.loads(reconcile(monkeypatch, capsys))
    assert listed["printer"] == REMOVED and listed["remote"] == "back_bracket.gcode"
    assert listed["removed_from_roster"] is True
    by_printer = {row["printer"]: row for row in launch_state.pending()}
    assert set(by_printer) == {OTHER, REMOVED}
    assert by_printer[REMOVED]["removed_from_roster"] is True
    assert "removed_from_roster" not in by_printer[OTHER]

    # It blocks no printer still on the roster.
    launch_state.acquire(DEFAULT, remote="front_part.gcode").release()

    [shown] = json.loads(reconcile(monkeypatch, capsys, "--printer", REMOVED))
    assert shown["removed_from_roster"] is True and shown["phase"] == "uncertain"
    assert held_files(REMOVED) == ["back_bracket.gcode"]

    out = reconcile(monkeypatch, capsys, "--printer", REMOVED, "--started")
    assert out.startswith("LAUNCH RECONCILED ") and '"reconciled": "started"' in out
    assert held_files(REMOVED) == []
    assert json.loads(reconcile(monkeypatch, capsys)) == []
    assert held_files(OTHER) == ["garage_hook.gcode.3mf"]


def test_settling_a_removed_printers_launch_that_is_still_running_is_refused(fleet, monkeypatch, capsys):
    """The lease guard is the same for a removed printer: a live launch is never cleared."""
    launch_state.resolve(REMOVED, "not_started")
    running = launch_state.acquire(REMOVED, remote="back_bracket_v2.gcode")  # this process owns it
    try:
        with pytest.raises(SystemExit, match="REFUSED: that launch is still running"):
            reconcile(monkeypatch, capsys, "--printer", REMOVED, "--not-started")
        assert held_files(REMOVED) == ["back_bracket_v2.gcode"]
    finally:
        running.release()


def test_an_uncertain_start_refusal_names_the_printer_in_both_commands(fleet):
    command = "python3 -m print_handy.core.model_job reconcile-launch"
    with pytest.raises(SystemExit) as refused:
        launch_state.acquire(OTHER, remote="garage_hook_v2.gcode.3mf")
    assert (f"run `{command} --printer {OTHER} --started` or `{command} --printer {OTHER} --not-started`. "
            in str(refused.value)), refused.value
    # The default printer is what the command acts on without --printer.
    hold_uncertain(DEFAULT, "front_part.gcode")
    with pytest.raises(SystemExit) as refused:
        launch_state.acquire(DEFAULT, remote="front_part_v2.gcode")
    assert f"run `{command} --started` or `--not-started`. " in str(refused.value), refused.value
