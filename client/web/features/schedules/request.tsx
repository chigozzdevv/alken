'use client';

import { useState } from 'react';
import { products, templates, shortDate, money } from '@/lib/catalog';
import { dayAt, useRead, request, useAction, type Asset, type Replay } from '@/lib/customer';
import { useWorkspace, Waiting, Feedback } from '../workspace/shell';
import { Plan } from './chart';

type Planner = {
  market: string;
  template: string;
  mechanism: string;
  scores: { hotkey: string; score: string }[];
};
type Slot = {
  mechanism: string;
  private_cutoff: string;
  public_cutoff: string;
  delivery_at: string;
  intervals: number;
};
type Mode = 'private' | 'recurring' | 'public' | 'test';

export function ScheduleForm({ test = false }: { test?: boolean }) {
  const { canEdit } = useWorkspace();
  const [id, setId] = useState(() => new URLSearchParams(location.search).get('asset'));
  const assets = useRead<Asset[]>('assets?limit=100' + (test ? '' : '&status=active'));
  const selected = assets.data?.find((a) => a.id === id);
  const extra = useRead<Asset>(
    id && assets.data && !selected ? 'assets/' + encodeURIComponent(id) : null,
  );
  const asset = id ? (selected ?? extra.data) : assets.data?.[0];
  if (id && assets.data && !asset) return <Waiting error={extra.error} retry={extra.refresh} />;
  if (!test && asset?.status === 'stopped') return <p>This asset is stopped.</p>;
  if (!canEdit) return <p>Only editors and owners can submit schedules.</p>;
  return (
    <>
      <h1>{test ? 'Test a schedule' : 'Request a schedule'}</h1>
      {test && (
        <p>
          Use a completed market day to compare schedules with archived prices. This test creates no jobs
          and sends nothing to miners.
        </p>
      )}
      {!assets.data ? (
        <Waiting error={assets.error} retry={assets.refresh} />
      ) : !asset ? (
        <p>
          <a href="/dashboard/assets/new">Add an asset</a> to start.
        </p>
      ) : (
        <div className="stack">
          <label>
            Asset
            <select value={asset.id} onChange={(e) => setId(e.target.value)}>
              {(extra.data ? [extra.data, ...assets.data] : assets.data).map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name || templates[a.template]} · {a.market.toUpperCase()} · {a.location}
                </option>
              ))}
            </select>
          </label>
          <OperatingDay key={asset.id} asset={asset} test={test} />
        </div>
      )}
    </>
  );
}

function OperatingDay({ asset, test }: { asset: Asset; test: boolean }) {
  const { markets } = useWorkspace();
  const market = markets.find((m) => m.market === asset.market)!;
  const [mode, setMode] = useState<Mode>(test ? 'test' : 'private');
  const [day, setDay] = useState(() => dayAt(market.timezone, test ? -1 : 2));
  const [product, setProduct] = useState(Object.keys(market.interval_minutes)[0]);
  const [report, setReport] = useState<Replay>();
  const action = useAction();
  const calendar = useRead<Slot[]>(day ? 'markets/' + asset.market + '/calendar/' + day : null);
  const slot = calendar.data?.find((row) => row.mechanism === product);
  const cutoff = mode === 'public' ? slot?.public_cutoff : slot?.private_cutoff;
  const planners = useRead<Planner[]>(test || mode === 'public' ? null : 'planners');
  const group = planners.data?.find(
    (p) => p.market === asset.market && p.template === asset.template && p.mechanism === product,
  );
  const isLoad = asset.template === 'consumer';
  const state = isLoad ? 'start_load_mw' : 'start_energy_mwh';
  const recurring = mode === 'recurring';
  async function submit(form: FormData) {
    const inputs = { state_basis: form.get('basis') || 'expected', [state]: form.get(state) };
    if (test) {
      const { market, template, location, asset: equipment } = asset;
      const spec = { market, template, location, asset: equipment };
      const text = String(form.get('usual') || '').trim();
      let usual;
      if (isLoad && text) {
        const values = text.split(/[,\s]+/);
        if (values.length !== slot?.intervals || values.some((v) => !/^\d+(\.\d{1,3})?$/.test(v)))
          throw new Error('Enter one MW reading per interval, with up to three decimals.');
        usual = { load_mw: values.map((v) => Number(v).toFixed(3)) };
      }
      setReport(
        await request<Replay>('replay/assets', 'POST', { day, mechanism: product, spec, inputs, usual }),
      );
      return;
    }
    const base = 'assets/' + asset.id + '/';
    const access =
      mode === 'public'
        ? { visibility: 'public', consent: 'publish-equipment-starting-state-submissions-and-scores' }
        : { authorized_planners: form.getAll('planner') };
    if (recurring) {
      await request(base + 'recurrences/' + product, 'PUT', {
        start: day,
        end: form.get('end') || undefined,
        weekdays: form.getAll('weekday').map(Number),
        inputs: { ...inputs, ...access },
      });
      location.assign('/dashboard/schedules');
    } else {
      const result = await request<{ job: string }>(base + 'inputs/' + day + '/' + product, 'PUT', {
        ...inputs,
        ...access,
      });
      location.assign('/dashboard/schedules/' + result.job);
    }
  }
  return (
    <>
      <form
        className="panel stack"
        onChange={() => setReport(undefined)}
        onSubmit={(e) => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          void action.run(() => submit(form));
        }}
      >
        <fieldset disabled={action.busy} className="stack">
          {!test && (
            <label>
              Participation
              <select value={mode} onChange={(e) => setMode(e.target.value as Mode)}>
                <option value="private">Private · One day</option>
                <option value="recurring">Private · Recurring</option>
                <option value="public">Public competition · One day</option>
              </select>
            </label>
          )}
          <div className="fields">
            <label>
              {recurring ? 'First day' : 'Operating day'} · {market.timezone}
              <input type="date" required value={day} onChange={(e) => setDay(e.target.value)} />
            </label>
            <label>
              Product
              <select value={product} onChange={(e) => setProduct(e.target.value)}>
                {Object.keys(market.interval_minutes).map((p) => (
                  <option key={p} value={p}>
                    {products[p]}
                  </option>
                ))}
              </select>
            </label>
            {!recurring && (
              <label>
                Starting state
                <select name="basis">
                  <option value="expected">Expected</option>
                  <option value="measured">Measured</option>
                </select>
              </label>
            )}
            <label>
              {isLoad ? 'Starting load (MW)' : 'Starting battery energy (MWh)'}
              <input type="number" min="0" step="any" name={state} required />
            </label>
            {recurring && (
              <label>
                Last day (optional)
                <input type="date" name="end" min={day} />
              </label>
            )}
          </div>
          {calendar.error && <p role="alert">{calendar.error}</p>}
          {test && isLoad && (
            <label>
              Usual load in MW (optional)
              <textarea name="usual" rows={3} />
              <small>
                Paste {slot?.intervals} values separated by commas or spaces. Omit readings to use the
                historical comparison.
              </small>
            </label>
          )}
          {recurring && (
            <>
              <p>
                Use this expected state on the selected days. A new rule replaces the current one for
                this asset and product. Manual inputs take priority.
              </p>
              <div className="actions">
                {['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((day, i) => (
                  <label className="check" key={day}>
                    <input type="checkbox" name="weekday" value={i + 1} defaultChecked />
                    {day}
                  </label>
                ))}
              </div>
            </>
          )}
          {!test && cutoff && slot && (
            <p>
              Input cutoff {shortDate(cutoff)} · Delivery {shortDate(slot.delivery_at)}
            </p>
          )}
          {mode === 'public' ? (
            <label key={day + product} className="check warning">
              <input type="checkbox" required />I consent to publishing this equipment, starting state,
              submissions and scores for this day.
            </label>
          ) : (
            !test && (
              <div className="stack">
                <h3>Authorized planners</h3>
                {planners.error && <p role="alert">{planners.error}</p>}
                {group?.scores.map((s) => (
                  <label className="check" key={s.hotkey}>
                    <input type="checkbox" name="planner" value={s.hotkey} />
                    {s.hotkey} · Score {s.score}
                  </label>
                ))}
                {!group && planners.data && <p>No eligible planners are available for this product.</p>}
                <p>
                  With no authorized planner, Alken can only issue a fallback if sufficient market
                  history is available.
                </p>
              </div>
            )
          )}
          <Feedback state={action} />
          <div className="actions">
            <button className="btn" disabled={!slot || action.busy}>
              {action.busy
                ? 'Processing…'
                : test
                  ? 'Run replay'
                  : recurring
                    ? 'Save recurring schedule'
                    : mode === 'public'
                      ? 'Enter public competition'
                      : 'Request private schedule'}
            </button>
          </div>
        </fieldset>
      </form>
      {report && (
        <section className="panel stack">
          <h2>Modeled outcome · {day}</h2>
          <div className="numbers">
            <div>
              Planned profit<b>{money(report.result.profit, report.currency)}</b>
            </div>
            <div>
              Comparison profit<b>{money(report.comparison.profit, report.currency)}</b>
            </div>
            <div>
              Difference
              <b>
                {money(Number(report.result.profit) - Number(report.comparison.profit), report.currency)}
              </b>
            </div>
          </div>
          <Plan plan={report.plan} minutes={report.interval_minutes} />
          <details>
            <summary>Comparison schedule</summary>
            <Plan plan={report.comparison_plan} minutes={report.interval_minutes} />
          </details>
          <small>Price revision {report.source_manifest.price.digest}</small>
        </section>
      )}
    </>
  );
}
