import { createHash } from 'node:crypto';
import { request as connect } from 'node:http';
import { isIP } from 'node:net';
import { Readable } from 'node:stream';
import { NextRequest, NextResponse } from 'next/server';

const upstream = process.env.ALKEN_API_ORIGIN || 'http://127.0.0.1:8080';
const cookie = 'alken-session';
const sessionRoutes = new Set(['auth/signup', 'auth/login', 'auth/switch', 'team/accept']);
const resources = new Set([
  'auth', 'team', 'organization', 'keys', 'markets', 'assets', 'jobs', 'billing',
  'planners', 'recurrences', 'replay', 'events', 'webhooks', 'notifications',
]);
type Context = { params: Promise<{ path: string[] }> };

async function forward(request: NextRequest, route: string, headers: Headers) {
  const url = new URL('/v1/' + route + request.nextUrl.search, upstream);
  const method = request.method;
  const body = method === 'GET' ? undefined : await request.text();
  const signal = AbortSignal.timeout(120000);
  const socketPath = process.env.ALKEN_API_SOCKET;
  if (!socketPath)
    return fetch(url, { method, headers, body, cache: 'no-store', redirect: 'error', signal });

  const address = request.headers.get('x-real-ip');
  if (address && isIP(address)) headers.set('X-Alken-Address', address);
  if (body) headers.set('Content-Length', String(Buffer.byteLength(body)));
  const options = { socketPath, method, headers: Object.fromEntries(headers), signal, agent: false as const };
  return new Promise<Response>((resolve, reject) => {
    const req = connect(url, options, (res) => {
      resolve(new Response(Readable.toWeb(res) as ReadableStream, { status: res.statusCode }));
    });
    req.on('error', reject);
    req.end(body);
  });
}

async function handle(request: NextRequest, context: Context) {
  const { path } = await context.params;
  const route = path.join('/');
  const method = request.method;
  if (!resources.has(path[0]) || !path.every((part) => /^[a-zA-Z0-9_-]+$/.test(part)))
    return NextResponse.json({ error: 'Route not found.' }, { status: 404 });
  const headers = new Headers({ 'Content-Type': 'application/json' });
  const session = request.cookies.get(cookie)?.value;
  if (session?.startsWith('session_')) headers.set('Authorization', 'Bearer ' + session);
  if (method !== 'GET') {
    if (Number(request.headers.get('content-length')) > 512000)
      return NextResponse.json({ error: 'Request too large.' }, { status: 413 });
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
    const response = await forward(request, route, headers);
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
    if ((route === 'auth/logout' || route === 'auth/reset-password') && response.ok) {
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
