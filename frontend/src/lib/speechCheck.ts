/** Keeps the microphone button working: checks again instead of giving up. */

const WAITS = [2000, 5000, 15000, 30000, 60000];

/**
 * Ask whether the server can hear speech. An answer of "no" turns the button
 * off and is asked again later; a check that fails is simply repeated.
 * Returns a function that stops checking.
 */
export function watchSpeech(
  check: () => Promise<{ available: boolean }>,
  tell: (available: boolean) => void,
): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let stopped = false;
  let tries = 0;
  const look = async () => {
    let ready = false;
    try {
      ready = (await check()).available;
      if (!stopped) tell(ready);
    } catch {
      /* the server didn't answer: that says nothing about the microphone */
    }
    if (!stopped && !ready) timer = setTimeout(() => void look(), WAITS[Math.min(tries++, WAITS.length - 1)]);
  };
  void look();
  return () => {
    stopped = true;
    clearTimeout(timer);
  };
}

/** Why recording couldn't start, and what to do about it. */
export function micProblem(err: unknown): string {
  const name = (err as { name?: string } | null)?.name ?? '';
  if (name === 'NotAllowedError' || name === 'SecurityError') {
    return 'The microphone is blocked. Click the icon to the left of the web address, allow the microphone, then try again.';
  }
  if (name === 'NotFoundError' || name === 'OverconstrainedError') return 'No microphone was found. Connect one and try again.';
  if (name === 'NotReadableError' || name === 'AbortError') return 'Another app is using the microphone. Close it and try again.';
  if (!err) return "This browser can't record sound here. Open Jarvis with its https address in Chrome, Edge or Safari.";
  return "The microphone couldn't start. Please try again.";
}

/** A file name that matches what the browser recorded (Safari records mp4). */
export function recordingName(mimeType: string): string {
  const ext = mimeType.includes('ogg') ? 'ogg' : mimeType.includes('mp4') ? 'mp4' : 'webm';
  return `recording.${ext}`;
}

/** Sends the recording once more when the server was busy or unreachable. */
export async function transcribeWithRetry<T>(send: () => Promise<T>, waitMs = 2000): Promise<T> {
  try {
    return await send();
  } catch (err) {
    const msg = err instanceof Error ? err.message : '';
    if (!/busy|fetch|network|load failed|: 50[234]/i.test(msg)) throw err;
    await new Promise((r) => setTimeout(r, waitMs));
    try {
      return await send();
    } catch (again) {
      if (again instanceof TypeError) {
        // the browser never got an answer
        throw new Error("The recording couldn't be sent. Check your internet; if it works, an ad blocker may be stopping it: pause it for this site.");
      }
      throw again;
    }
  }
}

/** The recording as the 16 kHz WAV the speech model wants (converting it here
 * takes milliseconds; the small server needed seconds). null: send it as it is. */
export async function smallWav(blob: Blob): Promise<Blob | null> {
  try {
    if (blob.size > 1_500_000) return null; // minutes of speech: the original is smaller
    const { resample } = await import('./voiceShape');
    return await resample(blob, 16000);
  } catch {
    return null;
  }
}
