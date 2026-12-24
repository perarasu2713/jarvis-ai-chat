import { useEffect, useState } from 'react';
import { loginWithGoogleToken, useAuth } from '../../lib/auth';
import { googleAccessToken, preloadGoogle } from '../../lib/google';

/** Shared "Continue with Google" behaviour for the sign-in and sign-up pages. */
export function useGoogleSignIn(onError: (message: string) => void) {
  const clientId = useAuth((s) => s.config?.google_client_id || '');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (clientId) preloadGoogle();
  }, [clientId]);

  const start = async (remember = true) => {
    if (!clientId) {
      onError(
        'Google sign-in isn\u2019t set up on this Jarvis yet. The owner needs to add a Google client ID (see the setup steps).',
      );
      return;
    }
    if (window.location.hostname !== 'localhost' && window.location.hostname.match(/^\d+\.\d+\.\d+\.\d+$/)) {
      onError('Google sign-in only works at http://localhost:8000. Open Jarvis at that address and try again.');
      return;
    }
    setBusy(true);
    onError('');
    try {
      const token = await googleAccessToken(clientId);
      await loginWithGoogleToken(token, remember);
    } catch (e) {
      onError(e instanceof Error ? e.message : 'Google sign-in failed. Please try again.');
    } finally {
      setBusy(false);
    }
  };

  return { start, busy };
}
