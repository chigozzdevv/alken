'use client';
import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { usePathname } from 'next/navigation';
import Link from 'next/link';
import { Logo } from '../landing/header';
import {
  request,
  useRead,
  useAction,
  useSessionChanges,
  type Account,
  type Market,
} from '@/lib/customer';
import { docs } from '@/lib/catalog';
import {
  LayoutGrid,
  Battery,
  CalendarDays,
  ChartNoAxesCombined,
  BarChart3,
  Bell,
  History,
  Settings,
  Cable,
  LogOut,
  ArrowUpRight,
  PanelLeft,
  BookOpen,
  Menu,
  X,
} from 'lucide-react';

const tools = [
  ['', 'Overview', LayoutGrid],
  ['assets', 'Assets', Battery],
  ['schedules', 'Schedules', CalendarDays],
  ['results', 'Results', ChartNoAxesCombined],
  ['markets', 'Market prices', BarChart3],
  ['replay', 'Test a schedule', History],
  ['notifications', 'Notifications', Bell],
  ['integrations', 'Integrations', Cable],
  ['settings', 'Settings', Settings],
] as const;
const Workspace = createContext<{
  user: Account;
  markets: Market[];
  canEdit: boolean;
  refreshSession: () => void;
} | null>(null);
export function useWorkspace() {
  const context = useContext(Workspace);
  if (!context) throw new Error('Missing workspace');
  return context;
}

export function Feedback({ state }: { state: ReturnType<typeof useAction> }) {
  return state.error ? (
    <p role="alert">{state.error}</p>
  ) : state.notice ? (
    <p role="status">{state.notice}</p>
  ) : null;
}

export function Waiting({ error, retry }: { error?: string; retry?: () => void }) {
  return error ? (
    <div className="stack">
      <p role="alert">{error}</p>
      {retry && (
        <button className="text" type="button" onClick={retry}>
          Try again
        </button>
      )}
    </div>
  ) : (
    <p aria-live="polite" className="workspace-loading">
      Loading…
    </p>
  );
}

function Today() {
  const format = () =>
    new Date().toLocaleDateString('en-GB', {
      weekday: 'long',
      day: 'numeric',
      month: 'short',
      year: 'numeric',
    });
  const [date, setDate] = useState(format);
  useEffect(() => {
    const update = () => setDate(format());
    const timer = window.setInterval(update, 60000);
    window.addEventListener('focus', update);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', update);
    };
  }, []);
  return <span className="workspace-today">{date}</span>;
}

export function Shell({ children }: { children: React.ReactNode }) {
  useSessionChanges();
  const session = useRead<Account>('auth/session');
  const catalog = useRead<Market[]>(session.data ? 'markets' : null);
  const action = useAction();
  const path = usePathname();
  const [compact, setCompact] = useState(false);
  useEffect(() => {
    try {
      setCompact(localStorage.getItem('alken.sidebar') === 'compact');
    } catch {}
  }, []);
  function toggleSidebar() {
    setCompact(!compact);
    try {
      localStorage.setItem('alken.sidebar', compact ? 'expanded' : 'compact');
    } catch {}
  }
  const [menuOpen, showMenu] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!menuOpen) return;
    function close(event: KeyboardEvent) {
      if (event.key !== 'Escape') return;
      showMenu(false);
      toggle.current?.focus();
    }
    document.addEventListener('keydown', close);
    return () => document.removeEventListener('keydown', close);
  }, [menuOpen]);
  useEffect(() => {
    showMenu(false);
  }, [path]);
  const user = session.data;
  const markets = catalog.data;
  if (!user || !markets)
    return (
      <main id="main" className="wrap intro">
        <Waiting error={session.error || catalog.error} retry={() => location.reload()} />
      </main>
    );
  const target = new URLSearchParams(location.search).get('workspace');
  if (target && target !== user.org) {
    const member = user.organizations.find((o) => o.org === target);
    return (
      <main className="wrap intro stack">
        <h1>{member ? 'Open ' + member.name + '?' : 'Workspace unavailable'}</h1>
        <p>
          {member
            ? 'This schedule belongs to another organization. Switching changes the workspace in all open tabs.'
            : 'Sign in with the account that received the schedule link.'}
        </p>
        <Feedback state={action} />
        <div className="actions">
          {member && (
            <button
              className="btn"
              disabled={action.busy}
              onClick={() =>
                void action.run(async () => {
                  await request('auth/switch', 'POST', { organization: member.org });
                  location.replace(location.pathname);
                })
              }
            >
              Open schedule
            </button>
          )}
          <a href="/dashboard" className="btn secondary">
            Back to dashboard
          </a>
          {!member && (
            <a
              href={'/login?next=' + encodeURIComponent(location.pathname + location.search)}
              className="text"
            >
              Switch accounts
            </a>
          )}
        </div>
      </main>
    );
  }
  const profileName = user.display_name || user.email;
  const initials =
    user.display_name
      ?.trim()
      .split(/\s+/)
      .slice(0, 2)
      .map((word) => word[0])
      .join('') || user.email.slice(0, 1);
  const canEdit = user.role !== 'viewer';
  return (
    <Workspace.Provider value={{ user, markets, canEdit, refreshSession: session.refresh }}>
      <div className="workspace" data-compact={compact}>
        <aside>
          <div className="workspace-brand">
            <Logo />
            <button
              type="button"
              ref={toggle}
              aria-expanded={menuOpen}
              aria-controls="workspace-nav"
              onClick={() => showMenu(!menuOpen)}
            >
              {menuOpen ? <X size={19} /> : <Menu size={19} />}
              {menuOpen ? 'Close' : 'Menu'}
            </button>
          </div>
          <nav id="workspace-nav" aria-label="Workspace" data-open={menuOpen}>
            {tools.map(([slug, title, Icon]) => {
              if (!canEdit && (slug === 'replay' || slug === 'integrations')) return null;
              const href = '/dashboard' + (slug ? '/' + slug : '');
              const selected = path === href || (!!slug && path.startsWith(href + '/'));
              return (
                <Link
                  key={href}
                  href={href}
                  className={slug === 'notifications' ? 'workspace-tools' : slug === 'markets' ? 'workspace-analysis' : undefined}
                  title={compact ? title : undefined}
                  onClick={() => showMenu(false)}
                  aria-current={selected ? 'page' : undefined}
                >
                  <Icon size={18} aria-hidden />
                  <span>{title}</span>
                </Link>
              );
            })}
            <a
              href={docs}
              target="_blank"
              rel="noopener noreferrer"
              title={compact ? 'Documentation' : undefined}
            >
              <BookOpen size={18} aria-hidden />
              <span>
                Documentation <ArrowUpRight size={14} aria-hidden />
              </span>
            </a>
            <button
              className="workspace-logout"
              title={compact ? 'Log out' : undefined}
              disabled={action.busy}
              onClick={() =>
                action.run(async () => {
                  await request('auth/logout', 'POST');
                  location.replace('/login');
                })
              }
            >
              <LogOut size={18} aria-hidden /> <span>Log out</span>
            </button>
          </nav>
        </aside>
        <div className="workspace-body">
          <header className="workspace-header">
            <div className="workspace-date">
              <button
                type="button"
                aria-label={compact ? 'Expand sidebar' : 'Collapse sidebar'}
                aria-expanded={!compact}
                aria-controls="workspace-nav"
                onClick={toggleSidebar}
              >
                <PanelLeft size={18} aria-hidden />
              </button>
              <Today />
            </div>
            {user.organizations.length > 1 && (
              <a
                className="workspace-scope"
                href="/dashboard/settings#organization"
                title="Switch organization"
              >
                {user.name}
              </a>
            )}
            <a
              className="workspace-profile"
              href="/dashboard/settings#profile"
              aria-label={'Profile settings for ' + profileName}
              title={user.email}
            >
              <i className="workspace-initials" aria-hidden>
                {initials.toUpperCase()}
              </i>
              <div>
                <b>{profileName}</b>
                <span>{user.role}</span>
              </div>
            </a>
          </header>
          <main id="main" className="stack">
            <Feedback state={action} />
            {children}
          </main>
        </div>
      </div>
    </Workspace.Provider>
  );
}
