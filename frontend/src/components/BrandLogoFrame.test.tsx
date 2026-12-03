import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { BrandLogoFrame } from './BrandLogoFrame';

describe('BrandLogoFrame', () => {
  it('uses the prepared copy and keeps a manual background across image fallback', () => {
    render(<BrandLogoFrame src="/original.webp" preparedSrc="/prepared.webp" alt="Brand"
      preparedBackgroundColor="#202329" backgroundColor="#fafafa" fallback="Placeholder" />);

    let image = screen.getByRole('img', { name: 'Brand' });
    expect(image.getAttribute('src')).toBe('/prepared.webp');
    expect(image.closest('[data-brand-logo-frame]')).toHaveStyle({ backgroundColor: '#fafafa' });
    fireEvent.error(image);

    image = screen.getByRole('img', { name: 'Brand' });
    expect(image.getAttribute('src')).toBe('/original.webp');
    expect(image.closest('[data-brand-logo-frame]')).toHaveStyle({ backgroundColor: '#fafafa' });
    fireEvent.error(image);

    expect(screen.getByText('Placeholder')).toBeInTheDocument();
  });

  it('clears a failed source on edit and does not apply an absent prepared background', () => {
    const { rerender } = render(<BrandLogoFrame src="/first.webp" alt="Brand" fallback="Placeholder" />);
    fireEvent.error(screen.getByRole('img', { name: 'Brand' }));
    expect(screen.getByText('Placeholder')).toBeInTheDocument();

    rerender(<BrandLogoFrame src="/second.webp" alt="Brand" preparedBackgroundColor="#202329"
      referrerPolicy="no-referrer" fallback="Placeholder" />);
    const image = screen.getByRole('img', { name: 'Brand' });
    expect(image.getAttribute('src')).toBe('/second.webp');
    expect(image.getAttribute('referrerpolicy')).toBe('no-referrer');
    expect(image.closest('[data-brand-logo-frame]')).not.toHaveStyle({ backgroundColor: '#202329' });
  });
});
