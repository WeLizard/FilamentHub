/** Модальное окно для создания/редактирования пресета */

import { useState, useEffect, FormEvent, useRef, useMemo } from 'react';
import React from 'react';
import { useTranslation } from 'react-i18next';
import { X, Save, Loader2, Check, Plus, CheckCircle, Sparkles, Palette } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { achievementsAPI, presetsAPI, filamentsAPI, brandsAPI, printersAPI } from '../api/client';
import { translateApiError } from '../utils/translateApiError';
import { filamentHolderMessage, readFilamentSlugHolder } from '../utils/filamentDuplicate';
import { useAuth } from '../contexts/AuthContext';
import type {
  AchievementCode,
  AchievementOverview,
  FilamentAdditive,
  FilamentPropertyClaim,
  Preset,
  Filament,
  Brand,
  Printer,
} from '../types/api';
import { sortMaterialTypes } from '../data/materialDefaults';
import { fetchTypicalMaterialValues, useTypicalMaterialValues } from '../hooks/useTypicalMaterialValues';
import { type SettingMode, isVisibleAtMode } from '../data/orcaFieldModes';
import { safeStorage } from '../utils/storage';
import { STANDARD_DIAMETERS } from '../utils/materialDensity';
import { MaterialTypeSelect } from './MaterialTypeSelect';
import { SettingModeSelector } from './SettingModeSelector';
import { EditGCodeModal } from './EditGCodeModal';
import { CustomSelect } from './CustomSelect';
import type { FilamentVisualSettings } from '../types/api';
import { Dropdown } from './Dropdown';
import { useClickOutside } from '../hooks/useClickOutside';
import { ModalOverlay } from './ModalOverlay';
import { InfoHint } from './InfoHint';
import { ConfirmModal } from './ConfirmModal';
import { RecommendedTempsField, EMPTY_RECOMMENDED_TEMPS } from './RecommendedTempsField';
import type { RecommendedTemps } from './RecommendedTempsField';
import { NozzleHardnessField } from './NozzleHardnessField';
import { useDebounce } from '../hooks/useDebounce';
import { ColorMaterialSection } from './ColorMaterialSection';
import { FloatingHSLColorPicker } from './FloatingHSLColorPicker';
import { FilamentFeaturesEditor } from './FilamentFeaturesEditor';
import { ThermochromicTempField } from './ThermochromicTempField';
import {
  COLOR_TYPE_CODES,
  FINISH_CODES,
  mergeVisualEffects,
  requiredColorCount,
  type ColorTypeCode,
  type FinishCode,
} from '../data/filamentFeatures';
import { currencySymbol } from '../utils/currency';
import { normalizeFilamentColor } from '../utils/calculatorMaterialColors';
import { hasNonStandardDiameter } from '../utils/filamentFacts';
import {
  applyOrcaBooleanFromUi,
  applyOrcaLinesFromUi,
  applyOrcaUiSetting,
  cloneOrcaSettings,
  firstOrcaSetting,
  formatOrcaFlowRatio,
  normalizeOrcaSettingsForUi,
  ORCA_EXTRA_FIELD_KEYS,
  orcaExtraFieldKind,
  ORCA_MAX_BED_TEMPERATURE,
  ORCA_MAX_NOZZLE_TEMPERATURE,
  readOrcaExtraFields,
  readManualOverrides,
  applyManualOverride,
  readOrcaNumber,
  readOrcaPlateTemperatures,
  readOrcaText,
} from '../utils/orcaPresetSettings';
import { loadFilamentPresetSchema } from '../utils/orcaPresetSchema';
import {
  applyOrcaSerializedText,
  buildBedPlateTable,
  readOrcaSerializedText,
  humanizeOrcaKey,
  schemaEntryLabel,
  schemaEnumOptions,
  schemaGroupTitle,
  schemaOptionMode,
  schemaOptionText,
  schemaPageTitle,
  schemaRowTextForKey,
  type SchemaOptionText,
  type ViewLanguage,
} from '../utils/orcaSchemaView';
import { normalizeSiteLocale } from '../utils/siteLocale';

import { FilamentSummaryCard } from './FilamentSummaryCard';
import { OrcaSchemaField } from './OrcaSchemaField';
import { printerCatalogLabel } from '../utils/printerLabel';
import {
  FilamentHandlingEditor,
  type FilamentHandlingFormValue,
  isHandlingGuidanceComplete,
  normalizeChemicalGuidance,
  parseBedAdhesives,
} from './FilamentHandlingEditor';
import { DensityField } from './DensityField';
import { toast } from './Toast';
import { FilamentCorrectionRequestModal } from './FilamentCorrectionRequestModal';
import { PresetColorCopyDialog } from './PresetColorCopyDialog';
import { PresetOrigin } from './PresetOrigin';
import {
  canCopyForColor,
  colorLabel,
  colorVariantsQueryKey,
  isColorCopyDraft,
  nameForColor,
} from '../utils/presetColorCopy';
import { notifyProfileChanged } from '../utils/pluginBridge';
import { ACHIEVEMENT_CONFIG } from './Badge';
import type { AxiosError } from 'axios';
import { apiErrorDetail } from '../utils/apiErrorDetail';

// Список стандартных типов материалов (FDM/FFF)
const MATERIAL_TYPES = [
  'PLA',
  'ABS',
  'PETG',
  'TPU',
  'ASA',
  'PC',
  'PA', // Nylon
  'PA-CF', // Nylon с углеволокном
  'PLA-CF', // PLA с углеволокном
  'PEEK',
  'HIPS',
  'PP',
  'PVA',
  'PLA+',
  'PETG+',
  'ABS+',
];

const IRONING_FIELD_KEYS = [
  'filament_ironing_flow',
  'filament_ironing_spacing',
  'filament_ironing_inset',
  'filament_ironing_speed',
];

const WIPE_TOWER_FIELD_KEYS = [
  'filament_tower_interface_pre_extrusion_dist',
  'filament_tower_interface_pre_extrusion_length',
  'filament_tower_ironing_area',
  'filament_tower_interface_purge_volume',
  'filament_tower_interface_print_temp',
];

// Plate keys the per-plate table does not show; they follow the top «Bed» field only.
const HIDDEN_BED_TEMPERATURE_KEYS = ['bed_temperature'];

// The single «Bed» field means the standard PEI plates. Every other plate stays
// with the parent profile until the person fills its own cell: Orca keeps a
// plate's own value (a Bambu PLA prints at 35 °C on the Cool Plate) and uses 0
// for a plate the material must not be printed on.
const BED_TEMP_PLATE_KEYS = new Set([
  'hot_plate_temp',
  'hot_plate_temp_initial_layer',
  'textured_plate_temp',
  'textured_plate_temp_initial_layer',
]);

interface CreatePresetModalProps {
  isOpen: boolean;
  onClose: () => void;
  preset?: Preset | null; // Если передан, то редактирование, иначе создание
  filamentId?: number; // ID материала (если создание нового пресета)
  brandId?: number; // ID бренда для фильтрации материалов в контексте кабинета
  officialContext?: boolean;
  createFromPreset?: boolean;
  /** Save only the catalogue material, then return it to the caller without creating a preset. */
  materialOnly?: boolean;
  onMaterialCreated?: (filament: Filament) => void;
  /** What is already known about the new material, e.g. read from a spool tag. */
  materialDraft?: MaterialDraft;
}

export interface MaterialDraft {
  brandId?: number;
  brandName?: string;
  materialType?: string;
  name?: string;
  /** #RRGGBB */
  colorHex?: string;
  diameter?: number;
  lineId?: number;
  requireColor?: boolean;
}

interface DuplicateFilamentSuggestion {
  id: number;
  name: string;
  brandName?: string;
  materialType?: string;
  colorName?: string;
  colorHex?: string;
  inactive?: boolean;
}

const normalizeColorName = (value?: string | null): string => (value || '').trim().toLowerCase();
const normalizeColorHex = (value?: string | null): string => (value || '').trim().toLowerCase();

const sameColorIdentity = (
  existingColorName?: string | null,
  existingColorHex?: string | null,
  incomingColorName?: string | null,
  incomingColorHex?: string | null,
): boolean => {
  // Совпадение цвета определяем по текстовому имени.
  // HEX учитываем только если имени цвета нет с обеих сторон.
  const existingName = normalizeColorName(existingColorName);
  const incomingName = normalizeColorName(incomingColorName);
  if (existingName || incomingName) {
    return existingName === incomingName;
  }

  const existingHex = normalizeColorHex(existingColorHex);
  const incomingHex = normalizeColorHex(incomingColorHex);
  if (existingHex || incomingHex) {
    return existingHex === incomingHex;
  }

  return true;
};

const colorIdentityKey = (colorName?: string | null, colorHex?: string | null): string => {
  const normalizedName = normalizeColorName(colorName);
  if (normalizedName) {
    return `name:${normalizedName}`;
  }

  const normalizedHex = normalizeColorHex(colorHex);
  if (normalizedHex) {
    return `hex:${normalizedHex}`;
  }

  return 'none';
};

const isAchievementCode = (code: string): code is AchievementCode => (
  Object.prototype.hasOwnProperty.call(ACHIEVEMENT_CONFIG, code)
);

interface SimilarBrand {
  id: number;
  name: string;
}

interface SimilarBrands {
  candidates: SimilarBrand[];
  // The name is identical, so "it is a different manufacturer" is not an option.
  exact: boolean;
  // A colour typed at the end of the brand name ("SNAP ROJO"), and the name without it.
  colorWord?: string;
  nameWithoutColor?: string;
}

export function readSimilarBrands(detail: unknown): SimilarBrands | null {
  if (!detail || typeof detail !== 'object') return null;
  const payload = detail as {
    code?: string;
    params?: {
      candidates?: SimilarBrand[];
      id?: number;
      name?: string;
      color_word?: string | null;
      name_without_color?: string | null;
    };
  };
  if (payload.code === 'ERR_BRAND_NAME_EXISTS') {
    const { id, name } = payload.params ?? {};
    return typeof id === 'number' && name ? { candidates: [{ id, name }], exact: true } : null;
  }
  if (payload.code !== 'ERR_BRAND_SIMILAR_EXISTS') return null;
  const candidates = Array.isArray(payload.params?.candidates) ? payload.params.candidates : [];
  const colorWord = payload.params?.color_word || undefined;
  const nameWithoutColor = payload.params?.name_without_color || undefined;
  if (candidates.length === 0 && !colorWord) return null;
  return { candidates, exact: false, colorWord, nameWithoutColor };
}

export const CreatePresetModal: React.FC<CreatePresetModalProps> = ({
  isOpen,
  onClose,
  preset: requestedPreset,
  filamentId,
  brandId,
  officialContext = false,
  createFromPreset = false,
  materialOnly = false,
  materialDraft,
  onMaterialCreated,
}) => {
  const { user } = useAuth();
  const { t, i18n } = useTranslation();

  // "Copy for another colour" swaps the edited preset for the new draft.
  const [colorCopy, setColorCopy] = useState<{ from: Preset | null | undefined; copy: Preset } | null>(null);
  const [showColorCopy, setShowColorCopy] = useState(false);
  // Closing ends the switch, so the next opening starts from what the caller passes.
  const [wasOpen, setWasOpen] = useState(isOpen);
  if (wasOpen !== isOpen) {
    setWasOpen(isOpen);
    if (!isOpen) {
      setColorCopy(null);
      setShowColorCopy(false);
    }
  }
  const preset = isOpen && colorCopy && colorCopy.from === requestedPreset
    ? colorCopy.copy
    : requestedPreset;

  // Определяем, является ли пресет черновиком (заготовкой)
  // Черновик = пресет без привязки к филаменту ИЛИ неактивный пресет без @fh в имени
  const isEditingPreset = Boolean(preset && !createFromPreset);
  const isDraft = Boolean(
    isEditingPreset
    && preset
    && (!preset.filament_id || (!preset.active && !preset.name?.includes('@fh')))
  );
  // A copy made here is reviewed already; the slicer-import review does not apply.
  const isCopyDraft = isDraft && isColorCopyDraft(preset);
  const canOfferColorCopy = isEditingPreset
    && !isDraft
    && !officialContext
    && !materialOnly
    && canCopyForColor(preset, user?.id);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [isOfficial, setIsOfficial] = useState(false);
  const [extruderTemp, setExtruderTemp] = useState(200);
  const [bedTemp, setBedTemp] = useState(60);
  // Empty means inherited: Orca takes the value from the parent material
  // profile and, for retraction, from the printer. A preset stores only what
  // the person entered or what came from a real source.
  const [flowRate, setFlowRate] = useState<number | ''>('');
  const [fanSpeed, setFanSpeed] = useState<number | ''>('');
  const [retractionLength, setRetractionLength] = useState<number | ''>('');
  const [retractionSpeed, setRetractionSpeed] = useState<number | ''>('');
  
  // Расширенные параметры OrcaSlicer (UI-friendly)
  // Вкладка "Профиль прутка"
  const [tempRangeLow, setTempRangeLow] = useState<number | ''>('');
  const [tempRangeHigh, setTempRangeHigh] = useState<number | ''>('');
  const [nozzleTempInitialLayer, setNozzleTempInitialLayer] = useState<number | ''>('');
  // Only values that belong to the preset: loaded from it or typed by a person.
  const [plateTemps, setPlateTemps] = useState<Record<string, number | ''>>({});
  const [bedTempInitialDefault, setBedTempInitialDefault] = useState<number | ''>('');
  // Set only by a person typing in the top «Bed» field; programmatic defaults never set it.
  const [bedTempEdited, setBedTempEdited] = useState(false);
  const [orcaExtraFields, setOrcaExtraFields] = useState<Record<string, string>>({});
  const [manualDensity, setManualDensity] = useState(false);
  const [idleTemperature, setIdleTemperature] = useState<number | ''>(''); // Температура ожидания
  const [softeningTemperature, setSofteningTemperature] = useState<number | ''>(''); // Температура размягчения
  const [volumetricSpeed, setVolumetricSpeed] = useState<number | ''>('');
  const [adaptiveVolumetricSpeed, setAdaptiveVolumetricSpeed] = useState(false);
  const [adaptivePressureAdvanceModel, setAdaptivePressureAdvanceModel] = useState('');
  const [filamentShrink, setFilamentShrink] = useState('');
  const [filamentShrinkageCompensationZ, setFilamentShrinkageCompensationZ] = useState('');
  const [defaultFilamentColour, setDefaultFilamentColour] = useState('');
  // filamentAdhesivenessCategory и filamentPrintable - НЕ нужны для агрегации (не указаны производителями)
  // Но нужны для импорта из OrcaSlicer - оставляем сеттеры для загрузки данных
  const [filamentAdhesivenessCategory, setFilamentAdhesivenessCategory] = useState<number | ''>('');
  const [filamentIsSupport, setFilamentIsSupport] = useState(false);
  const [filamentSoluble, setFilamentSoluble] = useState(false);
  const [filamentPrintable, setFilamentPrintable] = useState<number | ''>('');
  const [deretractionSpeed, setDeretractionSpeed] = useState<number | ''>('');
  const [retractionMinimumTravel, setRetractionMinimumTravel] = useState<number | ''>('');
  const [retractBeforeWipe, setRetractBeforeWipe] = useState('');
  const [retractAfterWipe, setRetractAfterWipe] = useState('');
  const [retractWhenChangingLayer, setRetractWhenChangingLayer] = useState(false);
  const [retractRestartExtra, setRetractRestartExtra] = useState<number | ''>('');
  const [retractLengthToolchange, setRetractLengthToolchange] = useState<number | ''>('');
  const [retractRestartExtraToolchange, setRetractRestartExtraToolchange] = useState<number | ''>('');
  const [filamentZHop, setFilamentZHop] = useState<number | ''>('');
  const [filamentZHopTypes, setFilamentZHopTypes] = useState('');
  const [retractLiftAbove, setRetractLiftAbove] = useState<number | ''>('');
  const [retractLiftBelow, setRetractLiftBelow] = useState<number | ''>('');
  const [retractLiftEnforce, setRetractLiftEnforce] = useState('');
  const [filamentWipe, setFilamentWipe] = useState(false);
  const [filamentWipeDistance, setFilamentWipeDistance] = useState<number | ''>('');
  // filamentFlushTemp и filamentFlushVolumetricSpeed - НЕ нужны для агрегации (для Wipe, специфично для пользователей)
  // Но нужны для импорта из OrcaSlicer - оставляем сеттеры для загрузки данных
  const [filamentFlushTemp, setFilamentFlushTemp] = useState<number | ''>('');
  const [filamentFlushVolumetricSpeed, setFilamentFlushVolumetricSpeed] = useState<number | ''>('');
  const [pressureAdvance, setPressureAdvance] = useState<number | ''>('');
  const [enablePressureAdvance, setEnablePressureAdvance] = useState(false);
  const [adaptivePressureAdvance, setAdaptivePressureAdvance] = useState(false);
  const [adaptivePABridges, setAdaptivePABridges] = useState<number | ''>('');
  const [adaptivePAOverhangs, setAdaptivePAOverhangs] = useState(false);
  const [chamberTemp, setChamberTemp] = useState<number | ''>('');
  const [chamberMinimalTemp, setChamberMinimalTemp] = useState<number | ''>('');
  const [enableChamberControl, setEnableChamberControl] = useState(false);
  
  // Вкладка "Охлаждение"
  const [fanMinSpeed, setFanMinSpeed] = useState<number | ''>('');
  const [fanMaxSpeed, setFanMaxSpeed] = useState<number | ''>('');
  const [fanCoolingLayerTime, setFanCoolingLayerTime] = useState<number | ''>(''); // Время слоя для мин. скорости
  const [fanMaxSpeedLayerTime, setFanMaxSpeedLayerTime] = useState<number | ''>(''); // Время слоя для макс. скорости
  // fanAlwaysOn удален - теперь используется reduceFanStopStartFreq (это и есть "Keep fan always on" в OrcaSlicer)
  const [overhangFanSpeed, setOverhangFanSpeed] = useState<number | ''>('');
  const [overhangFanThreshold, setOverhangFanThreshold] = useState('');
  const [closeFanFirstXLayers, setCloseFanFirstXLayers] = useState<number | ''>('');
  const [initialLayerFanSpeed, setInitialLayerFanSpeed] = useState<number | ''>('');
  const [fullFanSpeedLayer, setFullFanSpeedLayer] = useState<number | ''>('');
  const [reduceFanStopStartFreq, setReduceFanStopStartFreq] = useState(false);
  const [additionalCoolingFanSpeed, setAdditionalCoolingFanSpeed] = useState<number | ''>('');
  const [enableOverhangBridgeFan, setEnableOverhangBridgeFan] = useState(false);
  const [internalBridgeFanSpeed, setInternalBridgeFanSpeed] = useState<number | ''>('');
  const [ironingFanSpeed, setIroningFanSpeed] = useState<number | ''>('');
  const [supportMaterialInterfaceFanSpeed, setSupportMaterialInterfaceFanSpeed] = useState<number | ''>('');
  const [enableExhaustFan, setEnableExhaustFan] = useState(false); // Вкл. вытяжной вентилятор
  const [completePrintExhaustFanSpeed, setCompletePrintExhaustFanSpeed] = useState<number | ''>('');
  const [duringPrintExhaustFanSpeed, setDuringPrintExhaustFanSpeed] = useState<number | ''>('');
  const [activateAirFiltrationDuringPrint, setActivateAirFiltrationDuringPrint] = useState(true);
  const [activateAirFiltrationOnCompletion, setActivateAirFiltrationOnCompletion] = useState(true);
  
  // Вкладка "Переопределение параметров"
  const [slowDownForLayerCooling, setSlowDownForLayerCooling] = useState(false);
  // slowDownLayerTime - дубликат fanMaxSpeedLayerTime, используем только fanMaxSpeedLayerTime
  const [slowDownMinSpeed, setSlowDownMinSpeed] = useState<number | ''>('');
  const [dontSlowDownOuterWall, setDontSlowDownOuterWall] = useState(false);
  const [retractionDistancesWhenCut, setRetractionDistancesWhenCut] = useState('');
  const [longRetractionsWhenCut, setLongRetractionsWhenCut] = useState('');
  const [longRetractionsWhenEC, setLongRetractionsWhenEC] = useState(false);
  const [retractionDistancesWhenEC, setRetractionDistancesWhenEC] = useState<number | ''>('');
  
  // Вкладка "Дополнительно"
  const [filamentStartGcode, setFilamentStartGcode] = useState(''); // Стартовый G-код прутка
  const [filamentChangeExtrusionRoleGcode, setFilamentChangeExtrusionRoleGcode] = useState('');
  const [filamentEndGcode, setFilamentEndGcode] = useState(''); // Завершающий G-код прутка
  const [filamentMultitoolRamming, setFilamentMultitoolRamming] = useState(false);
  const [filamentMultitoolRammingFlow, setFilamentMultitoolRammingFlow] = useState<number | ''>('');
  const [filamentMultitoolRammingVolume, setFilamentMultitoolRammingVolume] = useState<number | ''>('');
  // filamentRammingParameters - сложный параметр, не для агрегации, не переносим в UI
  const [filamentToolchangeDelay, setFilamentToolchangeDelay] = useState<number | ''>('');
  const [filamentLoadingSpeed, setFilamentLoadingSpeed] = useState<number | ''>('');
  const [filamentLoadingSpeedStart, setFilamentLoadingSpeedStart] = useState<number | ''>('');
  const [filamentUnloadingSpeed, setFilamentUnloadingSpeed] = useState<number | ''>('');
  const [filamentUnloadingSpeedStart, setFilamentUnloadingSpeedStart] = useState<number | ''>('');
  const [filamentChangeLength, setFilamentChangeLength] = useState<number | ''>('');
  const [filamentCoolingInitialSpeed, setFilamentCoolingInitialSpeed] = useState<number | ''>('');
  const [filamentCoolingFinalSpeed, setFilamentCoolingFinalSpeed] = useState<number | ''>('');
  const [filamentCoolingMoves, setFilamentCoolingMoves] = useState<number | ''>('');
  const [filamentStampingDistance, setFilamentStampingDistance] = useState<number | ''>('');
  const [filamentStampingLoadingSpeed, setFilamentStampingLoadingSpeed] = useState<number | ''>('');
  const [filamentMinimalPurgeOnWipeTower, setFilamentMinimalPurgeOnWipeTower] = useState<number | ''>('');
  const [pelletFlowCoefficient, setPelletFlowCoefficient] = useState<number | ''>('');
  
  // Вкладка "Экструдер мм"
  const [filamentExtruderVariant, setFilamentExtruderVariant] = useState('');
  
  // Вкладка "Зависимости" - НЕ нужна для агрегации (не используется для расчета средних значений)
  // Но нужны для импорта из OrcaSlicer - оставляем сеттеры для загрузки данных
  const [compatiblePrints, setCompatiblePrints] = useState('');
  const [compatiblePrintsCondition, setCompatiblePrintsCondition] = useState('');
  
  // Вкладка "Заметки"
  const [filamentNotes, setFilamentNotes] = useState('');
  const [activeTab, setActiveTab] = useState<'profile' | 'cooling' | 'override' | 'advanced' | 'extruder' | 'notes'>('profile'); // Активная вкладка (как в OrcaSlicer)
  const [formDirty, setFormDirty] = useState(false);
  const [showDiscardConfirm, setShowDiscardConfirm] = useState(false);
  const requestClose = () => {
    if (formDirty) setShowDiscardConfirm(true);
    else onClose();
  };
  // Уровень сложности (как в OrcaSlicer: Simple/Advanced/Expert). Прячет продвинутые
  // вкладки/поля для новичков; уровни полей — из схемы Orca.
  // Выбор сохраняется — при следующем открытии не нужно переключать заново.
  const [settingMode, setSettingMode] = useState<SettingMode>(() => {
    const saved = safeStorage.get('fh_preset_setting_mode');
    return saved === 'simple' || saved === 'advanced' || saved === 'expert' ? saved : 'advanced';
  });
  useEffect(() => {
    safeStorage.set('fh_preset_setting_mode', settingMode);
    // Если активная вкладка спрятана текущим режимом — вернуться на «Профиль прутка».
    // «override» (Замещение настроек/ретракт) видно и в Simple — как в OrcaSlicer.
    if (!isVisibleAtMode('advanced', settingMode) && (activeTab === 'advanced' || activeTab === 'extruder')) {
      setActiveTab('profile');
    }
  }, [settingMode, activeTab]);
  const [error, setError] = useState<string | null>(null);
  const [duplicateFilamentSuggestion, setDuplicateFilamentSuggestion] = useState<DuplicateFilamentSuggestion | null>(null);
  const [selectedFilamentId, setSelectedFilamentId] = useState<number | null>(filamentId || null);
  const [isRelinkingFilament, setIsRelinkingFilament] = useState(false);
  const [correctionRequestOpen, setCorrectionRequestOpen] = useState(false);
  
  // Новые поля для создания нового филамента
  const [materialType, setMaterialType] = useState('');
  const [brandSearch, setBrandSearch] = useState('');
  const [selectedBrandId, setSelectedBrandId] = useState<number | null>(null);
  const [filamentName, setFilamentName] = useState('');
  const [filamentColorName, setFilamentColorName] = useState('');
  const [filamentColorHex, setFilamentColorHex] = useState('#FF0000');
  const [draftHasColorEvidence, setDraftHasColorEvidence] = useState(false);
  const [filamentRalCode, setFilamentRalCode] = useState('');
  // Расширенные характеристики цвета для нового филамента
  const [filamentVisualColorType, setFilamentVisualColorType] = useState<ColorTypeCode>('single');
  const [filamentVisualColors, setFilamentVisualColors] = useState<string[]>(['#FF0000']);
  const [filamentVisualFinish, setFilamentVisualFinish] = useState<FinishCode>('matte');
  const [filamentVisualEffects, setFilamentVisualEffects] = useState<string[]>([]);
  const [filamentAdditives, setFilamentAdditives] = useState<FilamentAdditive[]>([]);
  const resolvedFilamentVisualEffects = mergeVisualEffects(filamentVisualEffects, filamentAdditives);
  const [filamentPropertyClaims, setFilamentPropertyClaims] = useState<FilamentPropertyClaim[]>([]);
  const [filamentVisualTransparency, setFilamentVisualTransparency] = useState(false);
  const [filamentThermochromicTemp, setFilamentThermochromicTemp] = useState<number | null>(null);
  const [showFilamentAdvancedVisual, setShowFilamentAdvancedVisual] = useState(false);
  // Состояния для открытия/закрытия HSL пикеров для каждого цвета в расширенных настройках
  const [openColorPickers, setOpenColorPickers] = useState<boolean[]>([]);
  const colorPickerButtonRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const [filamentDiameter, setFilamentDiameter] = useState('1.75');
  const [filamentDensity, setFilamentDensity] = useState<number | ''>('');
  const [filamentHandling, setFilamentHandling] = useState<FilamentHandlingFormValue>({
    dryingRequired: false,
    dryingTemperatureC: '',
    dryingDurationHours: '',
    enclosureRequirement: 'none',
    chamberTemperatureC: '',
    bedAdhesivesText: '',
    chemicals: [],
  });
  const [filamentPricePerKg, setFilamentPricePerKg] = useState<number | ''>('');
  const [filamentSpoolWeight, setFilamentSpoolWeight] = useState<number | ''>('');
  const [filamentPriceUnit, setFilamentPriceUnit] = useState<'per_kg' | 'per_spool'>('per_kg');
  const [filamentRecTemps, setFilamentRecTemps] = useState<RecommendedTemps>(EMPTY_RECOMMENDED_TEMPS);
  const [filamentNozzleHrc, setFilamentNozzleHrc] = useState<number | null>(null);
  const [filamentDescription, setFilamentDescription] = useState('');
  const [showFilamentForm, setShowFilamentForm] = useState(false); // true = создать новый, false = выбрать существующий
  const [filamentSearch, setFilamentSearch] = useState(''); // Поиск существующего филамента
  const [showFilamentDropdown, setShowFilamentDropdown] = useState(false); // Показывать выпадающий список
  const [selectedFilament, setSelectedFilament] = useState<Filament | null>(null); // Выбранный филамент для отображения
  const [showBrandDropdown, setShowBrandDropdown] = useState(false); // Показывать выпадающий список брендов
  const [selectedPrinterIds, setSelectedPrinterIds] = useState<number[]>([]); // Выбранные принтеры
  const [printersCache, setPrintersCache] = useState<Record<number, Printer>>({});
  const [printerSearch, setPrinterSearch] = useState('');
  const debouncedPrinterSearch = useDebounce(printerSearch, 250);
  
  // Опции диаметра (из общего источника).
  const DIAMETER_OPTIONS = STANDARD_DIAMETERS.map((d) => d.toFixed(2));
  
  // Для создания нового бренда
  const [showBrandForm, setShowBrandForm] = useState(false); // true = создать новый бренд
  const [newBrandName, setNewBrandName] = useState(''); // Название нового бренда
  const [similarBrands, setSimilarBrands] = useState<SimilarBrands | null>(null);
  const [newBrandWebsite, setNewBrandWebsite] = useState(''); // Сайт нового бренда
  
  const filamentDropdownRef = useRef<HTMLDivElement>(null);
  const brandDropdownRef = useRef<HTMLDivElement>(null);
  const draftSuggestionsAppliedRef = useRef<number | null>(null);
  const queryClient = useQueryClient();
  const achievementQueryKey = ['achievement-overview', user?.id] as const;
  useQuery({
    queryKey: achievementQueryKey,
    queryFn: achievementsAPI.getMine,
    enabled: isOpen && !!user?.id,
    staleTime: 60_000,
  });

  const lang: ViewLanguage = normalizeSiteLocale(i18n.language) ?? 'en';
  const { data: orcaSchema, isLoading: orcaSchemaLoading } = useQuery({
    queryKey: ['orca-preset-schema', 'filament'],
    queryFn: loadFilamentPresetSchema,
    staleTime: Infinity,
    enabled: isOpen,
  });
  const bedPlateTable = useMemo(
    () => (orcaSchema ? buildBedPlateTable(orcaSchema, lang) : null),
    [orcaSchema, lang],
  );
  const plateKeys = useMemo(
    () => bedPlateTable?.rows.flatMap((row) => row.cells.map((cell) => cell.key)) ?? [],
    [bedPlateTable],
  );
  const showAtMode = (...keys: string[]) =>
    keys.some((key) => isVisibleAtMode(schemaOptionMode(orcaSchema, key), settingMode));
  // The tabs render only once the schema is loaded, so the fallbacks below are never shown.
  const orcaText = (key: string): SchemaOptionText =>
    orcaSchema ? schemaOptionText(orcaSchema, key, lang) : { label: humanizeOrcaKey(key) };
  const orcaUnit = (key: string, fallback?: string) => orcaText(key).unit ?? fallback;
  const orcaKeyHint = (key: string) => {
    const { tooltip } = orcaText(key);
    return tooltip ? <InfoHint text={tooltip} /> : null;
  };
  const orcaLabel = (key: string) => {
    const { label, tooltip } = orcaText(key);
    return <>{label}{tooltip && <> <InfoHint text={tooltip} /></>}</>;
  };
  const orcaRowText = (key: string) => (orcaSchema ? schemaRowTextForKey(orcaSchema, key, lang) : {});
  const orcaRowLabel = (key: string) => {
    const { label, tooltip } = orcaRowText(key);
    return <>{label}{tooltip && <> <InfoHint text={tooltip} /></>}</>;
  };
  const orcaEnumOptions = (key: string) => (orcaSchema ? schemaEnumOptions(orcaSchema, key, lang) : []);
  const orcaEntryLabel = (key: string) =>
    orcaSchema ? schemaEntryLabel(orcaSchema, key, lang) : humanizeOrcaKey(key);
  const orcaGroup = (page: string, group: string) =>
    (orcaSchema ? schemaGroupTitle(orcaSchema, page, group, lang) : undefined) ?? group;
  const orcaPage = (page: string) =>
    (orcaSchema ? schemaPageTitle(orcaSchema, page, lang) : undefined) ?? page;
  // A setting the filament card also holds shows the card value until the preset sets its own.
  const orcaExtraField = (
    key: string,
    cardValue?: number | string | null,
    placeholder?: number | string | null,
    disabled = false,
  ) => (orcaSchema && showAtMode(key) ? (
    <OrcaSchemaField
      schema={orcaSchema}
      lang={lang}
      key={key}
      fieldKey={key}
      value={(disabled ? '' : orcaExtraFields[key]) || (cardValue == null ? '' : String(cardValue))}
      placeholder={placeholder == null || placeholder === '' ? undefined : String(placeholder)}
      disabled={disabled}
      onChange={(value) => setOrcaExtraFields((prev) => ({ ...prev, [key]: value }))}
    />
  ) : null);

  const refreshAchievements = async () => {
    if (!user?.id) return;
    try {
      const next = await achievementsAPI.evaluateMine();
      queryClient.setQueryData<AchievementOverview>(achievementQueryKey, {
        ...next,
        newly_earned: [],
      });
      const newlyEarned = next.newly_earned.filter(isAchievementCode);
      if (newlyEarned.length > 0) {
        toast.success(
          t('achievement.earned', {
            names: newlyEarned
              .map((code) => t(ACHIEVEMENT_CONFIG[code].labelKey))
              .join(', '),
          }),
          9000,
        );
      }
    } catch {
      // Achievement feedback must never interrupt publication.
      queryClient.invalidateQueries({ queryKey: ['achievement-overview'] });
    }
  };

  const technicalFactsBrandId = brandId ?? selectedBrandId;
  const { data: technicalFactsTerritories } = useQuery({
    queryKey: ['brand-territories', technicalFactsBrandId, user?.active_organization_id],
    queryFn: () => brandsAPI.myTerritories(technicalFactsBrandId!),
    enabled: isOpen && !!technicalFactsBrandId,
  });
  const canManageTechnicalFacts = Boolean(
    user?.role === 'admin' || (technicalFactsTerritories?.territories?.length ?? 0) > 0,
  );

  const shouldLoadFilamentsForSelection = Boolean(
    isOpen && (!preset || isDraft || isRelinkingFilament) && (!filamentId || isRelinkingFilament) && !showFilamentForm
  );

  // Загружаем филамент для редактирования или для предвыбранного filamentId (создание из карточки материала)
  const preselectFilamentId = preset?.filament_id ?? filamentId;
  const { data: editingFilament } = useQuery({
    queryKey: ['filament', preselectFilamentId],
    queryFn: () => filamentsAPI.get(preselectFilamentId!),
    enabled: isOpen && !!preselectFilamentId,
  });
  const { data: draftAnalysis, isLoading: draftAnalysisLoading } = useQuery({
    queryKey: ['preset-draft-analysis', preset?.id],
    queryFn: () => presetsAPI.getDraftAnalysis(preset!.id),
    enabled: isOpen && isDraft && !isCopyDraft && !!preset?.id,
  });
  const { data: relinkColorVariants } = useQuery({
    queryKey: colorVariantsQueryKey(preset?.filament_id),
    queryFn: () => filamentsAPI.colorVariants(preset!.filament_id!),
    enabled: isOpen && isRelinkingFilament && !!preset?.filament_id,
    staleTime: 60_000,
  });
  const relinkPicksColorVariant = isRelinkingFilament
    && !!selectedFilamentId
    && !!relinkColorVariants?.some((variant) => variant.id === selectedFilamentId);
  const trackedReviewOpenRef = useRef(false);
  useEffect(() => {
    if (!isOpen) {
      trackedReviewOpenRef.current = false;
      return;
    }
    if (!isDraft || isCopyDraft || trackedReviewOpenRef.current) return;
    trackedReviewOpenRef.current = true;
    void presetsAPI.recordDraftEvent('review_opened').catch(() => {
      // Product metrics must never interrupt review or publication.
    });
  }, [isDraft, isCopyDraft, isOpen]);
  const officialTargetBrandId = brandId
    ?? selectedFilament?.brand_id
    ?? selectedBrandId
    ?? draftAnalysis?.brand_match?.id
    ?? null;
  const { data: officialTargetBrand } = useQuery({
    queryKey: ['brand', officialTargetBrandId],
    queryFn: () => brandsAPI.get(officialTargetBrandId!),
    enabled: isOpen && officialTargetBrandId != null,
  });
  const canOfferOfficial = officialContext;

  useEffect(() => {
    if (isOfficial && !canOfferOfficial && !preset?.is_official) {
      setIsOfficial(officialContext);
    }
  }, [canOfferOfficial, isOfficial, preset?.is_official]);

  useEffect(() => {
    draftSuggestionsAppliedRef.current = null;
    setDraftHasColorEvidence(false);
  }, [isOpen, preset?.id]);

  // Загружаем материалы для выбора (если не передан filamentId И не создаем новый)
  const { data: filamentsData, error: filamentsError } = useQuery({
    queryKey: ['filaments', 'for-preset', { search: filamentSearch, brandId }],
    queryFn: () => filamentsAPI.list({ 
      active_only: true, 
      page: 1, 
      size: 100, 
      search: filamentSearch || undefined,
      brand_id: brandId || undefined, // Фильтруем по бренду если передан brandId
    }),
    enabled: shouldLoadFilamentsForSelection,
  });

  // Загружаем информацию о бренде если передан brandId
  const { data: currentBrandData } = useQuery({
    queryKey: ['brand', brandId],
    queryFn: () => brandsAPI.get(brandId!),
    enabled: isOpen && !!brandId && showFilamentForm, // Загружаем только если создаем новый материал и передан brandId
  });

  // Загружаем бренды для поиска/выбора (только если НЕ передан brandId)
  const { data: brandsData } = useQuery({
    queryKey: ['brands', { search: brandSearch }],
    queryFn: () => brandsAPI.list({ active_only: true, page: 1, size: 20, search: brandSearch || undefined }),
    enabled: isOpen && showFilamentForm && !brandId, // Загружаем только если создаем новый филамент И НЕ передан brandId
  });

  // Загружаем материалы выбранного бренда для подсказок
  const { data: similarFilamentsData } = useQuery({
    queryKey: ['filaments', 'similar', { brand_id: selectedBrandId, search: filamentName }],
    queryFn: () => filamentsAPI.list({ 
      active_only: true, 
      brand_id: selectedBrandId || undefined,
      search: filamentName || undefined,
      page: 1, 
      size: 10 
    }),
    enabled: isOpen && showFilamentForm && !!selectedBrandId && filamentName.length > 0 && !materialDraft?.requireColor,
  });
  const filamentPriceCurrency = currencySymbol(
    currentBrandData?.currency
    || brandsData?.items.find((brand: Brand) => brand.id === selectedBrandId)?.currency
    || officialTargetBrand?.currency,
  );

  const uniqueSimilarFilaments = useMemo(() => {
    const items = similarFilamentsData?.items ?? [];
    const seen = new Set<string>();
    const uniqueItems: Filament[] = [];

    for (const filament of items) {
      const key = [
        filament.brand_id,
        filament.name.trim().toLowerCase(),
        filament.material_type.trim().toLowerCase(),
        colorIdentityKey(filament.color_name, filament.color_hex),
      ].join('|');

      if (seen.has(key)) {
        continue;
      }

      seen.add(key);
      uniqueItems.push(filament);
    }

    return uniqueItems;
  }, [similarFilamentsData?.items]);

  // Загружаем уникальные типы материалов из БД (для формы создания нового материала)
  const { data: materialTypes = [] } = useQuery({
    queryKey: ['filaments', 'material-types'],
    queryFn: () => filamentsAPI.getMaterialTypes(),
    enabled: isOpen && showFilamentForm, // Загружаем только если создаем новый материал
  });

  // Базовые типы вперёд, подробные варианты — следом (ничего не удаляя)
  const sortedMaterialTypes = useMemo(() => sortMaterialTypes(materialTypes), [materialTypes]);

  // Загружаем принтеры для выбора
  const { data: printersData } = useQuery({
    queryKey: ['printers', 'for-preset', { search: debouncedPrinterSearch }],
    queryFn: () => printersAPI.list({
      active_only: true,
      page: 1,
      size: 20,
      search: debouncedPrinterSearch || undefined,
    }),
    enabled: isOpen,
  });

  useEffect(() => {
    if (printersData?.items) {
      setPrintersCache((prev) => {
        const next = { ...prev };
        printersData.items.forEach((printer) => {
          next[printer.id] = printer;
        });
        return next;
      });
    }
  }, [printersData]);

  // Закрываем выпадающий список при клике вне его
  // Универсальные хуки для закрытия выпадающих списков при клике вне
  useClickOutside({
    ref: filamentDropdownRef,
    isOpen: showFilamentDropdown,
    onClose: () => setShowFilamentDropdown(false),
  });
  useClickOutside({
    ref: brandDropdownRef,
    isOpen: showBrandDropdown,
    onClose: () => setShowBrandDropdown(false),
  });

  // Инициализация формы при редактировании
  useEffect(() => {
    if (!isOpen) return; // Не выполняем инициализацию если модалка закрыта

    const resetCatalogForm = () => {
      setIsRelinkingFilament(false);
      setCorrectionRequestOpen(false);
      setSelectedFilamentId(null);
      setSelectedFilament(null);
      setShowFilamentForm(materialOnly);
      setFilamentSearch('');
      setShowFilamentDropdown(false);
      setMaterialType('');
      setBrandSearch('');
      setSelectedBrandId(brandId || null);
      setFilamentName('');
      setFilamentColorName('');
      setFilamentColorHex(materialOnly ? '' : '#FF0000');
      setDraftHasColorEvidence(false);
      setFilamentRalCode('');
      setFilamentVisualColorType('single');
      setFilamentVisualColors(materialOnly ? [] : ['#FF0000']);
      setFilamentVisualFinish('matte');
      setFilamentVisualEffects([]);
      setFilamentAdditives([]);
      setFilamentPropertyClaims([]);
      setFilamentVisualTransparency(false);
      setFilamentThermochromicTemp(null);
      setShowFilamentAdvancedVisual(false);
      setOpenColorPickers([]);
      setFilamentDiameter('1.75');
      setFilamentDensity('');
      setFilamentHandling({
        dryingRequired: false,
        dryingTemperatureC: '',
        dryingDurationHours: '',
        enclosureRequirement: 'none',
        chamberTemperatureC: '',
        bedAdhesivesText: '',
        chemicals: [],
      });
      setFilamentPricePerKg('');
      setFilamentSpoolWeight('');
      setFilamentPriceUnit('per_kg');
      setFilamentRecTemps(EMPTY_RECOMMENDED_TEMPS);
      setFilamentNozzleHrc(null);
      setFilamentDescription('');
      setShowBrandDropdown(false);
      setShowBrandForm(false);
      setNewBrandName('');
      setNewBrandWebsite('');
    };

    resetCatalogForm();
    if (materialOnly && materialDraft) {
      // The person still checks and completes the card; this only saves retyping.
      if (materialDraft.brandName) setBrandSearch(materialDraft.brandName);
      if (materialDraft.materialType) setMaterialType(materialDraft.materialType);
      if (materialDraft.name) setFilamentName(materialDraft.name);
      if (materialDraft.diameter && Number.isFinite(materialDraft.diameter)) {
        setFilamentDiameter(String(materialDraft.diameter));
      }
      if (materialDraft.colorHex) {
        setFilamentColorHex(materialDraft.colorHex);
        setFilamentVisualColors([materialDraft.colorHex]);
        setDraftHasColorEvidence(true);
      }
    }
    setPlateTemps({});
    setBedTempInitialDefault('');
    setBedTempEdited(false);
    setOrcaExtraFields({});
    setManualDensity(false);
    
    if (preset) {
      setName(preset.name);
      setDescription(preset.description || '');
      // Imported drafts are reviewed as a user contribution first. Brand access
      // only makes the explicit "official" option available; it must not select it.
      setIsOfficial(officialContext || (!isDraft && preset.is_official));
      setExtruderTemp(preset.extruder_temp);
      setBedTemp(preset.bed_temp);
      setFlowRate(preset.flow_rate ?? '');
      setFanSpeed(preset.fan_speed ?? '');
      setRetractionLength(preset.retraction_length ?? '');
      setRetractionSpeed(preset.retraction_speed ?? '');
      
      // Загружаем расширенные параметры из JSON
      if (preset.orcaslicer_settings) {
        const rawSettings = preset.orcaslicer_settings;
        const settings = normalizeOrcaSettingsForUi(rawSettings);
        const numericSetting = (key: string): number | '' => readOrcaNumber(rawSettings, key) ?? '';
        const textSetting = (key: string): string => readOrcaText(rawSettings, key);
        const percentSetting = (key: string): string => textSetting(key).replace('%', '');
        const booleanSetting = (key: string, fallback = false): boolean => {
          const rawValue = firstOrcaSetting(rawSettings, key);
          if (rawValue === undefined || rawValue === null || String(rawValue).trim().toLowerCase() === 'nil') {
            return fallback;
          }
          return ['1', 'true', 'yes'].includes(String(rawValue).trim().toLowerCase());
        };
        setTempRangeLow(numericSetting('nozzle_temperature_range_low'));
        setTempRangeHigh(numericSetting('nozzle_temperature_range_high'));
        setVolumetricSpeed(numericSetting('filament_max_volumetric_speed'));
        setFanMinSpeed(numericSetting('fan_min_speed'));
        const rawFanMaxSpeed = readOrcaNumber(rawSettings, 'fan_max_speed');
        setFanMaxSpeed(
          rawFanMaxSpeed != null && rawFanMaxSpeed <= 100 ? rawFanMaxSpeed : '',
        );
        if (preset.flow_rate == null) {
          const rawFlowRatio = readOrcaNumber(rawSettings, 'filament_flow_ratio');
          if (rawFlowRatio != null) {
            setFlowRate(rawFlowRatio <= 2 ? rawFlowRatio * 100 : rawFlowRatio);
          }
        }
        if (preset.fan_speed == null) {
          const rawFanSpeed = readOrcaNumber(rawSettings, 'fan_min_speed');
          if (rawFanSpeed != null) setFanSpeed(rawFanSpeed);
        }
        if (preset.retraction_length == null) {
          const rawRetractionLength = readOrcaNumber(rawSettings, 'filament_retraction_length');
          if (rawRetractionLength != null) setRetractionLength(rawRetractionLength);
        }
        if (preset.retraction_speed == null) {
          const rawRetractionSpeed = readOrcaNumber(rawSettings, 'filament_retraction_speed');
          if (rawRetractionSpeed != null) setRetractionSpeed(rawRetractionSpeed);
        }
        setReduceFanStopStartFreq(settings.reduce_fan_stop_start_freq?.[0] === '1' || settings.reduce_fan_stop_start_freq?.[0] === 1);
        setPressureAdvance(numericSetting('pressure_advance'));
        setEnablePressureAdvance(settings.enable_pressure_advance?.[0] === '1' || settings.enable_pressure_advance?.[0] === 1);
        setIdleTemperature(numericSetting('idle_temperature'));
        setSofteningTemperature(numericSetting('temperature_vitrification'));
        setChamberTemp(numericSetting('chamber_temperature'));
        setChamberMinimalTemp(numericSetting('chamber_minimal_temperature'));
        setEnableChamberControl(settings.activate_chamber_temp_control?.[0] === '1' || settings.activate_chamber_temp_control?.[0] === 1);
        
        // G-code
        if (settings.filament_start_gcode && Array.isArray(settings.filament_start_gcode)) {
          setFilamentStartGcode(settings.filament_start_gcode.join('\n'));
        } else if (settings.start_filament_gcode && Array.isArray(settings.start_filament_gcode)) {
          // Поддержка старого названия для обратной совместимости
          setFilamentStartGcode(settings.start_filament_gcode.join('\n'));
        } else {
          setFilamentStartGcode('');
        }
        const roleChangeGcode = rawSettings.filament_change_extrusion_role_gcode;
        setFilamentChangeExtrusionRoleGcode(
          Array.isArray(roleChangeGcode)
            ? roleChangeGcode.map((line) => String(line)).join('\n')
            : textSetting('filament_change_extrusion_role_gcode'),
        );
        if (settings.filament_end_gcode && Array.isArray(settings.filament_end_gcode)) {
          setFilamentEndGcode(settings.filament_end_gcode.join('\n'));
        } else if (settings.end_filament_gcode && Array.isArray(settings.end_filament_gcode)) {
          // Поддержка старого названия для обратной совместимости
          setFilamentEndGcode(settings.end_filament_gcode.join('\n'));
        } else {
          setFilamentEndGcode('');
        }
        
        // Заметки
        if (settings.filament_notes) {
          // filament_notes может быть строкой или массивом строк
          if (Array.isArray(settings.filament_notes)) {
            setFilamentNotes(settings.filament_notes.join('\n'));
          } else if (typeof settings.filament_notes === 'string') {
            setFilamentNotes(settings.filament_notes);
          } else {
            setFilamentNotes('');
          }
        } else {
          setFilamentNotes('');
        }
        
        // === ВКЛАДКА "ПРОФИЛЬ ПРУТКА" - дополнительные параметры ===
        const parseNumericSetting = (raw: unknown): number | '' => {
          if (raw === undefined || raw === null) {
            return '';
          }
          const rawStr = String(raw).trim();
          if (rawStr === '' || rawStr.toLowerCase() === 'nil') {
            return '';
          }
          const parsed = Number(rawStr);
          return Number.isNaN(parsed) ? '' : parsed;
        };
        setNozzleTempInitialLayer(parseNumericSetting(settings.nozzle_temperature_initial_layer?.[0]));
        setPlateTemps(readOrcaPlateTemperatures(rawSettings));
        setOrcaExtraFields(readOrcaExtraFields(rawSettings));
        setManualDensity(readManualOverrides(rawSettings).includes('filament_density'));
        setAdaptiveVolumetricSpeed(settings.filament_adaptive_volumetric_speed?.[0] === '1' || settings.filament_adaptive_volumetric_speed?.[0] === 1);
        setAdaptivePressureAdvanceModel(readOrcaSerializedText(rawSettings, 'adaptive_pressure_advance_model'));
        // Процентные значения (убираем % при загрузке)
        setFilamentShrink(percentSetting('filament_shrink'));
        setFilamentShrinkageCompensationZ(percentSetting('filament_shrinkage_compensation_z'));
        setDefaultFilamentColour(textSetting('default_filament_colour'));
        setFilamentAdhesivenessCategory(numericSetting('filament_adhesiveness_category'));
        setFilamentIsSupport(settings.filament_is_support?.[0] === '1' || settings.filament_is_support?.[0] === 1);
        setFilamentSoluble(settings.filament_soluble?.[0] === '1' || settings.filament_soluble?.[0] === 1);
        setFilamentPrintable(numericSetting('filament_printable'));
        
        // Ретракт (дополнительные параметры)
        setDeretractionSpeed(numericSetting('filament_deretraction_speed'));
        setRetractionMinimumTravel(numericSetting('filament_retraction_minimum_travel'));
        setRetractBeforeWipe(percentSetting('filament_retract_before_wipe'));
        setRetractAfterWipe(percentSetting('filament_retract_after_wipe'));
        setRetractWhenChangingLayer(settings.filament_retract_when_changing_layer?.[0] === '1' || settings.filament_retract_when_changing_layer?.[0] === 1);
        setRetractRestartExtra(numericSetting('filament_retract_restart_extra'));
        setRetractLengthToolchange(numericSetting('filament_retract_length_toolchange'));
        setRetractRestartExtraToolchange(numericSetting('filament_retract_restart_extra_toolchange'));
        
        // Lift (подъем Z)
        setFilamentZHop(numericSetting('filament_z_hop'));
        setFilamentZHopTypes(textSetting('filament_z_hop_types'));
        setRetractLiftAbove(numericSetting('filament_retract_lift_above'));
        setRetractLiftBelow(numericSetting('filament_retract_lift_below'));
        setRetractLiftEnforce(textSetting('filament_retract_lift_enforce'));
        
        // Wipe
        setFilamentWipe(settings.filament_wipe?.[0] === '1' || settings.filament_wipe?.[0] === 1);
        setFilamentWipeDistance(numericSetting('filament_wipe_distance'));
        setFilamentFlushTemp(numericSetting('filament_flush_temp'));
        setFilamentFlushVolumetricSpeed(numericSetting('filament_flush_volumetric_speed'));
        
        // Pressure Advance (дополнительные параметры)
        setAdaptivePressureAdvance(settings.adaptive_pressure_advance?.[0] === '1' || settings.adaptive_pressure_advance?.[0] === 1);
        setAdaptivePABridges(numericSetting('adaptive_pressure_advance_bridges'));
        setAdaptivePAOverhangs(settings.adaptive_pressure_advance_overhangs?.[0] === '1' || settings.adaptive_pressure_advance_overhangs?.[0] === 1);
        
        // === ВКЛАДКА "ОХЛАЖДЕНИЕ" - дополнительные параметры ===
        setFanCoolingLayerTime(numericSetting('fan_cooling_layer_time'));
        setFanMaxSpeedLayerTime(numericSetting('slow_down_layer_time')); // slow_down_layer_time используется для fanMaxSpeedLayerTime
        setFullFanSpeedLayer(numericSetting('full_fan_speed_layer'));
        setCloseFanFirstXLayers(numericSetting('close_fan_the_first_x_layers'));
        setInitialLayerFanSpeed(numericSetting('initial_layer_fan_speed'));
        setSlowDownForLayerCooling(settings.slow_down_for_layer_cooling?.[0] === '1' || settings.slow_down_for_layer_cooling?.[0] === 1);
        setEnableOverhangBridgeFan(settings.enable_overhang_bridge_fan?.[0] === '1' || settings.enable_overhang_bridge_fan?.[0] === 1);
        setOverhangFanSpeed(numericSetting('overhang_fan_speed'));
        setOverhangFanThreshold(percentSetting('overhang_fan_threshold'));
        setInternalBridgeFanSpeed(numericSetting('internal_bridge_fan_speed'));
        setIroningFanSpeed(numericSetting('ironing_fan_speed'));
        setSupportMaterialInterfaceFanSpeed(numericSetting('support_material_interface_fan_speed'));
        setAdditionalCoolingFanSpeed(numericSetting('additional_cooling_fan_speed'));
        setEnableExhaustFan(
          booleanSetting('activate_air_filtration')
          || !!settings.during_print_exhaust_fan_speed
          || !!settings.complete_print_exhaust_fan_speed,
        );
        setDuringPrintExhaustFanSpeed(numericSetting('during_print_exhaust_fan_speed'));
        setCompletePrintExhaustFanSpeed(numericSetting('complete_print_exhaust_fan_speed'));
        setActivateAirFiltrationDuringPrint(booleanSetting('activate_air_filtration_during_print', true));
        setActivateAirFiltrationOnCompletion(booleanSetting('activate_air_filtration_on_completion', true));
        
        // === ВКЛАДКА "ПЕРЕОПРЕДЕЛЕНИЕ ПАРАМЕТРОВ" ===
        setSlowDownMinSpeed(numericSetting('slow_down_min_speed'));
        setDontSlowDownOuterWall(settings.dont_slow_down_outer_wall?.[0] === '1' || settings.dont_slow_down_outer_wall?.[0] === 1);
        setRetractionDistancesWhenCut(textSetting('filament_retraction_distances_when_cut'));
        setLongRetractionsWhenCut(textSetting('filament_long_retractions_when_cut'));
        setLongRetractionsWhenEC(settings.long_retractions_when_ec?.[0] === '1' || settings.long_retractions_when_ec?.[0] === 1);
        setRetractionDistancesWhenEC(numericSetting('retraction_distances_when_ec'));
        
        // === ВКЛАДКА "ДОПОЛНИТЕЛЬНО" - дополнительные параметры ===
        setFilamentMultitoolRamming(settings.filament_multitool_ramming?.[0] === '1' || settings.filament_multitool_ramming?.[0] === 1);
        setFilamentMultitoolRammingFlow(numericSetting('filament_multitool_ramming_flow'));
        setFilamentMultitoolRammingVolume(numericSetting('filament_multitool_ramming_volume'));
        setFilamentToolchangeDelay(numericSetting('filament_toolchange_delay'));
        setFilamentLoadingSpeed(numericSetting('filament_loading_speed'));
        setFilamentLoadingSpeedStart(numericSetting('filament_loading_speed_start'));
        setFilamentUnloadingSpeed(numericSetting('filament_unloading_speed'));
        setFilamentUnloadingSpeedStart(numericSetting('filament_unloading_speed_start'));
        setFilamentChangeLength(numericSetting('filament_change_length'));
        setFilamentCoolingInitialSpeed(numericSetting('filament_cooling_initial_speed'));
        setFilamentCoolingFinalSpeed(numericSetting('filament_cooling_final_speed'));
        setFilamentCoolingMoves(numericSetting('filament_cooling_moves'));
        setFilamentStampingDistance(numericSetting('filament_stamping_distance'));
        setFilamentStampingLoadingSpeed(numericSetting('filament_stamping_loading_speed'));
        setFilamentMinimalPurgeOnWipeTower(numericSetting('filament_minimal_purge_on_wipe_tower'));
        setPelletFlowCoefficient(numericSetting('pellet_flow_coefficient'));
        
        // === ВКЛАДКА "ЭКСТРУДЕР ММ" ===
        setFilamentExtruderVariant(textSetting('filament_extruder_variant'));
        
        // === ВКЛАДКА "ЗАВИСИМОСТИ" ===
        if (settings.compatible_prints && Array.isArray(settings.compatible_prints)) {
          setCompatiblePrints(settings.compatible_prints.join(', '));
        } else {
          setCompatiblePrints('');
        }
        setCompatiblePrintsCondition(textSetting('compatible_prints_condition'));

        if (isDraft && !preset.filament_id) {
          // A personal recipe is not vendor packaging evidence. Keep its
          // temperatures in the preset, but do not publish them as catalogue
          // "recommended by vendor" facts.
          setFilamentRecTemps(EMPTY_RECOMMENDED_TEMPS);
        }
        
        // showAdvancedSettings - устаревшая переменная, больше не используется (используем вкладки)
      } else {
        // Если нет orcaslicer_settings, сбрасываем все расширенные параметры
        setFilamentNotes('');
        setNozzleTempInitialLayer('');
        setAdaptiveVolumetricSpeed(false);
        setAdaptivePressureAdvanceModel('');
        setFilamentShrink('');
        setFilamentShrinkageCompensationZ('');
        setDefaultFilamentColour('');
        setFilamentAdhesivenessCategory('');
        setFilamentIsSupport(false);
        setFilamentSoluble(false);
        setFilamentPrintable('');
        setDeretractionSpeed('');
        setRetractionMinimumTravel('');
        setRetractBeforeWipe('');
        setRetractAfterWipe('');
        setRetractWhenChangingLayer(false);
        setRetractRestartExtra('');
        setRetractLengthToolchange('');
        setRetractRestartExtraToolchange('');
        setFilamentZHop('');
        setFilamentZHopTypes('');
        setRetractLiftAbove('');
        setRetractLiftBelow('');
        setRetractLiftEnforce('');
        setFilamentWipe(false);
        setFilamentWipeDistance('');
        setFilamentFlushTemp('');
        setFilamentFlushVolumetricSpeed('');
        setAdaptivePressureAdvance(false);
        setAdaptivePABridges('');
        setAdaptivePAOverhangs(false);
        setChamberMinimalTemp('');
        setFanCoolingLayerTime('');
        setFanMaxSpeedLayerTime('');
        setFullFanSpeedLayer('');
        setCloseFanFirstXLayers('');
        setInitialLayerFanSpeed('');
        setSlowDownForLayerCooling(false);
        setEnableOverhangBridgeFan(false);
        setOverhangFanSpeed('');
        setOverhangFanThreshold('');
        setInternalBridgeFanSpeed('');
        setIroningFanSpeed('');
        setSupportMaterialInterfaceFanSpeed('');
        setAdditionalCoolingFanSpeed('');
        setEnableExhaustFan(false);
        setDuringPrintExhaustFanSpeed('');
        setCompletePrintExhaustFanSpeed('');
        setActivateAirFiltrationDuringPrint(true);
        setActivateAirFiltrationOnCompletion(true);
        setSlowDownMinSpeed('');
        setDontSlowDownOuterWall(false);
        setRetractionDistancesWhenCut('');
        setLongRetractionsWhenCut('');
        setLongRetractionsWhenEC(false);
        setRetractionDistancesWhenEC('');
        setFilamentChangeExtrusionRoleGcode('');
        setFilamentMultitoolRamming(false);
        setFilamentMultitoolRammingFlow('');
        setFilamentMultitoolRammingVolume('');
        setFilamentToolchangeDelay('');
        setFilamentLoadingSpeed('');
        setFilamentLoadingSpeedStart('');
        setFilamentUnloadingSpeed('');
        setFilamentUnloadingSpeedStart('');
        setFilamentChangeLength('');
        setFilamentCoolingInitialSpeed('');
        setFilamentCoolingFinalSpeed('');
        setFilamentCoolingMoves('');
        setFilamentStampingDistance('');
        setFilamentStampingLoadingSpeed('');
        setFilamentMinimalPurgeOnWipeTower('');
        setPelletFlowCoefficient('');
        setFilamentExtruderVariant('');
        setCompatiblePrints('');
        setCompatiblePrintsCondition('');
      }
      setSelectedFilamentId(preset.filament_id);
      setIsRelinkingFilament(false);
      // Инициализируем выбранные принтеры
      const presetPrinters = preset.printers?.map(p => p.id) || [];
      setSelectedPrinterIds(presetPrinters);
      if (preset.printers && preset.printers.length > 0) {
        setPrintersCache((prev) => {
          const next = { ...prev };
          preset.printers?.forEach((printer) => {
            next[printer.id] = printer;
          });
          return next;
        });
      }
      setPrinterSearch('');
      // При редактировании отключаем форму создания нового материала
      setShowFilamentForm(false);
    } else {
      // Сброс формы при создании нового
      setName('');
      setDescription('');
      setIsOfficial(officialContext);
      setExtruderTemp(200);
      setBedTemp(60);
      setFlowRate('');
      setFanSpeed('');
      setRetractionLength('');
      setRetractionSpeed('');
      
      // Сброс расширенных параметров (все вкладки)
      setTempRangeLow('');
      setTempRangeHigh('');
      setNozzleTempInitialLayer('');
      setIdleTemperature('');
      setSofteningTemperature('');
      setVolumetricSpeed('');
      setAdaptiveVolumetricSpeed(false);
      setAdaptivePressureAdvanceModel('');
      setFilamentShrink('');
      setFilamentShrinkageCompensationZ('');
      setDefaultFilamentColour('');
      setFilamentAdhesivenessCategory('');
      setFilamentIsSupport(false);
      setFilamentSoluble(false);
      setFilamentPrintable('');
      setDeretractionSpeed('');
      setRetractionMinimumTravel('');
      setRetractBeforeWipe('');
      setRetractAfterWipe('');
      setRetractWhenChangingLayer(false);
      setRetractRestartExtra('');
      setRetractLengthToolchange('');
      setRetractRestartExtraToolchange('');
      setFilamentZHop('');
      setFilamentZHopTypes('');
      setRetractLiftAbove('');
      setRetractLiftBelow('');
      setRetractLiftEnforce('');
      setFilamentWipe(false);
      setFilamentWipeDistance('');
      setFilamentFlushTemp('');
      setFilamentFlushVolumetricSpeed('');
      setPressureAdvance('');
      setEnablePressureAdvance(false);
      setAdaptivePressureAdvance(false);
      setAdaptivePABridges('');
      setAdaptivePAOverhangs(false);
      setChamberTemp('');
      setChamberMinimalTemp('');
      setEnableChamberControl(false);
      setFanMinSpeed('');
      setFanMaxSpeed('');
      setFanCoolingLayerTime('');
      setFanMaxSpeedLayerTime('');
      setFullFanSpeedLayer('');
      setCloseFanFirstXLayers('');
      setInitialLayerFanSpeed('');
      setReduceFanStopStartFreq(false);
      setSlowDownForLayerCooling(false);
      setEnableOverhangBridgeFan(false);
      setOverhangFanSpeed('');
      setOverhangFanThreshold('');
      setInternalBridgeFanSpeed('');
      setIroningFanSpeed('');
      setSupportMaterialInterfaceFanSpeed('');
      setAdditionalCoolingFanSpeed('');
      setEnableExhaustFan(false);
      setDuringPrintExhaustFanSpeed('');
      setCompletePrintExhaustFanSpeed('');
      setActivateAirFiltrationDuringPrint(true);
      setActivateAirFiltrationOnCompletion(true);
      setSlowDownMinSpeed('');
      setDontSlowDownOuterWall(false);
      setRetractionDistancesWhenCut('');
      setLongRetractionsWhenCut('');
      setLongRetractionsWhenEC(false);
      setRetractionDistancesWhenEC('');
      setFilamentStartGcode('');
      setFilamentChangeExtrusionRoleGcode('');
      setFilamentEndGcode('');
      setFilamentMultitoolRamming(false);
      setFilamentMultitoolRammingFlow('');
      setFilamentMultitoolRammingVolume('');
      setFilamentToolchangeDelay('');
      setFilamentLoadingSpeed('');
      setFilamentLoadingSpeedStart('');
      setFilamentUnloadingSpeed('');
      setFilamentUnloadingSpeedStart('');
      setFilamentChangeLength('');
      setFilamentCoolingInitialSpeed('');
      setFilamentCoolingFinalSpeed('');
      setFilamentCoolingMoves('');
      setFilamentStampingDistance('');
      setFilamentStampingLoadingSpeed('');
      setFilamentMinimalPurgeOnWipeTower('');
      setPelletFlowCoefficient('');
      setFilamentExtruderVariant('');
      setCompatiblePrints('');
      setCompatiblePrintsCondition('');
      setPrintersCache({});
      setPrinterSearch('');
      setFilamentNotes(''); // Сброс заметок при создании нового пресета
      // showAdvancedSettings - устаревшая переменная, больше не используется (используем вкладки)
      
      setSelectedFilamentId(filamentId || null);
      setIsRelinkingFilament(false);
      // Сброс выбранных принтеров
      setSelectedPrinterIds([]);
    }
    setError(null);
    setDuplicateFilamentSuggestion(null);
    setFormDirty(false);
  }, [preset, filamentId, brandId, isDraft, isOpen, officialContext, materialOnly, materialDraft]);

  // Когда загрузился филамент (редактирование или предвыбор filamentId) — показываем его имя
  useEffect(() => {
    if (editingFilament && (preset || filamentId)) {
      setFilamentSearch(editingFilament.color_name ? `${editingFilament.name} (${editingFilament.color_name})` : editingFilament.name);
      setSelectedFilament(editingFilament);
      // Ф6: при создании пресета из карточки материала подтягиваем вендорский диапазон как дефолт
      if (!preset && filamentId) {
        applyRecommendedTempsFromFilament(editingFilament);
      }
    }
  }, [editingFilament, preset, filamentId]);

  // Флаг для отслеживания изменений из расширенных настроек (чтобы избежать циклов)
  const isInternalColorChangeRef = useRef(false);

  // Закрываем все цветовые пикеры при клике вне их области
  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      // Проверяем, есть ли открытые пикеры
      const hasOpenPickers = openColorPickers.some(isOpen => isOpen);
      if (hasOpenPickers) {
        const target = event.target as HTMLElement;
        
        // Проверяем, что клик был не на пикер или его элементы (overlay закрывает сам)
        const isClickOnPickerFlyout = target.closest('.hsl-color-picker-flyout');
        const isClickOnOverlay = target.closest('.fixed.inset-0.z-40.bg-black\\/50');
        const isClickOnColorButton = target.closest('button[style*="backgroundColor"]') || 
                                      target.closest('.flex.flex-col.gap-2')?.querySelector('button[style*="backgroundColor"]');
        
        // Если клик на overlay - он сам закроет пикер
        if (isClickOnOverlay) {
          return;
        }
        
        // Если клик не на flyout пикера и не на кнопку цвета - закрываем все пикеры
        if (!isClickOnPickerFlyout && !isClickOnColorButton) {
          setOpenColorPickers([]);
        }
      }
    };

    document.addEventListener('mousedown', handleClickOutside, true);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside, true);
    };
  }, [openColorPickers]);

  // Синхронизация filamentColorHex с filamentVisualColors[0] при изменении цвета через пикер/HEX инпут
  // Обновляем первый цвет в массиве, чтобы превью филамента отображало актуальный цвет
  useEffect(() => {
    // Пропускаем синхронизацию, если изменение было из расширенных настроек
    if (isInternalColorChangeRef.current) {
      isInternalColorChangeRef.current = false;
      return;
    }

    // Только если цвет изменился и это не пустая строка, и первый цвет в массиве отличается
    if (filamentColorHex && filamentColorHex !== '' && filamentVisualColors.length > 0) {
      // Синхронизируем только если первый цвет отличается (чтобы избежать бесконечных обновлений)
      if (filamentVisualColors[0] !== filamentColorHex) {
        // Для single color type - обновляем первый цвет
        // Для других типов - тоже обновляем первый, чтобы основной цвет соответствовал
        setFilamentVisualColors(prev => {
          const newColors = [...prev];
          newColors[0] = filamentColorHex;
          return newColors;
        });
      }
    }
  }, [filamentColorHex, filamentVisualColors]); // Добавили filamentVisualColors для отслеживания изменений

  // A cell shows its own value; an untouched PEI cell follows the «Bed» field and
  // any other untouched plate stays empty, inherited from the parent profile.
  const effectivePlateTemp = (key: string, isInitialLayer: boolean): number | '' => {
    const own = plateTemps[key];
    if (own !== undefined) return own;
    if (!BED_TEMP_PLATE_KEYS.has(key)) return '';
    return isInitialLayer && bedTempInitialDefault !== '' ? bedTempInitialDefault : bedTemp;
  };

  // A new preset starts from the material type's typical temperatures (site
  // reference and catalog). `then` runs once they are in, so a filament's own
  // recommended range still wins; a later choice of type supersedes this one.
  const typicalTempsRequestRef = useRef(0);
  const applyDefaultsByMaterialType = async (
    materialTypeValue?: string | null,
    then?: () => void,
  ) => {
    const request = ++typicalTempsRequestRef.current;
    const typical = materialTypeValue
      ? await fetchTypicalMaterialValues(queryClient, materialTypeValue)
      : null;
    if (request !== typicalTempsRequestRef.current) return;
    if (typical?.nozzle_temp != null) setExtruderTemp(Math.round(typical.nozzle_temp));
    if (typical?.bed_temp != null) setBedTemp(Math.round(typical.bed_temp));
    then?.();
  };

  // Диапазон «min–max» для подсказки (одна из границ может отсутствовать).
  const formatTempRange = (min: number | null, max: number | null): string => {
    if (min != null && max != null) return `${min}–${max}`;
    if (min != null) return `≥${min}`;
    if (max != null) return `≤${max}`;
    return '';
  };

  // Ф6: вендор задаёт рекомендованный диапазон температур на материале — пресет подтягивает
  // его как дефолт (середина диапазона), а границы сопла — в nozzle_temperature_range.
  // Вызывается после applyDefaultsByMaterialType (диапазон вендора конкретнее типовых значений)
  // и только при создании нового пресета — у существующего свои сохранённые значения.
  const applyRecommendedTempsFromFilament = (filament: Filament | null) => {
    if (!filament) return;
    const nMin = filament.recommended_nozzle_temp_min;
    const nMax = filament.recommended_nozzle_temp_max;
    const bMin = filament.recommended_bed_temp_min;
    const bMax = filament.recommended_bed_temp_max;

    if (nMin != null && nMax != null) {
      setExtruderTemp(Math.round((nMin + nMax) / 2));
      setTempRangeLow(nMin);
      setTempRangeHigh(nMax);
    } else if (nMin != null) {
      setExtruderTemp(nMin);
      setTempRangeLow(nMin);
    } else if (nMax != null) {
      setExtruderTemp(nMax);
      setTempRangeHigh(nMax);
    }

    if (bMin != null && bMax != null) {
      setBedTemp(Math.round((bMin + bMax) / 2));
    } else if (bMin != null) {
      setBedTemp(bMin);
    } else if (bMax != null) {
      setBedTemp(bMax);
    }
  };

  const selectExistingFilament = (filament: {
    id: number;
    name: string;
    color_name?: string | null;
    color_hex?: string | null;
    material_type?: string | null;
    brand_name?: string | null;
  }) => {
    const matchedFromDropdown = filamentsData?.items?.find((item) => item.id === filament.id);
    const matchedFromSimilar = uniqueSimilarFilaments.find((item) => item.id === filament.id);
    const fullFilament = matchedFromDropdown || matchedFromSimilar || null;

    if (materialOnly) {
      void (async () => {
        try {
          const selectedFilament = fullFilament || await filamentsAPI.get(filament.id);
          onMaterialCreated?.(selectedFilament);
        } catch (err) {
          setError(translateApiError(t, apiErrorDetail(err), t('presetModal.filamentsLoadError')));
        }
      })();
      return;
    }

    // A draft that moves to another colour takes the colour into its name,
    // the way a copy is named when it is made.
    const previousFilament = selectedFilament ?? editingFilament ?? null;
    if (isDraft && previousFilament && previousFilament.id !== filament.id) {
      setName((current) => nameForColor(current, previousFilament, filament));
    }
    setSelectedFilamentId(filament.id);
    setSelectedFilament(fullFilament);
    setDuplicateFilamentSuggestion(null);
    setFilamentSearch(filament.color_name ? `${filament.name} (${filament.color_name})` : filament.name);
    setShowFilamentDropdown(false);
    setShowFilamentForm(false);
    setError(null);
    // Material defaults start a new preset. An existing one keeps its print
    // settings when it moves to another material.
    if (!preset) {
      void applyDefaultsByMaterialType(
        filament.material_type,
        () => applyRecommendedTempsFromFilament(fullFilament),
      );
    }
  };

  useEffect(() => {
    if (
      !isOpen
      || !isDraft
      || !preset
      || !draftAnalysis
      || draftSuggestionsAppliedRef.current === preset.id
    ) {
      return;
    }
    draftSuggestionsAppliedRef.current = preset.id;

    const suggestion = (field: string) => draftAnalysis.suggestions[field]?.value;
    const canTrustCatalogIdentity = draftAnalysis.evidence_kind === 'orca_capture';
    const suggestedExtruder = suggestion('extruder_temp');
    const suggestedBed = suggestion('bed_temp');
    if (typeof suggestedExtruder === 'number') setExtruderTemp(suggestedExtruder);
    if (typeof suggestedBed === 'number') setBedTemp(suggestedBed);

    const applyNewFilamentSuggestions = () => {
      setShowFilamentForm(true);
      if (draftAnalysis.brand_match) {
        setSelectedBrandId(draftAnalysis.brand_match.id);
        setBrandSearch(draftAnalysis.brand_match.name);
        setShowBrandForm(false);
      } else if (typeof suggestion('brand_name') === 'string') {
        const suggestedBrandName = String(suggestion('brand_name'));
        setSelectedBrandId(null);
        setBrandSearch(suggestedBrandName);
        setNewBrandName(suggestedBrandName);
        // Keep the searchable field visible so the user can confirm an existing
        // brand before deciding to create a new one.
        setShowBrandForm(false);
      }
      if (typeof suggestion('filament_name') === 'string') {
        setFilamentName(String(suggestion('filament_name')));
      }
      if (typeof suggestion('material_type') === 'string') {
        setMaterialType(String(suggestion('material_type')));
      }
      if (typeof suggestion('color_hex') === 'string') {
        const color = normalizeFilamentColor(String(suggestion('color_hex')));
        if (color) {
          setFilamentColorHex(color);
          setFilamentVisualColors([color]);
          setDraftHasColorEvidence(true);
        }
      }
      if (typeof suggestion('diameter') === 'number') {
        setFilamentDiameter(String(suggestion('diameter')));
      }
      if (typeof suggestion('density') === 'number') {
        setFilamentDensity(Number(suggestion('density')));
      }
    };

    const strongMatches = draftAnalysis.filament_matches.filter(
      (match) => match.confidence === 'exact' || match.confidence === 'strong',
    );
    if (canTrustCatalogIdentity && strongMatches.length === 1) {
      const match = strongMatches[0];
      void filamentsAPI.get(match.id).then((filament) => {
        if (draftSuggestionsAppliedRef.current === preset.id) {
          selectExistingFilament(filament);
        }
      }).catch(() => {
        if (draftSuggestionsAppliedRef.current === preset.id) {
          applyNewFilamentSuggestions();
        }
      });
      return;
    }

    applyNewFilamentSuggestions();
  }, [draftAnalysis, isDraft, isOpen, preset]);

  // Мутация для создания бренда
  const createBrandMutation = useMutation({
    // After the author has seen the similar brands, the next attempt is an
    // explicit "this is a different manufacturer".
    mutationFn: (data: { name: string; website?: string }) => brandsAPI.create(data, similarBrands !== null && !similarBrands.exact),
    onError: (err: AxiosError<{ detail: unknown }>) => {
      const similar = readSimilarBrands(err?.response?.data?.detail);
      if (similar) {
        setSimilarBrands(similar);
        return;
      }
      setError(translateApiError(t, err?.response?.data?.detail, t('presetModal.errors.createBrand')));
      console.error('Failed to create brand:', err);
    },
  });
  
  // Мутация для создания филамента
  const createFilamentMutation = useMutation({
    mutationFn: (data: {
      brand_id: number;
      name: string;
      material_type: string;
      color_name?: string;
      color_hex?: string;
      ral_code?: string | null;
      visual_settings?: FilamentVisualSettings | null;
      additives?: FilamentAdditive[];
      property_claims?: FilamentPropertyClaim[];
      diameter?: number;
      density?: number;
      drying_required?: boolean | null;
      drying_temperature_c?: number | null;
      drying_duration_hours?: number | null;
      enclosure_requirement?: import('../types/api').FilamentEnclosureRequirement | null;
      chamber_temperature_c?: number | null;
      bed_adhesives?: string[];
      post_processing_chemicals?: import('../types/api').FilamentChemicalGuidance[];
      price_per_kg?: number;
      spool_weight?: number;
      recommended_nozzle_temp_min?: number;
      recommended_nozzle_temp_max?: number;
      recommended_bed_temp_min?: number;
      recommended_bed_temp_max?: number;
      required_nozzle_hrc?: number;
      price_display_unit?: 'per_kg' | 'per_spool';
      description?: string;
    }) => filamentsAPI.create(data),
    onSuccess: () => {
      // Инвалидируем кэш типов материалов, чтобы список обновился
      queryClient.invalidateQueries({ queryKey: ['filaments', 'material-types'] });
      // Инвалидируем кэш филаментов, чтобы новый материал появился в каталоге
      queryClient.invalidateQueries({ queryKey: ['filaments'] });
      setDuplicateFilamentSuggestion(null);
    },
    onError: (err: AxiosError<{ detail: unknown }>) => {
      const detail = err?.response?.data?.detail;
      const isDuplicateFilamentError =
        (detail && typeof detail === 'object' && (detail as Record<string, unknown>).code === 'ERR_FILAMENT_ALREADY_EXISTS') ||
        detail === 'ERR_FILAMENT_ALREADY_EXISTS';

      if (isDuplicateFilamentError) {
        let suggestion: DuplicateFilamentSuggestion | null = null;

        const holder = readFilamentSlugHolder(detail);
        if (holder) {
          suggestion = { ...holder, name: holder.name || filamentName || '' };
        }

        // Fallback: если сервер вернул только код без params,
        // берём первое совпадение из подсказок бренда.
        if (!suggestion && uniqueSimilarFilaments.length) {
          const normalizedFilamentName = filamentName.trim().toLowerCase();
          const currentMaterialType = materialType.trim().toLowerCase();

          const matched = uniqueSimilarFilaments.find((candidate) => {
            const candidateName = candidate.name?.trim().toLowerCase() || '';
            const candidateMaterialType = candidate.material_type?.trim().toLowerCase() || '';

            return (
              candidateName === normalizedFilamentName &&
              (!currentMaterialType || candidateMaterialType === currentMaterialType) &&
              sameColorIdentity(
                candidate.color_name,
                candidate.color_hex,
                filamentColorName,
                filamentColorHex,
              )
            );
          });

          if (matched) {
            suggestion = {
              id: matched.id,
              name: matched.name,
              brandName: matched.brand_name || undefined,
              materialType: matched.material_type || undefined,
              colorName: matched.color_name || undefined,
              colorHex: matched.color_hex || undefined,
            };
          }
        }

        setDuplicateFilamentSuggestion(suggestion);
      } else {
        setDuplicateFilamentSuggestion(null);
      }
      const inactiveHolder = readFilamentSlugHolder(detail);
      if (inactiveHolder?.inactive) {
        setError(filamentHolderMessage(t, inactiveHolder));
      } else if (isDuplicateFilamentError) {
        setError(
          translateApiError(
            t,
            err?.response?.data?.detail,
            t('apiErrors.ERR_FILAMENT_ALREADY_EXISTS'),
          ),
        );
      } else {
        setError(translateApiError(t, err?.response?.data?.detail, t('presetModal.errors.createFilament')));
      }
      if (!isDuplicateFilamentError) {
        console.error('Failed to create filament:', err);
      }
    },
  });

  const applyExistingFilamentFromSuggestion = (suggestion: DuplicateFilamentSuggestion) => {
    if (!materialOnly) {
      void presetsAPI.recordDraftEvent('duplicate_prevented').catch(() => undefined);
    }
    selectExistingFilament({
      id: suggestion.id,
      name: suggestion.name,
      color_name: suggestion.colorName,
      color_hex: suggestion.colorHex,
      material_type: suggestion.materialType,
      brand_name: suggestion.brandName,
    });
  };

  // Мутация для создания пресета
  const createMutation = useMutation({
    mutationFn: (data: {
      filament_id: number;
      name: string;
      description?: string;
      is_official: boolean;
      extruder_temp: number;
      bed_temp: number;
      flow_rate?: number;
      fan_speed?: number;
      retraction_length?: number;
      retraction_speed?: number;
      orcaslicer_settings?: Record<string, unknown> | null;
      printer_ids?: number[];
    }) => officialContext
      ? presetsAPI.createOfficial({
          ...data,
          is_official: true,
          source_preset_id: createFromPreset ? preset?.id : undefined,
        })
      : presetsAPI.create(data),
    onSuccess: (createdPreset) => {
      queryClient.invalidateQueries({ queryKey: ['presets'] });
      if (createdPreset?.filament_id) {
        queryClient.invalidateQueries({ queryKey: ['filament-presets', createdPreset.filament_id] });
      } else {
        queryClient.invalidateQueries({ queryKey: ['filament-presets'] });
      }
      queryClient.invalidateQueries({ queryKey: ['user-presets'] });
      queryClient.invalidateQueries({ queryKey: ['preset-draft-queue'] });
      queryClient.invalidateQueries({ queryKey: ['preset-stats'] });
      void refreshAchievements();
      // A new preset is saved with sync on; the plugin must fetch it now.
      notifyProfileChanged();
      // Инвалидируем кэш пресетов бренда (если создавался из профиля бренда)
      if (brandId) {
        queryClient.invalidateQueries({ queryKey: ['brand-presets'] });
      }
      // Инвалидируем кэш филаментов (если создавался новый материал)
      queryClient.invalidateQueries({ queryKey: ['filaments'] });
      onClose();
    },
    onError: (err: AxiosError<{ detail: unknown }>) => {
      setError(translateApiError(t, err?.response?.data?.detail, t('presetModal.errors.createPreset')));
      console.error('Failed to create preset:', err);
    },
  });

  // Мутация для обновления пресета
  const updateMutation = useMutation({
    mutationFn: ({ id, data }: { 
      id: number; 
      data: Partial<{
        name?: string;
        description?: string;
        extruder_temp?: number;
        bed_temp?: number;
        flow_rate?: number | null;
        fan_speed?: number | null;
        retraction_length?: number | null;
        retraction_speed?: number | null;
        orcaslicer_settings?: Record<string, unknown> | null;
        printer_ids?: number[];
        filament_id?: number | null;
        active?: boolean;
        is_official?: boolean;
      }>
    }) => presetsAPI.update(id, data),
    onSuccess: (updatedPreset) => {
      queryClient.invalidateQueries({ queryKey: ['presets'] });
      if (updatedPreset?.filament_id) {
        queryClient.invalidateQueries({ queryKey: ['filament-presets', updatedPreset.filament_id] });
      } else if (preset?.filament_id) {
        queryClient.invalidateQueries({ queryKey: ['filament-presets', preset.filament_id] });
      } else {
        queryClient.invalidateQueries({ queryKey: ['filament-presets'] });
      }
      queryClient.invalidateQueries({ queryKey: ['user-presets'] });
      queryClient.invalidateQueries({ queryKey: ['preset-draft-queue'] });
      queryClient.invalidateQueries({ queryKey: ['preset-stats'] });
      void refreshAchievements();
      // Publishing a draft turns its sync on and an edit is a new version;
      // either way the plugin must fetch it now.
      notifyProfileChanged();
      // Инвалидируем кэш пресетов бренда (если редактировался из профиля бренда)
      if (brandId) {
        queryClient.invalidateQueries({ queryKey: ['brand-presets'] });
      }
      if (isDraft && updatedPreset.moderation_status === 'rejected') {
        let detail: unknown = updatedPreset.moderation_reason;
        try {
          detail = updatedPreset.moderation_reason
            ? JSON.parse(updatedPreset.moderation_reason)
            : detail;
        } catch {
          // A legacy plain-text reason is still useful to the user.
        }
        setError(translateApiError(t, detail, t('presetModal.draftNeedsFix')));
        return;
      }
      if (isDraft) {
        toast.success(
          updatedPreset.moderation_status === 'pending'
            ? t('presetModal.draftSentForReview')
            : isCopyDraft
              ? t('presetColorCopy.published')
              : t('presetModal.draftPublishedBenefit'),
          8000,
        );
      }
      onClose();
    },
    onError: (err: AxiosError<{ detail: unknown }>) => {
      setError(translateApiError(t, err?.response?.data?.detail, t('presetModal.errors.updatePreset')));
      console.error('Failed to update preset:', err);
    },
  });

  const originalFlowRatio = readOrcaNumber(preset?.orcaslicer_settings, 'filament_flow_ratio');
  const originalFlowRate = preset?.flow_rate
    ?? (originalFlowRatio == null ? '' : originalFlowRatio <= 2 ? originalFlowRatio * 100 : originalFlowRatio);
  const originalFanSpeed = preset?.fan_speed
    ?? readOrcaNumber(preset?.orcaslicer_settings, 'fan_min_speed')
    ?? '';
  const originalFanMaxSpeed = readOrcaNumber(
    preset?.orcaslicer_settings,
    'fan_max_speed',
  );
  const originalRetractionLength = preset?.retraction_length
    ?? readOrcaNumber(preset?.orcaslicer_settings, 'filament_retraction_length')
    ?? '';
  const originalRetractionSpeed = preset?.retraction_speed
    ?? readOrcaNumber(preset?.orcaslicer_settings, 'filament_retraction_speed')
    ?? '';

  // Функция для построения JSON расширенных параметров из UI полей
  // Собирает ВСЕ параметры OrcaSlicer по всем вкладкам
  const buildOrcaslicerSettings = (filamentColorHex?: string | null): Record<string, unknown> | null => {
    const sourceSettings = cloneOrcaSettings(preset?.orcaslicer_settings);
    const settings: Record<string, unknown> = { ...sourceSettings };

    // Вспомогательная функция для добавления параметра
    const addParam = (key: string, value: string | number | string[] | null | undefined) => {
      applyOrcaUiSetting(settings, sourceSettings, key, value);
    };

    // Вспомогательная функция для добавления boolean параметра
    const addBoolParam = (key: string, value: boolean) => {
      applyOrcaBooleanFromUi(settings, sourceSettings, key, value);
    };

    // Вспомогательная функция для добавления процентного значения
    const addPercentParam = (key: string, value: string) => {
      if (value && value.trim() !== '') {
        const normalized = value.trim().endsWith('%') ? value.trim() : `${value.trim()}%`;
        if (
          Object.prototype.hasOwnProperty.call(sourceSettings, key)
          && String(firstOrcaSetting(sourceSettings, key)) === normalized
        ) {
          return;
        }
        settings[key] = [normalized];
      } else if (
        String(firstOrcaSetting(sourceSettings, key)).trim().toLowerCase() === 'nil'
      ) {
        return;
      } else {
        delete settings[key];
      }
    };

    const addLinesParam = (key: string, value: string) => {
      applyOrcaLinesFromUi(settings, sourceSettings, key, value);
    };

    // === ВКЛАДКА "ПРОФИЛЬ ПРУТКА" ===
    
    // Температуры
    // The slicer gets the main temperature from the preset itself; the raw
    // value is stored when it was there already or the person changed it.
    if (!preset || preset.extruder_temp !== extruderTemp) {
      addParam('nozzle_temperature', extruderTemp);
    }
    addParam('nozzle_temperature_range_low', tempRangeLow);
    addParam('nozzle_temperature_range_high', tempRangeHigh);
    addParam('nozzle_temperature_initial_layer', nozzleTempInitialLayer);
    bedPlateTable?.rows.forEach((row) => row.cells.forEach((cell, index) => {
      const value = effectivePlateTemp(cell.key, index === 0);
      // A saved preset writes only the cells the person edited; a new one writes the cells that hold a value.
      const owned = Object.prototype.hasOwnProperty.call(plateTemps, cell.key);
      if ((owned || !preset) && value !== (readOrcaNumber(sourceSettings, cell.key) ?? '')) addParam(cell.key, value);
    }));
    if (!preset || bedTempEdited) {
      HIDDEN_BED_TEMPERATURE_KEYS.forEach((key) => addParam(key, bedTemp));
      delete settings.bed_temperature_initial_layer;
    }
    addParam('idle_temperature', idleTemperature); // Температура ожидания
    addParam('temperature_vitrification', softeningTemperature); // Температура витрификации (размягчения)
    addParam('chamber_temperature', chamberTemp);
    addParam('chamber_minimal_temperature', chamberMinimalTemp);
    addBoolParam('activate_chamber_temp_control', enableChamberControl);

    // Свойства филамента
    // Flow, fan and retraction are written only when the person set them;
    // an empty field leaves Orca's parent profile and the printer in charge.
    if (!preset || originalFlowRate !== flowRate) {
      addParam('filament_flow_ratio', flowRate === '' ? '' : formatOrcaFlowRatio(flowRate));
    }
    addParam('filament_max_volumetric_speed', volumetricSpeed);
    addBoolParam('filament_adaptive_volumetric_speed', adaptiveVolumetricSpeed);
    applyOrcaSerializedText(settings, sourceSettings, 'adaptive_pressure_advance_model', adaptivePressureAdvanceModel);
    addPercentParam('filament_shrink', filamentShrink);
    addPercentParam('filament_shrinkage_compensation_z', filamentShrinkageCompensationZ);
    // Цвет по умолчанию - используем из defaultFilamentColour или из данных филамента
    // При создании нового филамента - синхронизируется с filamentColorHex
    // При редактировании/выборе существующего - используется цвет филамента если defaultFilamentColour не задан
    const finalColor = defaultFilamentColour || filamentColorHex;
    // The material's own colour reaches the slicer from the material, so a
    // saved preset that never stored a colour does not start storing it.
    const materialColourOnly = Boolean(preset)
      && !Object.prototype.hasOwnProperty.call(sourceSettings, 'default_filament_colour')
      && finalColor?.trim().toLowerCase() === filamentColorHex?.trim().toLowerCase();
    if (finalColor && finalColor.trim() !== '' && finalColor !== '#000000' && !materialColourOnly) {
      addParam('default_filament_colour', finalColor);
    }
    addParam('filament_adhesiveness_category', filamentAdhesivenessCategory);
    addBoolParam('filament_is_support', filamentIsSupport);
    addBoolParam('filament_soluble', filamentSoluble);
    addParam('filament_printable', filamentPrintable);

    // Ретракт
    if (!preset || originalRetractionLength !== retractionLength) {
      addParam('filament_retraction_length', retractionLength);
    }
    if (!preset || originalRetractionSpeed !== retractionSpeed) {
      addParam('filament_retraction_speed', retractionSpeed);
    }
    addParam('filament_deretraction_speed', deretractionSpeed);
    addParam('filament_retraction_minimum_travel', retractionMinimumTravel);
    addPercentParam('filament_retract_before_wipe', retractBeforeWipe);
    addPercentParam('filament_retract_after_wipe', retractAfterWipe);
    addBoolParam('filament_retract_when_changing_layer', retractWhenChangingLayer);
    addParam('filament_retract_restart_extra', retractRestartExtra);
    addParam('filament_retract_length_toolchange', retractLengthToolchange);
    addParam('filament_retract_restart_extra_toolchange', retractRestartExtraToolchange);

    // Lift (подъем Z)
    addParam('filament_z_hop', filamentZHop);
    addParam('filament_z_hop_types', filamentZHopTypes);
    addParam('filament_retract_lift_above', retractLiftAbove);
    addParam('filament_retract_lift_below', retractLiftBelow);
    addParam('filament_retract_lift_enforce', retractLiftEnforce);

    // Wipe
    addBoolParam('filament_wipe', filamentWipe);
    addParam('filament_wipe_distance', filamentWipeDistance);
    addParam('filament_flush_temp', filamentFlushTemp);
    addParam('filament_flush_volumetric_speed', filamentFlushVolumetricSpeed);

    // Pressure Advance
    addParam('pressure_advance', pressureAdvance);
    addBoolParam('enable_pressure_advance', enablePressureAdvance);
    addBoolParam('adaptive_pressure_advance', adaptivePressureAdvance);
    addParam('adaptive_pressure_advance_bridges', adaptivePABridges);
    addBoolParam('adaptive_pressure_advance_overhangs', adaptivePAOverhangs);

    // === ВКЛАДКА "ОХЛАЖДЕНИЕ" ===
    
    // Обдув модели
    const hasRawFanMinSpeed = Object.prototype.hasOwnProperty.call(sourceSettings, 'fan_min_speed');
    if (fanMinSpeed !== '' || hasRawFanMinSpeed) {
      addParam('fan_min_speed', fanMinSpeed);
    } else if (!preset || originalFanSpeed !== fanSpeed) {
      addParam('fan_min_speed', fanSpeed);
    }
    const preserveOutOfRangeFanMax = fanMaxSpeed === ''
      && originalFanMaxSpeed != null
      && originalFanMaxSpeed > 100;
    if (!preserveOutOfRangeFanMax) {
      addParam('fan_max_speed', fanMaxSpeed);
    }
    addParam('fan_cooling_layer_time', fanCoolingLayerTime); // Время слоя для мин. скорости (порог мин. скорости)
    // slow_down_layer_time используется для макс. скорости вентилятора (порог макс. скорости)
    // Используем fanMaxSpeedLayerTime для порога макс. скорости вентилятора, если он задан
    addParam('slow_down_layer_time', fanMaxSpeedLayerTime);
    // reduce_fan_stop_start_freq = "Keep fan always on" в OrcaSlicer (вентилятор включён всегда)
    addBoolParam('reduce_fan_stop_start_freq', reduceFanStopStartFreq);
    addParam('full_fan_speed_layer', fullFanSpeedLayer); // Полная скорость вентилятора на слое
    addParam('close_fan_the_first_x_layers', closeFanFirstXLayers); // Закрыть вентилятор на первых X слоях
    const hasInitialLayerFanSpeed = Object.prototype.hasOwnProperty.call(sourceSettings, 'initial_layer_fan_speed');
    const initialLayerFanSpeedValue = Number(closeFanFirstXLayers) > 0
      && (initialLayerFanSpeed !== '' || hasInitialLayerFanSpeed)
      ? -1
      : initialLayerFanSpeed;
    addParam('initial_layer_fan_speed', initialLayerFanSpeedValue);

    // Замедление для охлаждения (связано с вентилятором)
    addBoolParam('slow_down_for_layer_cooling', slowDownForLayerCooling);
    // slow_down_min_speed добавляется ниже в разделе "Переопределение параметров"
    // dont_slow_down_outer_wall добавляется ниже в разделе "Переопределение параметров"

    // Принудительный обдув нависаний и мостов
    addBoolParam('enable_overhang_bridge_fan', enableOverhangBridgeFan);
    if (enableOverhangBridgeFan || overhangFanSpeed !== '' || overhangFanThreshold !== '') {
      addParam('overhang_fan_speed', overhangFanSpeed);
      addPercentParam('overhang_fan_threshold', overhangFanThreshold);
    }
    // Скорость вентилятора для внутренних мостов (-1 = по умолчанию)
    if (internalBridgeFanSpeed !== '' || enableOverhangBridgeFan) {
      addParam('internal_bridge_fan_speed', internalBridgeFanSpeed !== '' ? internalBridgeFanSpeed : -1);
    } else {
      addParam('internal_bridge_fan_speed', '');
    }
    // Скорость вентилятора на связующем слое (-1 = по умолчанию)
    addParam('support_material_interface_fan_speed', supportMaterialInterfaceFanSpeed);
    // Ironing fan speed (-1 = по умолчанию)
    addParam('ironing_fan_speed', ironingFanSpeed);

    // Вспомогательный вентилятор модели
    addParam('additional_cooling_fan_speed', additionalCoolingFanSpeed);

    // Вытяжной вентилятор — структура совпадает с секцией Exhaust fan в OrcaSlicer.
    addBoolParam('activate_air_filtration', enableExhaustFan);
    if (enableExhaustFan) {
      applyOrcaBooleanFromUi(
        settings,
        sourceSettings,
        'activate_air_filtration_during_print',
        activateAirFiltrationDuringPrint,
        true,
      );
      addParam('during_print_exhaust_fan_speed', duringPrintExhaustFanSpeed);
      applyOrcaBooleanFromUi(
        settings,
        sourceSettings,
        'activate_air_filtration_on_completion',
        activateAirFiltrationOnCompletion,
        true,
      );
      addParam('complete_print_exhaust_fan_speed', completePrintExhaustFanSpeed);
    }

    // === ВКЛАДКА "ПЕРЕОПРЕДЕЛЕНИЕ ПАРАМЕТРОВ" ===
    
    // Скорости и замедления
    // slow_down_for_layer_cooling уже добавлено выше в разделе "Охлаждение"
    // slow_down_layer_time уже добавлено выше (используется как fanMaxSpeedLayerTime для порога макс. скорости вентилятора)
    // slowDownLayerTime удален - используем только fanMaxSpeedLayerTime (добавлен выше в разделе "Охлаждение")
    addParam('slow_down_min_speed', slowDownMinSpeed); // Минимальная скорость печати при замедлении
    addBoolParam('dont_slow_down_outer_wall', dontSlowDownOuterWall);

    // Дополнительные параметры ретракта
    addParam('filament_retraction_distances_when_cut', retractionDistancesWhenCut);
    addParam('filament_long_retractions_when_cut', longRetractionsWhenCut);
    addBoolParam('long_retractions_when_ec', longRetractionsWhenEC);
    addParam('retraction_distances_when_ec', retractionDistancesWhenEC);

    // === ВКЛАДКА "ДОПОЛНИТЕЛЬНО" ===
    
    // G-code
    const startGcodeKey = Object.prototype.hasOwnProperty.call(sourceSettings, 'filament_start_gcode')
      ? 'filament_start_gcode'
      : Object.prototype.hasOwnProperty.call(sourceSettings, 'start_filament_gcode')
        ? 'start_filament_gcode'
        : 'filament_start_gcode';
    const endGcodeKey = Object.prototype.hasOwnProperty.call(sourceSettings, 'filament_end_gcode')
      ? 'filament_end_gcode'
      : Object.prototype.hasOwnProperty.call(sourceSettings, 'end_filament_gcode')
        ? 'end_filament_gcode'
        : 'filament_end_gcode';
    addLinesParam(startGcodeKey, filamentStartGcode);
    addLinesParam('filament_change_extrusion_role_gcode', filamentChangeExtrusionRoleGcode);
    addLinesParam(endGcodeKey, filamentEndGcode);
    
    // Мультитул
    addBoolParam('filament_multitool_ramming', filamentMultitoolRamming);
    addParam('filament_multitool_ramming_flow', filamentMultitoolRammingFlow);
    addParam('filament_multitool_ramming_volume', filamentMultitoolRammingVolume);
    // filament_ramming_parameters - не переносим в UI (сложный параметр, настраивается через OrcaSlicer)
    addParam('filament_toolchange_delay', filamentToolchangeDelay);

    // Загрузка/выгрузка
    addParam('filament_loading_speed', filamentLoadingSpeed);
    addParam('filament_loading_speed_start', filamentLoadingSpeedStart);
    addParam('filament_unloading_speed', filamentUnloadingSpeed);
    addParam('filament_unloading_speed_start', filamentUnloadingSpeedStart);
    addParam('filament_change_length', filamentChangeLength);

    // Охлаждение при загрузке
    addParam('filament_cooling_initial_speed', filamentCoolingInitialSpeed);
    addParam('filament_cooling_final_speed', filamentCoolingFinalSpeed);
    addParam('filament_cooling_moves', filamentCoolingMoves);

    // Stamping
    addParam('filament_stamping_distance', filamentStampingDistance);
    addParam('filament_stamping_loading_speed', filamentStampingLoadingSpeed);

    // Дополнительные параметры
    addParam('filament_minimal_purge_on_wipe_tower', filamentMinimalPurgeOnWipeTower);
    addParam('pellet_flow_coefficient', pelletFlowCoefficient);

    // === ВКЛАДКА "ЭКСТРУДЕР ММ" ===
    addParam('filament_extruder_variant', filamentExtruderVariant);

    // === ВКЛАДКА "ЗАВИСИМОСТИ" ===
    // Public filament settings are universal. Installation targets belong to
    // the saved library scope; the original import remains private evidence.
    delete settings.compatible_printers;
    delete settings.compatible_printers_condition;
    if (compatiblePrints.trim() !== '') {
      settings.compatible_prints = compatiblePrints.split(',').map(s => s.trim()).filter(s => s);
    } else {
      delete settings.compatible_prints;
    }
    addParam('compatible_prints_condition', compatiblePrintsCondition);

    const originalExtraFields = readOrcaExtraFields(sourceSettings);
    ORCA_EXTRA_FIELD_KEYS.forEach((key) => {
      const value = orcaExtraFields[key] ?? '';
      if (value === originalExtraFields[key]) return;
      if (orcaExtraFieldKind(orcaSchema?.options[key]) === 'percent') addPercentParam(key, value);
      else addParam(key, value);
    });
    applyManualOverride(settings, sourceSettings, 'filament_density', manualDensity);

    // === ВКЛАДКА "ЗАМЕТКИ" ===
    addLinesParam('filament_notes', filamentNotes);

    const hasSettings = Object.keys(settings).length > 0;
    return hasSettings ? settings : null;
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setDuplicateFilamentSuggestion(null);

    // Material-only mode must never fall through to a preset create/update path.
    if (materialOnly && (!showFilamentForm || !onMaterialCreated)) return;

    // Если создаем новый филамент, сначала создаем его
    // ВАЖНО: это работает и при создании пресета, и при редактировании черновика
    if (showFilamentForm) {
      if (canManageTechnicalFacts && !isHandlingGuidanceComplete(filamentHandling)) {
        setError(t('filamentHandling.requiredParametersError'));
        return;
      }

      // Если передан brandId из пропсов - используем его (бренд создает материал для себя)
      let finalBrandId: number;
      
      if (brandId) {
        // Если передан brandId - используем его, не позволяем создавать новый бренд
        finalBrandId = brandId;
      } else {
        // Обычная логика для пользователей без привязки к бренду
        let brandIdFromSelection = selectedBrandId;
        
        if (showBrandForm) {
          if (!newBrandName.trim()) {
            setError(t('presetModal.errors.enterBrandName'));
            return;
          }
          
          try {
            const newBrand = await createBrandMutation.mutateAsync({
              name: newBrandName.trim(),
              website: newBrandWebsite.trim() || undefined,
            });
            brandIdFromSelection = newBrand.id;
          } catch {
            // Ошибка уже обработана в createBrandMutation.onError
            return;
          }
        } else if (!selectedBrandId && brandSearch.trim()) {
          // Если введен текст, но не выбран бренд - создаем новый
          try {
            const newBrand = await createBrandMutation.mutateAsync({
              name: brandSearch.trim(),
            });
            brandIdFromSelection = newBrand.id;
          } catch {
            // Ошибка уже обработана в createBrandMutation.onError
            return;
          }
        } else if (!selectedBrandId) {
          setError(t('presetModal.errors.selectBrand'));
          return;
        }
        
        finalBrandId = brandIdFromSelection!;
      }
      
      if (!filamentName.trim()) {
        setError(t('presetModal.errors.enterFilamentName'));
        return;
      }

      // Проверяем тип материала
      const finalMaterialType = materialType;
      if (!finalMaterialType) {
        setError(t('presetModal.errors.selectMaterialType'));
        return;
      }

      // Density is persisted on this exact catalogue filament. The material
      // family map is only a suggestion for an authorized representative.
      let finalDensity: number | undefined = undefined;
      if (canManageTechnicalFacts && filamentDensity !== '') {
        finalDensity = Number(filamentDensity);
      }

      try {
        // Формируем visual_settings если есть расширенные эффекты
        const visualSettings: FilamentVisualSettings | undefined = showFilamentAdvancedVisual || resolvedFilamentVisualEffects.length > 0 || filamentVisualColorType !== 'single' || filamentVisualFinish !== 'matte' || filamentVisualTransparency
          ? {
              color_type: filamentVisualColorType,
              colors: filamentVisualColors,
              finish: filamentVisualFinish,
              filler: resolvedFilamentVisualEffects[0] || 'none',
              effects: resolvedFilamentVisualEffects,
              transparency: filamentVisualTransparency,
              thermochromic_temp_c: filamentVisualColorType === 'thermochromic' ? filamentThermochromicTemp : null,
            }
          : undefined;

        const acceptedFilamentColor = filamentColorHex.trim() && (!isDraft || draftHasColorEvidence)
          ? filamentColorHex.trim()
          : undefined;
        const newFilament = await createFilamentMutation.mutateAsync({
          brand_id: finalBrandId,
          name: filamentName,
          material_type: finalMaterialType,
          color_name: filamentColorName || undefined,
          color_hex: acceptedFilamentColor,
          ral_code: filamentRalCode || undefined,
          visual_settings: visualSettings,
          additives: filamentAdditives,
          property_claims: filamentPropertyClaims,
          diameter: Number(filamentDiameter),
          ...(materialOnly && materialDraft?.lineId ? { line_id: materialDraft.lineId } : {}),
          density: finalDensity,
          ...(canManageTechnicalFacts ? {
            drying_required: filamentHandling.dryingRequired,
            drying_temperature_c: filamentHandling.dryingRequired && filamentHandling.dryingTemperatureC !== '' ? filamentHandling.dryingTemperatureC : null,
            drying_duration_hours: filamentHandling.dryingRequired && filamentHandling.dryingDurationHours !== '' ? filamentHandling.dryingDurationHours : null,
            enclosure_requirement: filamentHandling.enclosureRequirement,
            chamber_temperature_c: filamentHandling.enclosureRequirement === 'active' && filamentHandling.chamberTemperatureC !== '' ? filamentHandling.chamberTemperatureC : null,
            bed_adhesives: parseBedAdhesives(filamentHandling.bedAdhesivesText),
            post_processing_chemicals: normalizeChemicalGuidance(filamentHandling.chemicals),
          } : {}),
          price_per_kg: canOfferOfficial && filamentPricePerKg !== ''
            ? (filamentPriceUnit === 'per_spool' && Number(filamentSpoolWeight) > 0
                ? (Number(filamentPricePerKg) * 1000) / Number(filamentSpoolWeight)
                : Number(filamentPricePerKg))
            : undefined,
          spool_weight: canOfferOfficial && filamentSpoolWeight !== '' ? Number(filamentSpoolWeight) : undefined,
          recommended_nozzle_temp_min: isDraft ? undefined : filamentRecTemps.nozzleMin ?? undefined,
          recommended_nozzle_temp_max: isDraft ? undefined : filamentRecTemps.nozzleMax ?? undefined,
          recommended_bed_temp_min: isDraft ? undefined : filamentRecTemps.bedMin ?? undefined,
          recommended_bed_temp_max: isDraft ? undefined : filamentRecTemps.bedMax ?? undefined,
          required_nozzle_hrc: filamentNozzleHrc ?? undefined,
          price_display_unit: canOfferOfficial ? filamentPriceUnit : undefined,
          description: filamentDescription.trim() || undefined,
        });
        if (materialOnly) {
          const brandName = brandsData?.items.find(brand => brand.id === finalBrandId)?.name
            ?? ((showBrandForm ? newBrandName : brandSearch).trim() || null);
          onMaterialCreated?.({ ...newFilament, brand_name: newFilament.brand_name ?? brandName });
          return;
        }
        // Валидация обязательных полей пресета
        if (!name.trim()) {
          setError(t('presetModal.errors.enterPresetName'));
          return;
        }

        // Используем созданный филамент для пресета
        // Формируем JSON расширенных параметров из UI полей
        // Передаём цвет филамента для синхронизации с default_filament_colour
        const orcaslicerSettings = buildOrcaslicerSettings(acceptedFilamentColor);
        
        try {
          if (isEditingPreset && preset) {
            // Редактирование заготовки: привязываем только что созданный материал
            // и активируем пресет
            const updateData: {
              name: string;
              description?: string;
              extruder_temp?: number;
              flow_rate?: number | null;
              fan_speed?: number | null;
              retraction_length?: number | null;
              retraction_speed?: number | null;
              orcaslicer_settings?: Record<string, unknown> | null;
              printer_ids: number[];
              filament_id: number;
              active?: boolean;
              is_official?: boolean;
            } = {
              name,
              description: description || undefined,
              orcaslicer_settings: orcaslicerSettings,
              printer_ids: selectedPrinterIds.length > 0 ? selectedPrinterIds : [],
              filament_id: newFilament.id,
              active: isDraft ? true : undefined,
            };
            if (preset.extruder_temp !== extruderTemp) updateData.extruder_temp = extruderTemp;
            if (originalFlowRate !== flowRate) updateData.flow_rate = flowRate === '' ? null : flowRate;
            if (originalFanSpeed !== fanSpeed) updateData.fan_speed = fanSpeed === '' ? null : fanSpeed;
            if (originalRetractionLength !== retractionLength) updateData.retraction_length = retractionLength === '' ? null : retractionLength;
            if (originalRetractionSpeed !== retractionSpeed) updateData.retraction_speed = retractionSpeed === '' ? null : retractionSpeed;

            await updateMutation.mutateAsync({
              id: preset.id,
              data: updateData,
            });
          } else {
            await createMutation.mutateAsync({
              filament_id: newFilament.id,
              name,
              description: description || undefined,
              is_official: isOfficial,
              extruder_temp: extruderTemp,
              bed_temp: bedTemp,
              flow_rate: flowRate === '' ? undefined : flowRate,
              fan_speed: fanSpeed === '' ? undefined : fanSpeed,
              retraction_length: retractionLength === '' ? undefined : retractionLength,
              retraction_speed: retractionSpeed === '' ? undefined : retractionSpeed,
              orcaslicer_settings: orcaslicerSettings,
              printer_ids: selectedPrinterIds.length > 0 ? selectedPrinterIds : undefined,
            });
          }
        } catch {
          // Ошибка уже обработана в createMutation.onError / updateMutation.onError
        }
      } catch {
        // Ошибка уже обработана в createFilamentMutation.onError
      }
      return;
    }

    if (!selectedFilamentId) {
      setError(
        showFilamentForm
          ? t('presetModal.errors.finishOrCancelFilamentCreation')
          : t('presetModal.errors.selectFilament')
      );
      return;
    }

    // Валидация обязательных полей
    if (!name.trim()) {
      setError(t('presetModal.errors.enterPresetName'));
      return;
    }

    if (relinkPicksColorVariant) {
      setError(t('presetColorCopy.variantLocked'));
      return;
    }

    // Формируем JSON расширенных параметров из UI полей
    // Определяем цвет филамента для синхронизации с default_filament_colour
    const filamentColor = isRelinkingFilament
      ? null
      : preset && editingFilament
        ? editingFilament.color_hex
        : selectedFilament?.color_hex
          ? selectedFilament.color_hex
          : showFilamentForm
            ? filamentColorHex
            : null;
    const orcaslicerSettings = buildOrcaslicerSettings(filamentColor);

    if (isEditingPreset && preset) {
      // Обновление существующего пресета
      // Для черновиков (заготовок) также передаём filament_id и активируем пресет
      const updateData: {
        name: string;
        description?: string;
        extruder_temp?: number;
        flow_rate?: number | null;
        fan_speed?: number | null;
        retraction_length?: number | null;
        retraction_speed?: number | null;
        orcaslicer_settings?: Record<string, unknown> | null;
        printer_ids: number[];
        filament_id?: number;
        active?: boolean;
      } = {
        name,
        description: description || undefined,
        orcaslicer_settings: orcaslicerSettings,
        printer_ids: selectedPrinterIds.length > 0 ? selectedPrinterIds : [],
      };
      if (preset.extruder_temp !== extruderTemp) updateData.extruder_temp = extruderTemp;
      if (originalFlowRate !== flowRate) updateData.flow_rate = flowRate === '' ? null : flowRate;
      if (originalFanSpeed !== fanSpeed) updateData.fan_speed = fanSpeed === '' ? null : fanSpeed;
      if (originalRetractionLength !== retractionLength) updateData.retraction_length = retractionLength === '' ? null : retractionLength;
      if (originalRetractionSpeed !== retractionSpeed) updateData.retraction_speed = retractionSpeed === '' ? null : retractionSpeed;
      
      // Если это черновик и выбран филамент - активируем пресет
      if (isRelinkingFilament && selectedFilamentId !== preset.filament_id) {
        updateData.filament_id = selectedFilamentId;
      }
      if (isDraft && selectedFilamentId) {
        updateData.filament_id = selectedFilamentId;
        updateData.active = true;
      }
      
      updateMutation.mutate({
        id: preset.id,
        data: updateData,
      });
    } else {
      // Создание нового пресета для существующего филамента
      createMutation.mutate({
        filament_id: selectedFilamentId,
        name,
        description: description || undefined,
        is_official: isOfficial,
        extruder_temp: extruderTemp,
        bed_temp: bedTemp,
        flow_rate: flowRate === '' ? undefined : flowRate,
        fan_speed: fanSpeed === '' ? undefined : fanSpeed,
        retraction_length: retractionLength === '' ? undefined : retractionLength,
        retraction_speed: retractionSpeed === '' ? undefined : retractionSpeed,
        orcaslicer_settings: orcaslicerSettings,
        printer_ids: selectedPrinterIds.length > 0 ? selectedPrinterIds : undefined,
      });
    }
  };

  const cardFilament: Filament | null = selectedFilament ?? editingFilament ?? null;
  const typicalValues = useTypicalMaterialValues(cardFilament?.material_type ?? materialType);
  // A draft or a relink may pick another material; its colour replaces the stored one.
  const pickedOtherFilament = !!selectedFilament && selectedFilament.id !== editingFilament?.id;
  const colourFilament = pickedOtherFilament ? selectedFilament : editingFilament ?? null;
  const shownFilamentColour = pickedOtherFilament
    ? selectedFilament?.color_hex ?? ''
    : defaultFilamentColour || editingFilament?.color_hex || '';
  const cardDiameter = cardFilament?.diameter ?? (showFilamentForm ? filamentDiameter : null);
  const cardDensity = cardFilament?.density ?? (showFilamentForm && filamentDensity !== '' ? filamentDensity : null);
  const cardNozzleHrc = cardFilament?.required_nozzle_hrc ?? (showFilamentForm ? filamentNozzleHrc : null);
  const cardNozzleRangeMin = cardFilament?.recommended_nozzle_temp_min ?? (showFilamentForm ? filamentRecTemps.nozzleMin : null);
  const cardNozzleRangeMax = cardFilament?.recommended_nozzle_temp_max ?? (showFilamentForm ? filamentRecTemps.nozzleMax : null);

  const isLoading =
    createMutation.isPending ||
    updateMutation.isPending ||
    createFilamentMutation.isPending ||
    createBrandMutation.isPending;
  const normalizedMaterialType = materialType.trim();
  const hasBrandSelection = brandId
    ? true
    : showBrandForm
      ? newBrandName.trim().length > 0
      : Boolean(selectedBrandId || brandSearch.trim());
  const canSubmitFromFilamentForm =
    hasBrandSelection
    && filamentName.trim().length > 0
    && normalizedMaterialType.length > 0
    && (!materialDraft?.requireColor || Boolean(filamentColorName.trim() || filamentColorHex.trim()));
  const canSubmit = materialOnly
    ? Boolean(onMaterialCreated) && showFilamentForm && canSubmitFromFilamentForm
    : name.trim().length > 0 && (showFilamentForm ? canSubmitFromFilamentForm : Boolean(selectedFilamentId));
  const isSubmitDisabled = isLoading || !canSubmit;
  const submitBlockReason = !materialOnly && !isLoading && isSubmitDisabled
    ? !name.trim()
      ? t('presetModal.hints.enterPresetNameToContinue')
      : showFilamentForm
        ? !normalizedMaterialType
          ? t('presetModal.hints.selectMaterialTypeToContinue')
          : !hasBrandSelection
            ? t('presetModal.hints.selectBrandToContinue')
            : !filamentName.trim()
              ? t('presetModal.hints.enterFilamentNameToContinue')
              : null
        : !selectedFilamentId
          ? t('presetModal.hints.selectFilamentToContinue')
          : null
    : null;
  const draftReviewFacts = draftAnalysis
    ? [
        ['brand_name', t('presetModal.review.brand')],
        ['material_type', t('presetModal.review.material')],
        ['diameter', t('presetModal.review.diameter')],
        ['color_hex', t('presetModal.review.color')],
      ]
        .map(([field, label]) => ({
          field,
          label,
          suggestion: draftAnalysis.suggestions[field],
        }))
        .filter((item) => (
          item.suggestion
          && (
            item.suggestion.direct
            || draftAnalysis.evidence_kind === 'stored_snapshot'
          )
          && (
            item.field !== 'diameter'
            || hasNonStandardDiameter(Number(item.suggestion.value))
          )
        ))
        .slice(0, 4)
    : [];
  const draftSuggestionCount = draftAnalysis?.suggested_fields.length ?? 0;
  const draftMatchChoices = draftAnalysis?.filament_matches
    .filter((match) => match.confidence === 'exact' || match.confidence === 'strong')
    .slice(0, 3) ?? [];
  const draftDecisions = draftAnalysis
    ? [...draftAnalysis.preset_decisions, ...draftAnalysis.catalog_decisions]
    : [];

  if (!isOpen) return null;

  return (
    <ModalOverlay onClose={requestClose}>
      <div
        className="bg-gradient-to-br from-gray-900 via-gray-800 to-gray-900 rounded-2xl w-full max-w-5xl overflow-hidden flex flex-col border border-white/20 shadow-2xl max-h-[90vh]"
        onClick={(e) => e.stopPropagation()}
        onMouseDown={(e) => e.stopPropagation()}
        onChangeCapture={() => setFormDirty(true)}
      >
        {/* Header */}
        <div className="flex items-center justify-between p-6 border-b border-white/10">
          <h2 className="text-2xl font-bold text-white">
            {materialOnly
              ? t('createFilament.createTitle')
              : officialContext
              ? (isEditingPreset ? t('presetModal.titleOfficialEdit') : t('presetModal.titleOfficialCreate'))
              : preset
              ? (isCopyDraft
                ? t('presetColorCopy.editorTitle')
                : isDraft ? t('presetModal.titleDraft') : t('presetModal.titleEdit'))
              : t('presetModal.titleCreate')
            }
          </h2>
          <button
            aria-label={t('common.close')}
            onClick={requestClose}
            className="p-2 hover:bg-white/10 rounded-lg transition-all text-gray-300 hover:text-white"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Scrollable Content */}
        <div className="flex-1 overflow-y-auto p-6">
          {/* Error */}
          {error && (
            <div className="mb-4 p-3 bg-red-500/20 border border-red-500/30 rounded-lg text-red-300 text-sm">
              {error}
            </div>
          )}
          {duplicateFilamentSuggestion && !duplicateFilamentSuggestion.inactive && (
            <div className="mb-4 p-3 bg-yellow-500/20 border border-yellow-500/30 rounded-lg text-yellow-200 text-sm">
              <p className="font-medium">
                {t('presetModal.duplicateFilamentFound')}
              </p>
              <p className="mt-1 text-yellow-100">
                {(duplicateFilamentSuggestion.brandName ? `${duplicateFilamentSuggestion.brandName} ` : '')}
                {duplicateFilamentSuggestion.name}
                {duplicateFilamentSuggestion.colorName ? ` (${duplicateFilamentSuggestion.colorName})` : ''}
              </p>
              <button
                type="button"
                onClick={() => applyExistingFilamentFromSuggestion(duplicateFilamentSuggestion)}
                className="mt-3 px-3 py-2 bg-yellow-500/30 hover:bg-yellow-500/40 border border-yellow-400/40 rounded-lg text-yellow-100 transition-all"
              >
                {t('presetModal.useExistingFilament')}
              </button>
            </div>
          )}

          {/* Form */}
          <form onSubmit={handleSubmit} className="space-y-6">
          {isCopyDraft && (
            <div className="rounded-xl border border-purple-400/25 bg-purple-500/10 p-4">
              <div className="flex items-start gap-3">
                <Palette className="mt-0.5 h-5 w-5 shrink-0 text-purple-200" />
                <div className="min-w-0 flex-1">
                  <p className="font-semibold text-white">{t('presetColorCopy.draftTitle')}</p>
                  <p className="mt-1 text-sm leading-5 text-gray-300">
                    {t('presetColorCopy.draftDescription')}
                  </p>
                  <PresetOrigin sourceId={preset?.derived_from_preset_id} className="mt-2" />
                </div>
              </div>
            </div>
          )}
          {isDraft && !isCopyDraft && (
            <div className="rounded-xl border border-cyan-400/25 bg-cyan-500/10 p-4">
              <div className="flex items-start gap-3">
                {draftAnalysisLoading ? (
                  <Loader2 className="mt-0.5 h-5 w-5 shrink-0 animate-spin text-cyan-300" />
                ) : (
                  <Sparkles className="mt-0.5 h-5 w-5 shrink-0 text-cyan-300" />
                )}
                <div className="min-w-0 flex-1">
                  <p className="font-semibold text-white">{t('presetModal.review.title')}</p>
                  <p className="mt-1 text-sm leading-5 text-gray-300">
                    {t('presetModal.review.description')}
                  </p>
                  {draftAnalysis && (
                    <div className="mt-3 grid gap-2 sm:grid-cols-2">
                      <div className="rounded-lg border border-white/10 bg-black/15 px-3 py-2">
                        <div className="flex items-center justify-between gap-3 text-xs text-gray-300">
                          <span>{t('presetModal.review.presetReadiness')}</span>
                          <strong className="tabular-nums text-white">
                            {draftAnalysis.preset_readiness_percent}%
                          </strong>
                        </div>
                        <p className="mt-1 text-[11px] text-gray-400">
                          {t('presetModal.review.technicalSettingsSaved', {
                            count: draftAnalysis.technical_settings_count,
                          })}
                        </p>
                      </div>
                      <div className="rounded-lg border border-white/10 bg-black/15 px-3 py-2">
                        <div className="flex items-center justify-between gap-3 text-xs text-gray-300">
                          <span>{t('presetModal.review.catalogReadiness')}</span>
                          <strong className="tabular-nums text-white">
                            {draftAnalysis.catalog_readiness_percent}%
                          </strong>
                        </div>
                        <p className="mt-1 text-[11px] text-gray-400">
                          {draftDecisions.length > 0
                            ? t('presetModal.review.decisionsRemaining', { count: draftDecisions.length })
                            : t('presetModal.review.noDecisionsRemaining')}
                        </p>
                      </div>
                    </div>
                  )}
                  {draftDecisions.length > 0 && (
                    <div className="mt-3 rounded-lg border border-amber-300/15 bg-amber-400/[0.06] px-3 py-2">
                      <p className="text-xs font-medium text-amber-100">
                        {t('presetModal.review.importantDecisions')}
                      </p>
                      <ul className="mt-1 space-y-0.5 text-xs text-gray-300">
                        {draftDecisions.slice(0, 3).map((decision) => (
                          <li key={decision}>• {t(`presetModal.review.decisions.${decision}`)}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {(draftAnalysis?.similar_import_users ?? 0) >= 3 && (
                    <p className="mt-3 text-xs text-cyan-100/80">
                      {t('presetModal.review.similarImports', {
                        count: draftAnalysis?.similar_import_users ?? 0,
                      })}
                    </p>
                  )}
                  {draftReviewFacts.length > 0 && (
                    <div className="mt-3 flex flex-wrap gap-2">
                      {draftReviewFacts.map(({ field, label, suggestion }) => {
                        const evidenceColor = field === 'color_hex' && typeof suggestion.value === 'string'
                          ? normalizeFilamentColor(suggestion.value)
                          : null;

                        return (
                          <span
                            key={field}
                            className={`inline-flex items-center gap-1.5 rounded-lg border bg-black/15 px-2.5 py-1 text-xs ${
                              suggestion.direct
                                ? 'border-cyan-300/20 text-cyan-100'
                                : 'border-amber-300/25 text-amber-100'
                            }`}
                            title={suggestion.direct
                              ? t('presetModal.review.fromOrca')
                              : t('presetModal.review.storedEvidence')}
                          >
                            {evidenceColor && (
                              <span
                                aria-hidden="true"
                                data-testid="draft-color-swatch"
                                className="h-3.5 w-3.5 shrink-0 rounded-full border border-white/35 shadow-sm"
                                style={{ backgroundColor: evidenceColor }}
                              />
                            )}
                            <span>{label}: {String(suggestion.value)}</span>
                          </span>
                        );
                      })}
                      {draftSuggestionCount > 0 && (
                        <span className="rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-xs text-gray-300">
                          {t('presetModal.review.fhSuggestions', { count: draftSuggestionCount })}
                        </span>
                      )}
                    </div>
                  )}
                  {draftMatchChoices.length > 0
                    && !selectedFilamentId
                    && (
                      draftAnalysis?.evidence_kind === 'stored_snapshot'
                      || draftMatchChoices.length > 1
                    ) && (
                    <div className="mt-3">
                      <p className="mb-2 text-xs font-medium text-gray-300">
                        {t('presetModal.review.chooseCatalogMatch')}
                      </p>
                      <div className="grid gap-2 sm:grid-cols-2">
                        {draftMatchChoices.map((match) => (
                          <button
                            key={match.id}
                            type="button"
                            onClick={() => {
                              void filamentsAPI.get(match.id).then(selectExistingFilament);
                            }}
                            className="rounded-lg border border-white/15 bg-black/15 px-3 py-2 text-left transition-colors hover:border-cyan-300/40 hover:bg-cyan-400/10"
                          >
                            <span className="block truncate text-sm font-medium text-white">
                              {match.name}
                            </span>
                            <span className="mt-0.5 block truncate text-xs text-gray-400">
                              {[match.material_type, match.color_name].filter(Boolean).join(' · ')}
                            </span>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                  <p className="mt-2 text-xs text-gray-400">
                    {draftAnalysis?.evidence_kind === 'stored_snapshot'
                      ? t('presetModal.review.storedEvidence')
                      : t('presetModal.review.evidencePreserved')}
                  </p>
                </div>
              </div>
            </div>
          )}
          {/* Отображение филамента при редактировании (только если не черновик) */}
          {preset && editingFilament && !isDraft && !isRelinkingFilament && (
            <div>
              <label className="block text-gray-300 mb-2 text-sm font-medium">{t('presetModal.filament')}</label>
              <FilamentSummaryCard filament={editingFilament} />
              <PresetOrigin sourceId={preset.derived_from_preset_id} className="mt-2" />
              <div className="mt-3 flex flex-wrap items-center gap-3">
                {canOfferColorCopy && (
                  <button
                    type="button"
                    onClick={() => setShowColorCopy(true)}
                    className="flex items-center gap-1.5 text-sm text-purple-200 transition hover:text-white"
                  >
                    <Palette className="h-4 w-4" />
                    {t('presetColorCopy.action')}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => {
                    setIsRelinkingFilament(true);
                    setFormDirty(true);
                    setSelectedFilamentId(null);
                    setSelectedFilament(null);
                    setFilamentSearch('');
                    setShowFilamentDropdown(true);
                    setShowFilamentForm(false);
                    setError(null);
                  }}
                  className="text-sm text-purple-300 transition hover:text-white"
                >
                  {t('presetModal.filamentRelink.action')}
                </button>
                {user?.email_verified && (
                  <button
                    type="button"
                    onClick={() => setCorrectionRequestOpen(true)}
                    className="text-sm text-cyan-300 transition hover:text-white"
                  >
                    {t('createFilament.requestCommonEdit')}
                  </button>
                )}
              </div>
              {!user?.email_verified && (
                <p className="mt-2 text-xs text-gray-400">
                  {t('presetModal.filamentRelink.correctionNeedsEmailVerified')}
                </p>
              )}
            </div>
          )}

          {/* Material Selection (создание, черновик или явная перепривязка) */}
          {(!preset || isDraft || isRelinkingFilament) && (
            <div>
              <label className="block text-gray-300 mb-2 text-sm font-medium">{t('presetModal.filament')} *</label>
              {!showFilamentForm ? (
                // Выбор существующего филамента
                <div className="relative" ref={filamentDropdownRef}>
                  {isRelinkingFilament && (
                    <p className="mb-2 text-xs text-gray-400">
                      {t('presetModal.filamentRelink.description')}
                    </p>
                  )}
                  <div className="flex items-center space-x-2">
                    <input
                      aria-label={t('presetModal.filament')}
                      type="text"
                      value={filamentSearch}
                      onChange={(e) => {
                        setFilamentSearch(e.target.value);
                        setShowFilamentDropdown(true);
                        // Если очищаем поле - сбрасываем выбор
                        if (e.target.value === '') {
                          setSelectedFilamentId(null);
                          setSelectedFilament(null);
                        }
                      }}
                      onFocus={() => setShowFilamentDropdown(true)}
                      placeholder={t('presetModal.filamentSearchPlaceholder')}
                      className="flex-1 px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 placeholder:text-center focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                    />
                    {selectedFilamentId ? (
                      <Check className="w-6 h-6 text-green-400" />
                    ) : (
                      <button
                        type="button"
                        onClick={() => {
                          setShowFilamentForm(true);
                          setDuplicateFilamentSuggestion(null);
                        }}
                        className="px-3 py-3 bg-purple-600 hover:bg-purple-700 rounded-xl transition-all text-white flex items-center gap-2 whitespace-nowrap"
                        title={t('presetModal.createNewFilament')}
                        aria-label={t('presetModal.createNewFilament')}
                      >
                        <Plus className="w-5 h-5" />
                        <span className="text-sm font-medium">{t('presetModal.createNewFilament')}</span>
                      </button>
                    )}
                  </div>
                  {showFilamentDropdown && filamentsData?.items && filamentsData.items.length > 0 && (
                    <div 
                      className="absolute z-10 w-full mt-2 max-h-60 overflow-y-auto bg-white/5 backdrop-blur-sm rounded-xl border border-white/10 shadow-xl"
                      onClick={(e) => e.stopPropagation()}
                    >
                      {filamentsData.items.map((filament: Filament) => (
                        <button
                          key={filament.id}
                          type="button"
                          onClick={() => selectExistingFilament(filament)}
                          className="w-full px-4 py-3 text-left hover:bg-white/10 transition-all text-white border-b border-white/5 last:border-b-0"
                        >
                          <div className="flex items-center justify-between">
                            <div>
                              <div className="font-medium">
                                {filament.brand_name && <span className="text-gray-300">{filament.brand_name} </span>}
                                {filament.name}
                              </div>
                              {filament.color_name && <div className="text-gray-400 text-sm">{filament.color_name}</div>}
                            </div>
                            <span className="text-purple-300 text-sm font-medium">{filament.material_type}</span>
                          </div>
                        </button>
                      ))}
                    </div>
                  )}
                  
                  {/* Сообщение об ошибке загрузки материалов */}
                  {filamentsError && (
                    <div className="mt-2 p-3 bg-red-500/20 border border-red-500/30 rounded-xl text-red-300 text-sm">
                      {t('presetModal.filamentsLoadError')}: {filamentsError instanceof Error ? filamentsError.message : t('presetModal.unknownError')}
                    </div>
                  )}
                  
                  {/* Сообщение если нет материалов */}
                  {brandId && filamentsData && filamentsData.items.length === 0 && !filamentsError && (
                    <div className="mt-2 p-3 bg-yellow-500/20 border border-yellow-500/30 rounded-xl text-yellow-300 text-sm">
                      {t('presetModal.noFilamentsForBrand')}
                    </div>
                  )}
                  
                  {/* Информация о выбранном филаменте */}
                  {selectedFilament && (
                    <div className="mt-4">
                      <FilamentSummaryCard filament={selectedFilament} />
                    </div>
                  )}
                  {isRelinkingFilament && (
                    <div className="mt-3 flex flex-wrap items-center gap-3">
                      <button
                        type="button"
                        onClick={() => {
                          setIsRelinkingFilament(false);
                          setSelectedFilamentId(preset?.filament_id ?? null);
                          setSelectedFilament(editingFilament ?? null);
                          setFilamentSearch('');
                          setShowFilamentDropdown(false);
                          setError(null);
                        }}
                        className="text-sm text-gray-300 transition hover:text-white"
                      >
                        {t('presetModal.filamentRelink.cancel')}
                      </button>
                      {selectedFilamentId && selectedFilamentId !== preset?.filament_id && !relinkPicksColorVariant && (
                        <p className="text-xs text-gray-400">{t('presetModal.filamentRelink.saveHint')}</p>
                      )}
                    </div>
                  )}
                  {relinkPicksColorVariant && (
                    <div className="mt-3 rounded-lg border border-amber-300/25 bg-amber-400/10 px-3 py-2">
                      <p className="text-xs text-amber-100">{t('presetColorCopy.variantLocked')}</p>
                      {canOfferColorCopy && (
                        <button
                          type="button"
                          onClick={() => setShowColorCopy(true)}
                          className="mt-2 flex items-center gap-1.5 text-sm text-purple-200 transition hover:text-white"
                        >
                          <Palette className="h-4 w-4" />
                          {t('presetColorCopy.action')}
                        </button>
                      )}
                    </div>
                  )}
                  {!selectedFilamentId && (
                    <p className="mt-2 text-xs text-gray-400">{t('presetModal.hints.createFilamentIfMissing')}</p>
                  )}
                </div>
              ) : (
                // Форма создания нового материала
                <div className="space-y-4 p-4 bg-white/5 rounded-xl border border-purple-500/30">
                  {!materialOnly && (
                    <div className="flex items-center justify-between mb-4">
                      <h3 className="text-lg font-bold text-white">{t('presetModal.createNewFilament')}</h3>
                      <button
                        type="button"
                        onClick={() => {
                          setShowFilamentForm(false);
                          setDuplicateFilamentSuggestion(null);
                        }}
                        className="text-gray-400 hover:text-white text-sm"
                      >
                        {t('presetModal.cancel')}
                      </button>
                    </div>
                  )}
                  
                  {/* Тип материала и Производитель в одной строке */}
                  <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
                    {/* Тип материала */}
                    <div className="min-w-0 sm:flex-1">
                      <MaterialTypeSelect
                        label={`${t('presetModal.materialType')} *`}
                        value={materialType}
                        options={sortedMaterialTypes.length > 0 ? sortedMaterialTypes : MATERIAL_TYPES}
                        placeholder={t('presetModal.selectMaterialTypePlaceholder')}
                        disabled={materialOnly && !!materialDraft?.requireColor}
                        onChange={(value) => {
                          // Typical density is shown as a hint only; the saved value
                          // belongs to the concrete filament being created.
                          setMaterialType(value);
                        }}
                        onSelect={(value) => {
                          // Стандартные параметры пресета — только при явном выборе типа из списка.
                          void applyDefaultsByMaterialType(value);
                        }}
                      />
                    </div>
                    
                    {/* Поиск производителя */}
                    <div className="relative min-w-0 sm:flex-[2]" ref={brandDropdownRef}>
                      <label className="block text-gray-300 mb-2 text-sm font-medium">{t('presetModal.brand')} *</label>
                      {brandId && currentBrandData ? (
                        // Если передан brandId - показываем как read-only поле
                        <div className="flex items-center space-x-2">
                          <input
                            aria-label={t('presetModal.brand')}
                            type="text"
                            value={currentBrandData.name}
                            disabled
                            className="flex-1 px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 opacity-60 cursor-not-allowed"
                          />
                          <Check className="w-6 h-6 text-green-400" />
                        </div>
                      ) : (
                        // Обычное поле для выбора/создания бренда
                        <>
                          <div className="flex items-center space-x-2">
                            <input
                              type="text"
                              value={brandSearch}
                              onChange={(e) => {
                                setBrandSearch(e.target.value);
                                setSimilarBrands(null);
                                setShowBrandDropdown(true);
                                setSelectedBrandId(null); // Сбрасываем выбор при изменении текста
                              }}
                              onFocus={() => setShowBrandDropdown(true)}
                              disabled={showBrandForm}
                              placeholder={t('presetModal.brandSearchPlaceholder')}
                              className="min-w-0 flex-1 px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 placeholder:text-center focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all disabled:opacity-50"
                            />
                            {!showBrandForm ? (
                              <>
                                {selectedBrandId ? (
                                  <Check className="w-6 h-6 text-green-400" />
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setShowBrandForm(true);
                                      setNewBrandName('');
                                      setNewBrandWebsite('');
                                    }}
                                    className="px-3 py-3 bg-purple-600 hover:bg-purple-700 rounded-xl transition-all text-white flex items-center gap-2 whitespace-nowrap"
                                    title={t('presetModal.newBrandButton')}
                                    aria-label={t('presetModal.newBrandButton')}
                                  >
                                    <Plus className="w-5 h-5" />
                                    <span className="text-sm font-medium">{t('presetModal.newBrandButton')}</span>
                                  </button>
                                )}
                              </>
                            ) : (
                              <button
                                type="button"
                                onClick={() => {
                                  setShowBrandForm(false);
                                  setNewBrandName('');
                                  setNewBrandWebsite('');
                                }}
                                className="px-4 py-3 bg-red-600/50 hover:bg-red-600 rounded-xl transition-all text-white"
                              >
                                {t('presetModal.cancel')}
                              </button>
                            )}
                          </div>
                          {!showBrandForm && !selectedBrandId && (
                            <p className="mt-2 text-xs text-gray-400">{t('presetModal.hints.createBrandIfMissing')}</p>
                          )}
                          {!showBrandForm && showBrandDropdown && brandsData?.items && brandsData.items.length > 0 && (
                            <div 
                              className="absolute z-10 w-full mt-1 max-h-48 overflow-y-auto bg-white/5 backdrop-blur-sm rounded-xl border border-white/10 shadow-xl"
                              onClick={(e) => e.stopPropagation()}
                            >
                              {brandsData.items.map((brand: Brand) => (
                                <button
                                  key={brand.id}
                                  type="button"
                                  onClick={() => {
                                    setSelectedBrandId(brand.id);
                                    setBrandSearch(brand.name);
                                    setShowBrandDropdown(false);
                                  }}
                                  className="w-full px-4 py-2 text-left hover:bg-white/10 transition-all text-white border-b border-white/5 last:border-b-0"
                                >
                                  {brand.name}
                                </button>
                              ))}
                            </div>
                          )}
                          {showBrandForm && (
                            <div className="mt-2 space-y-3">
                              <input
                                type="text"
                                value={newBrandName}
                                onChange={(e) => { setNewBrandName(e.target.value); setSimilarBrands(null); }}
                                placeholder={t('presetModal.newBrandNamePlaceholder')}
                          className="w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 placeholder:text-center focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                        />
                        <input
                          type="text"
                          value={newBrandWebsite}
                          onChange={(e) => { setNewBrandWebsite(e.target.value); }}
                          placeholder={t('presetModal.brandWebsitePlaceholder')}
                          className="w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 placeholder:text-center focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                        />
                      </div>
                    )}
                          {similarBrands && (
                            <div className="mt-2 rounded-lg border border-amber-400/30 bg-amber-500/10 p-3 text-sm">
                              {similarBrands.colorWord && (
                                <div className="mb-2">
                                  <p className="font-medium text-amber-200">
                                    {t('presetModal.brandNameHasColor', { color: similarBrands.colorWord })}
                                  </p>
                                  {similarBrands.nameWithoutColor && (
                                    <button
                                      type="button"
                                      onClick={() => {
                                        setNewBrandName(similarBrands.nameWithoutColor ?? '');
                                        setSimilarBrands(null);
                                      }}
                                      className="mt-2 rounded-lg bg-amber-500/20 px-3 py-1.5 text-amber-50 transition-all hover:bg-amber-500/30"
                                    >
                                      {t('presetModal.useBrandNameWithoutColor', { name: similarBrands.nameWithoutColor })}
                                    </button>
                                  )}
                                </div>
                              )}
                              {similarBrands.candidates.length > 0 && (
                              <p className="font-medium text-amber-200">
                                {t(similarBrands.exact ? 'presetModal.sameBrandTitle' : 'presetModal.similarBrandsTitle')}
                              </p>
                              )}
                              <div className="mt-2 flex flex-wrap gap-2">
                                {similarBrands.candidates.map((candidate) => (
                                  <button
                                    key={candidate.id}
                                    type="button"
                                    onClick={() => {
                                      setSelectedBrandId(candidate.id);
                                      setBrandSearch(candidate.name);
                                      setShowBrandForm(false);
                                      setNewBrandName('');
                                      setNewBrandWebsite('');
                                      setSimilarBrands(null);
                                    }}
                                    className="rounded-lg bg-amber-500/20 px-3 py-1.5 text-amber-50 transition-all hover:bg-amber-500/30"
                                  >
                                    {t(similarBrands.exact ? 'presetModal.useExistingManufacturer' : 'presetModal.useExistingBrand', { name: candidate.name })}
                                  </button>
                                ))}
                              </div>
                              {!similarBrands.exact && (
                                <p className="mt-2 text-xs text-amber-100/70">{t('presetModal.similarBrandsConfirmHint')}</p>
                              )}
                            </div>
                          )}
                        </>
                      )}
                    </div>
                  </div>

                  {/* Название филамента */}
                  <div>
                    <label className="block text-gray-300 mb-2 text-sm font-medium">{t('presetModal.filamentName')} *</label>
                    <input
                      aria-label={t('presetModal.filamentName')}
                      type="text"
                      value={filamentName}
                      onChange={(e) => { setFilamentName(e.target.value); }}
                      disabled={materialOnly && !!materialDraft?.requireColor}
                      placeholder={t('presetModal.filamentNamePlaceholder')}
                      className="w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 placeholder:text-center focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                    />
                    <p className="mt-1.5 text-xs leading-5 text-gray-400">
                      {t('presetModal.filamentNameHint')}
                    </p>
                    {uniqueSimilarFilaments.length > 0 && !materialDraft?.requireColor && (
                      <div className="mt-2 p-3 bg-yellow-500/20 border border-yellow-500/30 rounded-lg text-yellow-300 text-sm">
                        <p className="font-medium mb-1">{t('presetModal.similarFilaments')}:</p>
                        <ul className="max-h-48 overflow-y-auto custom-scrollbar pr-2 space-y-2">
                          {uniqueSimilarFilaments.map((f: Filament) => (
                            <li key={f.id} className="flex items-center justify-between gap-3">
                              <div className="min-w-0">
                                {f.brand_name && <span className="text-gray-300">{f.brand_name} </span>}
                                <span className="break-words">{f.name}</span>
                                {f.color_name && <span className="text-gray-400"> ({f.color_name})</span>}
                              </div>
                              <button
                                type="button"
                                onClick={() => selectExistingFilament(f)}
                                className="shrink-0 px-2 py-1 rounded-md border border-yellow-300/40 bg-yellow-300/10 hover:bg-yellow-300/20 text-yellow-200 text-xs font-medium transition-all"
                              >
                                {t('presetModal.useExistingFilament')}
                              </button>
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>

                  {/* Цвет филамента */}
                  <ColorMaterialSection
                    mode="edit"
                    colorName={filamentColorName}
                    onColorNameChange={setFilamentColorName}
                    colorHex={filamentColorHex}
                    hexPlaceholder={materialOnly ? '#RRGGBB' : undefined}
                    onColorHexChange={(value) => {
                      setFilamentColorHex(value);
                      setDraftHasColorEvidence(true);
                    }}
                    ralCode={filamentRalCode}
                    onRalCodeChange={setFilamentRalCode}
                    visualSettings={
                      showFilamentAdvancedVisual || resolvedFilamentVisualEffects.length > 0 || filamentVisualColorType !== 'single' || filamentVisualFinish !== 'matte' || filamentVisualTransparency
                        ? {
                            color_type: filamentVisualColorType,
                            colors: filamentVisualColors,
                            finish: filamentVisualFinish,
                            filler: resolvedFilamentVisualEffects[0] || 'none',
                            effects: resolvedFilamentVisualEffects,
                            transparency: filamentVisualTransparency,
                            thermochromic_temp_c: filamentVisualColorType === 'thermochromic' ? filamentThermochromicTemp : null,
                          }
                        : undefined
                    }
                    additives={filamentAdditives}
                    previewSize="medium"
                    rightButton={
                      <button
                        type="button"
                        onClick={() => setShowFilamentAdvancedVisual(!showFilamentAdvancedVisual)}
                        className="h-12 px-4 py-2 bg-white/10 border border-white/20 rounded-xl text-gray-300 hover:text-white hover:bg-white/20 transition-all flex items-center gap-2"
                        title={t('presetModal.advancedColorSettings')}
                      >
                        <span className="text-sm font-medium">{t('presetModal.advancedColorSettings')}</span>
                        <span className="text-xs">{showFilamentAdvancedVisual ? '▼' : '▶'}</span>
                      </button>
                    }
                  />
                  {materialDraft?.requireColor && (
                    <p className="mt-1 text-xs text-gray-400">{t('presetModal.colorRequiredForVariant')}</p>
                  )}

                  {/* Расширенные характеристики цвета (collapsible) - меню остается здесь */}
                  {showFilamentAdvancedVisual && (
                    <div className="mt-4 rounded-2xl border border-white/10 bg-white/[0.035] p-3">
                      <div className="grid items-start gap-3 lg:grid-cols-[minmax(18rem,1.15fr)_minmax(0,2fr)]">
                        <div className="space-y-3">
                        {/* Тип цвета */}
                        <div>
                          <div className="grid grid-cols-2 gap-2">
                            {COLOR_TYPE_CODES.map((type) => (
                              <button
                                key={type}
                                type="button"
                                onClick={() => {
                                  setFilamentVisualColorType(type);
                                  const requiredColors = requiredColorCount(type);
                                  setFilamentVisualColors((prevColors) => {
                                    const base = filamentColorHex || prevColors[0] || '#FF0000';
                                    const nextColors = [...prevColors];

                                    if (nextColors.length === 0) {
                                      nextColors.push(base);
                                    }

                                    if (nextColors.length < requiredColors) {
                                      const seed = nextColors[0] || base;
                                      while (nextColors.length < requiredColors) {
                                        nextColors.push(seed);
                                      }
                                    }

                                    nextColors[0] = base;

                                    return nextColors;
                                  });
                                  setOpenColorPickers([]);
                                }}
                                className={`rounded-lg border px-3 py-1.5 text-sm transition-all ${
                                  filamentVisualColorType === type
                                    ? 'bg-purple-600 border-purple-400 text-white'
                                    : 'bg-white/10 border-white/20 text-gray-300 hover:bg-white/20'
                                }`}
                              >
                                {type === 'single' && t('presetModal.colorSingle')}
                                {type === 'two' && t('presetModal.colorTwo')}
                                {type === 'three' && t('presetModal.colorThree')}
                                {type === 'four' && t('presetModal.colorFour')}
                                {type === 'gradient' && t('presetModal.colorGradient')}
                                {type === 'transition' && (
                                  <span title={t('presetModal.colorTransitionHint')}>
                                    {t('presetModal.colorTransition')}
                                  </span>
                                )}
                                {type === 'thermochromic' && (
                                  <span title={t('presetModal.colorThermochromicHint')}>
                                    {t('presetModal.colorThermochromic')}
                                  </span>
                                )}
                              </button>
                            ))}
                          </div>
                        </div>

                        {/* Цвета (до 5) */}
                        <div>
                          <label className="block text-gray-300 mb-2 text-sm font-medium">
                            {t('presetModal.colors')} ({requiredColorCount(filamentVisualColorType)})
                          </label>
                          <div className="grid grid-cols-5 gap-2">
                            {Array.from({ length: requiredColorCount(filamentVisualColorType) }).map((_, idx) => {
                              const currentColor = filamentVisualColors[idx] || '#FF0000';
                              const isPickerOpen = openColorPickers[idx] || false;
                              
                              return (
                                <div key={idx} className="flex flex-col gap-2">
                                  {/* Кнопка с цветным квадратом для открытия HSL пикера */}
                                  <div className="relative">
                                    <button
                                      ref={(element) => {
                                        colorPickerButtonRefs.current[idx] = element;
                                      }}
                                      type="button"
                                      onClick={(e) => {
                                        e.stopPropagation(); // Предотвращаем всплытие события
                                        // Закрываем все другие пикеры перед открытием этого
                                        const newOpenStates = new Array(Math.max(openColorPickers.length, 5)).fill(false);
                                        newOpenStates[idx] = !openColorPickers[idx];
                                        setOpenColorPickers(newOpenStates);
                                      }}
                                      className="w-full h-12 rounded-lg border border-white/20 cursor-pointer hover:opacity-80 transition-opacity relative overflow-hidden"
                                      style={{ backgroundColor: currentColor }}
                                      title={t('presetModal.clickToSelectColor')}
                                    >
                                      <div className="absolute inset-0 flex items-center justify-center text-white text-xs font-medium drop-shadow-lg">
                                        {currentColor}
                                      </div>
                                    </button>
                                    
                                    <FloatingHSLColorPicker
                                      anchorElement={colorPickerButtonRefs.current[idx]}
                                      color={currentColor}
                                      isOpen={isPickerOpen}
                                      onChange={(hex) => {
                                        const newColors = [...filamentVisualColors];
                                        newColors[idx] = hex;
                                        setFilamentVisualColors(newColors);
                                        // Синхронизируем основной цвет, если меняем первый цвет в расширенных настройках
                                        if (idx === 0) {
                                          isInternalColorChangeRef.current = true; // Помечаем как внутреннее изменение
                                          setFilamentColorHex(hex);
                                          setDraftHasColorEvidence(true);
                                        }
                                      }}
                                      onToggle={(isOpen) => {
                                        const newOpenStates = [...openColorPickers];
                                        newOpenStates[idx] = isOpen;
                                        setOpenColorPickers(newOpenStates);
                                      }}
                                    />
                                  </div>
                                  {/* HEX-инпут под значком — дублирует цвет, двусторонняя привязка */}
                                  <input
                                    type="text"
                                    aria-label={`HEX ${idx + 1}`}
                                    value={currentColor}
                                    onChange={(e) => {
                                      const hex = e.target.value;
                                      const newColors = [...filamentVisualColors];
                                      newColors[idx] = hex;
                                      setFilamentVisualColors(newColors);
                                      if (idx === 0) {
                                        isInternalColorChangeRef.current = true;
                                        setFilamentColorHex(hex);
                                        setDraftHasColorEvidence(true);
                                      }
                                    }}
                                    placeholder="#FF0000"
                                    className="w-full px-2 py-1 bg-white/10 border border-white/20 rounded-lg text-white text-xs text-center font-mono placeholder-gray-500 focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                                  />
                                </div>
                              );
                            })}
                          </div>
                        </div>

                        {/* Финиш */}
                        <div>
                          <label className="block text-gray-300 mb-2 text-sm font-medium">{t('presetModal.surfaceType')}</label>
                          <div className="inline-grid grid-cols-2 gap-1 rounded-xl border border-white/10 bg-black/15 p-1">
                            {FINISH_CODES.map((finish) => (
                              <button
                                key={finish}
                                type="button"
                                onClick={() => setFilamentVisualFinish(finish)}
                                className={`min-w-24 rounded-lg border px-3 py-1.5 text-sm transition-all ${
                                  filamentVisualFinish === finish
                                    ? 'bg-purple-600 border-purple-400 text-white'
                                    : 'bg-white/10 border-white/20 text-gray-300 hover:bg-white/20'
                                }`}
                              >
                                {t(`presetModal.${finish}`)}
                              </button>
                            ))}
                          </div>
                        </div>
                        </div>

                        <div className="min-w-0 space-y-3">

                        {/* Прозрачность */}
                        <label className="flex cursor-pointer items-center justify-between gap-4 rounded-xl border border-white/10 bg-black/10 px-3 py-2 text-sm font-medium text-gray-200 transition-colors hover:bg-white/[0.06]">
                          <span>{t('presetModal.transparentMaterial')}</span>
                          <input
                            type="checkbox"
                            checked={filamentVisualTransparency}
                            onChange={(e) => { setFilamentVisualTransparency(e.target.checked); }}
                            className="peer sr-only"
                          />
                          <span className="relative h-6 w-11 shrink-0 rounded-full border border-white/15 bg-white/10 transition-colors after:absolute after:left-0.5 after:top-0.5 after:h-[18px] after:w-[18px] after:rounded-full after:bg-gray-300 after:shadow-sm after:transition-transform peer-checked:border-cyan-300/40 peer-checked:bg-cyan-400/25 peer-checked:after:translate-x-5 peer-checked:after:bg-cyan-100 peer-focus-visible:ring-2 peer-focus-visible:ring-cyan-300/60" />
                        </label>

                        {filamentVisualColorType === 'thermochromic' && (
                          <ThermochromicTempField
                            value={filamentThermochromicTemp}
                            onChange={setFilamentThermochromicTemp}
                          />
                        )}

                        <FilamentFeaturesEditor
                          effects={filamentVisualEffects}
                          onEffectsChange={setFilamentVisualEffects}
                          additives={filamentAdditives}
                          onAdditivesChange={setFilamentAdditives}
                          propertyClaims={filamentPropertyClaims}
                          onPropertyClaimsChange={setFilamentPropertyClaims}
                          allowCustom={canOfferOfficial}
                          compact
                        />
                        </div>
                      </div>
                    </div>
                  )}

                  {/* Физические характеристики */}
                  <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                    <Dropdown
                      label={`${t('presetModal.diameter')} *`}
                      value={filamentDiameter}
                      options={DIAMETER_OPTIONS.map(d => ({ value: d, label: `${d} mm` }))}
                      onChange={(val) => setFilamentDiameter(String(val))}
                      disabled={materialOnly && !!materialDraft?.requireColor}
                      placeholder={t('presetModal.selectDiameter')}
                    />
                    <DensityField
                      value={filamentDensity}
                      onChange={setFilamentDensity}
                      typical={typicalValues}
                      locked={!canManageTechnicalFacts}
                      label={t('presetModal.density')}
                    />
                  </div>

                  {canManageTechnicalFacts && (
                    <FilamentHandlingEditor
                      value={filamentHandling}
                      onChange={setFilamentHandling}
                      compact
                    />
                  )}

                  {/* Ценовые характеристики - только для производителей */}
                  {canOfferOfficial && (
                    <div className="grid grid-cols-2 gap-4">
                      <div>
                        <div className="flex items-center justify-between mb-2 gap-2">
                          <label className="text-gray-300 text-sm font-medium">
                            {t(
                              filamentPriceUnit === 'per_spool'
                                ? 'presetModal.pricePerSpool'
                                : 'presetModal.pricePerKg',
                              { currency: filamentPriceCurrency },
                            )}
                          </label>
                          <div className="flex rounded-lg overflow-hidden border border-white/20 text-[11px] shrink-0">
                            <button type="button" onClick={() => setFilamentPriceUnit('per_kg')} className={`px-2 py-0.5 transition-all ${filamentPriceUnit === 'per_kg' ? 'bg-purple-600 text-white' : 'text-gray-400 hover:text-white'}`}>{t('presetModal.perKgShort')}</button>
                            <button type="button" onClick={() => setFilamentPriceUnit('per_spool')} className={`px-2 py-0.5 transition-all ${filamentPriceUnit === 'per_spool' ? 'bg-purple-600 text-white' : 'text-gray-400 hover:text-white'}`}>{t('presetModal.perSpoolShort')}</button>
                          </div>
                        </div>
                        <input
                          aria-label={t(
                              filamentPriceUnit === 'per_spool'
                                ? 'presetModal.pricePerSpool'
                                : 'presetModal.pricePerKg',
                              { currency: filamentPriceCurrency },
                            )}
                          type="number"
                          value={filamentPricePerKg}
                          onChange={(e) => { setFilamentPricePerKg(e.target.value === '' ? '' : Number(e.target.value)); }}
                          placeholder={t('presetModal.placeholders.examplePrice')}
                          min={0}
                          step="10"
                          className="w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 placeholder:text-center focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                        />
                      </div>
                      <div>
                        <label className="block text-gray-300 mb-2 text-sm font-medium">{t('presetModal.spoolWeight')}</label>
                        <input
                          aria-label={t('presetModal.spoolWeight')}
                          type="number"
                          value={filamentSpoolWeight}
                          onChange={(e) => { setFilamentSpoolWeight(e.target.value === '' ? '' : Number(e.target.value)); }}
                          placeholder={t('presetModal.placeholders.exampleWeight')}
                          min={0}
                          step="50"
                          className="w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 placeholder:text-center focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                        />
                      </div>
                    </div>
                  )}

                  {/* Рекомендованный вендором диапазон температур (спека материала) */}
                  <RecommendedTempsField value={filamentRecTemps} onChange={setFilamentRecTemps} />

                  <NozzleHardnessField
                    value={filamentNozzleHrc}
                    onChange={setFilamentNozzleHrc}
                    filler={resolvedFilamentVisualEffects[0] || 'none'}
                    effects={resolvedFilamentVisualEffects}
                    additives={filamentAdditives}
                    materialType={materialType}
                  />

                  {/* Описание филамента */}
                  <div>
                    <label className="block text-gray-300 mb-2 text-sm font-medium">{t('presetModal.filamentDescription')}</label>
                    <textarea
                      aria-label={t('presetModal.filamentDescription')}
                      value={filamentDescription}
                      onChange={(e) => { setFilamentDescription(e.target.value); }}
                      rows={3}
                      placeholder={t('presetModal.filamentDescriptionPlaceholder')}
                      className="w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 placeholder:text-center focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all resize-none"
                    />
                  </div>
                </div>
              )}
            </div>
          )}

          {!materialOnly && (
          <>
          {/* Name and Printers */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="block text-gray-300 mb-2 text-sm font-medium">{t('presetModal.presetName')} *</label>
              <input
                aria-label={t('presetModal.presetName')}
                type="text"
                value={name}
                onChange={(e) => { setName(e.target.value); }}
                required
                className={`w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 placeholder:text-center focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                placeholder={t('presetModal.presetNamePlaceholder')}
              />
            </div>
            <div>
              <label className="block text-gray-300 mb-2 text-sm font-medium">{t('presetModal.printers')}</label>
          <Dropdown
            label=""
            value=""
            options={
              printersData?.items
                .filter((p) => !selectedPrinterIds.includes(p.id))
                .map((printer: Printer) => ({
                  value: printer.id,
                  label: printerCatalogLabel(printer),
                })) || []
            }
            onChange={(val) => {
              if (val && typeof val === 'number' && !selectedPrinterIds.includes(val)) {
                const selectedPrinter =
                  printersData?.items.find((p) => p.id === val) || printersCache[val];
                if (selectedPrinter) {
                  setPrintersCache((prev) => ({ ...prev, [selectedPrinter.id]: selectedPrinter }));
                }
                setSelectedPrinterIds([...selectedPrinterIds, val]);
                setPrinterSearch('');
              }
            }}
            placeholder={t('presetModal.addPrinter')}
            filterable
            filterValue={printerSearch}
            onFilterChange={setPrinterSearch}
            emptyMessage={t('presetModal.printerNotFound')}
          />
              <p className="mt-1 text-xs leading-4 text-gray-400">{t('presetModal.printersHint')}</p>
          {selectedPrinterIds.length > 0 && (
            <div className="mt-2 flex flex-wrap items-center gap-2">
              {selectedPrinterIds.slice(0, 3).map((printerId) => {
                const printer =
                  printersCache[printerId] ||
                  printersData?.items.find((p) => p.id === printerId);
                if (!printer) {
                  return null;
                }
                return (
                  <span
                    key={printerId}
                    className="px-3 py-1.5 bg-purple-600/30 text-white rounded-lg text-sm flex items-center gap-2 border border-purple-500/30"
                  >
                    {printer.name}
                    <button
                      aria-label={t('common.remove')}
                      type="button"
                      onClick={() => setSelectedPrinterIds(selectedPrinterIds.filter((id) => id !== printerId))}
                      className="hover:text-red-400 transition-colors"
                    >
                      <X className="w-4 h-4" />
                    </button>
                  </span>
                );
              })}
              {selectedPrinterIds.length > 3 && (
                <span className="px-3 py-1.5 bg-white/10 text-gray-300 rounded-lg text-sm border border-white/20">
                  + {t('presetModal.moreCount', { count: selectedPrinterIds.length - 3 })}
                </span>
              )}
            </div>
          )}
              {printerSearch && printersData?.items.length === 0 && (
                <p className="text-gray-400 text-xs mt-2">{t('presetModal.printersNotFoundInDb')}</p>
              )}
            </div>
          </div>

          {/* Description */}
          <div>
            <label className="block text-gray-300 mb-2 text-sm font-medium">{t('presetModal.description')}</label>
            <textarea
              aria-label={t('presetModal.description')}
              value={description}
              onChange={(e) => { setDescription(e.target.value); }}
              rows={3}
              className="w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all resize-none"
              placeholder={t('presetModal.descriptionPlaceholder')}
            />
          </div>

          {officialContext && (
            <div className="flex items-center space-x-2 p-3 bg-green-500/20 border border-green-500/30 rounded-xl">
              <CheckCircle className="w-5 h-5 text-green-400" />
              <span className="text-green-300 text-sm">
                {createFromPreset
                  ? t('presetModal.officialPresetCopyInfo')
                  : t('presetModal.officialPresetInfo')}
              </span>
            </div>
          )}

          {/* Основные настройки */}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
            <div>
              <label className="block text-gray-300 mb-2 text-sm font-medium">
                {t('presetModal.nozzleTemp')} *
              </label>
              <input
                aria-label={t('presetModal.nozzleTemp')}
                type="number"
                value={extruderTemp}
                onChange={(e) => { setExtruderTemp(Number(e.target.value)); }}
                required
                min={150}
                max={ORCA_MAX_NOZZLE_TEMPERATURE}
                step="1"
                className="w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
              />
              {selectedFilament && (selectedFilament.recommended_nozzle_temp_min != null || selectedFilament.recommended_nozzle_temp_max != null) && (
                <p className="mt-1 text-xs text-gray-400">
                  {t('presetModal.vendorRecommended')}: {formatTempRange(selectedFilament.recommended_nozzle_temp_min, selectedFilament.recommended_nozzle_temp_max)} °C
                </p>
              )}
            </div>
            <div>
              <label className="block text-gray-300 mb-2 text-sm font-medium">
                {t('presetModal.bedTemp')} *
              </label>
              <input
                aria-label={t('presetModal.bedTemp')}
                type="number"
                value={bedTemp}
                onChange={(e) => {
                  const value = Number(e.target.value);
                  setBedTemp(value);
                  setBedTempEdited(true);
                  setPlateTemps((prev) => ({
                    ...prev,
                    ...Object.fromEntries(
                      plateKeys.filter((key) => BED_TEMP_PLATE_KEYS.has(key)).map((key) => [key, value]),
                    ),
                  }));
                }}
                required
                min={0}
                max={ORCA_MAX_BED_TEMPERATURE}
                step="1"
                className="w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
              />
              {selectedFilament && (selectedFilament.recommended_bed_temp_min != null || selectedFilament.recommended_bed_temp_max != null) && (
                <p className="mt-1 text-xs text-gray-400">
                  {t('presetModal.vendorRecommended')}: {formatTempRange(selectedFilament.recommended_bed_temp_min, selectedFilament.recommended_bed_temp_max)} °C
                </p>
              )}
            </div>
            <div>
              <label className="block text-gray-300 mb-2 text-sm font-medium">{t('presetModal.flowRate')} <InfoHint text={t('paramHints.flow')} /></label>
              <input
                aria-label={t('presetModal.flowRate')}
                type="number"
                value={flowRate}
                onChange={(e) => { setFlowRate(e.target.value === '' ? '' : Number(e.target.value)); }}
                placeholder={t('presetModal.inheritedPlaceholder')}
                min={0.1}
                max={200}
                step="any"
                className="w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
              />
            </div>
            <div>
              <label className="block text-gray-300 mb-2 text-sm font-medium">{t('presetModal.fanSpeed')} <InfoHint text={t('paramHints.fanSpeed')} /></label>
              <input
                aria-label={t('presetModal.fanSpeed')}
                type="number"
                value={fanSpeed}
                onChange={(e) => {
                  const value = e.target.value === '' ? '' : Number(e.target.value);
                  setFanSpeed(value);
                  setFanMinSpeed(value);
                }}
                placeholder={t('presetModal.inheritedPlaceholder')}
                min={0}
                max={100}
                step="1"
                className="w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
              />
            </div>
          </div>

          {/* OrcaSlicer Settings Tabs (как в OrcaSlicer) */}
          <div className="mt-6">
            <div className="flex items-center justify-between mb-4 gap-3 flex-wrap">
              <h3 className="text-lg font-semibold text-white">{t('presetModal.detailedSettings')}</h3>
              {/* Уровень сложности (Simple/Advanced/Expert) — как в OrcaSlicer, выбор сохраняется */}
              <SettingModeSelector mode={settingMode} onChange={setSettingMode} />
            </div>

            {!orcaSchema ? <Loader2 className="h-5 w-5 animate-spin text-gray-400" /> : (<>
            {/* Вкладки */}
            <div className="flex flex-wrap gap-2 mb-4 border-b border-white/20">
              <button
                type="button"
                onClick={() => setActiveTab('profile')}
                className={`px-4 py-2 text-sm font-medium rounded-t-lg transition-all ${
                  activeTab === 'profile'
                    ? 'bg-white/10 text-white border-b-2 border-purple-500'
                    : 'text-gray-400 hover:text-white hover:bg-white/5'
                }`}
              >
                {orcaPage('Filament')}
              </button>
              <button
                type="button"
                onClick={() => setActiveTab('cooling')}
                className={`px-4 py-2 text-sm font-medium rounded-t-lg transition-all ${
                  activeTab === 'cooling'
                    ? 'bg-white/10 text-white border-b-2 border-purple-500'
                    : 'text-gray-400 hover:text-white hover:bg-white/5'
                }`}
              >
                {orcaPage('Cooling')}
              </button>
              <button
                type="button"
                onClick={() => setActiveTab('override')}
                className={`px-4 py-2 text-sm font-medium rounded-t-lg transition-all ${
                  activeTab === 'override'
                    ? 'bg-white/10 text-white border-b-2 border-purple-500'
                    : 'text-gray-400 hover:text-white hover:bg-white/5'
                }`}
              >
                {orcaPage('Setting Overrides')}
              </button>
              {isVisibleAtMode('advanced', settingMode) && (
              <button
                type="button"
                onClick={() => setActiveTab('advanced')}
                className={`px-4 py-2 text-sm font-medium rounded-t-lg transition-all ${
                  activeTab === 'advanced'
                    ? 'bg-white/10 text-white border-b-2 border-purple-500'
                    : 'text-gray-400 hover:text-white hover:bg-white/5'
                }`}
              >
                {orcaPage('Advanced')}
              </button>
              )}
              {isVisibleAtMode('advanced', settingMode) && (
              <button
                type="button"
                onClick={() => setActiveTab('extruder')}
                className={`px-4 py-2 text-sm font-medium rounded-t-lg transition-all ${
                  activeTab === 'extruder'
                    ? 'bg-white/10 text-white border-b-2 border-purple-500'
                    : 'text-gray-400 hover:text-white hover:bg-white/5'
                }`}
              >
                {orcaPage('Multimaterial')}
              </button>
              )}
              <button
                type="button"
                onClick={() => setActiveTab('notes')}
                className={`px-4 py-2 text-sm font-medium rounded-t-lg transition-all ${
                  activeTab === 'notes'
                    ? 'bg-white/10 text-white border-b-2 border-purple-500'
                    : 'text-gray-400 hover:text-white hover:bg-white/5'
                }`}
              >
                {orcaPage('Notes')}
              </button>
            </div>

            {/* Содержимое вкладок */}
            <div className="p-4 bg-white/5 rounded-xl border border-white/10">
              {activeTab === 'profile' && (
              <div className="space-y-6">
                {/* Общая информация */}
                <div>
                  <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{orcaGroup('Filament', 'Basic information')}</h4>
                  
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    {/* Тип материала - показываем информацию о типе из данных филамента */}
                    {((preset && editingFilament) || selectedFilament) && (
                      <div>
                        <label className="block text-gray-300 mb-1 text-sm">{orcaText('filament_type').label}</label>
                        <div className="px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white text-sm">
                          {(preset && editingFilament) ? editingFilament.material_type : selectedFilament?.material_type || t('presetModal.notSelected')}
                        </div>
                        <p className="text-xs text-gray-500 mt-1">{t('presetModal.fromFilamentData')}</p>
                      </div>
                    )}

                    {/* Производитель - показываем информацию о производителе из данных филамента */}
                    {((preset && editingFilament) || selectedFilament) && (
                      <div>
                        <label className="block text-gray-300 mb-1 text-sm">{orcaText('filament_vendor').label}</label>
                        <div className="px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white text-sm">
                          {(preset && editingFilament) ? editingFilament.brand_name : selectedFilament?.brand_name || t('presetModal.notSelected')}
                        </div>
                        <p className="text-xs text-gray-500 mt-1">{t('presetModal.fromFilamentData')}</p>
                      </div>
                    )}

                    {/* Растворимый материал */}
                    <div className={`flex items-center space-x-3 ${showAtMode('filament_soluble') ? '' : 'hidden'}`}>
                      <input
                        type="checkbox"
                        id="filamentSoluble"
                        checked={filamentSoluble}
                        onChange={(e) => { setFilamentSoluble(e.target.checked); }}
                        className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                      />
                      <label htmlFor="filamentSoluble" className="text-gray-300 text-sm">
                        {orcaText('filament_soluble').label}
                      </label>
                      {orcaKeyHint('filament_soluble')}
                    </div>

                    {/* Поддержка */}
                    <div className={`flex items-center space-x-3 ${showAtMode('filament_is_support') ? '' : 'hidden'}`}>
                      <input
                        type="checkbox"
                        id="filamentIsSupport"
                        checked={filamentIsSupport}
                        onChange={(e) => { setFilamentIsSupport(e.target.checked); }}
                        className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                      />
                      <label htmlFor="filamentIsSupport" className="text-gray-300 text-sm">
                        {orcaText('filament_is_support').label}
                      </label>
                      {orcaKeyHint('filament_is_support')}
                    </div>

                    {/* Группа адгезивности */}
                    <div className={showAtMode('filament_adhesiveness_category') ? '' : 'hidden'}>
                      <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_adhesiveness_category')}</label>
                      <input
                        aria-label={orcaText('filament_adhesiveness_category').label}
                        type="number"
                        value={filamentAdhesivenessCategory}
                        onChange={(e) => { setFilamentAdhesivenessCategory(e.target.value === '' ? '' : Number(e.target.value)); }}
                        min={0}
                        step="1"
                        placeholder="0"
                        className="w-full px-3 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                      />
                    </div>

                    {/* Filament ramming length */}
                    <div className={showAtMode('filament_change_length') ? '' : 'hidden'}>
                      <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_change_length')}</label>
                      <div className="relative">
                        <input
                          aria-label={orcaText('filament_change_length').label}
                          type="number"
                          value={filamentChangeLength}
                          onChange={(e) => { setFilamentChangeLength(e.target.value === '' ? '' : Number(e.target.value)); }}
                          min={0}
                          step="0.1"
                          placeholder="0"
                          className="w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                        />
                        <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_change_length')}</span>
                      </div>
                    </div>

                    {/* Цвет по умолчанию - показываем только если редактируем существующий пресет и есть цвет в филаменте */}
                    {preset && colourFilament && colourFilament.color_hex && (
                      <div>
                        <label className="block text-gray-300 mb-1 text-sm">{orcaText('default_filament_colour').label}</label>
                        <div className="flex items-center space-x-3">
                          <div
                            className="w-10 h-10 rounded-lg border-2 border-white/30 shadow-md flex-shrink-0"
                            style={{ backgroundColor: shownFilamentColour || '#000000' }}
                          />
                          <input
                            aria-label={orcaText('default_filament_colour').label}
                            type="text"
                            value={shownFilamentColour}
                            readOnly
                            disabled
                            placeholder={colourFilament.color_hex || '#000000'}
                            className="flex-1 px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-gray-400 text-sm cursor-not-allowed"
                          />
                        </div>
                        <p className="text-xs text-gray-500 mt-1">
                          {t('presetModal.usedFromFilament')}: {colourFilament.color_name || t('presetModal.noName')}
                        </p>
                        {canOfferColorCopy && !isRelinkingFilament && (
                          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
                            <p className="text-xs text-gray-400">{t('presetColorCopy.colorFromMaterial')}</p>
                            <button
                              type="button"
                              onClick={() => setShowColorCopy(true)}
                              className="flex items-center gap-1.5 text-xs text-purple-200 transition hover:text-white"
                            >
                              <Palette className="h-3.5 w-3.5" />
                              {t('presetColorCopy.action')}
                            </button>
                          </div>
                        )}
                      </div>
                    )}
                    
                    {/* При создании нового филамента - цвет задаётся в форме создания филамента выше */}
                    {!preset && showFilamentForm && (
                      <div>
                        <label className="block text-gray-300 mb-1 text-sm">{orcaText('default_filament_colour').label}</label>
                        <div className="flex items-center space-x-3">
                          <div
                            className="w-10 h-10 rounded-lg border-2 border-white/30 shadow-md flex-shrink-0"
                            style={{ backgroundColor: defaultFilamentColour || filamentColorHex || '#000000' }}
                          />
                          <input
                            aria-label={orcaText('default_filament_colour').label}
                            type="text"
                            value={defaultFilamentColour || filamentColorHex || ''}
                            readOnly
                            disabled
                            placeholder={filamentColorHex || '#000000'}
                            className="flex-1 px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-gray-400 text-sm cursor-not-allowed"
                          />
                        </div>
                        <p className="text-xs text-gray-500 mt-1">
                          {t('presetModal.syncWithFilamentColor')}
                        </p>
                      </div>
                    )}
                    
                    {/* При выборе существующего филамента - показываем только информацию */}
                    {!preset && !showFilamentForm && selectedFilament && selectedFilament.color_hex && (
                      <div>
                        <label className="block text-gray-300 mb-1 text-sm">{orcaText('default_filament_colour').label}</label>
                        <div className="flex items-center space-x-3">
                          <div
                            className="w-10 h-10 rounded-lg border-2 border-white/30 shadow-md flex-shrink-0"
                            style={{ backgroundColor: selectedFilament.color_hex }}
                          />
                          <input
                            aria-label={orcaText('default_filament_colour').label}
                            type="text"
                            value={defaultFilamentColour || selectedFilament.color_hex || ''}
                            readOnly
                            disabled
                            placeholder={selectedFilament.color_hex || '#000000'}
                            className="flex-1 px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-gray-400 text-sm cursor-not-allowed"
                          />
                        </div>
                        <p className="text-xs text-gray-500 mt-1">
                          {t('presetModal.fromFilamentData')}: {selectedFilament.color_name || t('presetModal.noName')}
                        </p>
                      </div>
                    )}

                    {/* Компенсация усадки по XY */}
                    <div className={showAtMode('filament_shrink') ? '' : 'hidden'}>
                      <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_shrink')}</label>
                      <div className="relative">
                        <input
                          aria-label={orcaText('filament_shrink').label}
                          type="text"
                          value={filamentShrink || ''}
                          onChange={(e) => { setFilamentShrink(e.target.value); }}
                          placeholder="99.8"
                          className="w-full pl-3 pr-8 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                        />
                        <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_shrink')}</span>
                      </div>
                    </div>

                    {/* Компенсация усадки по Z */}
                    <div className={showAtMode('filament_shrinkage_compensation_z') ? '' : 'hidden'}>
                      <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_shrinkage_compensation_z')}</label>
                      <div className="relative">
                        <input
                          aria-label={orcaText('filament_shrinkage_compensation_z').label}
                          type="text"
                          value={filamentShrinkageCompensationZ || ''}
                          onChange={(e) => { setFilamentShrinkageCompensationZ(e.target.value); }}
                          placeholder="100"
                          className="w-full pl-3 pr-8 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                        />
                        <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_shrinkage_compensation_z')}</span>
                      </div>
                    </div>

                    {/* Температура размягчения */}
                    <div>
                      <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('temperature_vitrification')}</label>
                      <div className="relative">
                        <input
                          aria-label={orcaText('temperature_vitrification').label}
                          type="number"
                          value={softeningTemperature !== '' ? softeningTemperature : ''}
                          onChange={(e) => { setSofteningTemperature(e.target.value === '' ? '' : Number(e.target.value)); }}
                          min={0}
                          max={255}
                          step="1"
                          placeholder="110"
                          className="w-full pl-3 pr-10 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                        />
                        <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('temperature_vitrification')}</span>
                      </div>
                    </div>

                    {/* Температура ожидания */}
                    <div>
                      <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('idle_temperature')}</label>
                      <div className="relative">
                        <input
                          aria-label={orcaText('idle_temperature').label}
                          type="number"
                          value={idleTemperature !== '' ? idleTemperature : ''}
                          onChange={(e) => { setIdleTemperature(e.target.value === '' ? '' : Number(e.target.value)); }}
                          min={0}
                          max={255}
                          step="1"
                          placeholder="0"
                          className="w-full pl-3 pr-10 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                        />
                        <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('idle_temperature')}</span>
                      </div>
                    </div>

                    {orcaSchema && showAtMode('filament_diameter') && (
                      <Dropdown
                        label={schemaOptionText(orcaSchema, 'filament_diameter', lang).label}
                        labelClassName="block text-gray-300 mb-1 text-sm"
                        value={orcaExtraFields.filament_diameter || (cardDiameter == null ? '' : String(cardDiameter))}
                        options={[
                          ...new Set([
                            ...DIAMETER_OPTIONS,
                            orcaExtraFields.filament_diameter,
                            cardDiameter == null ? '' : String(cardDiameter),
                          ].filter(Boolean)),
                        ].map((d) => ({ value: d, label: `${d} mm` }))}
                        onChange={(val) => setOrcaExtraFields((prev) => ({ ...prev, filament_diameter: String(val) }))}
                        placeholder={t('presetModal.selectDiameter')}
                      />
                    )}
                    {cardDensity != null ? (
                      <div>
                        {orcaExtraField('filament_density', cardDensity, null, !manualDensity)}
                        {showAtMode('filament_density') && (
                          <label className="mt-2 flex items-center gap-2 text-sm text-gray-300">
                            <input
                              type="checkbox"
                              checked={manualDensity}
                              onChange={(e) => {
                                const checked = e.target.checked;
                                setManualDensity(checked);
                                if (checked && !orcaExtraFields.filament_density) {
                                  setOrcaExtraFields((prev) => ({ ...prev, filament_density: String(cardDensity) }));
                                }
                              }}
                              className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                            />
                            {t('presetModal.setManually')}
                          </label>
                        )}
                      </div>
                    ) : orcaExtraField('filament_density', null, typicalValues?.density)}
                    {showAtMode('required_nozzle_HRC') && (
                      <NozzleHardnessField
                        value={orcaExtraFields.required_nozzle_HRC
                          ? Number(orcaExtraFields.required_nozzle_HRC)
                          : cardNozzleHrc}
                        onChange={(value) => setOrcaExtraFields((prev) => ({
                          ...prev,
                          required_nozzle_HRC: value == null ? '' : String(value),
                        }))}
                        materialType={cardFilament?.material_type ?? materialType}
                        compact
                      />
                    )}
                  </div>
                </div>

                {/* Рекомендуемая температура сопла */}
                <div className={showAtMode('nozzle_temperature_range_low', 'nozzle_temperature_range_high') ? '' : 'hidden'}>
                  <h4 className="text-sm font-semibold text-white mb-3">{orcaRowText('nozzle_temperature_range_low').label}</h4>
                  <div className="grid grid-cols-2 gap-3">
                      <div>
                        <label className="block text-gray-400 mb-1 text-xs">{orcaText('nozzle_temperature_range_low').label} ({orcaUnit('nozzle_temperature_range_low')})</label>
                        <input
                          aria-label={orcaText('nozzle_temperature_range_low').label}
                          type="number"
                          value={tempRangeLow !== '' ? tempRangeLow : (cardNozzleRangeMin ?? '')}
                          onChange={(e) => { setTempRangeLow(e.target.value === '' ? '' : Number(e.target.value)); }}
                          min={150}
                          max={ORCA_MAX_NOZZLE_TEMPERATURE}
                          step="1"
                          placeholder="220"
                          className="w-full px-3 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                        />
                      </div>
                      <div>
                        <label className="block text-gray-400 mb-1 text-xs">{orcaText('nozzle_temperature_range_high').label} ({orcaUnit('nozzle_temperature_range_high')})</label>
                        <input
                          aria-label={orcaText('nozzle_temperature_range_high').label}
                          type="number"
                          value={tempRangeHigh !== '' ? tempRangeHigh : (cardNozzleRangeMax ?? '')}
                          onChange={(e) => { setTempRangeHigh(e.target.value === '' ? '' : Number(e.target.value)); }}
                          min={150}
                          max={ORCA_MAX_NOZZLE_TEMPERATURE}
                          step="1"
                          placeholder="260"
                          className="w-full px-3 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                        />
                      </div>
                    </div>
                  </div>

                {/* Коэффициент потока и Pressure Advance */}
                <div className={showAtMode('filament_flow_ratio', 'enable_pressure_advance', 'pressure_advance', 'adaptive_pressure_advance', 'adaptive_pressure_advance_overhangs', 'adaptive_pressure_advance_bridges', 'adaptive_pressure_advance_model') ? '' : 'hidden'}>
                  <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{orcaGroup('Filament', 'Flow ratio and Pressure Advance')}</h4>
                  
                  <div className="space-y-4">
                    {/* Коэф. потока модели */}
                    <div className={showAtMode('filament_flow_ratio') ? '' : 'hidden'}>
                      <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_flow_ratio')}</label>
                      <input
                        aria-label={orcaText('filament_flow_ratio').label}
                        type="number"
                        value={flowRate === '' ? '' : parseFloat((flowRate / 100).toFixed(6))}
                        onChange={(e) => { setFlowRate(e.target.value === '' ? '' : parseFloat((Number(e.target.value) * 100).toFixed(6))); }}
                        min={0.001}
                        max={2}
                        step="any"
                        placeholder="0.95"
                        className={`w-full px-3 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                      />
                    </div>

                    {/* Включить Pressure advance */}
                    <div className={`flex items-center space-x-3 ${showAtMode('enable_pressure_advance') ? '' : 'hidden'}`}>
                      <input
                        type="checkbox"
                        id="enablePA"
                        checked={enablePressureAdvance}
                        onChange={(e) => { setEnablePressureAdvance(e.target.checked); }}
                        className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                      />
                      <label htmlFor="enablePA" className="text-gray-300 text-sm">
                        {orcaText('enable_pressure_advance').label}
                      </label>
                      {orcaKeyHint('enable_pressure_advance')}
                    </div>

                    {/* Коэф. Pressure advance */}
                    {enablePressureAdvance && showAtMode('pressure_advance') && (
                      <div>
                        <label className="block text-gray-300 mb-1 text-sm">{orcaText('pressure_advance').label}</label>
                        <input
                          aria-label={orcaText('pressure_advance').label}
                          type="number"
                          value={pressureAdvance}
                          onChange={(e) => { setPressureAdvance(e.target.value === '' ? '' : Number(e.target.value)); }}
                          min={0}
                          max={1}
                          step="0.001"
                          placeholder="0.038"
                          className={`w-full px-3 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                        />
                      </div>
                    )}

                    {/* Включить адаптивное Pressure advance (beta) */}
                    <div className={`flex items-center space-x-3 ${showAtMode('adaptive_pressure_advance') ? '' : 'hidden'}`}>
                      <input
                        type="checkbox"
                        id="adaptivePA"
                        checked={adaptivePressureAdvance}
                        onChange={(e) => { setAdaptivePressureAdvance(e.target.checked); }}
                        className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                      />
                      <label htmlFor="adaptivePA" className="text-gray-300 text-sm">
                        {orcaText('adaptive_pressure_advance').label}
                      </label>
                      {orcaKeyHint('adaptive_pressure_advance')}
                    </div>

                    {/* Включить адаптивное Pressure advance на нависаниях (beta) */}
                    <div className={`flex items-center space-x-3 ${showAtMode('adaptive_pressure_advance_overhangs') ? '' : 'hidden'}`}>
                      <input
                        type="checkbox"
                        id="adaptivePAOverhangs"
                        checked={adaptivePAOverhangs}
                        onChange={(e) => { setAdaptivePAOverhangs(e.target.checked); }}
                        className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                      />
                      <label htmlFor="adaptivePAOverhangs" className="text-gray-300 text-sm">
                        {orcaText('adaptive_pressure_advance_overhangs').label}
                      </label>
                      {orcaKeyHint('adaptive_pressure_advance_overhangs')}
                    </div>

                    {/* Коэф. Pressure advance для мостов */}
                    {adaptivePressureAdvance && showAtMode('adaptive_pressure_advance_bridges') && (
                      <div>
                        <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('adaptive_pressure_advance_bridges')}</label>
                        <input
                          aria-label={orcaText('adaptive_pressure_advance_bridges').label}
                          type="number"
                          value={adaptivePABridges}
                          onChange={(e) => { setAdaptivePABridges(e.target.value ? Number(e.target.value) : ''); }}
                          min={0}
                          max={2}
                          step="0.1"
                          placeholder="1"
                          className={`w-full px-3 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                        />
                      </div>
                    )}

                    {/* Измеренные значения адаптивного Pressure advance (beta) */}
                    {adaptivePressureAdvance && showAtMode('adaptive_pressure_advance_model') && (
                      <div>
                        <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('adaptive_pressure_advance_model')}</label>
                        <textarea
                          aria-label={orcaText('adaptive_pressure_advance_model').label}
                          value={adaptivePressureAdvanceModel}
                          onChange={(e) => { setAdaptivePressureAdvanceModel(e.target.value); }}
                          rows={3}
                          className={`w-full px-3 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all resize-none `}
                        />
                      </div>
                    )}
                  </div>
                </div>

                {/* Температура в термокамере при печати */}
                <div>
                  <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{orcaGroup('Filament', 'Print chamber temperature')}</h4>
                  
                  <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] md:items-end">
                    <div>
                      <label className="block text-gray-300 mb-1 text-sm">{orcaEntryLabel('chamber_temperature')}</label>
                      <div className="relative">
                        <input
                          aria-label={orcaEntryLabel('chamber_temperature')}
                          type="number"
                          value={chamberTemp}
                          onChange={(e) => { setChamberTemp(e.target.value === '' ? '' : Number(e.target.value)); }}
                          min={0}
                          max={100}
                          step="1"
                          placeholder="45"
                          className={`w-full pl-3 pr-10 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                        />
                        <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('chamber_temperature')}</span>
                      </div>
                    </div>

                    <div>
                      <label className="block text-gray-300 mb-1 text-sm">
                        {orcaEntryLabel('chamber_minimal_temperature')}{' '}
                        {orcaKeyHint('chamber_minimal_temperature')}
                      </label>
                      <div className="relative">
                        <input
                          aria-label={orcaEntryLabel('chamber_minimal_temperature')}
                          type="number"
                          value={chamberMinimalTemp}
                          onChange={(e) => { setChamberMinimalTemp(e.target.value === '' ? '' : Number(e.target.value)); }}
                          min={0}
                          max={chamberTemp === '' ? 100 : chamberTemp}
                          step="1"
                          placeholder="0"
                          className="w-full rounded-lg border border-white/20 bg-white/10 py-2 pl-3 pr-10 text-sm text-white placeholder-gray-500 transition-all focus:border-transparent focus:outline-none focus:ring-2 focus:ring-purple-500"
                        />
                        <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400">{orcaUnit('chamber_minimal_temperature')}</span>
                      </div>
                    </div>

                    <div className="flex items-center space-x-3 pb-2">
                      <input
                        type="checkbox"
                        id="enableChamber"
                        checked={enableChamberControl}
                        onChange={(e) => { setEnableChamberControl(e.target.checked); }}
                        className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                      />
                      <label htmlFor="enableChamber" className="text-gray-300 text-sm whitespace-nowrap">
                        {orcaText('activate_chamber_temp_control').label}
                      </label>
                      {orcaKeyHint('activate_chamber_temp_control')}
                    </div>
                  </div>
                </div>

                {/* Температура печати */}
                <div>
                  <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{orcaGroup('Filament', 'Print temperature')}</h4>
                  
                  <div className="grid grid-cols-2 gap-4">
                    {/* Слева: Сопло */}
                    <div>
                      <label className="block text-gray-300 mb-2 text-sm">{orcaRowLabel('nozzle_temperature_initial_layer')}</label>
                      <div className="space-y-3">
                        <div>
                          <label className="block text-gray-400 mb-1 text-xs">{orcaLabel('nozzle_temperature_initial_layer')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('nozzle_temperature_initial_layer').label}
                              type="number"
                              value={nozzleTempInitialLayer !== '' ? nozzleTempInitialLayer : extruderTemp}
                              onChange={(e) => { setNozzleTempInitialLayer(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={150}
                              max={ORCA_MAX_NOZZLE_TEMPERATURE}
                              step="1"
                              placeholder="250"
                              className={`w-full pl-3 pr-10 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('nozzle_temperature_initial_layer')}</span>
                          </div>
                        </div>
                      </div>
                    </div>

                    {/* Стол: температура по каждой пластине */}
                    <div className="col-span-2">
                      <label className="block text-gray-300 mb-2 text-sm">{orcaGroup('Filament', 'Bed temperature')}</label>
                      {orcaSchemaLoading && <Loader2 className="h-5 w-5 animate-spin text-gray-400" />}
                      {bedPlateTable && (
                        <div className="grid grid-cols-2 sm:grid-cols-3 items-center gap-x-4 gap-y-2 text-sm">
                          <div className="hidden sm:block" />
                          {bedPlateTable.columns.map((column) => (
                            <div key={column} className="text-xs text-gray-400">
                              {column}
                            </div>
                          ))}
                          {bedPlateTable.rows
                            .filter((row) => row.cells.some((cell) => isVisibleAtMode(cell.mode, settingMode)))
                            .map((row) => (
                              <React.Fragment key={row.cells[0].key}>
                                <div className="col-span-2 sm:col-span-1 pt-2 sm:pt-0 text-sm text-gray-300">
                                  {row.label}
                                  {row.tooltip && <> <InfoHint text={row.tooltip} /></>}
                                </div>
                                {row.cells.map((cell, index) => (
                                  <div key={cell.key}>
                                    {isVisibleAtMode(cell.mode, settingMode) && (
                                      <div className="relative">
                                        <input
                                          type="number"
                                          aria-label={`${row.label} ${bedPlateTable.columns[index]}`}
                                          value={effectivePlateTemp(cell.key, index === 0)}
                                          onChange={(e) => {
                                            const value = e.target.value === '' ? '' : Number(e.target.value);
                                            setPlateTemps((prev) => ({ ...prev, [cell.key]: value }));
                                          }}
                                          min={0}
                                          max={ORCA_MAX_BED_TEMPERATURE}
                                          step="1"
                                          placeholder={t('presetModal.inheritedPlaceholder')}
                                          className="w-full pl-3 pr-10 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                                        />
                                        <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">°C</span>
                                      </div>
                                    )}
                                  </div>
                                ))}
                              </React.Fragment>
                            ))}
                        </div>
                      )}
                    </div>
                  </div>
                </div>

                {/* Ограничение объёмного расхода */}
                <div className={showAtMode('filament_adaptive_volumetric_speed', 'filament_max_volumetric_speed') ? '' : 'hidden'}>
                  <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{orcaGroup('Filament', 'Volumetric speed limitation')}</h4>
                  
                  <div className="space-y-3">
                    <div className={`flex items-center space-x-3 ${showAtMode('filament_adaptive_volumetric_speed') ? '' : 'hidden'}`}>
                      <input
                        type="checkbox"
                        id="adaptiveVolumetricSpeed"
                        checked={adaptiveVolumetricSpeed}
                        onChange={(e) => { setAdaptiveVolumetricSpeed(e.target.checked); }}
                        className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                      />
                      <label htmlFor="adaptiveVolumetricSpeed" className="text-gray-300 text-sm">
                        {orcaText('filament_adaptive_volumetric_speed').label}
                      </label>
                      {orcaKeyHint('filament_adaptive_volumetric_speed')}
                    </div>

                    <div>
                      <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_max_volumetric_speed')}</label>
                      <div className="relative">
                        <input
                          aria-label={orcaText('filament_max_volumetric_speed').label}
                          type="number"
                          value={volumetricSpeed}
                          onChange={(e) => { setVolumetricSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                          min={1}
                          max={100}
                          step="0.1"
                          placeholder="12"
                          className={`w-full pl-3 pr-16 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                        />
                        <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_max_volumetric_speed')}</span>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
              )}

              {activeTab === 'cooling' && (
                <div className="space-y-6">
                  {/* Обдув определенного слоя */}
                  <div>
                    <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{orcaGroup('Cooling', 'Cooling for specific layer')}</h4>
                    
                    <div className="grid gap-4 md:grid-cols-2">
                      {/* Не включать вентилятор на первых */}
                      <div>
                        <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('close_fan_the_first_x_layers')}</label>
                        <div className="relative">
                          <input
                            aria-label={orcaText('close_fan_the_first_x_layers').label}
                            type="number"
                            value={closeFanFirstXLayers}
                            onChange={(e) => { setCloseFanFirstXLayers(e.target.value === '' ? '' : Number(e.target.value)); }}
                            min={0}
                            step="1"
                            placeholder="3"
                            className={`w-full pl-3 pr-16 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                          />
                          <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('close_fan_the_first_x_layers')}</span>
                        </div>
                      </div>

                      <div className={showAtMode('initial_layer_fan_speed') ? '' : 'hidden'}>
                        <label className="block text-gray-300 mb-1 text-sm">
                          {orcaLabel('initial_layer_fan_speed')}
                        </label>
                        <div className="relative">
                          <input
                            aria-label={orcaText('initial_layer_fan_speed').label}
                            type="number"
                            value={Number(closeFanFirstXLayers) > 0 ? -1 : initialLayerFanSpeed}
                            onChange={(e) => { setInitialLayerFanSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                            min={-1}
                            max={100}
                            step="1"
                            placeholder="-1"
                            disabled={Number(closeFanFirstXLayers) > 0}
                            className="w-full rounded-lg border border-white/20 bg-white/10 py-2 pl-3 pr-8 text-sm text-white placeholder-gray-500 transition-all focus:border-transparent focus:outline-none focus:ring-2 focus:ring-purple-500 disabled:cursor-not-allowed disabled:opacity-50"
                          />
                          <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400">{orcaUnit('initial_layer_fan_speed')}</span>
                        </div>
                      </div>

                      {/* Полная скорость вентилятора на слое */}
                      <div className={showAtMode('full_fan_speed_layer') ? '' : 'hidden'}>
                        <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('full_fan_speed_layer')}</label>
                        <div className="relative">
                          <input
                            aria-label={orcaText('full_fan_speed_layer').label}
                            type="number"
                            value={fullFanSpeedLayer}
                            onChange={(e) => { setFullFanSpeedLayer(e.target.value === '' ? '' : Number(e.target.value)); }}
                            min={0}
                            step="1"
                            placeholder="0"
                            className={`w-full pl-3 pr-16 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                          />
                          <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('full_fan_speed_layer')}</span>
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* Обдув модели */}
                  <div>
                    <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{orcaGroup('Cooling', 'Part cooling fan')}</h4>
                    
                    <div className="space-y-4">
                      {/* Порог мин. скорости вентилятора */}
                      <div>
                        <label className="block text-gray-300 mb-2 text-sm font-medium">{orcaRowLabel('fan_min_speed')}</label>
                        <div className="grid grid-cols-2 gap-3">
                          <div>
                            <label className="block text-gray-400 mb-1 text-xs">{orcaText('fan_min_speed').label}</label>
                            <div className="relative">
                              <input
                                aria-label={orcaText('fan_min_speed').label}
                                type="number"
                                value={fanMinSpeed}
                                onChange={(e) => {
                                  const value = e.target.value === '' ? '' : Number(e.target.value);
                                  setFanMinSpeed(value);
                                  setFanSpeed(value);
                                }}
                                min={0}
                                max={100}
                                step="1"
                                placeholder="10"
                                className={`w-full pl-3 pr-8 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                              />
                              <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('fan_min_speed')}</span>
                            </div>
                          </div>
                          <div>
                            <label className="block text-gray-400 mb-1 text-xs">{orcaText('fan_cooling_layer_time').label}</label>
                            <div className="relative">
                              <input
                                aria-label={orcaText('fan_cooling_layer_time').label}
                                type="number"
                                value={fanCoolingLayerTime}
                                onChange={(e) => { setFanCoolingLayerTime(e.target.value === '' ? '' : Number(e.target.value)); }}
                                min={0}
                                step="1"
                                placeholder="30"
                                className={`w-full pl-3 pr-8 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                              />
                              <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('fan_cooling_layer_time')}</span>
                            </div>
                          </div>
                        </div>
                      </div>

                      {/* Порог макс. скорости вентилятора */}
                      <div>
                        <label className="block text-gray-300 mb-2 text-sm font-medium">{orcaRowLabel('fan_max_speed')}</label>
                        <div className="grid grid-cols-2 gap-3">
                          <div>
                            <label className="block text-gray-400 mb-1 text-xs">{orcaText('fan_max_speed').label}</label>
                            <div className="relative">
                              <input
                                aria-label={orcaText('fan_max_speed').label}
                                type="number"
                                value={fanMaxSpeed}
                                onChange={(e) => { setFanMaxSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                                min={0}
                                max={100}
                                step="1"
                                placeholder="80"
                                className={`w-full pl-3 pr-8 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                              />
                              <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('fan_max_speed')}</span>
                            </div>
                          </div>
                          <div>
                            <label className="block text-gray-400 mb-1 text-xs">{orcaText('slow_down_layer_time').label}</label>
                            <div className="relative">
                                <input
                                aria-label={orcaText('slow_down_layer_time').label}
                                type="number"
                                value={fanMaxSpeedLayerTime}
                                onChange={(e) => { setFanMaxSpeedLayerTime(e.target.value === '' ? '' : Number(e.target.value)); }}
                                min={0}
                                step="1"
                                placeholder="3"
                                className={`w-full pl-3 pr-8 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                              />
                              <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('slow_down_layer_time')}</span>
                            </div>
                          </div>
                        </div>
                      </div>

                      {/* Обдув включён всегда (reduce_fan_stop_start_freq в OrcaSlicer) */}
                      <div className="flex items-center space-x-3">
                        <input
                          type="checkbox"
                          id="reduceFanStopStartFreq"
                          checked={reduceFanStopStartFreq}
                          onChange={(e) => { setReduceFanStopStartFreq(e.target.checked); }}
                          className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                        />
                        <label htmlFor="reduceFanStopStartFreq" className="text-gray-300 text-sm">
                          {orcaText('reduce_fan_stop_start_freq').label}
                        </label>
                        {orcaKeyHint('reduce_fan_stop_start_freq')}
                      </div>

                      {/* Замедлять печать для лучшего охлаждения слоёв */}
                      <div className="flex items-center space-x-3">
                        <input
                          type="checkbox"
                          id="slowDownForLayerCooling"
                          checked={slowDownForLayerCooling}
                          onChange={(e) => { setSlowDownForLayerCooling(e.target.checked); }}
                          className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                        />
                        <label htmlFor="slowDownForLayerCooling" className="text-gray-300 text-sm">
                          {orcaText('slow_down_for_layer_cooling').label}
                        </label>
                        {orcaKeyHint('slow_down_for_layer_cooling')}
                      </div>

                      {/* Не замедляться на внешнем периметре */}
                      <div className="flex items-center space-x-3">
                        <input
                          type="checkbox"
                          id="dontSlowDownOuterWall"
                          checked={dontSlowDownOuterWall}
                          onChange={(e) => { setDontSlowDownOuterWall(e.target.checked); }}
                          className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                        />
                        <label htmlFor="dontSlowDownOuterWall" className="text-gray-300 text-sm">
                          {orcaText('dont_slow_down_outer_wall').label}
                        </label>
                        {orcaKeyHint('dont_slow_down_outer_wall')}
                      </div>

                      {/* Минимальная скорость печати */}
                      {slowDownForLayerCooling && showAtMode('slow_down_min_speed') && (
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('slow_down_min_speed')}</label>
                          <input
                            aria-label={orcaText('slow_down_min_speed').label}
                            type="number"
                            value={slowDownMinSpeed}
                            onChange={(e) => { setSlowDownMinSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                            min={0}
                            step="1"
                            placeholder="10"
                            className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                          />
                          <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('slow_down_min_speed')}</span>
                        </div>
                      )}

                      {/* Принудительный обдув нависаний и мостов */}
                      <div className={`flex items-center space-x-3 ${showAtMode('enable_overhang_bridge_fan') ? '' : 'hidden'}`}>
                        <input
                          type="checkbox"
                          id="enableOverhangBridgeFan"
                          checked={enableOverhangBridgeFan}
                          onChange={(e) => { setEnableOverhangBridgeFan(e.target.checked); }}
                          className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                        />
                        <label htmlFor="enableOverhangBridgeFan" className="text-gray-300 text-sm">
                          {orcaText('enable_overhang_bridge_fan').label}
                        </label>
                        {orcaKeyHint('enable_overhang_bridge_fan')}
                      </div>

                      {/* Порог нависания для включения обдува */}
                      {enableOverhangBridgeFan && showAtMode('overhang_fan_threshold') && (
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('overhang_fan_threshold')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('overhang_fan_threshold').label}
                              type="text"
                              value={overhangFanThreshold}
                              onChange={(e) => { setOverhangFanThreshold(e.target.value); }}
                              placeholder="25"
                              className={`w-full pl-3 pr-8 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('overhang_fan_threshold', '%')}</span>
                          </div>
                        </div>
                      )}

                      {/* Скорость вентилятора для нависаний и внешних мостов */}
                      {enableOverhangBridgeFan && showAtMode('overhang_fan_speed') && (
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('overhang_fan_speed')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('overhang_fan_speed').label}
                              type="number"
                              value={overhangFanSpeed}
                              onChange={(e) => { setOverhangFanSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={-1}
                              max={100}
                              step="1"
                              placeholder="80"
                              className={`w-full pl-3 pr-8 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('overhang_fan_speed')}</span>
                          </div>
                          <p className="text-xs text-gray-500 mt-1">{t('presetModal.minusOneDefault')}</p>
                        </div>
                      )}

                      {/* Скорость вентилятора для внутренних мостов */}
                      {enableOverhangBridgeFan && showAtMode('internal_bridge_fan_speed') && (
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('internal_bridge_fan_speed')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('internal_bridge_fan_speed').label}
                              type="number"
                              value={internalBridgeFanSpeed}
                              onChange={(e) => { setInternalBridgeFanSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={-1}
                              max={100}
                              step="1"
                              placeholder="-1"
                              className={`w-full pl-3 pr-8 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('internal_bridge_fan_speed')}</span>
                          </div>
                          <p className="text-xs text-gray-500 mt-1">{t('presetModal.minusOneDefault')}</p>
                        </div>
                      )}

                      {/* Скорость вентилятора на связующем слое */}
                      {enableOverhangBridgeFan && showAtMode('support_material_interface_fan_speed') && (
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('support_material_interface_fan_speed')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('support_material_interface_fan_speed').label}
                              type="number"
                              value={supportMaterialInterfaceFanSpeed}
                              onChange={(e) => { setSupportMaterialInterfaceFanSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={-1}
                              max={100}
                              step="1"
                              placeholder="-1"
                              className={`w-full pl-3 pr-8 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('support_material_interface_fan_speed')}</span>
                          </div>
                          <p className="text-xs text-gray-500 mt-1">{t('presetModal.minusOneDefault')}</p>
                        </div>
                      )}

                      {/* Ironing fan speed */}
                      <div className={showAtMode('ironing_fan_speed') ? '' : 'hidden'}>
                        <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('ironing_fan_speed')}</label>
                        <div className="relative">
                          <input
                            aria-label={orcaText('ironing_fan_speed').label}
                            type="number"
                            value={ironingFanSpeed}
                            onChange={(e) => { setIroningFanSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                            min={-1}
                            max={100}
                            step="1"
                            placeholder="-1"
                            className={`w-full pl-3 pr-8 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                          />
                          <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('ironing_fan_speed')}</span>
                        </div>
                        <p className="text-xs text-gray-500 mt-1">{t('presetModal.defaultMinusOne')}</p>
                      </div>
                    </div>
                  </div>

                  {/* Вспомогательный вентилятор модели */}
                  <div>
                    <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{orcaGroup('Cooling', 'Auxiliary part cooling fan')} {orcaKeyHint('additional_cooling_fan_speed')}</h4>
                    
                    <div>
                      <label className="block text-gray-300 mb-1 text-sm">{orcaText('additional_cooling_fan_speed').label}</label>
                      <div className="relative">
                        <input
                          aria-label={orcaText('additional_cooling_fan_speed').label}
                          type="number"
                          value={additionalCoolingFanSpeed}
                          onChange={(e) => { setAdditionalCoolingFanSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                          min={0}
                          max={100}
                          step="1"
                          placeholder="0"
                          className={`w-full pl-3 pr-8 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                        />
                        <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('additional_cooling_fan_speed')}</span>
                      </div>
                    </div>
                  </div>

                  {/* Вытяжной вентилятор */}
                  <div>
                    <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{orcaGroup('Cooling', 'Exhaust fan')}</h4>
                    
                    <div className="space-y-3">
                      <div className="flex items-center space-x-3">
                        <input
                          type="checkbox"
                          id="enableExhaustFan"
                          checked={enableExhaustFan}
                          onChange={(e) => { setEnableExhaustFan(e.target.checked); }}
                          className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                        />
                        <label htmlFor="enableExhaustFan" className="text-gray-300 text-sm">
                          {orcaText('activate_air_filtration').label}
                        </label>
                        {orcaKeyHint('activate_air_filtration')}
                      </div>

                      {enableExhaustFan && (
                        <>
                          <div className="grid gap-4 md:grid-cols-2">
                            <div>
                              <label className="mb-2 flex items-center gap-2 text-sm text-gray-300">
                                <input
                                  type="checkbox"
                                  checked={activateAirFiltrationDuringPrint}
                                  onChange={(e) => { setActivateAirFiltrationDuringPrint(e.target.checked); }}
                                  className="h-4 w-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                                />
                                {orcaRowText('activate_air_filtration_during_print').label}
                              </label>
                              <div className="relative">
                                <input
                                  type="number"
                                  aria-label={orcaText('during_print_exhaust_fan_speed').label}
                                  value={duringPrintExhaustFanSpeed}
                                  onChange={(e) => { setDuringPrintExhaustFanSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                                  min={0}
                                  max={100}
                                  step="1"
                                  placeholder="60"
                                  disabled={!activateAirFiltrationDuringPrint}
                                  className="w-full rounded-lg border border-white/20 bg-white/10 py-2 pl-3 pr-8 text-sm text-white placeholder-gray-500 transition-all focus:border-transparent focus:outline-none focus:ring-2 focus:ring-purple-500 disabled:cursor-not-allowed disabled:opacity-50"
                                />
                                <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400">{orcaUnit('during_print_exhaust_fan_speed')}</span>
                              </div>
                            </div>

                            <div>
                              <label className="mb-2 flex items-center gap-2 text-sm text-gray-300">
                                <input
                                  type="checkbox"
                                  checked={activateAirFiltrationOnCompletion}
                                  onChange={(e) => { setActivateAirFiltrationOnCompletion(e.target.checked); }}
                                  className="h-4 w-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                                />
                                {orcaRowText('activate_air_filtration_on_completion').label}
                              </label>
                              <div className="relative">
                                <input
                                  type="number"
                                  aria-label={orcaText('complete_print_exhaust_fan_speed').label}
                                  value={completePrintExhaustFanSpeed}
                                  onChange={(e) => { setCompletePrintExhaustFanSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                                  min={0}
                                  max={100}
                                  step="1"
                                  placeholder="80"
                                  disabled={!activateAirFiltrationOnCompletion}
                                  className="w-full rounded-lg border border-white/20 bg-white/10 py-2 pl-3 pr-8 text-sm text-white placeholder-gray-500 transition-all focus:border-transparent focus:outline-none focus:ring-2 focus:ring-purple-500 disabled:cursor-not-allowed disabled:opacity-50"
                                />
                                <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400">{orcaUnit('complete_print_exhaust_fan_speed')}</span>
                              </div>
                            </div>
                          </div>
                        </>
                      )}
                    </div>
                  </div>

                </div>
              )}

              {activeTab === 'override' && (
                <div className="space-y-6">
                  {/* Откат */}
                  <div>
                    <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{orcaGroup('Setting Overrides', 'Retraction')}</h4>
                    
                    <div className="space-y-4">
                      {/* Первая строка: Длина / Скорость извлечения */}
                      <div className="grid grid-cols-2 gap-4">
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_retraction_length')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_retraction_length').label}
                              type="number"
                              value={retractionLength}
                              onChange={(e) => { setRetractionLength(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              max={20}
                              step="any"
                              placeholder={t('presetModal.inheritedFromPrinterPlaceholder')}
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_retraction_length')}</span>
                          </div>
                        </div>
                        <div className={showAtMode('filament_retraction_speed') ? '' : 'hidden'}>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_retraction_speed')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_retraction_speed').label}
                              type="number"
                              value={retractionSpeed}
                              onChange={(e) => { setRetractionSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              max={200}
                              step="any"
                              placeholder={t('presetModal.inheritedFromPrinterPlaceholder')}
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_retraction_speed')}</span>
                          </div>
                        </div>
                      </div>

                      {/* Вторая строка: Высота поднятия оси Z / Скорость заправки */}
                      <div className="grid grid-cols-2 gap-4">
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_z_hop')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_z_hop').label}
                              type="number"
                              value={filamentZHop}
                              onChange={(e) => { setFilamentZHop(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              max={5}
                              step="0.1"
                              placeholder="0.4"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_z_hop')}</span>
                          </div>
                        </div>
                        <div className={showAtMode('filament_deretraction_speed') ? '' : 'hidden'}>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_deretraction_speed')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_deretraction_speed').label}
                              type="number"
                              value={deretractionSpeed}
                              onChange={(e) => { setDeretractionSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              max={100}
                              step="1"
                              placeholder="30"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_deretraction_speed')}</span>
                          </div>
                        </div>
                      </div>

                      {/* Третья строка: Тип подъёма оси Z / На поверхностях */}
                      <div className={`grid grid-cols-2 gap-4 ${showAtMode('filament_z_hop_types', 'filament_retract_lift_enforce') ? '' : 'hidden'}`}>
                        <div className={showAtMode('filament_z_hop_types') ? '' : 'hidden'}>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_z_hop_types')}</label>
                          <CustomSelect
                            aria-label={orcaText('filament_z_hop_types').label}
                            value={filamentZHopTypes || null}
                            onChange={(value: string | number | null) => {  setFilamentZHopTypes(value as string || ''); }}
                            options={[
                              { value: '', label: t('presetModal.default') },
                              ...orcaEnumOptions('filament_z_hop_types'),
                            ]}
                            placeholder={t('presetModal.default')}
                          />
                        </div>
                        <div className={showAtMode('filament_retract_lift_enforce') ? '' : 'hidden'}>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_retract_lift_enforce')}</label>
                          <CustomSelect
                            aria-label={orcaText('filament_retract_lift_enforce').label}
                            value={retractLiftEnforce || null}
                            onChange={(value: string | number | null) => {  setRetractLiftEnforce(value as string || ''); }}
                            options={[
                              { value: '', label: t('presetModal.default') },
                              ...orcaEnumOptions('filament_retract_lift_enforce'),
                            ]}
                            placeholder={t('presetModal.default')}
                          />
                        </div>
                      </div>

                      {/* Четвертая строка: Приподнимать ось Z только выше / Приподнимать ось Z только ниже */}
                      <div className={`grid grid-cols-2 gap-4 ${showAtMode('filament_retract_lift_above', 'filament_retract_lift_below') ? '' : 'hidden'}`}>
                        <div className={showAtMode('filament_retract_lift_above') ? '' : 'hidden'}>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_retract_lift_above')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_retract_lift_above').label}
                              type="number"
                              value={retractLiftAbove}
                              onChange={(e) => { setRetractLiftAbove(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="0.1"
                              placeholder="0"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_retract_lift_above')}</span>
                          </div>
                        </div>
                        <div className={showAtMode('filament_retract_lift_below') ? '' : 'hidden'}>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_retract_lift_below')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_retract_lift_below').label}
                              type="number"
                              value={retractLiftBelow}
                              onChange={(e) => { setRetractLiftBelow(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="0.1"
                              placeholder="0"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_retract_lift_below')}</span>
                          </div>
                        </div>
                      </div>

                      {/* Пятая строка: Доп. длина подачи / Порог перемещения */}
                      <div className={`grid grid-cols-2 gap-4 ${showAtMode('filament_retract_restart_extra', 'filament_retraction_minimum_travel') ? '' : 'hidden'}`}>
                        <div className={showAtMode('filament_retract_restart_extra') ? '' : 'hidden'}>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_retract_restart_extra')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_retract_restart_extra').label}
                              type="number"
                              value={retractRestartExtra}
                              onChange={(e) => { setRetractRestartExtra(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="0.1"
                              placeholder="0"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_retract_restart_extra')}</span>
                          </div>
                        </div>
                        <div className={showAtMode('filament_retraction_minimum_travel') ? '' : 'hidden'}>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_retraction_minimum_travel')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_retraction_minimum_travel').label}
                              type="number"
                              value={retractionMinimumTravel}
                              onChange={(e) => { setRetractionMinimumTravel(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="0.1"
                              placeholder="1"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_retraction_minimum_travel')}</span>
                          </div>
                        </div>
                      </div>

                      {/* Чекбоксы: Откат при смене слоя / Очистка сопла */}
                      <div className={`grid grid-cols-2 gap-4 ${showAtMode('filament_retract_when_changing_layer', 'filament_wipe') ? '' : 'hidden'}`}>
                        <div className={`flex items-center space-x-3 ${showAtMode('filament_retract_when_changing_layer') ? '' : 'hidden'}`}>
                          <input
                            type="checkbox"
                            id="retractWhenChangingLayerOverride"
                            checked={retractWhenChangingLayer}
                            onChange={(e) => { setRetractWhenChangingLayer(e.target.checked); }}
                            className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                          />
                          <label htmlFor="retractWhenChangingLayerOverride" className="text-gray-300 text-sm">
                            {orcaText('filament_retract_when_changing_layer').label}
                          </label>
                          {orcaKeyHint('filament_retract_when_changing_layer')}
                        </div>
                        <div className={`flex items-center space-x-3 ${showAtMode('filament_wipe') ? '' : 'hidden'}`}>
                          <input
                            type="checkbox"
                            id="filamentWipeOverride"
                            checked={filamentWipe}
                            onChange={(e) => { setFilamentWipe(e.target.checked); }}
                            className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                          />
                          <label htmlFor="filamentWipeOverride" className="text-gray-300 text-sm">
                            {orcaText('filament_wipe').label}
                          </label>
                          {orcaKeyHint('filament_wipe')}
                        </div>
                      </div>

                      {/* Расстояние очистки / Величина отката перед очисткой */}
                      {filamentWipe && showAtMode('filament_wipe_distance', 'filament_retract_before_wipe', 'filament_retract_after_wipe') && (
                        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
                          <div className={showAtMode('filament_wipe_distance') ? '' : 'hidden'}>
                            <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_wipe_distance')}</label>
                            <div className="relative">
                              <input
                                aria-label={orcaText('filament_wipe_distance').label}
                                type="number"
                                value={filamentWipeDistance}
                                onChange={(e) => { setFilamentWipeDistance(e.target.value === '' ? '' : Number(e.target.value)); }}
                                min={0}
                                step="0.1"
                                placeholder="1"
                                className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                              />
                              <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_wipe_distance')}</span>
                            </div>
                          </div>
                          <div className={showAtMode('filament_retract_before_wipe') ? '' : 'hidden'}>
                            <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_retract_before_wipe')}</label>
                            <div className="relative">
                              <input
                                aria-label={orcaText('filament_retract_before_wipe').label}
                                type="text"
                                value={retractBeforeWipe}
                                onChange={(e) => { setRetractBeforeWipe(e.target.value); }}
                                placeholder="70"
                                className={`w-full pl-3 pr-8 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                              />
                              <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_retract_before_wipe')}</span>
                            </div>
                          </div>
                          <div className={showAtMode('filament_retract_after_wipe') ? '' : 'hidden'}>
                            <label className="block text-gray-300 mb-1 text-sm">
                              {orcaLabel('filament_retract_after_wipe')}
                            </label>
                            <div className="relative">
                              <input
                                aria-label={orcaText('filament_retract_after_wipe').label}
                                type="number"
                                value={retractAfterWipe}
                                onChange={(e) => { setRetractAfterWipe(e.target.value); }}
                                min={0}
                                max={Math.max(0, 100 - (Number(retractBeforeWipe) || 0))}
                                step="1"
                                placeholder="0"
                                className="w-full rounded-lg border border-white/20 bg-white/10 py-2 pl-3 pr-8 text-sm text-white placeholder-gray-500 transition-all focus:border-transparent focus:outline-none focus:ring-2 focus:ring-purple-500"
                              />
                              <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400">{orcaUnit('filament_retract_after_wipe')}</span>
                            </div>
                          </div>
                        </div>
                      )}
                    </div>
                  </div>

                  <div className={showAtMode('filament_retract_length_toolchange', 'filament_retract_restart_extra_toolchange') ? '' : 'hidden'}>
                    <h4 className="mb-3 border-b border-white/10 pb-2 text-sm font-semibold text-white">
                      {orcaGroup('Setting Overrides', 'Retraction when switching material')}
                    </h4>
                    <div className="grid gap-4 md:grid-cols-2">
                      <div className={showAtMode('filament_retract_length_toolchange') ? '' : 'hidden'}>
                        <label className="block text-gray-300 mb-1 text-sm">
                          {orcaLabel('filament_retract_length_toolchange')}
                        </label>
                        <div className="relative">
                          <input
                            aria-label={orcaText('filament_retract_length_toolchange').label}
                            type="number"
                            value={retractLengthToolchange}
                            onChange={(e) => { setRetractLengthToolchange(e.target.value === '' ? '' : Number(e.target.value)); }}
                            min={0}
                            step="0.1"
                            placeholder="10"
                            className="w-full rounded-lg border border-white/20 bg-white/10 py-2 pl-3 pr-12 text-sm text-white placeholder-gray-500 transition-all focus:border-transparent focus:outline-none focus:ring-2 focus:ring-purple-500"
                          />
                          <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400">{orcaUnit('filament_retract_length_toolchange')}</span>
                        </div>
                      </div>
                      <div className={showAtMode('filament_retract_restart_extra_toolchange') ? '' : 'hidden'}>
                        <label className="block text-gray-300 mb-1 text-sm">
                          {orcaLabel('filament_retract_restart_extra_toolchange')}
                        </label>
                        <div className="relative">
                          <input
                            aria-label={orcaText('filament_retract_restart_extra_toolchange').label}
                            type="number"
                            value={retractRestartExtraToolchange}
                            onChange={(e) => { setRetractRestartExtraToolchange(e.target.value === '' ? '' : Number(e.target.value)); }}
                            step="0.1"
                            placeholder="0"
                            className="w-full rounded-lg border border-white/20 bg-white/10 py-2 pl-3 pr-12 text-sm text-white placeholder-gray-500 transition-all focus:border-transparent focus:outline-none focus:ring-2 focus:ring-purple-500"
                          />
                          <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400">{orcaUnit('filament_retract_restart_extra_toolchange')}</span>
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* Дополнительные параметры ретракта */}
                  <div>
                    <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{t('presetModal.additionalRetractParams')}</h4>
                    
                    <div className="space-y-4">
                      {/* Первая строка: Расстояния при обрезке / Длинные ретракты при обрезке */}
                      <div className="grid grid-cols-2 gap-4">
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_retraction_distances_when_cut')}</label>
                          <input
                            aria-label={orcaText('filament_retraction_distances_when_cut').label}
                            type="text"
                            value={retractionDistancesWhenCut}
                            onChange={(e) => { setRetractionDistancesWhenCut(e.target.value); }}
                            placeholder="0,0,0"
                            className={`w-full px-3 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                          />
                          <p className="text-xs text-gray-500 mt-1">{t('presetModal.commaSeparatedValues')}</p>
                        </div>
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_long_retractions_when_cut')}</label>
                          <input
                            aria-label={orcaText('filament_long_retractions_when_cut').label}
                            type="text"
                            value={longRetractionsWhenCut}
                            onChange={(e) => { setLongRetractionsWhenCut(e.target.value); }}
                            placeholder="nil"
                            className={`w-full px-3 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                          />
                        </div>
                      </div>

                      {/* Длинные ретракты при смене экструдера */}
                      <div className={`flex items-center space-x-3 ${showAtMode('long_retractions_when_ec') ? '' : 'hidden'}`}>
                        <input
                          type="checkbox"
                          id="longRetractionsWhenEC"
                          checked={longRetractionsWhenEC}
                          onChange={(e) => { setLongRetractionsWhenEC(e.target.checked); }}
                          className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                        />
                        <label htmlFor="longRetractionsWhenEC" className="text-gray-300 text-sm">
                          {orcaText('long_retractions_when_ec').label}
                        </label>
                        {orcaKeyHint('long_retractions_when_ec')}
                      </div>

                      {/* Расстояния ретракта при смене экструдера */}
                      {longRetractionsWhenEC && showAtMode('retraction_distances_when_ec') && (
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('retraction_distances_when_ec')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('retraction_distances_when_ec').label}
                              type="number"
                              value={retractionDistancesWhenEC}
                              onChange={(e) => { setRetractionDistancesWhenEC(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="0.1"
                              placeholder="0"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('retraction_distances_when_ec')}</span>
                          </div>
                        </div>
                      )}
                    </div>
                  </div>

                  {orcaSchema && showAtMode(...IRONING_FIELD_KEYS) && (
                    <div>
                      <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">
                        {schemaGroupTitle(orcaSchema, 'Setting Overrides', 'Ironing', lang)}
                      </h4>
                      <div className="grid grid-cols-2 gap-4">
                        {IRONING_FIELD_KEYS.map((key) => orcaExtraField(key))}
                      </div>
                    </div>
                  )}
                </div>
              )}

              {activeTab === 'advanced' && (
                <div className="space-y-6">
                  {/* G-code */}
                  <div>
                    <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10 flex items-center space-x-2">
                      <span className="text-gray-400">&lt; &gt;</span>
                      <span>{orcaGroup('Advanced', 'Filament start G-code')}</span>
                    </h4>
                    
                    <div 
                      className="flex min-w-0 flex-col items-stretch gap-3 md:flex-row md:items-start"
                      onClick={(e) => e.stopPropagation()}
                      onMouseDown={(e) => e.stopPropagation()}
                    >
                      <textarea
                        id="filament-start-gcode"
                        aria-label={orcaGroup('Advanced', 'Filament start G-code')}
                        value={filamentStartGcode}
                        onChange={(e) => { setFilamentStartGcode(e.target.value); }}
                        placeholder="; Filament gcode"
                        rows={12}
                        className={`w-full min-w-0 resize-none rounded-lg border border-white/20 bg-white/10 px-3 py-2 font-mono text-sm text-white placeholder-gray-500 transition-all focus:border-transparent focus:outline-none focus:ring-2 focus:ring-purple-500 md:flex-1 `}
                        style={{ fontFamily: 'monospace' }}
                        onClick={(e) => e.stopPropagation()}
                        onMouseDown={(e) => e.stopPropagation()}
                      />
                      <EditGCodeModal
                        isOpen={activeTab === 'advanced'}
                        onClose={() => {}}
                        onInsert={(placeholderText) => {
                          const textarea = document.getElementById('filament-start-gcode') as HTMLTextAreaElement;
                          if (textarea) {
                            const start = textarea.selectionStart;
                            const end = textarea.selectionEnd;
                            const text = filamentStartGcode;
                            const before = text.substring(0, start);
                            const after = text.substring(end);
                            const newValue = before + placeholderText + after;
                            setFilamentStartGcode(newValue);
                            
                            setTimeout(() => {
                              const newCursorPos = start + placeholderText.length;
                              textarea.setSelectionRange(newCursorPos, newCursorPos);
                              textarea.focus();
                            }, 0);
                          }
                        }}
                        title="Placeholders"
                        gcodeType="filament_start_gcode"
                      />
                    </div>
                    <p className="text-xs text-gray-500 mt-2">
                      {t('presetModal.startGcodeHint')}
                    </p>
                  </div>

                  <div>
                    <h4 className="mb-3 flex items-center space-x-2 border-b border-white/10 pb-2 text-sm font-semibold text-white">
                      <span className="text-gray-400">&lt; &gt;</span>
                      <span>{orcaGroup('Advanced', 'Change extrusion role G-code')}</span>
                    </h4>
                    <div
                      className="flex min-w-0 flex-col items-stretch gap-3 md:flex-row md:items-start"
                      onClick={(e) => e.stopPropagation()}
                      onMouseDown={(e) => e.stopPropagation()}
                    >
                      <textarea
                        id="filament-change-extrusion-role-gcode"
                        aria-label={orcaGroup('Advanced', 'Change extrusion role G-code')}
                        value={filamentChangeExtrusionRoleGcode}
                        onChange={(e) => { setFilamentChangeExtrusionRoleGcode(e.target.value); }}
                        placeholder="; G-code for extrusion role change"
                        rows={8}
                        className="w-full min-w-0 resize-y rounded-lg border border-white/20 bg-white/10 px-3 py-2 font-mono text-sm text-white placeholder-gray-500 transition-all focus:border-transparent focus:outline-none focus:ring-2 focus:ring-purple-500 md:flex-1"
                      />
                      <EditGCodeModal
                        isOpen={activeTab === 'advanced'}
                        onClose={() => {}}
                        onInsert={(placeholderText) => {
                          const textarea = document.getElementById('filament-change-extrusion-role-gcode') as HTMLTextAreaElement;
                          if (!textarea) return;

                          const start = textarea.selectionStart;
                          const end = textarea.selectionEnd;
                          const nextValue = `${filamentChangeExtrusionRoleGcode.substring(0, start)}${placeholderText}${filamentChangeExtrusionRoleGcode.substring(end)}`;
                          setFilamentChangeExtrusionRoleGcode(nextValue);

                          setTimeout(() => {
                            const nextCursorPosition = start + placeholderText.length;
                            textarea.setSelectionRange(nextCursorPosition, nextCursorPosition);
                            textarea.focus();
                          }, 0);
                        }}
                        title="Placeholders"
                        gcodeType="filament_change_extrusion_role_gcode"
                      />
                    </div>
                    <p className="mt-2 text-xs text-gray-500">
                      {t('presetModal.changeExtrusionRoleGcodeHint')}
                    </p>
                  </div>

                  <div>
                    <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10 flex items-center space-x-2">
                      <span className="text-gray-400">&lt; &gt;</span>
                      <span>{orcaGroup('Advanced', 'Filament end G-code')}</span>
                    </h4>
                    
                    <div 
                      className="flex min-w-0 flex-col items-stretch gap-3 md:flex-row md:items-start"
                      onClick={(e) => e.stopPropagation()}
                      onMouseDown={(e) => e.stopPropagation()}
                    >
                      <textarea
                        id="filament-end-gcode"
                        value={filamentEndGcode}
                        onChange={(e) => { setFilamentEndGcode(e.target.value); }}
                        placeholder="; filament end gcode"
                        rows={12}
                        className={`w-full min-w-0 resize-none rounded-lg border border-white/20 bg-white/10 px-3 py-2 font-mono text-sm text-white placeholder-gray-500 transition-all focus:border-transparent focus:outline-none focus:ring-2 focus:ring-purple-500 md:flex-1 `}
                        style={{ fontFamily: 'monospace' }}
                        onClick={(e) => e.stopPropagation()}
                        onMouseDown={(e) => e.stopPropagation()}
                      />
                      <EditGCodeModal
                        isOpen={activeTab === 'advanced'}
                        onClose={() => {}}
                        onInsert={(placeholderText) => {
                          const textarea = document.getElementById('filament-end-gcode') as HTMLTextAreaElement;
                          if (textarea) {
                            const start = textarea.selectionStart;
                            const end = textarea.selectionEnd;
                            const text = filamentEndGcode;
                            const before = text.substring(0, start);
                            const after = text.substring(end);
                            const newValue = before + placeholderText + after;
                            setFilamentEndGcode(newValue);
                            
                            setTimeout(() => {
                              const newCursorPos = start + placeholderText.length;
                              textarea.setSelectionRange(newCursorPos, newCursorPos);
                              textarea.focus();
                            }, 0);
                          }
                        }}
                        title="Placeholders"
                        gcodeType="filament_end_gcode"
                      />
                    </div>
                    <p className="text-xs text-gray-500 mt-2">
                      {t('presetModal.endGcodeHint')}
                    </p>
                  </div>

                </div>
              )}

              {activeTab === 'extruder' && (
                <div className="space-y-6">
                  {/* Параметры экструдера */}
                  <div>
                    <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{t('presetModal.extruderParams')}</h4>
                    
                    <div className="grid grid-cols-2 gap-4">
                      {/* Вариант экструдера */}
                      <div>
                        <label className="block text-gray-300 mb-1 text-sm">{t('presetModal.extruderVariant')}</label>
                        <input
                          aria-label={t('presetModal.extruderVariant')}
                          type="text"
                          value={filamentExtruderVariant}
                          onChange={(e) => { setFilamentExtruderVariant(e.target.value); }}
                          placeholder="Direct Drive Standard"
                          className={`w-full px-3 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                        />
                        <p className="text-xs text-gray-500 mt-1">{t('presetModal.extruderVariantHint')}</p>
                      </div>
                    </div>
                  </div>

                  {/* Параметры черновой башни */}
                  <div>
                    <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{orcaGroup('Multimaterial', 'Wipe tower parameters')}</h4>
                    
                    <div className="grid grid-cols-2 gap-4">
                      <div>
                        <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_minimal_purge_on_wipe_tower')}</label>
                        <div className="relative">
                          <input
                            aria-label={orcaText('filament_minimal_purge_on_wipe_tower').label}
                            type="number"
                            value={filamentMinimalPurgeOnWipeTower}
                            onChange={(e) => { setFilamentMinimalPurgeOnWipeTower(e.target.value === '' ? '' : Number(e.target.value)); }}
                            min={0}
                            step="0.1"
                            placeholder="15"
                            className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                          />
                          <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_minimal_purge_on_wipe_tower')}</span>
                        </div>
                      </div>
                      {WIPE_TOWER_FIELD_KEYS.map((key) => orcaExtraField(key))}
                    </div>
                  </div>

                  {/* Параметры смены инструмента в одноэкструдерных мультиматериальных принтерах */}
                  <div>
                    <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{orcaGroup('Multimaterial', 'Tool change parameters with single extruder MM printers')}</h4>
                    
                    <div className="space-y-4">
                      {/* Первая строка: Начальная скорость загрузки / Скорость загрузки */}
                      <div className="grid grid-cols-2 gap-4">
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_loading_speed_start')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_loading_speed_start').label}
                              type="number"
                              value={filamentLoadingSpeedStart}
                              onChange={(e) => { setFilamentLoadingSpeedStart(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="1"
                              placeholder="3"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_loading_speed_start')}</span>
                          </div>
                        </div>

                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_loading_speed')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_loading_speed').label}
                              type="number"
                              value={filamentLoadingSpeed}
                              onChange={(e) => { setFilamentLoadingSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="1"
                              placeholder="28"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_loading_speed')}</span>
                          </div>
                        </div>
                      </div>

                      {/* Вторая строка: Начальная скорость выгрузки / Скорость выгрузки */}
                      <div className="grid grid-cols-2 gap-4">
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_unloading_speed_start')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_unloading_speed_start').label}
                              type="number"
                              value={filamentUnloadingSpeedStart}
                              onChange={(e) => { setFilamentUnloadingSpeedStart(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="1"
                              placeholder="100"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_unloading_speed_start')}</span>
                          </div>
                        </div>

                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_unloading_speed')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_unloading_speed').label}
                              type="number"
                              value={filamentUnloadingSpeed}
                              onChange={(e) => { setFilamentUnloadingSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="1"
                              placeholder="90"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_unloading_speed')}</span>
                          </div>
                        </div>
                      </div>

                      {/* Третья строка: Задержка после выгрузки / Количество охлаждающих движений */}
                      <div className="grid grid-cols-2 gap-4">
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_toolchange_delay')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_toolchange_delay').label}
                              type="number"
                              value={filamentToolchangeDelay}
                              onChange={(e) => { setFilamentToolchangeDelay(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="0.1"
                              placeholder="0"
                              className={`w-full pl-3 pr-8 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_toolchange_delay')}</span>
                          </div>
                        </div>

                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_cooling_moves')}</label>
                          <input
                            aria-label={orcaText('filament_cooling_moves').label}
                            type="number"
                            value={filamentCoolingMoves}
                            onChange={(e) => { setFilamentCoolingMoves(e.target.value === '' ? '' : Number(e.target.value)); }}
                            min={0}
                            step="1"
                            placeholder="4"
                            className={`w-full px-3 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                          />
                        </div>
                      </div>

                      {/* Четвертая строка: Скорость первого охлаждающего движения / Скорость последнего охлаждающего движения */}
                      <div className="grid grid-cols-2 gap-4">
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_cooling_initial_speed')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_cooling_initial_speed').label}
                              type="number"
                              value={filamentCoolingInitialSpeed}
                              onChange={(e) => { setFilamentCoolingInitialSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="0.1"
                              placeholder="2.2"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_cooling_initial_speed')}</span>
                          </div>
                        </div>

                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_cooling_final_speed')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_cooling_final_speed').label}
                              type="number"
                              value={filamentCoolingFinalSpeed}
                              onChange={(e) => { setFilamentCoolingFinalSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="0.1"
                              placeholder="3.4"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_cooling_final_speed')}</span>
                          </div>
                        </div>
                      </div>

                      {/* Пятая строка: Скорость загрузки при утрамбовке / Расстояние утрамбовки */}
                      <div className="grid grid-cols-2 gap-4">
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_stamping_loading_speed')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_stamping_loading_speed').label}
                              type="number"
                              value={filamentStampingLoadingSpeed}
                              onChange={(e) => { setFilamentStampingLoadingSpeed(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="1"
                              placeholder="0"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_stamping_loading_speed', 'mm/s')}</span>
                          </div>
                        </div>

                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_stamping_distance')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_stamping_distance').label}
                              type="number"
                              value={filamentStampingDistance}
                              onChange={(e) => { setFilamentStampingDistance(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="0.1"
                              placeholder="0"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_stamping_distance', 'mm')}</span>
                          </div>
                        </div>
                      </div>

                      {orcaExtraField('filament_ramming_parameters')}
                    </div>
                  </div>

                  {/* Параметры смены инструмента в многоэкструдерных мультиматериальных принтерах */}
                  <div>
                    <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{orcaGroup('Multimaterial', 'Tool change parameters with multi extruder MM printers')}</h4>
                    
                    <div className="space-y-4">
                      {/* Включить рэмминг для многоинструментального принтера */}
                      <div className="flex items-center space-x-3">
                        <input
                          type="checkbox"
                          id="filamentMultitoolRammingExtruder"
                          checked={filamentMultitoolRamming}
                          onChange={(e) => { setFilamentMultitoolRamming(e.target.checked); }}
                          className="w-4 h-4 rounded border-white/20 bg-white/10 text-purple-500 focus:ring-purple-500"
                        />
                        <label htmlFor="filamentMultitoolRammingExtruder" className="text-gray-300 text-sm">
                          {orcaText('filament_multitool_ramming').label}
                        </label>
                        {orcaKeyHint('filament_multitool_ramming')}
                      </div>

                      {/* Объём рэмминга многоинструментального принтера / Поток рэмминга многоинструментального принтера */}
                      <div className="grid grid-cols-2 gap-4">
                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_multitool_ramming_volume')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_multitool_ramming_volume').label}
                              type="number"
                              value={filamentMultitoolRammingVolume}
                              onChange={(e) => { setFilamentMultitoolRammingVolume(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="0.1"
                              placeholder="10"
                              className={`w-full pl-3 pr-12 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_multitool_ramming_volume')}</span>
                          </div>
                        </div>

                        <div>
                          <label className="block text-gray-300 mb-1 text-sm">{orcaLabel('filament_multitool_ramming_flow')}</label>
                          <div className="relative">
                            <input
                              aria-label={orcaText('filament_multitool_ramming_flow').label}
                              type="number"
                              value={filamentMultitoolRammingFlow}
                              onChange={(e) => { setFilamentMultitoolRammingFlow(e.target.value === '' ? '' : Number(e.target.value)); }}
                              min={0}
                              step="0.1"
                              placeholder="10"
                              className={`w-full pl-3 pr-16 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                            />
                            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 pointer-events-none">{orcaUnit('filament_multitool_ramming_flow')}</span>
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* Дополнительные параметры */}
                  <div>
                    <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{t('presetModal.additionalParams')}</h4>
                    
                    <div className="grid grid-cols-2 gap-4">
                      {/* Коэффициент потока пеллет */}
                      <div>
                        <label className="block text-gray-300 mb-1 text-sm">{orcaText('pellet_flow_coefficient').label}</label>
                        <input
                          aria-label={orcaText('pellet_flow_coefficient').label}
                          type="number"
                          value={pelletFlowCoefficient}
                          onChange={(e) => { setPelletFlowCoefficient(e.target.value === '' ? '' : Number(e.target.value)); }}
                          min={0}
                          step="0.01"
                          placeholder="1.0"
                          className={`w-full px-3 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all `}
                        />
                        <p className="text-xs text-gray-500 mt-1">{t('presetModal.pelletFlowHint')}</p>
                      </div>
                    </div>
                  </div>
                </div>
              )}

              {activeTab === 'notes' && (
                <div className="space-y-4">
                  <div>
                    <h4 className="text-sm font-semibold text-white mb-3 pb-2 border-b border-white/10">{orcaGroup('Notes', 'Notes')}</h4>
                    <textarea
                      value={filamentNotes}
                      onChange={(e) => { setFilamentNotes(e.target.value); }}
                      placeholder={t('presetModal.notesPlaceholder')}
                      rows={10}
                      className="w-full px-3 py-2 bg-white/10 border border-white/20 rounded-lg text-white placeholder-gray-500 text-sm focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all resize-none"
                    />
                    <p className="text-xs text-gray-500 mt-2">{t('presetModal.notesHint')}</p>
                  </div>
                </div>
              )}
            </div>
            </>)}
          </div>

          </>
          )}

          {/* Actions */}
          <div className="flex flex-col gap-3 pt-4 border-t border-white/10 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-h-[1rem]">
              {submitBlockReason && (
                <p className="text-xs text-amber-300">{submitBlockReason}</p>
              )}
            </div>
            <div className="flex items-center space-x-3 self-end sm:self-auto">
              <button
                type="button"
                onClick={requestClose}
                disabled={isLoading}
                className="px-6 py-3 bg-white/10 hover:bg-white/20 text-white rounded-xl transition-all disabled:opacity-50"
              >
                {t('presetModal.cancel')}
              </button>
              <button
                type="submit"
                disabled={isSubmitDisabled}
                className="px-6 py-3 bg-gradient-to-r from-purple-600 to-pink-600 hover:from-purple-700 hover:to-pink-700 text-white rounded-xl transition-all shadow-lg shadow-purple-500/25 hover:shadow-purple-500/40 disabled:opacity-50 disabled:cursor-not-allowed flex items-center space-x-2"
              >
                {isLoading ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" />
                    <span>{t('presetModal.saving')}</span>
                  </>
                ) : (
                  <>
                    {isDraft && !materialOnly ? <Sparkles className="w-4 h-4" /> : <Save className="w-4 h-4" />}
                    <span>
                      {materialOnly
                        ? t('createFilament.createTitle')
                        : isCopyDraft
                        ? t('presetColorCopy.publish')
                        : isDraft
                        ? t('presetModal.review.publish')
                        : preset
                          ? t('presetModal.save')
                          : t('presetModal.create')}
                    </span>
                  </>
                )}
              </button>
            </div>
          </div>
        </form>
        </div>
      </div>
      <FilamentCorrectionRequestModal
        filamentId={preset?.filament_id ?? editingFilament?.id ?? 0}
        isOpen={correctionRequestOpen && !!preset?.filament_id && !!user?.email_verified}
        onClose={() => setCorrectionRequestOpen(false)}
        onSent={() => toast.success(t('createFilament.commonEditRequestSent'), 6000)}
      />
      {showColorCopy && preset && (
        <PresetColorCopyDialog
          source={preset}
          currentColor={editingFilament ? colorLabel(editingFilament) : null}
          initialSelectedId={relinkPicksColorVariant ? selectedFilamentId : null}
          hasUnsavedChanges={formDirty}
          onClose={() => setShowColorCopy(false)}
          onCopied={(copy) => {
            setShowColorCopy(false);
            setColorCopy({ from: requestedPreset, copy });
          }}
        />
      )}
      <ConfirmModal
        isOpen={showDiscardConfirm}
        onClose={() => setShowDiscardConfirm(false)}
        onConfirm={() => { setShowDiscardConfirm(false); onClose(); }}
        title={t('unsavedGuard.title')}
        message={t('unsavedGuard.message')}
        confirmText={t('unsavedGuard.confirm')}
        cancelText={t('unsavedGuard.cancel')}
      />
    </ModalOverlay>
  );
};
