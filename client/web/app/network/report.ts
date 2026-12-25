import { products, type Kind } from '@/lib/catalog';

export const reasons = {
  'missing-data': [
    'Incomplete market data',
    'The required market observations were incomplete at settlement. Both validators closed this scenario without a score.',
  ],
  'receipt-outage': [
    'Receipt outage',
    'Both validators certified an outage in the submission process. No score was assigned.',
  ],
  quorum: [
    'Validator quorum missing',
    'Too few configured validators held permits at the seed block to certify this round.',
  ],
  benchmark: [
    'Benchmark pending',
    'The optimization proof is still outstanding. A score requires a verified benchmark.',
  ],
  disagreement: ['Conflicting results', 'The validators reported different result digests.'],
  pending: ['Settlement pending', 'A matching pair of certified results is still unavailable.'],
};

export type Decision = {
  checked: number | null;
  deadline: number;
  order: number[];
  selected: number | null;
  change?: string;
  basis?: Record<
    string,
    { days: number; valid: number; due: number; adjusted: string; sumDaily: string; worst: string }
  >;
};

type Outcome = {
  days: number;
  positive_days: number;
  wins: number;
  ties: number;
  losses: number;
  baseline: string;
  miner: string;
  change: string;
  worst_loss: string;
};

type Comparison = {
  after: string;
  decisions: Record<string, Decision>;
  currencies: Record<
    string,
    {
      cases: number;
      selected: number;
      multiple: number;
      automatic: Outcome;
      qualifiedForecast: Outcome;
      fixed: Record<string, Outcome>;
    }
  >;
};

type Calculation = {
  parts: {
    market: string;
    template: Kind;
    score: number;
    net: string;
    missed: string;
    gap: string;
  }[];
  raw: string;
  credit: string;
  shared: number[];
  overlap?: Record<string, { matching: number; rounds: number }>;
};

export type Evaluation = {
  reason?: keyof typeof reasons;
  certificate?: string;
  id: string;
  seedBlock: number;
  template: Kind;
  asset: {
    power_mw?: number;
    energy_mwh?: number;
    plant?: string;
    capacity_mw?: number;
    battery?: { energy_mwh: number };
    profile?: string;
    max_mw?: number;
  };
  currency: string;
  checkpoint: string;
  result: null | {
    baseline: string;
    hindsight: string;
    profits: Record<string, string>;
    certificate: string;
  };
};

export type Participant = {
  node: string;
  role: string;
  uid: number | null;
  hotkey: string;
  permit: boolean;
  phase: string;
  heartbeat: number;
  incentive: number | null;
  alphaRao: number | null;
};

type Board = {
  rows: {
    uid: number;
    valid: number;
    due: number;
    wins: number;
    days: number;
    eligible: boolean;
    score: number | null;
    reliability: number | null;
    weight: number;
  }[];
  total: number;
  opportunities: number;
  groups: Record<string, number>;
};

export type Snapshot = {
  comparison?: Comparison | null;
  calculations?: Record<string, Record<string, Calculation>>;
  netuid: number;
  updated: number;
  height: number;
  blockTime: number;
  firstDay: string;
  lastDay: string;
  rounds: number;
  firstEmission: number | null;
  split: number[];
  participants: Participant[];
  evaluations: Evaluation[];
  weights: Record<string, Record<string, Record<string, number>>>;
  credits?: Record<string, { afterRao: number; beforeRao: number; block: number }>;
  scores: null | {
    markets: Record<string, number>;
    matched: number;
    expected: number;
    due: number;
    disagreements: number;
    nextCheckpoint: string | null;
  };
  leaderboard: Record<string, Board> | null;
  activity: null | {
    nextSeed: string | null;
    revealing: string[];
    revealEnds: string | null;
    open: null | {
      rounds: string[];
      markets: string[];
      deadline: string;
      blocks: Record<string, number> | null;
    };
  };
};

const roles: Record<string, string> = {
  v1: 'Validator 1',
  v2: 'Validator 2',
  m1: 'Baseline',
  m2: 'Forecast',
  m3: 'Copier',
  m4: 'Clone',
  m5: 'Late reveal',
  m6: 'Statistical',
  m7: 'ML forecast',
  m8: 'Risk-aware',
};
export function nameFor(person: Participant) {
  return roles[person.node] ?? person.role;
}
export function minerName(report: Snapshot, uid: number) {
  const person = report.participants.find((p) => p.uid === uid);
  return person ? nameFor(person) : 'UID ' + uid;
}
export const productOf = (round: string) => products[round.replace(/-\d+$/, '')];
export const fmt = (n: number, digits = 0) =>
  n.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
const dateFormat = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
});
export const range = (data: Snapshot) =>
  dateFormat.formatRange(new Date(data.firstDay), new Date(data.lastDay));
const clock = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
  timeZone: 'UTC',
});
export const time = (date: string | number) => clock.format(new Date(date)) + ' UTC';

export async function readReport(signal: AbortSignal): Promise<Snapshot> {
  const response = await fetch('/network/status.json', {
    cache: 'no-store',
    signal,
  });
  if (!response.ok) throw new Error('Snapshot unavailable');
  const data: Snapshot = await response.json();
  if (
    data?.netuid !== 713 ||
    ![
      data.height,
      data.updated,
      data.blockTime,
      Date.parse(data.firstDay),
      Date.parse(data.lastDay),
    ].every(Number.isFinite) ||
    !Array.isArray(data.participants) ||
    !Array.isArray(data.evaluations) ||
    !Array.isArray(data.split) ||
    !data.weights ||
    (data.scores &&
      (!data.scores.markets ||
        !Number.isFinite(data.scores.due) ||
        !Number.isFinite(data.scores.matched))) ||
    Object.values(data.leaderboard ?? {}).some(
      (board) => !Array.isArray(board.rows) || !board.groups,
    ) ||
    data.evaluations.some(
      (entry) => !entry?.id || !entry.asset || (entry.result && !entry.result.profits),
    )
  )
    throw new Error('Invalid network snapshot');
  return data;
}

export function change(amount: number | string) {
  const value = Number(amount);
  return (value > 0 ? '+' : '') + fmt(value, 2);
}

export function scenarioLink(id: string) {
  return '/network?scenario=' + id;
}
