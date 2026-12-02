export interface NeiriEmojiDefinition {
  id: string;
  file: string;
}

const NEIRI_EMOJIS: readonly NeiriEmojiDefinition[] = [
  { id: 'grin', file: 'neiri-grin.png' },
  { id: 'laugh', file: 'neiri-laugh.png' },
  { id: 'neutral', file: 'neiri-neutral.png' },
  { id: 'smile', file: 'neiri-smile.png' },
  { id: 'wink', file: 'neiri-wink.png' },
  { id: 'thinking', file: 'neiri-thinking.png' },
  { id: 'nervous', file: 'neiri-nervous.png' },
  { id: 'cry', file: 'neiri-cry.png' },
  { id: 'angry', file: 'neiri-angry.png' },
  { id: 'surprise', file: 'neiri-surprise.png' },
  { id: 'confused', file: 'neiri-confused.png' },
  { id: 'idea', file: 'neiri-idea.png' },
  { id: 'thumbs-up', file: 'neiri-thumbs-up.png' },
  { id: 'thumbs-down', file: 'neiri-thumbs-down.png' },
  { id: 'clap', file: 'neiri-clap.png' },
  { id: 'thanks', file: 'neiri-thanks.png' },
  { id: 'celebration', file: 'neiri-celebration.png' },
  { id: 'confirmed', file: 'neiri-confirmed.png' },
  { id: 'warning', file: 'neiri-warning.png' },
  { id: 'love', file: 'neiri-love.png' },
  { id: 'fire', file: 'neiri-fire.png' },
  { id: 'rocket', file: 'neiri-rocket.png' },
  { id: 'filament', file: 'neiri-filament.png' },
  { id: 'tools', file: 'neiri-tools.png' },
  { id: 'exclamation', file: 'exclamation.png' },
  { id: 'question', file: 'question.png' },
  { id: 'flame', file: 'flame.png' },
  { id: 'spool', file: 'spool.png' },
  { id: 'wrench', file: 'wrench.png' },
  { id: 'filamenthub', file: 'filamenthub.png' },
  { id: 'printer', file: 'printer.png' },
  { id: 'printing', file: 'printing.png' },
  { id: 'benchy', file: 'benchy.png' },
  { id: 'spaghetti', file: 'spaghetti.png' },
  { id: 'caliper', file: 'caliper.png' },
] as const;

export function getNeiriEmojis(): readonly NeiriEmojiDefinition[] {
  return NEIRI_EMOJIS;
}

export function getNeiriEmojiToken(id: string): string {
  return `:neiri:${id}:`;
}
