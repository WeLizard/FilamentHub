import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import LanguageDetector from 'i18next-browser-languagedetector';
import { getPathLocale } from './utils/siteLocale';
import { loadPart } from './utils/loadPart';

type SupportedLocale = 'en' | 'ru' | 'zh';

type Dictionary = Record<string, unknown>;

const common = import.meta.glob<Dictionary>('./locales/*/translation.json', { query: '?part=common', import: 'default' });
const equipment = import.meta.glob<Dictionary>('./locales/*/translation.json', { query: '?part=equipment', import: 'default' });
const admin = import.meta.glob<Dictionary>('./locales/*/translation.json', { query: '?part=admin', import: 'default' });
const legal = import.meta.glob<Dictionary>('./locales/*/translation.json', { query: '?part=legal', import: 'default' });
const features = import.meta.glob<Dictionary>('./locales/*/features.json', { import: 'default' });

async function loadDictionary(locale: SupportedLocale, namespace: string): Promise<Dictionary> {
  const path = `./locales/${locale}/translation.json`;
  if (namespace === 'admin') return loadPart(admin[path]);
  if (namespace === 'legal') return loadPart(legal[path]);
  const parts = await Promise.all([
    loadPart(common[path]),
    loadPart(equipment[path]),
    loadPart(features[`./locales/${locale}/features.json`]),
  ]);
  return Object.assign({}, ...parts);
}

const normalizeLocale = (language: string): SupportedLocale => {
  const base = language.toLowerCase().split('-')[0];
  return base === 'ru' || base === 'zh' ? base : 'en';
};

const translationBackend = {
  type: 'backend' as const,
  init: () => undefined,
  read: (
    language: string,
    namespace: string,
    callback: (error: Error | null, resources?: Record<string, unknown>) => void,
  ) => {
    loadDictionary(normalizeLocale(language), namespace)
      .then((dictionary) => callback(null, dictionary))
      .catch((error: unknown) => callback(error instanceof Error ? error : new Error(String(error))));
  },
};

const languageDetector = new LanguageDetector();
languageDetector.addDetector({
  name: 'siteLocalePath',
  lookup: () => getPathLocale(window.location.pathname) ?? undefined,
});

export const i18nReady = i18n
  .use(languageDetector)
  .use(translationBackend)
  .use(initReactI18next)
  .init({
    supportedLngs: ['en', 'ru', 'zh'],
    ns: ['translation'],
    // Load these namespaces on entering their pages. Nested components keep
    // using the same translation keys, including after a language change.
    fallbackNS: ['admin', 'legal'],
    fallbackLng: 'en',
    nonExplicitSupportedLngs: true,
    load: 'languageOnly',
    detection: {
      // The OrcaSlicer plugin passes its host UI language as ?lng=. Outside the
      // embedded catalog, an explicit site choice still wins over the browser.
      // A locale-prefixed URL is an explicit, shareable language choice. The
      // OrcaSlicer embed keeps its host-controlled ?lng= fallback on unprefixed
      // routes. Otherwise a saved manual choice wins over browser detection.
      order: ['siteLocalePath', 'querystring', 'localStorage', 'navigator', 'htmlTag'],
      lookupQuerystring: 'lng',
      // Do NOT cache auto-detected language — that would lock the first-visit
      // detection and ignore later browser-language changes. Only an explicit
      // manual choice is persisted (by LanguageSwitcher), so until then the
      // system/browser language keeps driving the UI.
      caches: [],
    },
    debug: false,

    interpolation: {
      escapeValue: false,
    },
  });

const syncHtmlLang = (lng: string) => {
  const base = lng.split('-')[0];
  document.documentElement.lang = base === 'ru' || base === 'zh' ? base : 'en';
};
i18n.on('languageChanged', syncHtmlLang);
void i18nReady.then(() => syncHtmlLang(i18n.language || 'en'));

export default i18n;
