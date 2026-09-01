"""Getting audio and transcripts into the system.

Three sources, one shape. Everything normalises to an ``Episode`` with
timestamped, speaker-attributed segments, because that is the only structure
the rest of the app knows about.

Network-dependent paths (RSS fetch, YouTube, ASR) are deliberately thin
adapters over pluggable backends. They are the parts that need real vendor
choices, and isolating them here means the retrieval, conversation and memory
layers can be developed and tested without any of them.
"""

from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Protocol
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from .models import Episode, Segment, Speaker
from .store import Store

log = logging.getLogger(__name__)

_SLUG = re.compile(r"[^a-z0-9]+")


def slugify(text: str, prefix: str = "ep") -> str:
    return f"{prefix}_{_SLUG.sub('_', text.lower()).strip('_')[:48]}"


# ---------------------------------------------------------------- ASR

class Transcriber(Protocol):
    def transcribe(self, audio_path: Path) -> list[dict]:
        """Return [{t, end, speaker, text}, ...] with diarisation."""
        ...


class NotConfiguredTranscriber:
    def transcribe(self, audio_path: Path) -> list[dict]:
        raise RuntimeError(
            "No ASR backend configured. Install one and call set_transcriber(). "
            "This needs word-level timestamps and speaker diarisation - a "
            "Whisper-class model plus a diariser, or a hosted API that does both."
        )


_transcriber: Transcriber = NotConfiguredTranscriber()


def set_transcriber(t: Transcriber) -> None:
    global _transcriber
    _transcriber = t


def segments_from_raw(episode_id: str, raw: list[dict]) -> list[Segment]:
    """Normalise raw ASR/fixture rows into Segments, filling end times."""
    segs: list[Segment] = []
    for i, row in enumerate(raw):
        t_start = float(row["t"])
        t_end = float(row.get("end", 0) or 0)
        if not t_end:
            nxt = raw[i + 1]["t"] if i + 1 < len(raw) else t_start + max(2.0, len(row["text"]) / 14)
            t_end = float(nxt)
        segs.append(Segment(
            episode_id=episode_id, idx=i, t_start=t_start, t_end=t_end,
            speaker=row.get("speaker", "SPEAKER"), text=row["text"].strip(),
        ))
    return segs


# ---------------------------------------------------------------- sources

def from_fixture(path: Path | str) -> Episode:
    """Load a pre-transcribed episode. Used for the demo and tests."""
    data = json.loads(Path(path).read_text())
    episode_id = data["episode_id"]
    speakers = {
        k: Speaker(key=k, name=v["name"], role=v.get("role", "guest"),
                   affiliation=v.get("affiliation", ""))
        for k, v in data.get("speakers", {}).items()
    }
    return Episode(
        id=episode_id, title=data["title"], show=data.get("show", ""),
        published_at=data.get("published_at", ""),
        duration_s=float(data.get("duration_s", 0)),
        source_url=data.get("source_url", ""),
        audio_url=data.get("audio_url", ""), speakers=speakers,
        segments=segments_from_raw(episode_id, data["segments"]),
    )


def _fetch(url: str, timeout: float = 30.0) -> bytes:
    req = Request(url, headers={"User-Agent": "colisten/0.1"})
    with urlopen(req, timeout=timeout) as resp:  # noqa: S310 - scheme checked below
        return resp.read()


def rss_episodes(feed_url: str) -> list[dict]:
    """List episodes in a podcast feed. Standard RSS + the iTunes extensions."""
    if urlparse(feed_url).scheme not in ("http", "https"):
        raise ValueError("feed URL must be http(s)")
    root = ET.fromstring(_fetch(feed_url))
    ns = {"itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd"}
    show = (root.findtext("./channel/title") or "").strip()

    out = []
    for item in root.findall("./channel/item"):
        enclosure = item.find("enclosure")
        if enclosure is None:
            continue
        duration = item.findtext("itunes:duration", default="", namespaces=ns)
        out.append({
            "title": (item.findtext("title") or "").strip(),
            "show": show,
            "published_at": (item.findtext("pubDate") or "").strip(),
            "audio_url": enclosure.get("url", ""),
            "duration_s": _parse_duration(duration),
            "link": (item.findtext("link") or "").strip(),
        })
    return out


def _parse_duration(text: str) -> float:
    if not text:
        return 0.0
    parts = text.split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return 0.0
    total = 0.0
    for n in nums:
        total = total * 60 + n
    return total


def download_audio(url: str, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = Path(urlparse(url).path).name or "audio.mp3"
    dest = dest_dir / name
    if dest.exists():
        log.info("audio already cached at %s", dest)
        return dest
    dest.write_bytes(_fetch(url, timeout=300.0))
    return dest


def from_audio(audio_path: Path, *, title: str, show: str = "", source_url: str = "") -> Episode:
    """Transcribe a local audio file into an Episode."""
    raw = _transcriber.transcribe(Path(audio_path))
    episode_id = slugify(title)
    segments = segments_from_raw(episode_id, raw)
    speakers = {
        key: Speaker(key=key, name=key.replace("_", " ").title())
        for key in sorted({s.speaker for s in segments})
    }
    return Episode(
        id=episode_id, title=title, show=show, source_url=source_url,
        audio_url=source_url,
        duration_s=segments[-1].t_end if segments else 0.0,
        speakers=speakers, segments=segments,
    )


def from_youtube(url: str, audio_dir: Path) -> Episode:
    """YouTube ingestion via yt-dlp.

    Prefers the published captions when they exist - they are free, instant and
    usually better than ASR on a single-speaker talk - and falls back to
    downloading the audio and transcribing it.
    """
    try:
        import yt_dlp  # type: ignore
    except ImportError as exc:
        raise RuntimeError("YouTube ingestion needs yt-dlp: pip install yt-dlp") from exc

    audio_dir.mkdir(parents=True, exist_ok=True)
    opts = {
        "format": "bestaudio/best",
        "outtmpl": str(audio_dir / "%(id)s.%(ext)s"),
        "quiet": True,
        "noplaylist": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        path = Path(ydl.prepare_filename(info))

    return from_audio(
        path, title=info.get("title", "Untitled"),
        show=info.get("uploader", ""), source_url=url,
    )


# ---------------------------------------------------------------- pipeline

def ingest(store: Store, episode: Episode, *, research: bool = True, themes: int = 6) -> Episode:
    """Persist an episode and, by default, build its research briefing.

    The briefing is the expensive part and it is what makes the live
    conversation fast, so it belongs here rather than at question time.
    """
    store.save_episode(episode)
    log.info("stored %s (%d segments)", episode.id, len(episode.segments))
    if research:
        from .research import build_briefing  # imported late: pulls in the LLM path
        notes = build_briefing(store, episode, k=themes)
        log.info("built %d research notes for %s", len(notes), episode.id)
    return episode
