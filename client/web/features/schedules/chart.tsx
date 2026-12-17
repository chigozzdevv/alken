'use client';
import type { IntervalPlan } from '@/lib/customer';
import { useState } from 'react';

type ChartProps = {
  values: number[];
  label: string;
  unit: string;
  describe?: (index: number, value: number) => string;
};

export function Chart({ values, label, unit, describe }: ChartProps) {
  const [selected, setSelected] = useState(0);
  const low = Math.min(...values),
    high = Math.max(...values);
  const x = (index: number) => (1000 * index) / Math.max(1, values.length - 1);
  const y = (v: number) => (high === low ? 100 : 190 - (180 * (v - low)) / (high - low));
  const i = Math.min(values.length - 1, selected);
  const reading = describe?.(i, values[i]) ?? `Interval ${i + 1} · ${values[i]} ${unit}`;
  return (
    <div className="chart">
      <div className="split">
        <b>{label}</b>
        <output>{reading}</output>
      </div>
      <svg
        viewBox="0 0 1000 200"
        preserveAspectRatio="none"
        role="img"
        aria-label={label + ' from ' + low + ' to ' + high + ' ' + unit}
        onPointerMove={(e) => {
          const box = e.currentTarget.getBoundingClientRect();
          setSelected(
            Math.max(0, Math.round(((e.clientX - box.left) * (values.length - 1)) / box.width)),
          );
        }}
      >
        {low < 0 && high > 0 && (
          <line x1="0" x2="1000" y1={y(0)} y2={y(0)} stroke="#999" strokeDasharray="5 5" />
        )}
        <polyline
          fill="none"
          stroke="#212121"
          strokeWidth="2.5"
          vectorEffect="non-scaling-stroke"
          points={values.map((v, i) => x(i) + ',' + y(v)).join(' ')}
        />
        <line x1={x(i)} x2={x(i)} y1="0" y2="200" stroke="#636363" />
      </svg>
      <input
        type="range"
        min={0}
        max={values.length - 1}
        value={i}
        aria-valuetext={reading}
        aria-label={label + ' interval'}
        onChange={(e) => setSelected(+e.target.value)}
      />
    </div>
  );
}

const labels: Record<string, string> = {
  net_mw: 'Battery discharge (+) / charge (−)',
  battery_mw: 'Battery discharge (+) / charge (−)',
  load_mw: 'Load',
  output_share: 'Generation share',
  generation_share: 'Generation share',
};
export function Plan({ plan, minutes }: { plan: IntervalPlan; minutes: number }) {
  const rows = Object.entries(plan).filter(
    (entry): entry is [string, string[]] => Array.isArray(entry[1]) && entry[1].length > 0,
  );
  return (
    <>
      {rows.map(([name, values]) => (
        <Chart
          key={name}
          label={labels[name] || name.replaceAll('_', ' ')}
          unit={name.endsWith('_mw') ? 'MW' : 'share'}
          values={values.map(Number)}
        />
      ))}
      {rows.length > 0 && (
        <details>
          <summary>
            {rows[0][1].length} intervals · {minutes} minutes each
          </summary>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Interval</th>
                  {rows.map(([field]) => (
                    <th key={field}>{field}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows[0][1].map((_, i) => (
                  <tr key={i}>
                    <td>{i + 1}</td>
                    {rows.map(([name, v]) => (
                      <td key={name}>{v[i]}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </>
  );
}
