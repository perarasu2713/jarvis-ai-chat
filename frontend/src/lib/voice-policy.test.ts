import { describe, expect, it } from 'vitest';
import { shouldSpeakReply } from './voice-policy';

const on = (mode: 'voice' | 'always' | 'never') => ({ voiceOutputEnabled: true, voiceReplyMode: mode });

describe('shouldSpeakReply', () => {
  it('never speaks a typed question in the default mode', () => {
    expect(shouldSpeakReply(on('voice'), false)).toBe(false);
  });
  it('speaks a voice question in the default mode', () => {
    expect(shouldSpeakReply(on('voice'), true)).toBe(true);
  });
  it('speaks everything in "always" mode', () => {
    expect(shouldSpeakReply(on('always'), false)).toBe(true);
  });
  it('speaks nothing automatically in "never" mode', () => {
    expect(shouldSpeakReply(on('never'), true)).toBe(false);
  });
  it('global mute wins over every mode', () => {
    for (const mode of ['voice', 'always', 'never'] as const) {
      expect(shouldSpeakReply({ voiceOutputEnabled: false, voiceReplyMode: mode }, true)).toBe(false);
    }
  });
});
