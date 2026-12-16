'use client';
import { useState } from 'react';
import { money, products, shortDate } from '@/lib/catalog';
import { dayAt, useRead, type PriceDay } from '@/lib/customer';
import { Waiting, useWorkspace } from '@/features/workspace/shell';
import { Chart } from '@/features/schedules/chart';

export default function Prices() {
  const { markets } = useWorkspace();
  const [market, setMarket] = useState(markets[0]);
  const [day, setDay] = useState(() => dayAt(market.timezone, -1));
  const [product, setProduct] = useState('real-time');
  const { data, error, refresh } = useRead<PriceDay>(
    day ? 'markets/' + market.market + '/prices/' + day + '/' + product : null,
  );
  return (
    <>
      <h1>Market prices</h1>
      <section className="panel stack">
        <div className="filters">
          <label>
            Market
            <select
              value={market.market}
              onChange={(e) => {
                const next = markets.find((m) => m.market === e.target.value)!;
                if (day === dayAt(market.timezone, -1)) setDay(dayAt(next.timezone, -1));
                setMarket(next);
                if (!next.interval_minutes[product]) setProduct('real-time');
              }}
            >
              {markets.map((m) => (
                <option key={m.market} value={m.market}>
                  {m.market.toUpperCase()} · {m.location}
                </option>
              ))}
            </select>
          </label>
          <label>
            Product
            <select value={product} onChange={(e) => setProduct(e.target.value)}>
              {Object.keys(market.interval_minutes).map((key) => (
                <option key={key} value={key}>
                  {products[key]}
                </option>
              ))}
            </select>
          </label>
          <label>
            Operating day
            <input required type="date" value={day} onChange={(e) => setDay(e.target.value)} />
          </label>
        </div>
        {!day ? (
          <p>Select an operating day.</p>
        ) : !data ? (
          <Waiting error={error} retry={refresh} />
        ) : (
          <>
            <h2>{market.location}</h2>
            <div className="numbers">
              {(['minimum', 'average', 'maximum'] as const).map((key) => (
                <div key={key}>
                  {key} per MWh<b>{money(data[key], data.currency)}</b>
                </div>
              ))}
            </div>
            <Chart
              values={data.prices.map(Number)}
              label="Wholesale price"
              unit={data.currency + '/MWh'}
            />
            <p>
              {data.prices.length} intervals of {data.interval_minutes} minutes from{' '}
              {shortDate(data.start)}.
            </p>
            <small>Price revision {data.source.digest}</small>
            {data.attribution && <small>{data.attribution}</small>}
          </>
        )}
      </section>
    </>
  );
}
