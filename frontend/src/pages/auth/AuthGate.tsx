import { useEffect, type ReactNode } from 'react';
import { Navigate, Route, Routes, useLocation } from 'react-router';
import { startAuth, useAuth, watchForSignOut } from '../../lib/auth';
import { Halo } from '../../components/ui/Halo';
import { LoginPage } from './LoginPage';
import { RegisterPage } from './RegisterPage';
import { ForgotPasswordPage } from './ForgotPasswordPage';
import { ResetPasswordPage } from './ResetPasswordPage';
import { WelcomeScreen } from './WelcomeScreen';

const AUTH_PATHS = ['/login', '/register', '/forgot-password'];

/** Only signed-in users see Jarvis; everyone else sees the account screens. */
export function AuthGate({ children }: { children: ReactNode }) {
  const status = useAuth((s) => s.status);
  const hasUsers = useAuth((s) => s.config?.has_users ?? true);
  const location = useLocation();

  useEffect(() => {
    watchForSignOut();
    void startAuth();
  }, []);

  // the reset link works whether or not someone is signed in
  if (location.pathname === '/reset-password') {
    if (status === 'loading') return <Splash />;
    return <ResetPasswordPage />;
  }

  if (status === 'loading') return <Splash />;

  if (status === 'signed-out') {
    return (
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<RegisterPage />} />
        <Route path="/forgot-password" element={<ForgotPasswordPage />} />
        <Route path="*" element={<Navigate to={hasUsers ? '/login' : '/register'} replace />} />
      </Routes>
    );
  }

  if (AUTH_PATHS.includes(location.pathname)) return <Navigate to="/" replace />;

  return (
    <>
      {children}
      <WelcomeScreen />
    </>
  );
}

function Splash() {
  return (
    <div className="auth-splash" aria-busy="true" aria-label="Loading Jarvis">
      <Halo size={44} active />
    </div>
  );
}
