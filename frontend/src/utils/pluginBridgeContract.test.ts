import { afterEach, beforeEach, describe, expect, it } from 'vitest';

// Read as text: the site is built from frontend/ alone, where the contract
// is absent, and the build type-checks the tests too.
import contractText from '../../../contracts/plugin-bridge.json?raw';
import { adapterForConnection } from '../components/presetSlots/adapters';
import {
  candidateToDraft,
  CONNECTION_OPTIONS,
  connectionCheckPlan,
  type OnboardingConnectionId,
} from '../components/printerSetup/onboardingTypes';
import {
  importPresetIntoPlugin,
  readPresetImportResult,
  requestPrinterSetup,
  SIGNED_OUT_PRESET_IMPORT_CAPABILITY,
  type PrinterSetupCandidate,
} from './pluginBridge';

// The site's side of contracts/plugin-bridge.json. The plugin's tests check
// that the plugin keeps the contract; these check that the page expects
// nothing beyond it. On 2026-12-02 the page probed every printer the plugin
// listed and asked for addresses the plugin never sends, while the dev
// stand-in for the plugin answered the way the page hoped.
interface PluginBridgeContract {
  printer_setup: {
    candidate: { required: string[]; optional: string[]; providers: string[]; sources: string[] };
    probe: { providers: string[]; not_found_code: string };
  };
}
interface PresetImportContract {
  capability: string;
  response: { success_fields: string[]; failure_codes: string[] };
}
const contract = JSON.parse(contractText) as PluginBridgeContract & { preset_import: PresetImportContract };
const setup = contract.printer_setup;
const presetImport = contract.preset_import;
const declaredFields = new Set([...setup.candidate.required, ...setup.candidate.optional]);

/** A found printer exactly as the contract allows it, and nothing more. */
const found = (provider: string): PrinterSetupCandidate => ({
  connectionRef: `ref-${provider}`,
  label: `Printer ${provider}`,
  physicalPrinterId: null,
  provider: provider as PrinterSetupCandidate['provider'],
  source: 'profile',
});

describe('the page against the plugin contract', () => {
  it('knows every kind of printer the plugin may list', () => {
    // An unknown kind is silently shown as Klipper / Moonraker.
    const known = new Set<string>(CONNECTION_OPTIONS.map((option) => option.id));

    for (const provider of setup.candidate.providers) {
      expect(known, provider).toContain(provider);
      expect(candidateToDraft(found(provider), []).connection).toBe(provider);
    }
  });

  it('probes exactly the connections the plugin probes', () => {
    const probed = setup.candidate.providers.filter((provider) =>
      connectionCheckPlan(candidateToDraft(found(provider), []), true) === 'probe');

    expect(probed).toEqual(setup.probe.providers);
    // The same thing said by the adapters, which the older dialog reads.
    expect(setup.candidate.providers.filter((provider) =>
      adapterForConnection(provider)?.onboarding?.orcaProbe === true)).toEqual(setup.probe.providers);
  });

  it('builds a printer card from the declared fields and invents nothing', () => {
    const draft = candidateToDraft(found('prusalink'), []);

    // No address, nozzle or profile name comes from the plugin.
    expect(draft.endpoint).toBe('');
    expect(draft.nozzles).toEqual([]);
    expect(draft.profiles).toEqual(['Printer prusalink']);
    expect(connectionCheckPlan(draft, true)).not.toBe('address');
    expect(draft.connection satisfies OnboardingConnectionId).toBe('prusalink');
  });
});

describe('signed-out preset import against the plugin contract', () => {
  it('asks for the capability the plugin announces', () => {
    expect(SIGNED_OUT_PRESET_IMPORT_CAPABILITY).toBe(presetImport.capability);
  });

  it('tells apart every failure the plugin may report', () => {
    // An unknown code would show the generic error instead of "not published".
    for (const code of presetImport.response.failure_codes) {
      expect(readPresetImportResult({ ok: false, code })).toEqual({ ok: false, code });
    }
    expect(readPresetImportResult({ ok: false, code: 'something-new' })).toEqual({ ok: false, code: 'failed' });
  });
});

describe('the dev stand-in for the plugin', () => {
  // With ?orca_dev_mock=1 the page talks to a stand-in. If it answers better
  // than the plugin does, screens look right in development and wrong for people.
  beforeEach(() => window.history.replaceState({}, '', '/?orca_dev_mock=1'));
  afterEach(() => window.history.replaceState({}, '', '/?orca_dev_mock=0'));

  it('lists printers with the declared fields only', async () => {
    const listed = await requestPrinterSetup('list');

    expect(listed.candidates?.length).toBeGreaterThan(0);
    for (const candidate of listed.candidates ?? []) {
      for (const field of Object.keys(candidate)) expect(declaredFields, field).toContain(field);
      for (const field of setup.candidate.required) expect(candidate, field).toHaveProperty(field);
      expect(setup.candidate.providers).toContain(candidate.provider);
      expect(setup.candidate.sources).toContain(candidate.source);
    }
    // It shows both sides of the rule: something probed and something not.
    const kinds = new Set((listed.candidates ?? []).map((candidate) => candidate.provider as string));
    expect([...kinds].some((kind) => setup.probe.providers.includes(kind))).toBe(true);
    expect([...kinds].some((kind) => !setup.probe.providers.includes(kind))).toBe(true);
  });

  it('answers a probe of an unprobed printer the way the plugin does', async () => {
    const listed = await requestPrinterSetup('list');

    for (const candidate of listed.candidates ?? []) {
      if (setup.probe.providers.includes(candidate.provider as string)) continue;
      const answer = await requestPrinterSetup('probe', { connectionRef: candidate.connectionRef });
      expect(answer.ok).toBe(false);
      expect(answer.code).toBe(setup.probe.not_found_code);
    }
  });

  it('imports a preset with the declared fields only', async () => {
    const result = await importPresetIntoPlugin(7, 'PLA @ Voron');

    expect(Object.keys(result).sort()).toEqual([...presetImport.response.success_fields].sort());
  });
});
