'use client';

import Link from 'next/link';
import { useState } from 'react';
import { money, marketName, operatingDate, products } from '@/lib/catalog';
import { useRead, type Job } from '@/lib/customer';
import { Waiting, useWorkspace } from '../workspace/shell';
import { BaselineChange, PerformanceSummary, type Summary } from './profit-comparison';
import { Recurring } from './recurring';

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

export function JobList({ rows, results = false }: { rows: Job[]; results?: boolean }) {
  if (!rows.length)
    return <p>{results ? 'No results for this selection.' : 'No schedules found.'}</p>;
  return (
    <div className="rows">
      {rows.map((row) => (
        <Link className="row schedule-row" key={row.job} href={'/dashboard/schedules/' + row.job}>
          <div>
            <b>{row.asset_name}</b>
            <p>
              {operatingDate(row.day)} · {marketName(row.market)} · {products[row.mechanism]}
            </p>
          </div>
          {results && row.settlement === 'settled' && (
            <>
              <div>
                {row.template === 'consumer' ? 'Estimated cost ' : 'Modeled profit '}
                <b>
                  {money(row.template === 'consumer' ? row.energy_cost : row.profit, row.currency)}
                </b>
                {row.settlement_basis === 'zero-contract-imbalance-benchmark' && (
                  <p>Zero-contract benchmark</p>
                )}
              </div>
              <BaselineChange row={row} />
            </>
          )}
          {!results && <small>{row.visibility === 'public' ? 'Public' : 'Private'}</small>}
          <span>{results ? resultStatus(row) : planStatus(row)} →</span>
        </Link>
      ))}
    </div>
  );
}

export function History({ results = false }: { results?: boolean }) {
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const { canEdit } = useWorkspace();
  const { data, error, refresh } = useRead<Job[]>('jobs?limit=26&offset=' + offset + query);
  const summary = useRead<Summary>(
    results ? 'jobs/summary' + (query.length > 1 ? '?' + query.slice(1) : '') : null,
  );
  const options = useRead<{ id: string; name: string; market: string }[]>('assets/options');
  const rows = data?.slice(0, 25);
  const next = data?.length === 26;
  return (
    <>
      <div className="split">
        <h1>{results ? 'Results' : 'Schedules'}</h1>
        {!results && canEdit && (
          <Link className="btn" href="/dashboard/schedules/new">
            Request schedule
          </Link>
        )}
      </div>
      <section className="panel stack">
        <form
          className="filters"
          onSubmit={(e) => {
            e.preventDefault();
            const q = new URLSearchParams();
            new FormData(e.currentTarget).forEach((v, k) => {
              if (v) q.set(k, String(v));
            });
            setOffset(0);
            setQuery(q.size ? '&' + q : '');
            summary.refresh();
            refresh();
          }}
        >
          <label>
            Asset
            <select name="asset">
              <option value="">All assets</option>
              {options.data?.map((asset) => (
                <option key={asset.id} value={asset.id}>
                  {asset.name || marketName(asset.market)}
                </option>
              ))}
            </select>
          </label>
          <label>
            From
            <input type="date" name="from" />
          </label>
          <label>
            To
            <input type="date" name="to" />
          </label>
          <label>
            Product
            <select name="mechanism">
              <option value="">All products</option>
              {Object.entries(products).map(([key, p]) => (
                <option value={key} key={key}>
                  {p}
                </option>
              ))}
            </select>
          </label>
          <button className="btn secondary">Filter</button>
        </form>
        {options.error && <Waiting error={options.error} retry={options.refresh} />}
        {results &&
          rows &&
          rows.length > 0 &&
          (summary.data ? (
            <PerformanceSummary summary={summary.data} />
          ) : (
            <Waiting error={summary.error} retry={summary.refresh} />
          ))}
        {rows ? (
          <JobList rows={rows} results={results} />
        ) : (
          <Waiting error={error} retry={refresh} />
        )}
        {(offset > 0 || next) && (
          <div className="actions">
            {offset > 0 && (
              <button className="text" onClick={() => setOffset(offset - 25)}>
                Previous
              </button>
            )}
            {next && (
              <button className="text" onClick={() => setOffset(offset + 25)}>
                Next
              </button>
            )}
          </div>
        )}
      </section>
      {!results && <Recurring onChange={refresh} />}
    </>
  );
}
