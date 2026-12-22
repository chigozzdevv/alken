'use client';
import { useEffect, useState } from 'react';
import { ArrowRight } from 'lucide-react';
import { Logo } from '../landing/header';
import { request, useAction } from '@/lib/customer';
import { passwordLength } from './password';
import '@/styles/workspace.css';

export function AccessLayout({ children }: { children: React.ReactNode }) {
  return (
    <main id="main" className="access">
      <div className="photo">
        <Logo />
      </div>
      <div className="access-form">{children}</div>
    </main>
  );
}

export type Invitation = {
  organization: string;
  role: 'editor' | 'viewer';
  existing: boolean;
  token: string;
};

function destination() {
  const home = new URL('/dashboard', location.origin);
  const next = new URLSearchParams(location.search).get('next');
  if (!next || !next.startsWith('/dashboard')) return home;
  const url = new URL(next, location.origin);
  if (url.origin !== home.origin || !/^\/dashboard(?:\/|$)/.test(url.pathname)) return home;
  return url;
}

export function AccessForm({
  signup = false,
  invitation,
}: {
  signup?: boolean;
  invitation?: Invitation;
}) {
  const [ready, setReady] = useState(false);
  useEffect(() => setReady(true), []);
  const action = useAction();
  return (
    <AccessLayout>
      <form
        className="stack"
        method="post"
        onSubmit={(event) => {
          event.preventDefault();
          const data = Object.fromEntries(new FormData(event.currentTarget));
          if (signup && !String(data.display_name).trim()) delete data.display_name;
          const target =
            signup || invitation ? new URL('/dashboard', location.origin) : destination();
          const org = target.searchParams.get('workspace');
          if (org) data.organization = org;
          if (invitation) data.invitation = invitation.token;
          void action.run(async () => {
            await request(signup ? 'auth/signup' : 'auth/login', 'POST', data);
            location.replace(target.href);
          });
        }}
      >
        <h1>
          {invitation
            ? 'Join ' + invitation.organization
            : signup
              ? 'Create an account'
              : 'Welcome back'}
        </h1>
        <p>
          {invitation
            ? (signup ? 'Create your account' : 'Log in') +
              ' with the invited email address to join as ' +
              (invitation.role === 'editor' ? 'an editor.' : 'a viewer.')
            : signup
              ? 'Register your equipment and plan your first operating day. There’s no charge during the pilot.'
              : 'Log in to manage your assets and schedules.'}
        </p>
        <noscript>Enable JavaScript to continue.</noscript>
        <fieldset disabled={!ready || action.busy} className="stack">
          {signup && (
            <>
              <label>
                Full name (optional)
                <input name="display_name" autoComplete="name" maxLength={80} />
              </label>
              {!invitation && (
                <label>
                  Organization
                  <input required name="organization" autoComplete="organization" maxLength={80} />
                </label>
              )}
            </>
          )}
          <label>
            Email
            <input required type="email" autoComplete="email" name="email" />
          </label>
          <label>
            Password
            <input
              required
              {...passwordLength}
              type="password"
              autoComplete={signup ? 'new-password' : 'current-password'}
              name="password"
            />
            {signup && <small>Use at least {passwordLength.minLength} characters.</small>}
          </label>
          {!signup && (
            <p>
              <a href="/recover">Forgot password?</a>
            </p>
          )}
          {action.error && <p role="alert">{action.error}</p>}
          <button className="btn" disabled={action.busy}>
            {action.busy
              ? 'Please wait…'
              : invitation
                ? 'Accept invitation'
                : signup
                  ? 'Create account'
                  : 'Log in'}
            <ArrowRight size={18} />
          </button>
        </fieldset>
        {!invitation && (
          <p>
            {signup ? 'Already registered? ' : 'New to Alken? '}
            <a href={signup ? '/login' : '/signup'}>{signup ? 'Log in' : 'Create an account'}</a>
          </p>
        )}
      </form>
    </AccessLayout>
  );
}
