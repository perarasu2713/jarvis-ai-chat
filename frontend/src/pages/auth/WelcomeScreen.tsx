import { useEffect, useState } from 'react';
import { useAuth } from '../../lib/auth';
import { Halo } from '../../components/ui/Halo';

function partOfDay(): string {
  const h = new Date().getHours();
  if (h < 5) return 'Hello';
  if (h < 12) return 'Good morning';
  if (h < 17) return 'Good afternoon';
  return 'Good evening';
}

/** Shown on the first sign-in of each day. */
export function WelcomeScreen() {
  const name = useAuth((s) => s.welcome);
  const clear = useAuth((s) => s.clearWelcome);
  const [leaving, setLeaving] = useState(false);

  useEffect(() => {
    if (!name) return;
    setLeaving(false);
    const t = setTimeout(() => setLeaving(true), 3800);
    return () => clearTimeout(t);
  }, [name]);

  useEffect(() => {
    if (!leaving) return;
    const t = setTimeout(clear, 450);
    return () => clearTimeout(t);
  }, [leaving, clear]);

  if (!name) return null;
  const first = name.split(/\s+/)[0];

  return (
    <div
      className={`welcome-screen${leaving ? ' is-leaving' : ''}`}
      role="dialog"
      aria-modal="true"
      aria-labelledby="welcome-title"
      onClick={() => setLeaving(true)}
      onKeyDown={(e) => e.key === 'Escape' && setLeaving(true)}
    >
      <div className="welcome-inner">
        <Halo size={64} active />
        <h1 id="welcome-title" className="welcome-screen-title">
          {partOfDay()}, {first}
        </h1>
        <p className="welcome-screen-line">Good to see you. What shall we work on today?</p>
        <button
          type="button"
          className="auth-primary welcome-go"
          autoFocus
          onClick={(e) => {
            e.stopPropagation();
            setLeaving(true);
          }}
        >
          Start
        </button>
      </div>
    </div>
  );
}
