'use client';

import { useState, type ReactNode } from 'react';
import { money } from '@/lib/catalog';
import { request, useAction, useRead, type Asset } from '@/lib/customer';
import { Feedback } from '../workspace/shell';

type Access = { planners: string[] };
type Planner = {
  hotkey: string;
  metrics: { worst_loss_per_mw: string; valid_days: number; valid: number; due: number };
};
type Group = { market: string; template: string; mechanism: string; scores: Planner[] };
type Selection = 'automatic' | 'custom' | 'baseline';

const preferences = {
  conservative: 'Subtract twice the worst loss per MW from past gains.',
  balanced: 'Subtract the worst loss per MW from past gains.',
  aggressive: 'Rank by past gains without an extra deduction for losses.',
};

export type Policy = {
  planner_selection?: 'automatic';
  authorized_planners?: string[];
  risk_preference?: keyof typeof preferences;
  max_loss_per_mw?: number | string;
};

export function planningLabel(policy: Policy) {
  if (policy.planner_selection === 'automatic') return 'Automatic';
  return policy.authorized_planners?.length ? 'Selected planners' : 'Baseline only';
}

export function privateAccess(form: FormData): Policy {
  const selection = form.get('selection');
  if (selection === 'baseline') return { authorized_planners: [] };
  const settings = {
    risk_preference: form.get('risk_preference') as keyof typeof preferences,
    max_loss_per_mw: String(form.get('max_loss_per_mw') || '') || undefined,
  };
  if (selection === 'automatic') return { ...settings, planner_selection: 'automatic' };
  const planners = form.getAll('planner').map(String);
  if (selection !== 'custom' || !planners.length)
    throw new Error('Approve a planner or select baseline only.');
  return { ...settings, authorized_planners: planners };
}

function count(n: number) {
  return n === 1 ? '1 planner' : n + ' planners';
}

function Evidence({ planner, currency }: { planner: Planner; currency: string }) {
  const { hotkey, metrics } = planner;
  return (
    <span>
      <b>Planner · {hotkey.slice(-6)}</b>
      <br />
      <small>
        {metrics.valid_days} days · {metrics.valid}/{metrics.due} valid schedules · Worst loss{' '}
        {money(metrics.worst_loss_per_mw, currency)}/MW
      </small>
    </span>
  );
}

export function PlannerSelection({
  asset,
  product,
  currency,
  initial,
  children,
}: {
  asset: Asset;
  product: string;
  currency: string;
  initial?: Policy;
  children: (disabled: boolean) => ReactNode;
}) {
  const [mode, setMode] = useState<Selection>(
    !initial || initial.planner_selection
      ? 'automatic'
      : initial.authorized_planners?.length
        ? 'custom'
        : 'baseline',
  );
  const [risk, setRisk] = useState<keyof typeof preferences>(
    initial?.risk_preference || 'balanced',
  );
  const [limit, setLimit] = useState(String(initial?.max_loss_per_mw ?? ''));
  const [chosen, setChosen] = useState<string[]>(initial?.authorized_planners ?? []);
  const [updated, setUpdated] = useState<Access>();
  const action = useAction();
  const path = 'assets/' + asset.id + '/planner-access/' + product;
  const pool = useRead<Access>(path);
  const query = new URLSearchParams({ risk_preference: risk });
  if (limit) query.set('max_loss_per_mw', limit);
  const results = useRead<Group[]>(mode === 'baseline' ? null : 'planners?' + query);
  const scores =
    results.data?.find(
      (g) => g.market === asset.market && g.template === asset.template && g.mechanism === product,
    )?.scores ?? [];
  const qualified = scores.map((s) => s.hotkey);
  const saved = (updated ?? pool.data)?.planners ?? [];
  const available = qualified.filter((key) => saved.includes(key)).length;
  const automatic = mode === 'automatic';
  const error = results.error || (automatic ? pool.error : undefined);
  const ready = !!results.data && (!automatic || !!(updated ?? pool.data));
  const different = available !== saved.length || available !== qualified.length;
  const approved = automatic ? saved.length > 0 : chosen.some((key) => qualified.includes(key));
  const blocked = action.busy || (mode !== 'baseline' && (!ready || !approved));

  function retry() {
    setUpdated(undefined);
    pool.refresh();
    results.refresh();
  }

  function changeAccess(keys: string[]) {
    if (
      saved.length &&
      !window.confirm(
        keys.length
          ? 'Replace the approved list for all automatic schedules that have not reached their cutoff?'
          : 'Revoke automatic access for this asset and product? Schedules past their cutoff stay unchanged.',
      )
    )
      return;
    void action.run(async () => {
      const result = keys.length
        ? await request<Access>(path, 'PUT', { planners: keys })
        : await request<Access>(path, 'DELETE');
      setUpdated(result);
      return keys.length ? 'Planner access saved.' : 'Automatic access revoked.';
    });
  }

  return (
    <>
      <fieldset className="stack planner-access" disabled={action.busy}>
        <input type="hidden" name="selection" value={blocked ? '' : mode} />
        <div>
          <b>
            {mode === 'baseline'
              ? 'Baseline schedule'
              : automatic
                ? 'Automatic planning'
                : 'Your selected planners'}
          </b>
          {mode !== 'baseline' && (
            <p>
              At the deadline, one approved planner can receive your operating inputs. If no plan
              arrives, Alken will try to use a schedule based on past prices.
            </p>
          )}
        </div>
        <details>
          <summary>Planning options{mode !== 'baseline' && ' · ' + risk}</summary>
          <div className="stack">
            <div className="fields">
              <label>
                Planner selection
                <select
                  value={mode}
                  onChange={(e) => {
                    setMode(e.target.value as Selection);
                    setChosen([]);
                  }}
                >
                  <option value="automatic">Automatic</option>
                  <option value="custom">Choose planners</option>
                  <option value="baseline">Baseline only</option>
                </select>
              </label>
              {mode !== 'baseline' && (
                <label>
                  Risk preference
                  <select
                    name="risk_preference"
                    value={risk}
                    onChange={(e) => {
                      setRisk(e.target.value as keyof typeof preferences);
                      setChosen([]);
                    }}
                  >
                    <option value="conservative">Conservative</option>
                    <option value="balanced">Balanced</option>
                    <option value="aggressive">Aggressive</option>
                  </select>
                </label>
              )}
            </div>
            {mode !== 'baseline' && (
              <details>
                <summary>Risk settings{limit && ' · ' + money(limit, currency) + '/MW'}</summary>
                <div className="stack">
                  <p>
                    {preferences[risk]} Alken compares similar assets over 14 days. Planners must
                    still beat the baseline without their best day.
                  </p>
                  <label>
                    Maximum historical loss per MW ({currency}, optional)
                    <input
                      type="number"
                      name="max_loss_per_mw"
                      min="0"
                      step="any"
                      value={limit}
                      onChange={(e) => {
                        setLimit(e.target.value);
                        setChosen([]);
                      }}
                    />
                    <small>
                      Excludes planners with a larger loss against baseline. Future losses can
                      exceed this amount.
                    </small>
                  </label>
                </div>
              </details>
            )}
          </div>
        </details>
        {mode === 'baseline' ? (
          <p>
            No planner will receive these inputs. Alken uses historical prices if enough data is
            available.
          </p>
        ) : error ? (
          <div>
            <p role="alert">{error}</p>
            <button type="button" className="text" onClick={retry}>
              Try again
            </button>
          </div>
        ) : !ready ? (
          <p aria-live="polite">Checking available planners…</p>
        ) : automatic ? (
          <div className="planner-list">
            {!qualified.length && !saved.length ? (
              <>
                <p>
                  No planner currently qualifies. You can request a schedule based on past prices
                  instead.
                </p>
                <button type="button" className="text" onClick={() => setMode('baseline')}>
                  Use baseline only
                </button>
              </>
            ) : (
              <p>
                Approval applies to all upcoming automatic schedules for this asset and product,
                including recurring requests. You can revoke it before the deadline.
              </p>
            )}
            {qualified.length > 0 && different && (
              <>
                <details>
                  <summary>Review {count(qualified.length)} for approval</summary>
                  {scores.map((planner) => (
                    <p key={planner.hotkey}>
                      <Evidence planner={planner} currency={currency} />
                      <br />
                      <small>Network address · {planner.hotkey}</small>
                    </p>
                  ))}
                </details>
                <button
                  type="button"
                  className="btn secondary"
                  onClick={() => changeAccess(qualified)}
                >
                  {saved.length ? 'Replace list with ' : 'Approve '}
                  {count(qualified.length)}
                </button>
              </>
            )}
          </div>
        ) : (
          <div className="planner-list">
            <p>
              {scores.length
                ? 'Choose who may receive this request. Alken selects one available planner from your choices.'
                : 'No planners qualify. Adjust the risk settings or select baseline only.'}
            </p>
            {scores.map((planner) => (
              <label className="check" key={planner.hotkey}>
                <input
                  type="checkbox"
                  name="planner"
                  value={planner.hotkey}
                  checked={chosen.includes(planner.hotkey)}
                  onChange={(e) =>
                    setChosen(
                      e.target.checked
                        ? [...chosen, planner.hotkey]
                        : chosen.filter((key) => key !== planner.hotkey),
                    )
                  }
                />
                <Evidence planner={planner} currency={currency} />
              </label>
            ))}
            {!!scores.length && (
              <details>
                <summary>Network addresses</summary>
                {scores.map(({ hotkey }) => (
                  <p key={hotkey}>
                    Planner · {hotkey.slice(-6)} · {hotkey}
                  </p>
                ))}
              </details>
            )}
          </div>
        )}
        {automatic && saved.length > 0 && (
          <div className="planner-list">
            <details>
              <summary>
                {count(saved.length)} approved{ready && ' · ' + available + ' currently eligible'}
              </summary>
              {saved.map((key) => (
                <p key={key}>{key}</p>
              ))}
            </details>
            {ready && !available && (
              <p>
                If no approved planner qualifies at the cutoff, Alken will try to prepare a
                baseline.
              </p>
            )}
            <button type="button" className="text danger" onClick={() => changeAccess([])}>
              Revoke automatic access
            </button>
          </div>
        )}
        {automatic && <Feedback state={action} />}
        {automatic && action.error && (
          <button type="button" className="text" onClick={retry}>
            Refresh planner list
          </button>
        )}
      </fieldset>
      {children(blocked)}
    </>
  );
}
