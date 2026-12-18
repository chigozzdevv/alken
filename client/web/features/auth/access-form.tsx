'use client';
import { useRouter } from 'next/navigation';
import { ArrowRight } from 'lucide-react';
import { Logo } from '../landing/header';
import { rememberSignup } from './recovery';
import { request, useAction } from '@/lib/customer';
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

export function AccessForm({ signup = false }: { signup?: boolean }) {
  const action = useAction();
  const router = useRouter();
  return (
    <AccessLayout>
      <form
        className="stack"
        method="post"
        onSubmit={(event) => {
          event.preventDefault();
          const data = Object.fromEntries(new FormData(event.currentTarget));
          void action.run(async () => {
            if (signup) {
              rememberSignup(await request('auth/signup', 'POST', data));
              router.replace('/dashboard');
            } else {
              await request('auth/login', 'POST', data);
              location.replace('/dashboard');
            }
          });
        }}
      >
        <h1>{signup ? 'Create an account' : 'Welcome back'}</h1>
        <p>
          {signup
            ? 'Register your equipment and plan your first operating day. There’s no charge during the pilot.'
            : 'Log in to manage your assets and schedules.'}
        </p>
        {signup && (
          <label>
            Organization
            <input required name="organization" autoComplete="organization" maxLength={80} />
          </label>
        )}
        <label>
          Email
          <input required type="email" autoComplete="email" name="email" />
        </label>
        <label>
          Password
          <input
            required
            minLength={12}
            maxLength={256}
            type="password"
            autoComplete={signup ? 'new-password' : 'current-password'}
            name="password"
          />
          {signup && <small>Use at least 12 characters.</small>}
        </label>
        {!signup && (
          <p>
            <a href="/recover">Forgot password?</a>
          </p>
        )}
        {action.error && <p role="alert">{action.error}</p>}
        <button className="btn" disabled={action.busy}>
          {action.busy ? 'Please wait…' : signup ? 'Create account' : 'Log in'}
          <ArrowRight size={18} />
        </button>
        <p>
          {signup ? 'Already registered? ' : 'New to Alken? '}
          <a href={signup ? '/login' : '/signup'}>{signup ? 'Log in' : 'Create an account'}</a>
        </p>
      </form>
    </AccessLayout>
  );
}
