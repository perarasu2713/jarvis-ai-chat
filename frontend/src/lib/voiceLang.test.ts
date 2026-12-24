import { describe, expect, it } from 'vitest';
import { asksToReplayLast, asksToSpeak, detectTextLang, langByCode, requestedLang } from './voiceLang';
import { shouldSpeakReply } from './voice-policy';

describe('voice languages', () => {
  it('reads each sentence in the language of its letters', () => {
    expect(detectTextLang('வணக்கம் நண்பா')).toBe('ta');
    expect(detectTextLang('नमस्ते')).toBe('hi');
    expect(detectTextLang('नमस्कार मित्रा', 'mr')).toBe('mr');
    expect(detectTextLang('നമസ്കാരം')).toBe('ml');
    expect(detectTextLang('నమస్కారం')).toBe('te');
    expect(detectTextLang('ನಮಸ್ಕಾರ')).toBe('kn');
    expect(detectTextLang('Hello there')).toBe('en');
    expect(detectTextLang('Python லிஸ்ட் ஒரு data structure')).toBe('ta');
  });

  it('finds languages by code, tag or name', () => {
    expect(langByCode('ta-IN')?.native).toBe('தமிழ்');
    expect(langByCode('Malayalam')?.code).toBe('ml');
    expect(langByCode('xx')).toBeUndefined();
  });

  it('notices a typed request to speak', () => {
    for (const t of ['speak about black holes', 'read it aloud', 'tell me by voice', 'Explain OOP and say it', 'இதை பேசு', 'मुझे बोलो']) {
      expect(asksToSpeak(t)).toBe(true);
    }
    for (const t of ['what is a linked list', 'explain speakers in physics', 'loud noise causes', 'write an email']) {
      expect(asksToSpeak(t)).toBe(false);
    }
  });

  it('speaks only for spoken questions by default', () => {
    const s = { voiceOutputEnabled: true, voiceReplyMode: 'voice' as const };
    expect(shouldSpeakReply(s, true)).toBe(true);
    expect(shouldSpeakReply(s, false)).toBe(false);
    expect(shouldSpeakReply({ ...s, voiceOutputEnabled: false }, true)).toBe(false);
  });
});

describe('language requests and replays', () => {
  it('finds the language asked for', () => {
    expect(requestedLang('can you explain what is syntax error in tamil')).toBe('ta');
    expect(requestedLang('tamil la sollu')).toBe('ta');
    expect(requestedLang('इसे हिंदी में बताओ')).toBe('hi');
    expect(requestedLang('explain in pure malayalam')).toBe('ml');
    expect(requestedLang('what is tamil nadu capital')).toBe('');
    expect(requestedLang('explain java')).toBe('');
  });
  it('knows a request to replay the last answer', () => {
    expect(asksToReplayLast('speak the answer you gave')).toBe(true);
    expect(asksToReplayLast('read that aloud again')).toBe(true);
    expect(asksToReplayLast('explain python and read it aloud')).toBe(false);
    expect(asksToReplayLast('what is java')).toBe(false);
  });
});
