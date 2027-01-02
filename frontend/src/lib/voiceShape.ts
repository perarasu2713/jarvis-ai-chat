/**
 * Makes any voice sound the way the person chose.
 *
 * On the live site the only online voice is Google's: always female, always
 * the same speed. So the page does the rest: a male voice comes from this
 * device when it has one for the language, and otherwise the recording is made
 * deeper here; the speed is set on the player, without changing the pitch.
 */

/** Names of male voices in Windows, macOS, Android and the browsers. */
const MALE =
  /\b(male|ravi|prabhat|valluvar|madhur|hemant|midhun|mohan|gagan|bashkar|manohar|niranjan|david|mark|george|james|guy|ryan|thomas|daniel|rishi|alex|fred|aaron|arthur|oliver|brian|eric|roger|steffan|christopher|andrew)\b/i;
const FEMALE = /\bfemale\b/i;

export interface DeviceVoice {
  name: string;
  lang: string;
}

/** A male voice of this device for the language ("en-IN" before other English). */
export function maleVoice<T extends DeviceVoice>(voices: T[], bcp47: string): T | undefined {
  const want = bcp47.toLowerCase().replace('_', '-');
  const short = want.split('-')[0];
  const male = voices.filter((v) => MALE.test(v.name) && !FEMALE.test(v.name));
  const of = (v: T) => v.lang.toLowerCase().replace('_', '-');
  return (
    male.find((v) => of(v) === want) ||
    male.find((v) => of(v).startsWith(`${short}-gb`)) ||
    male.find((v) => of(v) === short || of(v).startsWith(`${short}-`))
  );
}

/** How much lower a woman's recorded voice is played to sound like a man's. */
export const DEEPER = 0.8;

/** One channel of sound as a WAV file. */
export function toWav(samples: Float32Array, sampleRate: number): Blob {
  const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const text = (at: number, s: string) => {
    for (let i = 0; i < s.length; i++) view.setUint8(at + i, s.charCodeAt(i));
  };
  text(0, 'RIFF');
  view.setUint32(4, 36 + samples.length * 2, true);
  text(8, 'WAVEfmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, 'data');
  view.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return new Blob([view], { type: 'audio/wav' });
}

/** Any recording as 16 kHz mono WAV, optionally stretched (rate < 1: lower and longer). */
export async function resample(blob: Blob, sampleRate: number, rate = 1): Promise<Blob> {
  const sound = await new OfflineAudioContext(1, 1, sampleRate).decodeAudioData(await blob.arrayBuffer());
  const length = Math.max(1, Math.ceil((sound.duration * sampleRate) / rate));
  const ctx = new OfflineAudioContext(1, length, sampleRate);
  const source = ctx.createBufferSource();
  source.buffer = sound;
  source.playbackRate.value = rate;
  source.connect(ctx.destination);
  source.start();
  return toWav((await ctx.startRendering()).getChannelData(0), sampleRate);
}

/**
 * A recording that came without the chosen voice and speed -> what to play and
 * how fast. Lowering makes it longer; the player makes up for that while
 * keeping the new, lower pitch.
 */
export async function shape(blob: Blob, gender: 'female' | 'male', speed: number): Promise<{ blob: Blob; rate: number }> {
  if (gender !== 'male') return { blob, rate: speed };
  try {
    return { blob: await resample(blob, 24000, DEEPER), rate: speed / DEEPER };
  } catch {
    return { blob, rate: speed }; // this browser can't: the right speed at least
  }
}
