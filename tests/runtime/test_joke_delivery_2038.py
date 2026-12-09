"""#2038: one automatic joke per logical notification, a fresh one per print.

Offline replays through the production entry points with a fake chat
transport: the polling ``FamilyListener``, the ``BambuEventSink`` and the
Moonraker ``Listener.on_status``. The real roast engine and the real
status voice selector draw the lines, each with its own state file, so a
key collision shows up as the same line delivered twice.

The roast and status voice keys are replay-stable on purpose: the same
key returns the same line, so a retried post repeats its line instead of
drawing a second one. A key built from the file name alone therefore
hands a reprint of that file, or another printer's print of it, the
previous print's line again.
"""
from __future__ import annotations

from print_handy.core import status_voice
from print_handy.runtime import family_control
from print_handy.runtime import moonraker_event_listener as mel
from .test_family_roasts import FACTS, REMOTE, _drain, _listener, rig, st  # noqa: F401  (pytest fixture)
from .test_print_messages import (  # noqa: F401  (pytest fixtures)
    _claimed_listener, _drive_listener, _fix_finish_text_on_windows, job)

STATUS_VOICE_LIVE = True  # the real selector: a repeated line is the bug under test
_REAL_QUIP = status_voice.quip  # read at import, before any fixture seeds a fake


def _live_voice(monkeypatch, tmp_path):
    """The real status voice selector, on a state file of this test's own."""
    monkeypatch.setattr(status_voice, "quip",
                        lambda stage, **kw: _REAL_QUIP(stage, state_path=tmp_path / "voice.json", **kw))


def _lines(posts):
    """The joke under each terminal post's facts (the text after the blank or single line)."""
    return [text[len(FACTS):].lstrip("\n") for text, _kwargs in posts]


def test_family_reprint_of_one_file_draws_a_fresh_roast(rig, tmp_path):  # noqa: F811
    posts, _sent = rig
    listener = _listener(tmp_path, [st("standby", ""), st("printing"), st("complete"),
                                    st("printing"), st("complete")])
    for _ in range(5):
        listener.poll_once()
    _drain()
    assert [kwargs["ping_kind"] for _text, kwargs in posts] == ["complete", "complete"]
    assert all(text.startswith(FACTS + "\n\n") for text, _kwargs in posts)  # the facts still post
    first, second = _lines(posts)
    assert first and second and first != second


def test_two_printers_finishing_the_same_file_each_get_their_own_roast(rig, tmp_path):  # noqa: F811
    posts, _sent = rig
    for printer_id in ("printer-a", "printer-b"):
        listener = _listener(tmp_path, [st("standby", ""), st("printing"), st("complete")],
                             printer_id=printer_id)
        for _ in range(3):
            listener.poll_once()
    _drain()
    first, second = _lines(posts)
    assert first and second and first != second


def test_bambu_reprint_of_one_file_draws_a_fresh_roast(rig):  # noqa: F811
    posts, _sent = rig
    sink = family_control.BambuEventSink(
        claim_fn=lambda _f: False, printer_id="bambu1",
        start_poster=lambda kind, fn: True, pause_poster=lambda *a: True,
        retirer=lambda fn, headline: 1)
    sink("status", {"status": {"state": "standby", "filename": ""}})
    for _ in range(2):
        sink("status", {"status": {"state": "printing", "filename": REMOTE},
                        "transition": "started"})
        sink("completion", {"status": {"state": "complete", "filename": REMOTE}})
    _drain()
    first, second = _lines(posts)
    assert first and second and first != second


def test_roasts_off_reprint_gets_a_fresh_status_quip(rig, monkeypatch, tmp_path):  # noqa: F811
    posts, sent = rig
    _live_voice(monkeypatch, tmp_path)
    monkeypatch.setitem(mel._config.cfg()["vision"], "roast_enabled", False)
    listener = _listener(tmp_path, [st("standby", ""), st("printing"), st("complete"),
                                    st("printing"), st("complete")])
    for _ in range(5):
        listener.poll_once()
    _drain()
    assert sent == []  # off mode: no roast anywhere
    assert all(text.startswith(FACTS + "\n") for text, _kwargs in posts)
    first, second = _lines(posts)
    assert first and second and first != second


def test_a_reposted_terminal_notice_of_one_print_keeps_its_line(rig):  # noqa: F811
    """The retry contract the fix keeps: one print's key repeats its line."""
    posts, sent = rig
    family_control.post_family_event("complete", REMOTE, printer_id="prusa1", identity="print-1")
    family_control.post_family_event("complete", REMOTE, printer_id="prusa1", identity="print-1")
    family_control.post_family_event("complete", REMOTE, printer_id="prusa1", identity="print-2")
    _drain()
    first, again, other = _lines(posts)
    assert first == again and other != first
    assert len(sent) == 2  # one screen write per print


# The Moonraker listener: cancel roasts and the claimed start's warmup quip.

def _cancel_rig(monkeypatch, tmp_path):
    from print_handy.runtime import klipper_report
    monkeypatch.setattr(mel, "ROAST_STATE", tmp_path / "roast.json")
    monkeypatch.setattr(mel, "NOTIFICATION_STATE", tmp_path / "notifications.json")
    monkeypatch.setattr(klipper_report, "cancelled_by_bot", lambda now=None: True)
    monkeypatch.setattr(mel, "capture_stop", lambda filename, trigger: "")


def _cancel_lines(posted):
    return [text.split("\n\n", 1)[1] for text in posted if text.startswith("Print cancelled")]


def test_moonraker_cancel_of_a_reprint_draws_a_fresh_roast(job, monkeypatch, tmp_path):  # noqa: F811
    _cancel_rig(monkeypatch, tmp_path)
    posted = _drive_listener(monkeypatch, job.hashed,
                             ["standby", "printing", "cancelled", "printing", "cancelled"])
    first, second = _cancel_lines(posted)
    assert first and second and first != second


def test_moonraker_replayed_cancel_posts_once(job, monkeypatch, tmp_path):  # noqa: F811
    """Proof: a replayed status and a restarted listener that first sees the
    ended print post no second cancel, so no second roast."""
    _cancel_rig(monkeypatch, tmp_path)
    posted = _drive_listener(monkeypatch, job.hashed,
                             ["standby", "printing", "cancelled", "cancelled", "standby"])
    restarted = _drive_listener(monkeypatch, job.hashed, ["cancelled", "standby"])
    assert len(_cancel_lines(posted)) == 1 and _cancel_lines(restarted) == []


def test_warmup_quip_of_a_reprint_is_fresh_and_a_replay_edits_once(job, monkeypatch, tmp_path):  # noqa: F811
    from print_handy.runtime import print_next
    _live_voice(monkeypatch, tmp_path)
    monkeypatch.setattr(mel, "generate_roast", lambda *a, **kw: "")
    edits = _claimed_listener(monkeypatch, tmp_path, job, message_id="777", claim_ts=1000)
    _drive_listener(monkeypatch, job.hashed, ["standby", "printing"], claimed=True)
    _drive_listener(monkeypatch, job.hashed, ["standby", "printing"], claimed=True)  # replay
    assert len(edits) == 1
    print_next.record_start_message(job.hashed, "778")
    monkeypatch.setattr(mel, "start_claim_time", lambda name, now=None: 2000)  # the reprint
    _drive_listener(monkeypatch, job.hashed, ["standby", "printing"], claimed=True)
    assert [mid for mid, _text in edits] == ["777", "778"]
    first, second = (text.rsplit("Warmup complete, now printing.", 1)[1] for _mid, text in edits)
    assert first and second and first != second
