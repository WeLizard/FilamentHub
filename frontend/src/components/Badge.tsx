import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { AchievementCode } from '../types/api';
import { ACHIEVEMENT_CONFIG } from '../data/achievementConfig';

export const AchievementBadge: React.FC<{
  code: AchievementCode;
  size?: 'sm' | 'md' | 'lg';
  showArtwork?: boolean;
}> = ({ code, size = 'md', showArtwork = false }) => {
  const { t } = useTranslation();
  const [artworkFailed, setArtworkFailed] = useState(false);
  const config = ACHIEVEMENT_CONFIG[code];
  const Icon = config.icon;
  const sizeClasses = { sm: 'h-4 w-4', md: 'h-5 w-5', lg: 'h-6 w-6' };
  return (
    <span
      className={`inline-flex items-center ${showArtwork && config.artworkSrc ? 'h-full w-full' : ''}`}
      title={t(config.titleKey)}
    >
      {showArtwork && config.artworkSrc && !artworkFailed ? (
        <span className="relative block h-full w-full">
          <img
            src={config.artworkSrc}
            alt=""
            className="absolute inset-0 h-full w-full object-cover"
            style={{ clipPath: 'inset(5.75% round 12%)' }}
            onError={() => setArtworkFailed(true)}
          />
          {config.artworkFrameSrc && (
            <img
              src={config.artworkFrameSrc}
              alt=""
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 h-full w-full object-contain"
            />
          )}
        </span>
      ) : (
        <Icon className={`${sizeClasses[size]} ${config.color}`} />
      )}
    </span>
  );
};
