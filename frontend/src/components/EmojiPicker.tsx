import { useEffect, useId, useRef, useState, type RefObject } from 'react';
import { SmilePlus } from 'lucide-react';
import { useTranslation } from 'react-i18next';

const EMOJIS = [
  '😀', '😄', '🙂', '😊', '😉', '🤔',
  '😅', '😢', '😡', '👀', '❓', '💡',
  '👍', '👎', '👏', '🙏', '🎉', '✅',
  '⚠️', '❤️', '🔥', '🚀', '🧵', '🛠️',
] as const;

interface EmojiPickerProps {
  /** The field the emoji goes into; its selection decides where. */
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  maxLength?: number;
  /** Open below the button when there is no room above it. */
  placement?: 'top' | 'bottom';
  buttonClassName?: string;
}

/** Emoji button for a message field: inserts at the caret and keeps typing focus. */
export function EmojiPicker({
  textareaRef,
  value,
  onChange,
  disabled = false,
  maxLength,
  placement = 'top',
  buttonClassName = 'h-10 w-10',
}: EmojiPickerProps) {
  const { t } = useTranslation();
  const [opened, setOpen] = useState(false);
  const open = opened && !disabled;
  const rootRef = useRef<HTMLDivElement>(null);
  const panelId = useId();

  useEffect(() => {
    if (!open) return undefined;
    const closeOnOutsidePointer = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    // Capture phase: Escape closes the palette first and the dialog around it
    // stays open; typing in the message means the choice is over.
    const closeOnKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        setOpen(false);
        textareaRef.current?.focus();
      } else if (!rootRef.current?.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('pointerdown', closeOnOutsidePointer);
    document.addEventListener('keydown', closeOnKey, true);
    return () => {
      document.removeEventListener('pointerdown', closeOnOutsidePointer);
      document.removeEventListener('keydown', closeOnKey, true);
    };
  }, [open, textareaRef]);

  const insert = (emoji: string) => {
    const textarea = textareaRef.current;
    const start = textarea?.selectionStart ?? value.length;
    const end = textarea?.selectionEnd ?? start;
    const next = `${value.slice(0, start)}${emoji}${value.slice(end)}`;
    if (maxLength !== undefined && next.length > maxLength) return;
    const caret = start + emoji.length;
    onChange(next);
    requestAnimationFrame(() => {
      textarea?.focus();
      textarea?.setSelectionRange(caret, caret);
    });
  };

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        disabled={disabled}
        aria-label={t('emojiPicker.add')}
        title={t('emojiPicker.add')}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={() => setOpen((current) => !current)}
        className={`grid ${buttonClassName} place-items-center rounded-lg border border-white/15 text-gray-300 transition hover:bg-white/10 hover:text-white focus:outline-none focus:ring-2 focus:ring-purple-500 disabled:cursor-not-allowed disabled:opacity-50`}
      >
        <SmilePlus className="h-4 w-4" />
      </button>
      {open && (
        <div
          id={panelId}
          role="dialog"
          aria-label={t('emojiPicker.title')}
          className={`absolute left-0 z-30 grid w-max grid-cols-6 gap-1 rounded-xl border border-white/15 bg-gray-950/95 p-2 shadow-2xl shadow-black/50 backdrop-blur-md ${
            placement === 'top' ? 'bottom-full mb-2' : 'top-full mt-2'
          }`}
        >
          {EMOJIS.map((emoji) => (
            <button
              key={emoji}
              type="button"
              aria-label={t('emojiPicker.insert', { emoji })}
              // Keep the caret in the message field while choosing.
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => insert(emoji)}
              className="flex h-9 w-9 items-center justify-center rounded-lg text-xl transition hover:bg-white/10 focus:outline-none focus:ring-2 focus:ring-purple-500"
            >
              {emoji}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
