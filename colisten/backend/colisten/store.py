"""SQLite persistence for episodes, transcripts, research, sessions and the
listener's memory graph.

One file, no server. The memory graph is small (thousands of nodes per user,
not millions), and keeping it local means recall costs ~1ms and the graph can
ship on-device.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .config import CONFIG
from .embeddings import embed, pack, unpack
from .models import (
    Episode,
    MemoryEdge,
    MemoryNode,
    Provenance,
    ResearchNote,
    Segment,
    Speaker,
    Turn,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS episodes (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    show TEXT,
    published_at TEXT,
    duration_s REAL,
    source_url TEXT,
    audio_url TEXT,
    speakers_json TEXT,
    ingested_at TEXT
);

CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    t_start REAL NOT NULL,
    t_end REAL NOT NULL,
    speaker TEXT,
    text TEXT NOT NULL,
    vec BLOB,
    UNIQUE(episode_id, idx)
);
CREATE INDEX IF NOT EXISTS segments_ep_t ON segments(episode_id, t_start);

CREATE TABLE IF NOT EXISTS research_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    theme TEXT NOT NULL,
    summary TEXT,
    key_claims_json TEXT,
    counterpoints_json TEXT,
    citations_json TEXT,
    first_mentioned_t REAL DEFAULT 0,
    vec BLOB,
    UNIQUE(episode_id, theme)
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    started_at TEXT,
    ended_at TEXT,
    consolidated INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    t_audio REAL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS turns_session ON turns(session_id, id);

CREATE TABLE IF NOT EXISTS nodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    norm_label TEXT NOT NULL,
    summary TEXT,
    interest REAL DEFAULT 0.5,
    stance TEXT DEFAULT 'neutral',
    mentions INTEGER DEFAULT 1,
    first_seen TEXT,
    last_seen TEXT,
    vec BLOB,
    UNIQUE(user_id, norm_label)
);
CREATE INDEX IF NOT EXISTS nodes_user ON nodes(user_id, interest DESC);

CREATE TABLE IF NOT EXISTS edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    src INTEGER NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    dst INTEGER NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    weight REAL DEFAULT 1.0,
    evidence TEXT,
    UNIQUE(user_id, src, dst, kind)
);

CREATE TABLE IF NOT EXISTS provenance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id INTEGER NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    episode_id TEXT,
    session_id TEXT,
    t_audio REAL,
    quote TEXT
);
CREATE INDEX IF NOT EXISTS prov_node ON provenance(node_id);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_label(label: str) -> str:
    """Merge key for graph nodes: case/punctuation/plural insensitive."""
    s = "".join(c if c.isalnum() or c.isspace() else " " for c in label.lower())
    words = [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in s.split()]
    return " ".join(words)


class Store:
    def __init__(self, path: Path | str | None = None):
        CONFIG.ensure_dirs()
        self.path = Path(path) if path else CONFIG.db_path
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA)
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    # ---------------- episodes & transcript ----------------

    def save_episode(self, ep: Episode) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO episodes"
            " (id,title,show,published_at,duration_s,source_url,audio_url,speakers_json,ingested_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (
                ep.id, ep.title, ep.show, ep.published_at, ep.duration_s, ep.source_url, ep.audio_url,
                json.dumps({k: vars(v) for k, v in ep.speakers.items()}), _now(),
            ),
        )
        if ep.segments:
            vecs = embed([s.text for s in ep.segments])
            self.db.executemany(
                "INSERT OR REPLACE INTO segments"
                " (episode_id,idx,t_start,t_end,speaker,text,vec) VALUES (?,?,?,?,?,?,?)",
                [
                    (s.episode_id, s.idx, s.t_start, s.t_end, s.speaker, s.text, pack(v))
                    for s, v in zip(ep.segments, vecs)
                ],
            )
        self.db.commit()

    def get_episode(self, episode_id: str) -> Episode | None:
        row = self.db.execute("SELECT * FROM episodes WHERE id=?", (episode_id,)).fetchone()
        if not row:
            return None
        speakers = {
            k: Speaker(**v) for k, v in json.loads(row["speakers_json"] or "{}").items()
        }
        segs = [
            Segment(
                episode_id=r["episode_id"], idx=r["idx"], t_start=r["t_start"],
                t_end=r["t_end"], speaker=r["speaker"], text=r["text"],
            )
            for r in self.db.execute(
                "SELECT * FROM segments WHERE episode_id=? ORDER BY idx", (episode_id,)
            )
        ]
        return Episode(
            id=row["id"], title=row["title"], show=row["show"] or "",
            published_at=row["published_at"] or "", duration_s=row["duration_s"] or 0.0,
            source_url=row["source_url"] or "", audio_url=row["audio_url"] or "",
            speakers=speakers, segments=segs,
        )

    def list_episodes(self) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT id,title,show,duration_s,published_at FROM episodes ORDER BY ingested_at DESC"
        )]

    def segment_vectors(self, episode_id: str, before_t: float | None = None):
        q = "SELECT idx,t_start,t_end,speaker,text,vec FROM segments WHERE episode_id=?"
        args: list = [episode_id]
        if before_t is not None:
            q += " AND t_start <= ?"
            args.append(before_t)
        for r in self.db.execute(q + " ORDER BY idx", args):
            yield (
                Segment(episode_id, r["idx"], r["t_start"], r["t_end"], r["speaker"], r["text"]),
                unpack(r["vec"]) if r["vec"] else [],
            )

    # ---------------- research notes ----------------

    def save_notes(self, notes: list[ResearchNote]) -> None:
        if not notes:
            return
        vecs = embed([f"{n.theme}. {n.summary}" for n in notes])
        self.db.executemany(
            "INSERT OR REPLACE INTO research_notes"
            " (episode_id,theme,summary,key_claims_json,counterpoints_json,citations_json,"
            "  first_mentioned_t,vec) VALUES (?,?,?,?,?,?,?,?)",
            [
                (n.episode_id, n.theme, n.summary, json.dumps(n.key_claims),
                 json.dumps(n.counterpoints), json.dumps(n.citations),
                 n.first_mentioned_t, pack(v))
                for n, v in zip(notes, vecs)
            ],
        )
        self.db.commit()

    def get_notes(self, episode_id: str, before_t: float | None = None):
        q = "SELECT * FROM research_notes WHERE episode_id=?"
        args: list = [episode_id]
        if before_t is not None:
            q += " AND first_mentioned_t <= ?"
            args.append(before_t)
        out = []
        for r in self.db.execute(q, args):
            note = ResearchNote(
                id=r["id"], episode_id=r["episode_id"], theme=r["theme"],
                summary=r["summary"] or "",
                key_claims=json.loads(r["key_claims_json"] or "[]"),
                counterpoints=json.loads(r["counterpoints_json"] or "[]"),
                citations=json.loads(r["citations_json"] or "[]"),
                first_mentioned_t=r["first_mentioned_t"] or 0.0,
            )
            out.append((note, unpack(r["vec"]) if r["vec"] else []))
        return out

    # ---------------- sessions & turns ----------------

    def start_session(self, session_id: str, episode_id: str, user_id: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO sessions (id,episode_id,user_id,started_at) VALUES (?,?,?,?)",
            (session_id, episode_id, user_id, _now()),
        )
        self.db.commit()

    def end_session(self, session_id: str) -> None:
        self.db.execute("UPDATE sessions SET ended_at=? WHERE id=?", (_now(), session_id))
        self.db.commit()

    def mark_consolidated(self, session_id: str) -> None:
        self.db.execute("UPDATE sessions SET consolidated=1 WHERE id=?", (session_id,))
        self.db.commit()

    def get_session(self, session_id: str) -> dict | None:
        r = self.db.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        return dict(r) if r else None

    def add_turn(self, turn: Turn) -> int:
        cur = self.db.execute(
            "INSERT INTO turns (session_id,t_audio,role,text,created_at) VALUES (?,?,?,?,?)",
            (turn.session_id, turn.t_audio, turn.role, turn.text, _now()),
        )
        self.db.commit()
        return int(cur.lastrowid)

    def get_turns(self, session_id: str, limit: int | None = None) -> list[Turn]:
        rows = list(self.db.execute(
            "SELECT * FROM turns WHERE session_id=? ORDER BY id", (session_id,)
        ))
        if limit:
            rows = rows[-limit:]
        return [
            Turn(id=r["id"], session_id=r["session_id"], t_audio=r["t_audio"],
                 role=r["role"], text=r["text"])
            for r in rows
        ]

    def sessions_for_user(self, user_id: str) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM sessions WHERE user_id=? ORDER BY started_at", (user_id,)
        )]

    # ---------------- memory graph ----------------

    def upsert_node(self, node: MemoryNode) -> int:
        norm = normalize_label(node.label)
        existing = self.db.execute(
            "SELECT * FROM nodes WHERE user_id=? AND norm_label=?", (node.user_id, norm)
        ).fetchone()
        if existing:
            # Reinforce rather than overwrite: interest compounds toward 1.
            interest = min(1.0, existing["interest"] + 0.15 * (1.0 - existing["interest"]))
            stance = node.stance if node.stance != "neutral" else existing["stance"]
            summary = node.summary or existing["summary"]
            self.db.execute(
                "UPDATE nodes SET interest=?,stance=?,summary=?,mentions=mentions+1,last_seen=?"
                " WHERE id=?",
                (interest, stance, summary, _now(), existing["id"]),
            )
            self.db.commit()
            return int(existing["id"])

        vec = embed([f"{node.label}. {node.summary}"])[0]
        cur = self.db.execute(
            "INSERT INTO nodes (user_id,kind,label,norm_label,summary,interest,stance,"
            " mentions,first_seen,last_seen,vec) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (node.user_id, node.kind, node.label, norm, node.summary, node.interest,
             node.stance, 1, _now(), _now(), pack(vec)),
        )
        self.db.commit()
        return int(cur.lastrowid)

    def add_edge(self, edge: MemoryEdge) -> None:
        if edge.src == edge.dst:
            return
        self.db.execute(
            "INSERT INTO edges (user_id,src,dst,kind,weight,evidence) VALUES (?,?,?,?,?,?)"
            " ON CONFLICT(user_id,src,dst,kind) DO UPDATE SET weight=weight+excluded.weight",
            (edge.user_id, edge.src, edge.dst, edge.kind, edge.weight, edge.evidence),
        )
        self.db.commit()

    def add_provenance(self, p: Provenance) -> None:
        self.db.execute(
            "INSERT INTO provenance (node_id,episode_id,session_id,t_audio,quote)"
            " VALUES (?,?,?,?,?)",
            (p.node_id, p.episode_id, p.session_id, p.t_audio, p.quote),
        )
        self.db.commit()

    def node_vectors(self, user_id: str):
        for r in self.db.execute("SELECT * FROM nodes WHERE user_id=?", (user_id,)):
            yield self._node(r), unpack(r["vec"]) if r["vec"] else []

    def get_node(self, node_id: int) -> MemoryNode | None:
        r = self.db.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
        return self._node(r) if r else None

    def provenance_for(self, node_id: int, limit: int = 3) -> list[Provenance]:
        return [
            Provenance(node_id=r["node_id"], episode_id=r["episode_id"],
                       session_id=r["session_id"], t_audio=r["t_audio"], quote=r["quote"])
            for r in self.db.execute(
                "SELECT * FROM provenance WHERE node_id=? ORDER BY id DESC LIMIT ?",
                (node_id, limit),
            )
        ]

    def graph(self, user_id: str, min_interest: float = 0.0) -> dict:
        nodes = [
            self._node(r) for r in self.db.execute(
                "SELECT * FROM nodes WHERE user_id=? AND interest>=? ORDER BY interest DESC",
                (user_id, min_interest),
            )
        ]
        ids = {n.id for n in nodes}
        edges = [
            MemoryEdge(id=r["id"], user_id=r["user_id"], src=r["src"], dst=r["dst"],
                       kind=r["kind"], weight=r["weight"], evidence=r["evidence"] or "")
            for r in self.db.execute("SELECT * FROM edges WHERE user_id=?", (user_id,))
            if r["src"] in ids and r["dst"] in ids
        ]
        return {"nodes": nodes, "edges": edges}

    def episodes_for_node(self, node_id: int) -> list[str]:
        return [r["episode_id"] for r in self.db.execute(
            "SELECT DISTINCT episode_id FROM provenance WHERE node_id=?", (node_id,)
        )]

    @staticmethod
    def _node(r: sqlite3.Row) -> MemoryNode:
        return MemoryNode(
            id=r["id"], user_id=r["user_id"], kind=r["kind"], label=r["label"],
            summary=r["summary"] or "", interest=r["interest"], stance=r["stance"],
            mentions=r["mentions"], first_seen=r["first_seen"] or "",
            last_seen=r["last_seen"] or "",
        )
