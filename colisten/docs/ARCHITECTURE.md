# Co-listen — architecture

> **Scope note.** This is the full design. The shipped v1 scope is narrower and
> is specified in [BUILD_BRIEF.md](../BUILD_BRIEF.md): text only, no speech
> synthesis or recognition, web rather than native, and transcript-bearing
> sources only. The voice section below is retained as the reasoning to revisit
> if voice comes back later.

## The problem this is actually solving

Listening to a good interview alone is frustrating in a specific way: the
interviewer asks their question, not yours, and when they let something slide
there is nobody to say so. The obvious fix — an AI you can ask questions — is
not the interesting product, because a Q&A box over a transcript is a worse
search engine.

The interesting product is the second half: a co-listener who was there for the
last one. What makes a friend worth listening with is not that they know more
than you, it is that they remember you spent twenty minutes last month refusing
to accept the Diamond-Mirrlees objection, and they bring it up unprompted when
it comes round again.

So the memory graph is not a feature bolted onto a chatbot. It is the product,
and the conversation is how it gets populated.

## The core architectural decision: two speeds

Everything else follows from one constraint. The listener is in a car with a
thumb on a button. If the co-listener takes four seconds to start talking, the
illusion is dead and they stop using it.

That budget cannot absorb a web search, an agent loop, or a second model call.
So the work is split into two lanes that never touch at runtime:

**Slow lane — at ingest, once per episode.** Identify what the episode is
actually arguing about, then research each thread against the live web. High
effort, many minutes, expensive, cached forever. Output: a set of
`ResearchNote`s, each tagged with the timestamp its theme first appears.

**Fast lane — per question, live.** Local retrieval over SQLite, one streaming
Claude call, TTS started at the first sentence boundary. No tools, no search,
no second hop.

```
INGEST (minutes, once)                LIVE (milliseconds, every question)
──────────────────────                ───────────────────────────────────
audio → ASR + diarisation             question + playhead
      → segments + vectors                  ↓
      → theme identification          local retrieval (BM25 + cosine)
      → web research per theme          ├── recent transcript (verbatim)
      → ResearchNotes                   ├── older segments (retrieved)
        (timestamped)                   ├── research notes (pre-built)
                                        └── memory graph (past episodes)
                                              ↓
                                        one streaming call
                                              ↓
                                        sentences → TTS → speaker

                        AFTER (once per session)
                        ────────────────────────
                        conversation → extract nodes/edges
                                     → merge into the graph
```

The research being pre-computed is what makes the answer both fast *and*
better-grounded than a live search could be — it was built with high effort and
no time pressure.

### Latency budget

Target: first audio under 1.2s from end of utterance.

| Stage | Budget | Where it stands |
|---|---|---|
| Endpoint detection (on-device VAD) | 200ms | seam only |
| STT (on-device) | 150ms | seam only |
| Retrieval + prompt assembly | 50ms | **measured: 1.5–3.5ms** |
| Claude first token (low effort, ~4k prompt) | 400ms | needs credentials to measure |
| TTS first chunk | 300ms | seam only |

Retrieval is two orders of magnitude inside its budget, which is the point of
keeping it local. The remaining risk is entirely in the vendor legs.

Three choices protect the model leg: `effort: "low"` on the conversational turn
(quality lives in the pre-built research, not in thinking time), a prompt whose
stable prefix — system prompt, episode context, research notes — sits ahead of
the volatile question so it can be cached across a session, and hard brevity in
the system prompt, because a spoken answer that runs long is both worse UX and
more tokens.

## The spoiler guard

A co-listener who knows how the argument ends is not co-listening. Every
retrieval path is bounded by the playhead:

- transcript segments after `t` are never selected,
- research notes carry `first_mentioned_t` and stay locked until reached,
- the system prompt states the boundary explicitly.

This is enforced in `retrieval.py`, not left to the prompt, and it is the most
directly tested behaviour in the suite. It is also a feature, not just
hygiene — it is what makes the thing feel like it is listening *with* you.

## The memory graph

The design choice that matters: nodes record **the listener's relationship to an
idea**, not the idea.

```
MemoryNode
  label      "Lerner symmetry"        canonical, reusable across episodes
  kind       concept | claim | person | work | question
  stance     agreed | pushed_back | curious | unresolved | neutral
  interest   0..1, decays, reinforced on revisit
  mentions   how many times they came back
  provenance which episode, which timestamp, their exact words
```

`stance` and `provenance` are what let the co-listener say "you pushed back on
this the last time it came up, when Meier was talking about export taxes"
instead of "related: Lerner symmetry". Edges (`contradicts`, `refines`,
`supports`) capture the shape of the argument as *the listener* worked it out.

Three mechanics keep it useful rather than merely large:

- **Merge on normalised label**, so "Optimal Tariffs" and "optimal tariff" are
  one node that gets stronger, not two that get weaker.
- **Reinforcement**, `interest += 0.15 × (1 − interest)` — asymptotic, so
  returning to something repeatedly matters and no single mention dominates.
- **Decay**, 120-day half-life applied at read time. Curiosity you abandoned
  eight months ago should stop crowding out curiosity you have now.

Extraction is deliberately conservative: only what the listener actually engaged
with. The transcript already exists; a graph that also stores everything the
episode covered is just a worse copy of it.

This is also the path out of podcasts. Nothing in the graph is episode-shaped.
Once it is populated, the same recall works over a book, a lecture, or a
standing question the user asks cold — the episode is just where the memory
happened to form.

## Voice, and the thing I did not build by default

The original ask was for the co-listener to emulate the voice of the podcast
guest. I built the seam and gated it, for three reasons that are worth stating
plainly:

1. **Rights.** Cloning an identifiable person's voice without consent is a
   right-of-publicity problem in most US states and a personality-rights problem
   across most of the EU. The exposure sits with the app, not the user.
2. **Vendor terms.** Every major TTS provider requires documented consent for a
   cloned voice, and shipping without it risks the account the product runs on.
3. **It is probably worse UX.** In a car, with the episode ducked rather than
   stopped, two identical voices is genuinely confusing. A distinct co-host
   voice tells you instantly who is talking, and it is the voice the listener
   builds a relationship with across every show.

So the default is one consistent synthetic co-host. `voice.py` supports
emulation, but only for a speaker with a registered grant *and* a per-episode
flag, and it fails closed to the co-host voice rather than raising. There is no
bypass flag; `register_consent` is the only way in. If a show wants its guests
emulated, that is a real feature — it just needs the guest to say yes, which
also makes it a partnership hook rather than a liability.

## Content ingestion — the honest blocker

"Import all the podcasts and audiobooks in the world, like Spotify" is the part
of this with the least engineering risk and the most legal risk.

| Source | Status |
|---|---|
| Open RSS podcasts | Fine. Public feeds are distributed for playback; this is what `rss_episodes` targets. |
| YouTube | Downloading audio violates the ToS. The compliant route is the official API and player embed, which constrains the ducking behaviour. |
| Audiobooks (Audible etc.) | DRM-protected. There is no compliant ingestion path without a publisher deal. |
| Spotify exclusives | Not accessible outside their player. |

The buildable v1 is open RSS podcasts plus YouTube via the official player.
Audiobooks need business development, not code. Worth knowing before the
roadmap assumes them.

A second-order point: transcripts and derived research are cached per episode,
not per user, which is both the right cost structure and the thing that makes
the caching question a licensing conversation rather than a technical one.

## Cost

Per episode, once: theme identification plus ~6 web-grounded research threads at
high effort. Order of a dollar, amortised across everyone who listens to it.

Per question: a few thousand prompt tokens against a cached prefix and a short
completion. Fractions of a cent.

Per session: one extraction pass at medium effort.

The shape is good — the expensive work is per-episode and shared, the per-user
work is cheap. It gets better with scale, which is unusual for this kind of
product.

## What is real, and what is a seam

Real, tested, running: the store, hybrid retrieval, the spoiler guard, context
assembly, the co-listener loop, sentence chunking, memory extraction and merge,
decay, cross-episode recall, the consent gate, the HTTP API, the CLI.

Written but unexercised: the Expo client (never `npm install`ed here), RSS and
YouTube ingestion.

Seams with no vendor behind them: ASR with diarisation, TTS, on-device STT.
These are deliberately thin adapters. They are where the real vendor decisions
live and they were kept out of the core so that everything above could be built
and tested without them.

## The two questions that decide whether this ships

**Does the model leg fit the budget?** Everything local is 30× inside its
target. Whether first-token latency at low effort lands near 400ms with a cached
prefix is measurable in an afternoon with credentials, and it decides whether
this is a conversation or a lookup.

**Does the memory feel like memory?** The graph is correct — right nodes, right
stances, right provenance. Whether recall feels uncanny in a good way or a bad
way is a question about extraction taste and how often the co-listener reaches
for a past episode. The prompt currently says "lightly, once, not every turn",
which is a guess. It needs real sessions over real weeks to tune, and it is the
thing most likely to make or break the product.

Both are answerable early and neither requires building more surface first.
