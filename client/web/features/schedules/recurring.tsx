'use client';

import Link from 'next/link';
import { useState } from 'react';
import { operatingDate, products } from '@/lib/catalog';
import { request, useAction, useRead, type Rule } from '@/lib/customer';
import { Feedback, useWorkspace, Waiting } from '../workspace/shell';
import type { Policy } from './planner-selection';
import styles from './request.module.css';

export type StartingInputs = Policy & {
  start_energy_mwh?: number | string;
  start_load_mw?: number | string;
  target_energy_mwh?: number | string;
  state_basis: 'expected' | 'measured';
};

export type SavedRule = Rule & {
  asset_name: string;
  revision: string;
  paused?: boolean;
  expired: boolean;
  next_days: string[];
  overrides: string[];
  inputs?: StartingInputs;
};

const weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

export function ruleLabel(rule: Pick<Rule, 'weekdays' | 'start' | 'end'>) {
  const days =
    rule.weekdays.length === 7 ? 'Daily' : rule.weekdays.map((n) => weekdays[n - 1]).join(', ');
  return (
    days + ' from ' + operatingDate(rule.start) + (rule.end ? ' to ' + operatingDate(rule.end) : '')
  );
}

export function Frequency({ day, rule }: { day: string; rule?: SavedRule }) {
  const [end, setEnd] = useState(rule?.end ?? '');
  const [days, setDays] = useState(rule?.weekdays ?? [1, 2, 3, 4, 5, 6, 7]);
  const next: string[] = [];
  if (day) {
    const cursor = new Date(day + 'T00:00:00Z');
    for (let i = 0; i < 21 && next.length < 3; i++) {
      const date = cursor.toISOString().slice(0, 10);
      if (end && date > end) break;
      if (days.includes(cursor.getUTCDay() || 7)) next.push(operatingDate(date));
      cursor.setUTCDate(cursor.getUTCDate() + 1);
    }
  }
  return (
    <>
      <label>
        Last day (optional)
        <input
          type="date"
          name="end"
          min={day}
          value={end}
          onChange={(e) => setEnd(e.target.value)}
        />
      </label>
      <fieldset className={styles.weekdays}>
        <legend>Repeat on</legend>
        <div>
          {weekdays.map((label, i) => (
            <label key={label}>
              <input
                type="checkbox"
                name="weekday"
                value={i + 1}
                checked={days.includes(i + 1)}
                onChange={(e) =>
                  setDays(e.target.checked ? [...days, i + 1] : days.filter((d) => d !== i + 1))
                }
              />
              <span>{label}</span>
            </label>
          ))}
        </div>
        {next.length ? (
          <p aria-live="polite">Next · {next.join(' · ')}</p>
        ) : (
          <p role="alert">Choose a weekday that occurs within this date range.</p>
        )}
        <input type="hidden" name="first_match" value={next[0] || ''} />
      </fieldset>
    </>
  );
}

type Change = 'Pause' | 'Resume' | 'Remove';

export function Recurring({ onChange }: { onChange: () => void }) {
  const { data, error, refresh } = useRead<SavedRule[]>('recurrences');
  const action = useAction();
  const { canEdit } = useWorkspace();

  const [pending, setPending] = useState<{ rule: SavedRule; operation: Change }>();

  function change(rule: SavedRule, operation: Change) {
    void action.run(async () => {
      const path = 'assets/' + rule.asset + '/recurrences/' + rule.mechanism;
      if (operation === 'Remove')
        await request(path + '?revision=' + encodeURIComponent(rule.revision), 'DELETE');
      else
        await request(path, 'PUT', {
          paused: operation === 'Pause',
          expected_revision: rule.revision,
        });
      setPending(undefined);
      refresh();
      onChange();
    });
  }

  if (!data) return <Waiting error={error} retry={refresh} />;
  if (!data.length) return null;
  return (
    <section className="panel stack">
      <h2>Recurring schedules</h2>
      {data.map((rule) => (
        <div key={rule.asset + rule.mechanism} className="row">
          <div>
            <a href={'/dashboard/assets/' + rule.asset}>
              <b>
                {rule.asset_name} · {products[rule.mechanism]}
              </b>
            </a>
            <p>{ruleLabel(rule)}</p>
            <p>
              {rule.paused
                ? 'Paused'
                : rule.expired
                  ? 'Ended'
                  : rule.next_days.length
                    ? 'Next · ' + rule.next_days.map(operatingDate).join(' · ')
                    : 'Upcoming dates already have one-day requests.'}
            </p>
            {!!rule.overrides.length && (
              <small>One-day requests · {rule.overrides.map(operatingDate).join(' · ')}</small>
            )}
          </div>
          {canEdit &&
            (pending?.rule === rule ? (
              <div>
                <p>
                  {pending.operation} this rule for {rule.asset_name}? This cancels upcoming
                  automatic requests that haven’t reached their deadlines.
                </p>
                <div className="actions">
                  <button
                    className="btn secondary"
                    disabled={action.busy}
                    onClick={() => setPending(undefined)}
                  >
                    Cancel
                  </button>
                  <button
                    className="text danger"
                    disabled={action.busy}
                    onClick={() => change(rule, pending.operation)}
                  >
                    Confirm {pending.operation.toLowerCase()}
                  </button>
                </div>
              </div>
            ) : (
              <div className="actions">
                <Link
                  className="text"
                  href={
                    '/dashboard/schedules/new?asset=' + rule.asset + '&recurring=' + rule.mechanism
                  }
                >
                  Edit
                </Link>
                {!rule.expired && (
                  <button
                    className="text"
                    disabled={action.busy}
                    onClick={() =>
                      rule.paused
                        ? change(rule, 'Resume')
                        : setPending({ rule, operation: 'Pause' })
                    }
                  >
                    {rule.paused ? 'Resume' : 'Pause'}
                  </button>
                )}
                <button
                  className="text danger"
                  disabled={action.busy}
                  onClick={() => setPending({ rule, operation: 'Remove' })}
                >
                  Remove rule
                </button>
              </div>
            ))}
        </div>
      ))}
      <Feedback state={action} />
    </section>
  );
}
