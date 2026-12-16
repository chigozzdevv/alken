'use client';

import Link from 'next/link';
import { useState } from 'react';
import { money, products, templates } from '@/lib/catalog';
import { request, useRead, useAction, type Job, type Rule } from '@/lib/customer';
import { Feedback, Waiting, useWorkspace } from '../workspace/shell';

export function JobList({ rows, results = false }: { rows: Job[]; results?: boolean }) {
  if (!rows.length) return <p>No schedules found.</p>;
  return (
    <div className="rows">
      {rows.map((row) => (
        <Link className="row" key={row.job} href={'/dashboard/schedules/' + row.job}>
          <div>
            <b>
              {row.day} · {row.market.toUpperCase()}
            </b>
            <p>
              {templates[row.template]} · {products[row.mechanism]}
            </p>
          </div>
          <div>{results ? money(row.profit, row.currency) : row.visibility}</div>
          <span>{results ? row.settlement : row.delivery} →</span>
        </Link>
      ))}
    </div>
  );
}

function Recurring() {
  const { data, error, refresh } = useRead<Rule[]>('recurrences');
  const action = useAction();
  const { canEdit } = useWorkspace();
  if (!data) return <Waiting error={error} retry={refresh} />;
  return (
    <section className="panel stack">
      <h2>Recurring schedules</h2>
      {!data.length && <p>No recurring rules.</p>}
      {data.map((r) => (
        <div key={r.asset + r.mechanism} className="row">
          <Link href={'/dashboard/assets/' + r.asset}>
            <b>
              {products[r.mechanism]} · {r.start} onwards
            </b>
            <p>
              {r.weekdays
                .map((n) => ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'][n - 1])
                .join(', ')}
              {r.end ? ' through ' + r.end : ''}
            </p>
            <small>{r.asset}</small>
          </Link>
          {canEdit && (
            <button
              className="text danger"
              disabled={action.busy}
              onClick={() => {
                if (confirm('Remove this rule and its uncommitted automatic jobs?'))
                  void action.run(async () => {
                    await request('assets/' + r.asset + '/recurrences/' + r.mechanism, 'DELETE');
                    location.reload();
                  });
              }}
            >
              Remove rule
            </button>
          )}
        </div>
      ))}
      <Feedback state={action} />
    </section>
  );
}
export function History({ results = false }: { results?: boolean }) {
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const { canEdit } = useWorkspace();
  const { data, error, refresh } = useRead<Job[]>('jobs?limit=25&offset=' + offset + query);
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
      {results && (
        <p>
          Modeled profit uses the issued plan and observed market prices. Pending comparisons appear
          after settlement.
        </p>
      )}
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
            setQuery('&' + q);
            refresh();
          }}
        >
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
        {data ? <JobList rows={data} results={results} /> : <Waiting error={error} retry={refresh} />}
        <div className="actions">
          {offset > 0 && (
            <button className="text" onClick={() => setOffset(offset - 25)}>
              Previous
            </button>
          )}
          {data?.length === 25 && (
            <button className="text" onClick={() => setOffset(offset + 25)}>
              Next
            </button>
          )}
        </div>
      </section>
      {!results && <Recurring />}
    </>
  );
}
