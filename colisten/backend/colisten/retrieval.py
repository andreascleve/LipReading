"""Hybrid retrieval and context assembly.

Two rankers combined:
  * BM25 over tokens - catches exact terminology ("Lerner symmetry"), which is
    what listeners actually ask about.
  * Cosine over embedding vectors - catches paraphrase.

Everything here runs locally against SQLite. No network call happens between
the listener finishing their question and the first token of the answer; that
is the whole reason the interaction can feel conversational.
"""

from __future__ import annotations

import math
from collections import Counter

from .config import CONFIG
from .embeddings import cosine, embed_one, tokenize
from .models import Episode, MemoryNode, Provenance, ResearchNote, RetrievedContext, Segment
from .store import Store


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = docs
        self.n = len(docs) or 1
        self.avgdl = (sum(len(d) for d in docs) / self.n) if docs else 1.0
        self.tf = [Counter(d) for d in docs]
        df = Counter()
        for d in docs:
            df.update(set(d))
        self.idf = {
            term: math.log(1 + (self.n - c + 0.5) / (c + 0.5)) for term, c in df.items()
        }

    def score(self, query: list[str], i: int) -> float:
        tf, dl, total = self.tf[i], len(self.docs[i]) or 1, 0.0
        for term in query:
            f = tf.get(term, 0)
            if not f:
                continue
            denom = f + self.k1 * (1 - self.b + self.b * dl / self.avgdl)
            total += self.idf.get(term, 0.0) * f * (self.k1 + 1) / denom
        return total

    def scores(self, query: list[str]) -> list[float]:
        return [self.score(query, i) for i in range(len(self.docs))]


def _normalize(xs: list[float]) -> list[float]:
    if not xs:
        return []
    lo, hi = min(xs), max(xs)
    span = hi - lo
    return [0.5] * len(xs) if span < 1e-9 else [(x - lo) / span for x in xs]


def _hybrid(query: str, texts: list[str], vecs: list[list[float]], alpha: float = 0.5):
    """Return indices ranked best-first by a blend of BM25 and cosine."""
    if not texts:
        return []
    qtok = tokenize(query)
    lexical = _normalize(BM25([tokenize(t) for t in texts]).scores(qtok))
    qvec = embed_one(query)
    semantic = _normalize([cosine(qvec, v) if v else 0.0 for v in vecs])
    blended = [alpha * l + (1 - alpha) * s for l, s in zip(lexical, semantic)]
    return sorted(range(len(texts)), key=lambda i: blended[i], reverse=True)


def rank_segments(
    store: Store, episode_id: str, query: str, playhead: float, k: int, exclude_after: float
) -> list[Segment]:
    """Best older segments for the question, excluding anything the listener
    has already got verbatim in the recent window - and, when the spoiler guard
    is on, anything they have not heard yet."""
    limit = playhead if CONFIG.spoiler_guard else None
    pairs = [
        (seg, vec) for seg, vec in store.segment_vectors(episode_id, before_t=limit)
        if seg.t_start < exclude_after
    ]
    if not pairs:
        return []
    order = _hybrid(query, [p[0].text for p in pairs], [p[1] for p in pairs])
    chosen = [pairs[i][0] for i in order[:k]]
    return sorted(chosen, key=lambda s: s.t_start)


def rank_notes(store: Store, episode_id: str, query: str, playhead: float, k: int):
    limit = playhead if CONFIG.spoiler_guard else None
    pairs = store.get_notes(episode_id, before_t=limit)
    if not pairs:
        return []
    order = _hybrid(query, [f"{n.theme}. {n.summary}" for n, _ in pairs], [v for _, v in pairs])
    return [pairs[i][0] for i in order[:k]]


def rank_memories(store: Store, user_id: str, query: str, k: int):
    """Recall from the listener's own graph, biased toward things they showed
    sustained interest in rather than things merely mentioned once."""
    pairs = list(store.node_vectors(user_id))
    if not pairs:
        return []
    order = _hybrid(query, [f"{n.label}. {n.summary}" for n, _ in pairs], [v for _, v in pairs])
    # Re-rank the shortlist by relevance-weighted interest.
    shortlist = [pairs[i][0] for i in order[: k * 3]]
    shortlist.sort(key=lambda n: n.interest * (1 + 0.1 * n.mentions), reverse=True)
    out = []
    for node in shortlist[:k]:
        prov = store.provenance_for(node.id) if node.id else []
        out.append((node, prov))
    return out


def build_context(
    store: Store,
    episode: Episode,
    user_id: str,
    session_id: str,
    query: str,
    playhead: float,
) -> RetrievedContext:
    """Assemble everything the co-listener sees for one question."""
    window_start = max(0.0, playhead - CONFIG.recent_window_s)
    recent = [s for s in episode.segments if window_start <= s.t_start <= playhead]
    # If the listener is only a moment in, the recent window is the whole thing.
    retrieved = rank_segments(
        store, episode.id, query, playhead,
        k=CONFIG.retrieved_segments, exclude_after=window_start,
    )
    notes = rank_notes(store, episode.id, query, playhead, k=CONFIG.research_notes_in_context)
    memories = rank_memories(store, user_id, query, k=CONFIG.memory_nodes_in_context)
    history = store.get_turns(session_id, limit=8)
    return RetrievedContext(
        episode=episode, playhead=playhead, recent=recent, retrieved=retrieved,
        notes=notes, memories=memories, history=history,
    )
