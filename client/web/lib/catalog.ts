export const docs = process.env.NEXT_PUBLIC_DOCS_URL || 'https://alken.web.app/docs';
export const network = process.env.NEXT_PUBLIC_NETWORK_URL || '/network/index.html';
export const audiences = [
  {
    name: 'Data Centers',
    text: 'Move flexible computing work to lower-priced intervals while preserving daily energy needs and ramp limits.',
  },
  {
    name: 'Battery Operators',
    text: 'Plan when to charge and discharge with battery capacity, efficiency and wear costs included.',
  },
  {
    name: 'Power Producers',
    text: 'Schedule battery use alongside wind or solar generation within your plant’s grid connection limit.',
  },
  {
    name: 'Utilities',
    text: 'Plan storage and flexible demand for individual assets in your portfolio and review each outcome.',
  },
  {
    name: 'Industrial Consumers',
    text: 'Shift flexible factory loads within operating limits and compare costs using the same daily energy.',
  },
];

export const regions = [
  {
    id: 'caiso',
    code: 'CAISO',
    name: 'California',
    country: 'United States',
    flag: 'us',
    location: 'TH_NP15_GEN-APND',
    priceArea: 'NP15 trading hub',
    longitude: -121.6,
    latitude: 38.7,
    hourly: true,
  },
  {
    id: 'miso',
    code: 'MISO',
    name: 'Illinois',
    country: 'United States',
    flag: 'us',
    location: 'ILLINOIS.HUB',
    priceArea: 'Illinois hub',
    longitude: -90,
    latitude: 40,
    hourly: true,
  },
  {
    id: 'ieso',
    code: 'IESO',
    name: 'Ontario',
    country: 'Canada',
    flag: 'ca',
    location: 'Ontario Zonal Price',
    longitude: -79,
    latitude: 45,
    hourly: true,
  },
  {
    id: 'gb',
    code: 'GB',
    name: 'Great Britain',
    country: 'United Kingdom',
    flag: 'gb',
    location: 'GB',
    longitude: -2,
    latitude: 53,
    hourly: false,
  },
  {
    id: 'nem',
    code: 'NEM',
    name: 'New South Wales',
    country: 'Australia',
    flag: 'au',
    location: 'NSW1',
    longitude: 149,
    latitude: -33,
    hourly: false,
  },
  {
    id: 'wem',
    code: 'WEM',
    name: 'Western Australia',
    country: 'Australia',
    flag: 'au',
    location: 'WEM',
    priceArea: 'South West grid (SWIS)',
    longitude: 116,
    latitude: -31.9,
    hourly: false,
  },
];

export const products: Record<string, string> = {
  'day-ahead': 'Day-ahead',
  'real-time': 'Real-time',
};
export const templates = {
  storage: 'Battery',
  producer: 'Renewable plant with battery',
  consumer: 'Flexible load',
};
export type Kind = keyof typeof templates;
export const shortDate = (value: string) =>
  new Date(value).toLocaleString('en-GB', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'UTC',
  }) + ' UTC';
export const money = (value: string | number | null, currency: string) =>
  value == null
    ? '—'
    : Number(value).toLocaleString('en-GB', {
        style: 'currency',
        currency,
        currencyDisplay: 'code',
      });

export function marketName(id: string) {
  const region = regions.find((r) => r.id === id);
  return region ? region.name + ' · ' + region.code : id.toUpperCase();
}

export function marketZone(timeZone: string, day: string) {
  const date = new Date(day + 'T12:00:00Z');
  if (!Number.isFinite(date.valueOf())) return 'Market time';
  const offset = new Intl.DateTimeFormat('en', { timeZone, timeZoneName: 'shortOffset' })
    .formatToParts(date)
    .find((p) => p.type === 'timeZoneName')?.value;
  return (offset ?? 'GMT').replace('GMT', 'UTC');
}

export const operatingDate = (day: string) =>
  new Date(day + 'T12:00:00Z').toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  });

export const marketTime = (value: string, timeZone: string) =>
  new Date(value)
    .toLocaleString('en-GB', {
      day: 'numeric',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
      timeZone,
      timeZoneName: 'shortOffset',
    })
    .replace('GMT', 'UTC');
