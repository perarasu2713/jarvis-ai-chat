import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('./api', () => {
  // the speaker now calls speakChunk; route it through the old mock
  class VoiceUnavailable extends Error {}
  const synthesizeSpeech = vi.fn();
  return {
    synthesizeSpeech,
    VoiceUnavailable,
    speakChunk: vi.fn(async (text: string, opts: unknown) => ({
      blob: await synthesizeSpeech(text, opts),
      lang: 'en',
      engine: 'test',
    })),
    fetchTtsHealth: vi.fn(),
    fetchVoiceEngines: vi.fn(async () => ({})),
  };
});

import { synthesizeSpeech, fetchTtsHealth } from './api';
import { useTtsStore, __resetTtsForTests, extractSpeechChunks } from './tts';

const synth = vi.mocked(synthesizeSpeech);
const health = vi.mocked(fetchTtsHealth);

/** Minimal HTMLAudioElement stand-in; jsdom cannot decode or play real audio. */
class FakeAudio {
  static instances: FakeAudio[] = [];
  onended: (() => void) | null = null;
  onerror: (() => void) | null = null;
  src: string;
  paused = false;
  playCalls = 0;

  constructor(src: string) {
    this.src = src;
    FakeAudio.instances.push(this);
  }

  play(): Promise<void> {
    this.playCalls += 1;
    return Promise.resolve();
  }

  pause(): void {
    this.paused = true;
  }
}

const created: string[] = [];
const revoked: string[] = [];
let urlCounter = 0;

beforeEach(() => {
  vi.stubGlobal('Audio', FakeAudio as unknown as typeof Audio);
  vi.stubGlobal('URL', {
    createObjectURL: () => {
      const url = `blob:fake/${++urlCounter}`;
      created.push(url);
      return url;
    },
    revokeObjectURL: (url: string) => {
      revoked.push(url);
    },
  });

  synth.mockReset();
  health.mockReset();

  // Reset the store first: it tears down whatever the previous test left
  // playing, and that teardown revokes a URL. Clearing the ledgers afterwards
  // keeps that bookkeeping out of this test's assertions.
  __resetTtsForTests();
  FakeAudio.instances = [];
  created.length = 0;
  revoked.length = 0;
  urlCounter = 0;
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('shared voice output', () => {
  it('plays one utterance and reports which message owns it', async () => {
    synth.mockResolvedValue(new Blob(['wav']));

    await useTtsStore.getState().speak('m1', 'Hallo');

    expect(FakeAudio.instances).toHaveLength(1);
    expect(FakeAudio.instances[0].playCalls).toBe(1);
    expect(useTtsStore.getState().state).toBe('speaking');
    expect(useTtsStore.getState().speakingId).toBe('m1');
  });

  it('starting a second message stops the first instead of overlapping it', async () => {
    synth.mockResolvedValue(new Blob(['wav']));

    await useTtsStore.getState().speak('m1', 'Erste');
    const first = FakeAudio.instances[0];

    await useTtsStore.getState().speak('m2', 'Zweite');

    expect(first.paused).toBe(true);
    expect(useTtsStore.getState().speakingId).toBe('m2');
    expect(revoked).toContain(created[0]);
  });

  it('aborts a synthesis that is superseded before it resolves', async () => {
    const pending = deferred<Blob>();
    synth.mockReturnValueOnce(pending.promise);
    synth.mockResolvedValueOnce(new Blob(['wav']));

    const firstCall = useTtsStore.getState().speak('m1', 'Erste');
    const signal = synth.mock.calls[0][1]?.signal as AbortSignal;
    expect(signal.aborted).toBe(false);

    await useTtsStore.getState().speak('m2', 'Zweite');
    expect(signal.aborted).toBe(true);

    // The stale response must not start playback or leak its blob URL.
    pending.resolve(new Blob(['stale']));
    await firstCall;

    expect(FakeAudio.instances).toHaveLength(1);
    expect(useTtsStore.getState().speakingId).toBe('m2');
  });

  it('stop() halts playback and revokes the blob URL', async () => {
    synth.mockResolvedValue(new Blob(['wav']));

    await useTtsStore.getState().speak('m1', 'Hallo');
    useTtsStore.getState().stop();

    expect(FakeAudio.instances[0].paused).toBe(true);
    expect(revoked).toEqual(created);
    expect(useTtsStore.getState().state).toBe('idle');
    expect(useTtsStore.getState().speakingId).toBeNull();
  });

  it('finishing playback leaves no error behind', async () => {
    synth.mockResolvedValue(new Blob(['wav']));

    await useTtsStore.getState().speak('m1', 'Hallo');
    const el = FakeAudio.instances[0];

    el.onended?.();
    // Clearing src fires a media error; the handler must already be detached.
    el.onerror?.();

    expect(useTtsStore.getState().error).toBeNull();
    expect(useTtsStore.getState().state).toBe('idle');
    expect(revoked).toEqual(created);
  });

  it('surfaces a synthesis failure', async () => {
    synth.mockRejectedValue(new Error('No text-to-speech backend available'));

    await useTtsStore.getState().speak('m1', 'Hallo');

    expect(useTtsStore.getState().error).toBe('No text-to-speech backend available');
    expect(useTtsStore.getState().errorId).toBe('m1');
    expect(useTtsStore.getState().state).toBe('idle');
  });

  it('ignores empty text', async () => {
    await useTtsStore.getState().speak('m1', '   ');
    expect(synth).not.toHaveBeenCalled();
  });

  it('probes the backend once no matter how many callers ask', () => {
    health.mockResolvedValue({ available: true });

    useTtsStore.getState().ensureHealth();
    useTtsStore.getState().ensureHealth();
    useTtsStore.getState().ensureHealth();

    expect(health).toHaveBeenCalledTimes(1);
  });

  it('shares a pending health probe so autoplay can wait for model loading', async () => {
    const pending = deferred<{ available: boolean }>();
    health.mockReturnValue(pending.promise);

    const first = useTtsStore.getState().ensureHealth();
    const second = useTtsStore.getState().ensureHealth();
    expect(second).toBe(first);
    expect(health).toHaveBeenCalledTimes(1);

    pending.resolve({ available: true });
    await first;
    expect(useTtsStore.getState().available).toBe(true);
  });

  it('retries health after an unavailable response', async () => {
    health.mockResolvedValueOnce({ available: false });
    health.mockResolvedValueOnce({ available: true });

    await useTtsStore.getState().ensureHealth();
    expect(useTtsStore.getState().available).toBe(false);
    await useTtsStore.getState().ensureHealth();

    expect(health).toHaveBeenCalledTimes(2);
    expect(useTtsStore.getState().available).toBe(true);
  });

  it('retries health after a network error', async () => {
    health.mockRejectedValueOnce(new Error('offline'));
    health.mockResolvedValueOnce({ available: true });

    await useTtsStore.getState().ensureHealth();
    expect(useTtsStore.getState().available).toBe(false);
    await useTtsStore.getState().ensureHealth();

    expect(health).toHaveBeenCalledTimes(2);
    expect(useTtsStore.getState().available).toBe(true);
  });
});

describe('sentence chunking', () => {
  it('keeps the first chunk short so speech starts quickly', () => {
    const raw = 'Hello there, I am Jarvis. Java has four pillars of OOP. ';
    const { chunks, consumed } = extractSpeechChunks(raw, 0, false, true);
    expect(chunks[0]).toBe('Hello there, I am Jarvis.');
    expect(consumed).toBeGreaterThan(0);
  });

  it('waits for a sentence to finish while streaming', () => {
    const { chunks, consumed } = extractSpeechChunks('Encapsulation means hiding', 0, false, true);
    expect(chunks).toEqual([]);
    expect(consumed).toBe(0);
  });

  it('never cuts inside an open code block', () => {
    const raw = 'Here is code.\n```java\nclass A { int x = 1. }\n';
    const first = extractSpeechChunks(raw, 0, false, false);
    // Only text before the fence may be released.
    expect(first.chunks.join(' ')).not.toContain('class A');
  });

  it('replaces a finished code block with a short note', () => {
    const raw = 'Example below.\n```java\nclass A {}\n```\nThat is all.';
    const { chunks } = extractSpeechChunks(raw, 0, true, false);
    const spoken = chunks.join(' ');
    expect(spoken).toContain('code block omitted');
    expect(spoken).not.toContain('class A');
  });

  it('does not speak hidden reasoning', () => {
    const raw = '<think>The user wants a greeting. Be brief.</think>Hello Mahi.';
    const { chunks } = extractSpeechChunks(raw, 0, true, true);
    expect(chunks.join(' ')).toBe('Hello Mahi.');
  });

  it('flushes the remainder when the reply ends', () => {
    const { chunks } = extractSpeechChunks('No final punctuation here', 0, true, true);
    expect(chunks).toEqual(['No final punctuation here']);
  });
});

describe('streamed voice replies', () => {
  it('starts speaking before the reply has finished streaming', async () => {
    synth.mockResolvedValue(new Blob(['wav']));
    const tts = useTtsStore.getState();

    tts.beginStream('a1');
    tts.feedStream('a1', 'Object oriented programming has four pillars. Encap');
    await Promise.resolve();
    await Promise.resolve();

    expect(synth).toHaveBeenCalledTimes(1);
    expect(synth.mock.calls[0][0]).toBe('Object oriented programming has four pillars.');
  });

  it('speaks the rest after the stream ends, in order', async () => {
    synth.mockImplementation(async (text: string) => new Blob([text]));
    const tts = useTtsStore.getState();

    tts.beginStream('a1');
    tts.feedStream('a1', 'First sentence is right here. Second');
    tts.endStream('a1', 'First sentence is right here. Second sentence finishes the reply.');
    for (let i = 0; i < 10; i++) await Promise.resolve();

    expect(synth.mock.calls.map((c) => c[0])).toEqual([
      'First sentence is right here.',
      'Second sentence finishes the reply.',
    ]);
    // Only one audio element plays at a time.
    expect(FakeAudio.instances).toHaveLength(1);
    FakeAudio.instances[0].onended?.();
    for (let i = 0; i < 10; i++) await Promise.resolve();
    expect(FakeAudio.instances).toHaveLength(2);
    FakeAudio.instances[1].onended?.();
    expect(useTtsStore.getState().state).toBe('idle');
  });

  it('stop() during a stream cancels everything still queued', async () => {
    synth.mockResolvedValue(new Blob(['wav']));
    const tts = useTtsStore.getState();

    tts.beginStream('a1');
    tts.feedStream('a1', 'One full sentence goes here now. ');
    tts.stop();
    tts.endStream('a1', 'One full sentence goes here now. And another one that must stay silent.');
    for (let i = 0; i < 10; i++) await Promise.resolve();

    expect(synth).toHaveBeenCalledTimes(1);
    expect(FakeAudio.instances).toHaveLength(0);
    expect(useTtsStore.getState().state).toBe('idle');
  });

  it('ignores feeds for a message that is no longer being spoken', () => {
    const tts = useTtsStore.getState();
    tts.beginStream('a2');
    tts.feedStream('a1', 'Old reply sentence that should not be spoken.');
    expect(synth).not.toHaveBeenCalled();
  });
});
