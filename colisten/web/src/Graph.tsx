import { useEffect, useMemo, useState } from "react";

import { getGraph } from "./api";
import type { GraphEdge, GraphNode } from "./types";

const W = 360;
const H = 360;

/**
 * Deterministic radial layout.
 *
 * A force simulation looks more organic but jitters between sessions, so the
 * same idea lands somewhere different each time you open the app. Here position
 * carries meaning instead: interest sets the radius, so what you keep returning
 * to sits at the centre and stays there.
 */
function layout(nodes: GraphNode[]) {
  const sorted = [...nodes].sort((a, b) => b.live_interest - a.live_interest);
  return sorted.map((node, i) => {
    const angle = (i / Math.max(1, sorted.length)) * Math.PI * 2 - Math.PI / 2;
    const radius = 34 + (1 - node.live_interest) * 118;
    return {
      node,
      x: W / 2 + Math.cos(angle) * radius,
      y: H / 2 + Math.sin(angle) * radius,
      r: 6 + node.live_interest * 12,
    };
  });
}

const STANCES = ["pushed_back", "curious", "agreed", "unresolved", "neutral"];
const color = (stance: string) => `var(--${STANCES.includes(stance) ? stance : "neutral"})`;

export default function Graph({ userId, refreshKey }: { userId: string; refreshKey: number }) {
  const [nodes, setNodes] = useState<GraphNode[]>([]);
  const [edges, setEdges] = useState<GraphEdge[]>([]);
  const [selected, setSelected] = useState<GraphNode | null>(null);

  useEffect(() => {
    getGraph(userId).then((g) => {
      setNodes(g.nodes);
      setEdges(g.edges);
    });
  }, [userId, refreshKey]);

  const placed = useMemo(() => layout(nodes), [nodes]);
  const byId = useMemo(() => new Map(placed.map((p) => [p.node.id, p])), [placed]);

  if (!nodes.length) {
    return (
      <main>
        <p className="empty">
          Nothing here yet. Ask the co-listener something during an episode, then
          end the session — what you argued about shows up here.
        </p>
      </main>
    );
  }

  return (
    <main>
      <h1>What you keep coming back to</h1>
      <p className="clock">
        {nodes.length} ideas · {edges.length} connections · closer to the centre
        means you have returned to it more
      </p>

      <svg
        viewBox={`0 0 ${W} ${H}`}
        width="100%"
        style={{ maxWidth: W, display: "block", margin: "1rem auto" }}
        role="img"
        aria-label={`Knowledge graph of ${nodes.length} ideas you have engaged with, positioned by how often you return to them.`}
      >
        {edges.map((edge, i) => {
          const a = byId.get(edge.src);
          const b = byId.get(edge.dst);
          if (!a || !b) return null;
          return (
            <line
              key={i}
              x1={a.x} y1={a.y} x2={b.x} y2={b.y}
              stroke="var(--line)"
              strokeWidth={Math.min(3, 0.6 + edge.weight * 0.6)}
            />
          );
        })}
        {placed.map((p) => (
          <g key={p.node.id}>
            <circle
              cx={p.x} cy={p.y} r={p.r}
              fill={color(p.node.stance)}
              opacity={0.85}
              onClick={() => setSelected(p.node)}
              style={{ cursor: "pointer" }}
            />
            <text
              x={p.x} y={p.y + p.r + 12}
              fill="var(--dim)" fontSize={10} textAnchor="middle"
            >
              {p.node.label.length > 18 ? `${p.node.label.slice(0, 17)}…` : p.node.label}
            </text>
          </g>
        ))}
      </svg>

      <div className="legend">
        {STANCES.map((stance) => (
          <span key={stance}>
            <i className="dot" style={{ background: color(stance) }} />
            {stance.replace("_", " ")}
          </span>
        ))}
      </div>

      {selected ? (
        <div className="detail">
          <h3>{selected.label}</h3>
          <p className="meta">
            {selected.kind} · {selected.stance.replace("_", " ")} · revisited{" "}
            {selected.mentions}×
          </p>
          {selected.summary ? <p>{selected.summary}</p> : null}
          {selected.episodes.length ? (
            <p className="meta">from {selected.episodes.join(", ")}</p>
          ) : null}
        </div>
      ) : null}

      {placed.map((p) => (
        <button key={p.node.id} className="row" onClick={() => setSelected(p.node)}>
          <i className="dot" style={{ background: color(p.node.stance) }} />
          <span className="label">{p.node.label}</span>
          <span className="n">×{p.node.mentions}</span>
        </button>
      ))}
    </main>
  );
}
