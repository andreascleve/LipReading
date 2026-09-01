import { useCallback, useEffect, useRef, useState } from "react";

import { askStream, createSession, endSession } from "./api";
import type { AskEvent, Episode } from "./types";

/** How far to rewind on resume — you missed a few seconds while typing. */
const REWIND_S = 5;

type Reply = {
  question: string;
  text: string;
  recalled?: Extract<AskEvent, { type: "meta" }>["recalled"];
  timing?: Record<string, number | string>;
};

export function fmt(t: number): string {
  const m = Math.floor(t / 60);
  const s = Math.floor(t % 60);
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export default function Player({
  episode,
  userId,
  onSessionEnded,
}: {
  episode: Episode;
  userId: string;
  onSessionEnded: () => void;
}) {
  const audio = useRef<HTMLAudioElement | null>(null);
  const abort = useRef<(() => void) | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [playhead, setPlayhead] = useState(0);
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [replies, setReplies] = useState<Reply[]>([]);

  useEffect(() => {
    createSession(episode.id, userId).then((r) => setSessionId(r.session_id));
  }, [episode.id, userId]);

  // With no audio URL, advance the playhead on a timer so the transcript and
  // the spoiler boundary still behave correctly.
  useEffect(() => {
    if (episode.audio_url) return;
    const id = setInterval(
      () => setPlayhead((p) => Math.min(p + 1, episode.duration_s)),
      1000,
    );
    return () => clearInterval(id);
  }, [episode.audio_url, episode.duration_s]);

  const ask = useCallback(
    async (e: React.FormEvent) => {
      e.preventDefault();
      const text = question.trim();
      if (!text || !sessionId || asking) return;

      abort.current?.();
      setAsking(true);
      setQuestion("");
      setReplies((prev) => [...prev, { question: text, text: "" }]);

      const at = playhead;
      audio.current?.pause();

      abort.current = await askStream(
        {
          episode_id: episode.id,
          user_id: userId,
          session_id: sessionId,
          question: text,
          playhead: at,
        },
        (event) => {
          setReplies((prev) => {
            const next = [...prev];
            const cur = { ...next[next.length - 1] };
            if (event.type === "meta") cur.recalled = event.recalled;
            if (event.type === "chunk") cur.text += event.text;
            if (event.type === "done") cur.timing = event.timing;
            next[next.length - 1] = cur;
            return next;
          });
          if (event.type === "done") {
            setAsking(false);
            if (audio.current) {
              audio.current.currentTime = Math.max(0, at - REWIND_S);
              void audio.current.play();
            }
          }
        },
      );
    },
    [question, sessionId, asking, playhead, episode.id, userId],
  );

  const finish = useCallback(async () => {
    if (!sessionId) return;
    audio.current?.pause();
    await endSession(sessionId);
    onSessionEnded();
  }, [sessionId, onSessionEnded]);

  const heard = episode.segments.filter((s) => s.t <= playhead);
  const current = heard[heard.length - 1];

  return (
    <main>
      <span className="show">{episode.show}</span>
      <h1>{episode.title}</h1>

      {episode.audio_url ? (
        <audio
          ref={audio}
          src={episode.audio_url}
          controls
          onTimeUpdate={(e) => setPlayhead(e.currentTarget.currentTime)}
        />
      ) : null}

      <div className="clock">
        {fmt(playhead)} / {fmt(episode.duration_s)}
        {!episode.audio_url ? " · no audio, playhead simulated" : ""}
        {"  "}
        <button className="ghost" onClick={finish} style={{ marginLeft: "0.75rem" }}>
          End &amp; save
        </button>
      </div>

      {current ? (
        <div className="now">
          <span className="who">
            {episode.speakers[current.speaker]?.name ?? current.speaker}
          </span>
          {current.text}
        </div>
      ) : null}

      <div className="thread">
        {replies.map((reply, i) => (
          <div key={i}>
            <p className="q">{reply.question}</p>
            {reply.recalled?.length ? (
              <p className="recalled">
                remembering:{" "}
                {reply.recalled.map((r) => `${r.label} (${r.stance})`).join(", ")}
              </p>
            ) : null}
            <p className="a">{reply.text}</p>
            {reply.timing ? (
              <div className="timing">
                {String(reply.timing.first_token_s ?? "?")}s to first word ·{" "}
                {String(reply.timing.mode)}
              </div>
            ) : null}
          </div>
        ))}
      </div>

      <form onSubmit={ask}>
        <input
          type="text"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Ask about what you just heard"
          aria-label="Ask about what you just heard"
        />
        <button className="primary" type="submit" disabled={asking}>
          {asking ? "…" : "Ask"}
        </button>
      </form>
    </main>
  );
}
