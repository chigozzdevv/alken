'use client';

import { money } from '@/lib/catalog';
import type { PriceDay } from '@/lib/customer';
import { IntervalChart, IntervalDetails } from '../schedules/chart';
import { hourlyExtremes, intervalClock } from '../schedules/intervals';

type Props = { data: PriceDay; timeZone: string };

export function PriceChart({ data, timeZone }: Props) {
  const clock = intervalClock(data.start, data.interval_minutes, timeZone);
  return (
    <>
      <IntervalChart
        key={data.source.digest}
        clock={clock}
        label={'Wholesale price · ' + data.currency + '/MWh'}
        format={(value) => money(value, data.currency) + '/MWh'}
        values={data.prices.map(Number)}
      />
      {data.attribution && <small>{data.attribution}</small>}
    </>
  );
}

export function MarketAnalysis({ data, timeZone }: Props) {
  const { currency, interval_minutes: minutes } = data;
  const clock = intervalClock(data.start, minutes, timeZone);
  const values = data.prices.map(Number);
  const hours = hourlyExtremes(values, minutes);
  const negative = values.filter((value) => value < 0).length;
  const spread = Number(data.maximum) - Number(data.minimum);
  return (
    <>
      <div className="numbers">
        <div>Lowest per MWh<b>{money(data.minimum, currency)}</b></div>
        <div>Average per MWh<b>{money(data.average, currency)}</b></div>
        <div>Highest per MWh<b>{money(data.maximum, currency)}</b></div>
      </div>
      <PriceChart data={data} timeZone={timeZone} />
      {hours && (
        <dl className="price-insights">
          {([
            ['Cheapest hour', hours.low],
            ['Most expensive hour', hours.high],
          ] as const).map(([label, window]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>
                {clock.range(window.index, hours.length)}
                <b>{money(window.price, currency)}/MWh</b>
              </dd>
            </div>
          ))}
          <div>
            <dt>Price spread</dt>
            <dd>Highest minus lowest<b>{money(spread, currency)}/MWh</b></dd>
          </div>
          <div>
            <dt>Negative prices</dt>
            <dd>Intervals below zero<b>{negative} of {values.length}</b></dd>
          </div>
        </dl>
      )}
      <IntervalDetails
        minutes={minutes}
        clock={clock}
        columns={[{ values, label: currency + '/MWh', format: (value) => String(value) }]}
      />
      <small>Price revision {data.source.digest}</small>
    </>
  );
}
