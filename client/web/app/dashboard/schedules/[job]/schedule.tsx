'use client';

import { useParams } from 'next/navigation';
import { useRead, type Job, type IntervalPlan } from '@/lib/customer';
import { money, marketName, operatingDate, marketTime, products } from '@/lib/catalog';
import { Waiting, useWorkspace } from '@/features/workspace/shell';
import { BaselineChange, ProfitComparison } from '@/features/schedules/profit-comparison';
import Link from 'next/link';
import { Windows } from '@/features/schedules/windows';
import { gainInCents } from '@/features/schedules/performance';
import { planStatus, resultStatus } from '@/features/schedules/history';
import { Plan } from '@/features/schedules/chart';

type Delivery = { plan_id: string; interval_minutes: number };
type Profit = {
  actions?: IntervalPlan;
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
        {issued.imbalance_cashflow != null && (
          <b>{money(issued.imbalance_cashflow, row.currency)}</b>
        )}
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
  if (row.template === 'consumer') {
    const cents = gainInCents({
      ...outcome,
      profit: issued.energy_cashflow,
      baseline_profit: result.baseline?.energy_cashflow ?? null,
    });
    return (
      <>
        <div className="numbers">
          <div>
            Estimated cost<b>{money(row.energy_cost, row.currency)}</b>
          </div>
          <div>
            Baseline cost<b>{money(row.baseline_cost, row.currency)}</b>
          </div>
          <div>
            {cents != null && cents < 0 ? 'Additional cost' : 'Estimated savings'}
            <b>
              {cents == null
                ? outcome.comparisons?.baseline === 'pending'
                  ? 'Pending'
                  : '—'
                : money(Math.abs(cents) / 100, row.currency)}
            </b>
          </div>
        </div>
        <p>
          Electricity costs use published prices for the issued schedule and the historical
          baseline. Differences are calculated before rounding.
        </p>
        {Number(issued.consumption_value) !== 0 && (
          <p>
            Assigned value of electricity used · {money(issued.consumption_value, row.currency)}.
            This affects the portfolio comparison and is separate from electricity cost.
          </p>
        )}
      </>
    );
  }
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
          Modeled profit uses the issued schedule and published prices. The baseline starts from the
          same operating state. Hindsight shows the best result with prices known in advance.
        </p>
      </div>
      <ProfitComparison values={outcome} comparisons={outcome.comparisons} />
      <details>
        <summary>Profit breakdown</summary>
        <dl className="details">
          {amounts.map(
            ([name, value]) =>
              value != null &&
              Number.isFinite(Number(value)) &&
              Number(value) !== 0 && (
                <div key={name}>
                  <dt>{name}</dt>
                  <dd>{money(value, row.currency)}</dd>
                </div>
              ),
          )}
          <div>
            <dt>Modeled profit</dt>
            <dd>
              <b>{money(issued.profit, row.currency)}</b>
            </dd>
          </div>
        </dl>
      </details>
    </>
  );
}

export default function JobPage() {
  const { job } = useParams<{ job: string }>();
  const { markets, canEdit, user } = useWorkspace();
  const info = useRead<Job>('jobs/' + job + '?view=summary');
  const row = info.data;
  const base = row ? 'assets/' + row.asset + '/' : '';
  const suffix = row ? '/' + row.day + '/' + row.mechanism : '';
  const delivery = useRead<Delivery & IntervalPlan>(
    row?.delivery === 'delivered' ? base + 'schedules' + suffix : null,
  );
  const result = useRead<Result>(row?.settlement === 'settled' ? base + 'results' + suffix : null);
  if (!row) return <Waiting error={info.error} retry={info.refresh} />;
  const plan = delivery.data;
  const market = markets.find((m) => m.market === row.market);
  const zone = market?.timezone ?? 'UTC';
  const editable =
    canEdit &&
    (row.visibility === 'private' || user.role === 'owner') &&
    row.delivery === 'pending' &&
    Date.now() < Date.parse(row.cutoff);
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
        <div>
          <h1>{row.asset_name}</h1>
          <p>
            {operatingDate(row.day)} · {marketName(row.market)} · {products[row.mechanism]}
          </p>
        </div>
        <button className="btn secondary" onClick={refresh}>
          Refresh
        </button>
      </div>
      <div className="split">
        <Link href={'/dashboard/assets/' + row.asset}>View asset</Link>
        <span>
          {row.visibility === 'public' ? 'Public' : 'Private'} · {planStatus(row)} ·{' '}
          {resultStatus(row)}
        </span>
      </div>
      <section className="panel stack">
        {mismatch ? (
          <p role="alert">This schedule changed. Refresh before using it.</p>
        ) : row.delivery === 'delivered' ? (
          plan ? (
            <>
              <Windows
                plan={plan}
                start={row.start}
                minutes={Number(plan.interval_minutes)}
                zone={zone}
                applied={result.data?.result.actions}
                file={row.market + '-' + row.day + '-' + row.mechanism + '-' + row.asset.slice(-6)}
              />
              <p>
                {row.source === 'baseline'
                  ? row.baseline_requested
                    ? 'You requested the historical baseline.'
                    : 'The historical baseline was used because no eligible plan was available by the deadline.'
                  : 'A qualified planner supplied this schedule.'}
              </p>
              <Plan
                showZone={false}
                plan={plan}
                applied={result.data?.result.actions}
                minutes={Number(plan.interval_minutes)}
                start={row.start}
                timeZone={zone}
              />
            </>
          ) : (
            <Waiting error={delivery.error} retry={delivery.refresh} />
          )
        ) : row.delivery === 'unavailable' ? (
          <p>No schedule could be issued. Choose another operating day.</p>
        ) : (
          <>
            <h2>Request received</h2>
            <dl className="details">
              <div>
                <dt>Input deadline</dt>
                <dd>{marketTime(row.cutoff, zone)}</dd>
              </div>
              <div>
                <dt>Schedule expected</dt>
                <dd>{marketTime(row.delivery_at, zone)}</dd>
              </div>
            </dl>
            {editable && (
              <Link
                className="btn secondary"
                href={
                  '/dashboard/schedules/new?asset=' +
                  row.asset +
                  '&product=' +
                  row.mechanism +
                  '&day=' +
                  row.day
                }
              >
                Review request
              </Link>
            )}
          </>
        )}
      </section>
      <section className="panel stack">
        <h2>{resultStatus(row)}</h2>
        {row.settlement === 'pending' && (
          <p>We’ll check for published prices from {marketTime(row.checkpoint, zone)}.</p>
        )}
        {row.settlement === 'unavailable' && <p>No schedule was issued for this operating day.</p>}
        {row.settlement === 'void' && (
          <p>No verified result is available for this operating day.</p>
        )}
        {row.settlement_basis === 'zero-contract-imbalance-benchmark' && (
          <p>
            Great Britain · Imbalance benchmark assuming zero contracts. Any contract costs or
            credits are excluded.
          </p>
        )}
        {row.settlement_basis === 'contract-and-imbalance' && (
          <p>Includes your contract position and the cost or credit for any imbalance.</p>
        )}
        {!mismatch &&
          row.settlement === 'settled' &&
          (result.data && plan ? (
            <Settlement row={row} result={result.data} />
          ) : (
            <Waiting error={result.error || delivery.error} retry={refresh} />
          ))}
      </section>
    </>
  );
}
