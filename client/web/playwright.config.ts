import { defineConfig } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const isolated = process.env.ALKEN_TEST_CUSTOMER === '1';
const production = process.env.ALKEN_TEST_PRODUCTION === '1';
const hosting = process.env.ALKEN_TEST_HOSTING === '1';
const port = hosting ? 5344 : Number(process.env.ALKEN_TEST_PORT || (isolated ? 3328 : 3210));
const baseURL = 'http://127.0.0.1:' + port;
const apiPort = Number(process.env.ALKEN_TEST_API_PORT || 8438);
if (isolated && !process.env.TEST_WORKER_INDEX)
  process.env.ALKEN_TEST_MAILBOX = join(tmpdir(), 'alken-mail-' + randomUUID() + '.jsonl');

export default defineConfig({
  testDir: './tests',
  workers: 1,
  retries: 0,
  timeout: 60000,
  outputDir: '../../.alken/client-tests',
  webServer: isolated
    ? [
        {
          command: '../../.venv/bin/python ../../server/tests/browser_api.py ' + apiPort,
          env: { ALKEN_WEB_ORIGIN: baseURL },
          port: apiPort,
          gracefulShutdown: { signal: 'SIGINT', timeout: 5000 },
        },
        {
          command:
            'pnpm ' +
            (production || hosting ? 'start' : 'dev') +
            ' --hostname 127.0.0.1 --port ' +
            (hosting ? 3345 : port),
          env: {
            ALKEN_API_ORIGIN: 'http://127.0.0.1:' + apiPort,
            ALKEN_WEB_ORIGIN: baseURL,
            ALKEN_CROSS_SITE: hosting ? '1' : '0',
          },
          port: hosting ? 3345 : port,
          gracefulShutdown: { signal: 'SIGINT', timeout: 5000 },
        },
        ...(hosting
          ? [
              {
                command:
                  'cd ../../.firebase && firebase emulators:start --config firebase.test.json --only hosting --project demo-alken',
                port,
                gracefulShutdown: { signal: 'SIGINT' as const, timeout: 5000 },
              },
            ]
          : []),
      ]
    : undefined,
  use: {
    baseURL,
    channel: process.env.ALKEN_BROWSER || 'chrome',
    headless: true,
    contextOptions: { reducedMotion: 'reduce' },
    actionTimeout: 8500,
  },
});
