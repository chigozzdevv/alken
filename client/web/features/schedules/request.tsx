'use client';

import { Suspense, useEffect, useState, type ReactNode } from 'react';
import { AssetDialogLink } from '@/features/assets/asset-navigation';
import { useSearchParams } from 'next/navigation';
import { CalendarClock, Clock3 } from 'lucide-react';
import {
  marketName,
  marketTime,
  marketZone,
  operatingDate,
  products,
  templates,
} from '@/lib/catalog';
import { dayAt, useRead, request, useAction, type Asset } from '@/lib/customer';
import { useWorkspace, Waiting, Feedback } from '../workspace/shell';
import { PlannerSelection, privateAccess } from './planner-selection';
import { Frequency, ruleLabel, type SavedRule, type StartingInputs } from './recurring';
import { ContractFields, contractInputs, readings, ReplayResult, type Comparison } from './replay';
import { ScheduleReview, type Draft, type Previous } from './request-review';
import styles from './request.module.css';

type Slot = {
  mechanism: string;
  private_cutoff: string;
  public_cutoff: string;
  delivery_at: string;
  intervals: number;
};
type Preview = { public_available: boolean; current: Previous | null };
type Mode = 'private' | 'recurring' | 'public' | 'test';

export function ScheduleForm({ test = false }: { test?: boolean }) {
  return (
    <Suspense fallback={<p>Loading schedule…</p>}>
      <ScheduleRoute test={test} />
    </Suspense>
  );
}

function ScheduleRoute({ test }: { test: boolean }) {
  const query = useSearchParams();
  return <Request key={query.toString()} query={query} test={test} />;
}

function Request({ query, test }: { query: URLSearchParams; test: boolean }) {
  const { canEdit } = useWorkspace();
  const [id, setId] = useState(query.get('asset'));
  const assets = useRead<Omit<Asset, 'asset'>[]>(canEdit ? 'assets/options' : null);
  const choices = assets.data?.filter((a) => test || a.status === 'active') ?? [];
  const selected = id || choices[0]?.id;
  const details = useRead<Asset>(
    canEdit && selected ? 'assets/' + encodeURIComponent(selected) : null,
  );
  const asset = details.data;
  if (!canEdit) return <p>Only editors and owners can submit schedules.</p>;
  if (!test && asset?.status === 'stopped')
    return (
      <div className="actions">
        <p>Resume this asset before requesting a schedule.</p>
        <a className="btn" href={'/dashboard/assets/' + asset.id}>
          View asset
        </a>
      </div>
    );
  const picker = (
    <label>
      <span className={styles.assetLabel}>
        Asset
        {asset && <small>{marketName(asset.market)}</small>}
      </span>
      <select aria-label="Asset" value={selected} onChange={(e) => setId(e.target.value)}>
        {choices.map((a) => (
          <option key={a.id} value={a.id}>
            {a.name || templates[a.template]}
            {choices.length > 1 && ' · ' + marketName(a.market)}
          </option>
        ))}
      </select>
    </label>
  );
  return (
    <>
      <h1>{test ? 'Test a schedule' : 'Request a schedule'}</h1>
      {test && <p>Use published prices without creating a live request.</p>}
      {!assets.data ? (
        <Waiting error={assets.error} retry={assets.refresh} />
      ) : !selected ? (
        <div className="actions">
          <AssetDialogLink
            className="btn"
            href={'/dashboard/assets/new?from=' + (test ? 'replay' : 'request')}
          >
            Add asset
          </AssetDialogLink>
          {assets.data.length > 0 && (
            <a className="text" href="/dashboard/assets">
              View assets
            </a>
          )}
        </div>
      ) : asset ? (
        <OperatingDay key={asset.id} asset={asset} test={test} query={query} picker={picker} />
      ) : (
        <div className="stack">
          {picker}
          <Waiting error={details.error} retry={details.refresh} />
        </div>
      )}
    </>
  );
}

function timeLeft(until: string, now: number) {
  const minutes = Math.max(0, Math.ceil((Date.parse(until) - now) / 60000));
  return (minutes >= 60 ? Math.floor(minutes / 60) + 'h ' : '') + (minutes % 60) + 'm left';
}

function useClock() {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const refresh = () => setNow(Date.now());
    const timer = setInterval(refresh, 30000);
    window.addEventListener('focus', refresh);
    return () => {
      clearInterval(timer);
      window.removeEventListener('focus', refresh);
    };
  }, []);
  return now;
}

function OperatingDay({
  asset,
  test,
  query,
  picker,
}: {
  asset: Asset;
  test: boolean;
  query: URLSearchParams;
  picker: ReactNode;
}) {
  const { user, markets } = useWorkspace();
  const market = markets.find((m) => m.market === asset.market)!;
  const zone = market.timezone;
  const local = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const options = Object.keys(market.interval_minutes);
  const edit = query.get('asset') === asset.id;
  const requested = edit ? (query.get('recurring') ?? query.get('product')) : null;
  const initial = requested && options.includes(requested) ? requested : options[0];
  const initialDay = edit ? query.get('day') : null;
  const [mode, setMode] = useState<Mode>(
    test ? 'test' : edit && query.has('recurring') ? 'recurring' : 'private',
  );
  const [product, setProduct] = useState(initial);
  const [selectedDay, chooseDay] = useState<string | null>(
    initialDay && /^\d{4}-\d{2}-\d{2}$/.test(initialDay) ? initialDay : null,
  );
  const [report, setReport] = useState<Comparison>();
  const [draft, setDraft] = useState<Draft>();
  const action = useAction();
  const now = useClock();
  const base = 'assets/' + asset.id + '/';
  const calendarPath = 'markets/' + asset.market + '/calendar/';
  const publish = mode === 'public';
  const recurring = mode === 'recurring';
  const rules = useRead<SavedRule[]>(recurring ? 'recurrences' : null);
  const rule = rules.data?.find((r) => r.asset === asset.id && r.mechanism === product);
  const latest = useRead<{ day: string | null }>(test ? base + 'replay-day/' + product : null);
  const tomorrow = dayAt('UTC', 1);
  const upcoming = useRead<Slot[]>(test ? null : calendarPath + tomorrow);
  const reference = upcoming.data?.find((row) => row.mechanism === product);
  const offset =
    (reference && Date.parse(reference.private_cutoff) > now ? 1 : 2) + (publish ? 1 : 0);
  const first = reference ? dayAt('UTC', offset) : '';
  const eligible = rule && rule.start > first ? rule.start : first;
  const day =
    selectedDay ??
    (test ? (latest.data?.day ?? (latest.data || latest.error ? dayAt(zone, -1) : '')) : eligible);
  useEffect(() => {
    if (selectedDay == null && day && (!recurring || rules.data)) chooseDay(day);
  }, [day, selectedDay, recurring, rules.data]);
  const calendar = useRead<Slot[]>(
    day && day !== tomorrow && /^\d{4}-\d{2}-\d{2}$/.test(day) ? calendarPath + day : null,
  );
  const chosen = !test && day === tomorrow ? upcoming : calendar;
  const slot = chosen.data?.find((row) => row.mechanism === product);
  const preview = useRead<Preview>(
    !test && !recurring && slot ? base + 'inputs/' + day + '/' + product : null,
  );
  const previous = preview.data?.current ?? undefined;
  const prior = rule?.inputs ?? previous?.inputs;
  const cutoff =
    publish || previous?.visibility === 'public' ? slot?.public_cutoff : slot?.private_cutoff;
  const isLoad = asset.template === 'consumer';
  const state = isLoad ? 'start_load_mw' : 'start_energy_mwh';
  const equipment = (asset.template === 'producer' ? asset.asset.battery : asset.asset) as Record<
    string,
    unknown
  >;
  const min = isLoad ? Number(equipment.min_mw) : 0;
  const max = Number(isLoad ? equipment.max_mw : equipment.energy_mwh);
  const owner = user.role === 'owner';
  const locked = !owner && previous?.visibility === 'public';
  const expired = !test && cutoff && Date.parse(cutoff) <= now;
  const waiting =
    !test && !upcoming.data
      ? upcoming
      : recurring && !rules.data
        ? rules
        : day && !slot
          ? chosen
          : !test && !recurring && day && !preview.data
            ? preview
            : null;

  function switchMode(value: Mode) {
    chooseDay(value === 'public' && day >= dayAt('UTC', offset + 1) ? day : null);
    setMode(value);
  }

  async function submit(form: FormData) {
    if (!slot || waiting || locked) throw new Error('Check the selected day and try again.');
    const inputs: StartingInputs = {
      state_basis: form.get('basis') === 'measured' ? 'measured' : 'expected',
      [state]: String(form.get(state)),
      ...contractInputs(form, slot.intervals),
    };
    const target = form.get('target_energy_mwh');
    if (isLoad && !publish && target) inputs.target_energy_mwh = String(target);
    if (test) {
      const { market, template, location, asset: equipment } = asset;
      const spec = { market, template, location, asset: equipment };
      const text = String(form.get('usual') || '').trim();
      let usual;
      if (isLoad && text) {
        const values = readings(text, slot.intervals, 'your usual load');
        if (values.some((v) => !/^\d+(\.\d{1,3})?$/.test(v)))
          throw new Error('Use nonnegative MW readings with up to three decimals.');
        usual = { load_mw: values.map((v) => Number(v).toFixed(3)) };
      }
      setReport(
        await request<Comparison>('replay/assets', 'POST', {
          day,
          mechanism: product,
          spec,
          inputs,
          usual,
        }),
      );
      return;
    }
    if (!cutoff || Date.parse(cutoff) <= Date.now())
      throw new Error('This deadline has passed. Choose a later date.');
    if (recurring && !form.get('first_match'))
      throw new Error('Choose a weekday within this date range.');
    if (publish && (!owner || !preview.data?.public_available))
      throw new Error('Public entry is unavailable.');
    setDraft({
      inputs: publish ? inputs : { ...inputs, ...privateAccess(form) },
      previous,
      rule,
      day,
      product,
      publish,
      deadline: recurring ? undefined : marketTime(cutoff, local),
      repeat: recurring
        ? {
            start: day,
            end: String(form.get('end') || '') || undefined,
            weekdays: form.getAll('weekday').map(Number),
          }
        : undefined,
    });
  }

  function submitButton(disabled = false) {
    return (
      <>
        <Feedback state={action} />
        <div className={styles.submit}>
          <button className="btn" disabled={disabled || !slot || action.busy}>
            {action.busy
              ? 'Processing…'
              : test
                ? 'Run replay'
                : publish
                  ? 'Review public entry'
                  : 'Review schedule'}
          </button>
        </div>
      </>
    );
  }

  return (
    <>
      <form
        className={styles.request}
        onChange={() => setReport(undefined)}
        onSubmit={(e) => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          void action.run(() => submit(form));
        }}
      >
        <fieldset disabled={action.busy} className={styles.columns}>
          <section className={'panel stack ' + styles.inputs}>
            {publish && (
              <div>
                <h2>Public competition</h2>
                <p>
                  This publishes your equipment, starting state, submissions and scores for this
                  day.
                </p>
                <button type="button" className="text" onClick={() => switchMode('private')}>
                  Back to private scheduling
                </button>
              </div>
            )}
            <div className={styles.selection}>
              {picker}
              {!test && !publish && (
                <label>
                  Participation
                  <select value={mode} onChange={(e) => switchMode(e.target.value as Mode)}>
                    <option value="private">Private · One day</option>
                    <option value="recurring">Private · Recurring</option>
                  </select>
                </label>
              )}
              <label>
                Product
                <select
                  value={product}
                  onChange={(e) => {
                    setProduct(e.target.value);
                    chooseDay(null);
                  }}
                >
                  {options.map((p) => (
                    <option key={p} value={p}>
                      {products[p]}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                {recurring ? 'First day' : 'Operating day'} · {marketZone(zone, day)}
                <input
                  type="date"
                  required
                  min={test ? undefined : first}
                  max={test ? dayAt(zone, -1) : undefined}
                  value={day}
                  onChange={(e) => chooseDay(e.target.value)}
                />
              </label>
            </div>

            {test && latest.data?.day && (
              <p>Latest available test day · {operatingDate(latest.data.day)}</p>
            )}
            {test && latest.data?.day === null && (
              <p>No day has enough price history for this test yet.</p>
            )}
            {test && latest.error && (
              <p>Could not check the latest archived day. Choose a completed day to try.</p>
            )}
            {waiting ? (
              <Waiting error={waiting.error} retry={waiting.refresh} />
            ) : !day ? (
              <p>Choose an operating day.</p>
            ) : expired || locked ? (
              <div>
                <p role="alert">
                  {locked
                    ? 'Only the organization owner can replace this public entry.'
                    : 'This deadline has passed.'}
                </p>
                <button
                  type="button"
                  className="text"
                  onClick={() => chooseDay(day === first ? dayAt('UTC', offset + 1) : first)}
                >
                  Choose another day
                </button>
                {day < dayAt(zone, 0) && (
                  <p>
                    <a
                      href={
                        '/dashboard/replay?asset=' +
                        asset.id +
                        '&product=' +
                        product +
                        '&day=' +
                        day
                      }
                    >
                      Test a schedule for this day
                    </a>
                  </p>
                )}
              </div>
            ) : (
              slot && (
                <div
                  className={'stack ' + styles.start}
                  key={[product, mode, previous?.revision, rule?.revision].join(':')}
                >
                  {previous && (
                    <p>
                      This day already has a{' '}
                      {previous.recurring ? 'recurring' : previous.visibility} request.{' '}
                      <a href={'/dashboard/schedules/' + previous.job}>View schedule</a>
                    </p>
                  )}
                  {rule && (
                    <p>
                      Current rule · {ruleLabel(rule)}
                      {rule.paused && ' · Paused'}
                    </p>
                  )}
                  <div className="fields">
                    {!recurring && (
                      <label>
                        Starting state
                        <select name="basis" defaultValue={prior?.state_basis ?? 'expected'}>
                          <option value="expected">Expected</option>
                          <option value="measured">Measured</option>
                        </select>
                      </label>
                    )}
                    <label>
                      {isLoad ? 'Starting load (MW)' : 'Starting battery energy (MWh)'}
                      <input
                        type="number"
                        min={min}
                        max={max}
                        step="any"
                        name={state}
                        defaultValue={prior?.[state]}
                        required
                      />
                      <small>
                        {min}–{max} {isLoad ? 'MW' : 'MWh'}
                        {recurring && ' each day'}
                      </small>
                    </label>
                    {isLoad && !publish && (
                      <label>
                        Daily energy target (MWh, optional)
                        <input
                          type="number"
                          min={Number(equipment.min_energy_mwh)}
                          step="any"
                          name="target_energy_mwh"
                          defaultValue={prior?.target_energy_mwh}
                        />
                        <small>
                          Keep daily usage fixed and shift it to cheaper hours. Leave blank to
                          allow extra usage.
                        </small>
                      </label>
                    )}
                    {recurring && <Frequency day={day} rule={rule} />}
                  </div>
                  {test && isLoad && (
                    <label>
                      Usual load in MW (optional)
                      <textarea name="usual" rows={3} />
                      <small>
                        Paste {slot.intervals} values separated by commas or spaces. Leave empty to
                        compare with a historical forecast.
                      </small>
                    </label>
                  )}
                  {asset.market === 'gb' &&
                    (!publish && !recurring ? (
                      <ContractFields count={slot.intervals} required={previous?.has_contract} />
                    ) : (
                      <p>Results assume zero contracted energy and use imbalance prices.</p>
                    ))}
                  {test && submitButton(latest.data?.day === null)}
                </div>
              )
            )}
          </section>
          {!test && !waiting && day && !expired && !locked && slot && (
            <section className={'panel stack ' + styles.plan}>
              {!recurring && cutoff && (
                <div className={styles.timing}>
                  <dl>
                    <div>
                      <dt>
                        <Clock3 size={15} aria-hidden />
                        Submit by
                      </dt>
                      <dd>
                        <time dateTime={cutoff}>{marketTime(cutoff, local)}</time>
                      </dd>
                    </div>
                    <div>
                      <dt>
                        <CalendarClock size={15} aria-hidden />
                        Plan expected
                      </dt>
                      <dd>
                        <time dateTime={slot.delivery_at}>
                          {marketTime(slot.delivery_at, local)}
                        </time>
                      </dd>
                    </div>
                  </dl>
                  <small>Your local time · {timeLeft(cutoff, now)}</small>
                </div>
              )}
              {publish ? (
                !preview.data?.public_available || previous?.has_contract ? (
                  <p role="alert">Public entry is unavailable for this request.</p>
                ) : (
                  submitButton()
                )
              ) : (
                <PlannerSelection
                  key={[product, mode, day, previous?.revision, rule?.revision].join(':')}
                  asset={asset}
                  product={product}
                  currency={market.currency}
                  initial={previous?.visibility === 'public' ? undefined : prior}
                >
                  {submitButton}
                </PlannerSelection>
              )}
            </section>
          )}
        </fieldset>
      </form>
      {owner && mode === 'private' && preview.data?.public_available && !previous?.has_contract && (
        <details>
          <summary>Public competition</summary>
          <p>
            Publish this asset for one day of open evaluation. Private planner settings won’t apply.
          </p>
          <button type="button" className="text" onClick={() => switchMode('public')}>
            Prepare public entry
          </button>
        </details>
      )}
      {draft && (
        <ScheduleReview
          draft={draft}
          asset={asset}
          currency={market.currency}
          close={() => setDraft(undefined)}
        />
      )}
      {report && <ReplayResult report={report} load={isLoad} zone={zone} />}
    </>
  );
}
