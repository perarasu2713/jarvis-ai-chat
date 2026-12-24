import { useEffect, useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router';
import { checkResetToken, passwordChecks, resetPassword, signedOutLocally, useAuth } from '../../lib/auth';
import { Alert, AuthShell, Checklist, PasswordField, SubmitButton } from './AuthShell';

export function ResetPasswordPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const token = params.get('token') || '';
  const status = useAuth((s) => s.status);
  const [state, setState] = useState<'checking' | 'ready' | 'invalid' | 'done'>('checking');
  const [maskedEmail, setMaskedEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!token) {
      setState('invalid');
      return;
    }
    checkResetToken(token)
      .then((r) => {
        setMaskedEmail(r.email);
        setState('ready');
      })
      .catch((e) => {
        setError(e instanceof Error ? e.message : 'This reset link isn\u2019t valid.');
        setState('invalid');
      });
  }, [token]);

  const checks = passwordChecks(password);
  const mismatch = confirm.length > 0 && confirm !== password;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError('');
    if (!checks.every((c) => c.ok)) return setError('Choose a password with at least 8 characters, using letters and numbers.');
    if (confirm !== password) return setError('The two passwords don\u2019t match.');
    setBusy(true);
    try {
      const r = await resetPassword(token, password, confirm);
      // a reset signs out everywhere, including this browser
      if (status === 'signed-in') await signedOutLocally();
      useAuth.getState().setNotice('Password changed. Sign in with your new password.');
      setState('done');
      navigate('/login', { replace: true, state: { email: r.email } });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Couldn\u2019t change the password. Please try again.');
      setBusy(false);
    }
  };

  if (state === 'checking') {
    return (
      <AuthShell title="Reset your password" subtitle="Checking your link">
        <div className="auth-loading" aria-busy="true" />
      </AuthShell>
    );
  }

  if (state === 'invalid') {
    return (
      <AuthShell
        title="This link has expired"
        subtitle="Reset links work once, for 30 minutes. Ask for a new one and use the latest email."
        footer={<Link to="/login">Back to sign in</Link>}
      >
        {error && error !== 'This reset link has expired or was already used. Ask for a new one.' && (
          <Alert>{error}</Alert>
        )}
        <Link to="/forgot-password" className="auth-primary is-link">
          Send a new link
        </Link>
      </AuthShell>
    );
  }

  return (
    <AuthShell
      title="Choose a new password"
      subtitle={
        <>
          For <strong>{maskedEmail}</strong>. You&rsquo;ll be signed out on other devices.
        </>
      }
      footer={<Link to="/login">Back to sign in</Link>}
    >
      {error && <Alert>{error}</Alert>}
      <form onSubmit={submit} noValidate className="auth-form">
        <PasswordField
          label="New password"
          name="new-password"
          autoComplete="new-password"
          autoFocus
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
      </form>
    </AuthShell>
  );
}
