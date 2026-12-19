import { money } from '@/lib/catalog';
import type { Job } from '@/lib/customer';
import { gainInCents } from './performance';
import '@/styles/analytics.css';

type Outcome = Pick<Job, 'profit' | 'baseline_profit' | 'hindsight_profit' | 'currency'>;

type ProfitComparisonProps = {
  values: Outcome;
  planLabel?: string;
  comparisons?: Job['comparisons'];
};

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
  const tone = cents === 0 ? 'equal' : cents > 0 ? 'higher' : 'lower';
  return (
    <strong className={'change-amount ' + tone}>
      {cents > 0 && '+'}
      {money(cents / 100, currency)}
    </strong>
  );
}

export function BaselineChange({ row }: { row: Job }) {
  const cents = gainInCents(row);
  if (cents == null) {
    return (
      <span>
        {row.comparisons?.baseline === 'pending' ? 'Baseline pending' : 'Comparison unavailable'}
      </span>
    );
  }
  return (
    <div className="baseline-change">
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

export function PerformanceSummary({ summary, compact }: { summary: Summary; compact?: boolean }) {
  const { compared, count, totals, pending, unavailable } = summary;
  return (
    <section
      className="performance-summary"
      aria-label="Performance for selected period"
      data-compact={compact}
    >
      {!compact && <h2>Change from baseline</h2>}
      {Object.entries(totals).map(([currency, total]) => (
        <div key={currency} className="split">
          <Amount cents={total.cents} currency={currency} />
          <span>
            {total.higher} above · {total.equal} equal · {total.lower} below
          </span>
        </div>
      ))}
      {count > 0 ? (
        <p>
          {compared} of {count} compared{pending > 0 && ' · ' + pending + ' pending'}
          {unavailable > 0 && ' · ' + unavailable + ' unavailable'}
        </p>
      ) : (
        <p>No schedules in this period.</p>
      )}
      {compared > 0 && !compact && (
        <p>
          Modeled change in value across the selected period, including all pages. Each plan is
          compared with its historical baseline.
        </p>
      )}
    </section>
  );
}
