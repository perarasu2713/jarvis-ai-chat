import { describe, expect, it } from 'vitest';
import { lastPicture, pictureReply, picturesIn } from './pictures';
import { toSpeakableText } from './message-text';

const ok = {
  status: 'ok' as const, message: '', title: 'Cool cat', prompt: 'p', shape: 'square', engine: 'NVIDIA FLUX.1-dev', seconds: 3,
  pictures: [{ id: 'aaaaaaaaaaaaaaaa', url: '/v1/images/aaaaaaaaaaaaaaaa', width: 1024, height: 1024, engine: 'x', score: 9 }],
};

describe('pictures', () => {
  it('reply shows the picture and names it', () => {
    const r = pictureReply(ok);
    expect(r).toContain('![Cool cat](/v1/images/aaaaaaaaaaaaaaaa)');
    expect(r).toContain('Here is your picture: **Cool cat**.');
    expect(pictureReply({ ...ok, pictures: [ok.pictures[0], { ...ok.pictures[0], id: 'b'.repeat(16), url: `/v1/images/${'b'.repeat(16)}` }] })).toContain('Here are 2 pictures');
  });
  it('refusals and failures are plain sentences', () => {
    expect(pictureReply({ ...ok, status: 'refused', message: "I can't make that." })).toBe("I can't make that.");
    expect(pictureReply({ ...ok, status: 'failed' })).toMatch(/couldn't make the picture/);
    expect(pictureReply({ ...ok, status: 'failed', message: 'NVIDIA FLUX.1-dev: not available for this key (404); Pollinations: busy (429)' })).toContain('- NVIDIA FLUX.1-dev: not available for this key (404)\n- Pollinations: busy (429)');
  });
  it('finds the last picture in recent replies only', () => {
    const msgs = [
      { role: 'assistant', content: pictureReply(ok) },
      { role: 'user', content: 'make it blue' },
    ];
    expect(lastPicture(msgs)).toBe('aaaaaaaaaaaaaaaa');
    expect(lastPicture([...msgs, ...Array(3).fill({ role: 'assistant', content: 'text' })])).toBeUndefined();
    expect(picturesIn('no pictures')).toEqual([]);
  });
  it('the picture itself is not read aloud', () => {
    expect(toSpeakableText(pictureReply(ok))).toBe('Here is your picture: Cool cat.');
  });
});
