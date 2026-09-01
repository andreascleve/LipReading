from colisten import colistener


def test_ask_persists_both_turns(ingested, store):
    store.start_session("s1", ingested.id, "u1")
    text, ctx, timing = colistener.ask_text(
        store, ingested, user_id="u1", session_id="s1",
        question="What is the optimal tariff?", playhead=200.0,
    )
    assert text
    assert timing["mode"] in ("model", "offline")
    turns = store.get_turns("s1")
    assert [t.role for t in turns] == ["user", "assistant"]


def test_rendered_context_excludes_future_transcript(ingested, store):
    from colisten.retrieval import build_context
    ctx = build_context(store, ingested, "u1", "s1", "retaliation", 200.0)
    rendered = colistener._render_context(ctx)
    assert "Nash equilibrium" not in rendered
    assert "PLAYHEAD: 03:20" in rendered
