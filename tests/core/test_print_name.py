"""The one display-name resolver (#2039): readable labels, never identity.

Each row is (title, file name, print number) -> (label, source, original).
The rows cover what reaches a page or a chat today: model page titles,
the printer's hashed upload name, slicer output names, the chat cache
prefix, hash-only and timestamp-only names, other scripts, model
revisions and plate numbers.
"""
import pytest

from print_handy.core import print_name

SHA = "5869735638d19cbd24e19e141476903f94d919f2b4f401dfe5e3b72af8b18965"

CASES = [
    # A recognizable title wins over any file name.
    ("Articulated Dragon v2 - 120mm", f"dragon_plate_1_{SHA}.gcode", None,
     "Articulated Dragon v2 - 120mm · Plate 1", "title", f"dragon_plate_1_{SHA}.gcode"),
    ("Stand", f"Stand_plate_2_{SHA}.gcode", None, "Stand · Plate 2", "title",
     f"Stand_plate_2_{SHA}.gcode"),
    # The printer's upload name: title slug, plate stem, SHA-256.
    (None, f"3mf_print/Remote-Holder_plate_1_{SHA}.gcode", None, "Remote-Holder · Plate 1", "file",
     f"Remote-Holder_plate_1_{SHA}.gcode"),
    (None, f"Bag-Clip_plate_12_{SHA}.gcode.3mf", None, "Bag-Clip · Plate 12", "file",
     f"Bag-Clip_plate_12_{SHA}.gcode.3mf"),
    # Slicer output names: layer, nozzle, material, printer and time go.
    (None, "benchy_0.4n_0.2mm_PLA_MK4S_1h23m.gcode", None, "benchy", "file",
     "benchy_0.4n_0.2mm_PLA_MK4S_1h23m.gcode"),
    (None, "Vase_120mm_PLA_1h2m.gcode", None, "Vase 120mm", "file", "Vase_120mm_PLA_1h2m.gcode"),
    (None, "Cable_clip_2h.gcode", None, "Cable clip 2h", "file", "Cable_clip_2h.gcode"),
    # The chat gateway's cache prefix and a folder never show.
    (None, "doc_0123456789ab_Cable Clip (2).3mf", None, "Cable Clip (2)", "file",
     "doc_0123456789ab_Cable Clip (2).3mf"),
    (None, "/srv/archive/job-1/secret part.stl", None, "secret part", "file", "secret part.stl"),
    (None, "C:\\prints\\vase.3mf", None, "vase", "file", "vase.3mf"),
    # Timestamps go; dimensions, revisions and words stay.
    (None, "2024-11-05T14-30-22_Benchy.gcode", None, "Benchy", "file",
     "2024-11-05T14-30-22_Benchy.gcode"),
    (None, "Gridfinity_2x3_baseplate_v1.2.3mf", None, "Gridfinity 2x3 baseplate v1.2", "file",
     "Gridfinity_2x3_baseplate_v1.2.3mf"),
    (None, "Benchy_v2.1_rev3.gcode", None, "Benchy v2.1 rev3", "file", "Benchy_v2.1_rev3.gcode"),
    (None, "deadbeef_holder.stl", None, "deadbeef holder", "file", "deadbeef_holder.stl"),
    # Other scripts keep every letter.
    (None, f"ドラゴン_plate_2_{SHA}.gcode", None, "ドラゴン · Plate 2", "file",
     f"ドラゴン_plate_2_{SHA}.gcode"),
    (None, "Дракон_v2_120mm_20241105_143022.gcode", None, "Дракон v2 120mm", "file",
     "Дракон_v2_120mm_20241105_143022.gcode"),
    (None, "龍の置物 v2_plate_10.gcode", None, "龍の置物 v2 · Plate 10", "file",
     "龍の置物 v2_plate_10.gcode"),
    # A title's own words that only look like a plate stay words.
    ("Plate 2 organizer", None, None, "Plate 2 organizer", "title", "Plate 2 organizer"),
    ("A/B bracket", None, None, "A/B bracket", "title", "A/B bracket"),
    # Nothing meaningful: a stable neutral label, the plate kept.
    (None, f"{SHA}.gcode", 12, "Print #12", "neutral", f"{SHA}.gcode"),
    (None, "550e8400-e29b-41d4-a716-446655440000.gcode", None, "Untitled print", "neutral",
     "550e8400-e29b-41d4-a716-446655440000.gcode"),
    (None, "1a2b3c4d5e6f.gcode", 3, "Print #3", "neutral", "1a2b3c4d5e6f.gcode"),
    (None, "print_1730817022.gcode", None, "Untitled print", "neutral", "print_1730817022.gcode"),
    (None, "Untitled.3mf", None, "Untitled print", "neutral", "Untitled.3mf"),
    ("plate_1", f"plate_1_{SHA}.gcode", 7, "Print #7 · Plate 1", "neutral", f"plate_1_{SHA}.gcode"),
    (None, f"plate_2_{SHA}.gcode", None, "Untitled print · Plate 2", "neutral",
     f"plate_2_{SHA}.gcode"),
    (None, None, None, "Untitled print", "neutral", ""),
    ("", "", True, "Untitled print", "neutral", ""),
    # Control and direction characters never reach a label.
    ("\u202eevil\u202c\nTitle", None, None, "evil Title", "title", "evil Title"),
]


@pytest.mark.parametrize("title,filename,number,label,source,original", CASES)
def test_resolver_table(title, filename, number, label, source, original):
    name = print_name.resolve(title, filename, print_number=number)
    assert (name.label, name.source, name.original) == (label, source, original)
    assert print_name.label(title, filename, print_number=number) == label


def test_resolver_is_deterministic_and_never_shows_a_hash_or_path():
    for title, filename, number, *_ in CASES:
        first = print_name.resolve(title, filename, print_number=number)
        assert first == print_name.resolve(title, filename, print_number=number)
        assert SHA not in first.label and "/" not in first.label.replace("A/B", "")
        assert "\\" not in first.label and ".gcode" not in first.label
        assert "/" not in first.original.replace("A/B", "")


def test_a_long_name_is_cut_but_keeps_its_plate():
    name = print_name.resolve(None, "x" * 200 + "_plate_3.gcode")
    assert len(name.label) == print_name.MAX_CHARS
    assert name.label.endswith(" · Plate 3")


def test_two_different_files_can_share_one_label():
    """Labels are not unique, which is why nothing may look a print up by its label."""
    other = SHA[::-1]
    first = print_name.resolve(None, f"Stand_plate_1_{SHA}.gcode")
    second = print_name.resolve(None, f"Stand_plate_1_{other}.gcode")
    assert first.label == second.label == "Stand · Plate 1"
    assert first.original != second.original


@pytest.mark.parametrize("raw,inert", [
    ("@everyone look", "@\u200beveryone look"),
    ("ping @here now", "ping @\u200bhere now"),
    ("<@123> and <#456>", "<\u200b@123> and <\u200b#456>"),
    ("[free](http://example.invalid)", "[free]\u200b(http://example.invalid)"),
    ("Mount *bold* _x_", "Mount *bold* _x_"),
    ("a\\nMEDIA:hosts.png", "a\\nMEDIA\u200b:hosts.png"),
])
def test_chat_safe_breaks_mentions_and_masked_links(raw, inert):
    assert print_name.chat_safe(raw) == inert
    assert print_name.chat_safe(inert) == inert


def test_chat_label_resolves_then_makes_the_name_inert():
    assert print_name.chat_label(None, "@everyone_plate_1.gcode") == "@\u200beveryone · Plate 1"
