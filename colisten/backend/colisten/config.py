"""Central configuration. Everything is env-overridable so the same code runs
offline (deterministic stubs, no network) and online (real Claude + real TTS)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _root() -> Path:
    return Path(os.environ.get("COLISTEN_HOME", Path.home() / ".colisten"))


@dataclass
class Config:
    home: Path = field(default_factory=_root)

    # --- Models -------------------------------------------------------
    # Slow lane: offline research agent. Quality matters, latency does not.
    research_model: str = os.environ.get("COLISTEN_RESEARCH_MODEL", "claude-opus-5")
    research_effort: str = os.environ.get("COLISTEN_RESEARCH_EFFORT", "high")

    # Fast lane: the live co-listener. Latency is the product.
    chat_model: str = os.environ.get("COLISTEN_CHAT_MODEL", "claude-opus-5")
    chat_effort: str = os.environ.get("COLISTEN_CHAT_EFFORT", "low")

    # Memory extraction runs after the session ends; quality over latency.
    memory_model: str = os.environ.get("COLISTEN_MEMORY_MODEL", "claude-opus-5")
    memory_effort: str = os.environ.get("COLISTEN_MEMORY_EFFORT", "medium")

    # --- Retrieval ----------------------------------------------------
    embed_dim: int = 512
    # How much of the pre-question transcript to always include verbatim.
    recent_window_s: float = 240.0
    # How many older, retrieved segments to add on top of the recent window.
    retrieved_segments: int = 8
    research_notes_in_context: int = 4
    memory_nodes_in_context: int = 6

    # --- Behaviour ----------------------------------------------------
    # Never show the model transcript after the listener's playhead.
    spoiler_guard: bool = True
    # Seconds of audio to rewind when playback resumes after a conversation.
    resume_rewind_s: float = 5.0

    @property
    def db_path(self) -> Path:
        return self.home / "colisten.db"

    @property
    def audio_dir(self) -> Path:
        return self.home / "audio"

    def ensure_dirs(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        self.audio_dir.mkdir(parents=True, exist_ok=True)


CONFIG = Config()
