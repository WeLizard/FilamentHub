import type { OnboardingConnectionId } from './onboardingTypes';

/** One thing the person does, on the printer or here. */
export interface GuideStep {
  /** Texts live under `printerWizard.guide.<connection>.steps.<id>`. */
  id: string;
  /** What is typed on the page at this step, when anything is. */
  input?: 'address' | 'secret';
}

/** A line of the drawn printer screen; `step` ties it to the step it serves. */
export interface ScreenRow {
  /** Its label lives under `printerWizard.guide.<connection>.screen.rows.<id>`. */
  id: string;
  /** What the printer shows there: a sample, or a switch. */
  value: string | { on: boolean };
  step?: number;
}

export interface ConnectionGuide {
  /** The name people know, not the protocol behind it. */
  brand: string;
  steps: GuideStep[];
  screen: {
    look: 'printer' | 'browser';
    rows: ScreenRow[];
  } | null;
}

const ADDRESS: GuideStep = { id: 'address', input: 'address' };

/**
 * Where each printer shows what is needed to connect it. The menus were checked
 * against the makers' own guides on 2026-12-23; the links are kept with the
 * task in the project documentation.
 */
export const CONNECTION_GUIDES: Record<OnboardingConnectionId, ConnectionGuide> = {
  bambu: {
    brand: 'Bambu Lab',
    steps: [ADDRESS, { id: 'code' }],
    screen: {
      look: 'printer',
      rows: [
        { id: 'lanOnly', value: { on: false } },
        { id: 'address', value: '192.168.1.50', step: 1 },
        { id: 'code', value: '1a2b3c4d', step: 2 },
      ],
    },
  },
  anycubic: {
    brand: 'Anycubic',
    steps: [{ id: 'lan' }, ADDRESS],
    screen: {
      look: 'printer',
      rows: [
        { id: 'lan', value: { on: true }, step: 1 },
        { id: 'address', value: '192.168.1.60', step: 2 },
      ],
    },
  },
  creality: {
    brand: 'Creality',
    steps: [ADDRESS],
    screen: {
      look: 'printer',
      rows: [
        { id: 'wifi', value: 'Home' },
        { id: 'address', value: '192.168.1.50', step: 1 },
      ],
    },
  },
  sdcp: {
    brand: 'Elegoo',
    steps: [ADDRESS],
    screen: {
      look: 'printer',
      rows: [{ id: 'address', value: '192.168.1.50', step: 1 }],
    },
  },
  elegoo_mqtt: {
    brand: 'Elegoo',
    steps: [{ id: 'lan' }, ADDRESS, { id: 'code' }],
    screen: {
      look: 'printer',
      rows: [
        { id: 'lan', value: { on: true }, step: 1 },
        { id: 'address', value: '192.168.1.50', step: 2 },
        { id: 'code', value: '123456', step: 3 },
      ],
    },
  },
  flashforge: {
    brand: 'FlashForge',
    steps: [{ id: 'lan' }, ADDRESS, { id: 'secret', input: 'secret' }],
    screen: {
      look: 'printer',
      rows: [
        { id: 'lan', value: { on: true }, step: 1 },
        { id: 'address', value: '192.168.1.50', step: 2 },
        { id: 'secret', value: '1a2b3c4d', step: 3 },
      ],
    },
  },
  // The plugin takes the login only from OrcaSlicer, so the page asks for nothing.
  prusalink: {
    brand: 'Prusa',
    steps: [{ id: 'look' }, { id: 'orca' }],
    screen: {
      look: 'printer',
      rows: [
        { id: 'address', value: '192.168.1.50', step: 1 },
        { id: 'user', value: 'maker', step: 1 },
        { id: 'password', value: 'a1B2c3D4', step: 1 },
      ],
    },
  },
  moonraker: {
    brand: 'Klipper',
    steps: [ADDRESS],
    screen: {
      look: 'browser',
      rows: [{ id: 'address', value: '192.168.1.50', step: 1 }],
    },
  },
  // Set up inside OctoPrint: its own card shows the steps and the code.
  octoprint: { brand: 'OctoPrint', steps: [], screen: null },
};

export interface ConnectionProblem {
  title: string;
  text: string | null;
}

/**
 * An outcome's text as a heading and what to do about it. The same text is one
 * paragraph on the small card in the printer's settings: its first sentence
 * says what happened.
 */
export function problemFrom(message: string): ConnectionProblem {
  const text = message.trim();
  const end = /\.(?=\s)|。/.exec(text);
  const first = end ? text.slice(0, end.index) : text.replace(/\.$/, '');
  return {
    title: first.charAt(0).toLocaleUpperCase() + first.slice(1),
    text: (end && text.slice(end.index + 1).trim()) || null,
  };
}
