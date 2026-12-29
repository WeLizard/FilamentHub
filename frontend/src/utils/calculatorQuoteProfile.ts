import { normalizeCurrency } from './currency';
import { safeStorage } from './storage';

export type QuoteDisclaimerMode = 'not_offer' | 'offer';
export type CurrencyCode = string;

export interface QuoteProfileState {
  sellerName: string;
  sellerInn: string;
  sellerPhone: string;
  sellerRegistrationId: string;
  sellerTaxCode: string;
  sellerAddress: string;
  sellerBankDetails: string;
  quoteMarket: string;
  paymentTerms: string;
  validityDays: number;
  disclaimerMode: QuoteDisclaimerMode;
  currency: CurrencyCode;
  quoteNumberPrefix: string;
  customerDeliveryAmount: number;
  taxKind: 'tax' | 'vat';
  taxMode: 'hide' | 'included' | 'separate';
  showCostBreakdown: boolean;
  costBreakdownNote: string;
}

export interface QuotePartyFormState extends QuoteProfileState {
  buyerName: string;
  buyerInn: string;
  buyerAddress: string;
}

const QUOTE_PROFILE_STORAGE_KEY = 'filamenthub_calculator_quote_profile_v1';

export const DEFAULT_QUOTE_PROFILE: QuoteProfileState = {
  sellerName: '',
  sellerInn: '',
  sellerPhone: '',
  sellerRegistrationId: '',
  sellerTaxCode: '',
  sellerAddress: '',
  sellerBankDetails: '',
  quoteMarket: '',
  paymentTerms: '',
  validityDays: 14,
  disclaimerMode: 'not_offer',
  currency: 'RUB',
  quoteNumberPrefix: '',
  customerDeliveryAmount: 0,
  taxKind: 'tax',
  taxMode: 'included',
  showCostBreakdown: false,
  costBreakdownNote: '',
};
export const DEFAULT_QUOTE_PARTY_FORM: QuotePartyFormState = {
  ...DEFAULT_QUOTE_PROFILE,
  buyerName: '',
  buyerInn: '',
  buyerAddress: '',
};

export const loadStoredQuoteProfile = (): Partial<QuoteProfileState> => {
  if (typeof window === 'undefined') {
    return {};
  }

  try {
    const raw = safeStorage.get(QUOTE_PROFILE_STORAGE_KEY);
    if (!raw) {
      return {};
    }

    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') {
      return {};
    }

    const stored: Partial<QuoteProfileState> = {
      sellerName: typeof parsed.sellerName === 'string' ? parsed.sellerName : undefined,
      sellerInn: typeof parsed.sellerInn === 'string' ? parsed.sellerInn : undefined,
      sellerPhone: typeof parsed.sellerPhone === 'string' ? parsed.sellerPhone : undefined,
      sellerRegistrationId: typeof parsed.sellerRegistrationId === 'string' ? parsed.sellerRegistrationId : undefined,
      sellerTaxCode: typeof parsed.sellerTaxCode === 'string' ? parsed.sellerTaxCode : undefined,
      sellerAddress: typeof parsed.sellerAddress === 'string' ? parsed.sellerAddress : undefined,
      sellerBankDetails: typeof parsed.sellerBankDetails === 'string' ? parsed.sellerBankDetails : undefined,
      quoteMarket: typeof parsed.quoteMarket === 'string' ? parsed.quoteMarket : undefined,
      paymentTerms: typeof parsed.paymentTerms === 'string' ? parsed.paymentTerms : undefined,
      validityDays:
        typeof parsed.validityDays === 'number' && Number.isFinite(parsed.validityDays)
          ? parsed.validityDays
          : undefined,
      disclaimerMode: 'not_offer',
      currency: parsed.currency ? normalizeCurrency(parsed.currency) : undefined,
      quoteNumberPrefix: typeof parsed.quoteNumberPrefix === 'string' ? parsed.quoteNumberPrefix : undefined,
      customerDeliveryAmount: typeof parsed.customerDeliveryAmount === 'number' ? Math.max(0, parsed.customerDeliveryAmount) : undefined,
      taxKind: parsed.taxKind === 'vat' ? 'vat' : parsed.taxKind === 'tax' ? 'tax' : undefined,
      taxMode: parsed.taxMode === 'hide' || parsed.taxMode === 'included' || parsed.taxMode === 'separate' ? parsed.taxMode : undefined,
      showCostBreakdown: typeof parsed.showCostBreakdown === 'boolean' ? parsed.showCostBreakdown : undefined,
      costBreakdownNote: typeof parsed.costBreakdownNote === 'string' ? parsed.costBreakdownNote : undefined,
    };
    // An absent key must not override the default with undefined when spread over it.
    return Object.fromEntries(
      Object.entries(stored).filter(([, value]) => value !== undefined),
    ) as Partial<QuoteProfileState>;
  } catch {
    return {};
  }
};

export const saveStoredQuoteProfile = (data: QuoteProfileState): void => {
  if (typeof window === 'undefined') {
    return;
  }

  safeStorage.set(
    QUOTE_PROFILE_STORAGE_KEY,
    JSON.stringify({
      sellerName: data.sellerName,
      sellerInn: data.sellerInn,
      sellerPhone: data.sellerPhone,
      sellerRegistrationId: data.sellerRegistrationId,
      sellerTaxCode: data.sellerTaxCode,
      sellerAddress: data.sellerAddress,
      sellerBankDetails: data.sellerBankDetails,
      quoteMarket: data.quoteMarket,
      paymentTerms: data.paymentTerms,
      validityDays: data.validityDays,
      disclaimerMode: data.disclaimerMode,
      currency: data.currency,
      quoteNumberPrefix: data.quoteNumberPrefix,
      customerDeliveryAmount: data.customerDeliveryAmount,
      taxKind: data.taxKind,
      taxMode: data.taxMode,
      showCostBreakdown: data.showCostBreakdown,
      costBreakdownNote: data.costBreakdownNote,
    }),
  );
};

export const addDays = (value: Date, days: number): Date => {
  const next = new Date(value);
  next.setDate(next.getDate() + days);
  return next;
};
