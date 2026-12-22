'use client';
import { useCallback, useEffect, useState } from 'react';
import type { Kind } from './catalog';

export type Account = {
  display_name: string | null;
  email: string;
  name: string;
  org: string;
  user: string;
  role: 'viewer' | 'editor' | 'owner';
  organizations: { org: string; name: string; role: string }[];
};
export type Market = {
  market: string;
  currency: string;
  timezone: string;
  location: string;
  templates: Kind[];
  interval_minutes: Record<string, number>;
};
export type Spec = {
  name?: string;
  market: string;
  location: string;
  template: Kind;
  asset: Record<string, unknown>;
};
export type Asset = Spec & { id: string; revision?: string; status: 'active' | 'stopped' };
export type Job = {
  job: string;
  start: string;
  asset: string;
  asset_name: string;
  end: string;
  baseline_requested: boolean;
  settlement_basis?: string;
  energy_cost: string | null;
  baseline_cost: string | null;
  market: string;
  template: Kind;
  day: string;
  mechanism: string;
  visibility: string;
  currency: string;
  cutoff: string;
  delivery_at: string;
  checkpoint: string;
  delivery: string;
  settlement: string;
  plan_id?: string;
  reason?: string;
  source?: string;
  profit: string | null;
  baseline_profit: string | null;
  hindsight_profit: string | null;
  comparisons: { baseline: string; hindsight: string } | null;
};
export type Rule = {
  asset: string;
  mechanism: string;
  start: string;
  end?: string;
  weekdays: number[];
};
export type Usage = {
  active_assets: number;
  registered_mw: string;
  plan: string;
  amount_due: number;
};
export type IntervalPlan = Record<string, string[] | string>;
export type Replay = {
  currency: string;
  plan: IntervalPlan;
  comparison_plan: IntervalPlan;
  result: { profit: string };
  comparison: { profit: string };
  interval_minutes: number;
  start: string;
};
export type PriceDay = {
  minimum: string;
  maximum: string;
  average: string;
  prices: string[];
  start: string;
  interval_minutes: number;
  currency: string;
  attribution?: string;
  source: { digest: string };
};
export function dayAt(timeZone: string, offset: number) {
  const date = new Intl.DateTimeFormat('sv-SE', { timeZone }).format(new Date());
  const localDay = new Date(date + 'T00:00:00Z');
  localDay.setUTCDate(localDay.getUTCDate() + offset);
  return localDay.toISOString().slice(0, 10);
}

let workspace: string | null = null;
const api = process.env.NEXT_PUBLIC_CUSTOMER_ORIGIN || '';
const sessions =
  typeof window !== 'undefined' && 'BroadcastChannel' in window
    ? new BroadcastChannel('alken-session')
    : null;

export function useSessionChanges() {
  useEffect(() => {
    const reset = () => location.replace('/dashboard');
    const restore = (event: PageTransitionEvent) => {
      if (event.persisted) reset();
    };
    sessions?.addEventListener('message', reset);
    window.addEventListener('pageshow', restore);
    return () => {
      sessions?.removeEventListener('message', reset);
      window.removeEventListener('pageshow', restore);
    };
  }, []);
}

export async function request<T>(
  path: string,
  method = 'GET',
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(api + '/customer/' + path, {
    method,
    credentials: 'include',
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
    headers: {
      'Content-Type': 'application/json',
      'X-Alken-Client': 'web',
      ...(workspace ? { 'X-Alken-Workspace': workspace } : {}),
    },
    cache: 'no-store',
  });
  const payload = await response.json();
  if (!response.ok) {
    if (payload.code === 'workspace_changed') location.replace('/dashboard');
    if (
      api &&
      path === 'auth/session' &&
      response.status === 401 &&
      !location.pathname.startsWith('/dashboard')
    )
      throw new Error(
        'Your browser did not keep the session. Allow cookies for Alken, then log in again.',
      );
    if (response.status === 401 && location.pathname.startsWith('/dashboard'))
      location.replace(
        location.pathname === '/dashboard'
          ? '/login'
          : '/login?next=' + encodeURIComponent(location.pathname + location.search),
      );
    throw new Error(payload.error || 'Request failed');
  }
  if (path === 'auth/session' && !signal?.aborted)
    workspace = response.headers.get('X-Alken-Workspace');
  if (api && method === 'POST' && ['auth/login', 'auth/signup', 'team/accept'].includes(path)) {
    workspace = null;
    await request('auth/session');
  }
  if (
    method === 'POST' &&
    [
      'auth/signup',
      'auth/login',
      'auth/switch',
      'auth/logout',
      'auth/reset-password',
      'team/accept',
    ].includes(path)
  )
    sessions?.postMessage('changed');
  return payload;
}

export function useRead<T>(path: string | null) {
  const [version, reload] = useState(0);
  const [state, setState] = useState<{ path: string; data?: T; error?: string }>();
  useEffect(() => {
    if (!path) {
      setState(undefined);
      return;
    }
    const ctrl = new AbortController();
    request<T>(path, 'GET', undefined, ctrl.signal)
      .then((data) => {
        if (!ctrl.signal.aborted) setState({ path, data });
      })
      .catch((err) => {
        if (!ctrl.signal.aborted) setState({ path, error: err.message });
      });
    return () => ctrl.abort();
  }, [path, version]);
  const refresh = useCallback(() => reload((v) => v + 1), []);
  return { ...(state?.path === path ? state : {}), refresh };
}

export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  async function run(action: () => Promise<string | void>) {
    if (busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      setNotice((await action()) || '');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'The request failed. Please try again.');
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, notice, run };
}
