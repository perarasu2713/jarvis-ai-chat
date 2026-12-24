import { useState, type FormEvent } from 'react';
import { Link, useLocation } from 'react-router';
import { ArrowLeft, MailCheck } from 'lucide-react';
import { forgotPassword } from '../../lib/auth';
import { Alert, AuthShell, Field, SubmitButton } from './AuthShell';

export function ForgotPasswordPage() {
  const location = useLocation();
  const [email, setEmail] = useState((location.state as { email?: string } | null)?.email || '');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [sentTo, setSentTo] = useState('');

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError('');
    if (!/^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/.test(email.trim())) {
      setError('Enter the email address you signed up with.');
      return;
    }
    setBusy(true);
    try {
      await forgotPassword(email.trim());
      setSentTo(email.trim());
    } catch (err) {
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

  if (sentTo) {
    return (
      <AuthShell title="Check your email" footer={back}>
        <div className="auth-sent">
          <span className="auth-sent-icon">
            <MailCheck size={22} />
          </span>
          <p>
            If an account exists for <strong>{sentTo}</strong>, we&rsquo;ve sent a link to reset the password.
            The link works once, for 30 minutes.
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
      subtitle="Enter the email you use for Jarvis and we\u2019ll send you a link to choose a new password."
      footer={back}
    >
      {error && <Alert>{error}</Alert>}
      <form onSubmit={submit} noValidate className="auth-form">
        <Field
          label="Email"
          name="email"
          type="email"
          autoComplete="email"
          autoFocus
          value={email}
          onChange={(e) => { setEmail(e.target.value); setError(''); }}
          placeholder="you@example.com"
        />
        <SubmitButton busy={busy}>{busy ? 'Sending' : 'Send reset link'}</SubmitButton>
      </form>
    </AuthShell>
  );
}
