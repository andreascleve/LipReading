from colisten import colistener


def test_sentence_chunks_splits_on_sentences():
    out = list(colistener.sentence_chunks(iter(["Hello there. ", "How are you? Fine!"])))
    assert out == ["Hello there.", "How are you?", "Fine!"]


def test_sentence_chunks_does_not_split_abbreviations():
    stream = iter(['Prof. Meier said the U.S. tariff was 0.75 percent. Then he stopped.'])
    out = list(colistener.sentence_chunks(stream))
    assert out == [
        "Prof. Meier said the U.S. tariff was 0.75 percent.",
        "Then he stopped.",
    ]


def test_sentence_chunks_handles_split_tokens():
    """Tokens arrive mid-word from the model; chunking must not depend on
    where the stream happens to break."""
    out = list(colistener.sentence_chunks(iter(["One two", " three. Fo", "ur five."])))
    assert out == ["One two three.", "Four five."]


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
