'use client';

import { useEffect, useState } from 'react';
import styles from './settings.module.css';
import { sendResetLink } from '@/features/auth/recovery';
import { useAction, useRead, request, type Usage } from '@/lib/customer';
import { Feedback, Waiting, useWorkspace } from '@/features/workspace/shell';

type Member = { email: string; role: string; user: string };
type Invitation = {
  id: string;
  email: string;
  role: string;
  expires: number;
  status: 'queued' | 'sent' | 'failed';
};

function Profile() {
  const { user, refreshSession } = useWorkspace();
  const profile = useAction();
  const password = useAction();
  return (
    <section className="panel stack">
      <h2>Profile</h2>
      <p>{user.email}</p>
      <form
        className="filters"
        onSubmit={(event) => {
          event.preventDefault();
          const name = new FormData(event.currentTarget).get('display_name');
          void profile.run(async () => {
            await request('auth/profile', 'POST', { display_name: name });
            refreshSession();
            return 'Profile saved.';
          });
        }}
      >
        <label>
          Full name
          <input
            required
            name="display_name"
            autoComplete="name"
            maxLength={80}
            defaultValue={user.display_name ?? ''}
          />
        </label>
        <button className="btn secondary" disabled={profile.busy}>
          Save profile
        </button>
      </form>
      <Feedback state={profile} />
      <div className="row">
        <b>Password</b>
        <button
          className="text"
          disabled={password.busy || !!password.notice}
          onClick={() =>
            void password.run(async () => {
              await sendResetLink(user.email);
              return 'Check your email for a password reset link. It expires in 30 minutes.';
            })
          }
        >
          {password.busy ? 'Sending…' : 'Send reset link'}
        </button>
      </div>
      <Feedback state={password} />
    </section>
  );
}

function Team() {
  const members = useRead<Member[]>('team');
  const invitations = useRead<Invitation[]>('team/invitations');
  const action = useAction();
  useEffect(() => {
    if (!invitations.data?.some((invite) => invite.status === 'queued')) return;
    const timer = setTimeout(invitations.refresh, 5000);
    return () => clearTimeout(timer);
  }, [invitations.data, invitations.refresh]);
  function remove(path: string) {
    if (confirm('Remove this access?'))
      void action.run(async () => {
        await request(path, 'DELETE');
        members.refresh();
        invitations.refresh();
        return 'Access removed.';
      });
  }
  return (
    <section className="panel stack">
      <h2>Team</h2>
      {!members.data ? (
        <Waiting error={members.error} retry={members.refresh} />
      ) : (
        members.data.map((m) => (
          <div key={m.user} className="row">
            <div>
              {m.email} · {m.role}
            </div>
            {m.role !== 'owner' && (
              <button className="text danger" onClick={() => remove('team/' + m.user)}>
                Remove
              </button>
            )}
          </div>
        ))
      )}
      <form
        className="filters"
        onSubmit={(event) => {
          event.preventDefault();
          const form = event.currentTarget;
          const values = Object.fromEntries(new FormData(form));
          void action.run(async () => {
            await request('team/invitations', 'POST', values);
            form.reset();
            invitations.refresh();
          });
        }}
      >
        <label>
          Invite by email
          <input type="email" name="email" autoComplete="off" maxLength={240} required />
        </label>
        <label>
          Invite role
          <select name="role">
            <option value="viewer">Viewer</option>
            <option value="editor">Editor</option>
          </select>
        </label>
        <button className="btn" disabled={action.busy}>
          Send invitation
        </button>
      </form>
      <small>
        Viewers can review schedules and results. Editors can also manage equipment, private
        schedules and webhooks. Invitations expire after 24 hours.
      </small>
      {invitations.error && <p role="alert">{invitations.error}</p>}
      {invitations.data?.map((i) => (
        <div key={i.id} className="row">
          <div>
            <b>{i.email}</b>
            <p>
              {i.role} ·{' '}
              {i.status === 'failed'
                ? 'Send failed. Cancel to try again.'
                : i.status === 'queued'
                  ? 'Sending invitation…'
                  : 'Invited · Expires ' + new Date(i.expires * 1000).toLocaleString()}
            </p>
          </div>
          <button className="text danger" onClick={() => remove('team/invitations/' + i.id)}>
            Cancel invitation
          </button>
        </div>
      ))}
      <Feedback state={action} />
    </section>
  );
}

function Organization() {
  const { user, refreshSession } = useWorkspace();
  const owner = user.role === 'owner';
  const action = useAction();
  return (
    <section className="panel stack">
      <h2>Organization</h2>
      <p>
        {user.name} · {user.role}
      </p>
      {user.organizations.length > 1 && (
        <label>
          Switch organization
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
        </label>
      )}
      {owner && (
        <form
          className="filters"
          onSubmit={(event) => {
            event.preventDefault();
            const name = new FormData(event.currentTarget).get('name');
            void action.run(async () => {
              await request('organization', 'PUT', { name });
              refreshSession();
              return 'Organization name saved.';
            });
          }}
        >
          <label>
            Organization name
            <input name="name" defaultValue={user.name} required />
          </label>
          <button disabled={action.busy} className="btn secondary">
            Save name
          </button>
        </form>
      )}
      <Feedback state={action} />
    </section>
  );
}

function UsagePanel() {
  const usage = useRead<Usage>('billing/usage');
  return (
    <section className="panel stack">
      <h2>Usage and billing</h2>
      {usage.data ? (
        <>
          <p>
            {usage.data.active_assets} active assets · {usage.data.registered_mw} MW registered
          </p>
          <p>Free pilot · Amount due {usage.data.amount_due}. Automatic charges are off.</p>
        </>
      ) : (
        <Waiting error={usage.error} retry={usage.refresh} />
      )}
    </section>
  );
}

export default function Settings() {
  const { user } = useWorkspace();
  const [tab, setTab] = useState('profile');
  useEffect(() => {
    function select() {
      setTab(location.hash.slice(1));
    }
    select();
    window.addEventListener('hashchange', select);
    return () => window.removeEventListener('hashchange', select);
  }, []);
  const tabs = [
    ['profile', 'Profile', Profile],
    ['organization', 'Organization', Organization],
    ['team', 'Team', Team],
    ['usage', 'Usage and billing', UsagePanel],
  ] as const;
  const available = user.role === 'owner' ? tabs : tabs.slice(0, 2);
  const [current, , Panel] = available.find(([key]) => key === tab) ?? tabs[0];
  return (
    <>
      <h1>Settings</h1>
      <nav aria-label="Settings" className={styles.sections + " account-sections"}>
        {available.map(([key, title]) => (
          <a key={key} href={'#' + key} aria-current={current === key ? 'page' : undefined}>
            {title}
          </a>
        ))}
      </nav>
      <Panel />
    </>
  );
}
