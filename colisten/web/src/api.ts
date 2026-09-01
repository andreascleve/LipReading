import type { AskEvent, Episode, GraphEdge, GraphNode } from "./types";

const BASE = "/api";

async function getJSON<T>(path: string): Promise<T> {
  const res = await fetch(`${BASE}${path}`);
  if (!res.ok) throw new Error(`${path} → ${res.status}`);
  return (await res.json()) as T;
}

export const listEpisodes = () =>
  getJSON<{ id: string; title: string; show: string; duration_s: number }[]>("/episodes");

export const getEpisode = (id: string) => getJSON<Episode>(`/episodes/${id}`);

export const getGraph = (userId: string) =>
  getJSON<{ nodes: GraphNode[]; edges: GraphEdge[] }>(`/graph/${userId}`);

export async function createSession(episodeId: string, userId: string) {
  const res = await fetch(`${BASE}/sessions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ episode_id: episodeId, user_id: userId }),
  });
  if (!res.ok) throw new Error(`createSession → ${res.status}`);
  return (await res.json()) as { session_id: string };
}

export async function endSession(sessionId: string) {
  const res = await fetch(`${BASE}/sessions/${sessionId}/end`, { method: "POST" });
  return (await res.json()) as { nodes: number; edges: number };
}

/**
 * Stream an answer from POST /ask, emitting each NDJSON line as it arrives.
 *
 * Returns an abort function: asking again while an answer is in flight should
 * cancel the first request, not race it.
 */
export async function askStream(
  body: {
    episode_id: string;
    user_id: string;
    session_id: string;
    question: string;
    playhead: number;
  },
  onEvent: (event: AskEvent) => void,
): Promise<() => void> {
  const controller = new AbortController();

  void (async () => {
    const res = await fetch(`${BASE}/ask`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: controller.signal,
    });
    if (!res.body) throw new Error("no response body");

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      // A read can end mid-line, so only consume up to the last newline.
      let newline: number;
      while ((newline = buffer.indexOf("\n")) !== -1) {
        const line = buffer.slice(0, newline).trim();
        buffer = buffer.slice(newline + 1);
        if (line) onEvent(JSON.parse(line) as AskEvent);
      }
    }
    if (buffer.trim()) onEvent(JSON.parse(buffer.trim()) as AskEvent);
  })().catch((err: Error) => {
    if (err.name !== "AbortError") console.error(err);
  });

  return () => controller.abort();
}
