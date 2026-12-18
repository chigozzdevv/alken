export function intervalClock(start: string, minutes: number, timeZone: string) {
  const epoch = Date.parse(start);
  const options = { timeZone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' } as const;
  const clock = new Intl.DateTimeFormat('en-GB', options);
  const zoned = new Intl.DateTimeFormat('en-GB', { ...options, timeZoneName: 'shortOffset' });
  const instant = (i: number) => epoch + i * minutes * 60_000;
  const local = (i: number) => zoned.format(instant(i)).replace('GMT', 'UTC');
  return {
    zone: timeZone.startsWith('Etc/') ? local(0).slice(6) : timeZone.replaceAll('_', ' '),
    tick: (i: number) => clock.format(instant(i)),
    local,
    range: (i: number, length = 1) => {
      const end = local(i + length);
      const from = local(i);
      return (from.slice(6) === end.slice(6) ? from.slice(0, 5) : from) + ' – ' + end;
    },
  };
}

export type Clock = ReturnType<typeof intervalClock>;

export function hourlyExtremes(prices: number[], minutes: number) {
  const length = 60 / minutes;
  if (!Number.isInteger(length) || length < 1 || prices.length < length) return null;
  let low = { index: 0, price: Infinity };
  let high = { index: 0, price: -Infinity };
  for (let i = 0; i + length <= prices.length; i++) {
    const price = prices.slice(i, i + length).reduce((sum, value) => sum + value, 0) / length;
    if (price < low.price) low = { index: i, price };
    if (price > high.price) high = { index: i, price };
  }
  return { low, high, length };
}
