/** Компонент для выбора рейтинга звёздами */

import React from 'react';
import { useTranslation } from 'react-i18next';
import { Star } from 'lucide-react';

interface StarRatingProps {
  rating: number; // 0.0 - 5.0 (0 = не выбрано)
  onChange?: (rating: number) => void; // Опциональный для readonly режима
  readonly?: boolean;
  size?: 'sm' | 'md' | 'lg';
}

export const StarRating: React.FC<StarRatingProps> = ({
  rating,
  onChange,
  readonly = false,
  size = 'md',
}) => {
  const { t } = useTranslation();
  const sizeClasses = {
    sm: 'w-4 h-4',
    md: 'w-5 h-5',
    lg: 'w-6 h-6',
  };

  const handleClick = (value: number) => {
    if (!readonly && onChange) {
      onChange(value);
    }
  };

  const handleMouseEnter = () => {
    if (!readonly) {
      // Можно добавить hover эффект
    }
  };

  return (
    <div className="flex items-center space-x-1">
      {[1, 2, 3, 4, 5].map((value) => {
        const isFilled = rating >= value;
        const isHalf = rating >= value - 0.5 && rating < value;

        return (
          <button
            key={value}
            type="button"
            aria-label={t('common.starsOfFive', { value })}
            onClick={() => handleClick(value)}
            onMouseEnter={() => handleMouseEnter()}
            className={`${readonly ? 'cursor-default' : 'cursor-pointer hover:scale-110'} transition-transform ${sizeClasses[size]}`}
            disabled={readonly}
          >
            <Star
              className={`${sizeClasses[size]} ${
                isFilled
                  ? 'text-yellow-400 fill-current'
                  : isHalf
                  ? 'text-yellow-400 fill-current opacity-50'
                  : 'text-gray-400'
              }`}
            />
          </button>
        );
      })}
      {rating > 0 && !readonly && (
        <span className="ml-2 text-gray-300 text-sm">{rating.toFixed(1)}</span>
      )}
    </div>
  );
};



