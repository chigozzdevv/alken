import { RowDetails } from './row-details';
import { ChevronDown } from 'lucide-react';
import { fmt, nameFor, time, type Participant, type Snapshot } from './report';

function Member({ person, data }: { person: Participant; data: Snapshot }) {
  const name = nameFor(person);
  const old = Date.now() / 1000 - person.heartbeat > 240 && person.phase !== 'finished';
  const commit = person.uid === null ? null : data.activity?.open?.blocks?.[person.uid];
  return (
    <tr>
      <th scope="row">
        {name}
        <small>UID {person.uid ?? '—'}</small>
        <RowDetails name={name} />
      </th>
      <td className={old || person.phase === 'retrying' ? 'caution' : ''}>
        {old ? 'Unconfirmed' : person.phase[0].toUpperCase() + person.phase.slice(1)}
      </td>
      <td data-label="Permit">
        {person.permit ? 'Granted' : person.role === 'validator' ? 'Pending' : '—'}
      </td>
      <td data-label="Commit block">{commit ? fmt(commit) : '—'}</td>
      <td data-label="Incentive">
        {person.incentive === null ? '—' : fmt(person.incentive * 100, 3) + '%'}
      </td>
      <td data-label="Alpha stake">
        {person.alphaRao === null ? '—' : fmt(person.alphaRao / 1e9, 9)}
      </td>
      <td data-label="Hotkey" title={person.hotkey}>
        {person.hotkey.slice(0, 7)}…{person.hotkey.slice(-5)}
      </td>
    </tr>
  );
}

export function Participants({ data }: { data: Snapshot }) {
  const { participants, weights, height, firstEmission } = data;
  const owner = participants.find((p) => p.node === 'v1')?.uid;
  const voters = participants.filter((p) => p.role === 'validator' && p.permit && p.uid !== null);
  const active = Object.values(weights)
    .flatMap((matrix) => voters.map((v) => matrix[v.uid!]))
    .filter((row) => row && Object.values(row).some((weight) => weight > 0));
  const fallback = owner != null && active.length === 4 && active.every((row) => row[owner] === 1);
  const credits = Object.entries(data.credits ?? {});
  return (
    <section className="network-section">
      <h2>Validators and miners</h2>
      <p>Both validators and all miners share one host.</p>
      <table className="network-table members">
        <thead>
          <tr>
            <th>Participant</th>
            <th>Worker</th>
            <th>Permit</th>
            <th>Commit block</th>
            <th>Incentive</th>
            <th>Alpha stake</th>
            <th>Hotkey</th>
          </tr>
        </thead>
        <tbody id="members">
          {participants.map((person) => (
            <Member key={person.node} person={person} data={data} />
          ))}
        </tbody>
      </table>
      <details className="explanation">
        <summary>
          Weights and rewards <ChevronDown size={16} />
        </summary>
        <p>
          {firstEmission && height >= firstEmission
            ? 'Emissions began at block ' + fmt(firstEmission) + '.'
            : 'Emissions are pending.'}{' '}
          Last finalized block observed on {time(data.blockTime * 1000)}.
        </p>
        <p>
          {active.length} of 4 validator weight rows active.
          {fallback && ' Both mechanisms assign all weight to the subnet owner.'}
        </p>
        {!credits.length && <p>No miner credit confirmed yet.</p>}
        {credits.map(([key, credit]) => {
          const miner = participants.find((p) => p.hotkey === key);
          return (
            <p key={key}>
              {miner ? nameFor(miner) : key.slice(0, 8)} gained{' '}
              {fmt((credit.afterRao - credit.beforeRao) / 1e9, 9)} test alpha by block{' '}
              {fmt(credit.block, 0)} with positive incentives and weight from both validators.
            </p>
          );
        })}
        <p>
          The copier submits another miner’s commitment. The clone repeats a strategy. The late
          miner withholds its reveal. These roles test duplicates and missed submissions.
        </p>
      </details>
    </section>
  );
}
