import { products, regions, templates, type Kind } from '@/lib/catalog';

type Evaluation = {
  id: string;
  template: Kind;
  asset: { power_mw?: number; max_mw?: number; capacity_mw?: number };
  currency: string;
  result?: {
    certificate: string;
    baseline: string;
    profits: Record<string, string>;
  } | null;
};

type Snapshot = {
  netuid: number;
  updated: number;
  blockTime: number;
  participants: { role: string; uid: number | null }[];
  evaluations: Evaluation[];
};

function amount(value: unknown) {
  if (typeof value !== 'string' || !value.trim()) return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

export function readPerformance(data: Snapshot) {
  if (
    data?.netuid !== 713 ||
    !Array.isArray(data.participants) ||
    !Array.isArray(data.evaluations) ||
    !Number.isFinite(data.updated) ||
    !Number.isFinite(data.blockTime)
  ) {
    throw new Error('Invalid network snapshot');
  }
  const uid = data.participants.find((p) => p.role === 'forecast')?.uid;
  const seen = new Set<string>();
  const results = data.evaluations.flatMap(({ id, template, asset, currency, result }) => {
    if (!result || !/^[a-f0-9]{64}$/i.test(result.certificate) || seen.has(id)) return [];
    const [day, round, market, slot] = id.split('/');
    const product = products[round?.replace(/-\d+$/, '')];
    const baseline = amount(result.baseline);
    if (
      !slot ||
      !product ||
      !Number.isFinite(Date.parse(day)) ||
      !regions.some((r) => r.id === market) ||
      !Object.hasOwn(templates, template) ||
      !/^[A-Z]{3}$/.test(currency) ||
      baseline === null
    ) {
      return [];
    }
    const mw = asset?.power_mw ?? asset?.max_mw ?? asset?.capacity_mw;
    const forecast = uid == null ? null : amount(result.profits?.[uid]);
    seen.add(id);
    return [{ id, day, product, market, template, mw, currency, baseline, forecast }];
  });
  return { results, asOf: Math.min(data.updated, data.blockTime) * 1000 };
}

export type Performance = ReturnType<typeof readPerformance>;

export function summarize(results: Performance['results'], market: string, asset: string) {
  const scored = results.filter(
    (r) => (!market || r.market === market) && (!asset || r.template === asset),
  );
  const counts = { above: 0, tied: 0, below: 0 };
  const rows = scored.flatMap(({ forecast, ...r }) => {
    if (forecast === null) return [];
    const outcome = forecast > r.baseline ? 'above' : forecast < r.baseline ? 'below' : 'tied';
    counts[outcome]++;
    return [{ ...r, forecast, outcome }];
  });
  const order = ['above', 'tied', 'below'];
  rows.sort(
    (a, b) => a.day.localeCompare(b.day) || order.indexOf(a.outcome) - order.indexOf(b.outcome),
  );
  return { scored: scored.length, counts, rows };
}

export type Summary = ReturnType<typeof summarize>;
