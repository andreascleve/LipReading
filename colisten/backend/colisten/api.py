"""HTTP API for the mobile client.

The one endpoint that matters is POST /ask, which streams. Everything else is
CRUD around it.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from . import colistener, memory, voice
from .config import CONFIG
from .ingest import from_fixture, ingest
from .store import Store

app = FastAPI(title="Co-listen", version="0.1.0")
store = Store()


class AskRequest(BaseModel):
    episode_id: str
    user_id: str
    session_id: str
    question: str
    playhead: float
    emulate_speaker: str | None = None


class SessionRequest(BaseModel):
    episode_id: str
    user_id: str


@app.get("/health")
def health() -> dict:
    from . import llm
    return {"ok": True, "mode": "model" if llm.available() else "offline"}


@app.get("/episodes")
def list_episodes() -> list[dict]:
    return store.list_episodes()


@app.get("/episodes/{episode_id}")
def get_episode(episode_id: str) -> dict:
    ep = store.get_episode(episode_id)
    if ep is None:
        raise HTTPException(404, "unknown episode")
    return {
        "id": ep.id, "title": ep.title, "show": ep.show,
        "duration_s": ep.duration_s,
        "speakers": {k: vars(v) for k, v in ep.speakers.items()},
        "segments": [
            {"t": s.t_start, "end": s.t_end, "speaker": s.speaker, "text": s.text}
            for s in ep.segments
        ],
    }


@app.post("/episodes/fixture")
def ingest_fixture(path: str, research: bool = True) -> dict:
    p = Path(path)
    if not p.exists():
        raise HTTPException(400, f"no such fixture: {path}")
    ep = ingest(store, from_fixture(p), research=research)
    return {"episode_id": ep.id, "segments": len(ep.segments)}


@app.post("/sessions")
def create_session(req: SessionRequest) -> dict:
    if store.get_episode(req.episode_id) is None:
        raise HTTPException(404, "unknown episode")
    session_id = f"s_{uuid.uuid4().hex[:12]}"
    store.start_session(session_id, req.episode_id, req.user_id)
    return {"session_id": session_id}


@app.post("/ask")
def ask(req: AskRequest) -> StreamingResponse:
    """Stream an answer as newline-delimited JSON.

    Each line is one event: `meta` first (so the client can show retrieval
    provenance immediately), then `sentence` events the client can hand
    straight to TTS, then `done`.
    """
    episode = store.get_episode(req.episode_id)
    if episode is None:
        raise HTTPException(404, "unknown episode")

    voice_id, reason = voice.resolve_voice(episode, req.emulate_speaker)
    stream, ctx, timing = colistener.ask(
        store, episode,
        user_id=req.user_id, session_id=req.session_id,
        question=req.question, playhead=req.playhead,
    )

    def events():
        yield json.dumps({
            "type": "meta", "voice_id": voice_id, "voice_reason": reason,
            "context": ctx.stats(),
            "sources": [
                {"t": s.t_start, "speaker": s.speaker, "text": s.text[:160]}
                for s in ctx.retrieved
            ],
            "recalled": [
                {"label": n.label, "stance": n.stance, "episodes": [p.episode_id for p in prov]}
                for n, prov in ctx.memories
            ],
        }) + "\n"
        for sentence in colistener.sentence_chunks(stream):
            yield json.dumps({"type": "sentence", "text": sentence}) + "\n"
        yield json.dumps({
            "type": "done", "timing": timing,
            "resume_at": max(0.0, req.playhead - CONFIG.resume_rewind_s),
        }) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")


@app.post("/sessions/{session_id}/end")
def end_session(session_id: str) -> dict:
    if store.get_session(session_id) is None:
        raise HTTPException(404, "unknown session")
    store.end_session(session_id)
    return memory.consolidate(store, session_id)


@app.get("/graph/{user_id}")
def graph(user_id: str, min_interest: float = 0.0) -> dict:
    return memory.graph_view(store, user_id, min_interest=min_interest)
