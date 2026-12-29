import type { Plugin } from 'vite';

// Keep one source per language for editing, key checks and static SEO pages.
// Only the browser imports with ?part=... get a subset of that source.
function localePart(key: string) {
  if (['termsPage', 'privacyPage', 'consentPage'].includes(key)) return 'legal';
  // The confirmation dialog, link editor and printer editor also appear outside /admin.
  if (key.startsWith('admin') && !['adminConfirmation', 'adminCatalogImport', 'adminPrinters'].includes(key)) {
    return 'admin';
  }
  // These labels are also used by public pages (e.g. QR and filament cards).
  if (/^(profilePage|printer|presetSlots|createPrintProfile|edge|spool|settings|printJobs)/.test(key)) return 'equipment';
  return 'common';
}

export function localeParts(): Plugin {
  return {
    name: 'filamenthub-locale-parts',
    enforce: 'pre',
    transform(source, id) {
      const [path, query] = id.split('?');
      if (!query || !path.endsWith('/translation.json')) return;
      const part = new URLSearchParams(query).get('part');
      if (!part) return;
      const entries = Object.entries(JSON.parse(source)).filter(([key]) => localePart(key) === part);
      return { code: JSON.stringify(Object.fromEntries(entries)), map: null };
    },
  };
}
