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

async function putServer(key: SyncedKey, value: string): Promise<boolean> {
  try {
    const res = await fetch(`/v1/me/data/${key}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ value }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

/** Save locally now and send to the server shortly after (batched). */
export function saveScoped(key: SyncedKey, value: string): void {
  const k = scopedKey(key);
  if (!k) return;
  try {
    localStorage.setItem(k, value);
    localStorage.setItem(stampKey(key), String(Date.now()));
    // until the server has it: a page refresh right now must keep this copy
    localStorage.setItem(`${stampKey(key)}:unsent`, '1');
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
  const ok = await putServer(key, value);
  if (ok) {
    try {
      // (something newer may have been saved while this was being sent)
      if (!pending.has(key)) localStorage.removeItem(`${stampKey(key)}:unsent`);
    } catch { /* ignore */ }
  } else {
    try {
      localStorage.setItem(`${stampKey(key)}:unsent`, '1');
    } catch { /* ignore */ }
  }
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
      if (await putServer(key, localValue)) {
        try { localStorage.removeItem(`${stampKey(key)}:unsent`); } catch { /* ignore */ }
      }
      continue;
    }
    if (server.value != null) {
      try {
        localStorage.setItem(local, server.value);
        localStorage.setItem(stampKey(key), String(Math.round(server.updated * 1000)));
      } catch { /* ignore */ }
    }
  }
}

/** Sign-out: remove this user's chats from the browser (the server keeps them). */
export function clearUserData(): void {
  if (!scope) return;
  for (const key of Object.keys(LOCAL) as SyncedKey[]) {
    try {
      localStorage.removeItem(scopedKey(key));
      localStorage.removeItem(stampKey(key));
      localStorage.removeItem(`${stampKey(key)}:unsent`);
    } catch { /* ignore */ }
  }
}
