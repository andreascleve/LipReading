"""Domain types. Plain dataclasses so they serialise cleanly to the API layer."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Speaker:
    key: str
    name: str
    role: str = "guest"
    affiliation: str = ""
    # Voice emulation is opt-in per speaker; see voice.py.
    voice_consent: bool = False
    voice_id: str | None = None


@dataclass
class Segment:
    episode_id: str
    idx: int
    t_start: float
    t_end: float
    speaker: str
    text: str

    def cite(self) -> str:
        m, s = divmod(int(self.t_start), 60)
        return f"[{m:02d}:{s:02d} {self.speaker}]"


@dataclass
class Episode:
    id: str
    title: str
    show: str = ""
    published_at: str = ""
    duration_s: float = 0.0
    source_url: str = ""
    speakers: dict[str, Speaker] = field(default_factory=dict)
    segments: list[Segment] = field(default_factory=list)

    def upto(self, t: float) -> list[Segment]:
        """Everything said at or before the listener's playhead."""
        return [s for s in self.segments if s.t_start <= t]


@dataclass
class ResearchNote:
    """A pre-computed briefing on one theme of the episode.

    Built by the slow-lane agent at ingest time so the fast lane never has to
    search the web mid-conversation.
    """

    episode_id: str
    theme: str
    summary: str
    key_claims: list[str] = field(default_factory=list)
    counterpoints: list[str] = field(default_factory=list)
    citations: list[dict[str, str]] = field(default_factory=list)
    first_mentioned_t: float = 0.0
    id: int | None = None

    def render(self) -> str:
        out = [f"## {self.theme}", self.summary]
        if self.key_claims:
            out.append("Key claims: " + "; ".join(self.key_claims))
        if self.counterpoints:
            out.append("Counterpoints: " + "; ".join(self.counterpoints))
        if self.citations:
            out.append("Sources: " + "; ".join(c.get("title", c.get("url", "")) for c in self.citations))
        return "\n".join(out)


@dataclass
class Turn:
    session_id: str
    role: str  # "user" | "assistant"
    text: str
    t_audio: float = 0.0
    id: int | None = None


@dataclass
class MemoryNode:
    """A node in the listener's personal knowledge graph.

    This is deliberately *not* a neutral fact store. It records what the
    listener engaged with and where they stood, which is what makes recall
    feel like a friend remembering rather than a search index.
    """

    user_id: str
    kind: str  # concept | claim | person | work | question
    label: str
    summary: str = ""
    # 0..1, decayed over time and reinforced on each revisit.
    interest: float = 0.5
    # agreed | pushed_back | curious | unresolved | neutral
    stance: str = "neutral"
    mentions: int = 1
    first_seen: str = ""
    last_seen: str = ""
    id: int | None = None


@dataclass
class MemoryEdge:
    user_id: str
    src: int
    dst: int
    kind: str  # supports | contradicts | refines | example_of | related_to
    weight: float = 1.0
    evidence: str = ""
    id: int | None = None


@dataclass
class Provenance:
    """Where in the listener's history a memory node came from."""

    node_id: int
    episode_id: str
    session_id: str
    t_audio: float
    quote: str


@dataclass
class RetrievedContext:
    """Everything assembled for one live question, before prompting."""

    episode: Episode
    playhead: float
    recent: list[Segment]
    retrieved: list[Segment]
    notes: list[ResearchNote]
    memories: list[tuple[MemoryNode, list[Provenance]]]
    history: list[Turn]

    def stats(self) -> dict[str, Any]:
        return {
            "recent_segments": len(self.recent),
            "retrieved_segments": len(self.retrieved),
            "research_notes": len(self.notes),
            "memory_nodes": len(self.memories),
            "history_turns": len(self.history),
        }
