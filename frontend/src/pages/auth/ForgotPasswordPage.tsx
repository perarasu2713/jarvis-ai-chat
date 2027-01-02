import { useState, type FormEvent } from 'react';
import { Link, useLocation } from 'react-router';
import { ArrowLeft, MailCheck } from 'lucide-react';
import { AuthError, forgotPassword, useAuth } from '../../lib/auth';
import { Alert, AuthShell, Field, SubmitButton } from './AuthShell';
import { ResetCodeForm } from './ResetCodeForm';

export function ForgotPasswordPage() {
  const location = useLocation();
  const [email, setEmail] = useState((location.state as { email?: string } | null)?.email || '');
  const [error, setError] = useState('');
  const [unknown, setUnknown] = useState(false);
  const [busy, setBusy] = useState(false);
  const [sentTo, setSentTo] = useState('');
  const [byCode, setByCode] = useState(useAuth.getState().config?.mail === 'gmail-relay');

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError('');
    setUnknown(false);
    if (!/^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/.test(email.trim())) {
      setError('Enter the email address you signed up with.');
      return;
    }
    setBusy(true);
    try {
      const r = await forgotPassword(email.trim());
      setByCode(!!r.code);
      setSentTo(email.trim());
    } catch (err) {
      setUnknown(err instanceof AuthError && err.status === 404);
      setError(err instanceof Error ? err.message : 'Couldn\u2019t send the email. Please try again.');
    } finally {
      setBusy(false);
    }
  };

  const back = (
    <Link to="/login" state={{ email }} className="auth-back">
      <ArrowLeft size={15} />
      Back to sign in
    </Link>
  );

  if (sentTo && byCode) return <ResetCodeForm email={sentTo} onAgain={() => setSentTo('')} footer={back} />;

  if (sentTo) {
    return (
      <AuthShell title="Check your email" footer={back}>
        <div className="auth-sent">
          <span className="auth-sent-icon">
            <MailCheck size={22} />
          </span>
          <p>
            We&rsquo;ve sent a link to reset the password to <strong>{sentTo}</strong>.
            It works once, for 30 minutes, on any device.
          </p>
          <p className="auth-muted">Can&rsquo;t find it? Check your spam folder, or try again in a minute.</p>
          <button type="button" className="auth-secondary" onClick={() => setSentTo('')}>
            Send another link
          </button>
        </div>
      </AuthShell>
    );
  }

  return (
    <AuthShell
      title="Reset your password"
      subtitle={`Enter the email you use for Jarvis and we\u2019ll send you a ${byCode ? 'code' : 'link'} to choose a new password.`}
      footer={back}
    >
      {error && (
        <Alert>
          {error}
          {unknown && (
            <>
              {' '}
              <Link to="/register" state={{ email: email.trim() }} className="auth-link">Create an account</Link>
            </>
          )}
        </Alert>
      )}
      <form onSubmit={submit} noValidate className="auth-form">
        <Field
          label="Email"
          name="email"
          type="email"
          autoComplete="email"
          autoFocus
          value={email}
          onChange={(e) => { setEmail(e.target.value); setError(''); setUnknown(false); }}
          placeholder="you@example.com"
        />
        <SubmitButton busy={busy}>{busy ? 'Sending' : byCode ? 'Send code' : 'Send reset link'}</SubmitButton>
      </form>
    </AuthShell>
  );
}
