'use client';
import { useState } from 'react';
import { money, templates, type Kind } from '@/lib/catalog';

export type Evaluation = {
  id: string;
  currency: string;
  template: Kind;
  result?: { certificate: string; baseline: string; hindsight: string; profits: Record<string, string> };
};

export function Evidence({ rows }: { rows: Evaluation[] }) {
  const [choice, setChoice] = useState('');
  const ready = rows.filter((row) => row.result?.certificate && row.result.profits);
  const item = ready.find((row) => row.id === choice) ?? ready[0];
  const result = item?.result;
  if (!result) return <p>Check the public testnet for certified schedules and upcoming deadlines.</p>;
  const points = [
    ...Object.entries(result.profits).map(([uid, v]) => ['Miner ' + uid, v]),
    ['Baseline', result.baseline],
    ['Hindsight', result.hindsight],
  ];
  const format = (row: Evaluation) => {
    const [day, product, market, number] = row.id.split('/');
    return [market.toUpperCase(), templates[row.template], day, product, '#' + number].join(' · ');
  };
  return (
    <div className="evidence app-frame">
      <label>
        Testnet evaluation
        <select value={item.id} onChange={(e) => setChoice(e.target.value)}>
          {ready.map((row) => (
            <option value={row.id} key={row.id}>
              {format(row)}
            </option>
          ))}
        </select>
      </label>
      <table>
        <thead>
          <tr>
            <th>Schedule</th>
            <th>Modeled profit</th>
          </tr>
        </thead>
        <tbody>
          {points.map(([label, value]) => (
            <tr key={label}>
              <td>{label}</td>
              <td>{money(value, item.currency)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
