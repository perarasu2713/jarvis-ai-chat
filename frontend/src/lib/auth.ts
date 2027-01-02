/**
 * Jarvis accounts in the browser: who is signed in, and the calls behind the
 * sign-in, sign-up, Google and password-reset screens.
 *
 * The session itself is an HttpOnly cookie set by the server; this code never
 * sees or stores it.
 */
import { create } from 'zustand';
import { useOwnServerOnly } from './api';
import { clearUserData, flushAll, loadUserData, setUserScope } from './userScope';

export interface AuthUser {
  id: number;
  name: string;
  email: string;
  is_owner: boolean;
  has_password: boolean;
  google: boolean;
}

export interface AuthConfig {
  google_client_id: string;
  mail: 'gmail' | 'gmail-relay' | 'formspree' | 'none';
  has_users: boolean;
  /** opened through a public link */
  remote?: boolean;
  /** a cloud host: no local models, so no Private mode */
  cloud?: boolean;
}

type Status = 'loading' | 'signed-out' | 'signed-in';

interface AuthState {
  status: Status;
  user: AuthUser | null;
  config: AuthConfig | null;
  /** set once per day on the first sign-in; the welcome screen reads it */
  welcome: string;
  /** shown on the sign-in page (e.g. "Account created") */
  notice: string;
  setNotice: (n: string) => void;
  clearWelcome: () => void;
}

export const useAuth = create<AuthState>((set) => ({
  status: 'loading',
  user: null,
  config: null,
  welcome: '',
  notice: '',
  setNotice: (notice) => set({ notice }),
  clearWelcome: () => set({ welcome: '' }),
}));

export class AuthError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function call<T>(path: string, body?: unknown, method = body === undefined ? 'GET' : 'POST'): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: 'same-origin',
    });
  } catch {
    throw new AuthError("Can't reach Jarvis. Check that the server is running.", 0);
  }
  let data: Record<string, unknown> = {};
  try {
    data = await res.json();
  } catch { /* empty body */ }
  if (!res.ok) {
    const detail = typeof data.detail === 'string' ? data.detail : 'Something went wrong. Please try again.';
    throw new AuthError(detail, res.status);
  }
  return data as T;
}

function localToday(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** Load this user's chats, then show the app (and the welcome once a day). */
async function enter(user: AuthUser): Promise<void> {
  setUserScope(user.id);
  await loadUserData(user.is_owner);
  const [{ useAppStore }, { reloadAttachments }] = await Promise.all([
    import('./store'),
    import('./chatFiles'),
  ]);
  useAppStore.getState().loadConversations();
  reloadAttachments();
  let welcome = '';
  try {
    const w = await call<{ first_today: boolean; name: string }>('/v1/auth/welcome', { today: localToday() });
    if (w.first_today) welcome = w.name;
  } catch { /* the welcome is a nicety */ }
  useAuth.setState({ status: 'signed-in', user, welcome });
}

export async function startAuth(): Promise<void> {
  const config = await call<AuthConfig>('/v1/auth/config').catch(() => null);
  useAuth.setState({ config });
  if (config?.cloud) {
    useOwnServerOnly(true);
    const { useAppStore } = await import('./store');
    const { settings, updateSettings } = useAppStore.getState();
    if (settings.apiUrl || settings.apiKey) updateSettings({ apiUrl: '', apiKey: '' });
  }
  try {
    const { user } = await call<{ user: AuthUser }>('/v1/auth/me');
    await enter(user);
  } catch {
    setUserScope(null);
    useAuth.setState({ status: 'signed-out', user: null });
  }
}

export async function register(name: string, email: string, password: string, confirm: string): Promise<string> {
  const r = await call<{ email: string }>('/v1/auth/register', { name, email, password, confirm });
  useAuth.setState((s) => ({ config: s.config ? { ...s.config, has_users: true } : s.config }));
  return r.email;
}

export async function login(email: string, password: string, remember: boolean): Promise<void> {
  const { user } = await call<{ user: AuthUser }>('/v1/auth/login', { email, password, remember });
  await enter(user);
}

export async function loginWithGoogleToken(accessToken: string, remember: boolean): Promise<void> {
  const { user } = await call<{ user: AuthUser }>('/v1/auth/google', { access_token: accessToken, remember });
  await enter(user);
}

export async function logout(): Promise<void> {
  await flushAll();
  try {
    await call('/v1/auth/logout', {});
  } catch { /* already signed out */ }
  signedOutLocally();
}

/** Forget everything about the user in this browser tab. */
export async function signedOutLocally(notice = ''): Promise<void> {
  clearUserData();
  setUserScope(null);
  const [{ useAppStore }, { reloadAttachments }] = await Promise.all([
    import('./store'),
    import('./chatFiles'),
  ]);
  useAppStore.getState().loadConversations();
  reloadAttachments();
  useAuth.setState({ status: 'signed-out', user: null, welcome: '', notice });
}

export function forgotPassword(email: string): Promise<{ ok: boolean; method: string; code?: boolean }> {
  return call('/v1/auth/forgot', { email });
}

/** the email held a 6-digit code instead of a link */
export function resetPasswordByCode(email: string, code: string, password: string, confirm: string): Promise<{ ok: boolean; email: string }> {
  return call('/v1/auth/reset-code', { email, code, password, confirm });
}

export function checkResetToken(token: string): Promise<{ ok: boolean; email: string }> {
  return call(`/v1/auth/reset/check?token=${encodeURIComponent(token)}`);
}

export function resetPassword(token: string, password: string, confirm: string): Promise<{ ok: boolean; email: string }> {
  return call('/v1/auth/reset', { token, password, confirm });
}

// ── an expired session anywhere in the app returns to the sign-in page ──

let watching = false;

export function watchForSignOut(): void {
  if (watching || typeof window === 'undefined') return;
  watching = true;
  const original = window.fetch.bind(window);
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const res = await original(input, init);
    if (res.status === 401 && useAuth.getState().status === 'signed-in') {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      const path = new URL(url, window.location.origin);
      if (path.origin === window.location.origin && /^\/(v1|api)\//.test(path.pathname) && !path.pathname.startsWith('/v1/auth/')) {
        void signedOutLocally('Your session ended. Please sign in again.');
      }
    }
    return res;
  };
}

// ── password rules (same as the server) ─────────────────────────────────

export function passwordChecks(pw: string) {
  return [
    { ok: pw.length >= 8, label: 'At least 8 characters' },
    { ok: /[A-Za-z]/.test(pw) && /\d/.test(pw), label: 'Letters and numbers' },
  ];
}
