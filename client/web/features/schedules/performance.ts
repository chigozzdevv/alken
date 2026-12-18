import type { Job } from '@/lib/customer';

type Outcome = Pick<Job, 'profit' | 'baseline_profit' | 'currency' | 'settlement' | 'comparisons'>;

export function gainInCents(row: Outcome) {
  const { profit, baseline_profit: baseline, comparisons, settlement } = row;
  if (settlement !== 'settled' || (comparisons && comparisons.baseline !== 'ready')) return null;
  if (profit == null || baseline == null) return null;

  // Align the API's decimal strings before subtracting, then round once per schedule.
  const places = Math.max(2, ...[profit, baseline].map((n) => n.split('.')[1]?.length ?? 0));
  const scaled = (n: string) => {
    const [integer, decimal = ''] = n.split('.');
    return BigInt(integer + decimal.padEnd(places, '0'));
  };
  const delta = scaled(profit) - scaled(baseline);
  const divisor = 10n ** BigInt(places - 2);
  const cents = ((delta < 0 ? -delta : delta) + divisor / 2n) / divisor;
  return Number(delta < 0 ? -cents : cents);
}

type Total = { cents: number; higher: number; equal: number; lower: number };

export function performance(rows: Outcome[]) {
  const totals = new Map<string, Total>();
  let compared = 0;
  for (const row of rows) {
    const cents = gainInCents(row);
    if (cents == null) continue;
    const total = totals.get(row.currency) ?? { cents: 0, higher: 0, equal: 0, lower: 0 };
    total.cents += cents;
    total[cents > 0 ? 'higher' : cents < 0 ? 'lower' : 'equal']++;
    totals.set(row.currency, total);
    compared++;
  }
  return { compared, totals };
}
