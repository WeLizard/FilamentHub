import { expect, test } from '@playwright/test';

import { emptyAccount, inRussian, printersOnBackend } from './support';

// OrcaSlicer is played by the page's own stand-in (?orca_dev_mock=1). It answers
// by the same written contract as the plugin (contracts/plugin-bridge.json), so
// the scenario checks the wizard, not OrcaSlicer and not a printer.
const WIZARD = '/profile?tab=printer-profiles&orca_dev_mock=1';

test.beforeEach(async ({ page }) => {
  await inRussian(page);
  await emptyAccount(page);
});
test.afterEach(async ({ page }) => emptyAccount(page));

test('the wizard adds the printers OrcaSlicer knows and says honestly which it reached', async ({ page }) => {
  await page.goto(WIZARD);
  await page.getByRole('button', { name: 'Добавить принтер' }).first().click();
  await expect(page.getByRole('heading', { name: 'Нашли ваши принтеры' })).toBeVisible();

  // Two printers are enough: one the plugin can ask (Klipper), one it cannot (Prusa).
  await page.getByRole('checkbox', { name: 'Выбрать Bambu Lab P2S' }).uncheck();
  await page.getByRole('checkbox', { name: 'Выбрать Snapmaker U1' }).uncheck();
  await page.getByRole('button', { name: 'Добавить выбранные · 2' }).click();

  const voron = page.getByRole('article').filter({ hasText: 'Voron 2.4 350' });
  const prusa = page.getByRole('article').filter({ hasText: 'Prusa MK4S' });

  // Before OrcaSlicer lets the plugin through, nobody is "online".
  await expect(page.getByText('0 из 2 на связи')).toBeVisible();
  await expect(voron).toContainText('Нужно разрешение OrcaSlicer');
  await expect(prusa).toContainText('Ещё не подключён');

  await page.getByRole('button', { name: 'Разрешить в Orca' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Разрешить', exact: true }).click();

  // The Klipper printer answered. The Prusa one was never asked, and the wizard
  // must not call that "online" or "not answering": it opens as the next one.
  await expect(voron).toContainText('На связи');
  await expect(voron).toContainText('Happy Hare · 4 гейта + обход');
  await expect(prusa).toContainText('Ещё не подключён');
  await expect(prusa).toContainText('Другой способ подключения');
  await expect(prusa).not.toContainText('Принтер не отвечает');
  await expect(page.getByText('1 из 2 на связи')).toBeVisible();
  // The two cards side by side: what each printer's connection is called.
  await expect(voron.locator('xpath=..')).toHaveScreenshot('printer-wizard-connections.png');

  await page.getByRole('button', { name: 'Подключить остальные позже' }).click();
  await expect(page.getByRole('heading', { name: 'Что подключено к принтерам' })).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Voron 2.4 350' })).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Prusa MK4S' })).toBeVisible();
  await expect(page.locator('main')).toContainText(/Катушки в слотах\s*0 из 5 назначено/);

  // The last step repeats the same truth: one printer checked, the other still to connect.
  await page.getByRole('button', { name: 'Дальше: проверка' }).click();
  await expect(page.getByRole('heading', { name: 'Подключены не все принтеры' })).toBeVisible();
  await expect(voron).toContainText('Связь проверена');
  await expect(prusa).toContainText('Подключить сейчас');
  await expect(prusa).not.toContainText('Связь проверена');

  await page.getByRole('button', { name: 'Завершить, остальные позже' }).click();
  await expect(page.getByText('Принтеры добавлены')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Все 2' })).toBeVisible();
  await expect(page.locator('main')).toContainText('Voron 2.4 350');
  await expect(page.locator('main')).toContainText('Prusa MK4S');
  const list = page
    .getByText('Катушки в слотах', { exact: true })
    .locator('xpath=ancestor::div[.//button[normalize-space()="Подключить"]][1]');
  await expect(list).toHaveScreenshot('printers-after-wizard.png');

  const saved = (await printersOnBackend(page)).map((printer) => printer.name).sort();
  expect(saved).toEqual(['Prusa MK4S', 'Voron 2.4 350']);
});
