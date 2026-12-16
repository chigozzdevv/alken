'use client';

import { useState } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { regions, network } from '@/lib/catalog';
import type { Snapshot } from './hero';

export function Coverage({ data }: { data: Snapshot | null }) {
  const [region, setRegion] = useState(regions[0]);
  const count = data?.scores.markets[region.id];
  return (
    <section className="coverage" id="markets">
      <div className="wrap">
        <h2>Electricity market coverage</h2>
        <p>Choose a market to see where Alken evaluates schedules and which prices it uses.</p>
        <div className="atlas">
          <div className="map" aria-hidden="true">
            <img src="/world.svg" width="3600" height="1450" alt="" />
            {regions.map((r) => (
              <span
                key={r.id}
                data-selected={region === r}
                style={{ left: (r.longitude + 180) / 3.6 + '%', top: (85 - r.latitude) / 1.45 + '%' }}
              />
            ))}
          </div>
          <div className="market-list" aria-label="Competition markets">
            {regions.map((r) => (
              <button key={r.id} onClick={() => setRegion(r)} aria-pressed={region === r}>
                <b>{r.code}</b>
                <span>{r.name}</span>
                <ArrowUpRight size={17} />
              </button>
            ))}
          </div>
        </div>
        <div className="market-facts" aria-live="polite">
          <div>
            <small>{region.country}</small>
            <strong>{region.location}</strong>
          </div>
          <div>
            <small>Prices</small>
            <strong>{region.hourly ? 'Day-ahead and real-time' : 'Real-time'}</strong>
          </div>
          <div>
            <small>Real-time interval</small>
            <strong>{region.id === 'gb' ? 30 : 5} minutes</strong>
          </div>
          <div>
            <a href={network + '#coverage'}>
              {count === undefined ? 'View coverage' : count + ' matched scenarios'}{' '}
              <ArrowUpRight size={17} />
            </a>
          </div>
        </div>
      </div>
    </section>
  );
}
