import type { MaterialSystem, PhysicalPrinter } from '../../../api/client';
import type { AdapterViewContext } from './types';

/** The saved printer a connection belongs to. */
export interface PrinterCard {
  printer: PhysicalPrinter;
  system: MaterialSystem;
}

/** What a view of a printer's OrcaSlicer connection is given. */
export type PrinterLinkContext = Pick<
  AdapterViewContext,
  'autoConnect' | 'connectionRef' | 'address' | 'onAddressLinked' | 'onConnectionObserved'
  | 'recovery' | 'onRecoveryConsumed'
> & {
  /** Null while the wizard has not saved the printer yet. */
  printer: PhysicalPrinter | null;
  system: MaterialSystem | null;
  /**
   * The wizard saves the printer when the person asks to connect it, not
   * before. Null means it could not, and the wizard has already said so.
   */
  prepareCard?: () => Promise<PrinterCard | null>;
  /** The attempt the person has just made linked the printer. */
  onLinked?: () => void;
};

/** The recovery code, when it was issued for this printer's own OrcaSlicer connection. */
export function pluginRecoveryFor(
  recovery: AdapterViewContext['recovery'],
  provider: string,
  card: PrinterCard,
) {
  if (!recovery) return null;
  const { connector } = recovery;
  const matches = (item: typeof connector) => item.provider === provider
    && item.transport === 'orca_plugin_lan'
    && item.material_system_id === card.system.id
    && item.active;
  return matches(connector)
    && (card.printer.connectors ?? []).some((item) => item.id === connector.id && matches(item))
    ? recovery : null;
}
