'use client';

import { useEffect, useRef, useState, type CSSProperties } from 'react';
import { ArrowDown, ArrowUp, ArrowUpRight } from 'lucide-react';
import { network, regions } from '@/lib/catalog';
import { MarketGlobe } from './market-globe';
import '@/styles/coverage.css';

// Leave half a step after the final stop before the panel scrolls away.
const steps = regions.length - 0.5;

function measure(section: HTMLElement) {
  const panel = section.firstElementChild!;
  const top = section.getBoundingClientRect().top - parseFloat(getComputedStyle(panel).top);
  const distance = (section.clientHeight - panel.clientHeight) / steps;
  return { top, distance };
}

export function Coverage({ counts }: { counts?: Record<string, number> }) {
  const section = useRef<HTMLElement>(null);
  const [index, setIndex] = useState(0);
  const region = regions[index];
  const count = counts?.[region.id];

  useEffect(() => {
    const element = section.current!;
    function update() {
      const { top, distance } = measure(element);
      const current = Math.round(-top / distance);
      setIndex(Math.min(regions.length - 1, Math.max(0, current)));
    }
    const observer = new ResizeObserver(update);
    observer.observe(element);
    window.addEventListener('scroll', update, { passive: true });
    update();
    return () => {
      observer.disconnect();
      window.removeEventListener('scroll', update);
    };
  }, []);

  function jump(i: number) {
    const { top, distance } = measure(section.current!);
    window.scrollBy({ top: top + i * distance, behavior: 'instant' });
  }

  return (
    <section
      id="markets"
      className="coverage"
      aria-labelledby="markets-heading"
      ref={section}
      style={{ '--steps': steps, '--visited': index + 1 } as CSSProperties}
    >
      <div className="coverage-panel">
        <MarketGlobe index={index} />
        <div className="market-guide">
          <a className="skip" href="#competition">
            Skip market tour
          </a>
          <div className="market-title">
            <h2 id="markets-heading">Market coverage</h2>
            <div className="market-controls">
              <label className="market-position" title="Choose a market">
                <span aria-hidden="true">
                  {index + 1} / {regions.length}
                </span>
                <select
                  aria-label="Choose a market"
                  value={index}
                  onChange={(event) => jump(Number(event.target.value))}
                >
                  {regions.map((r, i) => (
                    <option key={r.id} value={i}>
                      {r.code} · {r.name}
                    </option>
                  ))}
                </select>
              </label>
              <button
                disabled={index === 0}
                onClick={() => jump(index - 1)}
                aria-label="Previous market"
              >
                <ArrowUp size={18} />
              </button>
              <button
                disabled={index === regions.length - 1}
                onClick={() => jump(index + 1)}
                aria-label="Next market"
              >
                <ArrowDown size={18} />
              </button>
            </div>
          </div>
          <div className="market-stack">
            {regions.slice(0, index + 1).map((r, i) => (
              <button
                key={r.id}
                onClick={() => jump(i)}
                aria-current={i === index ? 'step' : undefined}
              >
                <img src={'/coverage/' + r.flag + '.svg'} alt={r.country} />
                <span>{r.name}</span>
                <span>{r.code}</span>
              </button>
            ))}
          </div>
          <div className="market-detail" aria-live="polite" aria-atomic="true">
            <div>
              {region.country} ·{' '}
              <span title={region.location}>{region.priceArea ?? region.location}</span>
            </div>
            <div>
              <span>{region.hourly ? 'Day-ahead and real-time' : 'Real-time'}</span>
              {' · '}
              <span>{region.id === 'gb' ? 30 : 5} minutes</span>
            </div>
            <a href={network + '#coverage'}>
              {count === undefined ? 'View network coverage' : count + ' matched scenarios'}
              <ArrowUpRight size={16} />
            </a>
          </div>
        </div>
      </div>
    </section>
  );
}
