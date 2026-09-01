export type Speaker = { name: string; role: string; affiliation: string };

export type Segment = { t: number; end: number; speaker: string; text: string };

export type Episode = {
  id: string;
  title: string;
  show: string;
  audio_url?: string;
  duration_s: number;
  speakers: Record<string, Speaker>;
  segments: Segment[];
};

/** One line of the /ask NDJSON stream. */
export type AskEvent =
  | {
      type: "meta";
      context: Record<string, number>;
      sources: { t: number; speaker: string; text: string }[];
      recalled: { label: string; stance: string; episodes: string[] }[];
    }
  | { type: "chunk"; text: string }
  | { type: "done"; timing: Record<string, number | string>; resume_at: number };

export type GraphNode = {
  id: number;
  label: string;
  kind: string;
  summary: string;
  stance: string;
  mentions: number;
  live_interest: number;
  episodes: string[];
};

export type GraphEdge = { src: number; dst: number; kind: string; weight: number };
