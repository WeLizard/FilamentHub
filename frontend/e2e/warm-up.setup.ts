import { expect, test as setup } from '@playwright/test';

import { inRussian } from './support';

setup('the dev server has prepared the pages the scenarios open', async ({ page }) => {
  setup.setTimeout(180_000);
  await inRussian(page);
  for (const address of ['/', '/profile', '/embed?orca_dev_mock=1']) {
    await page.goto(address);
    await page.waitForLoadState('networkidle');
  }
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Войти' }).first()).toBeVisible();
});
