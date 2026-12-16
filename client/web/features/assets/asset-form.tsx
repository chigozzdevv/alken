'use client';
import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { templates, type Kind } from '@/lib/catalog';
import { request, useAction, type Asset } from '@/lib/customer';
import { Feedback, useWorkspace } from '../workspace/shell';

function Field({
  name,
  label,
  required = true,
  min = 0,
  max,
}: {
  name: string;
  label: string;
  required?: boolean;
  min?: number;
  max?: number;
}) {
  return (
    <label>
      {label}
      <input
        required={required}
        type="number"
        step="any"
        min={min}
        max={max}
        name={name}
        defaultValue={required ? undefined : 0}
      />
    </label>
  );
}

function Battery({ unit }: { unit: string }) {
  return (
    <>
      <Field name="power_mw" label="Battery power (MW)" min={0.001} />
      <Field name="energy_mwh" label="Energy capacity (MWh)" min={0.001} />
      <Field name="efficiency" label="Round-trip efficiency (%)" min={0.01} max={100} />
      <Field name="wear_cost_per_mwh" label={'Wear cost (' + unit + '/MWh)'} required={false} />
    </>
  );
}

export function AssetForm() {
  const { markets, canEdit } = useWorkspace();
  const [market, setMarket] = useState(markets[0]);
  const [kind, setKind] = useState<Kind>('storage');
  const action = useAction();
  const router = useRouter();
  if (!canEdit) return <p>Only owners and editors can add equipment.</p>;
  async function register(data: FormData) {
    const values = Object.fromEntries(data);
    const {
      name,
      profile,
      plant,
      grid_charging,
      efficiency,
      power_mw,
      energy_mwh,
      wear_cost_per_mwh,
      ...limits
    } = values;
    const battery = {
      power_mw,
      energy_mwh,
      wear_cost_per_mwh,
      round_trip_efficiency: String(Number(efficiency) / 100),
    };
    const asset =
      kind === 'consumer'
        ? { profile, ...limits }
        : kind === 'producer'
          ? {
              plant,
              grid_charging: !!grid_charging,
              generation_region: market.market,
              ...limits,
              battery,
            }
          : battery;
    const saved = await request<Asset>('assets', 'POST', {
      name,
      market: market.market,
      location: market.location,
      template: kind,
      asset,
    });
    router.replace('/dashboard/assets/' + saved.id);
  }
  return (
    <>
      <h1>Add an asset</h1>
      <form
        className="panel stack"
        onSubmit={(event) => {
          event.preventDefault();
          const data = new FormData(event.currentTarget);
          void action.run(() => register(data));
        }}
      >
        <h2>Site details</h2>
        <p>Your asset stays private. Publishing an operating day requires separate consent.</p>
        <label>
          Asset name
          <input required name="name" maxLength={100} />
        </label>
        <div className="fields">
          <label>
            Market
            <select
              value={market.market}
              onChange={(e) => {
                const next = markets.find((m) => m.market === e.target.value)!;
                setMarket(next);
                if (!next.templates.includes(kind)) setKind('storage');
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
            Equipment
            <select value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
              {market.templates.map((k) => (
                <option key={k} value={k}>
                  {templates[k]}
                </option>
              ))}
            </select>
          </label>
        </div>
        <h2>Operating limits</h2>
        <div className="fields" key={kind}>
          {kind === 'consumer' ? (
            <>
              <label>
                Load type
                <select name="profile">
                  <option value="data-center">Data center</option>
                  <option value="factory">Factory</option>
                  <option value="crypto-miner">Mining facility</option>
                </select>
              </label>
              <Field name="min_mw" label="Minimum load (MW)" />
              <Field name="max_mw" label="Maximum load (MW)" min={0.001} />
              <Field name="min_energy_mwh" label="Minimum daily energy (MWh)" />
              <Field name="ramp_mw_per_hour" label="Maximum change (MW/hour)" />
              <Field
                name="value_per_mwh"
                label={'Energy value (' + market.currency + '/MWh)'}
                required={false}
              />
            </>
          ) : (
            <>
              {kind === 'producer' && (
                <>
                  <label>
                    Power source
                    <select name="plant">
                      <option value="solar">Solar</option>
                      <option value="wind">Wind</option>
                    </select>
                  </label>
                  <Field name="capacity_mw" label="Plant capacity (MW)" min={0.001} />
                  <Field name="connection_mw" label="Grid connection (MW)" min={0.001} />
                  <Field
                    name="production_credit_per_mwh"
                    label={'Production credit (' + market.currency + '/MWh)'}
                    required={false}
                  />
                  <label className="check">
                    <input type="checkbox" name="grid_charging" />
                    Allow charging from the grid
                  </label>
                </>
              )}
              <Battery unit={market.currency} />
            </>
          )}
        </div>
        <Feedback state={action} />
        <div className="actions">
          <button className="btn" disabled={action.busy}>
            Register asset
          </button>
          <a href="/dashboard/assets" className="btn secondary">
            Cancel
          </a>
        </div>
      </form>
    </>
  );
}
