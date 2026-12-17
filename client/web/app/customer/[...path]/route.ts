import { createHash } from 'node:crypto';
import { NextRequest, NextResponse } from 'next/server';

const upstream = process.env.ALKEN_API_ORIGIN || 'http://127.0.0.1:8080';
const cookie = 'alken-session';
const sessionRoutes = new Set(['auth/signup', 'auth/login', 'auth/switch', 'team/accept']);
type Context = { params: Promise<{ path: string[] }> };

async function handle(request: NextRequest, context: Context) {
  const { path } = await context.params;
  const route = path.join('/');
  const method = request.method;
  if (!path.every((part) => /^[a-zA-Z0-9_-]+$/.test(part))) return new Response(null, { status: 404 });
  const headers = new Headers({ 'Content-Type': 'application/json' });
  const session = request.cookies.get(cookie)?.value;
  if (session?.startsWith('session_')) headers.set('Authorization', 'Bearer ' + session);
  if (method !== 'GET') {
    const origin = request.headers.get('origin');
    const trustedOrigin =
      process.env.ALKEN_WEB_ORIGIN || request.nextUrl.protocol + '//' + request.headers.get('host');
    if (!origin || origin !== trustedOrigin || request.headers.get('x-alken-client') !== 'web') {
      return NextResponse.json({ error: 'Use the Alken workspace to submit changes.' }, { status: 403 });
    }
  }
  // A different tab may have replaced the shared cookie since this workspace loaded.
  const workspace = session && createHash('sha256').update('workspace/' + session).digest('base64url');
  const expected = request.headers.get('x-alken-workspace');
  if (expected && expected !== workspace) {
    return NextResponse.json(
      { error: 'Your workspace changed. Reload to continue.', code: 'workspace_changed' },
      { status: 409, headers: { 'Cache-Control': 'no-store' } },
    );
  }
  try {
    const response = await fetch(new URL('/v1/' + route + request.nextUrl.search, upstream), {
      method,
      headers,
      body: method === 'GET' ? undefined : await request.text(),
      cache: 'no-store',
      redirect: 'error',
      signal: AbortSignal.timeout(120000),
    });
    const data = await response.json();
    const token = response.ok && sessionRoutes.has(route) ? data.token : undefined;
    if (token) delete data.token;
    const out = NextResponse.json(data, {
      status: response.status,
      headers: { 'Cache-Control': 'private, no-store' },
    });
    if (route === 'auth/session' && response.ok && workspace)
      out.headers.set('X-Alken-Workspace', workspace);
    if (token)
      out.cookies.set(cookie, token, {
        path: '/customer',
        sameSite: 'lax',
        httpOnly: true,
        expires: new Date(data.expires_at),
        secure:
          request.nextUrl.protocol === 'https:' || process.env.ALKEN_WEB_ORIGIN?.startsWith('https:'),
      });
    if (route === 'auth/logout' && response.ok) {
      out.cookies.set(cookie, '', { path: '/customer', maxAge: 0 });
    }
    return out;
  } catch {
    return NextResponse.json(
      { error: 'The customer service is unavailable. Please try again.' },
      { status: 503 },
    );
  }
}
export { handle as GET, handle as PUT, handle as POST, handle as DELETE };
