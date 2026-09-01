# Build brief: Co-listen (v1)

> Paste this whole file into your coding assistant as the spec. It is
> self-contained — you do not need any other document to build v1.

---

## 1. What we are building

An app you open while a podcast plays. At any moment you type a question about
what you just heard, and an LLM that has been "listening along" answers — in
text — grounded in the transcript up to that exact second, plus research it did
on the episode beforehand.

When you end the session, it extracts what **you** engaged with into a personal
knowledge graph. Next episode, that graph gets recalled, so it can say *"you
pushed back on this last time"*.

**The thesis, and the thing not to lose while simplifying:** a Q&A box over a
transcript is a worse search engine and nobody wants it. What makes a person
worth listening with is that they remember your last six arguments. The memory
graph is the product; the conversation is how it gets populated.

---

## 2. Hard scope

### Build this

1. Ingest an episode: audio URL + timestamped transcript → SQLite.
2. Pre-build a research briefing for the episode (one pass, web-grounded).
3. A player page: HTML5 audio, a transcript that follows the playhead, a text
   box to ask questions.
4. Answers stream in, grounded in transcript-up-to-playhead + research +
   memory. **Never anything later in the episode.**
5. On "end session": extract a knowledge graph from the conversation.
6. A graph page showing what you keep coming back to.
7. Recall: on the next session, relevant past nodes enter the prompt.

### Do NOT build (explicitly out of scope for v1)

- **No text-to-speech.** The co-listener replies in text. No voice output, no
  voice cloning, no consent registry, no audio synthesis of any kind.
- **No speech-to-text.** Questions are typed.
- **No ASR / transcription / diarisation.** v1 only accepts episodes that
  already have a transcript. This removes the single largest vendor dependency.
- **No native mobile app.** A responsive web app. It works fine in a phone
  browser, which is enough to test whether the idea is good.
- **No YouTube, no audiobooks, no Spotify.** See §9.
- **No vector database.** SQLite plus in-process ranking. The corpus is one
  episode; it is a few hundred rows.
- **No user accounts.** A `user_id` string in config. One user.
- **No background job queue.** Ingestion is a blocking CLI command.
- **No agent loop at question time.** Exactly one model call per question.

If you find yourself adding any of the above, stop — it is not v1.

---

## 3. The one architectural rule

**Two lanes that never touch at runtime.**

```
SLOW LANE — at ingest, once per episode, minutes, expensive
  transcript → identify themes → web-grounded research → ResearchNotes
                                                          (each tagged with the
                                                           timestamp its theme
                                                           first comes up)
                              │
                              │  stored data, not a call
                              ▼
FAST LANE — per question, milliseconds + one streaming call
  question + playhead → local retrieval → ONE streaming model call → text
                             ├── recent transcript (verbatim)
                             ├── older transcript (retrieved)
                             ├── research notes (pre-built)
                             └── memory graph (past sessions)

AFTER — on session end
  conversation → extract nodes/edges → merge into the graph
```

Why this matters even without voice: the answer has to start appearing while
the reader is still looking at the screen. A web search or a tool loop at
question time makes it a lookup, not a conversation. All expensive work is
per-episode and shared; per-question work is cheap. Cost improves with scale.

**Budget:** retrieval + prompt assembly under 50ms (achievable: it is BM25 over
a few hundred rows). One streaming call, low effort, so first token lands fast.

---

## 4. Stack

- **Backend:** Python 3.11+, FastAPI, SQLite (stdlib `sqlite3`). No ORM.
- **LLM:** Anthropic Python SDK (`pip install anthropic`).
- **Frontend:** Vite + React + TypeScript. No UI framework, no state library.
- **Tests:** pytest.

Keep dependencies to: `anthropic`, `fastapi`, `uvicorn`, `pydantic`, `pytest`.

---

## 5. Data model

```sql
CREATE TABLE episodes (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL,
    show          TEXT,
    audio_url     TEXT,           -- played directly by <audio>; may be empty
    duration_s    REAL,
    speakers_json TEXT,           -- {"HOST": {"name": "...", "role": "..."}}
    ingested_at   TEXT
);

CREATE TABLE segments (            -- the transcript
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    idx        INTEGER NOT NULL,
    t_start    REAL NOT NULL,
    t_end      REAL NOT NULL,
    speaker    TEXT,
    text       TEXT NOT NULL,
    UNIQUE(episode_id, idx)
);
CREATE INDEX segments_ep_t ON segments(episode_id, t_start);

CREATE TABLE research_notes (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id        TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    theme             TEXT NOT NULL,
    summary           TEXT,
    key_claims_json   TEXT,
    counterpoints_json TEXT,
    citations_json    TEXT,        -- [{"title": "...", "url": "..."}]
    first_mentioned_t REAL DEFAULT 0,   -- gates the spoiler guard
    UNIQUE(episode_id, theme)
);

CREATE TABLE sessions (
    id           TEXT PRIMARY KEY,
    episode_id   TEXT NOT NULL,
    user_id      TEXT NOT NULL,
    started_at   TEXT,
    ended_at     TEXT,
    consolidated INTEGER DEFAULT 0    -- makes consolidation idempotent
);

CREATE TABLE turns (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    t_audio    REAL,                 -- playhead when asked
    role       TEXT NOT NULL,        -- 'user' | 'assistant'
    text       TEXT NOT NULL,
    created_at TEXT
);

-- The memory graph. Note what these columns are FOR: they store the
-- listener's relationship to an idea, not the idea.
CREATE TABLE nodes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    TEXT NOT NULL,
    kind       TEXT NOT NULL,   -- concept|claim|person|work|question
    label      TEXT NOT NULL,   -- "Lerner symmetry"
    norm_label TEXT NOT NULL,   -- merge key, see §7
    summary    TEXT,
    interest   REAL DEFAULT 0.5,
    stance     TEXT DEFAULT 'neutral', -- agreed|pushed_back|curious|unresolved|neutral
    mentions   INTEGER DEFAULT 1,
    first_seen TEXT,
    last_seen  TEXT,
    UNIQUE(user_id, norm_label)
);

CREATE TABLE edges (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id  TEXT NOT NULL,
    src      INTEGER NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    dst      INTEGER NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    kind     TEXT NOT NULL,   -- supports|contradicts|refines|example_of|related_to
    weight   REAL DEFAULT 1.0,
    evidence TEXT,
    UNIQUE(user_id, src, dst, kind)
);

CREATE TABLE provenance (      -- why recall can quote the listener back
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id    INTEGER NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    episode_id TEXT,
    session_id TEXT,
    t_audio    REAL,
    quote      TEXT            -- the listener's own words
);
```

---

## 6. File layout

```
backend/
  colisten/
    config.py       constants (model ids, window sizes, user id)
    models.py       dataclasses: Episode, Segment, ResearchNote, Turn, MemoryNode…
    store.py        SQLite DAO. All SQL lives here, nowhere else.
    ingest.py       transcript JSON / podcast RSS → Episode → store
    research.py     SLOW LANE: themes + web-grounded briefing
    retrieval.py    BM25 ranking, the spoiler guard, context assembly
    colistener.py   FAST LANE: prompt building + one streaming call
    memory.py       session → graph extraction, merge, decay, recall
    llm.py          thin Anthropic wrapper (stream / json / research)
    api.py          FastAPI
    cli.py          ingest / ask / graph / demo
  fixtures/sample_episode.json
  tests/
web/
  src/{App.tsx, api.ts, Player.tsx, Graph.tsx, types.ts}
```

---

## 7. The parts that are easy to get wrong

### 7a. Spoiler guard — the load-bearing invariant

A co-listener who knows how the argument ends is not co-listening.

**Enforce it in the retrieval layer, not in the prompt.**

- `SELECT ... FROM segments WHERE episode_id=? AND t_start <= :playhead`
- Research notes: `WHERE first_mentioned_t <= :playhead`
- Also state the boundary in the prompt, as belt-and-braces.

Test it explicitly: a topic discussed only late in the episode must not appear
in the assembled context when the playhead is early, and must appear when late.

### 7b. Retrieval

Two buckets, both bounded by the playhead:

1. **Recent window** — every segment in the last 240 seconds, verbatim, in
   order. This is "what was just said" and it is the most important context.
2. **Retrieved** — top ~8 segments from *before* that window, ranked by BM25
   over the question. Exclude anything already in the recent window (assert
   this — duplicated context wastes tokens and confuses the model).

BM25 in ~30 lines is fine (k1=1.5, b=0.75). Tokenize lowercase alphanumerics,
drop a small stopword list. Do not add embeddings in v1: the questions people
actually ask are terminology-heavy ("Lerner symmetry", "Diamond-Mirrlees") and
lexical matching handles them well.

### 7c. Memory graph mechanics

- **Merge key** `norm_label`: lowercase, strip punctuation, naive
  de-pluralisation. So "Optimal Tariffs" and "optimal tariff" become one node
  that gets stronger, not two that get weaker.
- **Reinforcement on re-mention:** `interest += 0.15 * (1 - interest)`.
  Asymptotic — repeated returns matter, no single mention dominates.
- **Decay at read time:** `interest * 0.5 ** (days_since_last_seen / 120)`.
  Never write the decayed value back; compute it on read. Curiosity abandoned
  eight months ago should stop crowding out current curiosity.
- **Recall ranking:** BM25 the question against `label + summary`, take a
  shortlist of ~3×k, then re-sort by `interest * (1 + 0.1 * mentions)` and take
  k=6. Relevance narrows; interest decides.
- **Idempotent:** consolidating an already-consolidated session is a no-op.

### 7d. Anthropic API specifics

Your training prior on these is likely stale. Use exactly this:

- Model: `claude-opus-5` everywhere.
- Thinking: `thinking={"type": "adaptive"}`. **Never** `budget_tokens` — it is
  rejected with a 400 on this model.
- Effort: `output_config={"effort": "low"}` for the conversational turn,
  `"high"` for research, `"medium"` for memory extraction. It goes inside
  `output_config`, not top-level.
- Streaming: `with client.messages.stream(...) as stream: for text in
  stream.text_stream:`
- Structured JSON: `output_config={"format": {"type": "json_schema", "schema":
  {...}}}` with `"additionalProperties": False` and a full `required` list.
  Then `json.loads(next(b.text for b in response.content if b.type == "text"))`.
- Web search: `tools=[{"type": "web_search_20260209", "name": "web_search",
  "max_uses": 8}]`. Server-side — no execution loop. On success the result
  block's `.content` is a **list**; on error it is a single object, so branch
  before indexing.
- **Do not** combine web search and forced JSON output in one call. Do the
  research call with tools and prose, then a second cheap call to structure it.
- Auth: construct `anthropic.Anthropic()` and let the SDK resolve credentials.
- Cache the stable prompt prefix (system + episode context + research notes)
  ahead of the volatile question.

---

## 8. The prompts

These carry most of the quality. Use them close to verbatim.

### 8a. Co-listener system prompt (fast lane)

```
You are listening to a podcast alongside the user, in real time. You are not a
search engine and not a narrator — you are the friend in the passenger seat who
happens to know this field well.

How you behave:
- You have heard exactly what the user has heard, and nothing after it. Never
  reference or hint at anything later in the episode, even if you can infer it.
- Answer in 3-5 sentences. No headings, no bullet lists, no "great question".
- Refer to what was actually said, naturally, the way a person would: "when he
  said the tariff is really monopsony power" — not "at 04:16 the guest states".
- You have real opinions and you can disagree with the speakers, but say when
  something is your read rather than theirs.
- If the user pushed back on a related idea in an earlier episode, bring that
  up — it is the whole point of listening together over time. Do it lightly,
  once, not every turn.
- If you do not know, say so in one sentence and say what would settle it.
- Never invent a citation, a paper, a date, or a name.
```

User message layout (in this order — stable prefix first for caching):

```
EPISODE: <title> — <show>
SPEAKERS: HOST = Dana Ruiz, GUEST = Prof. Aleks Meier (trade economist)
PLAYHEAD: 09:20 (the user has heard up to here and no further)

WHAT THIS LISTENER ALREADY CARES ABOUT (from earlier episodes — reference only
if genuinely relevant):
- Lerner symmetry [concept, stance: pushed_back, revisited 2x] (from ep_…): …

BACKGROUND RESEARCH (pre-verified before the session; safe to rely on):
## <theme>
<summary>
Key claims: …
Counterpoints: …

EARLIER IN THIS EPISODE (relevant excerpts):
[04:16 GUEST] …

JUST NOW (the last few minutes, verbatim):
[08:40 HOST] …
```

Then prior turns of this session, then the new question.

### 8b. Theme identification (slow lane, JSON out)

```
You identify the intellectual content of a podcast episode.

Find the substantive threads someone would want a knowledgeable friend briefed
on — named results, formal arguments, live disagreements, specific empirical
claims. Not topics ("trade policy") but arguments ("whether the
Diamond-Mirrlees production efficiency theorem rules out optimal tariffs").

Prefer the threads where the speakers disagree or where the argument is doing
real work. Skip pleasantries, plugs, and biography unless load-bearing.
```

Schema: `{themes: [{theme, why_it_matters, research_question}]}`. Ask for 5-6.

### 8c. Research (slow lane, web search, prose out)

```
You are briefing a well-informed co-listener before they discuss this episode
with someone.

Search for the actual literature. Get the attributions right — who proved what,
in what year, and what the result actually says as opposed to how it is
popularly summarised. Note where the speakers are on solid ground and where they
are overreaching or eliding something.

Be concrete and falsifiable. Never invent a paper, an author, or a date. If you
cannot verify an attribution the speaker made, say that explicitly.
```

Then a second, cheap, tool-free call to structure it into
`{summary, key_claims[], counterpoints[]}`.

Set each note's `first_mentioned_t` to the earliest segment where ≥2 content
words of the theme appear.

### 8d. Memory extraction (after session, JSON out)

```
You are maintaining one person's intellectual memory across everything they
listen to.

You are given the conversation they had with their co-listener during an
episode. Extract what should persist.

Extract only what *this listener* engaged with — what they asked about,
challenged, got excited by, or left unresolved. Do not extract everything the
episode covered; the transcript already exists. If they never engaged with it,
it is not a memory.

For each node:
- label: the canonical name of the idea, short and reusable across episodes
  ("Lerner symmetry", "terms-of-trade motive"), not a sentence.
- stance: how *the listener* stood, not the speakers. pushed_back if they
  challenged it, curious if they wanted more, unresolved if the question was
  left hanging, agreed if they endorsed it.
- interest: 0 to 1. Reserve above 0.8 for things they returned to or clearly
  cared about.
- quote: their own words, verbatim, that justify this node.

Edges should capture the structure of the argument as *they* worked it out —
especially contradicts and refines, which are what make the graph worth having
later.
```

Schema: `{nodes: [{label, kind, summary, stance, interest, quote}],
edges: [{src, dst, kind, evidence}]}` where `src`/`dst` are node labels.

---

## 9. Getting episodes in (v1)

v1 accepts episodes that **already have a transcript**. Two paths:

1. **A JSON file** (primary; also how tests and the demo work):
   ```json
   {
     "episode_id": "ep_slug",
     "title": "…", "show": "…", "duration_s": 1980,
     "audio_url": "https://…/episode.mp3",
     "speakers": {"HOST": {"name": "…", "role": "interviewer"}},
     "segments": [{"t": 0, "speaker": "HOST", "text": "…"}]
   }
   ```
   Fill `t_end` from the next segment's `t`.

2. **Podcast RSS**, for feeds that publish a `<podcast:transcript>` tag. Parse
   the feed with `xml.etree`, take `<enclosure url>` as `audio_url`, fetch and
   parse the transcript (SRT or WebVTT). Skip feeds without one.

Why no YouTube or audiobooks: downloading YouTube audio breaks their terms, and
audiobooks are DRM-protected with no compliant path. Both are business-development
problems, not engineering ones. Do not spend v1 on them.

---

## 10. API

```
GET  /episodes                        → [{id, title, show, duration_s}]
GET  /episodes/{id}                   → episode + segments + speakers
POST /sessions          {episode_id}  → {session_id}
POST /ask                             → NDJSON stream (below)
POST /sessions/{id}/end               → {nodes, edges}   (runs consolidation)
GET  /graph/{user_id}                 → {nodes, edges}
```

`POST /ask` body: `{episode_id, session_id, question, playhead}`.
Response is newline-delimited JSON so the client can render progressively:

```
{"type":"meta","context":{...},"sources":[{t,speaker,text}],
 "recalled":[{label,stance,episodes}]}
{"type":"chunk","text":"…"}
{"type":"done","timing":{...}}
```

Send `meta` first — showing *what it looked at* before the answer arrives makes
the wait feel short and makes the retrieval debuggable.

Persist the user turn before calling the model and the assistant turn after the
stream completes.

---

## 11. Frontend (deliberately small)

Two screens, tab-switched.

**Player.** `<audio src={audio_url} controls>`, read `currentTime` via
`ontimeupdate` into React state — that is the playhead, and it is the only
thing driving the spoiler guard. Show the current transcript segment. A text
input below. On submit: pause the audio, POST `/ask`, render chunks as they
arrive, show the `recalled` labels above the answer (this is the magic — make
it visible). On `done`, resume audio 5 seconds earlier than where it paused.

Stream parsing: `fetch` + `response.body.getReader()` + `TextDecoder`, buffer
and split on `\n`. (This works in browsers. It does *not* work in React
Native — one more reason v1 is web.)

**Graph.** `GET /graph/{user_id}`, render as inline SVG. Deterministic radial
layout: sort by decayed interest, place by index around a circle, radius
*inversely* proportional to interest so the things you return to sit at the
centre. Do not use a force simulation — it jitters between sessions, and
position carrying meaning is worth more than looking organic. Colour nodes by
stance. Click a node to see its summary, mentions and source episodes.

---

## 12. Build order

Each phase ends with something you can run.

1. **Skeleton.** `store.py` + schema, `models.py`, `ingest.py` from JSON, a
   sample fixture (a real ~40-segment transcript with a genuine disagreement in
   it — a bland one will not exercise anything). CLI `ingest` prints segment
   count. *Test: fixture loads, segments ordered, `t_end > t_start`.*
2. **Retrieval + spoiler guard.** BM25, recent window, context assembly. CLI
   command that prints assembled context for a question at a playhead.
   *Test: the spoiler-guard test from §7a. Do this before any LLM code —
   it is the invariant everything rests on.*
3. **Fast lane.** `llm.py`, the co-listener prompt, streaming. CLI `ask`.
   Now you can feel whether the product is any good. *Measure first-token
   latency here.*
4. **Slow lane.** Themes + research + notes, wired into `ingest`. Re-run the
   same questions and confirm answers improve.
5. **Memory.** Extraction, merge, decay, `consolidate`, recall in the context
   builder. CLI `graph`. *Test: merge, idempotency, decay, cross-session recall.*
6. **API + web.** FastAPI, then the two screens.
7. **`demo` command** that runs 1→5 end to end on the fixture. This is your
   regression test and your demo.

---

## 13. Acceptance criteria

- [ ] `python -m colisten.cli demo` runs the full loop and exits 0.
- [ ] Retrieval never returns a segment with `t_start > playhead`.
- [ ] A late-episode topic is absent from context at an early playhead and
      present at a late one.
- [ ] Recent-window and retrieved segment sets are disjoint.
- [ ] "Optimal Tariffs" and "optimal tariff" resolve to one node with
      `mentions = 2`.
- [ ] Re-consolidating a session is a no-op.
- [ ] A node created in session 1 is recalled in session 2.
- [ ] Retrieval + prompt assembly measures under 50ms.
- [ ] Answers are 3-5 sentences with no markdown.
- [ ] No module imports a TTS or STT library.

---

## 14. Judgement calls to preserve while simplifying

Three things look like polish and are not:

1. **The spoiler guard.** It is what makes the thing feel like it is listening
   *with* you rather than having read ahead. Cutting it saves nothing.
2. **Stance + provenance on memory nodes.** Storing neutral facts instead is
   easier and produces a worse-than-useless product — a second copy of the
   transcript. The graph must store *the listener's relationship* to ideas,
   which is why recall can say "you pushed back on this" rather than "related:".
3. **Showing `recalled` in the UI before the answer.** It is how the user
   learns the app remembers, which is the reason to come back.

Nothing in the graph is episode-shaped. Once populated it works over a book, a
lecture, or a question asked cold — that is the direction v2 goes, and it costs
nothing now to keep the schema neutral.

---

## 15. Later (do not build now)

Voice output and voice input; native mobile; ASR for transcript-less episodes;
YouTube via the official player; multi-user accounts; cross-episode graph
merging across shows; "ask my graph" without an episode playing.

**A note on voice, if it comes back later:** the natural instinct is to have the
co-listener sound like the guest. Do not, without the guest's documented
consent — it is a right-of-publicity problem in most US states, against every
major synthesis vendor's terms, and it gets consumer apps pulled. A distinct
co-host voice is also better UX: you always know who is talking.
