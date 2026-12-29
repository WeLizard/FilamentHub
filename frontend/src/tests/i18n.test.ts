import { afterEach, describe, expect, it, vi } from 'vitest';

describe('embedded catalog language', () => {
  afterEach(() => {
    window.localStorage.clear();
    window.history.replaceState({}, '', '/');
    vi.resetModules();
  });

  it('lets the OrcaSlicer lng query override a saved browser language', async () => {
    window.localStorage.setItem('i18nextLng', 'en');
    window.history.replaceState({}, '', '/embed/catalog?lng=ru');

    const { default: i18n, i18nReady } = await import('../i18n');
    await i18nReady;

    expect(i18n.resolvedLanguage).toBe('ru');
    expect(document.documentElement.lang).toBe('ru');
  });

  it('uses an explicit locale path before query and saved preferences', async () => {
    window.localStorage.setItem('i18nextLng', 'ru');
    window.history.replaceState({}, '', '/zh/wiki?lng=en');

    const { default: i18n, i18nReady } = await import('../i18n');
    await i18nReady;

    expect(i18n.resolvedLanguage).toBe('zh');
    expect(document.documentElement.lang).toBe('zh');
  });

  it.each(['ru', 'en', 'zh'])('loads all %s strings exactly once and defers admin and legal pages', async (locale) => {
    window.history.replaceState({}, '', `/${locale}/`);
    const { default: i18n, i18nReady } = await import('../i18n');
    await i18nReady;
    expect(i18n.hasResourceBundle(locale, 'admin')).toBe(false);
    expect(i18n.hasResourceBundle(locale, 'legal')).toBe(false);
    const common = i18n.getResourceBundle(locale, 'translation');
    expect(common).toHaveProperty('adminConfirmation');
    expect(common).toHaveProperty('adminPrinters.speed.jerk');
    expect(common).toHaveProperty('adminCatalogImport.curation.removeListItem');
    expect(common).not.toHaveProperty('adminPanel');
    expect(common).not.toHaveProperty('termsPage');

    await i18n.loadNamespaces(['admin', 'legal']);
    const admin = i18n.getResourceBundle(locale, 'admin');
    const legal = i18n.getResourceBundle(locale, 'legal');
    const { default: original } = await import(`../locales/${locale}/translation.json`);
    const { default: features } = await import(`../locales/${locale}/features.json`);
    const merged = { ...common, ...admin, ...legal };
    expect(merged).toEqual({ ...original, ...features });
    expect(Object.keys(merged)).toHaveLength(Object.keys(common).length + Object.keys(admin).length + Object.keys(legal).length);
    expect(i18n.t('termsPage.title')).toEqual(original.termsPage.title);
    expect(i18n.t('adminPanel.header')).toEqual(original.adminPanel.header);
  });
});
