'use client';

import { useEffect, useState } from 'react';
import { request, useAction } from '@/lib/customer';
import { passwordLength } from './password';
import styles from './recovery.module.css';

export function sendResetLink(email: string) {
  return request('auth/forgot-password', 'POST', { email: email.trim() });
}

function RequestLink({ invalid }: { invalid: boolean }) {
  const action = useAction();
  if (action.notice) {
    return (
      <div className={`stack ${styles.message}`}>
        <h1>Check your email</h1>
        <p aria-live="polite">{action.notice}</p>
        <a className="btn" href="/login">
          Back to login
        </a>
        <p>
          <a href="/recover">Try another email</a>
        </p>
      </div>
    );
  }
  return (
    <form
      className="stack"
      method="post"
      onSubmit={(event) => {
        event.preventDefault();
        const data = new FormData(event.currentTarget);
        void action.run(async () => {
          await sendResetLink(String(data.get('email')));
          return 'If an account exists for that email, you’ll receive a reset link. It expires in 30 minutes.';
        });
      }}
    >
      <h1>Reset password</h1>
      {invalid ? (
        <p role="alert">This link is incomplete. Enter your email to request a new one.</p>
      ) : (
        <p>Enter your account email to get a password reset link.</p>
      )}
      <label>
        Email
        <input name="email" type="email" required autoComplete="email" />
      </label>
      {action.error && <p role="alert">{action.error}</p>}
      <button disabled={action.busy} className="btn">
        {action.busy ? 'Sending…' : 'Send reset link'}
      </button>
      <p>
        <a href="/login">Back to login</a>
      </p>
    </form>
  );
}

function NewPassword({ token, onSuccess }: { token: string; onSuccess: () => void }) {
  const action = useAction();
  return (
    <form
      className="stack"
      method="post"
      onSubmit={(event) => {
        event.preventDefault();
        const { password, confirm } = Object.fromEntries(new FormData(event.currentTarget));
        void action.run(async () => {
          if (password !== confirm) throw new Error('The passwords don’t match.');
          await request('auth/reset-password', 'POST', { token, password });
          onSuccess();
        });
      }}
    >
      <h1>Choose a new password</h1>
      <p>Updating your password signs you out on all devices.</p>
      <label>
        New password
        <input
          name="password"
          type="password"
          required
          autoComplete="new-password"
          {...passwordLength}
        />
        <small>Use at least {passwordLength.minLength} characters.</small>
      </label>
      <label>
        Confirm password
        <input
          name="confirm"
          type="password"
          required
          autoComplete="new-password"
          {...passwordLength}
        />
      </label>
      {action.error && <p role="alert">{action.error}</p>}
      <button disabled={action.busy} className="btn">
        {action.busy ? 'Updating…' : 'Reset password'}
      </button>
      <p>
        <a href="/recover">Request a new link</a>
      </p>
    </form>
  );
}

type ResetState =
  | { step: 'request'; invalid?: boolean }
  | { step: 'password'; token: string }
  | { step: 'updated' };

export function ResetForm() {
  const [state, setState] = useState<ResetState>({ step: 'request' });
  useEffect(() => {
    function readLink() {
      const token = new URLSearchParams(location.hash.slice(1)).get('token');
      if (token === null) return;
      history.replaceState(null, '', location.pathname);
      setState(
        /^[A-Za-z0-9_-]{43}$/.test(token)
          ? { step: 'password', token }
          : { step: 'request', invalid: true },
      );
    }
    const clear = () => setState({ step: 'request' });
    readLink();
    window.addEventListener('hashchange', readLink);
    window.addEventListener('pagehide', clear);
    return () => {
      window.removeEventListener('hashchange', readLink);
      window.removeEventListener('pagehide', clear);
    };
  }, []);
  if (state.step === 'request') return <RequestLink invalid={!!state.invalid} />;
  if (state.step === 'password')
    return <NewPassword token={state.token} onSuccess={() => setState({ step: 'updated' })} />;
  return (
    <div className={`stack ${styles.message}`}>
      <h1>Password updated</h1>
      <p>You’re signed out on all devices. Use your new password to log in.</p>
      <a className="btn" href="/login">
        Log in
      </a>
    </div>
  );
}
