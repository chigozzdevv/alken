'use client';
import type { IntervalPlan } from '@/lib/customer';
import { useState } from 'react';
import { intervalClock, type Clock } from './intervals';
import '@/styles/analytics.css';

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

type TimedProps = {
  values: number[];
  label: string;
  clock: Clock;
  format: (value: number) => string;
};

const axis = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 3 });

export function IntervalChart({ values, label, clock, format }: TimedProps) {
  const [selected, select] = useState(0);
  const count = values.length;
  if (!count || !values.every(Number.isFinite)) return <p>Interval data unavailable.</p>;
  const index = Math.min(selected, count - 1);
  const low = Math.min(...values);
  const high = Math.max(...values);
  const x = (i: number) => (1000 * i) / count;
  const y = (v: number) => (high === low ? 100 : 188 - (176 * (v - low)) / (high - low));
  const path = values.map((v, i) => (i ? 'V' : 'M0 ') + y(v) + 'H' + x(i + 1)).join('');
  const baseline = y(Math.max(low, Math.min(high, 0)));
  const reading = clock.range(index) + ' · ' + format(values[index]);
  const pick = (pointer: React.PointerEvent<SVGSVGElement>) => {
    const box = pointer.currentTarget.getBoundingClientRect();
    const next = Math.floor(((pointer.clientX - box.left) / box.width) * count);
    select(Math.max(0, Math.min(count - 1, next)));
  };
  return (
    <div className="interval-chart">
      <div className="split">
        <b>{label}</b>
        <output>{reading}</output>
      </div>
      <div className="interval-plot">
        <div className="interval-scale" aria-hidden>
          {high === low ? (
            <span>{axis.format(low)}</span>
          ) : (
            [high, (low + high) / 2, low].map((v) => <span key={v}>{axis.format(v)}</span>)
          )}
        </div>
        <div>
          <svg
            viewBox="0 0 1000 200"
            preserveAspectRatio="none"
            aria-hidden
            onPointerDown={pick}
            onPointerMove={pick}
          >
            {[12, 100, 188].map((v) => (
              <path key={v} d={'M0 ' + v + 'H1000'} stroke="var(--line)" />
            ))}
            <path d={path + 'V' + baseline + 'H0Z'} fill="currentColor" fillOpacity=".065" />
            {low < 0 && high > 0 && (
              <path d={'M0 ' + y(0) + 'H1000'} stroke="#737e90" strokeDasharray="5 5" />
            )}
            <path
              d={path}
              stroke="currentColor"
              fill="none"
              strokeWidth="2"
              vectorEffect="non-scaling-stroke"
            />
            <path
              d={'M' + x(index + 0.5) + ' 0V200'}
              stroke="currentColor"
              vectorEffect="non-scaling-stroke"
            />
          </svg>
          <div className="interval-axis" aria-hidden>
            {[0, 1, 2, 3, 4].map((tick) => (
              <span key={tick}>{clock.tick(Math.round((tick * count) / 4))}</span>
            ))}
          </div>
          <input
            type="range"
            min={0}
            max={count - 1}
            value={index}
            aria-label={label + ' interval'}
            aria-valuetext={reading}
            onChange={(e) => select(+e.target.value)}
          />
        </div>
      </div>
    </div>
  );
}

type Column = { label: string; values: number[]; format: (value: number) => string };

export function IntervalDetails({
  columns,
  minutes,
  clock,
}: {
  columns: Column[];
  minutes: number;
  clock?: Clock;
}) {
  const count = columns[0].values.length;
  return (
    <details className="interval-details">
      <summary>
        {count} intervals · {minutes} minutes each
      </summary>
      <div className="scroll" tabIndex={0} role="region" aria-label="Interval details">
        <table>
          <thead>
            <tr>
              <th scope="col">{clock ? 'Start · ' + clock.zone : 'Interval'}</th>
              {columns.map(({ label }) => (
                <th key={label} scope="col">
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {columns[0].values.map((_, i) => (
              <tr key={i}>
                <th scope="row">{clock ? clock.local(i) : i + 1}</th>
                {columns.map(({ label, values, format }) => (
                  <td key={label}>{format(values[i])}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

type PlanProps = {
  showZone?: boolean;
  applied?: IntervalPlan;
  plan: IntervalPlan;
  minutes: number;
  start?: string;
  timeZone?: string;
};

const battery = (mw: number) =>
  mw === 0 ? 'Idle' : (mw < 0 ? 'Charge ' : 'Discharge ') + axis.format(Math.abs(mw)) + ' MW';

export function Plan({ plan, minutes, start, timeZone, applied, showZone = true }: PlanProps) {
  const clock = start && timeZone ? intervalClock(start, minutes, timeZone) : undefined;
  const columns: Column[] = [];
  const power = plan.net_mw ?? plan.battery_mw;
  if (Array.isArray(power)) {
    const conditional = Array.isArray(plan.output_share);
    columns.push({
      label: conditional ? 'Requested battery power (MW)' : 'Battery power (MW)',
      values: power.map(Number),
      format: battery,
    });
    if (conditional && Array.isArray(applied?.battery_mw)) {
      columns.push({
        label: 'Modeled battery power (MW)',
        values: applied.battery_mw.map(Number),
        format: battery,
      });
    }
  }
  if (Array.isArray(plan.load_mw)) {
    columns.push({
      label: 'Load (MW)',
      values: plan.load_mw.map(Number),
      format: (v) => axis.format(v) + ' MW',
    });
  }
  if (Array.isArray(plan.output_share)) {
    columns.push({
      label: 'Generation share (%)',
      values: plan.output_share.map((v) => Number(v) * 100),
      format: (v) => axis.format(v) + '%',
    });
  }
  const requested = plan.battery_mw;
  const modeled = applied?.battery_mw;
  const changes =
    Array.isArray(requested) && Array.isArray(modeled)
      ? requested.filter((value, i) => Number(value) !== Number(modeled[i])).length
      : 0;
  const count = columns[0]?.values.length;
  if (
    !count ||
    columns.some(({ values }) => values.length !== count || !values.every(Number.isFinite))
  ) {
    return <p role="alert">Complete schedule data unavailable.</p>;
  }
  return (
    <div className="stack">
      {Array.isArray(plan.output_share) && (
        <p>
          Battery requests depend on available generation, stored energy and grid limits.
          {modeled &&
            (changes
              ? ' The model adjusted ' +
                changes +
                (changes === 1 ? ' interval' : ' intervals') +
                ' to stay within these limits. Results use the modeled power.'
              : ' The model used the requested power in every interval.')}
        </p>
      )}
      {clock && showZone && <small>Market time · {clock.zone}</small>}
      {clock &&
        columns.map((column) => <IntervalChart key={column.label} {...column} clock={clock} />)}
      <IntervalDetails columns={columns} minutes={minutes} clock={clock} />
    </div>
  );
}
