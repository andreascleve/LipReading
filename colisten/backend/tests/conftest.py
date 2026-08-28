import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from colisten.ingest import from_fixture, ingest  # noqa: E402
from colisten.store import Store  # noqa: E402

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "optimal_tariffs.json"


@pytest.fixture
def episode():
    return from_fixture(FIXTURE)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("COLISTEN_HOME", str(tmp_path))
    s = Store(tmp_path / "test.db")
    yield s
    s.close()


@pytest.fixture
def ingested(store, episode):
    ingest(store, episode, research=True, themes=5)
    return store.get_episode(episode.id)
