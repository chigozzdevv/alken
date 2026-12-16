'use client';
import { useState } from 'react';
import { useRead, useAction, request } from '@/lib/customer';
import { Waiting, Feedback, useWorkspace } from '@/features/workspace/shell';

type DeliveryEvent = {
  sequence: number;
  asset: string;
  day: string;
  mechanism: string;
  status: string;
  event_id: string;
};
export default function Notifications() {
  const { canEdit } = useWorkspace();
  const [after, setAfter] = useState(0);
  const { data, error, refresh } = useRead<DeliveryEvent[]>('events?after=' + after);
  const action = useAction();
  const [secret, setSecret] = useState('');
  return (
    <>
      <div className="split">
        <h1>Notifications</h1>
        <button className="btn secondary" onClick={refresh}>
          Refresh
        </button>
      </div>
      <section className="panel stack">
        <h2>Delivery events</h2>
        {!data ? (
          <Waiting error={error} retry={refresh} />
        ) : !data.length ? (
          <p>No delivery events yet.</p>
        ) : (
          data.map((e) => (
            <a className="row" href={'/dashboard/assets/' + e.asset} key={e.sequence}>
              <div>
                <b>
                  {e.day} · {e.mechanism}
                </b>
                <p>{e.asset}</p>
              </div>
              <span>{e.status} →</span>
            </a>
          ))
        )}
        {data?.length === 100 && (
          <button className="text" onClick={() => setAfter(data[99].sequence)}>
            Next 100
          </button>
        )}
        {!!after && (
          <button className="text" onClick={() => setAfter(0)}>
            First page
          </button>
        )}
      </section>
      {canEdit && (
        <form
          className="panel stack"
          onSubmit={(event) => {
            event.preventDefault();
            const url = new FormData(event.currentTarget).get('url');
            void action.run(async () => {
              setSecret('');
              const data = await request<{ signing_secret?: string }>('webhooks', 'POST', { url });
              setSecret(data.signing_secret || '');
              return 'Delivery webhook registered.';
            });
          }}
        >
          <h2>Delivery webhook</h2>
          <p>Use an HTTPS address approved for your organization by the server operator.</p>
          <label>
            Callback URL
            <input required type="url" name="url" pattern="https://.*" />
          </label>
          <Feedback state={action} />
          {secret && (
            <div className="notice">
              <p>Save this signing secret now to verify webhook deliveries.</p>
              <code>{secret}</code>
              <button className="text" type="button" onClick={() => setSecret('')}>
                Dismiss
              </button>
            </div>
          )}
          <div className="actions">
            <button disabled={action.busy} className="btn">
              Register webhook
            </button>
          </div>
        </form>
      )}
    </>
  );
}
