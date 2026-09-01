# Co-listen

An LLM that listens to a podcast with you, argues with you about it while it
plays, and remembers what you cared about well enough to bring it up during the
next one.

The unit of the product is not "ask a question about a podcast". It is the
person in the passenger seat who happens to know the field, whose memory of
your last six arguments is the reason talking to them is worth anything.

## What is actually built

**Building this from scratch?** [BUILD_BRIEF.md](BUILD_BRIEF.md) is a
self-contained spec you can paste straight into a coding assistant. It is the
authoritative v1 scope; everything below describes this reference
implementation.

| Piece | State |
|---|---|
| Transcript store, retrieval, spoiler guard | working, tested |
| Research agent (themes → web-grounded briefings) | working; needs credentials for the model path |
| Live co-listener (streaming, text) | working; needs credentials for the model path |
| Memory graph (extraction, merge, decay, cross-episode recall) | working, tested |
| HTTP API | working |
| Web client (player, graph view) | written, typechecks; not run against a live backend |
| Audio ingestion (RSS) | adapter written, not exercised |
| ASR / transcription | out of scope — v1 takes episodes that already have a transcript |

v1 is **text only**: you type questions, it answers in text. No speech
synthesis, no speech recognition, no voice cloning.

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
uvicorn colisten.api:app --reload           # backend on :8000
cd ../web && npm install && npm run dev     # frontend on :5173, proxies /api
```

Set `ANTHROPIC_API_KEY` (or run `ant auth login`) to switch from the extractive
fallbacks to the model.

## Layout

```
backend/colisten/
  ingest.py       sources → Episode (RSS, YouTube, local audio, fixtures)
  research.py     slow lane: themes → web-grounded briefings, at ingest time
  retrieval.py    BM25 + vector retrieval, and the spoiler guard
  colistener.py   fast lane: one streaming call
  memory.py       session → knowledge graph, with decay and cross-episode recall
  store.py        SQLite: transcripts, research, sessions, graph
web/              Vite + React client: player, graph view
BUILD_BRIEF.md    paste-able v1 spec
docs/ARCHITECTURE.md
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for why it is shaped this way,
the latency budget, and the two open problems that decide whether this ships.
