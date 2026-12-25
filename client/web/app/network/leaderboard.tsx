import { Rewards } from './rewards';
import { RowDetails } from './row-details';
import { useState } from 'react';
import { ChevronDown } from 'lucide-react';
import { docs, products, templates, type Kind } from '@/lib/catalog';
import { fmt, minerName, type Snapshot } from './report';

export function Leaderboard({ data }: { data: Snapshot }) {
  const [product, setProduct] = useState('day-ahead');
  const board = data.leaderboard?.[product];
  return (
    <section className="network-section">
      <div className="view-heading">
        <h2>Miner leaderboard</h2>
        <div className="product-switch">
          {Object.entries(products).map(([key, title]) => (
            <button
              key={key}
              data-product={key}
              aria-pressed={product === key}
              onClick={() => setProduct(key)}
            >
              {title}
            </button>
          ))}
        </div>
      </div>
      <p aria-live="polite">
        {!board
          ? 'Waiting for both validator reports and registration records.'
          : !board.total
            ? `No certified ${product} results yet.`
            : `Last 14 days · ${board.opportunities} of ${board.total} scenarios had room to beat the baseline.`}
      </p>
      {!!board?.total && (
        <>
          <table className="network-table ranking">
            <thead>
              <tr>
                <th>Miner</th>
                <th>Score</th>
                <th>Beat baseline</th>
                <th>Accepted plans</th>
                <th>Active days</th>
                <th>Public ranking</th>
              </tr>
            </thead>
            <tbody id="ranking">
              {board.rows.map((row) => {
                const rank = row.eligible
                  ? board.rows.findIndex((other) => other.eligible && other.score === row.score) + 1
                  : '—';
                return (
                  <tr key={row.uid}>
                    <th scope="row">
                      <span className="rank">{rank}</span>
                      {minerName(data, row.uid)}
                      <small>UID {row.uid}</small>
                      <RowDetails name={minerName(data, row.uid)} />
                    </th>
                    <td
                      className="score"
                      title={row.score === null ? undefined : fmt(row.score, 6)}
                    >
                      {row.score === null ? '—' : fmt(row.score, 4)}
                    </td>
                    <td data-label="Beat baseline">
                      {row.valid ? `${row.wins} / ${row.valid}` : '—'}
                    </td>
                    <td data-label="Accepted">{row.due ? `${row.valid} / ${row.due}` : '—'}</td>
                    <td data-label="Days">{row.days}</td>
                    <td data-label="Public ranking">
                      {row.eligible
                        ? 'Ranked'
                        : row.valid || !row.due
                          ? 'Pending'
                          : 'No valid plans'}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <details className="explanation">
            <summary>
              How miners rank <ChevronDown size={16} />
            </summary>
            <p>
              Validators score how much of the possible improvement each miner captured at published
              prices. Losses and missed submissions reduce the score. Ties share a rank and similar
              schedules share credit.
            </p>
            <p>
              Ranking requires valid plans for at least 95% of cases since registration in this
              window, with opportunities on at least two active days. Only positive scores earn
              weight. Private schedules require{' '}
              <a href={docs + '/architecture/api#customer-qualification'}>
                separate planner qualification
              </a>
              .
            </p>
            <p>
              Each group needs at least 10 cases with room for improvement. Their combined
              opportunity must reach 1% of the sum of absolute best achievable profits.
            </p>
            <dl className="group-list">
              {Object.entries(board.groups).map(([group, count]) => {
                const [market, kind] = group.split('/');
                return (
                  <div key={group}>
                    <dt>
                      {market.toUpperCase()} · {templates[kind as Kind]}
                    </dt>
                    <dd>{count} / 10</dd>
                  </div>
                );
              })}
            </dl>
          </details>
          <Rewards data={data} product={product} />
        </>
      )}
    </section>
  );
}
