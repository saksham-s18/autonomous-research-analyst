import { Link, useLocation } from 'react-router-dom';
import './AppShell.css';

interface AppShellProps {
  children: React.ReactNode;
}

export function AppShell({ children }: AppShellProps) {
  const location = useLocation();

  return (
    <div className="shell">
      <header className="shell__header">
        <div className="shell__header-inner">
          <Link to="/" className="shell__wordmark">
            <span className="shell__wordmark-primary">Research</span>
            <span className="shell__wordmark-secondary">Analyst</span>
          </Link>
          <nav className="shell__nav" aria-label="Primary navigation">
            <Link
              to="/"
              className={`shell__nav-link ${location.pathname === '/' ? 'shell__nav-link--active' : ''}`}
            >
              New Research
            </Link>
            <Link
              to="/sessions"
              className={`shell__nav-link ${location.pathname.startsWith('/sessions') ? 'shell__nav-link--active' : ''}`}
            >
              Sessions
            </Link>
          </nav>
        </div>
      </header>
      <main className="shell__main">{children}</main>
    </div>
  );
}
