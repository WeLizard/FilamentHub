import { expect, test } from '@playwright/test';

import { emptyAccount, inRussian, presetsOnBackend } from './support';

const NAME = 'Browser scenario profile';

test.beforeEach(async ({ page }) => {
  await inRussian(page);
  await emptyAccount(page);
});
test.afterEach(async ({ page }) => emptyAccount(page));

test('a filament profile is written by hand, shows in the profile and is removed', async ({ page }) => {
  await page.goto('/profile?tab=presets');
  await page.getByRole('button', { name: 'Новый пресет' }).first().click();
  const form = page.getByRole('dialog', { name: 'Создать новый пресет' });

  // The material comes from the catalogue: type, then take the first PLA offered.
  await form.getByPlaceholder('Например: ThermPlast PLA Красный').fill('PLA');
  await page.getByRole('button', { name: /\sPLA$/ }).first().click();
  await form.getByPlaceholder('Например: PLA Standard').fill(NAME);
  await form.getByRole('spinbutton').nth(0).fill('215');
  await form.getByRole('spinbutton').nth(1).fill('65');
  await form.getByRole('button', { name: 'Создать', exact: true }).click();
  await expect(form).toBeHidden();

  // The profile is in the person's own list with the numbers they typed,
  // and the backend holds the same numbers.
  const profiles = page.getByRole('main');
  await expect(profiles.getByRole('heading', { name: NAME })).toBeVisible();
  await expect(profiles.getByRole('button', { name: 'Мои1' })).toBeVisible();
  await expect(profiles).toContainText(/Сопло:\s*215°C\s*Стол:\s*65°C/);
  expect(await presetsOnBackend(page)).toMatchObject([{ name: NAME, extruder_temp: 215, bed_temp: 65 }]);

  await profiles.getByRole('button', { name: 'Удалить' }).click();
  const confirm = page.getByRole('dialog', { name: 'Подтвердите удаление' });
  await confirm.getByRole('button', { name: 'Удалить' }).click();
  await expect(confirm).toBeHidden();

  await expect(profiles.getByRole('heading', { name: NAME })).toBeHidden();
  expect(await presetsOnBackend(page)).toHaveLength(0);
});
