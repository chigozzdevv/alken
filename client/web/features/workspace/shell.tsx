'use client';
import { createContext, useContext, useState } from 'react';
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
  LogOut,
  ArrowUpRight,
  Building2,
  UserRound,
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
  ['settings', 'Settings', Settings],
] as const;
const Workspace = createContext<{ user: Account; markets: Market[]; canEdit: boolean } | null>(null);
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
        <button className="text" onClick={retry}>
          Try again
        </button>
      )}
    </div>
  ) : (
    <p aria-live="polite">Loading…</p>
  );
}

export function Shell({ children }: { children: React.ReactNode }) {
  useSessionChanges();
  const session = useRead<Account>('auth/session');
  const catalog = useRead<Market[]>(session.data ? 'markets' : null);
  const action = useAction();
  const path = usePathname();
  const [menuOpen, showMenu] = useState(false);
  const user = session.data;
  const markets = catalog.data;
  if (!user || !markets)
    return (
      <main id="main" className="wrap intro">
        <Waiting error={session.error || catalog.error} retry={() => location.reload()} />
      </main>
    );
  const profileName = user.display_name || user.email;
  const canEdit = user.role !== 'viewer';
  return (
    <Workspace.Provider value={{ user, markets, canEdit }}>
      <div className="workspace">
        <aside>
          <div className="workspace-brand">
            <Logo />
            <button
              type="button"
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
              if (!canEdit && slug === 'replay') return null;
              const href = '/dashboard' + (slug ? '/' + slug : '');
              const selected = path === href || (!!slug && path.startsWith(href + '/'));
              return (
                <Link
                  key={href}
                  href={href}
                  className={slug === 'notifications' ? 'workspace-tools' : undefined}
                  onClick={() => showMenu(false)}
                  aria-current={selected ? 'page' : undefined}
                >
                  <Icon size={18} />
                  {title}
                </Link>
              );
            })}
            <a href={docs} target="_blank" rel="noopener noreferrer">
              <BookOpen size={18} /> Documentation <ArrowUpRight size={15} />
            </a>
            <button
              className="workspace-logout"
              disabled={action.busy}
              onClick={() =>
                action.run(async () => {
                  await request('auth/logout', 'POST');
                  location.replace('/login');
                })
              }
            >
              <LogOut size={18} /> Log out
            </button>
          </nav>
        </aside>
        <div className="workspace-body">
          <header>
            <div className="workspace-identity">
              <div className="organization-switch">
                <Building2 size={17} aria-hidden />
                {user.organizations.length > 1 ? (
                  <select
                    aria-label="Switch organization"
                    value={user.org}
                    disabled={action.busy}
                    onChange={(event) => {
                      const organization = event.currentTarget.value;
                      if (organization === user.org) return;
                      void action.run(async () => {
                        await request('auth/switch', 'POST', { organization });
                        location.replace('/dashboard');
                      });
                    }}
                  >
                    {user.organizations.map((org) => (
                      <option key={org.org} value={org.org}>
                        {org.name}
                      </option>
                    ))}
                  </select>
                ) : (
                  <b title={user.name}>{user.name}</b>
                )}
              </div>
              <Link
                className="workspace-profile"
                href="/dashboard/settings#profile"
                title={user.email}
              >
                <UserRound aria-hidden size={36} />
                <div>
                  <b>{profileName}</b>
                  <span>{user.role}</span>
                </div>
              </Link>
            </div>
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
