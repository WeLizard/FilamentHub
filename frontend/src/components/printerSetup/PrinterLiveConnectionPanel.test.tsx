import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { PhysicalPrinter } from '../../api/client';
import { PrinterLiveConnectionPanel } from './PrinterLiveConnectionPanel';

const adapter = vi.hoisted(() => ({ current: {} as Record<string, unknown> }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
vi.mock('../../api/client', () => ({ devicesAPI: {} }));
vi.mock('../Toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('../presetSlots/EdgeConnectionSetup', () => ({ EdgeConnectionSetup: () => <div>edge-setup</div> }));
vi.mock('../presetSlots/LinkInstructions', () => ({ LinkInstructions: () => null }));
vi.mock('../presetSlots/adapters', () => ({
  feedAdapterFor: () => adapter.current,
  supportsEdgeSetup: () => true,
}));

function printer(): PhysicalPrinter {
  return {
    id: 7, logical_id: 'printer-7', printer_id: null, name: 'Shared', printer_profile_ids: [],
    material_systems: [{ id: 3, provider: 'bambu', kind: 'mmu', slots: [] }],
    connectors: [], has_api_key: false, printer_hostname: null, reports_feed: false,
    last_seen_at: null, created_at: '2026-12-10T00:00:00Z', updated_at: '2026-12-10T00:00:00Z',
    is_mine: false, owner_name: 'owner1',
  } as unknown as PhysicalPrinter;
}

function renderPanel() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <PrinterLiveConnectionPanel printer={printer()} route="edge" sharedHelper />
    </QueryClientProvider>,
  );
}

describe("PrinterLiveConnectionPanel on another member's printer", () => {
  it('offers only this OrcaSlicer link, never FH Edge or the printer key', () => {
    adapter.current = {
      orcaBridge: true,
      renderSetup: () => <div>orca-link-setup</div>,
      link: { hintKey: 'hint', snippet: () => '' },
    };
    renderPanel();
    expect(screen.getByText('orca-link-setup')).toBeInTheDocument();
    expect(screen.getByText('printerWorkspace.shared.connectionHelper')).toBeInTheDocument();
    expect(screen.queryByText('edge-setup')).not.toBeInTheDocument();
    expect(screen.queryByText('printerWizard.live.keyTitle')).not.toBeInTheDocument();
  });

  it('shows nothing for a connection only the owner can make', () => {
    adapter.current = { renderSetup: () => <div>octoprint-setup</div>, link: null };
    const view = renderPanel();
    expect(view.container).toBeEmptyDOMElement();
  });
});
