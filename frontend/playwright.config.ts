import { defineConfig } from '@playwright/test';

// Browser scenarios: the site's main journeys walked in a real browser, with
// the screens compared against saved pictures. They run against the dev
// backend (docker-compose.dev.yml, port 8001) as the account from
// scripts/e2e_account.json — see e2e/README.md.
//
// Files are named *.e2e.ts so that vitest, which takes every *.test/*.spec
// file, leaves them alone.
//
// The address is http://localhost:5173 on purpose: the backend lets the live
// printer channel through only from the origins it lists, and this is one.
const port = Number(process.env.FH_E2E_PORT ?? 5173);
const api = process.env.FH_E2E_API ?? 'http://localhost:8001';

export default defineConfig({
  testDir: './e2e',
  // One account and one machine: the scenarios go one after another.
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 90_000,
  reporter: [['list']],
  outputDir: 'e2e/.results',
  snapshotPathTemplate: 'e2e/snapshots/{arg}{ext}',
  expect: {
    timeout: 15_000,
    toHaveScreenshot: { animations: 'disabled', caret: 'hide', maxDiffPixelRatio: 0.01 },
  },
  use: {
    baseURL: `http://localhost:${port}`,
    // The Chrome already installed on a development machine. Where there is
    // none, FH_E2E_BROWSER_CHANNEL=chromium uses Playwright's own browser.
    channel: process.env.FH_E2E_BROWSER_CHANNEL ?? 'chrome',
    locale: 'ru-RU',
    timezoneId: 'Europe/Moscow',
    viewport: { width: 1280, height: 900 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    // A cold dev server reloads the page while it prepares dependencies, which
    // wipes a half-filled form. One visit before the scenarios gets that over with.
    { name: 'warm-up', testMatch: 'warm-up.setup.ts' },
    { name: 'sign-in', testMatch: 'sign-in.e2e.ts', dependencies: ['warm-up'] },
    { name: 'session', testMatch: 'session.setup.ts', dependencies: ['warm-up'] },
    {
      name: 'signed-in',
      testMatch: '**/*.e2e.ts',
      testIgnore: 'sign-in.e2e.ts',
      dependencies: ['session'],
      use: { storageState: 'e2e/.session/account.json' },
    },
  ],
  webServer: {
    // Bound to 127.0.0.1: bound to "localhost" the server listens on IPv6 only
    // and the readiness check below cannot reach it. The browser still opens
    // http://localhost and falls back to this address.
    command: `npx vite --port ${port} --strictPort --host 127.0.0.1`,
    url: `http://127.0.0.1:${port}`,
    // "dual" is how the live site is built: the browser holds the session in
    // cookies it cannot read. Vite's default (tokens in localStorage) would
    // walk a sign-in and sign-out no visitor of the site goes through.
    env: { VITE_PROXY_TARGET: api, VITE_AUTH_WEB_MODE: 'dual' },
    reuseExistingServer: true,
    timeout: 120_000,
  },
});
