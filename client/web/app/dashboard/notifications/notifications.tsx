'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { ArrowRight, Mail } from 'lucide-react';
import { operatingDate, products } from '@/lib/catalog';
import { useRead, useAction, request } from '@/lib/customer';
import { Feedback, Waiting, useWorkspace } from '@/features/workspace/shell';
import styles from './notifications.module.css';

type Email = { status: 'off' | 'pending' | 'on'; available: boolean };
type Delivery = {
  sequence: number;
  job: string;
  asset_name: string;
  day: string;
  mechanism: string;
  email?: 'accepted' | 'failed' | 'queued' | 'retrying';
  webhook?: 'accepted' | 'retrying' | 'queued';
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

function ChannelStatus({ item }: { item: Delivery }) {
  const states = {
    accepted: 'accepted by provider',
    failed: 'failed after retries',
    queued: 'queued',
    retrying: 'retrying',
  };
  const info = [
    item.email && 'Email ' + states[item.email],
    item.webhook &&
      'Webhook ' + (item.webhook === 'accepted' ? 'accepted by endpoint' : states[item.webhook]),
  ].filter(Boolean);
  return info.length ? (
    <small className={item.email === 'failed' ? 'danger' : ''}>{info.join(' · ')}</small>
  ) : null;
}

function ScheduleUpdates() {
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
      <h2>Schedule updates</h2>
      {!data ? (
        <Waiting error={error} retry={refresh} />
      ) : (
        <div className="rows">
          {data.items.map((item) => (
            <Link className="row" href={'/dashboard/schedules/' + item.job} key={item.sequence}>
              <div>
                <b>{item.asset_name}</b>
                <p>
                  {operatingDate(item.day)} · {products[item.mechanism]}
                </p>
                <ChannelStatus item={item} />
              </div>
              <span>{item.status === 'delivered' ? 'Schedule ready' : 'No schedule'} →</span>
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
      <div className={styles.heading + " account-sections"}>
        <h1>Notifications</h1>
        <p>
          Get notified when a schedule is ready or unavailable
          {user.organizations.length > 1 && ' for ' + user.name}.
        </p>
      </div>
      <div className="panel">
        <EmailAlerts />
      </div>
      <ScheduleUpdates />
      {canEdit && (
        <Link className="text" href="/dashboard/integrations">
          Manage webhooks in Integrations <ArrowRight size={15} aria-hidden />
        </Link>
      )}
    </>
  );
}
