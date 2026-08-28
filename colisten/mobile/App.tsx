import { StatusBar } from "expo-status-bar";
import React, { useEffect, useState } from "react";
import { Pressable, SafeAreaView, StyleSheet, Text, View } from "react-native";

import { getEpisode, listEpisodes } from "./src/api";
import Graph from "./src/Graph";
import Player from "./src/Player";
import { theme } from "./src/theme";
import type { Episode } from "./src/types";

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
    <SafeAreaView style={styles.root}>
      <StatusBar style="light" />
      <View style={styles.tabs}>
        {(["listen", "graph"] as const).map((t) => (
          <Pressable key={t} onPress={() => setTab(t)} style={styles.tab}>
            <Text style={[styles.tabLabel, tab === t && styles.tabActive]}>
              {t === "listen" ? "Listen" : "Your graph"}
            </Text>
          </Pressable>
        ))}
      </View>

      {tab === "listen" ? (
        error ? (
          <View style={styles.center}>
            <Text style={styles.error}>{error}</Text>
            <Text style={styles.hint}>
              Start the backend and ingest an episode:{"\n"}
              python -m colisten.cli ingest
            </Text>
          </View>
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
          <View style={styles.center}>
            <Text style={styles.hint}>Loading…</Text>
          </View>
        )
      ) : (
        <Graph userId={USER_ID} refreshKey={graphKey} />
      )}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: theme.bg },
  tabs: {
    flexDirection: "row", gap: 20, paddingHorizontal: 20, paddingVertical: 12,
    borderBottomWidth: 1, borderBottomColor: theme.line,
  },
  tab: { paddingVertical: 4 },
  tabLabel: { color: theme.muted, fontSize: 15, fontWeight: "600" },
  tabActive: { color: theme.fg },
  center: { flex: 1, alignItems: "center", justifyContent: "center", padding: 40, gap: 12 },
  error: { color: theme.fg, textAlign: "center" },
  hint: { color: theme.muted, textAlign: "center", lineHeight: 20 },
});
