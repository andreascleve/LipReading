"""Command-line driver. Exists so the whole pipeline can be exercised without
the mobile client:

    python -m colisten.cli demo          # full end-to-end walkthrough
    python -m colisten.cli ingest <file>
    python -m colisten.cli ask <episode> "question" --at 8:20
    python -m colisten.cli graph
"""

from __future__ import annotations

import argparse
import logging
import sys
import uuid
from pathlib import Path

from . import colistener, llm, memory, voice
from .ingest import from_fixture, ingest
from .store import Store

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "optimal_tariffs.json"


def parse_time(text: str) -> float:
    if ":" in text:
        m, s = text.split(":", 1)
        return int(m) * 60 + float(s)
    return float(text)


def fmt_time(t: float) -> str:
    m, s = divmod(int(t), 60)
    return f"{m:02d}:{s:02d}"


def _banner(store: Store) -> None:
    mode = "Claude" if llm.available() else "OFFLINE (extractive fallbacks, no model)"
    print(f"\033[2m[mode: {mode}] [db: {store.path}]\033[0m\n")


def cmd_ingest(args) -> int:
    store = Store(args.db)
    _banner(store)
    episode = from_fixture(args.path)
    ingest(store, episode, research=not args.no_research, themes=args.themes)
    print(f"Ingested {episode.id}: {episode.title}")
    print(f"  {len(episode.segments)} segments, {fmt_time(episode.duration_s)} long")
    for note, _ in store.get_notes(episode.id):
        print(f"  - {note.theme}  (first at {fmt_time(note.first_mentioned_t)})")
    return 0


def cmd_ask(args) -> int:
    store = Store(args.db)
    _banner(store)
    episode = store.get_episode(args.episode)
    if episode is None:
        print(f"Unknown episode {args.episode!r}. Run `ingest` first.", file=sys.stderr)
        return 1

    session_id = args.session or f"s_{uuid.uuid4().hex[:12]}"
    store.start_session(session_id, episode.id, args.user)
    playhead = parse_time(args.at)

    stream, ctx, timing = colistener.ask(
        store, episode, user_id=args.user, session_id=session_id,
        question=args.question, playhead=playhead,
    )
    print(f"\033[1mYou @ {fmt_time(playhead)}:\033[0m {args.question}\n")
    print("\033[1mCo-listener:\033[0m ", end="", flush=True)
    for sentence in colistener.sentence_chunks(stream):
        print(sentence, end=" ", flush=True)
    print(f"\n\n\033[2m{ctx.stats()} | {timing}\033[0m")
    print(f"\033[2msession: {session_id}\033[0m")
    return 0


def cmd_graph(args) -> int:
    store = Store(args.db)
    g = memory.graph_view(store, args.user)
    if not g["nodes"]:
        print("Graph is empty. Have a conversation and end the session first.")
        return 0
    print(f"\033[1m{len(g['nodes'])} nodes, {len(g['edges'])} edges\033[0m\n")
    by_id = {n["id"]: n for n in g["nodes"]}
    for n in sorted(g["nodes"], key=lambda x: -x["live_interest"]):
        bar = "#" * int(n["live_interest"] * 20)
        print(f"  {n['label']}  \033[2m[{n['kind']}/{n['stance']}] "
              f"x{n['mentions']} {bar}\033[0m")
        if n["episodes"]:
            print(f"      \033[2mfrom: {', '.join(n['episodes'])}\033[0m")
    if g["edges"]:
        print()
        for e in g["edges"]:
            src, dst = by_id.get(e["src"]), by_id.get(e["dst"])
            if src and dst:
                print(f"  {src['label']} --{e['kind']}--> {dst['label']}")
    return 0


DEMO_QUESTIONS = [
    (280, "Wait, why doesn't the Diamond-Mirrlees result just kill this argument outright?"),
    (450, "He keeps saying Lerner symmetry settles it. Does it actually?"),
    (800, "I don't buy the elasticity point. Isn't that an argument against ever measuring it?"),
]


def cmd_demo(args) -> int:
    store = Store(args.db)
    _banner(store)
    user = args.user

    print("\033[1m=== 1. Ingest + research briefing (slow lane) ===\033[0m")
    episode = from_fixture(FIXTURE)
    ingest(store, episode, research=True, themes=args.themes)
    notes = store.get_notes(episode.id)
    print(f"{episode.title}\n{len(episode.segments)} segments, {len(notes)} research notes:")
    for note, _ in notes:
        print(f"  - {note.theme} \033[2m(unlocks at {fmt_time(note.first_mentioned_t)})\033[0m")

    print("\n\033[1m=== 2. Co-listening (fast lane) ===\033[0m")
    session_id = f"s_{uuid.uuid4().hex[:12]}"
    store.start_session(session_id, episode.id, user)
    tts = voice.NullTTS()
    voice.set_tts(tts)
    voice_id, reason = voice.resolve_voice(episode, args.emulate)
    print(f"\033[2mvoice: {voice_id} ({reason})\033[0m\n")

    for playhead, question in DEMO_QUESTIONS:
        stream, ctx, timing = colistener.ask(
            store, episode, user_id=user, session_id=session_id,
            question=question, playhead=playhead,
        )
        print(f"\033[1m You @ {fmt_time(playhead)}:\033[0m {question}")
        print("\033[1m Co-listener:\033[0m")
        audio_bytes = 0
        for sentence in colistener.sentence_chunks(stream):
            # Each sentence is synthesised as it arrives, so playback would
            # start here rather than after the full reply.
            audio_bytes += len(voice.get_tts().speak(sentence, voice_id))
            print(f"   {sentence}", flush=True)
        print(f"\033[2m   {ctx.stats()}\033[0m")
        print(f"\033[2m   {timing} | ~{audio_bytes // 32000}s of speech\033[0m\n")
        tts.spoken.clear()

    print("\033[1m=== 3. Consolidation (post-session) ===\033[0m")
    store.end_session(session_id)
    result = memory.consolidate(store, session_id)
    print(f"wrote {result['nodes']} nodes, {result['edges']} edges\n")

    print("\033[1m=== 4. The listener's knowledge graph ===\033[0m")
    cmd_graph(args)

    print("\n\033[1m=== 5. Recall on the next episode ===\033[0m")
    session2 = f"s_{uuid.uuid4().hex[:12]}"
    store.start_session(session2, episode.id, user)
    _, ctx2, _ = colistener.ask(
        store, episode, user_id=user, session_id=session2,
        question="Bring me back to the tax analogy - where did we land on it?",
        playhead=700, persist=False,
    )
    if ctx2.memories:
        print("Recalled from past listening:")
        for node, prov in ctx2.memories:
            eps = ", ".join(sorted({p.episode_id for p in prov})) or "-"
            print(f"  - {node.label} \033[2m[{node.stance}] from {eps}\033[0m")
    else:
        print("(nothing recalled)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="colisten")
    parser.add_argument("--db", default=None, help="SQLite path (default ~/.colisten)")
    parser.add_argument("--user", default="u_demo")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ingest"); p.set_defaults(fn=cmd_ingest)
    p.add_argument("path", nargs="?", default=str(FIXTURE))
    p.add_argument("--themes", type=int, default=6)
    p.add_argument("--no-research", action="store_true")

    p = sub.add_parser("ask"); p.set_defaults(fn=cmd_ask)
    p.add_argument("episode"); p.add_argument("question")
    p.add_argument("--at", default="0:00"); p.add_argument("--session", default=None)

    p = sub.add_parser("graph"); p.set_defaults(fn=cmd_graph)

    p = sub.add_parser("demo"); p.set_defaults(fn=cmd_demo)
    p.add_argument("--themes", type=int, default=6)
    p.add_argument("--emulate", default=None, help="speaker key to emulate (consent-gated)")

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="\033[2m%(levelname)s %(name)s: %(message)s\033[0m",
    )
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
