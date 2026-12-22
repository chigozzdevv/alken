'use client';

import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { AssetDetails } from '@/features/assets/asset-details';
import { Chart } from '@/features/schedules/chart';
import { ProfitComparison } from '@/features/schedules/profit-comparison';
import { money, regions } from '@/lib/catalog';
import schedules from './schedules.json';
import '@/styles/how-it-works.css';

const { asset, outcome, scenario, powerMw } = schedules.storage;
const [day, , market] = scenario.split('/');
const region = regions.find((item) => item.id === market);
const operatingDay = new Date(day).toLocaleDateString('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
});

function Battery() {
  const capacity = asset.energy_mwh;
  const start = asset.start_energy_mwh;
  return (
    <>
      <h3>Battery storage</h3>
      <div className="initial-energy">
        Starting charge
        <strong>
          {start} of {capacity} MWh
        </strong>
      </div>
      <div className="battery-level" aria-hidden>
        <div style={{ width: `${(100 * start) / capacity}%` }} />
      </div>
      <AssetDetails
        values={{
          'Battery power': `${asset.power_mw} MW`,
          'Round-trip efficiency': `${asset.round_trip_efficiency * 100}%`,
          'Wear cost': `${money(asset.wear_cost_per_mwh, outcome.currency)}/MWh`,
        }}
      />
    </>
  );
}

function dispatch(hour: number, mw: number) {
  const action = mw < 0 ? 'Charge' : 'Discharge';
  const value = mw === 0 ? 'Idle' : `${action} ${Math.abs(mw)} MW`;
  return `${String(hour).padStart(2, '0')}:00 PST · ${value}`;
}

function Schedule() {
  return (
    <>
      <h3>Day-ahead schedule</h3>
      <Chart label="Battery power" unit="MW" values={powerMw} describe={dispatch} />
    </>
  );
}

function Results() {
  return (
    <>
      <h3>Modeled profit</h3>
      <ProfitComparison values={outcome} planLabel="Forecast miner’s schedule" />
    </>
  );
}

const steps = [
  {
    title: 'Connect your assets',
    text: 'Register a battery, renewable plant or flexible load. Choose its market and set the limits the schedule must respect.',
    View: Battery,
  },
  {
    title: 'Get your schedule',
    text: 'Choose an operating day. Planners on Alken use price forecasts to recommend when to use, store or sell electricity.',
    View: Schedule,
  },
  {
    title: 'Measure performance',
    text: 'Once prices are published, compare your schedule with a historical baseline and the best possible result in hindsight.',
    View: Results,
  },
];

export function HowItWorks() {
  const [index, setIndex] = useState(0);
  const [canRotate, setCanRotate] = useState(false);
  const [hovered, setHovered] = useState(false);
  const [engaged, setEngaged] = useState(false);
  const content = useRef<HTMLDivElement>(null);
  const tabs = useRef<HTMLButtonElement[]>([]);
  const { View } = steps[index];
  const playing = canRotate && !hovered && !engaged;

  useEffect(() => {
    const element = content.current!;
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const threshold = 0.4;
    let inView = false;
    const update = () => setCanRotate(inView && !document.hidden && !reduced.matches);
    const observer = new IntersectionObserver(
      ([entry]) => {
        inView = entry.intersectionRatio >= threshold;
        if (!inView && !element.matches(':focus-within')) setEngaged(false);
        update();
      },
      { threshold },
    );
    observer.observe(element);
    document.addEventListener('visibilitychange', update);
    reduced.addEventListener('change', update);
    return () => {
      observer.disconnect();
      document.removeEventListener('visibilitychange', update);
      reduced.removeEventListener('change', update);
    };
  }, []);

  useEffect(() => {
    if (!playing) return;
    const timer = window.setInterval(() => setIndex((i) => (i + 1) % steps.length), 5000);
    return () => window.clearInterval(timer);
  }, [playing]);

  function navigate(event: KeyboardEvent<HTMLButtonElement>) {
    const count = steps.length;
    const next = new Map([
      ['ArrowUp', (index + count - 1) % count],
      ['ArrowDown', (index + 1) % count],
      ['Home', 0],
      ['End', count - 1],
    ]).get(event.key);
    if (next === undefined) return;
    event.preventDefault();
    setIndex(next);
    tabs.current[next].focus();
  }

  return (
    <section className="workflow" id="how-it-works" aria-labelledby="workflow-title">
      <div
        ref={content}
        className="wrap"
        onPointerMove={(event) => {
          if (event.pointerType !== 'touch' && !hovered) setHovered(true);
        }}
        onPointerLeave={() => setHovered(false)}
        onFocus={() => setEngaged(true)}
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget)) setEngaged(false);
        }}
      >
        <div className="workflow-guide">
          <h2 id="workflow-title">How Alken works</h2>
          <div role="tablist" aria-label="How Alken works" aria-orientation="vertical">
            {steps.map(({ title, text }, i) => (
              <button
                key={title}
                ref={(el) => {
                  if (el) tabs.current[i] = el;
                }}
                type="button"
                role="tab"
                id={`workflow-step-${i}`}
                aria-controls="workflow-example"
                aria-selected={i === index}
                aria-label={title}
                aria-describedby={i === index ? `workflow-instruction-${i}` : undefined}
                tabIndex={i === index ? 0 : -1}
                onClick={() => {
                  setEngaged(true);
                  setIndex(i);
                }}
                onKeyDown={navigate}
              >
                <span aria-hidden>0{i + 1}</span>
                <span>{title}</span>
                <span className="workflow-instruction" aria-hidden={i !== index}>
                  <span id={`workflow-instruction-${i}`}>{text}</span>
                </span>
              </button>
            ))}
          </div>
        </div>
        <div
          className="workflow-example app-frame"
          role="tabpanel"
          aria-live={playing ? 'off' : 'polite'}
          id="workflow-example"
          aria-labelledby={`workflow-step-${index}`}
        >
          <div className="workflow-source">
            {region?.code} · {region?.priceArea}
          </div>
          <div
            className="workflow-view"
            key={index}
            onPointerDown={View === Schedule ? () => setEngaged(true) : undefined}
          >
            <time dateTime={day}>{operatingDay}</time>
            <View />
          </div>
        </div>
      </div>
    </section>
  );
}
