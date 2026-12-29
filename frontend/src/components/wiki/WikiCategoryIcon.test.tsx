import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { WikiCategoryIcon } from './WikiCategoryIcon';

describe('WikiCategoryIcon', () => {
  it('keeps explicit custom icons available without importing the full Lucide namespace', () => {
    const { container } = render(<WikiCategoryIcon name="FilamentSpoolIcon" className="h-6 w-6" />);

    expect(container.querySelector('span')).toHaveClass('h-6', 'w-6');
  });

  it('maps legacy emoji category values and falls back safely for unknown names', () => {
    const { container, rerender } = render(<WikiCategoryIcon name={null} />);
    const defaultIcon = container.innerHTML;
    expect(container.querySelector('svg')).toBeInTheDocument();

    rerender(<WikiCategoryIcon name="🧵" />);
    expect(container.querySelector('span')).toBeInTheDocument();

    rerender(<WikiCategoryIcon name="UnknownFutureIcon" />);
    expect(container.innerHTML).toBe(defaultIcon);
  });
});
