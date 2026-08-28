"""The slow lane: building an episode briefing before (or while) you listen.

This is where the expensive work goes. Identifying what an episode is really
arguing about, then going and reading around each theme, is a high-effort,
web-grounded, multi-minute job. Doing it at ingest time is what lets the live
conversation be a single cheap streaming call.

The output is a set of ResearchNotes tagged with the timestamp at which their
theme first comes up, so the retrieval layer can withhold a note the listener
has not reached yet.
"""

from __future__ import annotations

import logging
import re
from collections import Counter

from . import llm
from .config import CONFIG
from .embeddings import tokenize
from .models import Episode, ResearchNote
from .store import Store

log = logging.getLogger(__name__)

THEME_SCHEMA = {
    "type": "object",
    "properties": {
        "themes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "theme": {"type": "string"},
                    "why_it_matters": {"type": "string"},
                    "research_question": {"type": "string"},
                },
                "required": ["theme", "why_it_matters", "research_question"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["themes"],
    "additionalProperties": False,
}

NOTE_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "key_claims": {"type": "array", "items": {"type": "string"}},
        "counterpoints": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "key_claims", "counterpoints"],
    "additionalProperties": False,
}

THEME_SYSTEM = """You identify the intellectual content of a podcast episode.

Find the substantive threads someone would want a knowledgeable friend briefed \
on - named results, formal arguments, live disagreements, specific empirical \
claims. Not topics ("trade policy") but arguments ("whether the \
Diamond-Mirrlees production efficiency theorem rules out optimal tariffs").

Prefer the threads where the speakers disagree or where the argument is doing \
real work. Skip pleasantries, plugs, and biography unless load-bearing."""

RESEARCH_SYSTEM = """You are briefing a well-informed co-listener before they \
discuss this episode with someone.

Search for the actual literature. Get the attributions right - who proved what, \
in what year, and what the result actually says as opposed to how it is \
popularly summarised. Note where the speakers are on solid ground and where \
they are overreaching or eliding something.

Be concrete and falsifiable. Never invent a paper, an author, or a date. If \
you cannot verify an attribution the speaker made, say that explicitly."""


def _transcript_text(episode: Episode, max_chars: int = 60000) -> str:
    lines = []
    for seg in episode.segments:
        m, s = divmod(int(seg.t_start), 60)
        lines.append(f"[{m:02d}:{s:02d}] {seg.speaker}: {seg.text}")
    text = "\n".join(lines)
    if len(text) > max_chars:
        # Truncating a transcript loses argument; chunk-and-merge instead of
        # silently cutting. Flagged rather than hidden.
        log.warning(
            "transcript is %d chars (> %d); theme extraction sees a prefix only. "
            "Chunked theme extraction is the correct fix for long episodes.",
            len(text), max_chars,
        )
        text = text[:max_chars]
    return text


def _first_mention(episode: Episode, theme: str) -> float:
    """Earliest timestamp where enough of the theme's vocabulary appears."""
    terms = set(tokenize(theme))
    if not terms:
        return 0.0
    best_t, best_hit = None, 0
    for seg in episode.segments:
        hits = len(terms & set(tokenize(seg.text)))
        if hits > best_hit:
            best_hit, best_t = hits, seg.t_start
        # Two matching content terms is a confident first mention.
        if hits >= 2:
            return seg.t_start
    return best_t if best_t is not None else 0.0


# ---------------------------------------------------------------- offline

_PROPER = re.compile(r"\b([A-Z][a-z]{2,}(?:[- ][A-Z][a-z]{2,})*)\b")


def _offline_themes(episode: Episode, k: int) -> list[dict]:
    """Frequency-based keyphrase extraction. A real baseline, not a stand-in
    for the model: it finds what is talked about, not what is argued."""
    all_tokens: list[str] = []
    for seg in episode.segments:
        all_tokens.extend(tokenize(seg.text))

    phrases = Counter()
    for n in (2, 3):
        for i in range(len(all_tokens) - n + 1):
            phrases[" ".join(all_tokens[i : i + n])] += 1

    names = Counter()
    for seg in episode.segments:
        for match in _PROPER.findall(seg.text):
            if len(match) > 4:
                names[match] += 1

    candidates = [(p, c * (1 + 0.4 * p.count(" "))) for p, c in phrases.items() if c >= 2]
    candidates += [(n, c * 1.5) for n, c in names.items() if c >= 2]
    candidates.sort(key=lambda x: x[1], reverse=True)

    chosen: list[str] = []
    for phrase, _ in candidates:
        words = set(phrase.lower().split())
        # Drop near-duplicates of something already chosen.
        if any(len(words & set(c.lower().split())) >= min(2, len(words)) for c in chosen):
            continue
        chosen.append(phrase)
        if len(chosen) >= k:
            break

    return [
        {"theme": c, "why_it_matters": "Recurring thread in this episode.",
         "research_question": f"What is the established position on {c}?"}
        for c in chosen
    ]


def _offline_note(episode: Episode, theme: str) -> ResearchNote:
    """Build a note from what the episode itself says about the theme."""
    terms = set(tokenize(theme))
    scored = []
    for seg in episode.segments:
        overlap = len(terms & set(tokenize(seg.text)))
        if overlap:
            scored.append((overlap, seg))
    scored.sort(key=lambda x: (-x[0], x[1].t_start))
    top = [seg for _, seg in scored[:3]]
    summary = (
        " ".join(s.text for s in top)[:700]
        if top else f"{theme} is discussed in this episode."
    )
    return ResearchNote(
        episode_id=episode.id,
        theme=theme,
        summary=f"[offline: drawn from the transcript, not researched] {summary}",
        key_claims=[s.text[:200] for s in top[:2]],
        counterpoints=[],
        citations=[],
        first_mentioned_t=_first_mention(episode, theme),
    )


# ---------------------------------------------------------------- public

def identify_themes(episode: Episode, k: int = 6) -> list[dict]:
    if not llm.available():
        return _offline_themes(episode, k)
    try:
        result = llm.json_call(
            system=THEME_SYSTEM,
            prompt=(
                f"Episode: {episode.title}\n\n{_transcript_text(episode)}\n\n"
                f"Identify the {k} most substantive threads."
            ),
            schema=THEME_SCHEMA,
            model=CONFIG.research_model,
            effort=CONFIG.research_effort,
        )
        return result.get("themes", [])[:k]
    except Exception as exc:  # noqa: BLE001
        log.warning("theme identification failed (%s); falling back to extraction", exc)
        return _offline_themes(episode, k)


def research_theme(episode: Episode, theme: dict) -> ResearchNote:
    name = theme["theme"]
    if not llm.available():
        return _offline_note(episode, name)

    try:
        prose, citations = llm.research_call(
            system=RESEARCH_SYSTEM,
            prompt=(
                f"Episode: {episode.title}\n"
                f"Thread: {name}\n"
                f"Why it matters here: {theme.get('why_it_matters', '')}\n"
                f"Research question: {theme.get('research_question', '')}\n\n"
                "Research this thread and write a briefing: what the established "
                "results actually are, who established them, where the speakers "
                "are right, and where a knowledgeable listener would push back."
            ),
            model=CONFIG.research_model,
            effort=CONFIG.research_effort,
        )
        structured = llm.json_call(
            system="You restructure a research briefing into fields. Change no facts.",
            prompt=(
                f"Briefing on '{name}':\n\n{prose}\n\n"
                "Return a 3-5 sentence summary, the key claims, and the "
                "counterpoints a knowledgeable listener would raise."
            ),
            schema=NOTE_SCHEMA,
            model=CONFIG.research_model,
            effort="low",
        )
        return ResearchNote(
            episode_id=episode.id,
            theme=name,
            summary=structured["summary"],
            key_claims=structured.get("key_claims", []),
            counterpoints=structured.get("counterpoints", []),
            citations=citations,
            first_mentioned_t=_first_mention(episode, name),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("research failed for %r (%s); using transcript-only note", name, exc)
        return _offline_note(episode, name)


def build_briefing(store: Store, episode: Episode, k: int = 6) -> list[ResearchNote]:
    """Identify themes and research each one. Idempotent per (episode, theme)."""
    themes = identify_themes(episode, k=k)
    log.info("episode %s: %d themes", episode.id, len(themes))
    notes = [research_theme(episode, t) for t in themes]
    store.save_notes(notes)
    return notes
