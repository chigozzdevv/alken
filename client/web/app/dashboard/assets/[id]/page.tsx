'use client';
import { useParams } from 'next/navigation';
import { request, useRead, useAction, type Asset, type Job } from '@/lib/customer';
import { templates } from '@/lib/catalog';
import { Feedback, Waiting, useWorkspace } from '@/features/workspace/shell';
import { JobList } from '@/features/schedules/history';

function Details({ values }: { values: Record<string, unknown> }) {
  return (
    <dl className="details">
      {Object.entries(values).map(([key, value]) => (
        <div key={key}>
          <dt>{key.replaceAll('_', ' ')}</dt>
          <dd>
            {typeof value === 'object' && value ? (
              <Details values={value as Record<string, unknown>} />
            ) : (
              String(value)
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export default function AssetPage() {
  const { id } = useParams<{ id: string }>();
  const { canEdit } = useWorkspace();
  const { data, error, refresh } = useRead<Asset>('assets/' + id);
  const history = useRead<Job[]>('assets/' + id + '/jobs');
  const action = useAction();
  if (!data) return <Waiting error={error} retry={refresh} />;
  const active = data.status === 'active';
  return (
    <>
      <div className="split">
        <h1>{data.name || templates[data.template]}</h1>
        {canEdit && active && (
          <a className="btn" href={'/dashboard/schedules/new?asset=' + id}>
            Request schedule
          </a>
        )}
      </div>
      <section className="panel stack">
        <h2>
          {templates[data.template]} · {data.status}
        </h2>
        <p>
          {data.market.toUpperCase()} · {data.location}
        </p>
        <Details values={data.asset} />
        {canEdit && (
          <div className="actions">
            <a className="text" href={'/dashboard/replay?asset=' + id}>
              Test a past day →
            </a>
            {active && (
              <button
                className="text danger"
                disabled={action.busy}
                onClick={() => {
                  if (
                    confirm(
                      'Stop future jobs for this asset? Committed jobs and past results stay available.',
                    )
                  )
                    void action.run(async () => {
                      await request('assets/' + id, 'DELETE');
                      refresh();
                      history.refresh();
                      return 'Asset stopped.';
                    });
                }}
              >
                Stop asset
              </button>
            )}
          </div>
        )}
        <Feedback state={action} />
      </section>
      <section className="panel stack">
        <h2>Latest schedules</h2>
        {history.data ? <JobList rows={history.data} /> : <Waiting error={history.error} />}
      </section>
    </>
  );
}
