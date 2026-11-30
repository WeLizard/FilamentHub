import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const listMock = vi.fn();
const assignSlotMock = vi.fn();
const invalidateQueriesMock = vi.fn();

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, unknown>) => {
      if (key === 'presetSlots.modal.providerInfoWithAge') {
        return `${options?.provider} · ${options?.age}: ${options?.observation}`;
      }
      if (key === 'presetSlots.sourceConflict.description') {
        return `${key}:${options?.fields}`;
      }
      if (key === 'presetSlots.sourceConflict.selected') {
        return `${key}:${options?.source}`;
      }
      return key;
    },
    i18n: { language: 'en' },
  }),
}));

vi.mock('@tanstack/react-query', () => ({
  useQueryClient: () => ({
    invalidateQueries: invalidateQueriesMock,
  }),
  useQuery: ({ queryFn }: { queryFn: (context: { signal: AbortSignal }) => Promise<unknown> }) => {
    void queryFn({ signal: new AbortController().signal });
    return { data: { items: [] }, isLoading: false };
  },
}));

vi.mock('../api/client', () => ({
  presetsAPI: {
    list: listMock,
  },
  physicalPrintersAPI: {
    assignSlot: assignSlotMock,
  },
  savedPresetsAPI: {
    list: vi.fn().mockResolvedValue({ items: [] }),
  },
}));

vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 1 } }),
}));

vi.mock('../components/Toast', () => ({
  toast: {
    success: vi.fn(),
    info: vi.fn(),
    error: vi.fn(),
  },
}));

describe('PresetAssignModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listMock.mockResolvedValue({ items: [] });
    assignSlotMock.mockResolvedValue({
      material_systems: [{
        id: 2,
        provider: 'manual',
        slots: [{ id: 10 }],
      }],
    });
    invalidateQueriesMock.mockResolvedValue(undefined);
  });

  it('should_request_presets_without_user_id_filter', async () => {
    const { PresetAssignModal } = await import('../components/presetSlots/PresetAssignModal');

    render(
      <PresetAssignModal
        isOpen
        gateIndex={0}
        gate={null}
        physicalPrinterId={1}
        materialSystemId={2}
        materialSlotId={10}
        assignmentRevision={0}
        expectedSpoolId={null}
        deviceName="Device"
        systemName="MMU"
        provider="manual"
        spools={[]}
        onClose={vi.fn()}
        onAssigned={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(listMock).toHaveBeenCalled();
    });

    const firstCall = listMock.mock.calls[0][0] as Record<string, unknown>;
    expect(firstCall).not.toHaveProperty('user_id');
    expect(firstCall).toMatchObject({
      page: 1,
      size: 50,
      active_only: true,
    });
  });

  it('exposes one dialog region named by the slot heading', async () => {
    const { PresetAssignModal } = await import('../components/presetSlots/PresetAssignModal');

    render(
      <PresetAssignModal
        isOpen
        gateIndex={0}
        gate={null}
        physicalPrinterId={1}
        materialSystemId={2}
        materialSlotId={10}
        assignmentRevision={0}
        expectedSpoolId={null}
        deviceName="Device"
        systemName="MMU"
        provider="manual"
        spools={[]}
        onClose={vi.fn()}
        onAssigned={vi.fn()}
      />
    );

    expect(screen.getAllByRole('dialog')).toHaveLength(1);
    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    expect(dialog).toHaveAccessibleName('presetSlots.modal.title');
  });

  it('refreshes both standalone and profile spool caches after assignment', async () => {
    const { PresetAssignModal } = await import('../components/presetSlots/PresetAssignModal');

    render(
      <PresetAssignModal
        isOpen
        gateIndex={0}
        gate={null}
        physicalPrinterId={1}
        materialSystemId={2}
        materialSlotId={10}
        assignmentRevision={0}
        expectedSpoolId={null}
        deviceName="Device"
        systemName="MMU"
        provider="happy_hare"
        spools={[
          {
            id: 23,
            user_id: 1,
            filament_id: null,
            initial_weight_g: 1000,
            used_weight_g: 123,
            remaining_weight_g: 877,
            remaining_pct: 87.7,
            state: 'shelf',
            source: 'manual',
            price: null,
            currency: null,
            lot_nr: null,
            comment: null,
            extra: null,
            filament: null,
            created_at: '2026-07-30T00:00:00Z',
            updated_at: '2026-07-30T00:00:00Z',
            last_used_at: null,
          },
        ]}
        onClose={vi.fn()}
        onAssigned={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByText('profilePage.spoolNoFilament'));
    fireEvent.click(screen.getByText('presetSlots.modal.assign'));

    await waitFor(() => {
      expect(assignSlotMock).toHaveBeenCalledWith(1, 10, {
        expected_revision: 0,
        expected_spool_id: null,
        preset_id: null,
        spool_id: 23,
      });
    });
    expect(invalidateQueriesMock).toHaveBeenCalledWith({
      queryKey: ['physical-printers'],
    });
    expect(invalidateQueriesMock).toHaveBeenCalledWith({ queryKey: ['spools'] });
    expect(invalidateQueriesMock).toHaveBeenCalledWith({
      queryKey: ['user-spools'],
    });
  });

  it('keeps an online assignment saved when the installed host lacks delivery capability', async () => {
    const { PresetAssignModal } = await import('../components/presetSlots/PresetAssignModal');
    const { toast } = await import('../components/Toast');
    const onAssigned = vi.fn();
    const sourceTs = '2026-09-05T12:00:00Z';
    assignSlotMock.mockResolvedValue({
      id: 1,
      material_systems: [{
        id: 2,
        provider: 'bambu',
        slots: [{
          id: 10,
          provider_index: 0,
          assignment_revision: 4,
          assignment: { preset_id: 41, spool_id: 23, source_ts: sourceTs },
        }],
      }],
    });

    render(
      <PresetAssignModal
        isOpen
        gateIndex={0}
        gate={{ id: 10, gate_index: 0, preset_id: 41, spool_id: null,
          source: 'web_manual', source_ts: sourceTs, is_active: true,
          hh_material: null, hh_color_hex: null, hh_status: null, updated_at: sourceTs }}
        physicalPrinterId={1}
        materialSystemId={2}
        materialSlotId={10}
        assignmentRevision={3}
        expectedSpoolId={null}
        deviceName="Bambu"
        systemName="AMS"
        provider="bambu"
        spools={[{
          id: 23, user_id: 1, filament_id: null, initial_weight_g: 1000,
          used_weight_g: 0, remaining_weight_g: 1000, remaining_pct: 100,
          state: 'shelf', source: 'manual', price: null, currency: null,
          lot_nr: null, comment: null, extra: null, filament: null,
          created_at: sourceTs, updated_at: sourceTs, last_used_at: null,
        }]}
        onClose={vi.fn()}
        onAssigned={onAssigned}
      />,
    );

    fireEvent.click(screen.getByText('profilePage.spoolNoFilament'));
    const assignButton = screen.getByText('presetSlots.modal.assign');
    fireEvent.click(assignButton);

    await waitFor(() => expect(onAssigned).toHaveBeenCalled());
    await waitFor(() => expect(assignButton).not.toBeDisabled());
    fireEvent.click(assignButton);
    await waitFor(() => expect(onAssigned).toHaveBeenCalledTimes(2));
    expect(toast.info).toHaveBeenCalledTimes(2);
    expect(toast.info).toHaveBeenLastCalledWith(
      'presetSlots.delivery.savedOnlyHostUnavailable',
      undefined,
      'preset-slot-assignment-delivery',
    );
    expect(assignSlotMock).toHaveBeenCalledTimes(2);
  });

  it('shows displacement and sends the reviewed spool identity', async () => {
    const { PresetAssignModal } = await import('../components/presetSlots/PresetAssignModal');
    const spool = (id: number) => ({
      id,
      user_id: 1,
      filament_id: null,
      initial_weight_g: 1000,
      used_weight_g: 0,
      remaining_weight_g: 1000,
      remaining_pct: 100,
      state: 'shelf' as const,
      source: 'manual',
      price: null,
      currency: null,
      lot_nr: null,
      comment: null,
      extra: null,
      filament: null,
      created_at: '2026-08-26T00:00:00Z',
      updated_at: '2026-08-26T00:00:00Z',
      last_used_at: null,
    });

    render(
      <PresetAssignModal
        isOpen
        gateIndex={0}
        gate={{
          id: 1,
          gate_index: 0,
          preset_id: null,
          spool_id: 23,
          source: 'web_manual',
          source_ts: '2026-08-26T00:00:00Z',
          is_active: true,
          hh_material: null,
          hh_color_hex: null,
          hh_status: null,
          updated_at: '2026-08-26T00:00:00Z',
        }}
        physicalPrinterId={1}
        materialSystemId={2}
        materialSlotId={10}
        assignmentRevision={7}
        expectedSpoolId={23}
        deviceName="Device"
        systemName="MMU"
        provider="happy_hare"
        spools={[spool(23), spool(24)]}
        onClose={vi.fn()}
        onAssigned={vi.fn()}
      />,
    );

    fireEvent.click(screen.getAllByText('profilePage.spoolNoFilament')[1]);
    expect(screen.getByText('presetSlots.modal.replaceWarning')).toBeInTheDocument();
    fireEvent.click(screen.getByText('presetSlots.modal.assign'));

    await waitFor(() => {
      expect(assignSlotMock).toHaveBeenCalledWith(1, 10, {
        expected_revision: 7,
        expected_spool_id: 23,
        preset_id: null,
        spool_id: 24,
      });
    });
  });

  it('assigns a bypass through its canonical slot id and revision', async () => {
    const { PresetAssignModal } = await import('../components/presetSlots/PresetAssignModal');
    const bypassSpool = {
      id: 31,
      user_id: 1,
      filament_id: null,
      initial_weight_g: 1000,
      used_weight_g: 0,
      remaining_weight_g: 1000,
      remaining_pct: 100,
      state: 'shelf' as const,
      source: 'manual',
      price: null,
      currency: null,
      lot_nr: null,
      comment: null,
      extra: null,
      filament: null,
      created_at: '2026-08-26T00:00:00Z',
      updated_at: '2026-08-26T00:00:00Z',
      last_used_at: null,
    };

    render(
      <PresetAssignModal
        isOpen
        gateIndex={1023}
        gate={null}
        slotKind="bypass"
        slotObservation={{
          source: 'happy_hare_moonraker',
          observed_at: '2026-08-26T00:00:00Z',
          received_at: '2026-08-26T00:00:01Z',
          present: true,
          active_feed: true,
          material: null,
          color_hex: null,
          remaining_percent: null,
          remaining_grams: null,
        }}
        physicalPrinterId={1}
        materialSystemId={2}
        materialSlotId={99}
        assignmentRevision={5}
        expectedSpoolId={null}
        deviceName="Device"
        systemName="Happy Hare"
        provider="happy_hare"
        spools={[bypassSpool]}
        onClose={vi.fn()}
        onAssigned={vi.fn()}
      />,
    );

    expect(screen.getByText('presetSlots.route.bypass')).toBeInTheDocument();
    expect(screen.queryByText('1023')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('profilePage.spoolNoFilament'));
    fireEvent.click(screen.getByText('presetSlots.modal.assign'));

    await waitFor(() => {
      expect(assignSlotMock).toHaveBeenCalledWith(1, 99, {
        expected_revision: 5,
        expected_spool_id: null,
        preset_id: null,
        spool_id: 31,
      });
    });
  });

  it('shows the selected observation source and explains a source conflict without reconciling it', async () => {
    const { PresetAssignModal } = await import('../components/presetSlots/PresetAssignModal');

    render(
      <PresetAssignModal
        isOpen
        gateIndex={1}
        gate={null}
        slotObservation={{
          source: 'happy_hare_edge',
          observed_at: '2026-09-08T11:59:00Z',
          received_at: new Date().toISOString(),
          present: true,
          active_feed: false,
          material: 'PLA',
          color_hex: '3366FF',
          remaining_percent: null,
          remaining_grams: null,
        }}
        sourceConflict={{
          code: 'sources_disagree',
          fields: ['material', 'color_hex'],
          sources: ['happy_hare_edge', 'happy_hare_moonraker'],
        }}
        physicalPrinterId={1}
        materialSystemId={2}
        materialSlotId={10}
        assignmentRevision={0}
        expectedSpoolId={null}
        deviceName="Device"
        systemName="Happy Hare"
        provider="happy_hare"
        spools={[]}
        onClose={vi.fn()}
        onAssigned={vi.fn()}
      />,
    );

    expect(screen.getByText(
      /presetSlots\.observationSource\.happyHareEdge · deviceLink\.time\.ltMinute/,
    )).toBeInTheDocument();
    expect(screen.getByText(
      'presetSlots.sourceConflict.description:presetSlots.sourceConflict.fields.material and presetSlots.sourceConflict.fields.color_hex',
    )).toBeInTheDocument();
    expect(screen.getByText(
      'presetSlots.sourceConflict.selected:presetSlots.observationSource.happyHareEdge',
    )).toBeInTheDocument();
    expect(assignSlotMock).not.toHaveBeenCalled();
  });
});
