import { expect, test } from '@playwright/test';

import { account, inRussian, serverSessionIsOpen, signIn, submitSignIn } from './support';

test.beforeEach(async ({ page }) => inRussian(page));

test('a person signs in, sees their own profile and signs out for good', async ({ page }) => {
  await signIn(page);

  await page.goto('/profile');
  await expect(page.getByRole('main').getByText(account.username, { exact: true })).toBeVisible();
  expect(await serverSessionIsOpen(page)).toBe(true);

  // The worst moment to lose the connection: the request that closes the
  // session never reaches the server. The header says "Sign in" at once, yet
  // the browser still holds cookies the server accepts.
  await page.route('**/api/v1/auth/logout', (route) => route.abort(), { times: 1 });
  const lost = page.waitForEvent('requestfailed', (request) => request.url().includes('/auth/logout'));
  await page.getByRole('button', { name: 'Выйти' }).click();
  await expect(page.getByRole('button', { name: 'Войти' }).first()).toBeVisible();
  await lost;
  expect(await serverSessionIsOpen(page)).toBe(true);

  // Whoever opens the site in this browser next must not find the person
  // signed in: the page finishes the sign-out and does not pick the session up.
  await page.goto('/profile');
  await expect(page.getByRole('button', { name: 'Войти' }).first()).toBeVisible();
  await expect(page.getByText(account.username, { exact: true })).toBeHidden();
  await expect.poll(() => serverSessionIsOpen(page)).toBe(false);
  // The person left on their own: the page asks to sign in and does not claim
  // that a session ran out.
  await expect(page.getByRole('heading', { name: 'Требуется вход в аккаунт' })).toBeVisible();
  await expect(page.getByText('Сессия истекла')).toBeHidden();
});

test('a wrong password is refused and nobody is signed in', async ({ page }) => {
  expect(await submitSignIn(page, 'not-the-password')).toBe(401);

  // The form stays open; the header still offers to sign in.
  await expect(page.getByPlaceholder('эл. почта или логин')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Выйти' })).toBeHidden();
});

test('inside OrcaSlicer the account name opens the menu that signs out', async ({ page }) => {
  await signIn(page);
  await page.goto('/embed?tab=spools&orca_dev_mock=1');

  const panel = page.getByTestId('orca-plugin-toolbar');
  const name = panel.getByRole('button', { name: new RegExp(`^${account.username}`) });
  await expect(name).toBeVisible();
  // The preset counter stands next to the name and is not part of the button.
  await expect(panel.getByTestId('orca-plugin-account-stats')).toHaveText(/^Пресеты: \d+/);
  await expect(panel.getByText('Выйти')).toBeHidden();

  await name.click();
  const menu = panel.getByRole('menu');
  await expect(menu).toBeVisible();

  // The menu hangs right under the name, not somewhere else on the panel.
  const nameBox = (await name.boundingBox())!;
  const menuBox = (await menu.boundingBox())!;
  expect(Math.abs(menuBox.x - nameBox.x)).toBeLessThan(2);
  expect(menuBox.y).toBeGreaterThanOrEqual(nameBox.y + nameBox.height);
  expect(menuBox.y - (nameBox.y + nameBox.height)).toBeLessThan(12);

  // Two pictures of their own boxes: the page under the panel loads at its own
  // pace and must not get into them.
  await expect(panel).toHaveScreenshot('orca-panel.png');
  await expect(menu).toHaveScreenshot('orca-panel-account-menu.png');
  const asked = page.waitForRequest((request) => request.url().includes('/auth/logout'));
  await menu.getByRole('menuitem', { name: 'Выйти' }).click();

  await expect(panel.getByRole('button', { name: 'Войти' })).toBeVisible();

  // The panel says "Sign in" before the server has answered. Closing it right
  // then must not leave the session open on the server.
  await asked;
  await page.close();
  await expect.poll(() => serverSessionIsOpen(page)).toBe(false);
});
