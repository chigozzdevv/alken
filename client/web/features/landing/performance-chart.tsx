'use client';

import { useState, type KeyboardEvent, type PointerEvent } from 'react';
import { money } from '@/lib/catalog';
import type { Summary } from './performance';

export const assets = {
  storage: 'Battery',
  producer: 'Renewables',
  consumer: 'Flexible load',
};
const date = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' });
const dayLabel = (day: string) => date.format(new Date(day));
const percent = new Intl.NumberFormat('en-GB', { style: 'percent', maximumFractionDigits: 1 });
export const share = (wins: number, total: number) => percent.format(wins / total);

export function PerformanceChart({ counts, rows }: Summary) {
  const [selected, setSelected] = useState('');
  const days = Array.from(Map.groupBy(rows, (r) => r.day));
  const item = rows.find((r) => r.id === selected) ?? days[days.length - 1][1][0];
  const index = rows.indexOf(item);
  const capacity = item.mw ? `${item.mw} MW ` : '';
  const name = `${item.market.toUpperCase()} · ${capacity}${assets[item.template].toLowerCase()}`;
  const period = `${dayLabel(item.day)} · ${item.product}`;
  const forecast = money(item.forecast, item.currency);
  const baseline = money(item.baseline, item.currency);

  function point(event: PointerEvent<HTMLDivElement>, group: Summary['rows']) {
    const { left, width } = event.currentTarget.getBoundingClientRect();
    const i = Math.floor(((event.clientX - left) / width) * group.length);
    setSelected(group[Math.max(0, Math.min(i, group.length - 1))].id);
  }

  function navigate(event: KeyboardEvent<HTMLDivElement>) {
    const next = new Map([
      ['ArrowLeft', index - 1],
      ['ArrowDown', index - 1],
      ['ArrowRight', index + 1],
      ['ArrowUp', index + 1],
      ['Home', 0],
      ['End', rows.length - 1],
    ]).get(event.key);
    if (next === undefined) return;
    event.preventDefault();
    if (rows[next]) setSelected(rows[next].id);
  }

  return (
    <div className="performance-chart">
      <div className="performance-key">
        <h3>Modeled profit</h3>
        <span data-outcome="above">
          Above <b>{counts.above}</b>
        </span>
        <span data-outcome="tied">
          Tied <b>{counts.tied}</b>
        </span>
        <span data-outcome="below">
          Below <b>{counts.below}</b>
        </span>
      </div>
      <div
        className="performance-plot"
        role="slider"
        tabIndex={0}
        aria-label="Forecast schedules against the historical baseline"
        aria-valuemin={1}
        aria-valuemax={rows.length}
        aria-valuenow={index + 1}
        aria-valuetext={`${period}, ${name}, forecast ${forecast}, baseline ${baseline}, ${item.outcome}`}
        onKeyDown={navigate}
      >
        {days.map(([day, group]) => (
          <div className="performance-day" key={day} aria-hidden>
            <time dateTime={day}>{dayLabel(day)}</time>
            <div
              className="performance-marks"
              onPointerMove={(event) => point(event, group)}
              onPointerDown={(event) => point(event, group)}
            >
              {group.map((r) => (
                <span key={r.id} data-outcome={r.outcome} data-selected={r === item} />
              ))}
            </div>
            <span>{share(group.filter((r) => r.outcome === 'above').length, group.length)}</span>
          </div>
        ))}
      </div>
      <dl className="performance-detail">
        <div>
          <dt>{period}</dt>
          <dd>{name}</dd>
        </div>
        <div>
          <dt>Forecast</dt>
          <dd>{forecast}</dd>
        </div>
        <div>
          <dt>Baseline</dt>
          <dd>{baseline}</dd>
        </div>
      </dl>
    </div>
  );
}
