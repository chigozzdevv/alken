import { money, operatingDate } from '@/lib/catalog';
import type { IntervalPlan, Replay } from '@/lib/customer';
import { Plan } from './chart';

type Outcome = {
  profit: string;
  energy_cashflow: string;
  consumption_value: string;
  settlement_basis: string;
  actions: IntervalPlan;
};
export type Comparison = Omit<Replay, 'result' | 'comparison'> & {
  day: string;
  comparison_source: 'customer' | 'historical-forecast';
  result: Outcome;
  comparison: Outcome;
};

export function readings(raw: string, count: number, field: string) {
  const values = raw.trim().split(/[,\s]+/);
  if (
    values.length !== count ||
    values.some((v) => !/^-?\d+(\.\d+)?$/.test(v) || !Number.isFinite(Number(v)))
  ) {
    throw new Error('Enter ' + count + ' numeric values for ' + field + ', one per interval.');
  }
  return values;
}

export function contractInputs(form: FormData, count: number) {
  const amounts = String(form.get('contracted_mwh') || '').trim();
  const prices = String(form.get('contract_prices') || '').trim();
  const balancing = String(form.get('balancing_mwh') || '').trim();
  if (!amounts && !prices && !balancing) return {};
  return {
    contracted_mwh: readings(amounts, count, 'contract volumes'),
    contract_prices: readings(prices, count, 'contract prices'),
    balancing_mwh: balancing ? readings(balancing, count, 'balancing adjustments') : undefined,
  };
}

export function ContractFields({ count, required }: { count: number; required?: boolean }) {
  return (
    <div>
      <p>
        {required
          ? 'This request includes private contract data. Supply the full position again to replace it.'
          : 'Without contract data, the result is an imbalance benchmark assuming zero contracts.'}
      </p>
      <details open={required}>
        <summary>Private contract position</summary>
        <div className="stack">
          <p>
            Enter {count} values per field, separated by commas or spaces, in market time. Use
            positive volumes for exports and negative for imports.
          </p>
          <label>
            Contract volumes (MWh)
            <textarea rows={2} name="contracted_mwh" required={required} />
          </label>
          <label>
            Contract prices (GBP/MWh)
            <textarea rows={2} name="contract_prices" required={required} />
          </label>
          <label>
            Balancing adjustments (MWh, optional)
            <textarea rows={2} name="balancing_mwh" />
          </label>
        </div>
      </details>
    </div>
  );
}

export function ReplayResult({
  report,
  load,
  zone,
}: {
  report: Comparison;
  load: boolean;
  zone: string;
}) {
  const { currency, result, comparison } = report;
  const planned = load ? -Number(result.energy_cashflow) : Number(result.profit);
  const usual = load ? -Number(comparison.energy_cashflow) : Number(comparison.profit);
  const change = load ? usual - planned : planned - usual;
  const plan = (values: IntervalPlan, applied: IntervalPlan) => (
    <Plan
      plan={values}
      applied={applied}
      minutes={report.interval_minutes}
      start={report.start}
      timeZone={zone}
    />
  );
  return (
    <section className="panel stack">
      <h2>Modeled outcome · {operatingDate(report.day)}</h2>
      <p>
        Compared with{' '}
        {report.comparison_source === 'customer'
          ? 'your supplied load readings'
          : 'a schedule based on historical prices'}{' '}
        at the same published prices.
      </p>
      {result.settlement_basis === 'zero-contract-imbalance-benchmark' && (
        <p>Great Britain · Imbalance benchmark assuming zero contracts.</p>
      )}
      {result.settlement_basis === 'contract-and-imbalance' && (
        <p>Great Britain · Includes your contract position and imbalance.</p>
      )}
      <div className="numbers">
        <div>
          {load ? 'Comparison cost' : 'Comparison profit'}
          <b>{money(usual, currency)}</b>
        </div>
        <div>
          {load ? 'Planned cost' : 'Planned profit'}
          <b>{money(planned, currency)}</b>
        </div>
        <div>
          {load ? (change >= 0 ? 'Estimated savings' : 'Additional cost') : 'Difference'}
          <b>{money(load ? Math.abs(change) : change, currency)}</b>
        </div>
      </div>
      {load && Number(result.consumption_value) !== 0 && (
        <p>
          Assigned value of energy used · {money(result.consumption_value, currency)}. Costs above
          reflect energy charges only.
        </p>
      )}
      <small>Differences are calculated before rounding.</small>
      {plan(report.plan, result.actions)}
      <details>
        <summary>Comparison schedule</summary>
        {plan(report.comparison_plan, comparison.actions)}
      </details>
    </section>
  );
}
