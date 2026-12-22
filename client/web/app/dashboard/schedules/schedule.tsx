'use client';

import { ArrowUpRight, CalendarClock, Clock3, Globe, LockKeyhole, ReceiptText } from 'lucide-react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useEffect } from 'react';
import { Plan } from '@/features/schedules/chart';
import { History } from '@/features/schedules/history';
import { gainInCents } from '@/features/schedules/performance';
import { BaselineChange, modeledOutcome } from '@/features/schedules/profit-comparison';
import { Windows } from '@/features/schedules/windows';
import { Waiting, useWorkspace } from '@/features/workspace/shell';
import { money, marketName, marketTime, marketZone, operatingDate, products } from '@/lib/catalog';
import { useRead, type Job, type IntervalPlan } from '@/lib/customer';
import styles from './schedule.module.css';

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
  const cash = (value: string | number | null) => money(value, row.currency);
  if (issued.profit == null) {
    return (
      <>
        <h2>Imbalance cash flow</h2>
        {issued.imbalance_cashflow != null && <b>{cash(issued.imbalance_cashflow)}</b>}
        <p>Contract prices are missing, so the full result is unavailable.</p>
      </>
    );
  }
  const outcome = {
    ...row,
    profit: issued.profit,
    baseline_profit: result.baseline?.profit ?? null,
    comparisons: result.comparison_status,
  };
  const { label, amount } = modeledOutcome(outcome);
  const load = row.template === 'consumer';
  const baseline = row.source === 'baseline';
  const savings =
    load && !baseline
      ? gainInCents({
          ...outcome,
          profit: issued.energy_cashflow,
          baseline_profit: result.baseline?.energy_cashflow ?? null,
        })
      : null;
  const amounts = [
    ['Energy cash flow', issued.energy_cashflow],
    ['Value of electricity used', issued.consumption_value],
    ['Production credit', issued.production_credit],
    ['Change in stored energy value', issued.terminal],
    ['Battery wear', -Number(issued.wear)],
    ['Shortfall adjustment', -Number(issued.shortfall_cost)],
  ] as const;
  const reference = (value: string | number | null | undefined, status?: string) =>
    value != null ? cash(value) : status === 'pending' ? 'Pending' : 'Unavailable';
  return (
    <>
      <div className={styles.metrics}>
        <div>
          <h2>{label}</h2>
          <strong>{amount}</strong>
        </div>
        {load && !baseline ? (
          <div>
            <span>{savings != null && savings < 0 ? 'Additional cost' : 'Estimated savings'}</span>
            <b>
              {reference(
                savings == null ? null : Math.abs(savings) / 100,
                outcome.comparisons?.baseline,
              )}
            </b>
          </div>
        ) : (
          <BaselineChange row={outcome} />
        )}
      </div>
      {row.settlement_basis === 'zero-contract-imbalance-benchmark' && (
        <p>Imbalance prices only. This assumes zero contracted energy.</p>
      )}
      {row.settlement_basis === 'contract-and-imbalance' && (
        <p>Includes contract costs and imbalance charges or credits.</p>
      )}
      <details className={styles.calculation}>
        <summary>How this was calculated</summary>
        <p>
          {baseline
            ? 'This result uses historical scheduling and published prices.'
            : 'Both schedules use the same starting state and published prices.'}{' '}
          Actual bills and earnings may differ.
        </p>
        <dl className="details">
          {!load &&
            amounts.map(([name, value]) =>
              value != null && Number.isFinite(Number(value)) && Number(value) !== 0 ? (
                <div key={name}>
                  <dt>{name}</dt>
                  <dd>{cash(value)}</dd>
                </div>
              ) : null,
            )}
          {!baseline && (
            <div>
              <dt>{load ? 'Baseline cost' : 'Baseline profit'}</dt>
              <dd>
                {reference(
                  load ? row.baseline_cost : outcome.baseline_profit,
                  outcome.comparisons?.baseline,
                )}
              </dd>
            </div>
          )}
          {!load && (
            <div>
              <dt>Best with known prices</dt>
              <dd>{reference(result.hindsight?.profit, outcome.comparisons?.hindsight)}</dd>
            </div>
          )}
        </dl>
        {load && Number(issued.consumption_value) !== 0 && (
          <p>
            The portfolio includes {cash(issued.consumption_value)} in consumption value. This is
            separate from electricity cost.
          </p>
        )}
      </details>
    </>
  );
}

function LocalTime({ at }: { at: string }) {
  return (
    <time dateTime={at}>{marketTime(at, Intl.DateTimeFormat().resolvedOptions().timeZone)}</time>
  );
}

function Pending({ row, editable }: { row: Job; editable: boolean }) {
  const locked = Date.now() >= Date.parse(row.cutoff);
  const late = Date.now() >= Date.parse(row.delivery_at);
  return (
    <section className={'panel stack ' + styles.pending}>
      <div className="split">
        <h2 aria-live="polite">
          {late ? 'Waiting for schedule' : locked ? 'Preparing schedule' : 'Request received'}
        </h2>
        <small>Your local time</small>
      </div>
      <dl>
        {editable && (
          <div>
            <dt>
              <Clock3 size={16} aria-hidden />
              Edit by
            </dt>
            <dd>
              <LocalTime at={row.cutoff} />
            </dd>
          </div>
        )}
        <div>
          <dt>
            <CalendarClock size={16} aria-hidden />
            {late ? 'Expected delivery' : 'Plan expected'}
          </dt>
          <dd>
            <LocalTime at={row.delivery_at} />
          </dd>
        </div>
        <div>
          <dt>
            <ReceiptText size={16} aria-hidden />
            Price check
          </dt>
          <dd>
            <LocalTime at={row.checkpoint} />
          </dd>
        </div>
      </dl>
      {editable && (
        <Link
          className="btn"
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
    </section>
  );
}

export default function Schedules() {
  const job = /^\/dashboard\/schedules\/([\w-]+)$/.exec(usePathname())?.[1];
  return job ? <JobPage key={job} job={job} /> : <History />;
}

function JobPage({ job }: { job: string }) {
  const { markets, canEdit, user } = useWorkspace();
  const { data: row, error, refresh } = useRead<Job>('jobs/' + job + '?view=summary');
  const base = row ? 'assets/' + row.asset + '/' : '';
  const suffix = row ? '/' + row.day + '/' + row.mechanism : '';
  const delivery = useRead<Delivery & IntervalPlan>(
    row?.delivery === 'delivered' ? base + 'schedules' + suffix : null,
  );
  const result = useRead<Result>(row?.settlement === 'settled' ? base + 'results' + suffix : null);
  const updateResult = result.refresh;
  useEffect(() => {
    if (!row) return;
    const comparing = Object.values(row.comparisons ?? {}).includes('pending');
    if (row.delivery !== 'pending' && row.settlement !== 'pending' && !comparing) return;
    function sync() {
      if (document.hidden) return;
      refresh();
      if (comparing) updateResult();
    }
    const now = Date.now();
    const next =
      row.delivery === 'pending'
        ? Date.parse(now < Date.parse(row.cutoff) ? row.cutoff : row.delivery_at)
        : Date.parse(row.checkpoint);
    const timer = window.setTimeout(
      sync,
      next > now ? Math.min(next - now + 500, 86400000) : 60000,
    );
    window.addEventListener('focus', sync);
    document.addEventListener('visibilitychange', sync);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('focus', sync);
      document.removeEventListener('visibilitychange', sync);
    };
  }, [row, refresh, updateResult]);

  if (!row) return <Waiting error={error} retry={refresh} />;
  const plan = delivery.data;
  const zone = markets.find((m) => m.market === row.market)?.timezone ?? 'UTC';
  const editable =
    canEdit &&
    (row.visibility === 'private' || user.role === 'owner') &&
    row.delivery === 'pending' &&
    Date.now() < Date.parse(row.cutoff);
  const mismatch =
    (plan && row.plan_id !== plan.plan_id) || (result.data && row.plan_id !== result.data.plan_id);
  function retry() {
    refresh();
    delivery.refresh();
    result.refresh();
  }
  const Visibility = row.visibility === 'public' ? Globe : LockKeyhole;
  return (
    <>
      <div className={'split ' + styles.heading}>
        <div>
          <h1>{row.asset_name}</h1>
          <p>
            {operatingDate(row.day)} · {marketName(row.market)} · {products[row.mechanism]}
            {row.delivery === 'pending' && ' · ' + marketZone(zone, row.day)}
          </p>
        </div>
        <div className="actions">
          <span>
            <Visibility size={14} aria-hidden />
            {row.visibility === 'public' ? 'Public' : 'Private'}
          </span>
          <a className="text" href={'/dashboard/assets/' + row.asset}>
            View asset <ArrowUpRight size={15} aria-hidden />
          </a>
        </div>
      </div>
      {mismatch ? (
        <Waiting error="This schedule changed. Refresh before using it." retry={retry} />
      ) : row.delivery === 'pending' ? (
        <Pending row={row} editable={editable} />
      ) : row.delivery === 'unavailable' ? (
        <section className="panel stack">
          <h2>No schedule available</h2>
          {canEdit && (
            <Link className="btn" href={'/dashboard/schedules/new?asset=' + row.asset}>
              Choose another day
            </Link>
          )}
        </section>
      ) : !plan ? (
        <Waiting error={delivery.error} retry={retry} />
      ) : (
        <>
          {row.settlement === 'settled' && (
            <section className="panel stack">
              {result.data ? (
                <Settlement row={row} result={result.data} />
              ) : (
                <Waiting error={result.error} retry={retry} />
              )}
            </section>
          )}
          <section className="panel stack">
            <Windows
              plan={plan}
              start={row.start}
              minutes={Number(plan.interval_minutes)}
              zone={zone}
              applied={result.data?.result.actions}
              file={row.market + '-' + row.day + '-' + row.mechanism + '-' + row.asset.slice(-6)}
            />
            <Plan
              showZone={false}
              plan={plan}
              applied={result.data?.result.actions}
              minutes={Number(plan.interval_minutes)}
              start={row.start}
              timeZone={zone}
            />
            <div className={styles.source}>
              {(row.source !== 'baseline' || result.data?.result.profit == null) && (
                <span>
                  {row.source !== 'baseline'
                    ? 'Planner schedule'
                    : row.baseline_requested
                      ? 'Baseline requested'
                      : 'No eligible plan arrived. Baseline used.'}
                </span>
              )}
              {row.settlement === 'pending' &&
                (Date.parse(row.checkpoint) > Date.now() ? (
                  <span>
                    Price check · <LocalTime at={row.checkpoint} />
                  </span>
                ) : (
                  <span>Waiting for verified prices</span>
                ))}
              {['void', 'unavailable'].includes(row.settlement) && (
                <span>No verified result for this day</span>
              )}
            </div>
          </section>
        </>
      )}
    </>
  );
}
