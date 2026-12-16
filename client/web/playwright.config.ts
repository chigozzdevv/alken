import { defineConfig } from '@playwright/test';

const port = Number(process.env.ALKEN_TEST_PORT || 3210);
export default defineConfig({
  testDir: './tests',
  workers: 1,
  retries: 0,
  timeout: 60000,
  outputDir: '../../.alken/client-tests',
  use: {
    baseURL: 'http://127.0.0.1:' + port,
    channel: process.env.ALKEN_BROWSER || 'chrome',
    headless: true,
    contextOptions: { reducedMotion: 'reduce' },
    actionTimeout: 8500,
  },
});
