/** Компонент для управления SEO meta тегами, Open Graph и Twitter Cards */

import { useEffect, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import {
  SITE_LOCALES,
  type SiteLocale,
  absoluteLocalizedUrl,
  absoluteSiteUrl,
  getPathLocale,
  normalizeSiteLocale,
  siteOrigin,
  withoutLocalePrefix,
} from '../utils/siteLocale';

interface SEOHeadProps {
  title?: string;
  description?: string;
  keywords?: string;
  image?: string;
  url?: string;
  type?: 'website' | 'article' | 'profile' | 'product';
  author?: string;
  publishedTime?: string;
  modifiedTime?: string;
  section?: string;
  tags?: string[];
  /** JSON-LD structured data */
  jsonLd?: object;
  /** Дополнительные meta теги */
  additionalMeta?: Array<{ name: string; content: string }>;
  /** Для AI агентов - разрешить индексацию */
  allowAI?: boolean;
  /**
   * The page's address in each language it exists in, without a language
   * prefix. Leave it out when every language has the page under `url`; give
   * it when only some do (a wiki article and its translations), so hreflang
   * names real pages only.
   */
  localizedPaths?: Partial<Record<SiteLocale, string>>;
  /** Language of the page content when it does not follow the interface. */
  contentLocale?: SiteLocale;
}

const DEFAULT_IMAGE = '/email/hero.jpg';
const DEFAULT_IMAGE_WIDTH = '1120';
const DEFAULT_IMAGE_HEIGHT = '625';
const OG_LOCALES = {
  en: 'en_US',
  ru: 'ru_RU',
  zh: 'zh_CN',
} as const;

export const SEOHead: React.FC<SEOHeadProps> = ({
  title,
  description,
  keywords,
  image,
  url,
  type = 'website',
  author,
  publishedTime,
  modifiedTime,
  section,
  tags,
  jsonLd,
  additionalMeta = [],
  allowAI = true,
  localizedPaths,
  contentLocale,
}) => {
  const { t, i18n } = useTranslation();
  const fullTitle = title ? `${title} | FilamentHub` : t('seo.defaultTitle');
  const fullDescription = description || t('seo.defaultDescription');
  const activeLocale = contentLocale
    ?? normalizeSiteLocale(i18n.resolvedLanguage || i18n.language)
    ?? 'en';
  const ogLocale = OG_LOCALES[activeLocale];
  const ogLocaleAlternates = useMemo(
    () => SITE_LOCALES
      .filter((locale) => locale !== activeLocale)
      .map((locale) => OG_LOCALES[locale]),
    [activeLocale],
  );
  const imageOrigin = siteOrigin(activeLocale);
  const fullImage = image
    ? (image.startsWith('http') ? image : `${imageOrigin}${image}`)
    : `${imageOrigin}${DEFAULT_IMAGE}`;
  const requestedPage = url || window.location.pathname;
  const basePagePath = withoutLocalePrefix(requestedPage);
  const pathLocale = getPathLocale(window.location.pathname);
  let fullUrl: string;
  if (contentLocale) {
    fullUrl = absoluteLocalizedUrl(localizedPaths?.[contentLocale] ?? basePagePath, contentLocale);
  } else if (pathLocale) {
    fullUrl = absoluteLocalizedUrl(basePagePath, pathLocale);
  } else {
    fullUrl = absoluteSiteUrl(basePagePath);
  }
  // A stable key, so a caller passing a fresh object each render does not
  // rewrite the head on every render.
  const localizedPathsKey = localizedPaths ? JSON.stringify(localizedPaths) : '';
  const alternateUrls = useMemo(() => {
    const paths: Partial<Record<SiteLocale, string>> = localizedPathsKey
      ? JSON.parse(localizedPathsKey)
      : Object.fromEntries(SITE_LOCALES.map((locale) => [locale, basePagePath]));
    const present = SITE_LOCALES.filter((locale) => paths[locale] !== undefined);
    return [
      ...(paths.en !== undefined ? [{ locale: 'x-default', href: absoluteSiteUrl(paths.en) }] : []),
      ...present.map((locale) => ({ locale, href: absoluteLocalizedUrl(paths[locale] as string, locale) })),
    ];
  }, [basePagePath, localizedPathsKey]);

  useEffect(() => {
    delete document.documentElement.dataset.seoReady;
    // Обновляем title
    document.title = fullTitle;

    // Удаляем старые meta теги (кроме viewport и charset)
    const existingMeta = document.querySelectorAll('meta[data-seo]');
    existingMeta.forEach((meta) => meta.remove());

    // Reuse the static crawler fallback from index.html instead of leaving
    // duplicate title/description/OG tags in the document after hydration.
    const addMeta = (nameOrProperty: string, content: string, isProperty = false) => {
      const attribute = isProperty ? 'property' : 'name';
      const baseMeta = Array.from(document.head.querySelectorAll<HTMLMetaElement>(`meta[${attribute}]`))
        .find((meta) => (
          meta.getAttribute(attribute) === nameOrProperty
          && meta.dataset.seoBase === 'true'
        ));

      if (baseMeta) {
        if (baseMeta.dataset.seoOriginalContent === undefined) {
          baseMeta.dataset.seoOriginalContent = baseMeta.content;
        }
        baseMeta.content = content;
        baseMeta.dataset.seoManaged = 'true';
        return;
      }

      const meta = document.createElement('meta');
      meta.setAttribute(attribute, nameOrProperty);
      meta.setAttribute('content', content);
      meta.setAttribute('data-seo', 'true');
      document.head.appendChild(meta);
    };

    // Базовые SEO теги
    addMeta('description', fullDescription);
    if (keywords) {
      addMeta('keywords', keywords);
    }
    addMeta('author', author || 'FilamentHub');

    // Open Graph теги
    addMeta('og:title', fullTitle, true);
    addMeta('og:description', fullDescription, true);
    addMeta('og:image', fullImage, true);
    addMeta('og:image:alt', fullTitle, true);
    if (!image) {
      addMeta('og:image:width', DEFAULT_IMAGE_WIDTH, true);
      addMeta('og:image:height', DEFAULT_IMAGE_HEIGHT, true);
    }
    addMeta('og:url', fullUrl, true);
    addMeta('og:type', type, true);
    addMeta('og:site_name', 'FilamentHub', true);
    addMeta('og:locale', ogLocale, true);

    const staticOgAlternateSlots = Array.from(
      document.head.querySelectorAll<HTMLMetaElement>('meta[data-seo-og-alternate="true"]'),
    );
    ogLocaleAlternates.forEach((locale, index) => {
      const existing = staticOgAlternateSlots[index];
      if (existing) {
        if (existing.dataset.seoOriginalContent === undefined) {
          existing.dataset.seoOriginalContent = existing.content;
        }
        existing.content = locale;
        existing.dataset.seoManaged = 'true';
        return;
      }
      const alternate = document.createElement('meta');
      alternate.setAttribute('property', 'og:locale:alternate');
      alternate.setAttribute('content', locale);
      alternate.setAttribute('data-seo', 'true');
      document.head.appendChild(alternate);
    });

    // Для статей
    if (type === 'article') {
      if (author) addMeta('article:author', author, true);
      if (publishedTime) addMeta('article:published_time', publishedTime, true);
      if (modifiedTime) addMeta('article:modified_time', modifiedTime, true);
      if (section) addMeta('article:section', section, true);
      if (tags && tags.length > 0) {
        tags.forEach((tag) => {
          addMeta('article:tag', tag, true);
        });
      }
    }

    // Twitter Card теги
    addMeta('twitter:card', 'summary_large_image');
    addMeta('twitter:title', fullTitle);
    addMeta('twitter:description', fullDescription);
    addMeta('twitter:image', fullImage);
    addMeta('twitter:image:alt', fullTitle);

    // Для AI агентов и поисковых роботов
    if (allowAI) {
      addMeta('robots', 'index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1');
    } else {
      addMeta('robots', 'noindex, nofollow');
    }

    // Canonical URL
    const baseCanonical = document.querySelector<HTMLLinkElement>('link[rel="canonical"][data-seo-base="true"]');
    if (baseCanonical) {
      if (baseCanonical.dataset.seoOriginalHref === undefined) {
        baseCanonical.dataset.seoOriginalHref = baseCanonical.href;
      }
      baseCanonical.href = fullUrl;
      baseCanonical.dataset.seoManaged = 'true';
    } else {
      const existingCanonical = document.querySelector('link[rel="canonical"][data-seo]');
      if (existingCanonical) existingCanonical.remove();
      const canonical = document.createElement('link');
      canonical.setAttribute('rel', 'canonical');
      canonical.setAttribute('href', fullUrl);
      canonical.setAttribute('data-seo', 'true');
      document.head.appendChild(canonical);
    }

    // Static hreflang slots of languages this page does not exist in leave the
    // head while the page is shown and come back for the next page.
    const wanted = new Set(alternateUrls.map(({ locale }) => locale));
    const detachedAlternates = Array.from(
      document.head.querySelectorAll<HTMLLinkElement>('link[rel="alternate"][data-seo-hreflang]'),
    ).filter((link) => !wanted.has(link.dataset.seoHreflang ?? ''));
    detachedAlternates.forEach((link) => link.remove());

    alternateUrls.forEach(({ locale, href }) => {
      const existing = document.head.querySelector<HTMLLinkElement>(
        `link[rel="alternate"][data-seo-hreflang="${locale}"]`,
      );
      if (existing) {
        if (existing.dataset.seoOriginalHref === undefined) {
          existing.dataset.seoOriginalHref = existing.href;
        }
        existing.href = href;
        existing.dataset.seoManaged = 'true';
        return;
      }
      const alternate = document.createElement('link');
      alternate.rel = 'alternate';
      alternate.hreflang = locale;
      alternate.href = href;
      alternate.setAttribute('data-seo', 'true');
      document.head.appendChild(alternate);
    });

    // Дополнительные meta теги
    additionalMeta.forEach(({ name, content }) => {
      addMeta(name, content);
    });

    // Structured data the server rendered for this address stays while the
    // page adds none of its own; it leaves on the first page change.
    document.querySelectorAll<HTMLScriptElement>('script[data-seo-server="true"]').forEach((script) => {
      if (jsonLd || script.dataset.seoPath !== window.location.pathname) {
        script.remove();
      }
    });

    // JSON-LD structured data
    if (jsonLd) {
      // Удаляем старый JSON-LD
      const existingJsonLd = document.querySelector('script[type="application/ld+json"][data-seo]');
      if (existingJsonLd) {
        existingJsonLd.remove();
      }

      const script = document.createElement('script');
      script.type = 'application/ld+json';
      script.setAttribute('data-seo', 'true');
      script.textContent = JSON.stringify(jsonLd);
      document.head.appendChild(script);
    }

    // Yandex Rotor must wait for route data and route-specific metadata, not
    // merely for the shared <main> shell to appear.
    document.documentElement.dataset.seoReady = 'true';

    // Cleanup при размонтировании
    return () => {
      delete document.documentElement.dataset.seoReady;
      const metaTags = document.querySelectorAll('meta[data-seo]');
      metaTags.forEach((meta) => meta.remove());
      const managedBaseMeta = document.querySelectorAll<HTMLMetaElement>('meta[data-seo-managed="true"]');
      managedBaseMeta.forEach((meta) => {
        if (meta.dataset.seoOriginalContent !== undefined) {
          meta.content = meta.dataset.seoOriginalContent;
        }
        delete meta.dataset.seoOriginalContent;
        delete meta.dataset.seoManaged;
      });
      const dynamicLinks = document.querySelectorAll<HTMLLinkElement>('link[data-seo="true"]');
      dynamicLinks.forEach((link) => link.remove());
      const managedBaseCanonical = document.querySelector<HTMLLinkElement>('link[rel="canonical"][data-seo-managed="true"]');
      if (managedBaseCanonical) {
        if (managedBaseCanonical.dataset.seoOriginalHref !== undefined) {
          managedBaseCanonical.href = managedBaseCanonical.dataset.seoOriginalHref;
        }
        delete managedBaseCanonical.dataset.seoOriginalHref;
        delete managedBaseCanonical.dataset.seoManaged;
      }
      const managedBaseAlternates = document.querySelectorAll<HTMLLinkElement>(
        'link[rel="alternate"][data-seo-managed="true"]',
      );
      managedBaseAlternates.forEach((alternate) => {
        if (alternate.dataset.seoOriginalHref !== undefined) {
          alternate.href = alternate.dataset.seoOriginalHref;
        }
        delete alternate.dataset.seoOriginalHref;
        delete alternate.dataset.seoManaged;
      });
      const jsonLdScript = document.querySelector('script[type="application/ld+json"][data-seo]');
      if (jsonLdScript) {
        jsonLdScript.remove();
      }
      detachedAlternates.forEach((link) => document.head.appendChild(link));
    };
  }, [
    fullTitle,
    fullDescription,
    keywords,
    fullImage,
    image,
    fullUrl,
    type,
    author,
    publishedTime,
    modifiedTime,
    section,
    tags,
    jsonLd,
    additionalMeta,
    allowAI,
    ogLocale,
    ogLocaleAlternates,
    alternateUrls,
  ]);

  return null; // Компонент не рендерит ничего
};
