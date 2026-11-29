"""Regression tests for topic retrieval and externally sourced packs."""
import json
import random

import pytest

from print_handy.core import roast
from scripts.import_roast_pack import import_pack


SAMPLE = {
    "id": "external-topic-fixture",
    "family": "external-topic-fixture",
    "text": "Euclid would submit that diagram as evidence of a hostile workplace.",
    "keywords": ["right triangle", "trigonometry"],
    "source": "test fixture",
    "license": "original test fixture",
    "reviewed": True,
    "category": "geometry",
}


def test_tagged_pack_matches_suffix_beyond_display_title(tmp_path):
    pack = tmp_path / "pack.json"
    pack.write_text(json.dumps({"entries": [SAMPLE]}))
    corpus = roast.load_corpus(str(pack))
    ctx = roast.build_context("Extra Long Decorative Educational Model - RightTriangle.stl")
    assert "triangle" not in ctx["title"].lower()
    pools = dict(roast.candidate_pools(ctx, corpus=corpus))
    assert pools["title:external"] == [(SAMPLE["id"], SAMPLE["text"])]
    assert SAMPLE["id"] not in {eid for eid, _ in pools["generic"]}


def test_topic_match_respects_boundaries_and_status(tmp_path):
    pack = tmp_path / "pack.json"
    pack.write_text(json.dumps({"entries": [SAMPLE]}))
    corpus = roast.load_corpus(str(pack))
    for name in ("trigonometryish.stl", "unrelated.stl"):
        pools = dict(roast.candidate_pools(roast.build_context(name), corpus=corpus))
        assert "title:external" not in pools
    ctx = roast.build_context("right_triangle.stl")
    for status in ("failed", "cancelled", "spaghetti"):
        assert "title:external" not in dict(roast.candidate_pools(ctx, status, corpus))


def test_specific_tag_wins_over_single_word(tmp_path):
    pack = tmp_path / "pack.json"
    broad = {**SAMPLE, "id": "broad", "family": "broad",
             "text": "The triangle took one look and filed for a different angle.",
             "keywords": ["triangle"]}
    pack.write_text(json.dumps({"entries": [SAMPLE, broad]}))
    corpus = roast.load_corpus(str(pack))
    pools = dict(roast.candidate_pools(roast.build_context("right_triangle.stl"), corpus=corpus))
    assert pools["title:external"] == [(SAMPLE["id"], SAMPLE["text"])]


def test_title_gets_a_turn_despite_known_facts(tmp_path):
    ctx = roast.build_context("Remote Holder", material="PLA", color="Black")
    state = tmp_path / "state.json"
    rng = random.Random(10)
    for i in range(8):
        assert roast.roast(ctx, key=str(i), state_path=state, rng=rng)
    history = json.loads(state.read_text())["pool_history"]
    assert "title:holder" in history[:4]
    assert "generic" not in history


def test_import_requires_review_and_preserves_provenance(tmp_path):
    source, output = tmp_path / "source.json", tmp_path / "pack.json"
    source.write_text(json.dumps([SAMPLE, SAMPLE, {**SAMPLE, "reviewed": False}]))
    report = import_pack([source], output, minimum=1)
    assert report["accepted"] == 1
    assert report["preflight_rejected"]["not reviewed"] == 1
    row = json.loads(output.read_text())["entries"][0]
    assert row["source"] == SAMPLE["source"] and row["license"] == SAMPLE["license"]
    assert row["keywords"] == SAMPLE["keywords"]
    previous = output.read_text()
    with pytest.raises(ValueError, match="need 1000"):
        import_pack([source], output)
    assert output.read_text() == previous


def test_sharp_tone_preferred_to_dad_at_equal_relevance(tmp_path):
    pack = tmp_path / "tone-pack.json"
    sharp = {**SAMPLE, "tone": "harsh"}
    dad = {**SAMPLE, "id": "dad-tone", "family": "dad-tone",
           "text": "A triangle always has a point, sometimes three.",
           "tone": "dad"}
    pack.write_text(json.dumps({"entries": [sharp, dad]}))
    corpus = roast.load_corpus(str(pack))
    assert corpus["custom_tones"] == {sharp["id"]: "harsh", dad["id"]: "dad"}
    ctx = roast.build_context("trigonometry")
    state = tmp_path / "tone-state.json"
    assert roast.roast(ctx, custom_path=str(pack), state_path=state,
                       rng=random.Random(3)) == sharp["text"]
    assert roast.roast(ctx, custom_path=str(pack), state_path=state,
                       rng=random.Random(3)) == dad["text"]


def test_unknown_tone_is_rejected(tmp_path):
    pack = tmp_path / "bad-tone.json"
    pack.write_text(json.dumps({"entries": [{**SAMPLE, "tone": "unknown"}]}))
    corpus = roast.load_corpus(str(pack))
    assert SAMPLE["id"] not in corpus["families"]


def test_import_duplicate_invalid_first_valid_second(tmp_path):
    source, output = tmp_path / "source.json", tmp_path / "pack.json"
    invalid = {**SAMPLE, "tone": "invalid", "source": "rejected attribution"}
    valid = {**SAMPLE, "tone": "harsh", "source": "accepted attribution"}
    source.write_text(json.dumps([invalid, valid, {**valid, "source": "later duplicate"}]))
    report = import_pack([source], output, minimum=1)
    assert report["accepted"] == 1
    assert json.loads(output.read_text())["entries"][0]["source"] == "accepted attribution"
    assert any("invalid tone" in problem for problem in report["validation_problems"])
    assert any("id is used twice" in problem for problem in report["validation_problems"])


def test_expiry_checked_even_after_corpus_cached(tmp_path, monkeypatch):
    from datetime import date
    pack = tmp_path / "expiring.json"
    pack.write_text(json.dumps([dict(SAMPLE, expires_on="2030-02-03")]))
    monkeypatch.setattr(roast, "utc_today", lambda: date(2030, 2, 2))
    corpus = roast.load_corpus(str(pack))
    ctx = roast.build_context("right triangle")
    assert "title:external" in dict(roast.candidate_pools(ctx, corpus=corpus))
    monkeypatch.setattr(roast, "utc_today", lambda: date(2030, 2, 3))
    assert "title:external" not in dict(roast.candidate_pools(ctx, corpus=corpus))
    assert roast.load_corpus(str(pack)) is corpus


def test_expired_and_invalid_entries_do_not_count_for_import(tmp_path, monkeypatch):
    from datetime import date
    monkeypatch.setattr(roast, "utc_today", lambda: date(2030, 2, 3))
    source, output = tmp_path / "source.json", tmp_path / "pack.json"
    source.write_text(json.dumps([dict(SAMPLE, expires_on="2030-02-03"),
                                  dict(SAMPLE, expires_on="2030-02-30"), SAMPLE]))
    report = import_pack([source], output, minimum=1)
    assert report["accepted"] == 1
    assert report["preflight_rejected"] == {"expired": 1, "invalid expiry": 1}


def test_two_part_preserved(tmp_path):
    text = "Why did the tetrahedron request a lawyer? Its four faces had conflicting testimony."
    pair = dict(SAMPLE, text=text, format="setup_punchline", keywords=["tetrahedron"])
    pack = tmp_path / "pairs.json"
    pack.write_text(json.dumps([pair]))
    ctx = roast.build_context("tetrahedron")
    corpus = roast.load_corpus(str(pack))
    assert pair["id"] in corpus["two_part_ids"]
    pools = dict(roast.candidate_pools(ctx, corpus=corpus))
    state = roast._normalized({}, corpus)
    assert roast._draw("title:external", pools["title:external"], ctx, state,
                       random.Random(1), corpus["blocklist"],
                       two_part_ids=corpus["two_part_ids"]) == (pair["id"], text)
    assert roast.two_part_problem("Missing its payoff.") is not None
    assert roast.two_part_problem("Setup? Payoff. Unwanted third sentence.") is not None


def test_mild_and_harsh_preference(tmp_path):
    sharp = dict(SAMPLE, tone="harsh")
    dad = dict(SAMPLE, id="dad-fixture", family="dad-fixture", tone="dad",
               text="The triangle took a shortcut because it knew all the angles.")
    pack = tmp_path / "intensity.json"
    pack.write_text(json.dumps([sharp, dad]))
    ctx = roast.build_context("trigonometry")
    assert roast.roast(ctx, custom_path=str(pack), intensity="mild",
                       rng=random.Random(3)) == dad["text"]
    assert roast.roast(ctx, custom_path=str(pack), intensity="harsh",
                       rng=random.Random(3)) == sharp["text"]


@pytest.mark.parametrize("topic", ["bed gap","prime tower","nested assembly","color change","support clearance","negative z","disjoint islands","bridge","mac mini","raspberry pi","temperature tower","torture toaster","cali cat","sorting hat","dummy 13"])
def test_new_topics_have_dedicated_completion_and_failure(topic):
    corpus = roast.load_corpus()
    ctx = roast.build_context("Decorative Model " + topic + ".3mf")
    success = dict(roast.candidate_pools(ctx, "completed", corpus))
    failure = dict(roast.candidate_pools(ctx, "failed", corpus))
    assert len(success["title:" + topic]) >= 3
    assert len(failure["failure-title:" + topic]) >= 3
    assert "title:" + topic not in failure
