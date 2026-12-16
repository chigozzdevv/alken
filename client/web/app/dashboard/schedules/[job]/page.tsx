'use client';
import { useParams } from 'next/navigation';
import { useRead, type Job, type IntervalPlan } from '@/lib/customer';
import { money, shortDate, products } from '@/lib/catalog';
import { Waiting } from '@/features/workspace/shell';
import { Plan } from '@/features/schedules/chart';

type Delivery = { plan_id: string; interval_minutes: number; status: string; fallback_reason?: string };
export default function JobPage() {
  const { job } = useParams<{ job: string }>();
  const info = useRead<Job>('jobs/' + job);
  const row = info.data;
  const base = row ? 'assets/' + row.asset + '/' : '';
  const suffix = row ? '/' + row.day + '/' + row.mechanism : '';
  const delivery = useRead<Delivery & IntervalPlan>(
    row?.delivery === 'delivered' ? base + 'schedules' + suffix : null,
  );
  const result = useRead<{ plan_id: string; source_revision: string }>(
    row?.settlement === 'settled' ? base + 'results' + suffix : null,
  );
  if (!row) return <Waiting error={info.error} retry={info.refresh} />;
  const plan = delivery.data;
  const mismatch =
    (plan && row.plan_id !== plan.plan_id) || (result.data && row.plan_id !== result.data.plan_id);
  return (
    <>
      <div className="split">
        <h1>
          {row.market.toUpperCase()} · {row.day}
        </h1>
        <button
          className="btn secondary"
          onClick={() => {
            info.refresh();
            delivery.refresh();
            result.refresh();
          }}
        >
          Refresh
        </button>
      </div>
      <p>
        {products[row.mechanism]} · {row.visibility} ·{' '}
        <a href={'/dashboard/assets/' + row.asset}>View asset</a>
      </p>
      <div className="panel stack">
        <h2>Delivery · {row.delivery}</h2>
        <dl className="details">
          <div>
            <dt>Input deadline</dt>
            <dd>{shortDate(row.cutoff)}</dd>
          </div>
          <div>
            <dt>Delivery</dt>
            <dd>{shortDate(row.delivery_at)}</dd>
          </div>
          <div>
            <dt>Settlement checkpoint</dt>
            <dd>{shortDate(row.checkpoint)}</dd>
          </div>
        </dl>
        {row.reason && <p>{row.reason}</p>}
        {row.plan_id && (
          <small>
            {row.source} · {row.plan_id}
          </small>
        )}
        {delivery.error && <p role="alert">{delivery.error}</p>}
        {mismatch ? (
          <p role="alert">Plan IDs differ. Refresh the schedule before reviewing the result.</p>
        ) : (
          plan && <Plan plan={plan} minutes={plan.interval_minutes} />
        )}
      </div>
      <section className="panel stack">
        <h2>Settlement · {row.settlement}</h2>
        {result.error && <p role="alert">{result.error}</p>}
        {result.data && !mismatch && (
          <>
            <div className="numbers">
              {[
                ['Issued plan', row.profit],
                ['Historical baseline', row.baseline_profit],
                ['Hindsight', row.hindsight_profit],
              ].map(([label, value]) => (
                <div key={label}>
                  {label}
                  <b>{money(value, row.currency)}</b>
                </div>
              ))}
            </div>
            <small>Modeled profit · Source revision {result.data.source_revision}</small>
          </>
        )}
      </section>
    </>
  );
}
