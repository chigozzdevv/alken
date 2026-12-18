'use client';
import { useState } from 'react';
import Link from 'next/link';
import { ArrowRight } from 'lucide-react';
import { useRead, type PriceDay } from '@/lib/customer';
import { money, products, regions } from '@/lib/catalog';
import { PriceChart } from '../markets/price-chart';
import { useWorkspace, Waiting } from './shell';

export function MarketOverview({ initialMarket }: { initialMarket?: string }) {
  const { markets } = useWorkspace();
  const [selection, select] = useState('');
  const market = markets.find((m) => m.market === (selection || initialMarket)) ?? markets[0];
  const product = Object.keys(market.interval_minutes)[0];
  const { data, error, refresh } = useRead<PriceDay & { day: string }>(
    'markets/' + market.market + '/latest/' + product,
  );
  const query = new URLSearchParams({ market: market.market, product, day: data?.day ?? '' });
  return (
    <section className="panel market-glance">
      <div className="split">
        <h1>Electricity prices</h1>
        <select aria-label="Overview market" value={market.market} onChange={(e) => select(e.target.value)}>
          {markets.map(({ market }) => (
            <option key={market} value={market}>
              {market.toUpperCase()} · {regions.find((r) => r.id === market)?.name}
            </option>
          ))}
        </select>
      </div>
      {data ? (
        <>
          <p>
            {products[product]} ·{' '}
            <time dateTime={data.day}>
              {new Date(data.day).toLocaleDateString('en-GB', { dateStyle: 'medium', timeZone: 'UTC' })}
            </time>
          </p>
          <dl>
            <div><dt>Average</dt><dd>{money(data.average, data.currency)}</dd></div>
            <div><dt>Low</dt><dd>{money(data.minimum, data.currency)}</dd></div>
            <div><dt>High</dt><dd>{money(data.maximum, data.currency)}</dd></div>
          </dl>
          <PriceChart data={data} timeZone={market.timezone} />
        </>
      ) : (
        <Waiting error={error} retry={refresh} />
      )}
      <Link className="text" href={'/dashboard/markets?' + query}>
        Explore prices <ArrowRight size={15} />
      </Link>
    </section>
  );
}
