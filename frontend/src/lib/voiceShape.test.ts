import { describe, expect, it } from 'vitest';
import { maleVoice, toWav } from './voiceShape';
import { mayBePicture } from './pictures';

const windows = [
  { name: 'Microsoft David - English (United States)', lang: 'en-US' },
  { name: 'Microsoft Zira - English (United States)', lang: 'en-US' },
  { name: 'Microsoft Heera - English (India)', lang: 'en-IN' },
  { name: 'Microsoft Ravi - English (India)', lang: 'en-IN' },
  { name: 'Google UK English Female', lang: 'en-GB' },
  { name: 'Google UK English Male', lang: 'en-GB' },
  { name: 'Google हिन्दी', lang: 'hi-IN' },
];

describe('the male voice', () => {
  it('is the nearest one the device has', () => {
    expect(maleVoice(windows, 'en-IN')?.name).toContain('Ravi');
    expect(maleVoice(windows.filter((v) => !v.name.includes('Ravi')), 'en-IN')?.name).toBe('Google UK English Male');
  });
  it('is never a female voice, or another language', () => {
    expect(maleVoice(windows, 'ta-IN')).toBeUndefined();
    expect(maleVoice(windows, 'hi-IN')).toBeUndefined();
    expect(maleVoice([{ name: 'Google UK English Female', lang: 'en-GB' }], 'en-IN')).toBeUndefined();
  });
  it('a changed recording is a proper WAV file', async () => {
    const wav = toWav(new Float32Array([0, 1, -1]), 24000);
    const bytes = new Uint8Array(await wav.arrayBuffer());
    expect(String.fromCharCode(...bytes.slice(0, 4))).toBe('RIFF');
    expect(bytes.length).toBe(50);
  });
});

describe('only possible picture requests ask the server first', () => {
  it.each(['draw a cat', 'create an image of a lion', 'make a logo for my shop', 'படம் வரை', 'show me a picture of Ooty', 'design a poster', 'photorealistic city'])(
    'may be: %s', (q) => expect(mayBePicture(q, false)).toBe(true));
  it.each(['hii', 'what is an API', 'explain DBMS normalization for 13 marks', 'who is the CM of Tamil Nadu', 'write an email to my manager'])(
    'is not: %s', (q) => expect(mayBePicture(q, false)).toBe(false));
  it('right after a picture anything may change it', () => expect(mayBePicture('make it blue', true)).toBe(true));
});
