'use client';

import { useRef, useState, type KeyboardEvent } from 'react';
import { ArrowRight, BatteryCharging, Factory, Sun } from 'lucide-react';
import { ScheduleChart } from './schedule-chart';
import '@/styles/solutions.css';

const solutions = [
  {
    kind: 'storage',
    name: 'Battery Storage',
    icon: BatteryCharging,
    title: 'When should your battery charge?',
    description:
      'Alken uses price forecasts to plan each hour. This 5\u00a0MW battery charges at midday and discharges again from 5\u00a0pm.',
  },
  {
    kind: 'producer',
    name: 'Power Generation',
    icon: Sun,
    title: 'Sell power now or store it for later?',
    description:
      'Plan exports within your grid limit. This 30\u00a0MW solar plant stores power at noon to sell at 5\u00a0pm.',
  },
  {
    kind: 'consumer',
    name: 'Flexible Consumption',
    icon: Factory,
    title: 'When should you run flexible loads?',
    description:
      'Schedule work around forecast prices and daily energy needs. This 68\u00a0MW load pauses from 6\u00a0am to 10\u00a0am.',
  },
] as const;

export function Solutions({ standalone = false }: { standalone?: boolean }) {
  const [selected, setSelected] = useState(0);
  const tabs = useRef<HTMLButtonElement[]>([]);
  const Heading = standalone ? 'h1' : 'h2';
  const current = solutions[selected];

  function move(event: KeyboardEvent<HTMLButtonElement>) {
    const count = solutions.length;
    const index = new Map([
      ['ArrowRight', (selected + 1) % count],
      ['ArrowLeft', (selected + count - 1) % count],
      ['Home', 0],
      ['End', count - 1],
    ]).get(event.key);
    if (index === undefined) return;
    event.preventDefault();
    setSelected(index);
    tabs.current[index].focus();
  }

  return (
    <section id="solutions" className="solutions" aria-labelledby="solutions-heading">
      <div className="wrap">
        <div className={standalone ? 'hero-text' : undefined}>
          <Heading id="solutions-heading">Built for your energy needs</Heading>
          <div className="solution-tabs" role="tablist" aria-label="Energy solutions">
            {solutions.map(({ kind, name, icon: Icon }, index) => (
              <button
                type="button"
                key={kind}
                ref={(el) => {
                  if (el) tabs.current[index] = el;
                }}
                id={`tab-${kind}`}
                role="tab"
                aria-controls="solution-panel"
                aria-selected={index === selected}
                tabIndex={index === selected ? 0 : -1}
                onClick={() => setSelected(index)}
                onKeyDown={move}
              >
                <Icon aria-hidden size={22} strokeWidth={1.6} />
                <span>{name.replace(' ', '\n')}</span>
              </button>
            ))}
          </div>
          <div
            className="solution-panel"
            role="tabpanel"
            id="solution-panel"
            aria-labelledby={`tab-${current.kind}`}
            key={current.kind}
          >
            <div className="solution-copy">
              <div>
                <p className="solution-question">{current.title}</p>
                <p className="solution-detail">{current.description}</p>
              </div>
              <a className="btn" href="/signup">
                Get started <ArrowRight size={17} />
              </a>
            </div>
            <ScheduleChart kind={current.kind} />
          </div>
        </div>
      </div>
    </section>
  );
}
