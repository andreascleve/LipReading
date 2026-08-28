from colisten.ingest import _parse_duration, segments_from_raw, slugify


def test_fixture_loads_with_speakers_and_ordering(episode):
    assert episode.id == "ep_optimal_tariffs"
    assert set(episode.speakers) == {"HOST", "GUEST"}
    assert episode.segments == sorted(episode.segments, key=lambda s: s.t_start)
    assert all(s.t_end > s.t_start for s in episode.segments)


def test_upto_respects_playhead(episode):
    assert all(s.t_start <= 100 for s in episode.upto(100))
    assert len(episode.upto(100)) < len(episode.segments)


def test_segments_from_raw_fills_end_times():
    segs = segments_from_raw("e1", [
        {"t": 0, "speaker": "A", "text": "one"},
        {"t": 10, "speaker": "B", "text": "two"},
    ])
    assert segs[0].t_end == 10
    assert segs[1].t_end > 10


def test_parse_duration():
    assert _parse_duration("1:02:03") == 3723
    assert _parse_duration("12:30") == 750
    assert _parse_duration("") == 0.0
    assert _parse_duration("garbage") == 0.0


def test_slugify():
    assert slugify("Optimal Tariffs & Taxes!") == "ep_optimal_tariffs_taxes"
