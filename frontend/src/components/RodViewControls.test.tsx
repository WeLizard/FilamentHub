import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { RodHeatSlider, RodViewControls } from './RodViewControls';
import { useRodView } from '../hooks/useRodView';
import type { FilamentVisualSettings } from '../types/api';

function Harness({ settings }: { settings: FilamentVisualSettings }) {
  const view = useRodView(settings);
  return (
    <>
      <RodViewControls view={view} withHeat={false} />
      <RodHeatSlider view={view} />
    </>
  );
}

describe('RodViewControls', () => {
  it('offers nothing for a plain colour', () => {
    const { container } = render(<Harness settings={{ color_type: 'single' }} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('scales the heat slider to the manufacturer temperature only when one is stored', () => {
    // Without an i18n instance `t` returns the key, which tells which wording was chosen.
    const { container, rerender } = render(<Harness settings={{ color_type: 'thermochromic' }} />);
    expect(container.querySelector('label')?.title).toBe('colorMaterial.view.heatHint');
    expect(screen.queryByText(/°C/)).toBeNull();

    rerender(<Harness settings={{ color_type: 'thermochromic', thermochromic_temp_c: 31 }} />);
    expect(container.querySelector('label')?.title).toBe('colorMaterial.view.heatHintKnown');
    expect(screen.getByText('0 °C')).toBeInTheDocument();
    expect(screen.getByText('31 °C')).toBeInTheDocument();
  });
});
