import { money } from '@/lib/catalog';
import type { Job } from '@/lib/customer';

type Outcome = Pick<Job, 'profit' | 'baseline_profit' | 'hindsight_profit' | 'currency'>;

type ProfitComparisonProps = {
  values: Outcome;
  planLabel?: string;
};

export function ProfitComparison({ values, planLabel = 'Issued plan' }: ProfitComparisonProps) {
  return (
    <div className="numbers">
      {[
        [planLabel, values.profit],
        ['Historical baseline', values.baseline_profit],
        ['Hindsight', values.hindsight_profit],
      ].map(([label, value]) => (
        <div key={label}>
          {label}
          <b>{money(value, values.currency)}</b>
        </div>
      ))}
    </div>
  );
}
