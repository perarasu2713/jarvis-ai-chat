/** Languages Jarvis can hear and speak (same list as server/voice.py). */

export interface VoiceLang {
  code: string;
  name: string;
  native: string;
  /** browser language tag, for the browser's own voices */
  bcp47: string;
  /** Unicode block of its script; null = English letters */
  script: [number, number] | null;
}

export const VOICE_LANGS: VoiceLang[] = [
  { code: 'en', name: 'English', native: 'English', bcp47: 'en-IN', script: null },
  { code: 'ta', name: 'Tamil', native: 'தமிழ்', bcp47: 'ta-IN', script: [0x0b80, 0x0bff] },
  { code: 'hi', name: 'Hindi', native: 'हिन्दी', bcp47: 'hi-IN', script: [0x0900, 0x097f] },
  { code: 'ml', name: 'Malayalam', native: 'മലയാളം', bcp47: 'ml-IN', script: [0x0d00, 0x0d7f] },
  { code: 'te', name: 'Telugu', native: 'తెలుగు', bcp47: 'te-IN', script: [0x0c00, 0x0c7f] },
  { code: 'kn', name: 'Kannada', native: 'ಕನ್ನಡ', bcp47: 'kn-IN', script: [0x0c80, 0x0cff] },
  { code: 'bn', name: 'Bengali', native: 'বাংলা', bcp47: 'bn-IN', script: [0x0980, 0x09ff] },
  { code: 'mr', name: 'Marathi', native: 'मराठी', bcp47: 'mr-IN', script: [0x0900, 0x097f] },
  { code: 'gu', name: 'Gujarati', native: 'ગુજરાતી', bcp47: 'gu-IN', script: [0x0a80, 0x0aff] },
];

export function langByCode(code: string | null | undefined): VoiceLang | undefined {
  if (!code) return undefined;
  const c = code.toLowerCase().split(/[-_]/)[0];
  return VOICE_LANGS.find((l) => l.code === c || l.name.toLowerCase() === code.toLowerCase());
}

/** Which language a text is written in, from its letters. */
export function detectTextLang(text: string, hint = ''): string {
  const counts: Record<string, number> = {};
  let latin = 0;
  for (const ch of text) {
    const o = ch.codePointAt(0) || 0;
    if ((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z')) {
      latin++;
      continue;
    }
    for (const l of VOICE_LANGS) {
      if (l.script && o >= l.script[0] && o <= l.script[1]) {
        counts[l.code] = (counts[l.code] || 0) + 1;
        break;
      }
    }
  }
  const codes = Object.keys(counts);
  if (!codes.length) return 'en';
  let best = codes.reduce((a, b) => (counts[a] >= counts[b] ? a : b));
  if (best === 'hi' && langByCode(hint)?.code === 'mr') best = 'mr';
  if (latin > counts[best] * 3) return 'en';
  return best;
}

/**
 * A typed message that asks Jarvis to answer out loud
 * ("speak", "read it aloud", "tell me in voice", "பேசு", "बोलो"…).
 */
const SPEAK_REQUEST =
  /\b(speak|say (it|this|that)|read (it|this|that)?\s*(aloud|out loud|out)|aloud|out loud|in (your )?voice|voice (reply|answer)|talk to me|tell me by voice)\b|பேசு|பேசுங்க|சொல்லு|बोलो|बोलिए|बोल कर|പറയൂ|చెప్పు|ಹೇಳು/i;

export function asksToSpeak(text: string): boolean {
  return SPEAK_REQUEST.test(text);
}

/** "explain this in Tamil" / "தமிழில்" / "hindi me" -> 'ta' / 'hi'; '' if none. */
const ASK_LANG: [string, RegExp][] = [
  ['ta', /\b(?:in|into|to|using)\s+(?:pure\s+|proper\s+)?tamil\b|\btamil\s*(?:la|le|il|lo|lil)\b|தமிழில்|தமிழ்ல/i],
  ['hi', /\b(?:in|into|to|using)\s+(?:pure\s+|proper\s+)?hindi\b|\bhindi\s*(?:me|mein)\b|हिंदी में|हिन्दी में/i],
  ['ml', /\b(?:in|into|to|using)\s+(?:pure\s+)?malayalam\b|മലയാളത്തിൽ/i],
  ['te', /\b(?:in|into|to|using)\s+(?:pure\s+)?telugu\b|తెలుగులో/i],
  ['kn', /\b(?:in|into|to|using)\s+(?:pure\s+)?kannada\b|ಕನ್ನಡದಲ್ಲಿ/i],
  ['bn', /\b(?:in|into|to|using)\s+(?:bengali|bangla)\b|বাংলায়/i],
  ['mr', /\b(?:in|into|to|using)\s+marathi\b|मराठीत/i],
  ['gu', /\b(?:in|into|to|using)\s+gujarati\b|ગુજરાતીમાં/i],
  ['en', /\b(?:in|into|to)\s+english\b/i],
];

export function requestedLang(text: string): string {
  for (const [code, re] of ASK_LANG) if (re.test(text)) return code;
  return '';
}

/**
 * "speak the answer you gave", "read that again", "அதை பேசு": a request to
 * hear the previous answer, which is played straight away (no new question).
 */
export function asksToReplayLast(text: string): boolean {
  const t = text.trim().toLowerCase();
  if (!asksToSpeak(t) || t.split(/\s+/).length > 10) return false;
  if (!/\b(answer|reply|response|that|it|again|previous|last|above|you (gave|said|wrote))\b|அதை|அந்த|उसे|वो|इसे/.test(t)) return false;
  // nothing else asked for: only words about replaying
  const rest = t
    .replace(/[^\p{L}\s]/gu, ' ')
    .replace(/\b(speak|say|read|tell|it|that|this|the|your|my|last|previous|answer|reply|response|you|gave|said|wrote|again|aloud|out|loud|please|pls|can|could|jarvis|now|me|to|by|voice|in|once|more|above|and|just|ok|okay|for)\b/g, ' ')
    .replace(/அதை|அந்த|பதிலை|பேசு|பேசுங்க|சொல்லு|உசे|उसे|वो|इसे|फिर|से|बोलो|बोलिए/g, ' ')
    .trim();
  return rest === '';
}
