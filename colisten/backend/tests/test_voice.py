"""Voice emulation must fail closed: no consent, no likeness."""

import pytest

from colisten import voice


@pytest.fixture(autouse=True)
def clean_registry():
    voice.REGISTRY._grants.clear()
    yield
    voice.REGISTRY._grants.clear()


def test_defaults_to_cohost_voice(episode):
    voice_id, _ = voice.resolve_voice(episode)
    assert voice_id == voice.COHOST_VOICE


def test_emulation_refused_without_consent(episode):
    voice_id, reason = voice.resolve_voice(episode, "GUEST")
    assert voice_id == voice.COHOST_VOICE
    assert "consent" in reason


def test_emulation_requires_both_grant_and_per_episode_flag(episode):
    voice.REGISTRY.register(voice.VoiceGrant(
        speaker_name="Prof. Aleks Meier", voice_id="v_meier",
        granted_by="talent@example.com", evidence_url="https://example.invalid/grant",
    ))
    # Grant on file, but the speaker has not enabled it for this episode.
    voice_id, _ = voice.resolve_voice(episode, "GUEST")
    assert voice_id == voice.COHOST_VOICE

    episode.speakers["GUEST"].voice_consent = True
    voice_id, reason = voice.resolve_voice(episode, "GUEST")
    assert voice_id == "v_meier"
    assert "consented" in reason


def test_grant_requires_evidence():
    with pytest.raises(ValueError):
        voice.REGISTRY.register(voice.VoiceGrant(
            speaker_name="X", voice_id="v", granted_by="y", evidence_url="",
        ))


def test_unknown_speaker_falls_back_rather_than_raising(episode):
    voice_id, reason = voice.resolve_voice(episode, "NOBODY")
    assert voice_id == voice.COHOST_VOICE
    assert "unknown" in reason
