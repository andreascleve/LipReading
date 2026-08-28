"""Session consolidation: turning a conversation into durable memory.

This runs after the episode ends. It reads what the listener actually asked and
argued about and writes it into a personal knowledge graph.

The crucial design choice: this graph stores the *listener's relationship* to
ideas, not a neutral encyclopedia. A node is not "Lerner symmetry"; it is
"Lerner symmetry - you pushed back on the claim that it settles the incidence
question, twice, across two episodes". That is what makes recall feel like a
friend remembering rather than a search hit, and it is why interest and stance
are first-class columns.

Interest decays. Something you asked about once eight months ago and never
returned to should stop surfacing; something you keep circling should get
easier to reach.
"""

from __future__ import annotations

import logging
import math
from collections import Counter
from datetime import datetime, timezone

from . import llm
from .config import CONFIG
from .embeddings import tokenize
from .models import Episode, MemoryEdge, MemoryNode, Provenance
from .store import Store

log = logging.getLogger(__name__)

NODE_KINDS = ("concept", "claim", "person", "work", "question")
EDGE_KINDS = ("supports", "contradicts", "refines", "example_of", "related_to")
STANCES = ("agreed", "pushed_back", "curious", "unresolved", "neutral")

# Generic nouns that are frequent in any discussion and name nothing. Used
# only by the offline label heuristic.
DISCOURSE_NOUNS = {
    "argument", "result", "point", "question", "thing", "way", "kind",
    "sense", "bit", "lot", "part", "idea", "case", "reason", "version",
}

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "nodes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string"},
                    "kind": {"type": "string", "enum": list(NODE_KINDS)},
                    "summary": {"type": "string"},
                    "stance": {"type": "string", "enum": list(STANCES)},
                    "interest": {"type": "number"},
                    "quote": {"type": "string"},
                },
                "required": ["label", "kind", "summary", "stance", "interest", "quote"],
                "additionalProperties": False,
            },
        },
        "edges": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "src": {"type": "string"},
                    "dst": {"type": "string"},
                    "kind": {"type": "string", "enum": list(EDGE_KINDS)},
                    "evidence": {"type": "string"},
                },
                "required": ["src", "dst", "kind", "evidence"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["nodes", "edges"],
    "additionalProperties": False,
}

EXTRACT_SYSTEM = """You are maintaining one person's intellectual memory across \
everything they listen to.

You are given the conversation they had with their co-listener during an \
episode. Extract what should persist.

Extract only what *this listener* engaged with - what they asked about, \
challenged, got excited by, or left unresolved. Do not extract everything the \
episode covered; the transcript already exists. If they never engaged with it, \
it is not a memory.

For each node:
- label: the canonical name of the idea, short and reusable across episodes \
("Lerner symmetry", "terms-of-trade motive"), not a sentence.
- stance: how *the listener* stood, not the speakers. pushed_back if they \
challenged it, curious if they wanted more, unresolved if the question was \
left hanging, agreed if they endorsed it.
- interest: 0 to 1, how much pull this had for them. Reserve above 0.8 for \
things they returned to or clearly cared about.
- quote: their own words, verbatim, that justify this node.

Edges should capture the structure of the argument as *they* worked it out - \
especially contradicts and refines, which are what make the graph worth \
having later."""


def _decay(interest: float, last_seen: str, half_life_days: float = 120.0) -> float:
    """Exponential decay so stale curiosity stops crowding out live curiosity."""
    try:
        then = datetime.fromisoformat(last_seen)
    except (ValueError, TypeError):
        return interest
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    days = (datetime.now(timezone.utc) - then).total_seconds() / 86400.0
    return interest * math.pow(0.5, max(0.0, days) / half_life_days)


def _offline_extract(turns, episode: Episode) -> dict:
    """Heuristic extraction: label each listener question with the phrase from
    it that carries the most weight in this episode.

    Preferring phrases the episode itself uses repeatedly picks out domain
    terminology ("diamond mirrlees") over incidental wording ("argument
    outright"). Coarse, but grounded in the listener's own words.
    """
    corpus = Counter()
    for seg in episode.segments:
        toks = tokenize(seg.text)
        corpus.update(" ".join(toks[i : i + 2]) for i in range(len(toks) - 1))
        corpus.update(toks)

    def pick_label(toks: list[str]) -> str:
        """Choose the most episode-specific phrase in the listener's question.

        Multi-word phrases that the episode actually uses are the best signal
        ("lerner symmetry"). Failing that, prefer the *rarer* content word:
        domain terminology ("elasticity") occurs less than discourse nouns
        ("argument"), so rarity is a usable proxy for specificity here.
        """
        bigrams = [" ".join(toks[i : i + 2]) for i in range(len(toks) - 1)]
        present = [b for b in bigrams if corpus.get(b, 0) > 0]
        if present:
            return max(present, key=lambda b: corpus[b])
        content = [t for t in toks if t not in DISCOURSE_NOUNS and corpus.get(t, 0) >= 2]
        if content:
            return min(content, key=lambda t: (corpus[t], -len(t)))
        return max(toks, key=len)

    nodes, edges = [], []
    for turn in turns:
        if turn.role != "user":
            continue
        toks = tokenize(turn.text)
        if len(toks) < 2:
            continue
        label = pick_label(toks)
        lowered = turn.text.lower()
        stance = (
            "pushed_back"
            if any(w in lowered for w in ("but ", "isn't", "don't buy", "disagree", "wrong", "why not", "doesn't"))
            else "curious" if turn.text.strip().endswith("?")
            else "neutral"
        )
        nodes.append({
            "label": label, "kind": "concept", "stance": stance, "interest": 0.6,
            "summary": f"Raised while listening to {episode.title}.",
            "quote": turn.text[:300],
        })
    for a, b in zip(nodes, nodes[1:]):
        edges.append({"src": a["label"], "dst": b["label"], "kind": "related_to",
                      "evidence": "raised in the same conversation"})
    return {"nodes": nodes, "edges": edges}


def consolidate(store: Store, session_id: str) -> dict:
    """Fold one session's conversation into the listener's graph."""
    session = store.get_session(session_id)
    if not session:
        raise ValueError(f"unknown session {session_id}")
    if session.get("consolidated"):
        log.info("session %s already consolidated", session_id)
        return {"nodes": 0, "edges": 0, "skipped": True}

    turns = store.get_turns(session_id)
    if not any(t.role == "user" for t in turns):
        store.mark_consolidated(session_id)
        return {"nodes": 0, "edges": 0, "skipped": True}

    episode = store.get_episode(session["episode_id"])
    if episode is None:
        raise ValueError(f"unknown episode {session['episode_id']}")

    if llm.available():
        convo = "\n".join(
            f"{'LISTENER' if t.role == 'user' else 'CO-LISTENER'} "
            f"(at {int(t.t_audio // 60):02d}:{int(t.t_audio % 60):02d}): {t.text}"
            for t in turns
        )
        try:
            extracted = llm.json_call(
                system=EXTRACT_SYSTEM,
                prompt=f"Episode: {episode.title}\n\nConversation:\n{convo}",
                schema=EXTRACT_SCHEMA,
                model=CONFIG.memory_model,
                effort=CONFIG.memory_effort,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("memory extraction failed (%s); using heuristic", exc)
            extracted = _offline_extract(turns, episode)
    else:
        extracted = _offline_extract(turns, episode)

    user_id = session["user_id"]
    label_to_id: dict[str, int] = {}

    for raw in extracted.get("nodes", []):
        node = MemoryNode(
            user_id=user_id,
            kind=raw.get("kind", "concept"),
            label=raw["label"],
            summary=raw.get("summary", ""),
            interest=min(1.0, max(0.0, float(raw.get("interest", 0.5)))),
            stance=raw.get("stance", "neutral"),
        )
        node_id = store.upsert_node(node)
        label_to_id[raw["label"]] = node_id
        quote = raw.get("quote", "")
        t_audio = next(
            (t.t_audio for t in turns if t.role == "user" and quote[:40] in t.text),
            turns[0].t_audio if turns else 0.0,
        )
        store.add_provenance(Provenance(
            node_id=node_id, episode_id=episode.id, session_id=session_id,
            t_audio=t_audio, quote=quote,
        ))

    edge_count = 0
    for raw in extracted.get("edges", []):
        src, dst = label_to_id.get(raw["src"]), label_to_id.get(raw["dst"])
        if src and dst:
            store.add_edge(MemoryEdge(
                user_id=user_id, src=src, dst=dst,
                kind=raw.get("kind", "related_to"), evidence=raw.get("evidence", ""),
            ))
            edge_count += 1

    store.mark_consolidated(session_id)
    return {"nodes": len(label_to_id), "edges": edge_count, "skipped": False}


def graph_view(store: Store, user_id: str, min_interest: float = 0.0) -> dict:
    """Serialisable graph for the client, with decay applied at read time."""
    g = store.graph(user_id)
    nodes = []
    for n in g["nodes"]:
        live = _decay(n.interest, n.last_seen)
        if live < min_interest:
            continue
        nodes.append({
            "id": n.id, "label": n.label, "kind": n.kind, "summary": n.summary,
            "stance": n.stance, "mentions": n.mentions,
            "interest": round(n.interest, 3), "live_interest": round(live, 3),
            "episodes": store.episodes_for_node(n.id) if n.id else [],
            "first_seen": n.first_seen, "last_seen": n.last_seen,
        })
    keep = {n["id"] for n in nodes}
    edges = [
        {"src": e.src, "dst": e.dst, "kind": e.kind,
         "weight": round(e.weight, 2), "evidence": e.evidence}
        for e in g["edges"] if e.src in keep and e.dst in keep
    ]
    return {"nodes": nodes, "edges": edges}
