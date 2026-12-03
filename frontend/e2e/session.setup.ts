import { test as setup } from '@playwright/test';

import { inRussian, sessionFile, signIn } from './support';

setup('the scenarios account is signed in', async ({ page }) => {
  await inRussian(page);
  await signIn(page);
  await page.context().storageState({ path: sessionFile });
});
