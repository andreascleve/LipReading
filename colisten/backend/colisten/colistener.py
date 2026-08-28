"""The fast lane: answering a question mid-episode.

Design constraints that shape everything here:

1. **Latency.** The listener is in a car with their thumb on a button. First
   audio has to start well under ~1.2s. So: no web search, no tool loop, no
   second model call. Retrieval is local, the single Claude call streams, and
   TTS starts on the first sentence boundary.
2. **Brevity.** This is spoken, not read. Long answers are unlistenable and
   they also blow the latency budget. The prompt enforces it and
   ``sentence_chunks`` gives the TTS layer something to start on early.
3. **No spoilers.** The model only ever sees transcript up to the playhead.
   A co-listener who knows how the argument ends is not a co-listener.
"""

from __future__ import annotations

import time
from typing import Iterator

from . import llm
from .config import CONFIG
from .models import Episode, RetrievedContext, Turn
from .retrieval import build_context
from .store import Store

SYSTEM = """You are listening to a podcast alongside the user, in real time. \
You are not a search engine and not a narrator - you are the friend in the \
passenger seat who happens to know this field well.

How you behave:
- You have heard exactly what the user has heard, and nothing after it. Never \
reference or hint at anything later in the episode, even if you can infer it.
- Answer in 2-4 spoken sentences. This is being read aloud. No lists, no \
headings, no markdown, no "great question".
- Refer to what was actually said, naturally, the way a person would: "when he \
said the tariff is really monopsony power" - not "at 04:16 the guest states".
- You have real opinions and you can disagree with the speakers, but say when \
something is your read rather than theirs.
- If the user pushed back on a related idea in an earlier episode, bring that \
up - it is the whole point of listening together over time. Do it lightly, \
once, not every turn.
- If you do not know, say so in one sentence and say what would settle it.
- Never invent a citation, a paper, a date, or a name."""


def _render_context(ctx: RetrievedContext) -> str:
    ep = ctx.episode
    speakers = ", ".join(
        f"{k} = {v.name}" + (f" ({v.affiliation})" if v.affiliation else "")
        for k, v in ep.speakers.items()
    )
    m, s = divmod(int(ctx.playhead), 60)

    parts = [
        f"EPISODE: {ep.title}" + (f" - {ep.show}" if ep.show else ""),
        f"SPEAKERS: {speakers}" if speakers else "",
        f"PLAYHEAD: {m:02d}:{s:02d} (the user has heard up to here and no further)",
    ]

    if ctx.memories:
        lines = []
        for node, prov in ctx.memories:
            where = ""
            if prov:
                eps = {p.episode_id for p in prov}
                where = f" (from {', '.join(sorted(eps))})"
            lines.append(
                f"- {node.label} [{node.kind}, stance: {node.stance}, "
                f"revisited {node.mentions}x]{where}: {node.summary}"
            )
        parts.append(
            "WHAT THIS LISTENER ALREADY CARES ABOUT (from earlier episodes - "
            "reference only if genuinely relevant):\n" + "\n".join(lines)
        )

    if ctx.notes:
        parts.append(
            "BACKGROUND RESEARCH (pre-verified before the session; safe to rely on):\n"
            + "\n\n".join(n.render() for n in ctx.notes)
        )

    if ctx.retrieved:
        parts.append(
            "EARLIER IN THIS EPISODE (relevant excerpts):\n"
            + "\n".join(f"{s.cite()} {s.text}" for s in ctx.retrieved)
        )

    if ctx.recent:
        parts.append(
            "JUST NOW (the last few minutes, verbatim):\n"
            + "\n".join(f"{s.cite()} {s.text}" for s in ctx.recent)
        )

    return "\n\n".join(p for p in parts if p)


def _messages(ctx: RetrievedContext, question: str) -> list[dict]:
    msgs: list[dict] = [{"role": "user", "content": _render_context(ctx)}]
    msgs.append({
        "role": "assistant",
        "content": "Got it - I'm listening along. Ask me anything.",
    })
    for turn in ctx.history:
        msgs.append({"role": turn.role, "content": turn.text})
    msgs.append({"role": "user", "content": question})
    return msgs


# Periods that end an abbreviation, not a sentence. Splitting on these sends
# half-clauses to the TTS engine, which sounds broken.
ABBREVIATIONS = {
    "prof", "dr", "mr", "mrs", "ms", "st", "vs", "etc", "eg", "ie", "fig",
    "no", "al", "jr", "sr", "approx", "dept", "est", "inc", "ltd", "co",
    "univ", "ed", "eds", "cf", "pp", "vol", "ch",
}


def _is_sentence_end(buf: str, i: int) -> bool:
    ch = buf[i]
    if ch not in ".?!":
        return False
    if i + 1 >= len(buf) or buf[i + 1] not in " \n":
        return False
    if ch != ".":
        return True
    # Initials and acronyms: "U.S.", "A. Smith" - the letter before is capital.
    if i >= 1 and buf[i - 1].isupper():
        return False
    # A known abbreviation immediately before the period.
    j = i - 1
    while j >= 0 and buf[j].isalpha():
        j -= 1
    if buf[j + 1 : i].lower() in ABBREVIATIONS:
        return False
    # A decimal point, e.g. "0.75".
    if i >= 1 and buf[i - 1].isdigit() and i + 2 < len(buf) and buf[i + 2].isdigit():
        return False
    return True


def sentence_chunks(stream: Iterator[str]) -> Iterator[str]:
    """Re-chunk a token stream into sentences.

    TTS engines need at least a clause to produce natural prosody, but waiting
    for the full response wastes most of the latency budget. Sentences are the
    right unit: speak the first one while the rest is still generating.
    """
    buf = ""
    for piece in stream:
        buf += piece
        while True:
            cut = next((i + 1 for i in range(len(buf)) if _is_sentence_end(buf, i)), -1)
            if cut == -1:
                break
            sentence, buf = buf[:cut].strip(), buf[cut:].lstrip()
            if sentence:
                yield sentence
    if buf.strip():
        yield buf.strip()


def _offline_answer(ctx: RetrievedContext, question: str) -> Iterator[str]:
    """Extractive fallback used when no Claude credentials are configured.

    Grounds an answer in the real transcript and research notes so the pipeline
    can be exercised end to end. It is retrieval with stitching - it does not
    reason, and it is not what ships. It honours the same brevity budget as the
    model path so the shape of the interaction stays honest.
    """
    def clip(text: str, n: int = 220) -> str:
        return text if len(text) <= n else text[: text.rfind(" ", 0, n)] + "..."

    yield "[offline: extractive, no model] "
    if ctx.notes:
        yield clip(ctx.notes[0].summary) + " "
    best = (ctx.retrieved or ctx.recent)[:1]
    for seg in best:
        speaker = ctx.episode.speakers.get(seg.speaker)
        name = speaker.name if speaker else seg.speaker
        yield f"{name}'s line on this was: \"{clip(seg.text, 180)}\" "
    if ctx.memories:
        node, _ = ctx.memories[0]
        yield f"You have circled back to {node.label} before ({node.stance})."


def ask(
    store: Store,
    episode: Episode,
    *,
    user_id: str,
    session_id: str,
    question: str,
    playhead: float,
    persist: bool = True,
) -> tuple[Iterator[str], RetrievedContext, dict]:
    """Answer one question. Returns (text stream, context used, timing)."""
    t0 = time.perf_counter()
    ctx = build_context(store, episode, user_id, session_id, question, playhead)
    t_retrieval = time.perf_counter() - t0
    timing = {"retrieval_s": round(t_retrieval, 4), "mode": "model" if llm.available() else "offline"}

    if persist:
        store.add_turn(Turn(session_id=session_id, role="user", text=question, t_audio=playhead))

    if llm.available():
        raw = llm.stream_text(
            system=SYSTEM,
            messages=_messages(ctx, question),
            model=CONFIG.chat_model,
            effort=CONFIG.chat_effort,
            max_tokens=1024,
        )
    else:
        raw = _offline_answer(ctx, question)

    def collect() -> Iterator[str]:
        first = True
        pieces: list[str] = []
        for piece in raw:
            if first:
                timing["first_token_s"] = round(time.perf_counter() - t0, 4)
                first = False
            pieces.append(piece)
            yield piece
        timing["total_s"] = round(time.perf_counter() - t0, 4)
        if persist:
            store.add_turn(Turn(
                session_id=session_id, role="assistant",
                text="".join(pieces).strip(), t_audio=playhead,
            ))

    return collect(), ctx, timing


def ask_text(store: Store, episode: Episode, **kwargs) -> tuple[str, RetrievedContext, dict]:
    """Non-streaming convenience wrapper."""
    stream, ctx, timing = ask(store, episode, **kwargs)
    return "".join(stream).strip(), ctx, timing
