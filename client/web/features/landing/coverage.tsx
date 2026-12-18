'use client';

import { useEffect, useRef, useState, type CSSProperties, type KeyboardEvent } from 'react';
import { regions } from '@/lib/catalog';
import { MarketGlobe, type GlobeAssets } from './market-globe';
import '@/styles/coverage.css';

// Leave half a step after the final stop before the panel scrolls away.
const steps = regions.length - 0.5;

function measure(section: HTMLElement) {
  const panel = section.firstElementChild!;
  const top = section.getBoundingClientRect().top - parseFloat(getComputedStyle(panel).top);
  const distance = (section.clientHeight - panel.clientHeight) / steps;
  return { top, distance };
}

export function Coverage(assets: GlobeAssets) {
  const section = useRef<HTMLElement>(null);
  const [index, setIndex] = useState(0);
  const focusNext = useRef(false);
  const current = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (focusNext.current) current.current?.focus({ preventScroll: true });
    focusNext.current = false;
  }, [index]);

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

  function navigate(event: KeyboardEvent<HTMLButtonElement>) {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const targets: Record<string, number> = {
      ArrowUp: index - 1,
      ArrowDown: index + 1,
      Home: 0,
      End: regions.length - 1,
    };
    const target = targets[event.key];
    if (target === undefined || target < 0 || target >= regions.length || target === index) return;
    event.preventDefault();
    focusNext.current = true;
    jump(target);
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
        <MarketGlobe index={index} {...assets} />
        <div className="market-guide">
          <a className="skip" href="#solutions">
            Skip market tour
          </a>
          <h2 className="market-title" id="markets-heading">
            Market coverage
          </h2>
          <div className="market-stack" aria-live="polite" aria-relevant="additions text">
            {regions.slice(0, index + 1).map((r, i) => (
              <button
                key={r.id}
                ref={i === index ? current : undefined}
                tabIndex={i === index ? 0 : -1}
                onKeyDown={navigate}
                aria-keyshortcuts="ArrowUp ArrowDown Home End"
                onClick={() => jump(i)}
                aria-current={i === index ? 'step' : undefined}
              >
                {r.name}
              </button>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
