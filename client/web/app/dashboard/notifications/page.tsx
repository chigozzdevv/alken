'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { ArrowUpRight, Mail, Webhook } from 'lucide-react';
import { docs, products } from '@/lib/catalog';
import { useRead, useAction, request } from '@/lib/customer';
import { Feedback, Waiting, useWorkspace } from '@/features/workspace/shell';
import styles from './notifications.module.css';

type Email = { status: 'off' | 'pending' | 'on'; available: boolean };
type Hook = { id: string; endpoint: string; active: boolean };
type Delivery = {
  sequence: number;
  job: string;
  asset_name: string;
  day: string;
  mechanism: string;
  status: 'delivered' | 'unavailable';
};

function EmailAlerts() {
  const { user } = useWorkspace();
  const { data, error, refresh } = useRead<Email>('notifications/email');
  const action = useAction();

  useEffect(() => {
    window.addEventListener('focus', refresh);
    return () => window.removeEventListener('focus', refresh);
  }, [refresh]);

  function update(enabled: boolean) {
    void action.run(async () => {
      await request('notifications/email', 'PUT', { enabled });
      refresh();
      if (enabled && data?.status === 'pending') return 'A new link is on its way.';
    });
  }

  return (
    <section aria-labelledby="email" className={styles.channel}>
      <Mail size={21} aria-hidden />
      <div>
        <h2 id="email">Email</h2>
        <p>{user.email}</p>
        {data?.status === 'pending' && <p>Check your email to confirm within 30 minutes.</p>}
        {data && !data.available && <p>Email delivery is temporarily unavailable.</p>}
        <Feedback state={action} />
      </div>
      {!data ? (
        <Waiting error={error} retry={refresh} />
      ) : (
        <div className="actions">
          {data.status === 'pending' && (
            <button className="text" disabled={action.busy} onClick={() => update(false)}>
              Cancel request
            </button>
          )}
          {(data.available || data.status === 'on') && (
            <button
              className={data.status === 'off' ? 'btn' : 'btn secondary'}
              disabled={action.busy}
              onClick={() => update(data.status !== 'on')}
            >
              {data.status === 'on'
                ? 'Turn off email'
                : data.status === 'pending'
                  ? 'Resend link'
                  : 'Enable email'}
            </button>
          )}
        </div>
      )}
    </section>
  );
}

function Webhooks() {
  const { data, error, refresh } = useRead<{ available: boolean; subscriptions: Hook[] }>(
    'webhooks',
  );
  const action = useAction();
  const [adding, setAdding] = useState(false);
  const [secret, setSecret] = useState('');

  function remove(hook: Hook) {
    if (!confirm('Remove the webhook for ' + hook.endpoint + ' and cancel queued deliveries?'))
      return;
    void action.run(async () => {
      await request('webhooks/' + hook.id, 'DELETE');
      setSecret('');
      refresh();
    });
  }

  return (
    <section aria-labelledby="webhook" className={styles.channel}>
      <Webhook size={21} aria-hidden />
      <div>
        <h2 id="webhook">Webhook</h2>
        <p>Send updates to an approved HTTPS endpoint.</p>
      </div>
      {!data ? (
        <Waiting error={error} retry={refresh} />
      ) : data.available ? (
        <button
          className="btn secondary"
          aria-expanded={adding}
          disabled={action.busy || !!secret}
          onClick={() => setAdding(!adding)}
        >
          {adding ? 'Cancel' : 'Add webhook'}
        </button>
      ) : (
        <a
          className="text"
          href={docs + '/architecture/api#delivery-notifications'}
          target="_blank"
          rel="noopener noreferrer"
        >
          Setup guide <ArrowUpRight size={15} aria-hidden />
        </a>
      )}
      {adding && data?.available && (
        <form
          className="filters"
          onSubmit={(event) => {
            event.preventDefault();
            const url = new FormData(event.currentTarget).get('url');
            void action.run(async () => {
              const saved = await request<{ signing_secret?: string }>('webhooks', 'POST', { url });
              setAdding(false);
              setSecret(saved.signing_secret || '');
              refresh();
              if (!saved.signing_secret) return 'This endpoint is already connected.';
            });
          }}
        >
          <label>
            Approved HTTPS endpoint
            <input required type="url" name="url" autoComplete="off" pattern="https://.*" />
          </label>
          <button className="btn" disabled={action.busy}>
            Register webhook
          </button>
        </form>
      )}
      <Feedback state={action} />
      {secret && (
        <div className="notice">
          <p>Save this signing secret now. It appears only once.</p>
          <code>{secret}</code>
          <button className="text" onClick={() => setSecret('')}>
            Dismiss
          </button>
        </div>
      )}
      {data?.subscriptions.map((hook) => (
        <div className="split" key={hook.id}>
          <span>
            {hook.endpoint}
            {!hook.active && ' · Approval required'}
          </span>
          <button
            className="text danger"
            disabled={action.busy || !!secret}
            onClick={() => remove(hook)}
          >
            Remove
          </button>
        </div>
      ))}
    </section>
  );
}

function RecentDeliveries() {
  const [cursors, setCursors] = useState<number[]>([]);
  const before = cursors.at(-1);
  const { data, error, refresh } = useRead<{ items: Delivery[]; more: boolean }>(
    'notifications/recent' + (before ? '?before=' + before : ''),
  );
  useEffect(() => {
    if (before) return;
    const timer = window.setInterval(() => {
      if (!document.hidden) refresh();
    }, 60000);
    window.addEventListener('focus', refresh);
    return () => {
      clearInterval(timer);
      window.removeEventListener('focus', refresh);
    };
  }, [before, refresh]);

  if (!data && !error && !before) return null;
  if (data && !data.items.length && !before) return null;
  return (
    <section className="panel stack">
      <h2>Recent deliveries</h2>
      {!data ? (
        <Waiting error={error} retry={refresh} />
      ) : (
        <div className="rows">
          {data.items.map((item) => (
            <Link className="row" href={'/dashboard/schedules/' + item.job} key={item.sequence}>
              <div>
                <b>{item.asset_name}</b>
                <p>
                  {item.day} · {products[item.mechanism]}
                </p>
              </div>
              <span>{item.status === 'delivered' ? 'Ready' : 'Unavailable'} →</span>
            </Link>
          ))}
        </div>
      )}
      {(before || data?.more) && (
        <div className="actions">
          {before && (
            <button className="text" onClick={() => setCursors(cursors.slice(0, -1))}>
              Newer
            </button>
          )}
          {data?.more && (
            <button
              className="text"
              onClick={() => setCursors([...cursors, data.items[data.items.length - 1].sequence])}
            >
              Older
            </button>
          )}
        </div>
      )}
    </section>
  );
}

export default function Notifications() {
  const { canEdit, user } = useWorkspace();
  return (
    <>
      <div className={styles.heading}>
        <h1>Notifications</h1>
        <p>
          Get notified when a schedule is ready or unavailable
          {user.organizations.length > 1 && ' for ' + user.name}.
        </p>
      </div>
      <div className="panel">
        <EmailAlerts />
        {canEdit && <Webhooks />}
      </div>
      <RecentDeliveries />
    </>
  );
}
