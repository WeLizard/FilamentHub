import { useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { OTHER_MATERIAL_BASE, materialBaseLabel } from '../utils/materialTypeGroups';

/** Chip height (30 px) plus the row gap (8 px): rows start this far apart. */
const ROW_STEP_PX = 38;
const VISIBLE_ROWS = 2;

interface MaterialFamilyChipsProps {
  /** Family keys in display order; OTHER_MATERIAL_BASE stands for "no base type". */
  families: string[];
  counts: ReadonlyMap<string, number>;
  total: number;
  /** Selected family, or null for all. */
  selected: string | null;
  onSelect: (base: string | null) => void;
}

/**
 * One-tap material family filter. Shows two rows of chips; the rest hide behind
 * a "N more" button. The selected chip always stays in the visible part.
 */
export function MaterialFamilyChips({ families, counts, total, selected, onSelect }: MaterialFamilyChipsProps) {
  const { t } = useTranslation();
  const listRef = useRef<HTMLDivElement | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [hidden, setHidden] = useState(0);

  // The selected chip goes first (right after "All") so that collapsing never hides it.
  const ordered = selected == null ? families : [selected, ...families.filter((base) => base !== selected)];
  const items = [null, ...ordered];
  const signature = `${items.join('|')}#${total}`;

  useLayoutEffect(() => {
    const list = listRef.current;
    if (!list) return;
    const measure = () => {
      const chips = Array.from(list.children) as HTMLElement[];
      const firstTop = chips[0]?.offsetTop ?? 0;
      setHidden(chips.filter((chip) => chip.offsetTop - firstTop >= ROW_STEP_PX * VISIBLE_ROWS).length);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(list);
    return () => observer.disconnect();
  }, [signature]);

  return (
    <div className="mt-3">
      <div
        ref={listRef}
        role="group"
        aria-label={t('brandDetailPage.materialType')}
        className={`flex flex-wrap gap-2 ${expanded ? '' : 'max-h-[68px] overflow-hidden'}`}
      >
        {items.map((base) => {
          const isSelected = selected === base;
          const count = base == null ? total : counts.get(base);
          return (
            <button
              key={base ?? 'all'}
              type="button"
              aria-pressed={isSelected}
              onClick={() => onSelect(base)}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-sm transition-colors ${
                isSelected
                  ? 'border-purple-400 bg-purple-600 text-white'
                  : 'border-white/15 bg-white/5 text-gray-300 hover:bg-white/10'
              }`}
            >
              {base == null
                ? t('brandDetailPage.allMaterials')
                : materialBaseLabel(t, base === OTHER_MATERIAL_BASE ? null : base)}
              {count != null && <span className={isSelected ? 'text-purple-100' : 'text-gray-500'}>{count}</span>}
            </button>
          );
        })}
      </div>
      {(hidden > 0 || expanded) && (
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((value) => !value)}
          className="mt-2 text-sm text-purple-300 transition-colors hover:text-purple-200"
        >
          {expanded ? t('brandDetailPage.lessMaterials') : t('brandDetailPage.moreMaterials', { count: hidden })}
        </button>
      )}
    </div>
  );
}
