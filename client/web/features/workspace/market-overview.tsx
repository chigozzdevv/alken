'use client';
import { useEffect } from 'react';
import { useMarketPreference } from '@/lib/market-preference';
import Link from 'next/link';
import { ArrowUpRight } from 'lucide-react';
import { useRead, type PriceDay } from '@/lib/customer';
import { money, products, marketName, operatingDate, regions } from '@/lib/catalog';
import { PriceChart } from '../markets/price-chart';
import { useWorkspace, Waiting } from './shell';

export function MarketOverview({
  initialMarket,
  initialProduct,
}: {
  initialMarket?: string;
  initialProduct?: string;
}) {
  const { markets, user } = useWorkspace();
  const [preference, choose] = useMarketPreference(user.org);
  const market =
    markets.find((m) => m.market === (preference?.market ?? initialMarket)) ?? markets[0];
  const product =
    [preference?.product, initialProduct].find((key) => key && market.interval_minutes[key]) ??
    Object.keys(market.interval_minutes)[0];
  const day = preference?.day;
  const region = regions.find((r) => r.id === market.market);
  useEffect(() => {
    if (!preference && initialMarket) choose({ market: market.market, product });
  }, [initialMarket, market.market, product, preference, choose]);
  const { data, error, refresh } = useRead<PriceDay & { day: string }>(
    'markets/' + market.market + (day ? '/prices/' + day + '/' : '/latest/') + product,
  );
  const query = new URLSearchParams({ market: market.market, product, day: data?.day ?? '' });
  return (
    <section className="market-glance">
      <div className="split">
        <h2>
          <label htmlFor="overview-market">Market prices</label>
        </h2>
        <div className="market-picker">
          {region && (
            <img alt="" src={'/coverage/' + region.flag + '.svg'} width={20} height={14} />
          )}
          <select
            id="overview-market"
            value={market.market}
            onChange={(e) => {
              const next = markets.find((m) => m.market === e.target.value)!;
              choose({
                market: next.market,
                product: next.interval_minutes[product]
                  ? product
                  : Object.keys(next.interval_minutes)[0],
              });
            }}
          >
            {markets.map(({ market }) => (
              <option key={market} value={market}>
                {marketName(market)}
              </option>
            ))}
          </select>
        </div>
      </div>
      {data ? (
        <>
          <p className="report-date">
            {products[product]} · <time dateTime={data.day}>{operatingDate(data.day)}</time>
          </p>
          <dl>
            <div>
              <dt>Average</dt>
              <dd>{money(data.average, data.currency)}</dd>
            </div>
            <div>
              <dt>Low</dt>
              <dd>{money(data.minimum, data.currency)}</dd>
            </div>
            <div>
              <dt>High</dt>
              <dd>{money(data.maximum, data.currency)}</dd>
            </div>
          </dl>
          <PriceChart data={data} timeZone={market.timezone} />
        </>
      ) : error && !day ? (
        <div className="report-unavailable">
          <p role="status">{error} Try another market or explore an earlier date.</p>
          <button className="text" type="button" onClick={refresh}>
            Try again
          </button>
        </div>
      ) : (
        <Waiting error={error} retry={refresh} />
      )}
      <Link className="text" href={'/dashboard/markets?' + query}>
        Explore prices <ArrowUpRight size={15} aria-hidden />
      </Link>
    </section>
  );
}
