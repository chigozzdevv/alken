'use client';
import { Suspense, useEffect } from 'react';
import { useSearchParams } from 'next/navigation';
import { useMarketPreference } from '@/lib/market-preference';
import { products, marketName } from '@/lib/catalog';
import { useRead, type PriceDay } from '@/lib/customer';
import { Waiting, useWorkspace } from '@/features/workspace/shell';
import { MarketAnalysis } from '@/features/markets/price-chart';
import { intervalClock } from '@/features/schedules/intervals';

function Reports() {
  const { markets, user } = useWorkspace();
  const [preference, save] = useMarketPreference(user.org);
  const query = useSearchParams();
  const market =
    markets.find((m) => m.market === (query.get('market') ?? preference?.market)) ?? markets[0];
  const available = Object.keys(market.interval_minutes);
  const product =
    available.find((p) => p === (query.get('product') ?? preference?.product)) ?? available[0];
  const day = query.get('day') ?? (query.has('market') ? '' : (preference?.day ?? ''));
  const valid = !day || /^\d{4}-\d{2}-\d{2}$/.test(day);
  const report = day ? 'prices/' + day : 'latest';
  const { data, error, refresh } = useRead<PriceDay & { day: string }>(
    valid ? 'markets/' + market.market + '/' + report + '/' + product : null,
  );

  useEffect(() => {
    if (valid) save({ market: market.market, product, day });
  }, [day, market.market, product, save, valid]);

  function select(fields: { market?: string; product?: string; day?: string }) {
    const next = new URLSearchParams({ market: market.market, product, day, ...fields });
    if (!next.get('day')) next.delete('day');
    window.history.replaceState(null, '', '?' + next);
  }

  return (
    <section className="stack market-report">
      <div className="filters market-controls">
        <label>
          Market
          <select
            value={market.market}
            onChange={(e) => {
              const next = markets.find((m) => m.market === e.target.value)!;
              select({
                market: next.market,
                day: '',
                product: next.interval_minutes[product] ? product : 'real-time',
              });
            }}
          >
            {markets.map((m) => (
              <option key={m.market} value={m.market}>
                {marketName(m.market)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Product
          <select value={product} onChange={(e) => select({ product: e.target.value, day: '' })}>
            {available.map((key) => (
              <option key={key} value={key}>
                {products[key]}
              </option>
            ))}
          </select>
        </label>
        <label>
          Operating day
          <input
            type="date"
            value={day || data?.day || ''}
            onChange={(e) => select({ day: e.target.value })}
          />
        </label>
        <button className="btn secondary" onClick={() => (day ? select({ day: '' }) : refresh())}>
          Latest report
        </button>
      </div>
      {!valid ? (
        <p role="alert">Choose a valid operating day.</p>
      ) : !data ? (
        <Waiting error={error} retry={refresh} />
      ) : (
        <>
          <div className="split">
            <h2>Prices per MWh</h2>
            <small>
              Market time · {intervalClock(data.start, data.interval_minutes, market.timezone).zone}
            </small>
          </div>
          <MarketAnalysis data={data} timeZone={market.timezone} />
        </>
      )}
    </section>
  );
}

export default function Prices() {
  return (
    <>
      <h1>Market prices</h1>
      <Suspense fallback={<Waiting />}>
        <Reports />
      </Suspense>
    </>
  );
}
