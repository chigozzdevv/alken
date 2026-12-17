'use client';

import { useEffect, useState } from 'react';
import { ArrowUpRight, ChevronDown } from 'lucide-react';
import { network, regions, shortDate } from '@/lib/catalog';
import { readPerformance, summarize, type Performance } from './performance';
import { assets, PerformanceChart, share } from './performance-chart';
import '@/styles/network-performance.css';

function usePerformance(initial?: Performance) {
  const [snapshot, setSnapshot] = useState(initial);
  const [failed, setFailed] = useState(false);
  const [delayed, setDelayed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    async function refresh() {
      try {
        const response = await fetch('/network/status.json', {
          cache: 'no-store',
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]),
        });
        if (!response.ok) throw new Error('Snapshot unavailable');
        const data = readPerformance(await response.json());
        if (controller.signal.aborted) return;
        setSnapshot((previous) => (previous && previous.asOf > data.asOf ? previous : data));
        setFailed(false);
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      }
    }
    void refresh();
    const timer = window.setInterval(refresh, 60000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    if (!snapshot) return;
    const remaining = snapshot.asOf + 210000 - Date.now();
    setDelayed(remaining <= 0);
    if (remaining <= 0) return;
    const timer = window.setTimeout(() => setDelayed(true), remaining);
    return () => window.clearTimeout(timer);
  }, [snapshot]);

  return { snapshot, failed, delayed };
}

export function NetworkPerformance({ initial }: { initial?: Performance }) {
  const { snapshot, failed, delayed } = usePerformance(initial);
  const [market, setMarket] = useState('');
  const [asset, setAsset] = useState('');
  const summary = summarize(snapshot?.results ?? [], market, asset);
  const { counts, rows, scored } = summary;

  function message() {
    if (!snapshot)
      return failed ? 'Testnet results are temporarily unavailable.' : 'Loading testnet results…';
    if (!scored) return 'No verified results yet for this selection.';
    return 'No forecast schedules are available for these scenarios.';
  }

  return (
    <section className="performance" id="performance" aria-labelledby="performance-title">
      <div className="wrap" id="competition">
        <div className="performance-header">
          <h2 id="performance-title">Network performance</h2>
          <div className="performance-filters">
            <label>
              <select
                aria-label="Market"
                value={market}
                onChange={(event) => setMarket(event.target.value)}
              >
                <option value="">All markets</option>
                {regions.map(({ id, code }) => (
                  <option key={id} value={id}>
                    {code}
                  </option>
                ))}
              </select>
              <ChevronDown size={16} aria-hidden />
            </label>
            <label>
              <select
                aria-label="Asset type"
                value={asset}
                onChange={(event) => setAsset(event.target.value)}
              >
                <option value="">All assets</option>
                {Object.entries(assets).map(([id, name]) => (
                  <option key={id} value={id}>
                    {name}
                  </option>
                ))}
              </select>
              <ChevronDown size={16} aria-hidden />
            </label>
          </div>
        </div>
        <div className="performance-body">
          <div className="performance-summary" aria-live="polite">
            {rows.length > 0 && (
              <p>
                <strong>{share(counts.above, rows.length)}</strong>
                of the forecast miner’s schedules beat the historical baseline.
              </p>
            )}
            {scored > 0 && (
              <p className="performance-count">
                Both validators scored {scored} testnet {scored === 1 ? 'scenario' : 'scenarios'}.
                {rows.length > 0 && rows.length < scored && ` ${rows.length} included a forecast.`}
              </p>
            )}
            {!rows.length && <p>{message()}</p>}
            {snapshot && (failed || delayed) && (
              <p className="performance-count">
                Last update {shortDate(new Date(snapshot.asOf).toISOString())}
              </p>
            )}
          </div>
          {rows.length > 0 && <PerformanceChart key={market + asset} {...summary} />}
          <a className="btn" href={network}>
            Explore the network <ArrowUpRight size={17} aria-hidden />
          </a>
        </div>
      </div>
    </section>
  );
}
