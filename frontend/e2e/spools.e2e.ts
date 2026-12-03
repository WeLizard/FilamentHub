import { expect, test, type Locator, type Page } from '@playwright/test';

import { emptyAccount, inRussian, spoolsOnBackend } from './support';

const COMMENT = 'browser scenario spool';

test.beforeEach(async ({ page }) => {
  await inRussian(page);
  await emptyAccount(page);
});
test.afterEach(async ({ page }) => emptyAccount(page));

/** Add a 1000 g PLA spool from the catalogue and open the tab it lands on. */
async function addSpool(page: Page): Promise<Locator> {
  await page.goto('/profile?tab=spools');
  await page.getByRole('button', { name: 'Добавить катушку' }).first().click();
  const dialog = page.getByRole('dialog', { name: 'Добавить катушку' });

  // The material buttons search the whole catalogue, not the page already loaded:
  // PLA used to answer "no matches" while the first page was all ABS.
  await dialog.getByRole('button', { name: 'PLA', exact: true }).click();
  const material = dialog.getByRole('button', { name: /Добавить катушку$/ }).first();
  await expect(material).toContainText('PLA');
  await material.click();

  await dialog.getByRole('textbox').nth(0).fill('1000');
  await dialog.getByPlaceholder('необязательно').last().fill(COMMENT);
  await dialog.getByRole('button', { name: 'Добавить', exact: true }).click();
  await expect(dialog).toBeHidden();

  await page.getByRole('button', { name: /^В запасе/ }).click();
  const card = page
    .getByText(COMMENT, { exact: true })
    .locator('xpath=ancestor::div[.//button[normalize-space()="Удалить"]][1]');
  await expect(card).toBeVisible();
  return card;
}

test('a spool is added from the catalogue, written off by hand and removed', async ({ page }) => {
  const card = await addSpool(page);
  await expect(page.getByRole('button', { name: 'В запасе 1' })).toBeVisible();
  await expect(card).toContainText('Использовано: 0 г / 1000 г');

  // Write 120 g off: the card, the history and the backend agree on what is left.
  await card.getByRole('button', { name: 'Списать' }).click();
  const writeOff = page.getByRole('dialog', { name: 'Списать вес с катушки' });
  await expect(writeOff).toContainText('Остаток: 1000 г');
  await writeOff.getByRole('spinbutton').fill('120');
  await writeOff.getByRole('button', { name: 'Списать' }).click();
  await expect(writeOff).toBeHidden();

  await expect(card).toContainText('Использовано: 120 г / 1000 г');
  await expect(card).toContainText('880 г');
  const [stored] = await spoolsOnBackend(page);
  expect(stored).toMatchObject({ remaining_weight_g: 880, used_weight_g: 120, comment: COMMENT });

  await expect(card).toHaveScreenshot('spool-card-after-write-off.png', {
    // The material comes from the dev catalogue and differs between databases.
    mask: [card.locator('p').nth(0), card.locator('p').nth(1)],
  });

  await card.getByRole('button', { name: 'Расход' }).click();
  const history = page.getByRole('dialog', { name: /^Расход/ });
  await expect(history).toContainText('Списано 120 г из 1000 г · записей: 1');
  await expect(history).toContainText(/120 г\s*вручную\s*→\s*880 г/);
  await history.getByRole('button', { name: 'Закрыть' }).click();

  // Removing asks about the spool — it used to ask about a printer's material system.
  await card.getByRole('button', { name: 'Удалить' }).click();
  const confirm = page.getByRole('dialog', { name: 'Подтвердите удаление' });
  await expect(confirm).toContainText('Удалить эту катушку?');
  await confirm.getByRole('button', { name: 'Удалить' }).click();
  await expect(confirm).toBeHidden();

  await expect(page.getByRole('button', { name: 'В запасе 0' })).toBeVisible();
  expect(await spoolsOnBackend(page)).toHaveLength(0);
});

test('more than is left on the spool cannot be written off', async ({ page }) => {
  const card = await addSpool(page);

  await card.getByRole('button', { name: 'Списать' }).click();
  const writeOff = page.getByRole('dialog', { name: 'Списать вес с катушки' });
  const amount = writeOff.getByRole('spinbutton');
  await amount.fill('1500');
  await writeOff.getByRole('button', { name: 'Списать' }).click();

  // The field itself refuses the number: the form is not sent and stays open.
  expect(await amount.evaluate((field: HTMLInputElement) => field.validity.rangeOverflow)).toBe(true);
  await expect(writeOff).toBeVisible();
  const [stored] = await spoolsOnBackend(page);
  expect(stored).toMatchObject({ remaining_weight_g: 1000, used_weight_g: 0 });
});
