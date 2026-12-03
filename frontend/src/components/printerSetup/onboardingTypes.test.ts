import { describe, expect, it } from 'vitest';

import { connectionCheckPlan } from './onboardingTypes';

describe('what the connection step may say about a printer', () => {
  it('never calls a printer checked when nothing could ask it', () => {
    // An address typed by hand has no profile in OrcaSlicer to probe through.
    expect(connectionCheckPlan({ route: 'orca', endpoint: '192.168.1.60' }, true)).toBe('unchecked');
    // FH Edge and the OctoPrint bridge connect on the next step.
    expect(connectionCheckPlan({ route: 'edge', endpoint: '192.168.1.60' }, true)).toBe('unchecked');
    expect(connectionCheckPlan({ route: 'native', endpoint: '' }, true)).toBe('unchecked');
    // A plain browser has no plugin to ask through.
    expect(
      connectionCheckPlan({ route: 'orca', endpoint: '192.168.1.60', connectionRef: 'ref-1' }, false),
    ).toBe('unchecked');
  });

  it('probes a printer OrcaSlicer knows, and says what is missing otherwise', () => {
    expect(
      connectionCheckPlan({ route: 'orca', endpoint: '192.168.1.60', connectionRef: 'ref-1' }, true),
    ).toBe('probe');
    expect(connectionCheckPlan({ route: 'orca', endpoint: ' ', connectionRef: 'ref-1' }, true)).toBe('address');
    expect(connectionCheckPlan({ route: 'manual', endpoint: '' }, true)).toBe('manual');
  });
});
