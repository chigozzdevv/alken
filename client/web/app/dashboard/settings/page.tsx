'use client';

import { useState } from 'react';
import { sendResetLink } from '@/features/auth/recovery';
import { useAction, useRead, request, type Usage } from '@/lib/customer';
import { Feedback, Waiting, useWorkspace } from '@/features/workspace/shell';

type Member = { email: string; role: string; user: string };
type Invitation = { id: string; role: string; expires: number };
type Key = { id: string; name: string };

function Profile() {
  const { user } = useWorkspace();
  const profile = useAction();
  const password = useAction();
  return (
    <section className="panel stack" id="profile">
      <h2>Profile</h2>
      <p>{user.email}</p>
      <form
        className="filters"
        onSubmit={(event) => {
          event.preventDefault();
          const name = new FormData(event.currentTarget).get('display_name');
          void profile.run(async () => {
            await request('auth/profile', 'POST', { display_name: name });
            location.reload();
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

function ApiKeys() {
  const keys = useRead<Key[]>('keys');
  const action = useAction();
  const [secret, setSecret] = useState('');
  return (
    <section className="panel stack">
      <h2>API keys</h2>
      <p>Keys give trusted integrations access to your organization’s private schedules and assets.</p>
      <form
        className="filters"
        onSubmit={(event) => {
          event.preventDefault();
          const name = new FormData(event.currentTarget).get('name');
          void action.run(async () => {
            const saved = await request<{ key: string }>('keys', 'POST', { name });
            setSecret(saved.key);
            keys.refresh();
          });
        }}
      >
        <label>
          Key name
          <input required name="name" />
        </label>
        <button disabled={action.busy} className="btn">
          Create key
        </button>
      </form>
      {secret && (
        <div className="notice">
          <p>Save this key now. It appears only once.</p>
          <code>{secret}</code>
          <button className="text" onClick={() => setSecret('')}>
            Dismiss
          </button>
        </div>
      )}
      <Feedback state={action} />
      {!keys.data ? (
        <Waiting error={keys.error} />
      ) : (
        keys.data.map((k) => (
          <div key={k.id} className="row">
            <b>{k.name}</b>
            <button
              className="text danger"
              disabled={action.busy}
              onClick={() => {
                if (confirm('Revoke ' + k.name + '? Integrations using it will lose access.'))
                  void action.run(async () => {
                    await request('keys/' + k.id, 'DELETE');
                    setSecret('');
                    keys.refresh();
                    return 'Key revoked.';
                  });
              }}
            >
              Revoke
            </button>
          </div>
        ))
      )}
    </section>
  );
}

function Team({ owner }: { owner: boolean }) {
  const members = useRead<Member[]>('team');
  const invitations = useRead<Invitation[]>(owner ? 'team/invitations' : null);
  const [token, setToken] = useState('');
  const action = useAction();
  function remove(path: string) {
    if (confirm('Remove this access?'))
      void action.run(async () => {
        await request(path, 'DELETE');
        members.refresh();
        invitations.refresh();
        setToken('');
        return 'Access removed.';
      });
  }
  return (
    <section className="panel stack">
      <h2>Team</h2>
      {!members.data ? (
        <Waiting error={members.error} />
      ) : (
        members.data.map((m) => (
          <div key={m.user} className="row">
            <div>
              {m.email} · {m.role}
            </div>
            {owner && m.role !== 'owner' && (
              <button className="text danger" onClick={() => remove('team/' + m.user)}>
                Remove
              </button>
            )}
          </div>
        ))
      )}
      {owner && (
        <>
          <form
            className="filters"
            onSubmit={(event) => {
              event.preventDefault();
              const role = new FormData(event.currentTarget).get('role');
              void action.run(async () => {
                const invitation = await request<{ token: string }>('team/invitations', 'POST', {
                  role,
                });
                setToken(invitation.token);
                invitations.refresh();
              });
            }}
          >
            <label>
              Invite role
              <select name="role">
                <option value="viewer">Viewer</option>
                <option value="editor">Editor</option>
              </select>
            </label>
            <button className="btn" disabled={action.busy}>
              Create invitation
            </button>
          </form>
          {token && (
            <div className="notice">
              <p>Send this single-use code privately. It expires in 24 hours.</p>
              <code>{token}</code>
              <button className="text" onClick={() => setToken('')}>
                Dismiss
              </button>
            </div>
          )}
          {invitations.error && <p role="alert">{invitations.error}</p>}
          {invitations.data?.map((i) => (
            <div key={i.id} className="row">
              <span>
                {i.role} · Expires {new Date(i.expires * 1000).toLocaleString()}
              </span>
              <button className="text danger" onClick={() => remove('team/invitations/' + i.id)}>
                Cancel invitation
              </button>
            </div>
          ))}
        </>
      )}
      <form
        className="filters"
        onSubmit={(event) => {
          event.preventDefault();
          const token = new FormData(event.currentTarget).get('token');
          void action.run(async () => {
            await request('team/accept', 'POST', { token });
            location.replace('/dashboard');
          });
        }}
      >
        <label>
          Invitation code
          <input required name="token" autoComplete="off" />
        </label>
        <button className="btn secondary" disabled={action.busy}>
          Join organization
        </button>
      </form>
      <Feedback state={action} />
    </section>
  );
}

export default function Settings() {
  const { user } = useWorkspace();
  const owner = user.role === 'owner';
  const usage = useRead<Usage>('billing/usage');
  const action = useAction();
  return (
    <>
      <h1>Settings</h1>
      <Profile />
      <section className="panel stack">
        <h2>Organization</h2>
        <p>{user.name} · {user.role}</p>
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
                location.reload();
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
      <Team owner={owner} />
      {owner && <ApiKeys />}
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
          <Waiting error={usage.error} />
        )}
      </section>
    </>
  );
}
