import { useEffect, useRef } from 'react';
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

function startingPoint(inputs: StartingInputs, currency: string, publish = false) {
  const value =
    inputs.start_load_mw != null ? inputs.start_load_mw + ' MW' : inputs.start_energy_mwh + ' MWh';
  return [
    value + ' ' + inputs.state_basis,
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
        <h2 id="review-title">{publish ? 'Review public entry' : 'Review private schedule'}</h2>
        <div>
          <b>
            {asset.name || templates[asset.template]} · {products[product]}
          </b>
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
        <div>
          <b>{repeat ? ruleLabel(repeat) : operatingDate(day)}</b>
          <p>{startingPoint(inputs, currency, publish)}</p>
          {inputs.contracted_mwh && <p>Includes a private contract position.</p>}
          {!!inputs.authorized_planners?.length && (
            <p>
              Approved planners · {inputs.authorized_planners.map((p) => p.slice(-6)).join(', ')}
            </p>
          )}
          {inputs.planner_selection && (
            <p>Alken will choose from the planners approved at each deadline.</p>
          )}
          {draft.deadline && <p>Input deadline · {draft.deadline}</p>}
        </div>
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
        <div className="actions">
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
