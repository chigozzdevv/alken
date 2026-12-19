'use client';

import { useState } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { docs } from '@/lib/catalog';
import { request, useAction, useRead } from '@/lib/customer';
import { Feedback, Waiting } from './shell';

type Hook = { id: string; endpoint: string; active: boolean };

export function Webhooks() {
  const { data, error, refresh } = useRead<{ available: boolean; subscriptions: Hook[] }>(
    'webhooks',
  );
  const approval = useRead<{ status: 'none' | 'pending' | 'approved'; host?: string }>(
    'webhooks/approval',
  );
  const action = useAction();
  const [asking, setAsking] = useState(false);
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
    <section aria-labelledby="webhook" className="panel stack">
      <div>
        <h2 id="webhook">Webhooks</h2>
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
              approval.refresh();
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
      {!approval.data ? (
        <Waiting error={approval.error} retry={approval.refresh} />
      ) : approval.data.status === 'none' ? (
        <div>
          {!data?.available && <p>No endpoint is approved for this organization yet.</p>}
          <button className="text" aria-expanded={asking} onClick={() => setAsking(!asking)}>
            {asking ? 'Cancel' : 'Request endpoint approval'}
          </button>
          {asking && (
            <form
              className="filters"
              onSubmit={(event) => {
                event.preventDefault();
                const url = new FormData(event.currentTarget).get('endpoint');
                void action.run(async () => {
                  await request('webhooks/approval', 'POST', { url });
                  approval.refresh();
                  setAsking(false);
                });
              }}
            >
              <label>
                HTTPS endpoint without credentials, secrets or query parameters
                <input
                  name="endpoint"
                  type="url"
                  pattern="https://.*"
                  maxLength={1024}
                  required
                  autoComplete="off"
                />
              </label>
              <button className="btn" disabled={action.busy}>
                Submit for review
              </button>
            </form>
          )}
        </div>
      ) : (
        <div className="split">
          <p>
            {approval.data.host} ·{' '}
            {approval.data.status === 'pending'
              ? 'Awaiting operator review'
              : 'Approved. Add your webhook to start receiving updates.'}
          </p>
          <button
            className="text"
            disabled={action.busy}
            onClick={() =>
              void action.run(async () => {
                await request('webhooks/approval', 'DELETE');
                approval.refresh();
              })
            }
          >
            {approval.data.status === 'pending' ? 'Withdraw request' : 'Dismiss'}
          </button>
        </div>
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
