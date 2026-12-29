interface SimilarBrand {
  id: number;
  name: string;
}

export interface SimilarBrands {
  candidates: SimilarBrand[];
  // The name is identical, so "it is a different manufacturer" is not an option.
  exact: boolean;
  // A colour typed at the end of the brand name ("SNAP ROJO"), and the name without it.
  colorWord?: string;
  nameWithoutColor?: string;
}

export function readSimilarBrands(detail: unknown): SimilarBrands | null {
  if (!detail || typeof detail !== 'object') return null;
  const payload = detail as {
    code?: string;
    params?: {
      candidates?: SimilarBrand[];
      id?: number;
      name?: string;
      color_word?: string | null;
      name_without_color?: string | null;
    };
  };
  if (payload.code === 'ERR_BRAND_NAME_EXISTS') {
    const { id, name } = payload.params ?? {};
    return typeof id === 'number' && name ? { candidates: [{ id, name }], exact: true } : null;
  }
  if (payload.code !== 'ERR_BRAND_SIMILAR_EXISTS') return null;
  const candidates = Array.isArray(payload.params?.candidates) ? payload.params.candidates : [];
  const colorWord = payload.params?.color_word || undefined;
  const nameWithoutColor = payload.params?.name_without_color || undefined;
  if (candidates.length === 0 && !colorWord) return null;
  return { candidates, exact: false, colorWord, nameWithoutColor };
}
