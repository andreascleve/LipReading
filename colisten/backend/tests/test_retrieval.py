"""The spoiler guard is the load-bearing invariant here: a co-listener that
knows how the episode ends is not co-listening."""

import pytest

from colisten.config import CONFIG
from colisten.retrieval import build_context, rank_notes, rank_segments


def test_never_retrieves_past_the_playhead(ingested, store):
    playhead = 300.0
    segs = rank_segments(
        store, ingested.id, "retaliation and tariff wars", playhead,
        k=10, exclude_after=playhead,
    )
    assert segs, "expected some retrieval"
    assert all(s.t_start <= playhead for s in segs)


def test_spoiler_guard_hides_later_material(ingested, store):
    """Retaliation is only discussed after 07:45. Asking about it early must
    not surface it."""
    early = rank_segments(store, ingested.id, "Nash equilibrium in tariffs retaliation",
                          120.0, k=10, exclude_after=120.0)
    late = rank_segments(store, ingested.id, "Nash equilibrium in tariffs retaliation",
                         900.0, k=10, exclude_after=900.0)
    assert not any("Nash equilibrium" in s.text for s in early)
    assert any("Nash equilibrium" in s.text for s in late)


def test_research_notes_are_time_gated(ingested, store):
    all_notes = store.get_notes(ingested.id)
    assert all_notes, "fixture should produce notes"
    gated = rank_notes(store, ingested.id, "tariffs", playhead=30.0, k=10)
    assert all(n.first_mentioned_t <= 30.0 for n in gated)
    assert len(gated) < len(all_notes)


def test_retrieval_finds_the_relevant_passage(ingested, store):
    segs = rank_segments(store, ingested.id, "Lerner symmetry export tax",
                         playhead=900.0, k=5, exclude_after=900.0)
    assert any("Lerner symmetry" in s.text for s in segs)


def test_context_window_and_retrieval_do_not_overlap(ingested, store):
    ctx = build_context(store, ingested, "u1", "s1", "optimal tariff formula", 600.0)
    recent_idx = {s.idx for s in ctx.recent}
    retrieved_idx = {s.idx for s in ctx.retrieved}
    assert not (recent_idx & retrieved_idx)
    assert all(s.t_start >= 600.0 - CONFIG.recent_window_s for s in ctx.recent)
