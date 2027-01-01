import { useEffect, useRef } from 'react';
import { LockKeyhole, Radio } from 'lucide-react';
import { marketName, money, operatingDate, products, templates } from '@/lib/catalog';
import { request, useAction, type Asset, type Rule } from '@/lib/customer';
import { Feedback } from '../workspace/shell';
import { planningLabel } from './planner-selection';
import { ruleLabel, type SavedRule, type StartingInputs } from './recurring';
import styles from './review.module.css';

export type Previous = {
  job: string;
  revision: string;
  visibility: 'private' | 'public';
  recurring: boolean;
  has_contract: boolean;
  inputs: StartingInputs;
};

type Recurrence = Pick<Rule, 'weekdays' | 'start' | 'end'>;

export type Draft = {
  inputs: StartingInputs & { contracted_mwh?: string[] };
  previous?: Previous;
  rule?: SavedRule;
  repeat?: Recurrence;
  publish: boolean;
  product: string;
  day: string;
  deadline?: string;
};

function startingValue(inputs: StartingInputs) {
  return inputs.start_load_mw != null
    ? inputs.start_load_mw + ' MW'
    : inputs.start_energy_mwh + ' MWh';
}

function startingPoint(inputs: StartingInputs, currency: string, publish = false) {
  return [
    startingValue(inputs) + ' ' + inputs.state_basis,
    inputs.target_energy_mwh != null && inputs.target_energy_mwh + ' MWh per day',
    publish ? 'Public' : planningLabel(inputs),
    inputs.risk_preference,
    inputs.max_loss_per_mw != null &&
      'Historical loss limit ' + money(inputs.max_loss_per_mw, currency) + '/MW',
  ]
    .filter(Boolean)
    .join(' · ');
}

export function ScheduleReview({
  asset,
  currency,
  draft,
  close,
}: {
  asset: Asset;
  currency: string;
  draft: Draft;
  close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const action = useAction();
  const { day, product, inputs, previous, rule, repeat, publish } = draft;
  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    return () => node.close();
  }, []);

  async function save() {
    const base = 'assets/' + asset.id + '/';
    const guard = {
      expected_revision: rule?.revision ?? previous?.revision,
      asset_revision: asset.revision,
    };
    if (repeat) {
      await request(base + 'recurrences/' + product, 'PUT', { ...guard, ...repeat, inputs });
      location.assign('/dashboard/schedules');
    } else {
      const result = await request<{ job: string }>(base + 'inputs/' + day + '/' + product, 'PUT', {
        ...guard,
        ...inputs,
        ...(publish && {
          visibility: 'public',
          consent: 'publish-equipment-starting-state-submissions-and-scores',
        }),
      });
      location.assign('/dashboard/schedules/' + result.job);
    }
  }

  const label = publish
    ? 'Enter public competition'
    : repeat
      ? rule?.paused
        ? 'Save and resume'
        : rule
          ? 'Replace recurring schedule'
          : 'Save recurring schedule'
      : previous
        ? 'Replace schedule'
        : 'Request private schedule';

  return (
    <dialog
      ref={dialog}
      className={styles.review}
      aria-labelledby="review-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!action.busy) close();
      }}
    >
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          void action.run(save);
        }}
      >
        <h2 id="review-title">
          {publish ? <Radio size={18} aria-hidden /> : <LockKeyhole size={17} aria-hidden />}
          {publish ? 'Review public entry' : 'Review private schedule'}
        </h2>
        <div className={styles.asset}>
          <b>{asset.name || templates[asset.template]}</b>
          <p>
            {marketName(asset.market)} · {asset.location}
          </p>
        </div>
        {rule && (
          <div>
            <b>Current rule{rule.paused && ' · Paused'}</b>
            <p>{ruleLabel(rule)}</p>
            {rule.inputs && <p>{startingPoint(rule.inputs, currency)}</p>}
          </div>
        )}
        {previous && (
          <div>
            <b>
              Replacing{' '}
              {previous.recurring
                ? 'one recurring date'
                : 'your ' + previous.visibility + ' request'}
            </b>
            <p>{startingPoint(previous.inputs, currency, previous.visibility === 'public')}</p>
            {previous.recurring && <p>The rule continues on other dates.</p>}
          </div>
        )}
        <dl className={styles.values}>
          <div>
            <dt>{repeat ? 'Repeats' : 'Operating day'}</dt>
            <dd>{repeat ? ruleLabel(repeat) : operatingDate(day)}</dd>
          </div>
          <div>
            <dt>Product</dt>
            <dd>{products[product]}</dd>
          </div>
          <div>
            <dt>{inputs.start_load_mw != null ? 'Starting load' : 'Starting energy'}</dt>
            <dd>
              {startingValue(inputs)} · {inputs.state_basis}
            </dd>
          </div>
          {inputs.target_energy_mwh != null && (
            <div>
              <dt>Daily energy target</dt>
              <dd>{inputs.target_energy_mwh} MWh</dd>
            </div>
          )}
          {!publish && (
            <div>
              <dt>Planning</dt>
              <dd>{planningLabel(inputs)}</dd>
            </div>
          )}
          {!!inputs.authorized_planners?.length && (
            <div>
              <dt>Selected planners</dt>
              <dd>{inputs.authorized_planners.map((p) => p.slice(-6)).join(', ')}</dd>
            </div>
          )}
          {inputs.risk_preference && (
            <div>
              <dt>Risk preference</dt>
              <dd>{inputs.risk_preference}</dd>
            </div>
          )}
          {inputs.max_loss_per_mw != null && (
            <div>
              <dt>Historical loss limit</dt>
              <dd>{money(inputs.max_loss_per_mw, currency)}/MW</dd>
            </div>
          )}
          {inputs.contracted_mwh && (
            <div>
              <dt>Private contract</dt>
              <dd>Included</dd>
            </div>
          )}
          {draft.deadline && (
            <div>
              <dt>Submit by</dt>
              <dd>{draft.deadline}</dd>
            </div>
          )}
        </dl>
        {inputs.planner_selection && (
          <p>Alken chooses one eligible planner from your approved list at each deadline.</p>
        )}
        {repeat && (
          <p>
            {rule && 'This replaces future automatic requests before their deadlines. '}One-day
            requests and committed schedules stay in place.
          </p>
        )}
        {publish && (
          <label className="check warning">
            <input type="checkbox" required />I consent to publishing this equipment, starting
            state, submissions and scores for this day. Published data cannot be withdrawn.
          </label>
        )}
        <Feedback state={action} />
        {action.error && (
          <button className="text" type="button" onClick={() => location.reload()}>
            Reload latest details
          </button>
        )}
        <div className={styles.buttons}>
          <button className="btn" disabled={action.busy}>
            {action.busy ? 'Saving…' : label}
          </button>
          <button className="btn secondary" type="button" disabled={action.busy} onClick={close}>
            Back to edit
          </button>
        </div>
      </form>
    </dialog>
  );
}
