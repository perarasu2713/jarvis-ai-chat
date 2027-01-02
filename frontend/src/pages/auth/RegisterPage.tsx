import { useState, type FormEvent } from 'react';
import { Link, useLocation, useNavigate } from 'react-router';
import { passwordChecks, register, useAuth } from '../../lib/auth';
import {
  Alert,
  AuthShell,
  Checklist,
  Divider,
  Field,
  GoogleButton,
  PasswordField,
  SubmitButton,
} from './AuthShell';
import { useGoogleSignIn } from './useGoogle';

export function RegisterPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const setNotice = useAuth((s) => s.setNotice);
  const firstAccount = useAuth((s) => s.config && !s.config.has_users);
  const [name, setName] = useState('');
  const [email, setEmail] = useState((location.state as { email?: string } | null)?.email || '');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState('');
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const google = useGoogleSignIn(setError);

  const checks = passwordChecks(password);
  const strong = checks.every((c) => c.ok);
  const emailOk = /^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/.test(email.trim());
  const mismatch = confirm.length > 0 && confirm !== password;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setTouched(true);
    setError('');
    if (!name.trim()) return setError('Please enter your name.');
    if (!emailOk) return setError('Please enter a valid email address.');
    if (!strong) return setError('Choose a password with at least 8 characters, using letters and numbers.');
    if (confirm !== password) return setError('The two passwords don\u2019t match.');
    setBusy(true);
    try {
      const saved = await register(name, email, password, confirm);
      setNotice('Your account is ready. Sign in to continue.');
      navigate('/login', { replace: true, state: { email: saved } });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Couldn\u2019t create the account. Please try again.');
      setBusy(false);
    }
  };

  return (
    <AuthShell
      title="Create your Jarvis account"
      subtitle={
        firstAccount
          ? 'You\u2019re the first person here, so this account will own this Jarvis.'
          : 'It takes a few seconds. Your chats stay private to your account.'
      }
      footer={
        <>
          Already have an account? <Link to="/login">Sign in</Link>
        </>
      }
    >
      {error && <Alert>{error}</Alert>}
      <form onSubmit={submit} noValidate className="auth-form">
        <Field
          label="Name"
          name="name"
          autoComplete="name"
          autoFocus
          value={name}
          onChange={(e) => { setName(e.target.value); setError(''); }}
          placeholder="What should Jarvis call you?"
          error={touched && !name.trim() ? 'Please enter your name.' : undefined}
        />
        <Field
          label="Email"
          name="email"
          type="email"
          autoComplete="email"
          value={email}
          onChange={(e) => { setEmail(e.target.value); setError(''); }}
          placeholder="you@example.com"
          error={touched && !emailOk ? 'Enter a valid email address.' : undefined}
        />
        <PasswordField
          label="Password"
          name="new-password"
          autoComplete="new-password"
          value={password}
          onChange={(e) => { setPassword(e.target.value); setError(''); }}
          hint={<Checklist items={checks} />}
        />
        <PasswordField
          label="Confirm password"
          name="confirm-password"
          autoComplete="new-password"
          value={confirm}
          onChange={(e) => { setConfirm(e.target.value); setError(''); }}
          error={mismatch ? 'The passwords don\u2019t match yet.' : undefined}
          hint={
            confirm && !mismatch ? <p className="auth-field-ok">Passwords match</p> : undefined
          }
        />
        <SubmitButton busy={busy}>{busy ? 'Creating account' : 'Create account'}</SubmitButton>
      </form>
      <Divider />
      <GoogleButton onClick={() => void google.start(true)} busy={google.busy} />
      <p className="auth-fineprint">
        Accounts are stored on the computer running Jarvis. Passwords are kept only as secure hashes.
      </p>
    </AuthShell>
  );
}
