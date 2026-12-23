import type { TFunction } from 'i18next';

import { physicalPrintersAPI, type PrinterSetupConnection } from '../../api/client';
import {
  pluginTakesTypedAddress,
  requestPrinterSetup,
  type PrinterSetupResult,
} from '../../utils/pluginBridge';
import type { WizardPrinterDraft } from './onboardingTypes';

type AskedPrinter = Pick<WizardPrinterDraft, 'connectionRef' | 'endpoint'>;

/** Labels of the plugin's own window, opened when Moonraker wants an API key. */
export function setupWindowCopy(t: TFunction): Record<string, string> {
  return {
    title: t('printerSetup.localTitle'),
    hint: t('printerSetup.localHint'),
    address: t('printerSetup.address'),
    apiKey: t('printerSetup.apiKey'),
    submit: t('printerSetup.check'),
  };
}

/**
 * Ask a Klipper printer through the plugin: at the address the person typed,
 * otherwise by the reference of a printer OrcaSlicer knows.
 */
export function askPrinter(t: TFunction, printer: AskedPrinter): Promise<PrinterSetupResult> {
  const host = printer.endpoint.trim();
  return requestPrinterSetup('probe', {
    ...(host && pluginTakesTypedAddress() ? { host } : { connectionRef: printer.connectionRef }),
    copy: setupWindowCopy(t),
  });
}

/** What a printer's answer leaves for linking it to a card. */
export interface CheckedConnection {
  probeId: string;
  connection: PrinterSetupConnection;
}

export function checkedConnection(answer: PrinterSetupResult): CheckedConnection | undefined {
  return answer.ok && answer.probeId && answer.connection
    ? { probeId: answer.probeId, connection: answer.connection }
    : undefined;
}

/**
 * Hand a checked printer over to the plugin, which reads it from then on.
 * Without this step the card is saved but nothing ever reports to it. The card
 * must already hold `checked.connection`. The plugin keeps a check for ten
 * minutes; after that the printer is asked once more.
 */
export async function activateConnection(
  t: TFunction,
  physicalPrinterId: number,
  printer: AskedPrinter,
  checked: CheckedConnection,
): Promise<boolean> {
  const first = await requestPrinterSetup('activate', {
    probeId: checked.probeId, physicalPrinterId,
  });
  if (first.ok || first.code !== 'expired') return first.ok;
  const again = checkedConnection(await askPrinter(t, printer));
  if (!again) return false;
  await physicalPrintersAPI.setupConnection(physicalPrinterId, { connection: again.connection });
  return (await requestPrinterSetup('activate', {
    probeId: again.probeId, physicalPrinterId,
  })).ok;
}
