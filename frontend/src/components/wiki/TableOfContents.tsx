/** Компонент оглавления для Wiki статей */

import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { List, ChevronRight } from 'lucide-react';
import type { TocItem } from './wikiHeadings';

export { extractHeadings, generateHeadingId } from './wikiHeadings';
export type { TocItem } from './wikiHeadings';

interface TableOfContentsProps {
  headings: TocItem[];
  activeId: string;
  progress: number;
  onHeadingSelect: (id: string) => void;
  className?: string;
}

export function TableOfContents({
  headings,
  activeId,
  progress,
  onHeadingSelect,
  className,
}: TableOfContentsProps) {
  const { t } = useTranslation();
  // Плавная прокрутка к секции
  const scrollToHeading = useCallback((id: string) => {
    const element = document.getElementById(id);
    if (element) {
      const offset = 100; // Отступ от верха для header
      const elementPosition = element.getBoundingClientRect().top;
      const offsetPosition = elementPosition + window.pageYOffset - offset;

      window.scrollTo({
        top: offsetPosition,
        behavior: 'smooth',
      });

      onHeadingSelect(id);
    }
  }, [onHeadingSelect]);

  if (headings.length === 0) {
    return null;
  }

  return (
    <nav className={`space-y-1 ${className || ''}`}>
      {/* Заголовок */}
      <div className="flex items-center gap-2 text-sm font-semibold text-gray-400 uppercase tracking-wider mb-3 px-3">
        <List className="w-4 h-4" />
        <span>{t('mobileToc.title')}</span>
      </div>

      {/* Список заголовков */}
      <ul className="space-y-0.5">
        {headings.map((heading) => {
          const isActive = activeId === heading.id;
          const indent = (heading.level - 1) * 12; // Отступ для вложенности

          return (
            <li key={heading.id}>
              <button
                onClick={() => scrollToHeading(heading.id)}
                className={`group w-full text-left px-3 py-2 rounded-lg text-sm transition-all duration-200 hover:bg-white/5 hover:text-white ${
                  isActive
                    ? 'bg-purple-500/20 text-purple-300 border-l-2 border-purple-500'
                    : 'text-gray-400 border-l-2 border-transparent'
                }`}
                style={{ paddingLeft: `${12 + indent}px` }}
              >
                <span className="flex items-center gap-2">
                  {isActive && (
                    <ChevronRight className="w-3 h-3 text-purple-400 flex-shrink-0" />
                  )}
                  <span
                    className={`line-clamp-2 ${heading.level === 1 ? 'font-medium' : ''} ${heading.level === 2 ? 'font-normal' : ''} ${heading.level === 3 ? 'text-xs' : ''}`}
                  >
                    {heading.text}
                  </span>
                </span>
              </button>
            </li>
          );
        })}
      </ul>

      {/* Прогресс чтения */}
      <div className="mt-4 px-3">
        <div className="flex items-center justify-between text-xs text-gray-500 mb-1">
          <span>{t('mobileToc.readingProgress')}</span>
          <span>{Math.round(progress)}%</span>
        </div>
        <div className="h-1 bg-white/10 rounded-full overflow-hidden">
          <div
            className="h-full bg-gradient-to-r from-purple-500 to-pink-500 rounded-full transition-all duration-150"
            style={{ width: `${progress}%` }}
          />
        </div>
      </div>
    </nav>
  );
}

export default TableOfContents;
