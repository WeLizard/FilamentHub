import { describe, expect, it, vi } from 'vitest';
import { brandsAPI } from '../api/client';
import { findSavedBrand } from './catalogProposalBrand';
import type { Brand } from '../types/api';

vi.mock('../api/client', () => ({ brandsAPI: { get: vi.fn(), list: vi.fn() } }));

describe('reference to a saved proposal brand', () => {
  it('finds an exact name after the first page of substring matches', async () => {
    const preceding = Array.from({ length: 100 }, (_, index) => ({
      id: index + 1, name: `Alpha example ${index}`, slug: `alpha-example-${index}`,
    } as Brand));
    const expected = { id: 101, name: 'Example', slug: 'example', logo_url: '/original.webp',
      logo_display_url: '/prepared.webp' } as Brand;
    vi.mocked(brandsAPI.list)
      .mockResolvedValueOnce({ items: preceding, page: 1, size: 100, pages: 2, total: 101 })
      .mockResolvedValueOnce({ items: [expected], page: 2, size: 100, pages: 2, total: 101 });
    const { signal } = new AbortController();

    await expect(findSavedBrand('', '', 'example', signal)).resolves.toBe(expected);
    expect(brandsAPI.list).toHaveBeenLastCalledWith({ search: 'example', active_only: false, size: 100, page: 2 }, signal);
  });
});
