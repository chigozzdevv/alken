import { createHash } from 'node:crypto';
import { request as connect } from 'node:http';
import { isIP } from 'node:net';
import { Readable } from 'node:stream';
import { NextRequest, NextResponse } from 'next/server';

const upstream = process.env.ALKEN_API_ORIGIN || 'http://127.0.0.1:8080';
const crossSite = process.env.ALKEN_CROSS_SITE === '1';
const cookie = crossSite ? '__Host-alken-session' : 'alken-session';
const sessionRoutes = new Set(['auth/signup', 'auth/login', 'auth/switch', 'team/accept']);
const resources = new Set([
  'auth',
  'team',
  'organization',
  'keys',
  'markets',
  'assets',
  'jobs',
  'billing',
  'planners',
  'recurrences',
  'replay',
  'events',
  'webhooks',
  'notifications',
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
  const options = {
    socketPath,
    method,
    headers: Object.fromEntries(headers),
    signal,
    agent: false as const,
  };
  return new Promise<Response>((resolve, reject) => {
    const req = connect(url, options, (res) => {
      resolve(new Response(Readable.toWeb(res) as ReadableStream, { status: res.statusCode }));
    });
    req.on('error', reject);
    req.end(body);
  });
}

async function proxy(request: NextRequest, context: Context) {
  const { path } = await context.params;
  const route = path.join('/');
  const method = request.method;
  if (!resources.has(path[0]) || !path.every((part) => /^[a-zA-Z0-9_-]+$/.test(part)))
    return NextResponse.json({ error: 'Route not found.' }, { status: 404 });
  const headers = new Headers({ 'Content-Type': 'application/json' });
  const session =
    !crossSite || request.headers.has('origin') ? request.cookies.get(cookie)?.value : undefined;
  if (session?.startsWith('session_')) headers.set('Authorization', 'Bearer ' + session);
  if (method !== 'GET') {
    if (Number(request.headers.get('content-length')) > 512000)
      return NextResponse.json({ error: 'Request too large.' }, { status: 413 });
    if (request.headers.get('x-alken-client') !== 'web') {
      return NextResponse.json(
        { error: 'Use the Alken workspace to submit changes.' },
        { status: 403 },
      );
    }
  }
  // A different tab may have replaced the shared cookie since this workspace loaded.
  const workspace =
    session &&
    createHash('sha256')
      .update('workspace/' + session)
      .digest('base64url');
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
    const clear = response.ok && (route === 'auth/logout' || route === 'auth/reset-password');
    if (token || clear) {
      out.cookies.set(cookie, token || '', {
        path: crossSite ? '/' : '/customer',
        sameSite: crossSite ? 'none' : 'lax',
        partitioned: crossSite,
        httpOnly: true,
        ...(clear ? { maxAge: 0 } : { expires: new Date(data.expires_at) }),
        secure:
          crossSite ||
          request.nextUrl.protocol === 'https:' ||
          process.env.ALKEN_WEB_ORIGIN?.startsWith('https:'),
      });
    }
    return out;
  } catch {
    return NextResponse.json(
      { error: 'The customer service is unavailable. Please try again.' },
      { status: 503 },
    );
  }
}
async function handle(request: NextRequest, context: Context) {
  const origin = request.headers.get('origin');
  const localOrigin = request.nextUrl.protocol + '//' + request.headers.get('host');
  const trusted = process.env.ALKEN_WEB_ORIGIN || (crossSite ? undefined : localOrigin);
  const anonymousRead = !origin && request.method === 'GET';
  if (!trusted || (!anonymousRead && origin !== trusted)) {
    return NextResponse.json(
      { error: 'Untrusted request origin.' },
      {
        status: 403,
        headers: { 'Cache-Control': 'no-store' },
      },
    );
  }
  const preflight = request.method === 'OPTIONS';
  const response = preflight
    ? new NextResponse(null, { status: 204 })
    : await proxy(request, context);
  response.headers.set('Cache-Control', 'private, no-store');
  response.headers.append('Vary', 'Origin');
  if (crossSite && origin === trusted) {
    response.headers.set('Access-Control-Allow-Origin', trusted);
    response.headers.set('Access-Control-Allow-Credentials', 'true');
    response.headers.set('Access-Control-Expose-Headers', 'X-Alken-Workspace');
    if (preflight) {
      response.headers.set('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE');
      response.headers.set(
        'Access-Control-Allow-Headers',
        'Content-Type, X-Alken-Client, X-Alken-Workspace',
      );
      response.headers.set('Access-Control-Max-Age', '600');
    }
  }
  return response;
}
export { handle as GET, handle as PUT, handle as POST, handle as DELETE, handle as OPTIONS };
