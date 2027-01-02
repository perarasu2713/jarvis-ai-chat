import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

class MemoryStorage {
  private store = new Map<string, string>();
  getItem(k: string) { return this.store.get(k) ?? null; }
  setItem(k: string, v: string) { this.store.set(k, String(v)); }
  removeItem(k: string) { this.store.delete(k); }
  keys() { return Array.from(this.store.keys()); }
}

let storage: MemoryStorage;
let server: Record<string, { value: string | null; updated: number }>;
let puts: [string, string][];

beforeEach(() => {
  vi.resetModules();
  storage = new MemoryStorage();
  (globalThis as unknown as { localStorage: MemoryStorage }).localStorage = storage;
  server = {};
  puts = [];
  globalThis.fetch = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const key = String(url).split('/').pop() as string;
    if (init?.method === 'PUT') {
      const value = JSON.parse(String(init.body)).value;
      puts.push([key, value]);
      server[key] = { value, updated: Date.now() / 1000 };
      return new Response(JSON.stringify({ ok: true }));
    }
    return new Response(JSON.stringify(server[key] ?? { value: null, updated: 0 }));
  }) as typeof fetch;
});

afterEach(() => {
  vi.useRealTimers();
});

describe('chats are kept per user', () => {
  it('nobody signed in: nothing is stored', async () => {
    const u = await import('./userScope');
    expect(u.scopedKey('conversations')).toBe('');
    u.saveScoped('conversations', '{"x":1}');
    expect(storage.keys()).toEqual([]);
  });

  it('saves under the user and sends to the server', async () => {
    vi.useFakeTimers();
    const u = await import('./userScope');
    u.setUserScope(7);
    u.saveScoped('conversations', '{"a":1}');
    expect(storage.getItem('openjarvis-conversations:7')).toBe('{"a":1}');
    await vi.advanceTimersByTimeAsync(1500);
    expect(puts).toEqual([['conversations', '{"a":1}']]);
  });

  it('refreshing right after an answer keeps it (the server copy is older)', async () => {
    server.conversations = { value: '{"old":1}', updated: Date.now() / 1000 - 60 };
    let u = await import('./userScope');
    u.setUserScope(7);
    u.saveScoped('conversations', '{"new":1}');
    vi.resetModules(); // the page is refreshed before the save was sent
    u = await import('./userScope');
    u.setUserScope(7);
    await u.loadUserData(false);
    expect(storage.getItem('openjarvis-conversations:7')).toBe('{"new":1}');
    expect(server.conversations.value).toBe('{"new":1}');
  });

  it('signing in loads the server copy; signing out clears the browser', async () => {
    server.conversations = { value: '{"from":"server"}', updated: 100 };
    const u = await import('./userScope');
    u.setUserScope(3);
    await u.loadUserData(false);
    expect(storage.getItem('openjarvis-conversations:3')).toBe('{"from":"server"}');
    u.clearUserData();
    expect(storage.getItem('openjarvis-conversations:3')).toBeNull();
  });

  it("the owner's first sign-in adopts chats from before accounts", async () => {
    storage.setItem('openjarvis-conversations', '{"old":true}');
    const u = await import('./userScope');
    u.setUserScope(1);
    await u.loadUserData(true);
    expect(storage.getItem('openjarvis-conversations:1')).toBe('{"old":true}');
    expect(storage.getItem('openjarvis-conversations')).toBeNull();
    expect(puts).toContainEqual(['conversations', '{"old":true}']);
  });

  it('another user does not get the old chats', async () => {
    storage.setItem('openjarvis-conversations', '{"old":true}');
    const u = await import('./userScope');
    u.setUserScope(2);
    await u.loadUserData(false);
    expect(storage.getItem('openjarvis-conversations:2')).toBeNull();
    expect(storage.getItem('openjarvis-conversations')).toBe('{"old":true}');
  });
});
