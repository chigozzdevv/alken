import { useState } from 'react';
import { ChevronDown, ArrowUpRight } from 'lucide-react';
import { operatingDate } from '@/lib/catalog';
import { change, fmt, minerName, scenarioLink, time, type Snapshot } from './report';
import { assetName } from './results';

export function Performance({ data }: { data: Snapshot }) {
  const [unit, setUnit] = useState('CAD');
  const [filter, setFilter] = useState('all');
  const [limit, setLimit] = useState(8);
  const report = data.comparison;
  const currencies = Object.keys(report?.currencies ?? {}).sort();
  const currency = currencies.includes(unit) ? unit : currencies[0];
  if (!report || !currency)
    return (
      <section className="network-section">
        <h2>Economic performance</h2>
        <p>Waiting for verified selection history and matched results.</p>
      </section>
    );
  const summary = report.currencies[currency];
  const { automatic, cases, multiple, selected } = summary;
  const strategies = [
    { name: 'Automatic', result: automatic },
    { name: 'Forecast when eligible', result: summary.qualifiedForecast },
    ...Object.entries(summary.fixed).map(([uid, result]) => ({
      name: minerName(data, Number(uid)),
      result,
    })),
  ];
  const records = data.evaluations
    .filter((entry) => {
      const decision = report.decisions[entry.id];
      if (entry.currency !== currency || !entry.result || !decision) return false;
      return (
        filter === 'all' ||
        (filter === 'fallback' ? decision.selected === null : decision.selected !== null)
      );
    })
    .reverse();
  return (
    <section className="network-section performance">
      <div className="view-heading">
        <h2>Economic performance</h2>
        <div className="network-filters">
          <select
            aria-label="Currency"
            value={currency}
            onChange={(event) => {
              setUnit(event.target.value);
              setLimit(8);
              setFilter('all');
            }}
          >
            {currencies.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </div>
      </div>
      <p>
        Historical replay · Modeled change from baseline across {cases} public scenarios over{' '}
        {automatic.days} operating days.
      </p>
      <div className="comparison-grid">
        <div className="comparison-total">
          <h3>Automatic selection</h3>
          <strong>
            {change(automatic.change)} <span>{currency}</span>
          </strong>
          <p>
            {selected} planner schedules · {cases - selected} baseline fallbacks
          </p>
          <details className="explanation">
            <summary>
              How selection works <ChevronDown size={16} />
            </summary>
            <p>
              This replay uses matched cases after all four strategies registered on{' '}
              {time(report.after)}. Alken ranks eligible planners using the last verified check
              within the hour before commitment. The first one with an accepted schedule is used.
            </p>
            <p>
              {multiple} of {cases} cases had more than one eligible strategy. Forecast when
              eligible applies the same checks to Forecast alone. Fixed strategies use every
              accepted schedule. Missing choices fall back to the baseline.
            </p>
            <p>
              Baseline {fmt(Number(automatic.baseline), 2)} {currency} · Automatic{' '}
              {fmt(Number(automatic.miner), 2)} {currency}. These values use published prices and
              simulated assets.
            </p>
          </details>
        </div>
        <table className="audit-table" aria-label="Modeled results against baseline">
          <thead>
            <tr>
              <th>Strategy</th>
              <th>Change ({currency})</th>
              <th>Wins / ties / losses</th>
            </tr>
          </thead>
          <tbody>
            {strategies.map(({ name, result }) => (
              <tr key={name}>
                <th scope="row">{name}</th>
                <td>{change(result.change)}</td>
                <td>
                  {result.wins} / {result.ties} / {result.losses}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="view-heading">
        <h3>Selection history</h3>
        <div className="network-filters">
          <select
            aria-label="Selection type"
            value={filter}
            onChange={(e) => {
              setFilter(e.target.value);
              setLimit(8);
            }}
          >
            <option value="all">All decisions</option>
            <option value="selected">Planner selected</option>
            <option value="fallback">Baseline used</option>
          </select>
        </div>
      </div>
      <div className="decision-list">
        {records.slice(0, limit).map((entry) => {
          const [date, round, market] = entry.id.split('/');
          const { selected: uid, change: delta } = report.decisions[entry.id];
          const amount =
            uid === null ? 0 : Number(entry.result!.profits[uid]) - Number(entry.result!.baseline);
          return (
            <a key={entry.id} href={scenarioLink(entry.id)}>
              <span>
                {market.toUpperCase()} · {operatingDate(date)}
                <small>
                  {round.startsWith('real') ? 'Real-time' : 'Day-ahead'} {round.at(-1)} · Case{' '}
                  {Number(entry.id.split('/')[3]) + 1}
                </small>
              </span>
              <span>{assetName(entry)}</span>
              <span>{uid === null ? 'Baseline' : minerName(data, uid)}</span>
              <span>
                {change(delta ?? amount)} {currency}
              </span>
              <ArrowUpRight size={15} aria-hidden />
            </a>
          );
        })}
        {!records.length && <p>No decisions match this filter.</p>}
        {limit < records.length && (
          <button onClick={() => setLimit(limit + 12)}>
            Show more <ChevronDown size={16} />
          </button>
        )}
      </div>
    </section>
  );
}
