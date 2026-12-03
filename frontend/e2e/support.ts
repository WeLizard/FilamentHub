import { expect, test, type Page } from '@playwright/test';

import seededAccount from '../../scripts/e2e_account.json' with { type: 'json' };

/** The account of the scenarios; created by scripts/seed_e2e_account.py. */
export const account: { email: string; username: string; password: string } = seededAccount;

/**
 * Where the signed-in browser state is kept between the scenarios of one run.
 * Not in e2e/.results: Playwright empties that folder when a run starts.
 */
export const sessionFile = 'e2e/.session/account.json';

/** The site in Russian, whatever the browser prefers. */
export async function inRussian(page: Page): Promise<void> {
  await page.addInitScript(() => window.localStorage.setItem('i18nextLng', 'ru'));
}

/**
 * Fill the sign-in form and send it; returns the server's answer code.
 * The backend takes five sign-ins a minute from one address. Two runs in a row
 * go over that, so a "too many requests" answer is waited out once.
 */
export async function submitSignIn(page: Page, password = account.password): Promise<number> {
  for (let attempt = 0; ; attempt += 1) {
    await page.goto('/');
    await page.getByRole('button', { name: 'Войти' }).first().click();
    await page.getByPlaceholder('эл. почта или логин').fill(account.email);
    await page.getByPlaceholder('••••••••').fill(password);
    const answer = page.waitForResponse((response) => response.url().includes('/auth/login'));
    await page.locator('form').getByRole('button', { name: 'Войти' }).click();
    const status = (await answer).status();
    if (status !== 429 || attempt > 0) return status;
    test.setTimeout(240_000);
    await page.waitForTimeout(61_000);
  }
}

/** Sign in through the form, the way a person does. */
export async function signIn(page: Page): Promise<void> {
  expect(await submitSignIn(page), 'the answer to signing in').toBe(200);
  await expect(page.getByRole('button', { name: 'Выйти' })).toBeVisible();
}

/** What the site keeps about the signed-in person in this browser. */
async function stored(page: Page, name: string): Promise<string> {
  const state = await page.context().storageState();
  const value = state.origins
    .flatMap((origin) => origin.localStorage)
    .find((entry) => entry.name === name)?.value;
  if (!value) throw new Error('This browser is not signed in: the "session" setup has not run.');
  return value;
}

/** Ask the backend as the person signed in to this browser, past the screens. */
async function backend(page: Page, method: 'get' | 'delete', path: string) {
  const token = await stored(page, 'access_token');
  const response = await page.request[method](`/api/v1/${path}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  expect(response.ok(), `${method} ${path} answered ${response.status()}`).toBeTruthy();
  return response;
}

/**
 * Empty the account: what an earlier scenario or an interrupted run left would
 * change what the next one sees. Only this account's own things are removed.
 */
export async function emptyAccount(page: Page): Promise<void> {
  // Printers go first: a spool sitting in a printer's slot is released with it.
  for (const collection of ['physical-printers', 'devices', 'spools', 'spools/collections']) {
    const listed = (await (await backend(page, 'get', collection)).json()) as { id: number }[];
    for (const item of listed) await backend(page, 'delete', `${collection}/${item.id}`);
  }
  for (const preset of await presetsOnBackend(page)) await backend(page, 'delete', `presets/${preset.id}`);
}

/** The filament profiles the account wrote itself. */
export async function presetsOnBackend(
  page: Page,
): Promise<{ id: number; name: string; extruder_temp: number; bed_temp: number }[]> {
  const mine = `presets/?user_id=${await stored(page, 'user_id')}&size=100`;
  return ((await (await backend(page, 'get', mine)).json()) as { items: never[] }).items;
}

/** The account's spools as the backend has them, to check what a screen claims. */
export async function spoolsOnBackend(
  page: Page,
): Promise<{ remaining_weight_g: number; used_weight_g: number; comment: string | null }[]> {
  return (await backend(page, 'get', 'spools')).json();
}

/** The account's printers as the backend has them. */
export async function printersOnBackend(page: Page): Promise<{ id: number; name: string }[]> {
  return (await backend(page, 'get', 'physical-printers')).json();
}
