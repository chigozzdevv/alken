import { defineConfig } from '@playwright/test';

const isolated = process.env.ALKEN_TEST_CUSTOMER === '1';
const port = Number(process.env.ALKEN_TEST_PORT || (isolated ? 3328 : 3210));
const baseURL = 'http://127.0.0.1:' + port;
const apiPort = 8438;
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
          port: apiPort,
          gracefulShutdown: { signal: 'SIGINT', timeout: 5000 },
        },
        {
          command: 'pnpm dev --hostname 127.0.0.1 --port ' + port,
          env: { ALKEN_API_ORIGIN: 'http://127.0.0.1:' + apiPort, ALKEN_WEB_ORIGIN: baseURL },
          port,
          gracefulShutdown: { signal: 'SIGINT', timeout: 5000 },
        },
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
