import { useState, type FormEvent } from 'react';
import { Link, useLocation } from 'react-router';
import { login, useAuth } from '../../lib/auth';
import { Alert, AuthShell, Divider, Field, GoogleButton, PasswordField, SubmitButton } from './AuthShell';
import { useGoogleSignIn } from './useGoogle';

export function LoginPage() {
  const location = useLocation();
  const notice = useAuth((s) => s.notice);
  const setNotice = useAuth((s) => s.setNotice);
  const [email, setEmail] = useState((location.state as { email?: string } | null)?.email || '');
  const [password, setPassword] = useState('');
  const [remember, setRemember] = useState(true);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const google = useGoogleSignIn(setError);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError('');
    if (!email.trim() || !password) {
      setError('Enter your email and password.');
      return;
    }
    setBusy(true);
    try {
      await login(email, password, remember);
      setNotice('');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed. Please try again.');
      setBusy(false);
    }
  };

  return (
    <AuthShell
      title="Sign in to Jarvis"
      subtitle="Welcome back. Sign in to pick up where you left off."
      footer={
        <>
          New to Jarvis? <Link to="/register" onClick={() => setNotice('')}>Create an account</Link>
        </>
      }
    >
      {notice && !error && <Alert kind="success">{notice}</Alert>}
      {error && <Alert>{error}</Alert>}
      <form onSubmit={submit} noValidate className="auth-form">
        <Field
          label="Email"
          name="email"
          type="email"
          autoComplete="email"
          autoFocus={!email}
          value={email}
          onChange={(e) => { setEmail(e.target.value); setError(''); }}
          placeholder="you@example.com"
        />
        <PasswordField
          label="Password"
          name="password"
          autoComplete="current-password"
          autoFocus={!!email}
          value={password}
          onChange={(e) => { setPassword(e.target.value); setError(''); }}
        />
        <div className="auth-row">
          <label className="auth-check">
            <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
            Keep me signed in
          </label>
          <Link to="/forgot-password" state={{ email }} className="auth-link">
            Forgot password?
          </Link>
        </div>
        <SubmitButton busy={busy}>{busy ? 'Signing in' : 'Sign in'}</SubmitButton>
      </form>
      <Divider />
      <GoogleButton onClick={() => void google.start(remember)} busy={google.busy} />
    </AuthShell>
  );
}
