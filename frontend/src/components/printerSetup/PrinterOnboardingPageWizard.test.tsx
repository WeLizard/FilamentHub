import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createInstance, type i18n as I18n } from 'i18next';
import { StrictMode } from 'react';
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
  assignSlot: vi.fn(),
  update: vi.fn(),
  issuePairingCode: vi.fn(),
  status: vi.fn(),
  list: vi.fn().mockResolvedValue([]),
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
  configureBambuBridgeInPlugin: () => Promise.resolve({ ok: false, code: 'unavailable' }),
  answerBambuPairingCodeRequest: () => undefined,
  openSitePathInBrowser: () => undefined,
}));

vi.mock('../../api/client', () => ({
  physicalPrintersAPI: {
    list: site.list,
    create: site.create, get: site.get, setupConnection: site.setupConnection,
    assignSlot: site.assignSlot, update: site.update,
  },
  printerBridgeAPI: { issuePairingCode: site.issuePairingCode, status: site.status },
  spoolsAPI: { list: vi.fn().mockResolvedValue([]) },
  presetsAPI: { list: vi.fn().mockResolvedValue({ items: [], total: 0 }) },
  devicesAPI: {},
}));

// What the plugin's list holds: no address for anything it found, and one
// printer of a kind it does not ask by itself.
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
  await screen.findByText('Подключим принтеры');
}

const card = (name: string) => screen.getByRole('heading', { name }).closest('article') as HTMLElement;

it('matches a printer saved on the site without asking the plugin for a second list', async () => {
  let resolvePrinters!: (printers: { id: number; name: string }[]) => void;
  site.list.mockReturnValueOnce(new Promise((resolve) => { resolvePrinters = resolve; }));
  plugin.capabilities = new Set(['printer-setup-v1']);
  answer({ ok: true });
  render(
    <I18nextProvider i18n={i18n}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <PrinterOnboardingPageWizard onClose={vi.fn()} />
      </QueryClientProvider>
    </I18nextProvider>,
  );
  await screen.findByRole('heading', { name: 'Voron' });
  await act(async () => { resolvePrinters([{ id: 7, name: 'Voron' }]); });
  await within(card('Voron')).findByText(ru.printerWizard.choose.alreadyAdded);
  expect(plugin.setup.mock.calls.filter(([operation]) => operation === 'list')).toHaveLength(1);
});

describe('the connection step of the printer wizard', () => {
  beforeEach(() => {
    plugin.setup.mockReset();
    plugin.capabilities = new Set(['printer-setup-v1']);
  });

  it('checks the Klipper printer and does not call the other one dead', async () => {
    answer({ ok: true, probeId: 'probe-1', provider: 'manual' });
    await openConnectionStep();

    await within(card('Voron')).findByText('На связи');
    // Nothing has asked the Prusa printer: it is its turn now.
    expect(within(card('Prusa')).getByText('Ещё не подключён')).toBeInTheDocument();
    expect(screen.queryByText('Принтер не отвечает')).not.toBeInTheDocument();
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
    fireEvent.click(screen.getByRole('button', { name: ru.printerSetup.save }));
    await screen.findByText(ru.printerWizard.connect.heading.connect);
    if (address) await connectAt(address);
  }

  const connectButton = () => screen.getByRole('button', { name: ru.printerWizard.connect.connect });
  /** Type the address where the step asks for it, and press the only button. */
  async function connectAt(address: string) {
    fireEvent.change(screen.getByRole('textbox', { name: /адрес/i }), { target: { value: address } });
    await act(async () => { fireEvent.click(connectButton()); });
  }

  const listed = { ok: true, candidates: [], discoveryComplete: true };

  it('is not sent anywhere while nobody knows where it is', async () => {
    plugin.setup.mockResolvedValue(listed);
    await addByAddress('anycubic', '');
    fireEvent.click(connectButton());

    expect(await screen.findByRole('alert')).toHaveTextContent(ru.printerWizard.guide.common.addressMissing);
    expect(plugin.configure).not.toHaveBeenCalled();
    expect(site.create).not.toHaveBeenCalled();
  });

  // Until 2026-12-23 a make picked by mistake stayed on the saved card, and the
  // plugin went on asking the printer in the wrong protocol without a word.
  it('is asked as another make when the first one was picked by mistake', async () => {
    plugin.setup.mockResolvedValue(listed);
    plugin.capabilities.add('sdcp-lan-bridge');
    plugin.configure.mockImplementation((provider: string) => Promise.resolve(
      provider === 'sdcp' ? { ok: true, code: 'ok' } : { ok: false, code: 'unreachable' },
    ));
    site.create.mockResolvedValue(saved('anycubic'));
    site.get.mockResolvedValue(saved('anycubic'));
    site.setupConnection.mockResolvedValue(saved('sdcp'));
    await addByAddress('anycubic', '192.168.1.60');
    await screen.findByRole('alert');

    fireEvent.click(screen.getByRole('button', { name: ru.printerWizard.connect.otherWay }));
    const dialog = within(screen.getByRole('dialog'));
    fireEvent.change(dialog.getByRole('combobox'), { target: { value: 'sdcp' } });
    fireEvent.click(dialog.getByRole('button', { name: ru.common.save }));
    // The address typed for the first make is still there.
    const retry = await screen.findByRole('button', { name: ru.printerWizard.connect.connect });
    await act(async () => { fireEvent.click(retry); });

    await waitFor(() => expect(plugin.configure).toHaveBeenLastCalledWith(
      'sdcp', 7, 9, 'FH-ABCDE-12345', { host: '192.168.1.60' },
    ));
    expect(site.setupConnection).toHaveBeenCalledWith(7, expect.objectContaining({
      material_system_id: 9, material_system_update: expect.objectContaining({ provider: 'sdcp' }),
    }));
  });

  it('is linked by the plugin at that address right after it is saved', async () => {
    plugin.setup.mockResolvedValue(listed);
    plugin.configure.mockResolvedValue({ ok: true, code: 'ok' });
    site.create.mockResolvedValue(saved('anycubic'));
    await addByAddress('anycubic', '192.168.1.60');

    await waitFor(() => expect(plugin.configure).toHaveBeenCalledWith(
      'anycubic', 7, 9, 'FH-ABCDE-12345', { host: '192.168.1.60' },
    ));
    // The site is told nothing about the address.
    expect(JSON.stringify(site.create.mock.calls)).not.toContain('192.168');
    // Linked once: the plugin remembers the address from here on.
    await waitFor(() => expect(site.status).toHaveBeenCalled());
    expect(plugin.configure).toHaveBeenCalledTimes(1);
  });

  it('claims nothing about a Bambu printer that has not answered yet', async () => {
    plugin.setup.mockResolvedValue(listed);
    site.create.mockResolvedValue(saved('bambu'));
    await addByAddress('bambu', '');
    fireEvent.click(screen.getByRole('button', { name: ru.printerWizard.connect.later }));

    expect(await screen.findByText(ru.printerWizard.equipment.afterConnection)).toBeInTheDocument();
    expect(screen.queryByText(ru.printerWizard.equipment.detected)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: ru.printerWizard.equipment.next }));
    expect(await screen.findByText(ru.printerWizard.review.unconnected.title)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: ru.printerWizard.review.finishUnconnected })).toBeInTheDocument();
    expect(screen.queryByText(ru.printerWizard.review.accountingVerified)).toBeNull();
    // The way back to the instructions is on the same screen.
    fireEvent.click(screen.getByRole('button', { name: ru.printerWizard.review.connectNow }));
    expect(await screen.findByText(ru.printerWizard.connect.heading.connect)).toBeInTheDocument();
  });

  it('shows the feed unit the printer has named instead of asking for it', async () => {
    plugin.setup.mockResolvedValue(listed);
    plugin.configure.mockResolvedValue({ ok: true, code: 'ok' });
    site.create.mockResolvedValue(saved('anycubic'));
    site.status.mockResolvedValue({
      paired: true, provider: 'anycubic', last_observation_at: new Date().toISOString(),
    });
    const reporting = saved('anycubic');
    reporting.material_systems[0].slots = [0, 1, 2, 3].map((index) => ({
      id: 100 + index, provider_index: index, kind: 'slot', active: true, displayed: true,
      observation: { material: 'PLA', color_hex: '#ffffff' }, assignment: null,
      assignment_revision: 0,
    })) as never[];
    site.get.mockResolvedValue(reporting);
    await addByAddress('anycubic', '192.168.1.60');
    const next = await screen.findByRole('button', { name: ru.printerWizard.connect.next });
    await act(async () => { fireEvent.click(next); });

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

    await within(card('Мастерская')).findByText('На связи');
    expect(plugin.setup).toHaveBeenCalledWith('probe', expect.objectContaining({ host: 'voron.local' }));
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

    await waitFor(() => expect(plugin.setup).toHaveBeenCalledWith('activate', {
      probeId: 'probe-2', physicalPrinterId: 7,
    }));
    expect(site.setupConnection).toHaveBeenCalledWith(7, {
      connection: expect.objectContaining({ connection_ref: 'local-2' }),
    });
  });

  it('is not called connected by a plugin that cannot take an address', async () => {
    plugin.capabilities = new Set(['printer-setup-v1']);
    plugin.setup.mockResolvedValue(listed);
    await addByAddress('moonraker', '');

    expect(within(card('Мастерская')).getByText('Ещё не подключён')).toBeInTheDocument();
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(screen.getByText(ru.printerWizard.guide.common.addressInOrca)).toBeInTheDocument();
    expect(plugin.setup.mock.calls.every(([operation]) => operation === 'list')).toBe(true);
  });

  // The last step used to write back the spools the wizard had read when it
  // opened, over the ones put in while it was open.
  it('leaves the spools of a saved printer alone when the setup is finished', async () => {
    plugin.setup.mockResolvedValue(listed);
    const printer = saved('manual');
    printer.material_systems[0].slots = [{
      id: 100, provider_index: 0, kind: 'external', active: true, displayed: true,
      assignment: { spool_id: 41, preset_id: null, source: 'manual', source_ts: '2026-12-23T10:00:00Z' },
      legacy_projection: null, assignment_revision: 3,
    }] as never[];
    site.get.mockResolvedValue(printer);
    const onCompleted = vi.fn();
    render(
      <I18nextProvider i18n={i18n}>
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <PrinterOnboardingPageWizard onClose={vi.fn()} onCompleted={onCompleted} physicalPrinter={printer as never} />
        </QueryClientProvider>
      </I18nextProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: ru.printerWizard.connect.next }));
    fireEvent.click(await screen.findByRole('button', { name: ru.printerWizard.equipment.next }));
    fireEvent.click(await screen.findByRole('button', { name: ru.printerWizard.review.finish }));

    await waitFor(() => expect(onCompleted).toHaveBeenCalledWith([7]));
    expect(site.assignSlot).not.toHaveBeenCalled();
  });
});

// A printer taken from OrcaSlicer's profiles is a card with a name only. The
// step used to tell the person who pressed "Connect" that there is nothing to connect.
describe('a printer whose make nobody has named', () => {
  const nameless = (name: string) => ({
    id: 7, name, printer_profile_ids: [], connectors: [], reports_feed: false, material_systems: [],
  });

  beforeEach(() => {
    vi.clearAllMocks();
    plugin.setup.mockReset();
    plugin.capabilities = new Set(['printer-setup-v1', 'printer-typed-address-v1', 'bambu-lan-bridge']);
  });

  function connect(name: string) {
    const onClose = vi.fn();
    render(
      <StrictMode>
        <I18nextProvider i18n={i18n}>
          <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
            <PrinterOnboardingPageWizard onClose={onClose} physicalPrinter={nameless(name) as never} />
          </QueryClientProvider>
        </I18nextProvider>
      </StrictMode>,
    );
    return onClose;
  }

  it('is not asked about when OrcaSlicer knows it, and gets out of an outdated list', async () => {
    let known = 'ref-old';
    plugin.setup.mockImplementation((operation: string, options?: { connectionRef?: string }) => (
      operation === 'list'
        ? Promise.resolve({ ok: true, candidates: [{ ...FOUND[0], connectionRef: known }] })
        : Promise.resolve({ ok: false, code: options?.connectionRef === 'ref-new' ? 'offline' : 'connection_not_found' })
    ));
    connect('Voron');
    expect(await screen.findByText(ru.printerWizard.connect.status.stale)).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(plugin.setup.mock.calls.map(([operation]) => operation)).toEqual(['list', 'probe']);

    known = 'ref-new';
    fireEvent.click(screen.getByRole('button', { name: ru.printerWizard.connect.refreshList }));
    expect(await screen.findByText(ru.printerWizard.connect.status.offline)).toBeInTheDocument();
    expect(plugin.setup.mock.calls.map(([operation]) => operation)).toEqual(['list', 'probe', 'list', 'probe']);
  });

  it('is asked about once, and stays as it was when there is no answer', async () => {
    plugin.setup.mockResolvedValue({ ok: true, candidates: FOUND });
    const onClose = connect('Мастерская');
    const dialog = within(await screen.findByRole('dialog'));
    expect(dialog.getByRole('button', { name: ru.printerWizard.manual.next })).toBeDisabled();
    fireEvent.click(dialog.getByRole('button', { name: ru.common.cancel }));

    fireEvent.click(screen.getByRole('button', { name: ru.printerWizard.connect.later }));
    fireEvent.click(screen.getByRole('button', { name: ru.printerSetup.pageFlow.continueLater }));
    expect(onClose).toHaveBeenCalledTimes(2);
    expect(site.setupConnection).not.toHaveBeenCalled();
  });

  it('is guided by its make as soon as the person names it', async () => {
    plugin.setup.mockResolvedValue({ ok: true, candidates: FOUND });
    connect('Мастерская');
    const dialog = within(await screen.findByRole('dialog'));
    fireEvent.change(dialog.getByRole('combobox'), { target: { value: 'bambu' } });
    fireEvent.click(dialog.getByRole('button', { name: ru.printerWizard.manual.next }));

    expect(await screen.findByText(ru.printerWizard.guide.bambu.subtitle)).toBeInTheDocument();
  });
});
