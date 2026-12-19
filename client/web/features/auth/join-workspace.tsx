'use client';

import { useEffect, useState } from 'react';
import { request } from '@/lib/customer';
import { AccessForm, AccessLayout, type Invitation } from './access-form';

export function JoinWorkspace() {
  const [token, setToken] = useState<string>();
  const [invitation, setInvitation] = useState<Invitation>();
  const [error, setError] = useState('');

  useEffect(() => {
    function readInvitation() {
      if (!location.hash) {
        setToken((current) => current ?? '');
        return;
      }
      const value = new URLSearchParams(location.hash.slice(1)).get('token');
      history.replaceState(null, '', location.pathname);
      setError('');
      setToken(value && /^[A-Za-z0-9_-]{43}$/.test(value) ? value : '');
    }
    function clear() {
      setInvitation(undefined);
      setToken('');
    }
    readInvitation();
    window.addEventListener('hashchange', readInvitation);
    window.addEventListener('pagehide', clear);
    return () => {
      window.removeEventListener('hashchange', readInvitation);
      window.removeEventListener('pagehide', clear);
    };
  }, []);

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    request<Omit<Invitation, 'token'>>('auth/invitation', 'POST', { token }, controller.signal)
      .then((details) => {
        if (!controller.signal.aborted) setInvitation({ ...details, token });
      })
      .catch((cause) => {
        if (!controller.signal.aborted) setError(cause.message);
      });
    return () => controller.abort();
  }, [token]);

  if (invitation && invitation.token === token)
    return <AccessForm signup={!invitation.existing} invitation={invitation} />;
  const message = token === '' ? 'Open the invitation link from your email to continue.' : error;
  return (
    <AccessLayout>
      <div className="stack">
        <h1>Join a workspace</h1>
        {message ? <p role="alert">{message}</p> : <p>Checking invitation…</p>}
        <a href="/login">Back to login</a>
      </div>
    </AccessLayout>
  );
}
