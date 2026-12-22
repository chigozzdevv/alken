'use client';

import {
  ArrowUpRight,
  ChevronRight,
  Globe,
  LockKeyhole,
  Plus,
  SlidersHorizontal,
} from 'lucide-react';
import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { marketName, marketTime, operatingDate, products } from '@/lib/catalog';
import { useRead, type Job } from '@/lib/customer';
import { Waiting, useWorkspace } from '../workspace/shell';
import { gainInCents } from './performance';
import {
  BaselineChange,
  modeledOutcome,
  PerformanceSummary,
  type Summary,
} from './profit-comparison';
import { Recurring } from './recurring';
import styles from './history.module.css';

export function planStatus(row: Job) {
  return row.delivery === 'delivered'
    ? 'Schedule ready'
    : row.delivery === 'unavailable'
      ? 'No schedule'
      : 'In progress';
}

export function resultStatus(row: Job) {
  return row.settlement === 'settled'
    ? 'Results ready'
    : row.settlement === 'pending'
      ? 'Results pending'
      : 'Results unavailable';
}

function Status({ row, results }: { row: Job; results: boolean }) {
  const state = results ? row.settlement : row.delivery;
  const at = results ? row.checkpoint : row.delivery_at;
  const scheduled = state === 'pending' && Date.parse(at) > Date.now();
  return (
    <div className={styles.status} data-state={state}>
      <span>
        {scheduled
          ? results
            ? 'Price check'
            : 'Plan expected'
          : results
            ? resultStatus(row)
            : planStatus(row)}
      </span>
      {scheduled && (
        <time dateTime={at}>
          {marketTime(at, Intl.DateTimeFormat().resolvedOptions().timeZone)}
        </time>
      )}
    </div>
  );
}

function Outcome({ row }: { row: Job }) {
  const { label, amount } = modeledOutcome(row);
  return (
    <div className={styles.outcome}>
      <span>{label}</span>
      <b>{amount}</b>
      {row.settlement_basis === 'zero-contract-imbalance-benchmark' && (
        <span>Zero-contract benchmark</span>
      )}
    </div>
  );
}

function Latest({ row }: { row: Job }) {
  return (
    <Link className={styles.latest} href={'/dashboard/schedules/' + row.job}>
      <div>
        <h2>Latest result</h2>
        <ArrowUpRight size={17} aria-hidden />
      </div>
      <p>
        {row.asset_name} · {operatingDate(row.day)} · {marketName(row.market)} ·{' '}
        {products[row.mechanism]}
      </p>
      <div>
        <Outcome row={row} />
        <BaselineChange row={row} />
      </div>
    </Link>
  );
}

export function JobList({ rows, results = false }: { rows: Job[]; results?: boolean }) {
  return (
    <div className={styles.list} data-results={results}>
      {rows.map((row) => (
        <Link className={styles.entry} key={row.job} href={'/dashboard/schedules/' + row.job}>
          <div className={styles.asset}>
            <b>{row.asset_name}</b>
            <span>{marketName(row.market)}</span>
          </div>
          <div className={styles.day}>
            <time dateTime={row.day}>{operatingDate(row.day)}</time>
            <span>{products[row.mechanism]}</span>
          </div>
          {!results && (
            <span className={styles.access}>
              {row.visibility === 'public' ? (
                <>
                  <Globe size={14} aria-hidden /> Public
                </>
              ) : (
                <>
                  <LockKeyhole size={14} aria-hidden /> Private
                </>
              )}
            </span>
          )}
          {results && row.settlement === 'settled' ? (
            <>
              <Outcome row={row} />
              <BaselineChange row={row} />
            </>
          ) : (
            <Status row={row} results={results} />
          )}
          <ChevronRight className={styles.chevron} size={17} aria-hidden />
        </Link>
      ))}
    </div>
  );
}

function Filters({ query, apply }: { query: string; apply: (query: string) => void }) {
  const options = useRead<{ id: string; name: string; market: string }[]>('assets/options');
  const current = new URLSearchParams(query);
  const [from, setFrom] = useState(current.get('from') ?? '');
  return (
    <form
      className={styles.filters}
      onSubmit={(e) => {
        e.preventDefault();
        const q = new URLSearchParams();
        new FormData(e.currentTarget).forEach((v, k) => {
          if (v) q.set(k, String(v));
        });
        apply(q.toString());
      }}
    >
      <label>
        Asset
        <select
          name="asset"
          defaultValue={current.get('asset') ?? ''}
          key={String(!!options.data)}
          disabled={!options.data}
        >
          <option value="">All assets</option>
          {options.data?.map((asset) => (
            <option key={asset.id} value={asset.id}>
              {asset.name || marketName(asset.market)}
            </option>
          ))}
        </select>
      </label>
      <label>
        Product
        <select name="mechanism" defaultValue={current.get('mechanism') ?? ''}>
          <option value="">All products</option>
          {Object.entries(products).map(([key, p]) => (
            <option value={key} key={key}>
              {p}
            </option>
          ))}
        </select>
      </label>
      <label>
        From
        <input type="date" name="from" value={from} onChange={(e) => setFrom(e.target.value)} />
      </label>
      <label>
        To
        <input
          type="date"
          name="to"
          min={from || undefined}
          defaultValue={current.get('to') ?? ''}
        />
      </label>
      <div>
        <button className="btn" disabled={!options.data}>
          Apply filters
        </button>
      </div>
      {options.error && (
        <div className={styles.filterError}>
          <Waiting error={options.error} retry={options.refresh} />
        </div>
      )}
    </form>
  );
}

const pageSize = 25;

export function History({ results = false }: { results?: boolean }) {
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [expanded, setExpanded] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);
  const count = new URLSearchParams(query).size;
  const { canEdit } = useWorkspace();
  const { data, error, refresh } = useRead<Job[]>(
    `jobs?limit=${pageSize + 1}&offset=${offset}${query && '&' + query}`,
  );
  const summary = useRead<Summary>(results ? 'jobs/summary' + (query ? '?' + query : '') : null);
  const { refresh: updateTotals } = summary;
  const rows = data?.slice(0, pageSize);
  const next = data?.length === pageSize + 1;
  const latest = results && !offset ? rows?.find((row) => row.settlement === 'settled') : null;
  const rest = latest ? rows?.filter((row) => row !== latest) : rows;
  const baselines = results
    ? rows?.filter((row) => row.source === 'baseline' && gainInCents(row) != null).length
    : 0;
  const pending = rows?.some(
    (row) =>
      row.delivery === 'pending' ||
      (results && (row.settlement === 'pending' || row.comparisons?.baseline === 'pending')),
  );

  useEffect(() => {
    function sync() {
      if (document.hidden) return;
      refresh();
      if (results) updateTotals();
    }
    const timer = pending ? window.setInterval(sync, 60000) : undefined;
    window.addEventListener('focus', sync);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', sync);
    };
  }, [pending, refresh, results, updateTotals]);

  function apply(filters: string) {
    setOffset(0);
    setQuery(filters);
    setExpanded(false);
    toggle.current?.focus();
  }

  return (
    <>
      <div className="split">
        <h1>{results ? 'Results' : 'Schedules'}</h1>
        <div className={styles.tools}>
          {count > 0 && (
            <button className="text" onClick={() => apply('')}>
              Clear filters
            </button>
          )}
          <button
            ref={toggle}
            className="btn secondary"
            aria-expanded={expanded}
            aria-controls="schedule-filters"
            onClick={() => setExpanded(!expanded)}
          >
            <SlidersHorizontal size={15} aria-hidden /> Filters{count > 0 && <b>{count}</b>}
          </button>
          {!results && canEdit && (
            <Link className="btn" href="/dashboard/schedules/new">
              <Plus size={16} aria-hidden /> Request schedule
            </Link>
          )}
        </div>
      </div>
      <div
        id="schedule-filters"
        hidden={!expanded}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            setExpanded(false);
            toggle.current?.focus();
          }
        }}
      >
        {expanded && <Filters query={query} apply={apply} />}
      </div>
      {!rows ? (
        <Waiting error={error} retry={refresh} />
      ) : !rows.length ? (
        <div className={styles.empty}>
          <h2>{count ? 'No matches' : results ? 'No results yet' : 'No schedules yet'}</h2>
          {count ? (
            <p>Try another date or clear your filters.</p>
          ) : results ? (
            <Link className="text" href="/dashboard/schedules">
              View schedules <ArrowUpRight size={16} aria-hidden />
            </Link>
          ) : (
            canEdit && <p>Request a schedule for an active asset.</p>
          )}
        </div>
      ) : (
        <>
          {results && (
            <div className={styles.highlights}>
              {latest && <Latest row={latest} />}
              {summary.data ? (
                summary.data.compared > 1 &&
                baselines !== summary.data.compared && <PerformanceSummary summary={summary.data} />
              ) : (
                <Waiting error={summary.error} retry={summary.refresh} />
              )}
            </div>
          )}
          {rest && rest.length > 0 && <JobList rows={rest} results={results} />}
        </>
      )}
      {(offset > 0 || next) && (
        <nav className={styles.pages} aria-label="History pages">
          <button className="text" disabled={!offset} onClick={() => setOffset(offset - pageSize)}>
            Previous
          </button>
          <span>Page {offset / pageSize + 1}</span>
          <button className="text" disabled={!next} onClick={() => setOffset(offset + pageSize)}>
            Next
          </button>
        </nav>
      )}
      {!results && <Recurring onChange={refresh} />}
    </>
  );
}
