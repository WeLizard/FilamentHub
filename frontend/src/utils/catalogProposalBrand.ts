import { isAxiosError } from 'axios';
import { brandsAPI } from '../api/client';

export async function findSavedBrand(reference: string, slug: string, name: string, signal: AbortSignal) {
  const byIdentifier = async (value: string) => {
    try {
      return await brandsAPI.get(value, undefined, undefined, signal);
    } catch (error) {
      if (!isAxiosError(error) || error.response?.status !== 404) throw error;
      return null;
    }
  };
  const byName = async (value: string) => {
    const expected = value.toLowerCase();
    for (let page = 1; ; page += 1) {
      const results = await brandsAPI.list({ search: value, active_only: false, size: 100, page }, signal);
      const match = results.items.find((brand) => brand.name.toLowerCase() === expected);
      if (match || page >= results.pages) return match ?? null;
    }
  };
  const byCurrentSlug = async (value: string) => {
    const brand = await byIdentifier(value);
    return brand?.slug.toLowerCase() === value.toLowerCase() ? brand : null;
  };
  if (reference) {
    const current = /^\d+$/.test(reference) ? await byIdentifier(reference)
      : await byCurrentSlug(reference) ?? await byName(reference);
    if (current) return current;
  }
  if (slug) {
    const current = await byCurrentSlug(slug);
    if (current) return current;
  }
  return name ? byName(name) : null;
}
