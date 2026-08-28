import { Audio, AVPlaybackStatusSuccess } from "expo-av";
import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";

import { askStream, createSession, endSession } from "./api";
import { theme } from "./theme";
import type { AskEvent, Episode } from "./types";

/** Volume the episode drops to while the co-listener is talking. */
const DUCKED_VOLUME = 0.12;

type Props = {
  episode: Episode;
  userId: string;
  audioUri?: string;
  onSessionEnded: (result: { nodes: number; edges: number }) => void;
};

type Reply = {
  question: string;
  sentences: string[];
  meta?: Extract<AskEvent, { type: "meta" }>;
  done?: Extract<AskEvent, { type: "done" }>;
};

export function fmt(t: number): string {
  const m = Math.floor(t / 60);
  const s = Math.floor(t % 60);
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export default function Player({ episode, userId, audioUri, onSessionEnded }: Props) {
  const sound = useRef<Audio.Sound | null>(null);
  const abort = useRef<(() => void) | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [playhead, setPlayhead] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [asking, setAsking] = useState(false);
  const [question, setQuestion] = useState("");
  const [replies, setReplies] = useState<Reply[]>([]);

  useEffect(() => {
    createSession(episode.id, userId)
      .then((r) => setSessionId(r.session_id))
      .catch(() => undefined);
  }, [episode.id, userId]);

  // Load audio if we have it. Without a media URL the transcript still drives
  // the playhead, which is enough to exercise the whole interaction.
  useEffect(() => {
    if (!audioUri) return;
    let cancelled = false;
    (async () => {
      await Audio.setAudioModeAsync({
        playsInSilentModeIOS: true,
        staysActiveInBackground: true,
      });
      const { sound: s } = await Audio.Sound.createAsync(
        { uri: audioUri },
        { shouldPlay: false },
        (status) => {
          const ok = status as AVPlaybackStatusSuccess;
          if (ok.isLoaded) setPlayhead(ok.positionMillis / 1000);
        },
      );
      if (cancelled) await s.unloadAsync();
      else sound.current = s;
    })();
    return () => {
      cancelled = true;
      sound.current?.unloadAsync();
    };
  }, [audioUri]);

  // Without real audio, advance the playhead on a timer so the transcript and
  // the spoiler boundary still behave correctly.
  useEffect(() => {
    if (audioUri || !playing) return;
    const id = setInterval(() => setPlayhead((p) => Math.min(p + 1, episode.duration_s)), 1000);
    return () => clearInterval(id);
  }, [audioUri, playing, episode.duration_s]);

  const setVolume = useCallback(async (v: number) => {
    await sound.current?.setVolumeAsync(v);
  }, []);

  const togglePlay = useCallback(async () => {
    if (playing) {
      await sound.current?.pauseAsync();
      setPlaying(false);
    } else {
      await sound.current?.playAsync();
      setPlaying(true);
    }
  }, [playing]);

  const ask = useCallback(() => {
    const text = question.trim();
    if (!text || !sessionId) return;

    // Barge-in: a second tap cancels the answer in flight rather than queueing.
    abort.current?.();
    setAsking(true);
    setQuestion("");
    setReplies((prev) => [...prev, { question: text, sentences: [] }]);

    // Duck rather than pause, so the episode keeps its place and the handoff
    // back feels continuous.
    void setVolume(DUCKED_VOLUME);

    abort.current = askStream(
      {
        episodeId: episode.id,
        userId,
        sessionId,
        question: text,
        playhead,
      },
      (event) => {
        setReplies((prev) => {
          const next = [...prev];
          const current = { ...next[next.length - 1] };
          if (event.type === "meta") current.meta = event;
          if (event.type === "sentence") {
            current.sentences = [...current.sentences, event.text];
          }
          if (event.type === "done") current.done = event;
          next[next.length - 1] = current;
          return next;
        });
        if (event.type === "done") {
          setAsking(false);
          void setVolume(1.0);
          // Rewind slightly: the listener missed a few seconds while talking.
          void sound.current?.setPositionAsync(event.resume_at * 1000);
          setPlayhead(event.resume_at);
        }
      },
      () => {
        setAsking(false);
        void setVolume(1.0);
      },
    );
  }, [question, sessionId, episode.id, userId, playhead, setVolume]);

  const finish = useCallback(async () => {
    if (!sessionId) return;
    await sound.current?.pauseAsync();
    setPlaying(false);
    onSessionEnded(await endSession(sessionId));
  }, [sessionId, onSessionEnded]);

  const heard = episode.segments.filter((s) => s.t <= playhead);
  const current = heard[heard.length - 1];

  return (
    <View style={styles.root}>
      <View style={styles.header}>
        <Text style={styles.show}>{episode.show}</Text>
        <Text style={styles.title}>{episode.title}</Text>
        <View style={styles.progressTrack}>
          <View
            style={[
              styles.progressFill,
              { width: `${Math.min(100, (playhead / (episode.duration_s || 1)) * 100)}%` },
            ]}
          />
        </View>
        <View style={styles.row}>
          <Pressable onPress={togglePlay} style={styles.playButton}>
            <Text style={styles.playLabel}>{playing ? "Pause" : "Play"}</Text>
          </Pressable>
          <Text style={styles.time}>
            {fmt(playhead)} / {fmt(episode.duration_s)}
          </Text>
          <Pressable onPress={finish} style={styles.endButton}>
            <Text style={styles.endLabel}>End &amp; save</Text>
          </Pressable>
        </View>
      </View>

      <ScrollView style={styles.body} contentContainerStyle={styles.bodyContent}>
        {current ? (
          <View style={styles.nowBlock}>
            <Text style={styles.nowSpeaker}>
              {episode.speakers[current.speaker]?.name ?? current.speaker}
            </Text>
            <Text style={styles.nowText}>{current.text}</Text>
          </View>
        ) : null}

        {replies.map((reply, i) => (
          <View key={i} style={styles.reply}>
            <Text style={styles.question}>{reply.question}</Text>
            {reply.meta?.recalled?.length ? (
              <Text style={styles.recall}>
                remembering:{" "}
                {reply.meta.recalled.map((r) => `${r.label} (${r.stance})`).join(", ")}
              </Text>
            ) : null}
            {reply.sentences.map((s, j) => (
              <Text key={j} style={styles.answer}>
                {s}
              </Text>
            ))}
            {reply.done ? (
              <Text style={styles.timing}>
                {String(reply.done.timing.first_token_s ?? "?")}s to first word ·{" "}
                {String(reply.done.timing.mode)}
              </Text>
            ) : null}
          </View>
        ))}
      </ScrollView>

      <View style={styles.composer}>
        <TextInput
          value={question}
          onChangeText={setQuestion}
          placeholder="Ask about what you just heard"
          placeholderTextColor={theme.muted}
          style={styles.input}
          onSubmitEditing={ask}
          returnKeyType="send"
        />
        <Pressable onPress={ask} style={styles.talkButton} disabled={asking}>
          {asking ? (
            <ActivityIndicator color={theme.bg} />
          ) : (
            <Text style={styles.talkLabel}>Talk</Text>
          )}
        </Pressable>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: theme.bg },
  header: { padding: 20, paddingTop: 8, borderBottomWidth: 1, borderBottomColor: theme.line },
  show: { color: theme.accent, fontSize: 12, letterSpacing: 1, textTransform: "uppercase" },
  title: { color: theme.fg, fontSize: 20, fontWeight: "600", marginTop: 4 },
  progressTrack: {
    height: 3, backgroundColor: theme.line, borderRadius: 2, marginTop: 16, overflow: "hidden",
  },
  progressFill: { height: 3, backgroundColor: theme.accent },
  row: { flexDirection: "row", alignItems: "center", marginTop: 12, gap: 12 },
  playButton: {
    paddingHorizontal: 16, paddingVertical: 8,
    backgroundColor: theme.surface, borderRadius: 999,
  },
  playLabel: { color: theme.fg, fontWeight: "600" },
  time: { color: theme.muted, fontVariant: ["tabular-nums"], flex: 1 },
  endButton: { paddingHorizontal: 12, paddingVertical: 8 },
  endLabel: { color: theme.muted },
  body: { flex: 1 },
  bodyContent: { padding: 20, gap: 20 },
  nowBlock: {
    borderLeftWidth: 2, borderLeftColor: theme.line, paddingLeft: 12,
  },
  nowSpeaker: { color: theme.muted, fontSize: 12, marginBottom: 4 },
  nowText: { color: theme.dim, fontSize: 15, lineHeight: 22 },
  reply: { gap: 6 },
  question: { color: theme.accent, fontSize: 15, fontWeight: "600" },
  recall: { color: theme.muted, fontSize: 12, fontStyle: "italic" },
  answer: { color: theme.fg, fontSize: 16, lineHeight: 24 },
  timing: { color: theme.muted, fontSize: 11, marginTop: 4 },
  composer: {
    flexDirection: "row", padding: 16, gap: 12,
    borderTopWidth: 1, borderTopColor: theme.line,
  },
  input: {
    flex: 1, backgroundColor: theme.surface, borderRadius: 999,
    paddingHorizontal: 16, paddingVertical: 12, color: theme.fg,
  },
  talkButton: {
    backgroundColor: theme.accent, borderRadius: 999,
    paddingHorizontal: 24, justifyContent: "center", minWidth: 80, alignItems: "center",
  },
  talkLabel: { color: theme.bg, fontWeight: "700" },
});
