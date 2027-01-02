import { useState, type FormEvent, type ReactNode } from 'react';
import { useNavigate } from 'react-router';
import { passwordChecks, resetPasswordByCode, signedOutLocally, useAuth } from '../../lib/auth';
import { Alert, AuthShell, Checklist, Divider, Field, GoogleButton, PasswordField, SubmitButton } from './AuthShell';
import { useGoogleSignIn } from './useGoogle';

/** After "Forgot password" when the email carries a 6-digit code, not a link. */
export function ResetCodeForm({ email, onAgain, footer }: { email: string; onAgain: () => void; footer: ReactNode }) {
  const navigate = useNavigate();
  const signedIn = useAuth((s) => s.status === 'signed-in');
  const hasGoogle = useAuth((s) => !!s.config?.google_client_id);
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const google = useGoogleSignIn(setError);

  const checks = passwordChecks(password);
  const mismatch = confirm.length > 0 && confirm !== password;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError('');
    if (code.length !== 6) return setError('Enter the 6-digit code from the email.');
    if (!checks.every((c) => c.ok)) return setError('Choose a password with at least 8 characters, using letters and numbers.');
    if (confirm !== password) return setError('The two passwords don\u2019t match.');
    setBusy(true);
    try {
      const r = await resetPasswordByCode(email, code, password, confirm);
      if (signedIn) await signedOutLocally();
      useAuth.getState().setNotice('Password changed. Sign in with your new password.');
      navigate('/login', { replace: true, state: { email: r.email } });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Couldn\u2019t change the password. Please try again.');
      setBusy(false);
    }
  };

  return (
    <AuthShell
      title="Enter your code"
      subtitle={
        <>
          We sent a 6-digit code to <strong>{email}</strong>. It can take a minute. Check your spam folder too.
        </>
      }
      footer={footer}
    >
      {error && <Alert>{error}</Alert>}
      <form onSubmit={submit} noValidate className="auth-form">
        <Field
          label="Code"
          name="code"
          inputMode="numeric"
          autoComplete="one-time-code"
          autoFocus
          value={code}
          onChange={(e) => { setCode(e.target.value.replace(/\D/g, '').slice(0, 6)); setError(''); }}
          placeholder="123456"
        />
        <PasswordField
          label="New password"
          name="new-password"
          autoComplete="new-password"
          value={password}
          onChange={(e) => { setPassword(e.target.value); setError(''); }}
          hint={<Checklist items={checks} />}
        />
        <PasswordField
          label="Confirm new password"
          name="confirm-password"
          autoComplete="new-password"
          value={confirm}
          onChange={(e) => { setConfirm(e.target.value); setError(''); }}
          error={mismatch ? 'The passwords don\u2019t match yet.' : undefined}
          hint={confirm && !mismatch ? <p className="auth-field-ok">Passwords match</p> : undefined}
        />
        <SubmitButton busy={busy}>{busy ? 'Saving' : 'Save new password'}</SubmitButton>
        <button type="button" className="auth-secondary" onClick={onAgain}>Send another code</button>
      </form>
      {hasGoogle && (
        <>
          <Divider />
          <p className="auth-muted">If this is a Google email, you can open the same account without a password.</p>
          <GoogleButton onClick={() => void google.start()} busy={google.busy} />
        </>
      )}
    </AuthShell>
  );
}
