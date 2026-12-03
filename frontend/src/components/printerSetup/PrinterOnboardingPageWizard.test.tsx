import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createInstance, type i18n as I18n } from 'i18next';
import { I18nextProvider } from 'react-i18next';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import ru from '../../locales/ru/translation.json';
import { PrinterOnboardingPageWizard } from './PrinterOnboardingPageWizard';

// The screen is read in Russian through the real catalog, so every text below
// is what a Russian-speaking person sees, plural forms included.
let i18n: I18n;
beforeAll(async () => {
  i18n = createInstance();
  await i18n.init({
    lng: 'ru',
    resources: { ru: { translation: ru } },
    interpolation: { escapeValue: false },
  });
});

// The wizard people open from "My printers". The plugin is the only thing
// faked: it answers the list and the probe as the real one does.
const plugin = vi.hoisted(() => ({
  setup: vi.fn(),
}));

vi.mock('../../utils/pluginBridge', () => ({
  isPluginEmbed: () => true,
  requestPluginCapabilities: () => undefined,
  subscribeToPluginCapabilities: (listener: (capabilities: ReadonlySet<string>) => void) => {
    listener(new Set(['printer-setup-v1']));
    return () => undefined;
  },
  requestPrinterSetup: (...args: unknown[]) => plugin.setup(...args),
}));

vi.mock('../../api/client', () => ({
  physicalPrintersAPI: { list: vi.fn().mockResolvedValue([]) },
  spoolsAPI: { list: vi.fn().mockResolvedValue([]) },
  presetsAPI: { list: vi.fn().mockResolvedValue({ items: [], total: 0 }) },
  devicesAPI: {},
}));

// What the plugin's list holds: no address for anything it found, and one
// printer of a kind it does not probe at this step.
const FOUND = [
  { connectionRef: 'ref-klipper', label: 'Voron', physicalPrinterId: null, provider: 'moonraker', printerModel: 'Voron 2.4 350' },
  { connectionRef: 'ref-prusa', label: 'Prusa', physicalPrinterId: null, provider: 'prusalink', printerModel: 'Original Prusa MK4S' },
];

function answer(probe: Record<string, unknown>) {
  plugin.setup.mockImplementation((operation: string, options?: { connectionRef?: string }) => {
    if (operation === 'list') return Promise.resolve({ ok: true, candidates: FOUND, discoveryComplete: true });
    // The real plugin knows only Klipper connections here.
    if (options?.connectionRef !== 'ref-klipper') {
      return Promise.resolve({ ok: false, code: 'connection_not_found' });
    }
    return Promise.resolve(probe);
  });
}

async function openConnectionStep() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <I18nextProvider i18n={i18n}>
      <QueryClientProvider client={client}>
        <PrinterOnboardingPageWizard onClose={vi.fn()} />
      </QueryClientProvider>
    </I18nextProvider>,
  );
  const next = await screen.findByRole('button', { name: /Добавить выбранные · 2/ });
  // Nothing found by the plugin is shown as missing an address.
  expect(screen.queryByText('Адрес нужно указать')).not.toBeInTheDocument();
  fireEvent.click(next);
  await screen.findByText('Проверим подключения');
}

const card = (name: string) => screen.getByRole('heading', { name }).closest('article') as HTMLElement;

describe('the connection step of the printer wizard', () => {
  beforeEach(() => plugin.setup.mockReset());

  it('checks the Klipper printer and does not call the other one dead', async () => {
    answer({ ok: true, probeId: 'probe-1', provider: 'manual' });
    await openConnectionStep();

    await within(card('Voron')).findByText('Принтер на связи');
    // The Prusa printer is connected on the next step; nothing asked it.
    expect(within(card('Prusa')).getByText('Связь не проверялась')).toBeInTheDocument();
    expect(screen.queryByText('Принтер не отвечает')).not.toBeInTheDocument();
    expect(screen.queryByText('Нужен адрес принтера')).not.toBeInTheDocument();
    expect(screen.getByText('1 из 2 на связи')).toBeInTheDocument();

    const probes = plugin.setup.mock.calls.filter(([operation]) => operation === 'probe');
    expect(probes).toEqual([['probe', { connectionRef: 'ref-klipper' }]]);
  });

  it('says so when the printer really does not answer', async () => {
    answer({ ok: false, code: 'unreachable' });
    await openConnectionStep();

    await within(card('Voron')).findByText('Принтер не отвечает');
    expect(screen.getByText('0 из 2 на связи')).toBeInTheDocument();
  });

  it('asks to refresh the list when OrcaSlicer no longer has the printer in it', async () => {
    answer({ ok: false, code: 'connection_not_found' });
    await openConnectionStep();

    await within(card('Voron')).findByText('Список принтеров устарел');
    expect(screen.queryByText('Принтер не отвечает')).not.toBeInTheDocument();

    fireEvent.click(within(card('Voron')).getByRole('button', { name: 'Обновить список' }));
    await waitFor(() =>
      expect(plugin.setup.mock.calls.filter(([operation]) => operation === 'list')).toHaveLength(2),
    );
  });
});
