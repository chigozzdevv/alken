import { money } from '@/lib/catalog';
import type { Job } from '@/lib/customer';
import { gainInCents } from './performance';
import styles from './history.module.css';
import '@/styles/analytics.css';

type Outcome = Pick<Job, 'profit' | 'baseline_profit' | 'hindsight_profit' | 'currency'>;

type ProfitComparisonProps = {
  values: Outcome;
  planLabel?: string;
  comparisons?: Job['comparisons'];
};

export function modeledOutcome(row: Job) {
  const load = row.template === 'consumer';
  const value = load ? row.energy_cost : row.profit;
  if (value == null) return { label: 'Result unavailable', amount: '—' };
  const negative = Number(value) < 0;
  const label = load
    ? negative
      ? 'Estimated credit'
      : 'Estimated cost'
    : negative
      ? 'Modeled loss'
      : 'Modeled profit';
  return { label, amount: money(Math.abs(Number(value)), row.currency) };
}

export function ProfitComparison({
  values,
  planLabel = 'Issued plan',
  comparisons,
}: ProfitComparisonProps) {
  const amounts = [
    [planLabel, values.profit, undefined],
    ['Historical baseline', values.baseline_profit, comparisons?.baseline],
    ['Hindsight', values.hindsight_profit, comparisons?.hindsight],
  ] as const;
  return (
    <div className="numbers">
      {amounts.map(([label, value, status]) => (
        <div key={label}>
          {label}
          <b>
            {value != null
              ? money(value, values.currency)
              : status === 'pending'
                ? 'Pending'
                : 'Unavailable'}
          </b>
        </div>
      ))}
    </div>
  );
}

function Amount({ cents, currency }: { cents: number; currency: string }) {
  return (
    <strong className={styles.amount} data-sign={Math.sign(cents)}>
      {cents > 0 && '+'}
      {money(cents / 100, currency)}
    </strong>
  );
}

export function BaselineChange({ row }: { row: Job }) {
  if (row.source === 'baseline') {
    return (
      <div className={styles.comparison}>
        <b>{row.baseline_requested ? 'Baseline requested' : 'Baseline fallback'}</b>
        <span>{row.baseline_requested ? 'No planner comparison' : 'No eligible plan arrived'}</span>
      </div>
    );
  }
  const cents = gainInCents(row);
  if (cents == null) {
    return (
      <span>
        {row.comparisons?.baseline === 'pending' ? 'Baseline pending' : 'Comparison unavailable'}
      </span>
    );
  }
  return (
    <div className={styles.comparison}>
      <Amount cents={cents} currency={row.currency} />
      <span>
        {cents === 0 ? 'Same as baseline' : cents > 0 ? 'Above baseline' : 'Below baseline'}
      </span>
    </div>
  );
}

export type Summary = {
  count: number;
  compared: number;
  pending: number;
  unavailable: number;
  totals: Record<string, { cents: number; higher: number; lower: number; equal: number }>;
};

export function PerformanceSummary({ summary }: { summary: Summary }) {
  return (
    <section className={styles.totals} aria-label="Performance for selected period">
      <h2>Change from baseline</h2>
      {Object.entries(summary.totals).map(([currency, total]) => (
        <div key={currency} className={styles.total}>
          <Amount cents={total.cents} currency={currency} />
          <span>
            {total.higher} above · {total.equal} equal · {total.lower} below
          </span>
        </div>
      ))}
      <details>
        <summary>How this was calculated</summary>
        <p>
          Each of the {summary.compared} schedules uses the same prices as its baseline. Totals
          include modeled changes across all pages, grouped by currency. Baseline schedules count as
          equal.
        </p>
      </details>
    </section>
  );
}
