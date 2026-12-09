/** Компонент секции цвета материала с поддержкой режимов preview и edit */

import React, { useState, useEffect, useMemo, useRef, useId } from 'react';
import { useTranslation } from 'react-i18next';
import { createPortal } from 'react-dom';
import { Lightbulb, Moon, Sun } from 'lucide-react';
import { FilamentPreview } from './FilamentPreview';
import { SegmentedToggle } from './SegmentedToggle';
import { HSLColorPicker } from './HSLColorPicker';
import { useModalPortalRef } from './ModalOverlay';
import type { FilamentAdditive, FilamentVisualSettings } from '../types/api';
import { rodContextFor, STUDIO_RENDER_CONTEXT, type RodScene } from '../utils/rodRenderContext';
import { formatRalCode, normalizeRalCode } from '../utils/ralCode';
import { normalizeColorHex } from '../utils/colorHex';

interface ColorMaterialSectionProps {
  /** Режим работы: preview (только отображение) или edit (редактирование) */
  mode?: 'preview' | 'edit';
  
  /** Название цвета */
  colorName: string;
  /** Callback при изменении названия цвета (только в режиме edit) */
  onColorNameChange?: (value: string) => void;
  
  /** HEX цвет */
  colorHex: string;
  /** Placeholder for an intentionally unknown catalogue color. */
  hexPlaceholder?: string;
  /** Callback при изменении HEX цвета (только в режиме edit) */
  onColorHexChange?: (value: string) => void;
  /** Field-specific validation message for an invalid RGB HEX value. */
  hexError?: string;

  /** Необязательный четырёхзначный код RAL Classic */
  ralCode?: string;
  /** Callback при изменении RAL-кода */
  onRalCodeChange?: (value: string) => void;
  
  /** Расширенные визуальные настройки (опционально) */
  visualSettings?: FilamentVisualSettings | null;
  
  /** Состав материала: уточняет рисунок наполнителей и армирования */
  additives?: FilamentAdditive[];

  /** Размер превью филамента */
  previewSize?: 'small' | 'medium' | 'large';
  
  /** Класс для контейнера */
  className?: string;
  
  /** Опциональная кнопка справа от HEX инпута */
  rightButton?: React.ReactNode;

  /** Country editors may change the local name while the shared appearance stays locked. */
  colorNameDisabled?: boolean;
  colorAppearanceDisabled?: boolean;
}

export const ColorMaterialSection: React.FC<ColorMaterialSectionProps> = ({
  mode = 'edit',
  colorName,
  onColorNameChange,
  colorHex,
  hexPlaceholder = '#FF0000',
  onColorHexChange,
  hexError,
  ralCode = '',
  onRalCodeChange,
  visualSettings,
  additives,
  previewSize = 'medium',
  className = '',
  rightButton,
  colorNameDisabled = false,
  colorAppearanceDisabled = false,
}) => {
  const { t } = useTranslation();
  const hexInputId = useId();
  const normalizedColorHex = normalizeColorHex(colorHex);
  const isEditMode = mode === 'edit';
  const [isColorPickerOpen, setIsColorPickerOpen] = useState(false);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const modalPortalRef = useModalPortalRef<HTMLDivElement>();
  const [pickerPosition, setPickerPosition] = useState<{ bottom: number; left: number } | null>(null);

  // Viewing conditions of the artwork; only what the chosen material reacts to is offered.
  const [scene, setScene] = useState<RodScene>('studio');
  const [heat, setHeat] = useState(STUDIO_RENDER_CONTEXT.heat ?? 0.24);
  const [lightAngle, setLightAngle] = useState(0);
  const previewEffects = visualSettings?.effects?.length
    ? visualSettings.effects
    : (visualSettings?.filler ? [visualSettings.filler] : []);
  const reactsToLight = previewEffects.some((effect) => ['luminescent', 'fluorescent', 'uv_reactive', 'photochromic'].includes(effect));
  const isThermochromic = visualSettings?.color_type === 'thermochromic';
  const reactsToAngle = previewEffects.some((effect) => ['pearlescent', 'color_shift'].includes(effect));
  const previewContext = useMemo(
    () => rodContextFor(reactsToLight ? scene : 'studio', heat, lightAngle),
    [reactsToLight, scene, heat, lightAngle],
  );

  // Высота соответствует высоте input полей (py-3 = 12px padding сверху/снизу, плюс высота текста)
  // Input поля имеют высоту примерно 48px (h-12)
  const fieldHeight = '48px'; // h-12 в Tailwind

  // Вычисляем позицию пикера для portal
  useEffect(() => {
    if (isColorPickerOpen && buttonRef.current) {
      const updatePosition = () => {
        if (buttonRef.current) {
          const rect = buttonRef.current.getBoundingClientRect();
          // Пикер должен быть над кнопкой, используем bottom позиционирование
          // bottom = расстояние от нижнего края viewport до верхнего края кнопки
          const viewportHeight = window.innerHeight;
          const bottom = viewportHeight - rect.top;
          setPickerPosition({
            bottom: bottom + 10, // 10px отступ над кнопкой
            left: rect.left + rect.width / 2, // Центр кнопки
          });
        }
      };

      updatePosition();
      window.addEventListener('scroll', updatePosition, true);
      window.addEventListener('resize', updatePosition);

      return () => {
        window.removeEventListener('scroll', updatePosition, true);
        window.removeEventListener('resize', updatePosition);
      };
    } else {
      setPickerPosition(null);
    }
  }, [isColorPickerOpen]);

  return (
    <div className={className}>
      <label className="block text-gray-300 mb-2 text-sm font-medium">{t('colorMaterial.sectionLabel')}</label>
      
      {/* Flex layout: Название цвета | Preview | HEX - все выровнены по высоте */}
      <div className="grid grid-cols-1 items-end gap-3 sm:grid-cols-[minmax(12rem,1fr)_auto_8rem_7rem_auto]">
        {/* Инпут названия цвета (слева) */}
        <div className="min-w-0">
          <label className="block text-gray-400 mb-1 text-xs font-medium">{t('colorMaterial.colorName')}</label>
          {isEditMode ? (
            <input
              type="text"
              value={colorName}
              onChange={(e) => onColorNameChange?.(e.target.value)}
              disabled={colorNameDisabled}
              placeholder={t('createFilament.colorNamePlaceholder')}
              className="w-full h-12 px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 placeholder:text-center focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all disabled:cursor-not-allowed disabled:opacity-60"
            />
          ) : (
            <div className="h-12 px-4 py-3 bg-white/5 border border-white/10 rounded-xl text-white flex items-center">
              {colorName || <span className="text-gray-400 italic">{t('colorMaterial.notSpecified')}</span>}
            </div>
          )}
        </div>

        {/* Визуальное превью прутка - кликабельная кнопка для выбора цвета */}
        {/* Масштабируем FilamentPreview до 48px (medium = 60px, scale = 48/60 = 0.8) */}
        <div className="flex-shrink-0">
          {isEditMode && (
            <label className="block text-gray-400 mb-1 text-xs font-medium text-center">{t('colorMaterial.pickColor')}</label>
          )}
          <div 
            className="relative flex items-center justify-center"
            style={{ height: fieldHeight }}
          >
            {isEditMode ? (
              <div className="relative flex items-center justify-center h-full">
                {/* Filament Preview - кликабельная кнопка для открытия пикера */}
                <div className="relative z-10">
                  <button
                    ref={buttonRef}
                    type="button"
                    disabled={colorAppearanceDisabled}
                    onClick={() => setIsColorPickerOpen(!isColorPickerOpen)}
                    className="cursor-pointer hover:opacity-80 transition-opacity flex items-center justify-center h-full disabled:cursor-not-allowed disabled:opacity-60"
                    title={t('createFilament.clickToPickColor')}
                  >
                    <div style={{ transform: 'scale(0.8)', transformOrigin: 'center' }}>
                      <FilamentPreview
                        colorHex={normalizedColorHex ?? '#FFFFFF'}
                        visualSettings={visualSettings}
                        additives={additives}
                        context={previewContext}
                        size={previewSize}
                      />
                    </div>
                  </button>
                  {/* HSL Color Picker - рендерим через portal вне модального окна */}
                  {isColorPickerOpen && pickerPosition && createPortal(
                    <div
                      ref={modalPortalRef}
                      data-modal-portal=""
                      className="fixed z-[10000]"
                      style={{
                        bottom: `${pickerPosition.bottom}px`,
                        left: `${pickerPosition.left}px`,
                        transform: 'translateX(-50%)',
                      }}
                    >
                    <HSLColorPicker
                      color={normalizedColorHex ?? '#FFFFFF'}
                      onChange={(hex) => onColorHexChange?.(hex)}
                      isOpen={isColorPickerOpen}
                      onToggle={setIsColorPickerOpen}
                    />
                    </div>,
                    document.body
                  )}
                </div>
              </div>
            ) : (
              <div className="h-full flex items-center justify-center">
                <div style={{ transform: 'scale(0.8)', transformOrigin: 'center' }}>
                  <FilamentPreview
                    colorHex={normalizedColorHex ?? '#FFFFFF'}
                    visualSettings={visualSettings}
                    additives={additives}
                    context={previewContext}
                    size={previewSize}
                  />
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Инпут HEX (справа) */}
        <div className="w-32">
          <label htmlFor={hexInputId} className="block text-gray-400 mb-1 text-xs font-medium">{t('colorMaterial.hexColor')}</label>
          {isEditMode ? (
            <input
              id={hexInputId}
              type="text"
              value={colorHex}
              disabled={colorAppearanceDisabled}
              aria-invalid={Boolean(hexError)}
              aria-describedby={hexError ? `${hexInputId}-error` : undefined}
              onChange={(e) => {
                // Разрешаем свободный ввод - можно писать любой текст
                onColorHexChange?.(e.target.value);
              }}
              onBlur={(event) => {
                const normalized = normalizeColorHex(event.currentTarget.value);
                if (normalized) onColorHexChange?.(normalized);
              }}
              placeholder={hexPlaceholder}
              className={`w-full h-12 px-4 py-3 bg-white/10 border rounded-xl text-white placeholder-gray-400 placeholder:text-center focus:outline-none focus:ring-2 focus:border-transparent transition-all font-mono text-sm disabled:cursor-not-allowed disabled:opacity-60 ${hexError ? 'border-red-400/70 focus:ring-red-400' : 'border-white/20 focus:ring-purple-500'}`}
            />
          ) : (
            <div className="h-12 px-4 py-3 bg-white/5 border border-white/10 rounded-xl text-white flex items-center font-mono text-sm">
              {colorHex || <span className="text-gray-400 italic">#000000</span>}
            </div>
          )}
          {isEditMode && hexError && <p id={`${hexInputId}-error`} role="alert" className="mt-1 text-xs text-red-200">{hexError}</p>}
        </div>

        {/* RAL — справочный код; экранный цвет по-прежнему задаётся HEX */}
        <div className="w-28">
          <label className="mb-1 block text-xs font-medium text-gray-400">{t('colorMaterial.ralCode')}</label>
          {isEditMode ? (
            <input
              type="text"
              value={ralCode}
              disabled={colorAppearanceDisabled}
              onChange={(event) => onRalCodeChange?.(event.target.value)}
              onBlur={(event) => onRalCodeChange?.(normalizeRalCode(event.target.value))}
              placeholder="RAL 3020"
              maxLength={8}
              className="h-12 w-full rounded-xl border border-white/20 bg-white/10 px-3 py-3 text-center font-mono text-sm text-white placeholder-gray-500 transition-all focus:border-transparent focus:outline-none focus:ring-2 focus:ring-purple-500 disabled:cursor-not-allowed disabled:opacity-60"
              title={t('colorMaterial.ralHint')}
            />
          ) : (
            <div className="flex h-12 items-center rounded-xl border border-white/10 bg-white/5 px-3 font-mono text-sm text-white">
              {ralCode ? formatRalCode(ralCode) : <span className="text-gray-400">—</span>}
            </div>
          )}
        </div>

        {/* Опциональная кнопка справа от HEX инпута */}
        {rightButton && (
          <div className="flex items-end flex-shrink-0">
            {rightButton}
          </div>
        )}
      </div>

      {(reactsToLight || isThermochromic || reactsToAngle) && (
        <div className="mt-3 flex flex-wrap items-center gap-x-6 gap-y-3 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-3 text-xs text-gray-400">
          {reactsToLight && (
            <div className="flex items-center gap-3">
              <span>{t('colorMaterial.view.light')}</span>
              <SegmentedToggle
                value={scene}
                onChange={setScene}
                options={[
                  { value: 'studio', label: t('colorMaterial.view.studio'), icon: Lightbulb },
                  { value: 'dark', label: t('colorMaterial.view.dark'), icon: Moon },
                  { value: 'uv', label: t('colorMaterial.view.uv'), icon: Sun },
                ]}
                ariaLabel={t('colorMaterial.view.light')}
                showLabels
                labelClassName="hidden sm:inline"
              />
            </div>
          )}
          {isThermochromic && (
            <label className="flex items-center gap-3" title={t('colorMaterial.view.heatHint')}>
              <span>{t('colorMaterial.view.heat')} {Math.round(heat * 100)}%</span>
              <input
                type="range"
                min={0}
                max={100}
                value={Math.round(heat * 100)}
                onChange={(event) => setHeat(Number(event.target.value) / 100)}
                className="w-40 accent-purple-500"
              />
              <span>{t('colorMaterial.view.heatEnds')}</span>
            </label>
          )}
          {reactsToAngle && (
            <label className="flex items-center gap-3">
              <span>{t('colorMaterial.view.angle')}</span>
              <input
                type="range"
                min={-100}
                max={100}
                value={Math.round(lightAngle * 100)}
                onChange={(event) => setLightAngle(Number(event.target.value) / 100)}
                className="w-40 accent-purple-500"
              />
            </label>
          )}
        </div>
      )}
    </div>
  );
};
