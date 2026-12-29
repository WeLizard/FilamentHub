import { Users } from 'lucide-react';
import { useTranslation } from 'react-i18next';

interface OwnerKeepsNoteProps {
  owner: string | null | undefined;
  kind: 'connection' | 'profiles';
}

export function OwnerKeepsNote({ owner, kind }: OwnerKeepsNoteProps) {
  const { t } = useTranslation();
  const key = kind === 'connection'
    ? 'printerWorkspace.shared.connectionByOwner'
    : 'printerWorkspace.shared.profilesByOwner';

  return (
    <div className="flex items-start gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-3 text-xs text-purple-100/80">
      <Users className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
      <span className="min-w-0 [overflow-wrap:anywhere]">{t(key, { owner: owner || '…' })}</span>
    </div>
  );
}
