import { Audio } from "expo-av";

/**
 * Speech-to-text seam.
 *
 * On-device recognition is the right answer for this app: it removes a network
 * round trip from the critical path and it means the microphone stream never
 * leaves the phone. Neither iOS's SFSpeechRecognizer nor Android's
 * SpeechRecognizer is exposed by an Expo Go module, so shipping this needs a
 * dev client with a native module (expo-speech-recognition or
 * @react-native-voice/voice).
 *
 * Until that module is wired in, `recognize` records to a file and hands it to
 * the backend, and the UI offers a text field. The interface below is what the
 * native implementation must satisfy.
 */
export interface Recognizer {
  /** Begin listening. Resolves with the final transcript when `stop` is called. */
  start(onPartial?: (text: string) => void): Promise<void>;
  stop(): Promise<string>;
  cancel(): Promise<void>;
}

export class RecordingRecognizer implements Recognizer {
  private recording: Audio.Recording | null = null;

  async start(): Promise<void> {
    const permission = await Audio.requestPermissionsAsync();
    if (!permission.granted) throw new Error("microphone permission denied");

    await Audio.setAudioModeAsync({
      allowsRecordingIOS: true,
      playsInSilentModeIOS: true,
      staysActiveInBackground: true,
    });

    const { recording } = await Audio.Recording.createAsync(
      Audio.RecordingOptionsPresets.HIGH_QUALITY,
    );
    this.recording = recording;
  }

  async stop(): Promise<string> {
    if (!this.recording) return "";
    await this.recording.stopAndUnloadAsync();
    const uri = this.recording.getURI();
    this.recording = null;
    await Audio.setAudioModeAsync({ allowsRecordingIOS: false });
    if (!uri) return "";
    // A native recognizer replaces this with an on-device transcript.
    throw new Error(
      "No speech recognizer configured. Wire up a native STT module, or type the question.",
    );
  }

  async cancel(): Promise<void> {
    if (this.recording) {
      await this.recording.stopAndUnloadAsync().catch(() => undefined);
      this.recording = null;
    }
    await Audio.setAudioModeAsync({ allowsRecordingIOS: false });
  }
}
