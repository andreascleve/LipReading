# Co-listen

An LLM that listens to a podcast with you, argues with you about it while it
plays, and remembers what you cared about well enough to bring it up during the
next one.

The unit of the product is not "ask a question about a podcast". It is the
person in the passenger seat who happens to know the field, whose memory of
your last six arguments is the reason talking to them is worth anything.

## What is actually built

| Piece | State |
|---|---|
| Transcript store, hybrid retrieval, spoiler guard | working, tested |
| Research agent (themes → web-grounded briefings) | working; needs credentials for the model path |
| Live co-listener (streaming, sentence-chunked for TTS) | working; needs credentials for the model path |
| Memory graph (extraction, merge, decay, cross-episode recall) | working, tested |
| Voice consent gate | working, tested |
| HTTP API | working |
| Expo client (player, barge-in, graph view) | written, not run — needs `npm install` |
| Audio ingestion (RSS/YouTube) | adapters written, not exercised |
| ASR, TTS, on-device STT | seams defined, no vendor wired in |

Without Claude credentials everything still runs, on extractive fallbacks that
work off the real transcript. They are labelled `[offline: extractive, no
model]` wherever they surface. They exist so the pipeline is testable end to
end; they are not the product.

## Run it

```bash
cd backend
pip install -e ".[dev]"           # add ".[llm,server]" for the model + API paths
python -m colisten.cli demo       # the whole loop, start to finish
python -m pytest tests -q
```

The demo ingests the bundled episode, builds its briefing, asks three questions
at three points in the timeline, consolidates the conversation into a graph, and
then shows that graph being recalled on a later session.

Individual commands:

```bash
python -m colisten.cli ingest                                  # bundled fixture
python -m colisten.cli ask ep_optimal_tariffs "..." --at 8:20
python -m colisten.cli graph
```

API and client:

```bash
uvicorn colisten.api:app --reload      # backend
cd ../mobile && npm install && npm start
```

Set `ANTHROPIC_API_KEY` (or run `ant auth login`) to switch from the extractive
fallbacks to the model.

## Layout

```
backend/colisten/
  ingest.py       sources → Episode (RSS, YouTube, local audio, fixtures)
  research.py     slow lane: themes → web-grounded briefings, at ingest time
  retrieval.py    hybrid BM25 + vector retrieval, and the spoiler guard
  colistener.py   fast lane: one streaming call, sentence-chunked for TTS
  memory.py       session → knowledge graph, with decay and cross-episode recall
  voice.py        TTS, and the consent gate on speaker emulation
  store.py        SQLite: transcripts, research, sessions, graph
mobile/           Expo client: player, barge-in, graph view
docs/ARCHITECTURE.md
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for why it is shaped this way,
the latency budget, and the two open problems that decide whether this ships.
