"""Voice output, and the consent gate on speaker emulation.

Default: a single, distinct co-host voice. The listener should never be
confused about who is talking, and a synthetic voice that is obviously not the
guest is better UX as well as the only defensible default.

Speaker emulation - making the co-listener sound like the guest - is supported
but gated. Cloning a real person's voice without their permission is a
right-of-publicity problem in most jurisdictions, is against the terms of every
major TTS vendor, and will get a consumer app pulled from the App Store. So the
voice of a real speaker is only ever used when that speaker is in the consent
registry with a verifiable grant. There is deliberately no flag that bypasses
this; ``register_consent`` is the only way in.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Iterator, Protocol

from .models import Episode

log = logging.getLogger(__name__)

# The default co-host. Neutral, clearly synthetic, consistent across episodes so
# the listener builds a relationship with one voice.
COHOST_VOICE = "colisten-cohost-v1"


@dataclass
class VoiceGrant:
    speaker_name: str
    voice_id: str
    granted_by: str
    evidence_url: str


class ConsentRegistry:
    """Speakers who have affirmatively licensed their voice."""

    def __init__(self) -> None:
        self._grants: dict[str, VoiceGrant] = {}

    @staticmethod
    def _key(name: str) -> str:
        return name.strip().lower()

    def register(self, grant: VoiceGrant) -> None:
        if not grant.evidence_url:
            raise ValueError("a voice grant requires evidence of consent")
        self._grants[self._key(grant.speaker_name)] = grant
        log.info("registered voice grant for %s", grant.speaker_name)

    def revoke(self, speaker_name: str) -> None:
        self._grants.pop(self._key(speaker_name), None)

    def get(self, speaker_name: str) -> VoiceGrant | None:
        return self._grants.get(self._key(speaker_name))


REGISTRY = ConsentRegistry()


def resolve_voice(episode: Episode, emulate_speaker: str | None = None) -> tuple[str, str]:
    """Pick the voice for a reply. Returns (voice_id, reason).

    Falls back to the co-host voice - never raises - so a missing grant
    degrades the experience instead of breaking playback.
    """
    if not emulate_speaker:
        return COHOST_VOICE, "default co-host voice"

    speaker = episode.speakers.get(emulate_speaker)
    if speaker is None:
        return COHOST_VOICE, f"unknown speaker {emulate_speaker!r}"

    grant = REGISTRY.get(speaker.name)
    if grant is None:
        return COHOST_VOICE, f"no voice consent on file for {speaker.name}"
    if not speaker.voice_consent:
        return COHOST_VOICE, f"{speaker.name} has not enabled emulation for this episode"
    return grant.voice_id, f"consented emulation of {speaker.name}"


class TTS(Protocol):
    def speak(self, text: str, voice_id: str) -> bytes: ...


class NullTTS:
    """Used offline and in tests. Reports what it would have said."""

    def __init__(self) -> None:
        self.spoken: list[tuple[str, str]] = []

    def speak(self, text: str, voice_id: str) -> bytes:
        self.spoken.append((voice_id, text))
        # ~14 characters per second is a reasonable spoken-word rate.
        return b"\x00" * int(len(text) / 14 * 16000 * 2)


_tts: TTS = NullTTS()


def set_tts(engine: TTS) -> None:
    global _tts
    _tts = engine


def get_tts() -> TTS:
    return _tts


def speak_stream(sentences: Iterator[str], voice_id: str) -> Iterator[bytes]:
    """Synthesise sentence by sentence so playback starts on sentence one
    rather than after the whole reply has been generated."""
    engine = _tts
    for sentence in sentences:
        if sentence.strip():
            yield engine.speak(sentence, voice_id)
