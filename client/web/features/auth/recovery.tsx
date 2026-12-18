'use client';

import { useEffect, useState } from 'react';
import { KeyRound, X } from 'lucide-react';
import { request, useAction } from '@/lib/customer';
import styles from './recovery.module.css';

type Recovery = { recovery_code: string };
type Signup = Recovery & { organization: string };
let pending: Signup | undefined;

export function rememberSignup({ organization, recovery_code }: Signup) {
  pending = { organization, recovery_code };
}

function useCode() {
  const [code, setCode] = useState('');
  useEffect(() => {
    if (!code) return;
    const clear = () => setCode('');
    const sessions = 'BroadcastChannel' in window ? new BroadcastChannel('alken-session') : null;
    sessions?.addEventListener('message', clear);
    window.addEventListener('pagehide', clear);
    return () => {
      sessions?.close();
      window.removeEventListener('pagehide', clear);
    };
  }, [code]);
  return [code, setCode] as const;
}

function download(code: string) {
  const file = new Blob([code + '\n'], { type: 'text/plain' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(file);
  link.download = 'alken-recovery-code.txt';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function CodeNotice({ code, dismiss }: { code: string; dismiss?: () => void }) {
  const [visible, reveal] = useState(false);
  const [status, setStatus] = useState('');
  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      setStatus('Copied');
    } catch {
      setStatus('Select the code to copy it manually.');
    }
  }
  return (
    <section className={styles.notice} aria-label="Account recovery">
      <div className={styles.line}>
        <KeyRound size={17} aria-hidden />
        <strong>Save your recovery code</strong>
        {!visible && (
          <button type="button" onClick={() => reveal(true)}>
            Show code
          </button>
        )}
        {dismiss && (
          <button type="button" onClick={dismiss} aria-label="Dismiss recovery code">
            <X size={17} aria-hidden />
          </button>
        )}
      </div>
      {visible && (
        <>
          <p>
            Keep this single-use code somewhere private to reset your password. Once you leave, you
            can only generate a new code in Settings.
          </p>
          <code>{code}</code>
          <div className={styles.line}>
            <button type="button" onClick={copy}>
              Copy code
            </button>
            <button type="button" onClick={() => download(code)}>
              Download
            </button>
            <span aria-live="polite">{status}</span>
          </div>
        </>
      )}
    </section>
  );
}

export function SignupRecovery({ organization }: { organization: string }) {
  const [code, setCode] = useCode();
  const [initialOrg] = useState(organization);
  useEffect(() => {
    if (pending?.organization === organization) setCode(pending.recovery_code);
    if (initialOrg !== organization) setCode('');
    pending = undefined;
  }, [initialOrg, organization, setCode]);
  return initialOrg === organization && code ? (
    <CodeNotice code={code} dismiss={() => setCode('')} />
  ) : null;
}

export function RecoverySettings() {
  const action = useAction();
  const [code, setCode] = useCode();
  return (
    <section className="panel stack">
      <h2>Password recovery</h2>
      <p>Use a saved code to recover your account. Creating a code invalidates the previous one.</p>
      {code ? (
        <CodeNotice code={code} dismiss={() => setCode('')} />
      ) : (
        <form
          className="filters"
          method="post"
          onSubmit={(event) => {
            event.preventDefault();
            const form = event.currentTarget;
            const password = new FormData(form).get('password');
            form.reset();
            void action.run(async () => {
              const saved = await request<Recovery>('auth/recovery-code', 'POST', { password });
              setCode(saved.recovery_code);
            });
          }}
        >
          <label>
            Current password
            <input name="password" type="password" required autoComplete="current-password" />
          </label>
          <button className="btn secondary" disabled={action.busy}>
            Create recovery code
          </button>
        </form>
      )}
      {action.error && <p role="alert">{action.error}</p>}
    </section>
  );
}

export function ResetForm() {
  const action = useAction();
  const [code, setCode] = useCode();
  if (code) {
    return (
      <div className={`stack ${styles.success}`}>
        <h1>Password updated</h1>
        <p>You’re signed out on all devices. Use your new password to log in.</p>
        <CodeNotice code={code} />
        <a className="btn" href="/login">
          Log in
        </a>
      </div>
    );
  }
  return (
    <form
      className="stack"
      method="post"
      onSubmit={(event) => {
        event.preventDefault();
        const { email, code, password, confirm } = Object.fromEntries(
          new FormData(event.currentTarget),
        );
        void action.run(async () => {
          if (password !== confirm) throw new Error('The passwords don’t match.');
          const saved = await request<Recovery>('auth/reset-password', 'POST', {
            email,
            code,
            password,
          });
          setCode(saved.recovery_code);
        });
      }}
    >
      <h1>Reset password</h1>
      <p>
        Use the code you saved at signup or in Settings. Resetting signs you out on every device.
      </p>
      <label>
        Email
        <input name="email" type="email" required autoComplete="username" />
      </label>
      <label>
        Recovery code
        <input name="code" required autoComplete="off" spellCheck={false} maxLength={100} />
      </label>
      <label>
        New password
        <input
          name="password"
          type="password"
          required
          autoComplete="new-password"
          minLength={12}
          maxLength={256}
        />
        <small>Use at least 12 characters.</small>
      </label>
      <label>
        Confirm password
        <input
          name="confirm"
          type="password"
          required
          autoComplete="new-password"
          minLength={12}
          maxLength={256}
        />
      </label>
      {action.error && <p role="alert">{action.error}</p>}
      <button disabled={action.busy} className="btn">
        {action.busy ? 'Updating…' : 'Reset password'}
      </button>
      <p>
        <a href="/login">Back to login</a>
      </p>
    </form>
  );
}
