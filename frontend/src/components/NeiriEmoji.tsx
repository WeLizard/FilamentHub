import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

import { getNeiriEmojis } from './neiriEmojiCatalog';

const emojiById = new Map(getNeiriEmojis().map((emoji) => [emoji.id, emoji]));

/** Render only known text tokens as bundled images; all other content stays text. */
export function NeiriEmojiText({ text }: { text: string }) {
  const { t } = useTranslation();
  const parts: ReactNode[] = [];
  let lastIndex = 0;

  for (const match of text.matchAll(/:neiri:([a-z0-9-]+):/g)) {
    const emoji = emojiById.get(match[1]);
    if (!emoji) continue;

    if (match.index > lastIndex) parts.push(text.slice(lastIndex, match.index));
    parts.push(
      <img
        key={`${match.index}-${emoji.id}`}
        src={`/brand/mascot/emoji/${emoji.file}`}
        alt={t(`emojiPicker.neiriNames.${emoji.id}`)}
        title={t('emojiPicker.neiriTokenName', { name: t(`emojiPicker.neiriNames.${emoji.id}`) })}
        className="inline-block h-8 w-8 align-[-0.4em] object-contain [image-rendering:pixelated]"
      />,
    );
    lastIndex = match.index + match[0].length;
  }

  if (lastIndex < text.length) parts.push(text.slice(lastIndex));
  return <>{parts.length > 0 ? parts : text}</>;
}
