import { useEffect, useRef, useState } from 'react';
import { LogOut } from 'lucide-react';
import { logout, useAuth } from '../../lib/auth';

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] || '') + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase() || '?';
}

/** The signed-in person, at the bottom of the sidebar, with Sign out. */
export function AccountMenu() {
  const user = useAuth((s) => s.user);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !ref.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', close);
    };
  }, [open]);

  if (!user) return null;
  return (
    <div className="side-account" ref={ref}>
      {open && (
        <div className="side-account-menu" role="menu">
          <button
            type="button"
            role="menuitem"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              await logout();
            }}
          >
            <LogOut size={15} />
            {busy ? 'Signing out' : 'Sign out'}
          </button>
        </div>
      )}
      <button
        type="button"
        className="side-account-btn"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <span className="side-avatar" aria-hidden="true">{initials(user.name)}</span>
        <span className="min-w-0 flex-1">
          <span className="side-account-name block truncate">{user.name}</span>
          <span className="side-account-email block truncate">{user.email}</span>
        </span>
      </button>
    </div>
  );
}
