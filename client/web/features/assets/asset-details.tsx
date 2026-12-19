import type { Asset } from '@/lib/customer';

const quantities = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 6 });
const efficiency = new Intl.NumberFormat('en-GB', { style: 'percent', maximumFractionDigits: 6 });

export function operatingLimits(asset: Asset, currency: string): Record<string, string> {
  const values = asset.asset;
  const price = new Intl.NumberFormat('en-GB', {
    style: 'currency',
    currency,
    currencyDisplay: 'code',
    maximumFractionDigits: 6,
  });
  const value = (n: unknown, unit: string) => quantities.format(Number(n)) + ' ' + unit;
  const rate = (n: unknown) => price.format(Number(n)) + '/MWh';
  if (asset.template === 'consumer') {
    const profile = String(values.profile);
    return {
      'Load type':
        profile === 'factory'
          ? 'Factory'
          : profile.startsWith('crypto')
            ? 'Mining facility'
            : 'Data center',
      'Minimum load': value(values.min_mw, 'MW'),
      'Maximum load': value(values.max_mw, 'MW'),
      'Minimum daily energy': value(values.min_energy_mwh, 'MWh'),
      'Maximum change': value(values.ramp_mw_per_hour, 'MW/hour'),
      'Energy value': rate(values.value_per_mwh),
    };
  }
  const battery =
    asset.template === 'producer' ? (values.battery as Record<string, unknown>) : values;
  const storage = {
    'Battery power': value(battery.power_mw, 'MW'),
    'Energy capacity': value(battery.energy_mwh, 'MWh'),
    'Round-trip efficiency': efficiency.format(Number(battery.round_trip_efficiency)),
    'Wear cost': rate(battery.wear_cost_per_mwh),
  };
  if (asset.template === 'storage') return storage;
  return {
    'Power source': values.plant === 'wind' ? 'Wind' : 'Solar',
    'Plant capacity': value(values.capacity_mw, 'MW'),
    'Grid connection': value(values.connection_mw, 'MW'),
    'Production credit': rate(values.production_credit_per_mwh),
    'Grid charging': values.grid_charging ? 'Allowed' : 'Disabled',
    ...storage,
  };
}

export function AssetDetails({ values }: { values: Record<string, string> }) {
  return (
    <dl className="details">
      {Object.entries(values).map(([label, detail]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{detail}</dd>
        </div>
      ))}
    </dl>
  );
}
