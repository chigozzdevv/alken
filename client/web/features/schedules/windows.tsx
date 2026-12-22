import { useEffect, useState } from 'react';
import { Download } from 'lucide-react';
import type { IntervalPlan } from '@/lib/customer';
import { intervalClock } from './intervals';

type Window = { start: number; count: number; label: string };
const number = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 3 });

export function operatingWindows(plan: IntervalPlan) {
  const power = plan.load_mw ?? plan.net_mw ?? plan.battery_mw;
  const groups: Window[] = [];
  if (!Array.isArray(power)) return groups;
  power.forEach((value, i) => {
    const mw = Number(value);
    const amount = number.format(Math.abs(mw)) + ' MW';
    let label = plan.load_mw
      ? 'Load ' + amount
      : mw === 0
        ? 'Idle'
        : (mw < 0 ? 'Charge ' : 'Discharge ') + amount;
    if (Array.isArray(plan.output_share))
      label =
        'Request: ' +
        label +
        ' · Use ' +
        number.format(Number(plan.output_share[i]) * 100) +
        '% of generation';
    const last = groups.at(-1);
    if (last && last.label === label) last.count++;
    else groups.push({ start: i, count: 1, label });
  });
  return groups;
}

export function exportPlan(
  plan: IntervalPlan,
  start: string,
  minutes: number,
  applied?: IntervalPlan,
) {
  const series = [
    ['load_mw', plan.load_mw],
    ['net_mw', plan.net_mw],
    ['requested_battery_mw', plan.battery_mw],
    ['output_share', plan.output_share],
    ['modeled_battery_mw', applied?.battery_mw],
    ['modeled_generation_mw', applied?.generation_mw],
    ['modeled_export_mw', applied?.export_mw],
  ].filter((entry): entry is [string, string[]] => Array.isArray(entry[1]));
  if (!series.length) return '';
  const instant = (i: number) => new Date(Date.parse(start) + i * minutes * 60000).toISOString();
  const rows = series[0][1].map((_, i) => [
    instant(i),
    instant(i + 1),
    ...series.map(([, values]) => Number(values[i])),
  ]);
  return [['start_utc', 'end_utc', ...series.map(([name]) => name)], ...rows]
    .map((row) => row.join(','))
    .join('\r\n');
}

type Props = {
  plan: IntervalPlan;
  start: string;
  minutes: number;
  zone: string;
  applied?: IntervalPlan;
  file: string;
};

export function Windows({ plan, start, minutes, zone, applied, file }: Props) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => clearInterval(timer);
  }, []);
  const groups = operatingWindows(plan);
  if (!groups.length) return null;
  const position = (now - Date.parse(start)) / (minutes * 60000);
  const future = groups.filter((g) => g.start + g.count > position);
  const remaining = future.length ? future : groups;
  const next = remaining.find((window) => window.label !== 'Idle') ?? remaining[0];
  const current = next.start <= position && position < next.start + next.count;
  const heading = !future.length
    ? next.label === 'Idle'
      ? 'Operating day'
      : 'First action'
    : current
      ? 'Scheduled now'
      : 'Up next';
  const clock = intervalClock(start, minutes, zone);
  function download() {
    const url = URL.createObjectURL(
      new Blob([exportPlan(plan, start, minutes, applied)], { type: 'text/csv' }),
    );
    const a = document.createElement('a');
    a.href = url;
    a.download = file + '.csv';
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return (
    <div className="schedule-windows">
      <div>
        <span>
          {heading} · {clock.range(next.start, next.count)}
          {plan.output_share && ' · Conditional request'}
        </span>
        <h2>{next.label.replace('Request: ', '')}</h2>
      </div>
      <button type="button" className="btn secondary" onClick={download}>
        <Download size={16} aria-hidden />
        Download CSV
      </button>
    </div>
  );
}
