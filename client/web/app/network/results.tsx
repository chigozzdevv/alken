import { useEffect, useState } from 'react';
import { ChevronDown, Link2 } from 'lucide-react';
import { operatingDate } from '@/lib/catalog';
import { fmt, minerName, productOf, time, type Evaluation, type Snapshot } from './report';

function assetName({ template, asset }: Evaluation) {
  if (template === 'storage') return `Battery · ${asset.power_mw} MW / ${asset.energy_mwh} MWh`;
  if (template === 'producer')
    return `${asset.plant === 'solar' ? 'Solar' : 'Wind'} · ${asset.capacity_mw} MW + ${asset.battery?.energy_mwh} MWh battery`;
  const names: Record<string, string> = {
    factory: 'Factory',
    'crypto-miner': 'Mining load',
    'data-center': 'Data center',
  };
  return `${names[asset.profile ?? ''] ?? 'Flexible load'} · ${asset.max_mw} MW`;
}

function Result({ data, entry, linked }: { data: Snapshot; entry: Evaluation; linked: boolean }) {
  const { result, currency, checkpoint } = entry;
  const label = assetName(entry);
  if (!result) {
    const due = Date.parse(checkpoint) <= data.blockTime * 1000;
    return (
      <div className="case case-title" id={linked ? 'linked-case' : undefined}>
        <strong>{label}</strong>
        <span className={due ? 'caution' : ''}>
          {due ? 'No matched result' : 'Scoring due ' + time(checkpoint)}
        </span>
      </div>
    );
  }
  const money = (value: string) => fmt(Number(value), 2) + ' ' + currency;
  const plans = Object.entries(result.profits).sort((a, b) => Number(b[1]) - Number(a[1]));
  return (
    <details className="case" open={linked} id={linked ? 'linked-case' : undefined}>
      <summary className="case-title">
        <strong>{label}</strong>
        <span>Baseline {money(result.baseline)}</span>
        <span>{plans.length ? 'Top plan ' + money(plans[0][1]) : 'No accepted plans'}</span>
        <ChevronDown size={17} />
      </summary>
      <div className="case-values">
        <dl>
          <div>
            <dt>Baseline</dt>
            <dd>{money(result.baseline)}</dd>
          </div>
          <div>
            <dt>Best in hindsight</dt>
            <dd>{money(result.hindsight)}</dd>
          </div>
          {plans.map(([uid, value]) => (
            <div key={uid}>
              <dt>
                {minerName(data, Number(uid))} · UID {uid}
              </dt>
              <dd>{money(value)}</dd>
            </div>
          ))}
        </dl>
        <div className="certificate">
          Certificate<code>{result.certificate}</code>
          <a href={'?scenario=' + entry.id}>
            <Link2 size={15} />
            Link to result
          </a>
        </div>
      </div>
    </details>
  );
}

const groupOf = (id: string) => id.slice(0, id.lastIndexOf('/'));

export function Results({ data, scenario }: { data: Snapshot; scenario: string | null }) {
  const [selection, setSelection] = useState<string>();
  const groups = new Map<string, Evaluation[]>();
  for (const entry of data.evaluations) {
    const key = groupOf(entry.id);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(entry);
  }
  const order = [...groups.keys()].reverse();
  const days = [...new Set(order.map((key) => key.split('/')[0]))];
  const missing = scenario !== null && !data.evaluations.some((entry) => entry.id === scenario);
  const choice =
    selection ??
    (missing
      ? ''
      : scenario
        ? groupOf(scenario)
        : (order.find((id) => groups.get(id)?.some((c) => c.result)) ?? order[0] ?? ''));
  const entries = groups.get(choice) ?? [];
  const day = choice.split('/')[0];
  const rounds = (date: string) =>
    [...groups.keys()].filter((group) => group.startsWith(date + '/'));

  useEffect(() => {
    if (scenario) document.getElementById('linked-case')?.scrollIntoView({ block: 'center' });
  }, [scenario]);
  function select(group: string) {
    setSelection(group);
    if (location.search) history.replaceState(null, '', '/network#evaluations');
  }
  return (
    <section className="network-section">
      <div className="view-heading">
        <h2>Scenario results</h2>
        {!!groups.size && (
          <div className="network-filters">
            <select
              aria-label="Operating day"
              value={day}
              onChange={(event) => select(rounds(event.target.value)[0])}
            >
              {!day && (
                <option disabled value="">
                  Choose a day
                </option>
              )}
              {days.map((date) => (
                <option value={date} key={date}>
                  {operatingDate(date)}
                </option>
              ))}
            </select>
            <select
              aria-label="Market and product"
              value={choice}
              disabled={!day}
              onChange={(event) => select(event.target.value)}
            >
              {rounds(day).map((key) => {
                const [, round, market] = key.split('/');
                return (
                  <option key={key} value={key}>
                    {market.toUpperCase()} · {productOf(round)} {round.split('-').at(-1)}
                  </option>
                );
              })}
            </select>
          </div>
        )}
      </div>
      <p id="origin">
        {entries.length
          ? `${entries.filter((e) => e.result).length} of ${entries.length} results certified · Modeled profit · Seed block ${fmt(entries[0].seedBlock)}`
          : missing
            ? 'The linked scenario is unavailable. Choose an operating day to see other results.'
            : 'No operating days are available yet.'}
      </p>
      <div id="cases">
        {entries.map((entry) => (
          <Result
            key={entry.id}
            data={data}
            entry={entry}
            linked={!selection && entry.id === scenario}
          />
        ))}
      </div>
    </section>
  );
}
