import { ChevronDown } from 'lucide-react';
import { operatingDate, regions } from '@/lib/catalog';
import { reasons, scenarioLink, fmt, productOf, range, time, type Snapshot } from './report';

function Coverage({ data }: { data: Snapshot }) {
  const counts = new Map<string, { due: number; matched: number }>();
  for (const entry of data.evaluations) {
    if (Date.parse(entry.checkpoint) > data.blockTime * 1000) continue;
    const [day, , market] = entry.id.split('/');
    const key = day + '/' + market;
    const tally = counts.get(key) ?? { due: 0, matched: 0 };
    tally.due++;
    if (entry.result) tally.matched++;
    counts.set(key, tally);
  }
  const days: string[] = [];
  for (let t = Date.parse(data.firstDay); t <= Date.parse(data.lastDay); t += 86400000)
    days.push(new Date(t).toISOString().slice(0, 10));
  return (
    <div className="network-matrix">
      <div className="calendar-heading">
        <h3>Results by market</h3>
        <span>{range(data)}</span>
      </div>
      <div className="tablewrap">
        <table aria-label="Matching scores by market and operating day">
          <thead>
            <tr>
              <th scope="col">
                <span>Market</span>
                <span>Day</span>
              </th>
              {days.map((day) => (
                <th scope="col" key={day} aria-label={operatingDate(day)}>
                  {Number(day.slice(-2))}
                </th>
              ))}
              <th scope="col">Total</th>
            </tr>
          </thead>
          <tbody id="progress">
            {regions.map(({ id, code, flag }) => (
              <tr key={id}>
                <th scope="row">
                  <img src={`/coverage/${flag}.svg`} alt="" width="19" height="13" />
                  {code}
                </th>
                {days.map((day) => {
                  const cell = counts.get(day + '/' + id);
                  const state = !cell
                    ? 'upcoming'
                    : !cell.matched
                      ? 'unscored'
                      : cell.matched === cell.due
                        ? 'complete'
                        : 'partial';
                  const detail = cell ? `${cell.matched} of ${cell.due} due scored` : 'None due';
                  const label = `${code} · ${operatingDate(day)} · ${detail}`;
                  return (
                    <td key={day} data-state={state} title={label} aria-label={label}>
                      {cell?.matched}
                    </td>
                  );
                })}
                <td>{data.scores?.markets[id] ?? '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="matrix-key">
        <span data-state="complete">All matched</span>
        <span data-state="partial">Partial</span>
        <span data-state="unscored">No match</span>
        <span data-state="upcoming">Not due</span>
      </div>
    </div>
  );
}

function Unmatched({ data }: { data: Snapshot }) {
  const due = data.evaluations.filter(
    (entry) => !entry.result && Date.parse(entry.checkpoint) <= data.blockTime * 1000,
  );
  if (!due.length) return null;
  return (
    <section className="unmatched">
      <h3>{due.length} unmatched scenarios</h3>
      <div>
        {Object.entries(reasons).map(([reason, [label, detail]]) => {
          const entries = due.filter((entry) => (entry.reason ?? 'pending') === reason);
          if (!entries.length) return null;
          const groups = new Map<string, typeof entries>();
          for (const entry of entries) {
            const group = entry.id.slice(0, entry.id.lastIndexOf('/'));
            if (!groups.has(group)) groups.set(group, []);
            groups.get(group)!.push(entry);
          }
          return (
            <details className="explanation" key={reason}>
              <summary>
                {label}
                <span>{entries.length}</span>
                <ChevronDown size={16} />
              </summary>
              <p>{detail}</p>
              {[...groups].map(([key, items]) => {
                const [day, round, market] = key.split('/');
                return (
                  <a href={scenarioLink(items[0].id)} key={key}>
                    {operatingDate(day)} · {market.toUpperCase()} · {productOf(round)}{' '}
                    {round.at(-1)}
                    <span>{items.length}</span>
                  </a>
                );
              })}
            </details>
          );
        })}
      </div>
    </section>
  );
}

function Activity({ data, miners }: { data: Snapshot; miners: number }) {
  const { activity, scores } = data;
  const open = activity?.open;
  const status = !activity
    ? 'Round updates unavailable'
    : open
      ? open.blocks
        ? `${Object.keys(open.blocks).length} of ${miners} miners committed`
        : 'Commitment count unavailable'
      : activity.revealing.length
        ? 'Revealing schedules'
        : activity.nextSeed
          ? 'Waiting for the next round'
          : 'Commitment windows closed';
  return (
    <section className="network-activity">
      <div>
        <h2>Round activity</h2>
        <p>{status}</p>
      </div>
      <dl>
        {open && (
          <>
            <div>
              <dt>Markets</dt>
              <dd>{open.markets.join(', ').toUpperCase()}</dd>
            </div>
            <div>
              <dt>Product</dt>
              <dd>
                {[...new Set(open.rounds.map((id) => productOf(id.split('/')[1])))].join(' & ')}
              </dd>
            </div>
            <div>
              <dt>Commit by</dt>
              <dd>{time(open.deadline)}</dd>
            </div>
          </>
        )}
        {activity?.revealEnds && (
          <div>
            <dt>Reveal by</dt>
            <dd>{time(activity.revealEnds)}</dd>
          </div>
        )}
        {activity?.nextSeed && activity.nextSeed !== open?.deadline && (
          <div>
            <dt>Next round</dt>
            <dd>{time(activity.nextSeed)}</dd>
          </div>
        )}
        {scores?.nextCheckpoint && (
          <div>
            <dt>Next scoring</dt>
            <dd>{time(scores.nextCheckpoint)}</dd>
          </div>
        )}
      </dl>
    </section>
  );
}

export function Overview({ data }: { data: Snapshot }) {
  const { scores, participants } = data;
  const miners = participants.filter((p) => p.role !== 'validator' && p.uid !== null).length;
  const permits = participants.filter((p) => p.role === 'validator' && p.permit).length;
  return (
    <>
      <section className="network-coverage">
        <div className="coverage-stat">
          <h2>Scoring coverage</h2>
          <div className="rate">
            {scores?.due ? (
              <>
                {fmt((scores.matched * 100) / scores.due, 1)}
                <span>%</span>
              </>
            ) : (
              '—'
            )}
          </div>
          <p id="agreement">
            {!scores
              ? 'Waiting for validator reports.'
              : scores.due
                ? `${scores.matched} of ${scores.due} due scenarios matched across both validators.`
                : 'No scenarios are due yet.'}
          </p>
          {scores && (
            <details className="explanation">
              <summary>
                How it’s measured <ChevronDown size={15} />
              </summary>
              <p>
                Each cell counts matching scores for that operating day. Missing and conflicting
                scores stay in the total. {scores.disagreements} conflicting results reported.
              </p>
              <p>
                The target across {data.rounds} rounds is 95% ({Math.ceil(scores.expected * 0.95)}{' '}
                of {scores.expected} scenarios).
              </p>
            </details>
          )}
        </div>
        {scores && <Coverage data={data} />}
      </section>
      {scores && <Unmatched data={data} />}
      <Activity data={data} miners={miners} />
      <dl className="network-counts">
        <div>
          <dt>Registered miners</dt>
          <dd>{miners}</dd>
        </div>
        <div>
          <dt>Validator permits</dt>
          <dd>{permits}</dd>
        </div>
        <div>
          <dt>Day-ahead / real-time rewards</dt>
          <dd>{data.split.map((n) => fmt(n * 100) + '%').join(' / ')}</dd>
        </div>
      </dl>
    </>
  );
}
