import { create } from 'zustand';
import { speakChunk, VoiceUnavailable, fetchTtsHealth, fetchVoiceEngines } from './api';
import { detectTextLang, langByCode } from './voiceLang';
import { toSpeakableText } from './message-text';
import { maleVoice, shape } from './voiceShape';

export type TtsState = 'idle' | 'loading' | 'speaking';

/**
 * Voice output is a single shared resource: one utterance at a time, for the
 * whole app. Starting any new utterance stops the previous one.
 *
 * Speech is produced sentence by sentence instead of as one big synthesis of
 * the whole reply. The first sentence starts playing as soon as it is
 * synthesized, while the following sentences are synthesized in the
 * background. For a streamed reply (`beginStream` / `feedStream` /
 * `endStream`) speaking starts while the model is still writing, which is what
 * makes voice replies feel immediate.
 */
interface TtsStore {
  state: TtsState;
  /** id of the message currently loading or speaking, if any. */
  speakingId: string | null;
  error: string | null;
  /** Message whose read-aloud attempt failed, if any. */
  errorId: string | null;
  /** null until the health probe has answered. */
  available: boolean | null;
  /** Speak a finished text. Resolves once playback has started (or failed).
   *  `lang` is the language the user spoke in (a hint; each sentence is read
   *  in the language its letters are written in). */
  speak: (id: string, text: string, lang?: string) => Promise<void>;
  /** Start speaking a reply that is still streaming in. */
  beginStream: (id: string, lang?: string) => void;
  /** Give the full text received so far; complete sentences are queued. */
  feedStream: (id: string, rawTextSoFar: string) => void;
  /** The reply is complete; speak whatever is left. */
  endStream: (id: string, finalRawText: string) => void;
  stop: () => void;
  ensureHealth: () => Promise<void>;
}

// ── Sentence chunking ────────────────────────────────────────────────

/** First chunk is kept short so the voice starts quickly. */
const FIRST_CHUNK_MIN_CHARS = 12;
const CHUNK_MIN_CHARS = 60;
/** How many synthesized-but-unplayed chunks to keep ready. */
const PREFETCH = 2;

/** Positions just after a sentence end or a line break. */
const BOUNDARY = /[.!?…।॥？！。](?=\s)|[.!?…।॥？！。]$|\n/g;

function insideOpenBlock(raw: string, pos: number): boolean {
  const before = raw.slice(0, pos);
  const fences = (before.match(/```/g) || []).length;
  if (fences % 2 === 1) return true;
  const opens = (before.match(/<think>/gi) || []).length;
  const closes = (before.match(/<\/think>/gi) || []).length;
  return opens > closes;
}

/**
 * Cut complete, speakable chunks out of `raw` starting at `from`.
 * Never cuts inside a code fence or a <think> block, so those are always
 * handled whole by `toSpeakableText`.
 */
export function extractSpeechChunks(
  raw: string,
  from: number,
  final: boolean,
  isFirst: boolean,
): { chunks: string[]; consumed: number } {
  const chunks: string[] = [];
  let start = from;
  let minLen = isFirst ? FIRST_CHUNK_MIN_CHARS : CHUNK_MIN_CHARS;

  BOUNDARY.lastIndex = from;
  let m: RegExpExecArray | null;
  while ((m = BOUNDARY.exec(raw)) !== null) {
    const end = m.index + m[0].length;
    if (insideOpenBlock(raw, end)) continue;
    // Cut at the first boundary past the minimum length. Short sentences are
    // merged so the voice does not pause after every few words.
    if (end - start >= minLen) {
      chunks.push(raw.slice(start, end));
      start = end;
      minLen = CHUNK_MIN_CHARS;
    }
  }

  if (final && start < raw.length) {
    chunks.push(raw.slice(start));
    start = raw.length;
  }

  const speakable = chunks.map((c) => toSpeakableText(c)).filter((c) => /[\p{L}\p{N}]/u.test(c));
  return { chunks: speakable, consumed: start };
}

// ── Playback session ─────────────────────────────────────────────────

interface Session {
  id: string;
  token: number;
  raw: string;
  consumed: number;
  ended: boolean;
  spokeAny: boolean;
  /** language the user spoke in ('' = unknown) */
  lang: string;
  pending: string[];
  ready: Item[];
  synthBusy: boolean;
  playing: boolean;
  /** Resolves when the first chunk starts playing, or the session ends. */
  started: Promise<void>;
  markStarted: () => void;
}

// Playback handles are not render state -- keeping them out of the store avoids
// re-rendering every subscriber when an audio element is swapped.
let audio: HTMLAudioElement | null = null;
let objectUrl: string | null = null;
let controller: AbortController | null = null;
let session: Session | null = null;
let token = 0;
let healthProbe: Promise<void> | null = null;

/** A sentence to play: audio from Jarvis's voice, or text for the browser's own voice. */
type Item = { blob: Blob; rate: number } | { browser: string; lang: string; male?: SpeechSynthesisVoice };

/** The server's own male voice can't be reached: this device's male voice, if it
 * has one for this text, starts at once and needs no internet. */
let serverHasNoMale = false;
function deviceMale(text: string, hint: string): SpeechSynthesisVoice | undefined {
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : undefined;
  const info = langByCode(detectTextLang(text, hint));
  return synth && info ? maleVoice(synth.getVoices(), info.bcp47) : undefined;
}

let voiceOpts: { speed: number; volume: number; gender: 'female' | 'male' } = { speed: 1, volume: 1, gender: 'female' };
let browserSpeaking = false;

/** Apply the user's speed/volume/voice settings to future speech. */
export function setVoiceOptions(opts: { speed?: number; volume?: number; gender?: 'female' | 'male' }): void {
  const speed = typeof opts.speed === 'number' && Number.isFinite(opts.speed) ? opts.speed : 1;
  const volume = typeof opts.volume === 'number' && Number.isFinite(opts.volume) ? opts.volume : 1;
  voiceOpts = {
    speed: Math.min(2, Math.max(0.5, speed)),
    volume: Math.min(1, Math.max(0, volume)),
    gender: opts.gender === 'male' ? 'male' : 'female',
  };
  if (audio) audio.volume = voiceOpts.volume;
}

function voiceOptions(): { speed: number; volume: number; gender: 'female' | 'male' } {
  return voiceOpts;
}

function releaseAudio(): void {
  if (browserSpeaking) {
    browserSpeaking = false;
    try {
      window.speechSynthesis?.cancel();
    } catch { /* no browser voice */ }
  }
  if (audio) {
    // Detach first: clearing src re-runs the media load algorithm, which fails
    // on an empty source and dispatches an `error` event. With the handler
    // still attached that surfaces as a bogus "Playback failed".
    audio.onended = null;
    audio.onerror = null;
    audio.pause();
    audio.src = '';
    audio = null;
  }
  if (objectUrl) {
    URL.revokeObjectURL(objectUrl);
    objectUrl = null;
  }
}

function teardown(): void {
  releaseAudio();
  if (controller) {
    controller.abort();
    controller = null;
  }
  if (session) {
    session.markStarted();
    session = null;
  }
}

function newSession(id: string, lang = ''): Session {
  token += 1;
  teardown();
  let markStarted!: () => void;
  const started = new Promise<void>((resolve) => {
    markStarted = resolve;
  });
  const s: Session = {
    id,
    token,
    raw: '',
    lang,
    consumed: 0,
    ended: false,
    spokeAny: false,
    pending: [],
    ready: [],
    synthBusy: false,
    playing: false,
    started,
    markStarted,
  };
  session = s;
  return s;
}

type SetFn = (partial: Partial<TtsStore>) => void;

function isCurrent(s: Session): boolean {
  return session === s && s.token === token;
}

function finish(s: Session, set: SetFn): void {
  if (!isCurrent(s)) return;
  if (!s.ended || s.pending.length || s.synthBusy || s.ready.length || s.playing) return;
  teardown();
  set({ state: 'idle', speakingId: null });
}

function fail(s: Session, set: SetFn, message: string): void {
  if (!isCurrent(s)) return;
  teardown();
  set({ state: 'idle', speakingId: null, error: message, errorId: s.id });
}

function playNext(s: Session, set: SetFn): void {
  if (!isCurrent(s) || s.playing) return;
  const item = s.ready.shift();
  if (!item) {
    finish(s, set);
    return;
  }
  s.playing = true;
  releaseAudio();
  if ('browser' in item) {
    playWithBrowser(s, set, item);
    return;
  }
  const url = URL.createObjectURL(item.blob);
  objectUrl = url;
  const el = new Audio(url);
  el.volume = voiceOptions().volume;
  if (item.rate !== 1) {
    el.defaultPlaybackRate = item.rate;
    el.playbackRate = item.rate;
  }
  audio = el;

  el.onended = () => {
    if (!isCurrent(s)) return;
    s.playing = false;
    releaseAudio();
    playNext(s, set);
    pump(s, set);
  };
  el.onerror = () => fail(s, set, 'Playback failed');

  el.play().then(
    () => {
      if (!isCurrent(s)) return;
      s.spokeAny = true;
      set({ state: 'speaking', speakingId: s.id });
      s.markStarted();
    },
    (err: unknown) => {
      const blocked = err instanceof DOMException && err.name === 'NotAllowedError';
      fail(s, set, blocked ? 'Browser blocked audio. Click Speak to play.' : 'Playback failed');
    },
  );
}

/** Last resort: the browser's own voice (when Jarvis's voices can't be reached). */
function playWithBrowser(s: Session, set: SetFn, item: { browser: string; lang: string; male?: SpeechSynthesisVoice }): void {
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : undefined;
  const info = langByCode(item.lang) || langByCode('en')!;
  const voices = synth?.getVoices() || [];
  const voice =
    item.male ||
    (voiceOptions().gender === 'male' ? maleVoice(voices, info.bcp47) : undefined) ||
    voices.find((v) => v.lang.toLowerCase() === info.bcp47.toLowerCase()) ||
    voices.find((v) => v.lang.toLowerCase().startsWith(info.code));
  if (!synth || (!voice && info.code !== 'en')) {
    fail(s, set, `Couldn't reach Jarvis's ${info.name} voice. Check your internet connection and try again.`);
    return;
  }
  const u = new SpeechSynthesisUtterance(item.browser);
  u.lang = item.male?.lang || info.bcp47;
  if (voice) u.voice = voice;
  u.rate = voiceOptions().speed;
  u.volume = voiceOptions().volume;
  u.onend = () => {
    if (!isCurrent(s)) return;
    browserSpeaking = false;
    s.playing = false;
    playNext(s, set);
    pump(s, set);
  };
  u.onerror = () => {
    if (isCurrent(s)) fail(s, set, 'Playback failed');
  };
  browserSpeaking = true;
  synth.speak(u);
  s.spokeAny = true;
  set({ state: 'speaking', speakingId: s.id });
  s.markStarted();
}

function pump(s: Session, set: SetFn): void {
  if (!isCurrent(s) || s.synthBusy) return;
  if (!s.pending.length) {
    finish(s, set);
    return;
  }
  if (s.ready.length >= PREFETCH) return;

  const text = s.pending.shift()!;
  s.synthBusy = true;
  const ac = new AbortController();
  controller = ac;
  const opts = voiceOptions();
  const own = serverHasNoMale && opts.gender === 'male' ? deviceMale(text, s.lang) : undefined;
  if (own) {
    s.synthBusy = false;
    controller = null;
    s.ready.push({ browser: text, lang: detectTextLang(text, s.lang), male: own });
    playNext(s, set);
    pump(s, set);
    return;
  }
  speakChunk(text, { lang: s.lang || 'auto', gender: opts.gender, speed: opts.speed, signal: ac.signal }).then(async (r): Promise<Item> => {
    if (r.asAsked) return { blob: r.blob, rate: 1 };
    if (opts.gender === 'male') {
      serverHasNoMale = true;
      const male = deviceMale(text, s.lang);
      if (male) return { browser: text, lang: detectTextLang(text, s.lang), male };
    }
    return shape(r.blob, opts.gender, opts.speed);
  }).then(
    (item) => {
      if (!isCurrent(s)) return;
      s.synthBusy = false;
      if (controller === ac) controller = null;
      s.ready.push(item);
      playNext(s, set);
      pump(s, set);
    },
    (err: unknown) => {
      if (!isCurrent(s)) return;
      if (err instanceof DOMException && err.name === 'AbortError') return;
      if (err instanceof VoiceUnavailable) {
        // Jarvis's voices can't be reached: let the browser read this sentence
        s.synthBusy = false;
        if (controller === ac) controller = null;
        s.ready.push({ browser: text, lang: detectTextLang(text, s.lang) });
        playNext(s, set);
        pump(s, set);
        return;
      }
      fail(s, set, err instanceof Error ? err.message : 'Speech synthesis failed');
    },
  );
}

function absorb(s: Session, raw: string, final: boolean, set: SetFn): void {
  if (!isCurrent(s)) return;
  // A reply only ever grows while streaming; if the text was replaced
  // (e.g. an error message), restart chunking from the beginning.
  if (!raw.startsWith(s.raw.slice(0, s.consumed))) s.consumed = 0;
  s.raw = raw;
  const isFirst = !s.spokeAny && s.pending.length === 0 && s.ready.length === 0 && !s.synthBusy;
  const { chunks, consumed } = extractSpeechChunks(raw, s.consumed, final, isFirst);
  s.consumed = consumed;
  s.pending.push(...chunks);
  if (final) s.ended = true;
  pump(s, set);
}

export const useTtsStore = create<TtsStore>((set) => ({
  state: 'idle',
  speakingId: null,
  error: null,
  errorId: null,
  available: null,

  ensureHealth: () => {
    if (healthProbe) return healthProbe;
    if (typeof window !== 'undefined') window.speechSynthesis?.getVoices(); // starts loading them
    healthProbe = Promise.all([
      fetchVoiceEngines().catch(() => ({}) as Record<string, boolean>),
      fetchTtsHealth().catch(() => ({ available: false })),
    ]).then(([engines, health]) => {
      // Jarvis's multilingual voices, its local voice, or the browser's own
      const ok = Object.values(engines || {}).some(Boolean) || !!health?.available;
      set({ available: ok });
      if (!ok) healthProbe = null;
    });
    return healthProbe;
  },

  beginStream: (id: string, lang?: string) => {
    newSession(id, lang || '');
    set({ state: 'loading', speakingId: id, error: null, errorId: null });
  },

  feedStream: (id: string, rawTextSoFar: string) => {
    const s = session;
    if (!s || s.id !== id) return;
    absorb(s, rawTextSoFar, false, set);
  },

  endStream: (id: string, finalRawText: string) => {
    const s = session;
    if (!s || s.id !== id) return;
    absorb(s, finalRawText, true, set);
  },

  speak: async (id: string, text: string, lang?: string) => {
    if (!toSpeakableText(text)) return;
    const s = newSession(id, lang || detectTextLang(text));
    set({ state: 'loading', speakingId: id, error: null, errorId: null });
    absorb(s, text, true, set);
    await s.started;
  },

  stop: () => {
    token += 1;
    teardown();
    set({ state: 'idle', speakingId: null, error: null, errorId: null });
  },
}));

/** Test seam: reset module-level playback handles between cases. */
export function __resetTtsForTests(): void {
  teardown();
  token = 0;
  healthProbe = null;
  serverHasNoMale = false;
  voiceOpts = { speed: 1, volume: 1, gender: 'female' };
  useTtsStore.setState({
    state: 'idle',
    speakingId: null,
    error: null,
    errorId: null,
    available: null,
  });
}
