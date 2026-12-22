'use client';
import type { IntervalPlan } from '@/lib/customer';
import { useId, useState } from 'react';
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
          stroke="var(--ink)"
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

type Column = {
  values: number[];
  label: string;
  format: (value: number) => string;
  battery?: boolean;
};

const axis = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 3 });

function scale(values: number[], battery: boolean) {
  const low = Math.min(...values);
  const high = Math.max(...values);
  const min = battery ? Math.min(0, low) : low;
  const max = battery ? Math.max(0, high) : high;
  if (min === max) return { ticks: [min], y: () => 100 };
  const target = (max - min) / 4;
  const magnitude = 10 ** Math.floor(Math.log10(target));
  const step = [1, 2, 2.5, 5, 10].find((k) => k * magnitude >= target)! * magnitude;
  const first = Math.floor(min / step);
  const last = Math.ceil(max / step);
  return {
    ticks: Array.from({ length: last - first + 1 }, (_, i) => (last - i) * step),
    y: (value: number) => 10 + (180 * (last - value / step)) / (last - first),
  };
}

export function IntervalChart({
  values,
  label,
  clock,
  format,
  battery = false,
}: Column & { clock: Clock }) {
  const [selected, select] = useState<number>();
  const gradient = useId();
  const count = values.length;
  if (!count || !values.every(Number.isFinite)) return <p>Interval data unavailable.</p>;

  const { ticks, y } = scale(values, battery);
  const x = (i: number) => (1000 * i) / count;
  const initial = battery
    ? Math.max(
        0,
        values.findIndex((v) => v !== 0),
      )
    : values.indexOf(Math.max(...values));
  const index = Math.min(selected ?? initial, count - 1);
  const reading = clock.range(index) + ' · ' + format(values[index]);
  const path = values.map((v, i) => (i ? 'V' : 'M0 ') + y(v) + 'H' + x(i + 1)).join('');
  const bars = (direction: number) =>
    values
      .map((value, i) =>
        Math.sign(value) === direction
          ? 'M' + x(i + 0.06) + ' ' + y(0) + 'V' + y(value) + 'H' + x(i + 0.94) + 'V' + y(0) + 'Z'
          : '',
      )
      .join('');
  const pick = (event: React.PointerEvent<HTMLInputElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const next = Math.floor(((event.clientX - box.left) / box.width) * count);
    select(Math.max(0, Math.min(count - 1, next)));
  };
  return (
    <div className="interval-chart">
      <div className="interval-heading">
        <label htmlFor={gradient + '-interval'}>{label}</label>
        <output aria-live="off">{reading}</output>
      </div>
      <div className="interval-plot">
        <div className="interval-scale" aria-hidden>
          {ticks.map((tick) => (
            <span key={tick} style={{ top: y(tick) / 2 + '%' }}>
              {axis.format(tick)}
            </span>
          ))}
        </div>
        <div>
          <div className="interval-surface" data-discharge={battery && values[index] > 0}>
            <svg viewBox="0 0 1000 200" preserveAspectRatio="none" aria-hidden>
              {ticks.map((tick) => (
                <path
                  key={tick}
                  d={'M0 ' + y(tick) + 'H1000'}
                  stroke={tick === 0 ? '#929ca9' : 'var(--line)'}
                  strokeDasharray={tick === 0 ? undefined : '3 4'}
                  vectorEffect="non-scaling-stroke"
                />
              ))}
              {battery ? (
                <>
                  <path d={bars(-1)} fill="var(--accent)" />
                  <path d={bars(1)} fill="var(--discharge)" />
                </>
              ) : (
                <>
                  <defs>
                    <linearGradient id={gradient} x1="0%" y1="0%" x2="0%" y2="100%">
                      <stop stopColor="currentColor" stopOpacity=".2" />
                      <stop offset="1" stopColor="currentColor" stopOpacity=".015" />
                    </linearGradient>
                  </defs>
                  <path d={path + 'V200H0Z'} fill={'url(#' + gradient + ')'} />
                  <path
                    d={path}
                    stroke="currentColor"
                    fill="none"
                    strokeWidth="2"
                    strokeLinejoin="round"
                    vectorEffect="non-scaling-stroke"
                  />
                </>
              )}
            </svg>
            <span
              className="interval-cursor"
              style={
                {
                  left: x(index + 0.5) / 10 + '%',
                  '--reading': y(values[index]) / 2 + '%',
                } as React.CSSProperties
              }
              aria-hidden
            />
            <input
              id={gradient + '-interval'}
              type="range"
              min={0}
              max={count - 1}
              value={index}
              aria-label={label + ' interval'}
              aria-valuetext={reading}
              onChange={(event) => select(+event.currentTarget.value)}
              onPointerDown={(event) => {
                event.preventDefault();
                event.currentTarget.focus({ preventScroll: true });
                event.currentTarget.setPointerCapture(event.pointerId);
                pick(event);
              }}
              onPointerMove={pick}
            />
          </div>
          <div className="interval-axis" aria-hidden>
            {[0, 1, 2, 3, 4].map((tick) => (
              <span key={tick}>{clock.tick(Math.round((tick * count) / 4))}</span>
            ))}
          </div>
        </div>
      </div>
      {battery && (
        <div className="power-key">
          <span>Charge (−)</span>
          <span>Discharge (+)</span>
        </div>
      )}
    </div>
  );
}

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
      battery: true,
    });
    if (conditional && Array.isArray(applied?.battery_mw)) {
      columns.push({
        label: 'Modeled battery power (MW)',
        values: applied.battery_mw.map(Number),
        format: battery,
        battery: true,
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
          Generation, stored energy and grid limits determine actual battery power.
          {modeled &&
            (changes
              ? ' Modeled power differs in ' +
                changes +
                (changes === 1 ? ' interval' : ' intervals') +
                '.'
              : '')}
        </p>
      )}
      {clock && showZone && <small>Market time · {clock.zone}</small>}
      {clock &&
        columns.map((column) => <IntervalChart key={column.label} {...column} clock={clock} />)}
      <IntervalDetails columns={columns} minutes={minutes} clock={clock} />
    </div>
  );
}
