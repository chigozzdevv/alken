'use client';

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import Link from 'next/link';
import { marketName, templates, type Kind } from '@/lib/catalog';
import { request, useAction, type Asset } from '@/lib/customer';
import { Feedback, useWorkspace } from '../workspace/shell';

type Values = Record<string, unknown>;
export type RegisteredAsset = Asset & {
  context_locked: boolean;
  pending_publication: boolean;
  revision: string;
};
type Issue = { name: string; message: string };
type FieldProps = {
  name: string;
  label: string;
  value?: unknown;
  min?: number;
  max?: number;
  issue?: Issue;
};

function Field({ name, label, value, min = 0, max, issue }: FieldProps) {
  const error = issue?.name === name ? issue.message : null;
  return (
    <div>
      <label>
        {label}
        <input
          required
          type="number"
          step="any"
          min={min}
          max={max}
          name={name}
          defaultValue={value == null ? '' : String(value)}
          aria-invalid={!!error}
          aria-describedby={error ? name + '-error' : undefined}
        />
      </label>
      {error && (
        <small id={name + '-error'} role="alert">
          {error}
        </small>
      )}
    </div>
  );
}

function Battery({ currency, values }: { currency: string; values: Values }) {
  const efficiency = values.round_trip_efficiency;
  return (
    <>
      <Field name="power_mw" label="Battery power (MW)" min={0.001} value={values.power_mw} />
      <Field
        name="energy_mwh"
        label="Energy capacity (MWh)"
        min={0.001}
        value={values.energy_mwh}
      />
      <Field
        name="efficiency"
        label="Round-trip efficiency (%)"
        min={0.01}
        max={100}
        value={efficiency == null ? '' : percentage(efficiency)}
      />
      <Field
        key={currency}
        name="wear_cost_per_mwh"
        label={'Wear cost (' + currency + '/MWh)'}
        value={values.wear_cost_per_mwh ?? 0}
      />
    </>
  );
}

function percentage(value: unknown) {
  return Number((Number(value) * 100).toPrecision(15));
}

function checkLimits(form: FormData, kind: Kind): Issue | undefined {
  if (kind === 'consumer') {
    const minimum = Number(form.get('min_mw'));
    const upper = Number(form.get('max_mw'));
    if (upper < minimum)
      return { name: 'max_mw', message: 'Maximum load must be at least the minimum load.' };
    const maximum = Math.floor(Number((upper * 1000).toPrecision(15))) / 1000;
    if (maximum < minimum)
      return { name: 'max_mw', message: 'Allow at least one load setting in 0.001 MW steps.' };
    const daily = Number((maximum * 24).toPrecision(15));
    if (Number(form.get('min_energy_mwh')) > daily)
      return {
        name: 'min_energy_mwh',
        message: 'At ' + maximum + ' MW, this load can use at most ' + daily + ' MWh in 24 hours.',
      };
  }
  if (kind === 'producer' && Number(form.get('connection_mw')) > Number(form.get('capacity_mw')))
    return { name: 'connection_mw', message: 'Grid connection cannot exceed plant capacity.' };
}

export function AssetForm({ current }: { current?: RegisteredAsset }) {
  const { markets, canEdit, user } = useWorkspace();
  const original = markets.find((m) => m.market === current?.market);
  const [market, setMarket] = useState(original ?? markets[0]);
  const [kind, setKind] = useState<Kind>(current?.template ?? 'storage');
  const [issue, setIssue] = useState<Issue>();
  const action = useAction();
  const router = useRouter();
  if (!canEdit) return <p>Only owners and editors can manage equipment.</p>;
  if (current?.pending_publication && user.role !== 'owner')
    return <p>Only the owner can edit this asset while a public request is pending.</p>;
  if (!market || (current && !original))
    return <p>Equipment settings are unavailable for this market.</p>;
  const values = current?.template === kind ? current.asset : {};
  const battery = kind === 'producer' ? ((values.battery as Values | undefined) ?? {}) : values;
  const changedCurrency = original && original.currency !== market.currency;

  async function save(data: FormData) {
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
    } = Object.fromEntries(data);
    const previous = battery.round_trip_efficiency;
    const storage = {
      power_mw,
      energy_mwh,
      wear_cost_per_mwh,
      round_trip_efficiency:
        previous != null && percentage(previous) === Number(efficiency)
          ? previous
          : String(Number((Number(efficiency) / 100).toPrecision(15))),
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
              battery: storage,
            }
          : storage;
    const spec = { name, market: market.market, location: market.location, template: kind, asset };
    const saved = current
      ? await request<Asset>('assets/' + current.id, 'PUT', { revision: current.revision, spec })
      : await request<Asset>('assets', 'POST', spec);
    router.replace('/dashboard/assets/' + saved.id);
  }

  return (
    <>
      <h1>{current ? 'Edit asset' : 'Add an asset'}</h1>
      <form
        className="panel stack"
        onChange={() => setIssue(undefined)}
        onSubmit={(event) => {
          event.preventDefault();
          const form = event.currentTarget;
          const data = new FormData(form);
          const error = checkLimits(data, kind);
          if (error) {
            setIssue(error);
            (form.elements.namedItem(error.name) as HTMLInputElement).focus();
            return;
          }
          void action.run(() => save(data));
        }}
      >
        <fieldset disabled={action.busy} className="stack">
          <label>
            Asset name
            <input required name="name" maxLength={100} defaultValue={current?.name} />
          </label>
          {current?.context_locked ? (
            <p>
              {templates[kind]} · {marketName(market.market)}
            </p>
          ) : (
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
                      {marketName(m.market)}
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
          )}
          <h2>Operating limits</h2>
          {changedCurrency && <p>Check the amounts in {market.currency} before saving.</p>}
          <div className="fields" key={kind}>
            {kind === 'consumer' ? (
              <>
                <label>
                  Load type
                  <select
                    name="profile"
                    defaultValue={String(values.profile ?? 'data-center')
                      .replaceAll('_', '-')
                      .replace(/^crypto$/, 'crypto-miner')}
                  >
                    <option value="data-center">Data center</option>
                    <option value="factory">Factory</option>
                    <option value="crypto-miner">Mining facility</option>
                  </select>
                </label>
                <Field name="min_mw" label="Minimum load (MW)" value={values.min_mw} />
                <Field
                  name="max_mw"
                  label="Maximum load (MW)"
                  value={values.max_mw}
                  min={0.001}
                  issue={issue}
                />
                <Field
                  name="min_energy_mwh"
                  label="Minimum daily energy (MWh)"
                  value={values.min_energy_mwh}
                  issue={issue}
                />
                <Field
                  name="ramp_mw_per_hour"
                  label="Maximum change (MW/hour)"
                  value={values.ramp_mw_per_hour}
                />
                <Field
                  key={market.currency}
                  name="value_per_mwh"
                  label={'Energy value (' + market.currency + '/MWh)'}
                  value={changedCurrency ? '' : (values.value_per_mwh ?? 0)}
                />
              </>
            ) : (
              <>
                {kind === 'producer' && (
                  <>
                    <label>
                      Power source
                      <select name="plant" defaultValue={String(values.plant ?? 'solar')}>
                        <option value="solar">Solar</option>
                        <option value="wind">Wind</option>
                      </select>
                    </label>
                    <Field
                      name="capacity_mw"
                      label="Plant capacity (MW)"
                      min={0.001}
                      value={values.capacity_mw}
                    />
                    <Field
                      name="connection_mw"
                      label="Grid connection (MW)"
                      min={0.001}
                      value={values.connection_mw}
                      issue={issue}
                    />
                    <Field
                      key={market.currency}
                      name="production_credit_per_mwh"
                      label={'Production credit (' + market.currency + '/MWh)'}
                      value={changedCurrency ? '' : (values.production_credit_per_mwh ?? 0)}
                    />
                    <label className="check">
                      <input
                        type="checkbox"
                        name="grid_charging"
                        defaultChecked={!!values.grid_charging}
                      />
                      Allow charging from the grid
                    </label>
                  </>
                )}
                <Battery
                  currency={market.currency}
                  values={changedCurrency ? { ...battery, wear_cost_per_mwh: '' } : battery}
                />
              </>
            )}
          </div>
          {current?.context_locked && (
            <p>
              Existing schedules keep their original limits. New requests and future runs of
              recurring rules use your changes.
            </p>
          )}
          <Feedback state={action} />
          <div className="actions">
            <button className="btn">{current ? 'Save changes' : 'Register asset'}</button>
            <Link
              href={current ? '/dashboard/assets/' + current.id : '/dashboard/assets'}
              className="btn secondary"
            >
              Cancel
            </Link>
          </div>
        </fieldset>
      </form>
    </>
  );
}
