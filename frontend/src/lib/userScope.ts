/**
 * Each signed-in user's chats are kept apart.
 *
 * In the browser, chats are stored under a key that includes the user's id
 * (`openjarvis-conversations:7`). Every save is also sent to the server
 * (`PUT /v1/me/data/...`), which keeps it under that account only. Signing in
 * on any browser loads the user's own copy; signing out removes it from the
 * browser.
 */

export type SyncedKey = 'conversations' | 'chat-files';

const LOCAL: Record<SyncedKey, string> = {
  conversations: 'openjarvis-conversations',
  'chat-files': 'openjarvis-chat-files',
};

let scope = '';
const timers = new Map<SyncedKey, ReturnType<typeof setTimeout>>();
const pending = new Map<SyncedKey, string>();
// the browser's storage is small (about 5 MB): what doesn't fit is kept here
// until the page closes, and on the server for good
const overflow = new Map<string, string>();
// the newest save on the server that this page's copy contains
const known = new Map<string, number>();

/** This user's saved value: the newest copy this page has. */
export function readScoped(key: SyncedKey): string | null {
  const k = scopedKey(key);
  if (!k) return null;
  return overflow.get(k) ?? localStorage.getItem(k);
}

function writeLocal(key: SyncedKey, value: string, savedAt: number): void {
  const k = scopedKey(key);
  try {
    localStorage.setItem(k, value);
    overflow.delete(k);
  } catch {
    overflow.set(k, value);
  }
  try {
    localStorage.setItem(stampKey(key), String(Math.round(savedAt)));
  } catch { /* full */ }
}

/** Shows chats that came from another device. Returns false when it can't
 * right now (an answer is being written); they come again with the next save. */
type Arrived = (value: string) => string | null;
let onArrived: Arrived | null = null;
export function whenChatsArrive(handler: Arrived): void {
  onArrived = handler;
}

function arrive(value: string, savedAt: number): void {
  if (pending.has('conversations') || !onArrived) return;
  const shown = onArrived(value);
  if (shown == null) return;
  writeLocal('conversations', shown, savedAt);
  known.set(scopedKey('conversations'), savedAt / 1000);
}

export function currentScope(): string {
  return scope;
}

export function setUserScope(userId: string | number | null): void {
  scope = userId == null ? '' : String(userId);
}

/** localStorage key for this user, or '' when nobody is signed in. */
export function scopedKey(key: SyncedKey): string {
  return scope ? `${LOCAL[key]}:${scope}` : '';
}

function stampKey(key: SyncedKey): string {
  return `openjarvis-saved-at:${scope}:${key}`;
}

async function putServer(key: SyncedKey, value: string): Promise<{ updated?: number; value?: string } | null> {
  const base = known.get(scopedKey(key)) ?? 0;
  try {
    const res = await fetch(`/v1/me/data/${key}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ value, base }),
    });
    if (!res.ok) return null;
    const saved = await res.json().catch(() => ({}));
    if (saved.updated && !saved.value) known.set(scopedKey(key), saved.updated);
    else known.delete(scopedKey(key)); // joined with another device's: not ours yet
    return saved;
  } catch {
    return null;
  }
}

/** Save locally now and send to the server shortly after (batched). */
export function saveScoped(key: SyncedKey, value: string): void {
  const k = scopedKey(key);
  if (!k) return;
  writeLocal(key, value, Date.now());
  try {
    // until the server has it: a page refresh right now must keep this copy
    if (!overflow.has(k)) localStorage.setItem(`${stampKey(key)}:unsent`, '1');
  } catch {
    /* storage full: the server copy below still keeps it */
  }
  pending.set(key, value);
  clearTimeout(timers.get(key));
  timers.set(
    key,
    setTimeout(() => {
      void flush(key);
    }, 1200),
  );
}

async function flush(key: SyncedKey): Promise<void> {
  const value = pending.get(key);
  if (value === undefined) return;
  pending.delete(key);
  const who = scope;
  const sent = await putServer(key, value);
  if (who !== scope) return; // signed out meanwhile
  if (sent) {
    try {
      // (something newer may have been saved while this was being sent)
      if (!pending.has(key)) {
        localStorage.removeItem(`${stampKey(key)}:unsent`);
        if (sent.updated) localStorage.setItem(stampKey(key), String(Math.round(sent.updated * 1000)));
      }
    } catch { /* ignore */ }
    // the server added chats made on another device
    if (key === 'conversations' && sent.value) arrive(sent.value, (sent.updated ?? 0) * 1000);
  } else {
    try {
      localStorage.setItem(`${stampKey(key)}:unsent`, '1');
    } catch { /* ignore */ }
  }
}

let lastLook = 0;
/** Coming back to this tab: fetch chats made on another device meanwhile. */
export async function pullNewer(minGapMs = 15000): Promise<void> {
  if (!scope || pending.size || Date.now() - lastLook < minGapMs) return;
  lastLook = Date.now();
  const who = scope;
  try {
    if (localStorage.getItem(`${stampKey('conversations')}:unsent`) === '1') return;
    const since = Number(localStorage.getItem(stampKey('conversations')) || 0) / 1000;
    const res = await fetch(`/v1/me/data/conversations?since=${since}`);
    if (!res.ok || who !== scope) return;
    const got = (await res.json()) as { value: string | null; updated: number };
    // (times are rounded to the millisecond here)
    if (got.value && got.updated > since + 0.002) arrive(got.value, got.updated * 1000);
  } catch { /* offline: try again next time */ }
}

if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') void flushAll();
    else void pullNewer();
  });
}

/** Send anything still waiting (before signing out). */
export async function flushAll(): Promise<void> {
  for (const key of Array.from(pending.keys())) {
    clearTimeout(timers.get(key));
    await flush(key);
  }
}

/**
 * After sign-in: bring this user's chats from the server into the browser.
 * The newer copy wins; chats made before accounts existed are given to the
 * owner (the first account) once.
 */
export async function loadUserData(isOwner: boolean): Promise<void> {
  for (const key of Object.keys(LOCAL) as SyncedKey[]) {
    const local = scopedKey(key);
    let server: { value: string | null; updated: number } = { value: null, updated: 0 };
    try {
      const res = await fetch(`/v1/me/data/${key}`);
      if (res.ok) server = await res.json();
    } catch { /* offline: keep what this browser has */ }
    let localValue: string | null = null;
    let localAt = 0;
    let unsent = false;
    try {
      localValue = localStorage.getItem(local);
      localAt = Number(localStorage.getItem(stampKey(key)) || 0);
      unsent = localStorage.getItem(`${stampKey(key)}:unsent`) === '1';
    } catch { /* ignore */ }

    if (server.value == null && localValue == null && isOwner) {
      // first sign-in of the owner: adopt the chats made before accounts
      try {
        const legacy = localStorage.getItem(LOCAL[key]);
        if (legacy) {
          localStorage.setItem(local, legacy);
          localStorage.removeItem(LOCAL[key]);
          await putServer(key, legacy);
        }
      } catch { /* ignore */ }
      continue;
    }
    if (localValue != null && (server.value == null || (unsent && localAt > server.updated * 1000))) {
      const sent = await putServer(key, localValue);
      if (sent) {
        try { localStorage.removeItem(`${stampKey(key)}:unsent`); } catch { /* ignore */ }
        // joined with what another device saved
        if (sent.value) writeLocal(key, sent.value, (sent.updated ?? 0) * 1000);
      }
      continue;
    }
    if (server.value != null) {
      writeLocal(key, server.value, server.updated * 1000);
      known.set(scopedKey(key), server.updated);
    }
  }
}

/** Sign-out: remove this user's chats from the browser (the server keeps them). */
export function clearUserData(): void {
  if (!scope) return;
  overflow.clear();
  known.clear();
  lastLook = 0;
  for (const key of Object.keys(LOCAL) as SyncedKey[]) {
    try {
      localStorage.removeItem(scopedKey(key));
      localStorage.removeItem(stampKey(key));
      localStorage.removeItem(`${stampKey(key)}:unsent`);
    } catch { /* ignore */ }
  }
}
