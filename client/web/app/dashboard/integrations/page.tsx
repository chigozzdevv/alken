'use client';

import { useState } from 'react';
import { useAction, useRead, request } from '@/lib/customer';
import { Feedback, Waiting, useWorkspace } from '@/features/workspace/shell';
import { Webhooks } from '@/features/workspace/webhooks';

const permissions = {
  read: 'Read only',
  schedule: 'Scheduling',
  manage: 'Manage assets and schedules',
};
const descriptions = {
  read: 'Read assets, schedule summaries and results. No operating inputs or changes.',
  schedule: 'Manage private schedules and recurring rules using approved planners or a baseline.',
  manage: 'Read private data, manage schedules, approve planners, stop assets and manage webhooks.',
};
type Scope = keyof typeof permissions;
type Key = { id: string; name: string; scope: Scope; expires: number | null };

function ApiKeys() {
  const { user } = useWorkspace();
  const keys = useRead<Key[]>('keys');
  const action = useAction();
  const [secret, setSecret] = useState('');
  const [scope, setScope] = useState<Scope>('read');
  return (
    <section className="panel stack">
      <h2>API keys</h2>
      <p>
        Grant access to a trusted app in {user.name}. Only the workspace owner can publish a
        schedule.
      </p>
      <form
        className="filters"
        onSubmit={(event) => {
          event.preventDefault();
          const form = event.currentTarget;
          const data = new FormData(form);
          void action.run(async () => {
            const saved = await request<{ key: string }>('keys', 'POST', {
              name: data.get('name'),
              scope,
              expires_in_days: Number(data.get('expires_in_days')),
            });
            form.reset();
            setScope('read');
            setSecret(saved.key);
            keys.refresh();
          });
        }}
      >
        <label>
          Key name
          <input required name="name" maxLength={100} />
        </label>
        <label>
          Permissions
          <select value={scope} onChange={(event) => setScope(event.target.value as Scope)}>
            {Object.entries(permissions).map(([value, label]) => (
              <option value={value} key={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Expires in
          <select name="expires_in_days" defaultValue="90">
            {[1, 7, 30, 90, 180, 365].map((days) => (
              <option key={days} value={days}>
                {days} {days === 1 ? 'day' : 'days'}
              </option>
            ))}
          </select>
        </label>
        <button disabled={action.busy || !!secret} className="btn">
          Create key
        </button>
      </form>
      <small aria-live="polite">{descriptions[scope]}</small>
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
        <Waiting error={keys.error} retry={keys.refresh} />
      ) : (
        keys.data.map((k) => (
          <div key={k.id} className="row">
            <div>
              <b>{k.name}</b>
              <p>
                {permissions[k.scope]} ·{' '}
                {k.expires
                  ? (k.expires * 1000 > Date.now() ? 'Expires ' : 'Expired ') +
                    new Date(k.expires * 1000).toLocaleDateString()
                  : 'No expiry. Replace this key to set a lifetime.'}
              </p>
            </div>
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

export default function Integrations() {
  const { canEdit, user } = useWorkspace();
  return (
    <>
      <h1>Integrations</h1>
      {canEdit ? <Webhooks /> : <p>Ask a workspace owner to manage integrations.</p>}
      {user.role === 'owner' && <ApiKeys />}
    </>
  );
}
