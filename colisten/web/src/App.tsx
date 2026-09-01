import { useEffect, useState } from "react";

import Graph from "./Graph";
import Player from "./Player";
import { getEpisode, listEpisodes } from "./api";
import type { Episode } from "./types";

const USER_ID = "u_demo";

export default function App() {
  const [tab, setTab] = useState<"listen" | "graph">("listen");
  const [episode, setEpisode] = useState<Episode | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [graphKey, setGraphKey] = useState(0);

  useEffect(() => {
    listEpisodes()
      .then((eps) => {
        if (!eps.length) throw new Error("No episodes ingested yet.");
        return getEpisode(eps[0].id);
      })
      .then(setEpisode)
      .catch((e: Error) => setError(e.message));
  }, []);

  return (
    <>
      <nav className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "listen"} onClick={() => setTab("listen")}>
          Listen
        </button>
        <button role="tab" aria-selected={tab === "graph"} onClick={() => setTab("graph")}>
          Your graph
        </button>
      </nav>

      {tab === "graph" ? (
        <Graph userId={USER_ID} refreshKey={graphKey} />
      ) : error ? (
        <main>
          <p className="empty">
            {error}
            <br />
            <br />
            Start the backend and ingest an episode:
            <br />
            <code>python -m colisten.cli ingest</code>
          </p>
        </main>
      ) : episode ? (
        <Player
          episode={episode}
          userId={USER_ID}
          onSessionEnded={() => {
            setGraphKey((k) => k + 1);
            setTab("graph");
          }}
        />
      ) : (
        <main>
          <p className="empty">Loading…</p>
        </main>
      )}
    </>
  );
}
