import type { AskEvent, Episode, GraphEdge, GraphNode } from "./types";

export const API_BASE =
  process.env.EXPO_PUBLIC_API_BASE ?? "http://localhost:8000";

async function getJSON<T>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`);
  if (!res.ok) throw new Error(`${path} -> ${res.status}`);
  return (await res.json()) as T;
}

export const listEpisodes = () =>
  getJSON<{ id: string; title: string; show: string; duration_s: number }[]>(
    "/episodes",
  );

export const getEpisode = (id: string) => getJSON<Episode>(`/episodes/${id}`);

export const getGraph = (userId: string) =>
  getJSON<{ nodes: GraphNode[]; edges: GraphEdge[] }>(`/graph/${userId}`);

export async function createSession(episodeId: string, userId: string) {
  const res = await fetch(`${API_BASE}/sessions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ episode_id: episodeId, user_id: userId }),
  });
  if (!res.ok) throw new Error(`createSession -> ${res.status}`);
  return (await res.json()) as { session_id: string };
}

export async function endSession(sessionId: string) {
  const res = await fetch(`${API_BASE}/sessions/${sessionId}/end`, {
    method: "POST",
  });
  return (await res.json()) as { nodes: number; edges: number };
}

export type AskParams = {
  episodeId: string;
  userId: string;
  sessionId: string;
  question: string;
  playhead: number;
};

/**
 * Stream an answer from POST /ask.
 *
 * React Native's `fetch` does not expose a readable body stream on either
 * platform, so the usual `response.body.getReader()` pattern silently buffers
 * the whole response and destroys the latency win. XHR's `onprogress` does fire
 * incrementally with the bytes received so far, so we diff `responseText`
 * against what we have already parsed and emit each completed NDJSON line.
 *
 * Returns an abort function - the listener tapping again mid-answer should
 * cancel the in-flight request, not queue a second one.
 */
export function askStream(
  params: AskParams,
  onEvent: (event: AskEvent) => void,
  onError?: (error: Error) => void,
): () => void {
  const xhr = new XMLHttpRequest();
  let consumed = 0;

  const drain = (final: boolean) => {
    const text = xhr.responseText;
    let newlineAt: number;
    while ((newlineAt = text.indexOf("\n", consumed)) !== -1) {
      const line = text.slice(consumed, newlineAt).trim();
      consumed = newlineAt + 1;
      if (!line) continue;
      try {
        onEvent(JSON.parse(line) as AskEvent);
      } catch {
        // A partial line can only happen at the tail; ignore and retry next tick.
      }
    }
    if (final && consumed < text.length) {
      const tail = text.slice(consumed).trim();
      if (tail) {
        try {
          onEvent(JSON.parse(tail) as AskEvent);
        } catch {
          /* malformed tail - nothing recoverable */
        }
      }
    }
  };

  xhr.open("POST", `${API_BASE}/ask`);
  xhr.setRequestHeader("Content-Type", "application/json");
  xhr.onprogress = () => drain(false);
  xhr.onload = () => {
    drain(true);
    if (xhr.status >= 400) onError?.(new Error(`ask -> ${xhr.status}`));
  };
  xhr.onerror = () => onError?.(new Error("network error"));
  xhr.send(
    JSON.stringify({
      episode_id: params.episodeId,
      user_id: params.userId,
      session_id: params.sessionId,
      question: params.question,
      playhead: params.playhead,
    }),
  );

  return () => xhr.abort();
}
