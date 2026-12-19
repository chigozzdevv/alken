'use client';

import { useEffect, useRef, useState } from 'react';
import { request } from '@/lib/customer';
import styles from './recovery.module.css';

type Confirmation =
  | { step: 'ready'; token: string }
  | { step: 'sending' }
  | { step: 'failed'; message: string }
  | { step: 'confirmed' };

const incomplete: Confirmation = {
  step: 'failed',
  message: 'This link is incomplete. Request a new email from Notifications.',
};

export function ConfirmNotifications() {
  const [state, setState] = useState<Confirmation>();
  const pending = useRef<AbortController | null>(null);

  useEffect(() => {
    function readLink() {
      if ((!location.hash || location.hash === '#main') && !location.search) {
        setState((current) => current ?? incomplete);
        return;
      }
      pending.current?.abort();
      const token = new URLSearchParams(location.hash.slice(1)).get('token');
      history.replaceState(null, '', location.pathname);
      setState(token && /^[A-Za-z0-9_-]{43}$/.test(token) ? { step: 'ready', token } : incomplete);
    }
    function clear() {
      pending.current?.abort();
      setState(incomplete);
    }
    readLink();
    window.addEventListener('hashchange', readLink);
    window.addEventListener('pagehide', clear);
    return () => {
      pending.current?.abort();
      window.removeEventListener('hashchange', readLink);
      window.removeEventListener('pagehide', clear);
    };
  }, []);

  async function confirm() {
    if (state?.step !== 'ready') return;
    const controller = new AbortController();
    pending.current = controller;
    setState({ step: 'sending' });
    try {
      await request('notifications/confirm', 'POST', { token: state.token }, controller.signal);
      if (!controller.signal.aborted) setState({ step: 'confirmed' });
    } catch (error) {
      if (controller.signal.aborted) return;
      setState({
        step: 'failed',
        message:
          error instanceof Error && /expired/.test(error.message)
            ? 'This link is invalid or has expired. Request a new email from Notifications.'
            : 'We couldn’t confirm your email. Reopen the link to try again.',
      });
    } finally {
      if (pending.current === controller) pending.current = null;
    }
  }

  return (
    <div className={`stack ${styles.message}`}>
      <h1>
        {state?.step === 'confirmed'
          ? 'Email notifications enabled'
          : 'Confirm email notifications'}
      </h1>
      {(state?.step === 'ready' || state?.step === 'sending') && (
        <>
          <p>Get an email when a schedule is ready or unavailable for this workspace.</p>
          <button className="btn" disabled={state.step === 'sending'} onClick={confirm}>
            {state.step === 'sending' ? 'Confirming…' : 'Confirm email'}
          </button>
        </>
      )}
      {state?.step === 'failed' && <p role="alert">{state.message}</p>}
      {state?.step === 'confirmed' && (
        <p role="status">You can turn off schedule emails in Notifications at any time.</p>
      )}
      <p>
        <a href="/dashboard/notifications">Back to notifications</a>
      </p>
    </div>
  );
}
