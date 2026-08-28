from colisten import memory
from colisten.models import MemoryNode, Turn
from colisten.store import normalize_label


def test_normalize_label_merges_variants():
    assert normalize_label("Optimal Tariffs") == normalize_label("optimal tariff!")


def test_upsert_reinforces_rather_than_duplicates(store):
    a = store.upsert_node(MemoryNode(user_id="u1", kind="concept",
                                     label="Lerner symmetry", interest=0.5))
    b = store.upsert_node(MemoryNode(user_id="u1", kind="concept",
                                     label="lerner symmetry", stance="pushed_back"))
    assert a == b
    node = store.get_node(a)
    assert node.mentions == 2
    assert node.interest > 0.5
    assert node.stance == "pushed_back", "a real stance should overwrite neutral"


def test_consolidate_builds_graph_from_user_turns(ingested, store):
    store.start_session("s1", ingested.id, "u1")
    store.add_turn(Turn(session_id="s1", role="user", t_audio=280.0,
                        text="Why doesn't the Diamond-Mirrlees result kill this?"))
    store.add_turn(Turn(session_id="s1", role="assistant", t_audio=280.0, text="Because..."))
    store.add_turn(Turn(session_id="s1", role="user", t_audio=450.0,
                        text="Does Lerner symmetry actually settle it?"))

    result = memory.consolidate(store, "s1")
    assert result["nodes"] >= 2
    graph = memory.graph_view(store, "u1")
    labels = {n["label"] for n in graph["nodes"]}
    assert any("mirrlees" in l or "lerner" in l for l in labels)


def test_consolidate_is_idempotent(ingested, store):
    store.start_session("s1", ingested.id, "u1")
    store.add_turn(Turn(session_id="s1", role="user", t_audio=1.0,
                        text="What about Lerner symmetry?"))
    first = memory.consolidate(store, "s1")
    second = memory.consolidate(store, "s1")
    assert first["nodes"] >= 1
    assert second["skipped"] is True


def test_interest_decays_over_time():
    fresh = memory._decay(1.0, "2026-08-28T00:00:00+00:00")
    stale = memory._decay(1.0, "2020-01-01T00:00:00+00:00")
    assert stale < fresh
    assert memory._decay(1.0, "not-a-date") == 1.0


def test_memory_recall_crosses_sessions(ingested, store):
    """The whole point: what you argued about in session one should be
    reachable in session two."""
    store.start_session("s1", ingested.id, "u1")
    store.add_turn(Turn(session_id="s1", role="user", t_audio=450.0,
                        text="I don't buy the Lerner symmetry claim."))
    memory.consolidate(store, "s1")

    from colisten.retrieval import rank_memories
    recalled = rank_memories(store, "u1", "export taxes and import tariffs", k=3)
    assert recalled
    node, prov = recalled[0]
    assert prov and prov[0].episode_id == ingested.id
