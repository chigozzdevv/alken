import { useState } from 'react';
import { ChevronDown } from 'lucide-react';
import { templates } from '@/lib/catalog';
import { fmt, minerName, nameFor, type Snapshot } from './report';

const percent = (value: number) => fmt(value * 100, 3) + '%';

export function Rewards({ data, product }: { data: Snapshot; product: string }) {
  const [chosen, setChosen] = useState<number>();
  const board = data.leaderboard?.[product];
  const calculations = data.calculations?.[product];
  const row = board?.rows.find((r) => r.uid === chosen) ?? board?.rows[0];
  if (!board || !row || !calculations?.[row.uid]) return null;
  const { uid } = row;
  const calc = calculations[uid];
  const group = [uid, ...calc.shared];
  const total = Object.values(calculations).reduce((sum, c) => sum + Number(c.credit), 0);
  const matrix = data.weights[product === 'day-ahead' ? 'dayAhead' : 'realTime'];
  const miner = data.participants.find((p) => p.uid === uid);
  const receipt = miner && data.credits?.[miner.hotkey];
  return (
    <section className="rewards">
      <div className="view-heading">
        <h3>Score and rewards</h3>
        <div className="network-filters">
          <select
            aria-label="Inspect miner"
            value={uid}
            onChange={(e) => setChosen(Number(e.target.value))}
          >
            {board.rows.map((r) => (
              <option value={r.uid} key={r.uid}>
                {minerName(data, r.uid)} · UID {r.uid}
              </option>
            ))}
          </select>
        </div>
      </div>
      <dl className="weight-summary">
        <div>
          <dt>Score</dt>
          <dd>{row.score == null ? '—' : fmt(row.score, 6)}</dd>
        </div>
        <div>
          <dt>Calculated weight</dt>
          <dd>{percent(row.weight)}</dd>
        </div>
        {data.participants
          .filter((p) => p.role === 'validator' && p.uid !== null)
          .map((p) => {
            const weights = matrix?.[p.uid!];
            return (
              <div key={p.node}>
                <dt>{nameFor(p)} · on chain</dt>
                <dd>{weights && Object.keys(weights).length ? percent(weights[uid] ?? 0) : '—'}</dd>
              </div>
            );
          })}
      </dl>
      <details className="explanation">
        <summary>
          Score calculation <ChevronDown size={16} />
        </summary>
        <p>
          Each score takes the net gain above baseline, subtracts the opportunity lost to missed
          plans, then divides by the total opportunity. Asset scores are averaged within each
          market. Markets have equal weight.
        </p>
        {calc.parts.length ? (
          <table className="audit-table score-parts" aria-label="Score by market and asset">
            <thead>
              <tr>
                <th>Market &amp; asset</th>
                <th>Net gain</th>
                <th>Missed</th>
                <th>Opportunity</th>
                <th>Score</th>
              </tr>
            </thead>
            <tbody>
              {calc.parts.map((part) => {
                const currency = data.evaluations.find(
                  (e) => e.id.split('/')[2] === part.market,
                )?.currency;
                return (
                  <tr key={part.market + part.template}>
                    <th scope="row">
                      {part.market.toUpperCase()} · {templates[part.template]}{' '}
                      <small>{currency}</small>
                    </th>
                    <td data-title="Net gain">{fmt(Number(part.net), 2)}</td>
                    <td data-title="Missed">{fmt(Number(part.missed), 2)}</td>
                    <td data-title="Opportunity">{fmt(Number(part.gap), 2)}</td>
                    <td data-title="Score">{fmt(part.score, 6)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        ) : (
          <p>No market and asset pair meets the scoring requirements yet.</p>
        )}
      </details>
      <details className="explanation">
        <summary>
          Duplicate handling {calc.shared.length ? '· Shared credit' : ''}
          <ChevronDown size={16} />
        </summary>
        <p>
          Ranked miners with positive scores earn credit equal to score² × acceptance rate. Plans
          match when their average normalized distance is below 1% in a round. A pair joins the same
          group when it matches in more than half its shared rounds. Linked pairs form one group.
        </p>
        {Number(calc.raw) > 0 ? (
          <>
            <p>
              {fmt(row.score!, 6)}² × {row.valid}/{row.due} = {fmt(Number(calc.raw), 8)} before
              sharing.
            </p>
            {Object.entries(calc.overlap ?? {}).map(([id, pair]) => (
              <p key={id}>
                {minerName(data, Number(id))} · {pair.matching} of {pair.rounds} shared rounds
                matched.
              </p>
            ))}
            {calc.shared.length ? (
              <p>
                {group.map((k) => minerName(data, k)).join(' + ')} · Highest credit{' '}
                {fmt(Math.max(...group.map((k) => Number(calculations[k].raw))), 8)} ÷{' '}
                {group.length} = {fmt(Number(calc.credit), 8)} per miner.
              </p>
            ) : (
              <p>No duplicate group. This miner keeps its full credit.</p>
            )}
            <p>
              Credit divided by total credit · {fmt(Number(calc.credit), 8)} / {fmt(total, 8)} ={' '}
              {percent(row.weight)}.
            </p>
          </>
        ) : (
          <p>This miner has no positive eligible score and receives no ranking credit.</p>
        )}
      </details>
      <details className="explanation">
        <summary>
          Reward evidence <ChevronDown size={16} />
        </summary>
        <p>
          On-chain weights reflect block {fmt(data.height)}. They can lag the latest calculation.
          Each validator submits weights separately for each product.
        </p>
        <p>
          {receipt
            ? 'First observed testnet stake increase across products · ' +
              fmt((receipt.afterRao - receipt.beforeRao) / 1e9, 9) +
              ' alpha at block ' +
              fmt(receipt.block) +
              '.'
            : 'No confirmed testnet credit for this miner yet.'}
        </p>
      </details>
    </section>
  );
}
