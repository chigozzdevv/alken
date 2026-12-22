import { execFileSync } from 'node:child_process';
import { cpSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../../', import.meta.url));
const web = join(root, 'client/web');
const docs = join(root, 'client/docs');
const cache = join(root, '.firebase');
const site = join(cache, 'alken');
const env = {
  ...process.env,
  ALKEN_HOSTING: '1',
  ALKEN_WEB_ORIGIN: 'https://alken.web.app',
  NEXT_PUBLIC_DOCS_URL: '/docs',
  NEXT_PUBLIC_NETWORK_URL: '/network',
};

function build(source, cwd) {
  execFileSync(join(source, 'node_modules/.bin/next'), ['build', '--webpack'], {
    cwd, env, stdio: 'inherit',
  });
}

mkdirSync(cache, { recursive: true });
const stage = mkdtempSync(join(cache, 'public-'));
try {
  // Only the public pages can be exported without the authenticated customer server.
  for (const entry of [
    'app/layout.tsx', 'app/page.tsx', 'app/about', 'app/solutions',
    'features', 'lib', 'styles', 'public', 'tsconfig.json', 'package.json',
  ]) {
    cpSync(join(web, entry), join(stage, entry), { recursive: true });
  }
  symlinkSync(join(web, 'node_modules'), join(stage, 'node_modules'), 'dir');
  writeFileSync(join(stage, 'next.config.mjs'),
    "export default {output:'export',transpilePackages:['@alken/ui'],agentRules:false};\n");
  build(web, stage);
  build(docs, docs);

  const out = join(stage, 'out');
  for (const entry of ['docs', 'docs.html', 'docs.txt', 'api/search', 'favicon.svg', 'alken.svg']) {
    cpSync(join(docs, 'out', entry), join(out, entry), { recursive: true });
  }
  cpSync(join(docs, 'out/_next/static'), join(out, 'docs/_next/static'), { recursive: true });

  // The standalone explorer also runs at the root of the testnet data host.
  const explorer = join(out, 'network/index.html');
  const html = readFileSync(explorer, 'utf8').replace(/(href|src)="(?![/#]|https?:)/g, '$1="/network/');
  writeFileSync(join(out, 'network.html'), html);
  rmSync(explorer);
  rmSync(site, { recursive: true, force: true });
  renameSync(out, site);
} finally {
  rmSync(stage, { recursive: true, force: true });
}
