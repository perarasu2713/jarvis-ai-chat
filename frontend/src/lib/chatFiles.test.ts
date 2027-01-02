import { describe, it, expect, beforeEach } from 'vitest';
import { setUserScope } from './userScope';
import { asksAboutPast, needsFreshFacts, needsTools, useAttachments, NEW_CHAT } from './chatFiles';

// Tests run outside a browser: a tiny in-memory localStorage.
const memory = new Map<string, string>();
(globalThis as unknown as { localStorage: Storage }).localStorage = {
  getItem: (k: string) => memory.get(k) ?? null,
  setItem: (k: string, v: string) => void memory.set(k, String(v)),
  removeItem: (k: string) => void memory.delete(k),
  clear: () => memory.clear(),
  key: (i: number) => Array.from(memory.keys())[i] ?? null,
  get length() {
    return memory.size;
  },
} as Storage;

describe('needsTools (which questions still use the tool agent)', () => {
  it('sends web, live-data and code questions to the agent', () => {
    for (const q of ["what is today's news", 'search google for python 3.14', 'weather in Chennai', 'open https://example.com', 'gold price today', 'who won the match yesterday']) {
      expect(needsTools(q)).toBe(true);
    }
  });
  it('answers plain questions directly (fast)', () => {
    for (const q of ['hello there', 'explain hashing in cryptography', 'write a java program for bubble sort', 'what is an API?',
      'i feel so low and tired today, can you talk to me like my mom', 'I am stressed right now', 'currently I feel lazy', '234583*12345']) {
      expect(needsTools(q)).toBe(false);
    }
  });
});

describe('needsFreshFacts (looked up on the web in normal chat)', () => {
  it('prices, news, results and office holders', () => {
    for (const q of ['gold price today', "today's news", 'who is the CM of Tamil Nadu', 'latest version of python', 'who won the match yesterday', 'weather in Chennai', 'current repo rate in india']) {
      expect(needsFreshFacts(q)).toBe(true);
    }
  });
  it('not lasting knowledge, feelings, code or the clock', () => {
    for (const q of ['what is polymorphism', 'explain DBMS normalization for 13 marks', 'I feel low today', 'what is the time now', 'current date', 'write code to print the latest value', 'compare lion vs tiger', 'hello']) {
      expect(needsFreshFacts(q)).toBe(false);
    }
  });
});

describe('attachments per chat', () => {
  beforeEach(() => {
    localStorage.clear();
    setUserScope('u1');
    useAttachments.setState({ byChat: {} });
  });
  it('files attached before the chat exists move to it when the first message is sent', () => {
    const s = useAttachments.getState();
    s.add(NEW_CHAT, [{ key: 'k1', id: 'abcdabcdabcdabcd', name: 'bill.pdf', status: 'ready' }]);
    s.move(NEW_CHAT, 'chat-1');
    expect(useAttachments.getState().byChat['chat-1'][0].name).toBe('bill.pdf');
    expect(useAttachments.getState().byChat[NEW_CHAT]).toBeUndefined();
    // kept across a page reload (only finished uploads)
    expect(JSON.parse(localStorage.getItem('openjarvis-chat-files:u1') || '{}')['chat-1'][0].id).toBe('abcdabcdabcdabcd');
  });
});

describe('questions about the past', () => {
  // the same examples as tests/server/test_chat_memory.py
  it.each([
    'What question did I ask at the start of this chat?', 'no, its wrong. I asked about API?', 'what did we talk about yesterday',
    'do you remember my exam date', 'what was my first question', 'how many questions did I ask so far',
    'show me our previous conversation', 'நான் முதலில் என்ன கேட்டேன்?', 'naan enna ketten', 'मैंने पहले क्या पूछा था',
  ])('%s', (q) => expect(asksAboutPast(q)).toBe(true));
  it.each([
    'what is an API', 'explain the first law of motion', 'how do I ask for a raise', 'what should I say in an interview',
    'gold price today in Chennai', 'who gave the first Nobel prize', 'explain chat applications', 'write a message to my manager',
  ])('not: %s', (q) => expect(asksAboutPast(q)).toBe(false));
});

describe('figures that change are looked up', () => {
  it.each(['compare solar and wind power in India', 'population of Chennai', 'installed capacity of solar in India', 'GDP of India', 'who is the CM of Tamil Nadu'])(
    '%s', (q) => expect(needsFreshFacts(q)).toBe(true));
  it.each(['what is an API', 'difference between stack and queue', 'explain DBMS normalization for 13 marks', 'compare java and python', 'explain population genetics', 'write statistics code in python'])(
    'not: %s', (q) => expect(needsFreshFacts(q)).toBe(false));
});
