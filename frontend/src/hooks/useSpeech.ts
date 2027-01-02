import { useState, useCallback, useRef, useEffect } from 'react';
import { isPrivateOn } from '../lib/privateMode';
import { transcribeAudio, fetchSpeechHealth } from '../lib/api';
import { useAppStore } from '../lib/store';
import { micProblem, recordingName, smallWav, transcribeWithRetry, watchSpeech } from '../lib/speechCheck';

export type SpeechState = 'idle' | 'recording' | 'transcribing';

export function useSpeech() {
  const [state, setState] = useState<SpeechState>('idle');
  const [error, setError] = useState<string | null>(null);
  // Ready until the server really says no: a check that merely failed (a
  // restart, a weak connection) must not switch the microphone off.
  const [available, setAvailable] = useState(true);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const streamRef = useRef<MediaStream | null>(null);

  useEffect(() => watchSpeech(fetchSpeechHealth, setAvailable), []);

  /** Ask the server again, now. */
  const recheck = useCallback(async (): Promise<boolean> => {
    const ok = await fetchSpeechHealth().then((h) => h.available, () => true);
    setAvailable(ok);
    return ok;
  }, []);

  const startRecording = useCallback(async (): Promise<void> => {
    setError(null);

    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setError(micProblem(null));
      return;
    }

    try {
      // Mono with the browser's echo cancellation, noise suppression and
      // automatic gain: quiet laptop mics otherwise reach Whisper so softly
      // that it hallucinates short words like "You.".
      const deviceId = useAppStore.getState().settings.micDeviceId;
      const audio: MediaTrackConstraints = {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      };
      if (deviceId) audio.deviceId = { exact: deviceId };
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio });
      } catch (err) {
        // The saved microphone may have been unplugged: fall back to default.
        if (!deviceId) throw err;
        delete audio.deviceId;
        stream = await navigator.mediaDevices.getUserMedia({ audio });
      }
      streamRef.current = stream;

      const recorder = new MediaRecorder(stream);
      chunksRef.current = [];

      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };

      recorder.start();
      mediaRecorderRef.current = recorder;
      setState('recording');
    } catch (err) {
      setError(micProblem(err));
      setState('idle');
    }
  }, []);

  /** Resolves with the words heard and the language they were spoken in. */
  const stopRecording = useCallback(async (): Promise<{ text: string; language: string }> => {
    return new Promise((resolve, reject) => {
      const recorder = mediaRecorderRef.current;
      if (!recorder || recorder.state !== 'recording') {
        reject(new Error('Not recording'));
        return;
      }

      recorder.onstop = async () => {
        setState('transcribing');

        // Stop all audio tracks
        streamRef.current?.getTracks().forEach((track) => track.stop());
        streamRef.current = null;

        const type = recorder.mimeType || 'audio/webm';
        const blob = new Blob(chunksRef.current, { type });
        chunksRef.current = [];

        try {
          // The chosen speaking language ('auto' = detect); vocabulary hints
          // come from [speech] in config.toml.
          const chosen = useAppStore.getState().settings.voiceLanguage || 'auto';
          const sound = await smallWav(blob);
          // the recording is kept until it was heard: a busy moment is retried
          const result = await transcribeWithRetry(() =>
            transcribeAudio(sound ?? blob, sound ? 'recording.wav' : recordingName(type), { language: chosen, private: isPrivateOn() }),
          );
          setState('idle');
          resolve({
            text: (result.text || '').trim(),
            language: chosen !== 'auto' ? chosen : (result.language || 'en'),
          });
        } catch (err) {
          setState('idle');
          const msg = err instanceof Error ? err.message : 'Transcription failed';
          setError(msg);
          reject(err);
        }
      };

      recorder.stop();
    });
  }, []);

  return {
    state,
    error,
    available,
    recheck,
    startRecording,
    stopRecording,
    isRecording: state === 'recording',
    isTranscribing: state === 'transcribing',
  };
}
