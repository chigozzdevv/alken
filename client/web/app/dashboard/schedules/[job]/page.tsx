'use client';

import { useParams } from 'next/navigation';
import { useRead, type Job, type IntervalPlan } from '@/lib/customer';
import { money, shortDate, products } from '@/lib/catalog';
import { Waiting, useWorkspace } from '@/features/workspace/shell';
import { BaselineChange, ProfitComparison } from '@/features/schedules/profit-comparison';
import { Plan } from '@/features/schedules/chart';

type Delivery = { plan_id: string; interval_minutes: number };
type Profit = {
  profit: string | null;
  energy_cashflow: string | null;
  consumption_value: string;
  production_credit: string;
  terminal: string;
  wear: string;
  shortfall_cost: string;
  imbalance_cashflow?: string;
};
type Result = {
  plan_id: string;
  source_revision: string;
  result: Profit;
  baseline: Profit | null;
  hindsight: Profit | null;
  comparison_status: Job['comparisons'];
};

function Settlement({ row, result }: { row: Job; result: Result }) {
  const issued = result.result;
  if (issued.profit == null) {
    return (
      <>
        <p>Contract prices are missing. Only the imbalance cash flow can be calculated.</p>
        {issued.imbalance_cashflow != null && <b>{money(issued.imbalance_cashflow, row.currency)}</b>}
      </>
    );
  }
  const outcome = {
    ...row,
    profit: issued.profit,
    baseline_profit: result.baseline?.profit ?? null,
    hindsight_profit: result.hindsight?.profit ?? null,
    comparisons: result.comparison_status,
  };
  const amounts = [
    ['Energy cash flow', issued.energy_cashflow],
    ['Value of electricity used', issued.consumption_value],
    ['Production credit', issued.production_credit],
    ['Change in stored energy value', issued.terminal],
    ['Battery wear', -Number(issued.wear)],
    ['Shortfall adjustment', -Number(issued.shortfall_cost)],
  ] as const;
  return (
    <>
      <div className="settled-change">
        <BaselineChange row={outcome} />
        <p>
          Modeled profit uses the issued schedule and published prices. The baseline starts from
          the same operating state. Hindsight shows the best result with prices known in advance.
        </p>
      </div>
      <ProfitComparison values={outcome} comparisons={outcome.comparisons} />
      <details>
        <summary>Profit breakdown</summary>
        <dl className="details">
          {amounts.map(([name, value]) => (
            value != null && Number.isFinite(Number(value)) && Number(value) !== 0 && (
              <div key={name}>
                <dt>{name}</dt>
                <dd>{money(value, row.currency)}</dd>
              </div>
            )
          ))}
          <div><dt>Modeled profit</dt><dd><b>{money(issued.profit, row.currency)}</b></dd></div>
        </dl>
      </details>
      <small>Source revision {result.source_revision}</small>
    </>
  );
}

export default function JobPage() {
  const { job } = useParams<{ job: string }>();
  const { markets } = useWorkspace();
  const info = useRead<Job>('jobs/' + job);
  const row = info.data;
  const base = row ? 'assets/' + row.asset + '/' : '';
  const suffix = row ? '/' + row.day + '/' + row.mechanism : '';
  const delivery = useRead<Delivery & IntervalPlan>(
    row?.delivery === 'delivered' ? base + 'schedules' + suffix : null,
  );
  const result = useRead<Result>(
    row?.settlement === 'settled' ? base + 'results' + suffix : null,
  );
  if (!row) return <Waiting error={info.error} retry={info.refresh} />;
  const plan = delivery.data;
  const market = markets.find((m) => m.market === row.market);
  const mismatch =
    (plan && row.plan_id !== plan.plan_id) || (result.data && row.plan_id !== result.data.plan_id);
  function refresh() {
    info.refresh();
    delivery.refresh();
    result.refresh();
  }
  return (
    <>
      <div className="split">
        <h1>
          {row.market.toUpperCase()} · {row.day}
        </h1>
        <button className="btn secondary" onClick={refresh}>
          Refresh
        </button>
      </div>
      <p>
        {products[row.mechanism]} · {row.visibility} ·{' '}
        <a href={'/dashboard/assets/' + row.asset}>View asset</a>
      </p>
      <section className="panel stack">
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
        {mismatch ? (
          <p role="alert">Plan IDs differ. Refresh the schedule before reviewing the result.</p>
        ) : row.delivery === 'delivered' && (
          plan ? (
            <>
              <Plan plan={plan} minutes={plan.interval_minutes} start={row.start} timeZone={market?.timezone} />
              <small>{row.source === 'baseline' ? 'Baseline' : 'Planner'} · Plan {row.plan_id}</small>
            </>
          ) : <Waiting error={delivery.error} retry={delivery.refresh} />
        )}
      </section>
      <section className="panel stack">
        <h2>Settlement · {row.settlement}</h2>
        {row.settlement === 'pending' && <p>Check back after the settlement checkpoint for modeled profit.</p>}
        {row.settlement === 'unavailable' && <p>No schedule was issued for this operating day.</p>}
        {row.settlement === 'void' && <p>No certified result is available for this operating day.</p>}
        {!mismatch && row.settlement === 'settled' &&
          (result.data && plan ? (
            <Settlement row={row} result={result.data} />
          ) : (
            <Waiting error={result.error || delivery.error} retry={refresh} />
          ))}
      </section>
    </>
  );
}
