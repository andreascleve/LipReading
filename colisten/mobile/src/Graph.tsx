import React, { useEffect, useMemo, useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import Svg, { Circle, Line, Text as SvgText } from "react-native-svg";

import { getGraph } from "./api";
import { theme } from "./theme";
import type { GraphEdge, GraphNode } from "./types";

const WIDTH = 340;
const HEIGHT = 340;

/**
 * Deterministic radial layout.
 *
 * A force simulation would look better but re-renders every frame and jitters
 * between sessions, so the same idea lands somewhere different each time you
 * open the app. Position carries meaning here: interest sets the radius, so the
 * things you keep coming back to sit at the centre and stay there.
 */
function layout(nodes: GraphNode[]) {
  const sorted = [...nodes].sort((a, b) => b.live_interest - a.live_interest);
  return sorted.map((node, i) => {
    const angle = (i / Math.max(1, sorted.length)) * Math.PI * 2 - Math.PI / 2;
    const radius = 30 + (1 - node.live_interest) * 120;
    return {
      node,
      x: WIDTH / 2 + Math.cos(angle) * radius,
      y: HEIGHT / 2 + Math.sin(angle) * radius,
      r: 6 + node.live_interest * 12,
    };
  });
}

export default function Graph({ userId, refreshKey }: { userId: string; refreshKey: number }) {
  const [nodes, setNodes] = useState<GraphNode[]>([]);
  const [edges, setEdges] = useState<GraphEdge[]>([]);
  const [selected, setSelected] = useState<GraphNode | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getGraph(userId)
      .then((g) => {
        setNodes(g.nodes);
        setEdges(g.edges);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, [userId, refreshKey]);

  const placed = useMemo(() => layout(nodes), [nodes]);
  const byId = useMemo(
    () => new Map(placed.map((p) => [p.node.id, p])),
    [placed],
  );

  if (error) {
    return (
      <View style={styles.empty}>
        <Text style={styles.emptyText}>Could not load the graph: {error}</Text>
      </View>
    );
  }

  if (!nodes.length) {
    return (
      <View style={styles.empty}>
        <Text style={styles.emptyText}>
          Nothing here yet. Talk to the co-listener during an episode, then end
          the session - what you argued about shows up here.
        </Text>
      </View>
    );
  }

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.content}>
      <Text style={styles.heading}>What you keep coming back to</Text>
      <Text style={styles.sub}>
        {nodes.length} ideas · {edges.length} connections · closer to the centre
        means you have returned to it more
      </Text>

      <Svg width={WIDTH} height={HEIGHT} style={styles.svg}>
        {edges.map((edge, i) => {
          const a = byId.get(edge.src);
          const b = byId.get(edge.dst);
          if (!a || !b) return null;
          return (
            <Line
              key={i}
              x1={a.x} y1={a.y} x2={b.x} y2={b.y}
              stroke={theme.line}
              strokeWidth={Math.min(3, 0.6 + edge.weight * 0.6)}
            />
          );
        })}
        {placed.map((p) => (
          <React.Fragment key={p.node.id}>
            <Circle
              cx={p.x} cy={p.y} r={p.r}
              fill={theme.stance[p.node.stance] ?? theme.muted}
              opacity={0.85}
              onPress={() => setSelected(p.node)}
            />
            <SvgText
              x={p.x} y={p.y + p.r + 12}
              fill={theme.dim} fontSize={10} textAnchor="middle"
            >
              {p.node.label.length > 18 ? `${p.node.label.slice(0, 17)}…` : p.node.label}
            </SvgText>
          </React.Fragment>
        ))}
      </Svg>

      <View style={styles.legend}>
        {Object.entries(theme.stance).map(([stance, color]) => (
          <View key={stance} style={styles.legendItem}>
            <View style={[styles.dot, { backgroundColor: color }]} />
            <Text style={styles.legendLabel}>{stance.replace("_", " ")}</Text>
          </View>
        ))}
      </View>

      {selected ? (
        <Pressable style={styles.detail} onPress={() => setSelected(null)}>
          <Text style={styles.detailLabel}>{selected.label}</Text>
          <Text style={styles.detailMeta}>
            {selected.kind} · {selected.stance.replace("_", " ")} · revisited{" "}
            {selected.mentions}×
          </Text>
          {selected.summary ? (
            <Text style={styles.detailSummary}>{selected.summary}</Text>
          ) : null}
          {selected.episodes.length ? (
            <Text style={styles.detailMeta}>from {selected.episodes.join(", ")}</Text>
          ) : null}
        </Pressable>
      ) : null}

      {placed.map((p) => (
        <Pressable key={p.node.id} onPress={() => setSelected(p.node)} style={styles.listRow}>
          <View style={[styles.dot, { backgroundColor: theme.stance[p.node.stance] ?? theme.muted }]} />
          <Text style={styles.listLabel}>{p.node.label}</Text>
          <Text style={styles.listMeta}>×{p.node.mentions}</Text>
        </Pressable>
      ))}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: theme.bg },
  content: { padding: 20, alignItems: "center" },
  heading: { color: theme.fg, fontSize: 20, fontWeight: "600", alignSelf: "flex-start" },
  sub: { color: theme.muted, fontSize: 12, marginTop: 4, marginBottom: 12, alignSelf: "flex-start" },
  svg: { marginVertical: 8 },
  legend: { flexDirection: "row", flexWrap: "wrap", gap: 12, marginVertical: 12 },
  legendItem: { flexDirection: "row", alignItems: "center", gap: 5 },
  dot: { width: 8, height: 8, borderRadius: 4 },
  legendLabel: { color: theme.muted, fontSize: 11 },
  detail: {
    backgroundColor: theme.surface, borderRadius: 12, padding: 14,
    alignSelf: "stretch", gap: 4, marginBottom: 12,
  },
  detailLabel: { color: theme.fg, fontSize: 16, fontWeight: "600" },
  detailMeta: { color: theme.muted, fontSize: 12 },
  detailSummary: { color: theme.dim, fontSize: 13, lineHeight: 19 },
  listRow: {
    flexDirection: "row", alignItems: "center", gap: 10,
    alignSelf: "stretch", paddingVertical: 10,
    borderBottomWidth: 1, borderBottomColor: theme.line,
  },
  listLabel: { color: theme.fg, flex: 1 },
  listMeta: { color: theme.muted, fontSize: 12 },
  empty: { flex: 1, backgroundColor: theme.bg, alignItems: "center", justifyContent: "center", padding: 40 },
  emptyText: { color: theme.muted, textAlign: "center", lineHeight: 21 },
});
