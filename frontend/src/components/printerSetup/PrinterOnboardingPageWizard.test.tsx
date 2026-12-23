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
  configure: vi.fn(),
  capabilities: new Set<string>(),
}));
const site = vi.hoisted(() => ({
  create: vi.fn(),
  get: vi.fn(),
  setupConnection: vi.fn(),
  issuePairingCode: vi.fn(),
  status: vi.fn(),
}));

vi.mock('../../utils/pluginBridge', () => ({
  TYPED_ADDRESS_CAPABILITY: 'printer-typed-address-v1',
  isPluginEmbed: () => true,
  pluginTakesTypedAddress: () => plugin.capabilities.has('printer-typed-address-v1'),
  requestPluginCapabilities: () => undefined,
  subscribeToPluginCapabilities: (listener: (capabilities: ReadonlySet<string>) => void) => {
    listener(plugin.capabilities);
    return () => undefined;
  },
  subscribeToLocalPrinterSetup: () => () => undefined,
  subscribeToBambuPairingCodeRequests: () => () => undefined,
  requestPrinterSetup: (...args: unknown[]) => plugin.setup(...args),
  configureLanBridgeInPlugin: (...args: unknown[]) => plugin.configure(...args),
}));

vi.mock('../../api/client', () => ({
  physicalPrintersAPI: {
    list: vi.fn().mockResolvedValue([]),
    create: site.create, get: site.get, setupConnection: site.setupConnection,
  },
  printerBridgeAPI: { issuePairingCode: site.issuePairingCode, status: site.status },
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
  beforeEach(() => {
    plugin.setup.mockReset();
    plugin.capabilities = new Set(['printer-setup-v1']);
  });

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
    expect(probes).toEqual([['probe', expect.objectContaining({ connectionRef: 'ref-klipper' })]]);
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

// Until 2026-12-23 the wizard asked for the address of a printer OrcaSlicer
// does not know, required it, and dropped it: such a printer never connected.
describe('a printer added by its address', () => {
  const EVIDENCE = {
    source_instance_id: 'desktop-instance-1', connection_ref: 'local-1', origin: 'local_manual',
    provider: 'moonraker', endpoint_token: 'a'.repeat(64),
  };
  const saved = (provider: string) => ({
    id: 7, name: 'Мастерская', printer_profile_ids: [], connectors: [], reports_feed: false,
    material_systems: [{ id: 9, name: 'Подача', kind: 'direct_feed', provider, capabilities: [],
      active: true, slots: [] }],
  });

  beforeEach(() => {
    vi.clearAllMocks();
    plugin.setup.mockReset();
    plugin.configure.mockReset();
    plugin.capabilities = new Set([
      'printer-setup-v1', 'printer-typed-address-v1', 'anycubic-lan-bridge', 'bambu-lan-bridge',
    ]);
    site.issuePairingCode.mockResolvedValue({
      pairing_code: 'FH-ABCDE-12345', expires_at: new Date(Date.now() + 600_000).toISOString(),
    });
    site.status.mockResolvedValue({ paired: false, last_observation_at: null });
  });

  async function addByAddress(connection: string, address: string) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <I18nextProvider i18n={i18n}>
        <QueryClientProvider client={client}>
          <PrinterOnboardingPageWizard onClose={vi.fn()} />
        </QueryClientProvider>
      </I18nextProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: ru.printerSetup.newDevice }));
    fireEvent.change(screen.getByPlaceholderText(ru.printerWizard.common.namePlaceholder), {
      target: { value: 'Мастерская' },
    });
    fireEvent.click(screen.getByRole('button', { name: ru.printerWizard.manual.next }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: connection } });
    // The last text field of the form is the address.
    fireEvent.change(screen.getByRole('textbox'), { target: { value: address } });
    fireEvent.click(screen.getByRole('button', { name: ru.printerSetup.save }));
    await screen.findByText('Проверим подключения');
  }

  const listed = { ok: true, candidates: [], discoveryComplete: true };

  it('is linked by the plugin at that address right after it is saved', async () => {
    plugin.setup.mockResolvedValue(listed);
    plugin.configure.mockResolvedValue({ ok: true, code: 'ok' });
    site.create.mockResolvedValue(saved('anycubic'));
    await addByAddress('anycubic', '192.168.1.60');
    fireEvent.click(screen.getByRole('button', { name: ru.printerWizard.connect.next }));

    await waitFor(() => expect(plugin.configure).toHaveBeenCalledWith(
      'anycubic', 7, 9, 'FH-ABCDE-12345', { host: '192.168.1.60' },
    ));
    // The site is told nothing about the address.
    expect(JSON.stringify(site.create.mock.calls)).not.toContain('192.168');
    // Linked once: the plugin remembers the address from here on.
    await waitFor(() => expect(site.status.mock.calls.length).toBeGreaterThan(1));
    expect(plugin.configure).toHaveBeenCalledTimes(1);
  });

  it('claims nothing about a Bambu printer that has not answered yet', async () => {
    plugin.setup.mockResolvedValue(listed);
    site.create.mockResolvedValue(saved('bambu'));
    await addByAddress('bambu', '192.168.1.70');
    fireEvent.click(screen.getByRole('button', { name: ru.printerWizard.connect.next }));

    expect(await screen.findByText(ru.printerWizard.equipment.afterConnection)).toBeInTheDocument();
    expect(screen.queryByText(ru.printerWizard.equipment.detected)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: ru.printerWizard.equipment.next }));
    expect(await screen.findByText(ru.printerWizard.review.feedAfterConnection)).toBeInTheDocument();
    expect(screen.getByText(ru.printerWizard.review.accountingLater)).toBeInTheDocument();
    expect(screen.queryByText(ru.printerWizard.review.accountingVerified)).toBeNull();
  });

  it('shows the feed unit the printer has named instead of asking for it', async () => {
    plugin.setup.mockResolvedValue(listed);
    plugin.configure.mockResolvedValue({ ok: true, code: 'ok' });
    site.create.mockResolvedValue(saved('anycubic'));
    site.status.mockResolvedValue({
      paired: true, provider: 'anycubic', last_observation_at: '2026-12-23T10:00:00Z',
    });
    const reporting = saved('anycubic');
    reporting.material_systems[0].slots = [0, 1, 2, 3].map((index) => ({
      id: 100 + index, provider_index: index, kind: 'slot', active: true, displayed: true,
      observation: { material: 'PLA', color_hex: '#ffffff' }, assignment: null,
      assignment_revision: 0,
    })) as never[];
    site.get.mockResolvedValue(reporting);
    await addByAddress('anycubic', '192.168.1.60');
    fireEvent.click(screen.getByRole('button', { name: ru.printerWizard.connect.next }));

    await screen.findByText(ru.printerWizard.equipment.detected);
    expect(screen.queryByText(ru.printerWizard.equipment.clarifyFeed)).not.toBeInTheDocument();
  });

  it('is checked, saved with what the plugin found and handed over to it when it runs Klipper', async () => {
    plugin.setup.mockImplementation((operation: string) => Promise.resolve(
      operation === 'list' ? listed
        : operation === 'probe'
          ? { ok: true, probeId: 'probe-1', provider: 'manual', connection: EVIDENCE }
          : { ok: true },
    ));
    site.create.mockResolvedValue(saved('manual'));
    site.get.mockResolvedValue(saved('manual'));
    await addByAddress('moonraker', 'voron.local');

    await within(card('Мастерская')).findByText('Принтер на связи');
    expect(plugin.setup).toHaveBeenCalledWith('probe', expect.objectContaining({ host: 'voron.local' }));

    fireEvent.click(screen.getByRole('button', { name: ru.printerWizard.connect.next }));
    await waitFor(() => expect(plugin.setup).toHaveBeenCalledWith('activate', {
      probeId: 'probe-1', physicalPrinterId: 7,
    }));
    expect(site.create.mock.calls[0][0].connection).toEqual(EVIDENCE);
    expect(JSON.stringify(site.create.mock.calls)).not.toContain('voron.local');
  });

  it('is asked again when the check has grown old before the card was saved', async () => {
    let probes = 0;
    plugin.setup.mockImplementation((operation: string, options?: { probeId?: string }) => {
      if (operation === 'list') return Promise.resolve(listed);
      if (operation === 'probe') {
        probes += 1;
        return Promise.resolve({ ok: true, probeId: `probe-${probes}`, provider: 'manual',
          connection: { ...EVIDENCE, connection_ref: `local-${probes}` } });
      }
      return Promise.resolve(options?.probeId === 'probe-2' ? { ok: true } : { ok: false, code: 'expired' });
    });
    site.create.mockResolvedValue(saved('manual'));
    site.get.mockResolvedValue(saved('manual'));
    site.setupConnection.mockResolvedValue(saved('manual'));
    await addByAddress('moonraker', '192.168.1.50');
    await within(card('Мастерская')).findByText('Принтер на связи');
    fireEvent.click(screen.getByRole('button', { name: ru.printerWizard.connect.next }));

    await waitFor(() => expect(plugin.setup).toHaveBeenCalledWith('activate', {
      probeId: 'probe-2', physicalPrinterId: 7,
    }));
    expect(site.setupConnection).toHaveBeenCalledWith(7, {
      connection: expect.objectContaining({ connection_ref: 'local-2' }),
    });
  });

  it('is not said to be checked by a plugin that cannot look at an address', async () => {
    plugin.capabilities = new Set(['printer-setup-v1']);
    plugin.setup.mockResolvedValue(listed);
    await addByAddress('moonraker', '192.168.1.50');

    await within(card('Мастерская')).findByText('Связь не проверялась');
    expect(plugin.setup.mock.calls.every(([operation]) => operation === 'list')).toBe(true);
  });
});
