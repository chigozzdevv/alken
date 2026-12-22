import { useState, type KeyboardEvent, type PointerEvent } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { network, type Kind } from '@/lib/catalog';
import schedules from './schedules.json';

const charts = {
  storage: {
    market: 'CAISO · NP15',
    zone: 'PST',
    asset: '5 MW battery',
    hour: 13,
    power: [-6, 6],
    price: [40, 68],
  },
  producer: {
    market: 'CAISO · NP15',
    zone: 'PST',
    asset: '30 MW solar plant',
    hour: 17,
    power: [0, 32],
    price: [25, 65],
  },
  consumer: {
    market: 'MISO · Illinois',
    zone: 'EST',
    asset: '68 MW flexible load',
    hour: 7,
    power: [0, 80],
    price: [20, 100],
  },
} as const;

type Range = readonly [number, number];
const ticks = [0, 25, 50, 75, 100];
const level = (value: number, [low, high]: Range) => (100 * (high - value)) / (high - low);
const tick = (y: number, [low, high]: Range) => high - ((high - low) * y) / 100;
const time = (hour: number) => String(hour).padStart(2, '0') + ':00';

function operation(kind: Kind, value: number) {
  if (kind === 'producer') return 'Grid export';
  if (kind === 'consumer') return 'Power use';
  return value > 0 ? 'Discharging' : value < 0 ? 'Charging' : 'Idle';
}

export function ScheduleChart({ kind }: { kind: Kind }) {
  const chart = charts[kind];
  const sample = schedules[kind];
  const { priceUsd, powerMw } = sample;
  const [hour, setHour] = useState<number>(chart.hour);
  const day = 'scenario' in sample ? sample.scenario.split('/')[0] : sample.day;
  const date = new Date(day).toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  });
  const action = operation(kind, powerMw[hour]);
  const power = Math.abs(Number(powerMw[hour].toFixed(3)));
  const price = priceUsd[hour].toFixed(2);
  const zero = level(0, chart.power);
  const x = ((hour + 0.5) * 100) / 24;
  const y = level(priceUsd[hour], chart.price);

  function point(event: PointerEvent<HTMLDivElement>) {
    const bounds = event.currentTarget.getBoundingClientRect();
    const index = Math.floor((24 * (event.clientX - bounds.left)) / bounds.width);
    setHour(Math.max(0, Math.min(index, 23)));
  }

  function step(event: KeyboardEvent<HTMLDivElement>) {
    switch (event.key) {
      case 'ArrowRight':
      case 'ArrowUp':
        setHour(Math.min(23, hour + 1));
        break;
      case 'ArrowLeft':
      case 'ArrowDown':
        setHour(Math.max(0, hour - 1));
        break;
      case 'Home':
        setHour(0);
        break;
      case 'End':
        setHour(23);
        break;
      default:
        return;
    }
    event.preventDefault();
  }

  return (
    <figure
      className="schedule-chart app-frame"
      aria-label={`${chart.asset}, ${chart.market}, ${date}`}
    >
      <dl className="schedule-reading">
        <div>
          <dt>Hour · {chart.zone}</dt>
          <dd>{time(hour)}</dd>
        </div>
        <div>
          <dt className="schedule-power-key">{action}</dt>
          <dd>
            {power} <small>MW</small>
          </dd>
        </div>
        <div>
          <dt className="price-key">Day-ahead price</dt>
          <dd>
            ${price} <small>/ MWh</small>
          </dd>
        </div>
      </dl>
      <div className="schedule-scale">
        {ticks.map((t) => (
          <div key={t} className="schedule-tick" style={{ top: t + '%' }} aria-hidden>
            <span>{tick(t, chart.power)}</span>
            <span>${tick(t, chart.price)}</span>
          </div>
        ))}
        <svg viewBox="0 0 24 100" preserveAspectRatio="none" aria-hidden>
          {powerMw.map((mw, index) => {
            const top = level(mw, chart.power);
            return (
              <rect
                key={index}
                x={index + 0.12}
                y={Math.min(top, zero)}
                width={0.76}
                height={Math.abs(top - zero)}
                fill={index === hour ? 'var(--ink)' : '#93969b'}
              />
            );
          })}
          <line
            x1="0"
            x2="24"
            y1={zero}
            y2={zero}
            stroke="#a3a3a3"
            vectorEffect="non-scaling-stroke"
          />
          <polyline
            points={priceUsd.map((p, i) => `${i + 0.5},${level(p, chart.price)}`).join(' ')}
            stroke="var(--price)"
            fill="none"
            strokeWidth={2.5}
            strokeLinejoin="round"
            strokeLinecap="round"
            vectorEffect="non-scaling-stroke"
          />
        </svg>
        <div
          className="schedule-plot"
          role="slider"
          tabIndex={0}
          aria-label={`Schedule hour for ${chart.asset}`}
          aria-valuemin={0}
          aria-valuemax={23}
          aria-valuenow={hour}
          aria-valuetext={`${time(hour)} ${chart.zone}, ${action} ${power} MW, $${price} per MWh`}
          onKeyDown={step}
          onPointerMove={point}
          onPointerDown={point}
        >
          <div className="schedule-cursor" style={{ left: x + '%' }} aria-hidden>
            <span style={{ top: y + '%' }} />
          </div>
          <div className="schedule-hours" aria-hidden>
            {ticks.map((t) => (
              <span key={t} style={{ left: t + '%' }}>
                {time((24 * t) / 100)}
              </span>
            ))}
          </div>
        </div>
      </div>
      <figcaption>
        <span>
          {chart.market} · <time dateTime={day}>{date}</time>
        </span>
        {'scenario' in sample ? (
          <a
            href={`${network}?scenario=${sample.scenario}`}
            title={`${chart.asset} · Forecast miner ${sample.uid}`}
          >
            Testnet evaluation <ArrowUpRight aria-hidden size={15} />
          </a>
        ) : (
          <span>Historical solar model</span>
        )}
      </figcaption>
    </figure>
  );
}
