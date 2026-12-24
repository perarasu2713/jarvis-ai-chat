/**
 * "Continue with Google" using Google Identity Services (token model).
 *
 * Opens Google's own sign-in popup; Google gives back a short-lived access
 * token made for this app's client id. The server checks that token with
 * Google before signing anyone in (see server/accounts.py).
 */

interface TokenResponse {
  access_token?: string;
  error?: string;
  error_description?: string;
}

interface GoogleOAuth2 {
  initTokenClient(config: {
    client_id: string;
    scope: string;
    prompt?: string;
    callback: (r: TokenResponse) => void;
    error_callback?: (e: { type: string; message?: string }) => void;
  }): { requestAccessToken: (o?: { prompt?: string }) => void };
}

declare global {
  interface Window {
    google?: { accounts?: { oauth2?: GoogleOAuth2 } };
  }
}

let loading: Promise<void> | null = null;

function loadScript(): Promise<void> {
  if (window.google?.accounts?.oauth2) return Promise.resolve();
  if (loading) return loading;
  loading = new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = 'https://accounts.google.com/gsi/client';
    s.async = true;
    s.onload = () => resolve();
    s.onerror = () => {
      loading = null;
      reject(new Error("Couldn't load Google sign-in. Check your internet connection."));
    };
    document.head.appendChild(s);
  });
  return loading;
}

/** Start loading early (when the page shows the button). */
export function preloadGoogle(): void {
  void loadScript().catch(() => {});
}

/** Ask Google for an access token; resolves with it, or rejects with a clear message. */
export async function googleAccessToken(clientId: string): Promise<string> {
  await loadScript();
  const oauth2 = window.google?.accounts?.oauth2;
  if (!oauth2) throw new Error("Google sign-in didn't load. Refresh the page and try again.");
  return new Promise((resolve, reject) => {
    const client = oauth2.initTokenClient({
      client_id: clientId,
      scope: 'openid email profile',
      callback: (r) => {
        if (r.access_token) resolve(r.access_token);
        else reject(new Error(r.error === 'access_denied' ? 'Google sign-in was cancelled.' : r.error_description || 'Google sign-in failed.'));
      },
      error_callback: (e) => {
        reject(
          new Error(
            e.type === 'popup_closed'
              ? 'Google sign-in was cancelled.'
              : e.type === 'popup_failed_to_open'
                ? 'Your browser blocked the Google window. Allow pop-ups for this page and try again.'
                : 'Google sign-in failed. Please try again.',
          ),
        );
      },
    });
    client.requestAccessToken({ prompt: 'select_account' });
  });
}
