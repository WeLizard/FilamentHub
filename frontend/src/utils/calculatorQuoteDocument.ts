import type { TFunction } from 'i18next';
import type { CalculatorHistoryEntryCreate } from '../types/api';
import type { QuoteLineItem } from './calculatorQuote';
import { addDays, DEFAULT_QUOTE_PROFILE, type QuotePartyFormState } from './calculatorQuoteProfile';
import type { QuoteWorkBreakdownEntry } from './quoteDisclosure';
import { createQuoteBreakdownHtml, createQuoteFooterHtml, createQuoteHeaderHtml, escapeHtml, quoteDocumentLayoutCss, quoteDocumentTotalsCss, quoteFooterBaseCss, workBreakdownHtmlEntries } from './quoteDocumentPresentation';
import { quoteMarketRules, resolveQuoteMarket } from './quoteMarket';

export interface BuildQuoteHtmlParams {
  t: TFunction;
  language: string;
  items: QuoteLineItem[];
  workBreakdown?: QuoteWorkBreakdownEntry[] | null;
  includedItems: string[];
  grandTotal: number;
  parties: QuotePartyFormState;
  formatCurrency: (value: number | null | undefined) => string;
  quoteNumber?: string;
  taxRatePercent?: number;
  taxDisclosure?: { kind: 'tax' | 'vat'; mode: 'hide' | 'included' | 'separate'; amount: number; netAmount: number } | null;
  taxTotal?: number;
  customerDeliveryAmount?: number;
  calculationSnapshot?: CalculatorHistoryEntryCreate | null;
  quoteSources?: CalculatorHistoryEntryCreate[];
  quoteDisclosure?: { taxKind: 'tax' | 'vat' | null; taxMode: 'hide' | 'included' | 'separate' | null; taxAmount: number; customerDelivery: number; invalidated: boolean; baseLineFingerprint?: string; showCostBreakdown?: boolean; costBreakdownNote?: string };
  taxSplitUnavailable?: boolean;
  showCostBreakdown?: boolean;
  costBreakdownNote?: string;
}

export const buildQuoteDocumentHtml = ({
  t,
  language,
  items,
  workBreakdown,
  includedItems,
  grandTotal,
  parties,
  formatCurrency,
  quoteNumber,
  taxDisclosure = null,
  showCostBreakdown = false,
  costBreakdownNote = '',
}: BuildQuoteHtmlParams): string => {
  const lineItems = items;
  const issuedAt = new Date();
  const selectedQuoteMarket = parties.quoteMarket === 'ru' || parties.quoteMarket === 'intl' || parties.quoteMarket === 'cn'
    ? resolveQuoteMarket(parties.quoteMarket, null)
    : language.toLowerCase().startsWith('ru') ? 'ru' : 'intl';
  const rules = quoteMarketRules(selectedQuoteMarket);
  const sellerTaxIdLabelKey = selectedQuoteMarket === 'ru'
    ? rules.taxIdKey
    : 'profilePage.calculator.quoteSellerTaxIdGeneric';
  const sellerRegistrationLabelKey = selectedQuoteMarket === 'ru'
    ? rules.registrationIdKey
    : 'profilePage.calculator.quoteSellerRegistrationIdGeneric';
  const formatDate = (value: Date): string =>
    new Intl.DateTimeFormat(language, { dateStyle: 'long' }).format(value);
  const today = formatDate(issuedAt);
  const validityDays = Math.max(1, Math.round(parties.validityDays || DEFAULT_QUOTE_PROFILE.validityDays));
  const validUntil = formatDate(addDays(issuedAt, validityDays));

  const tableRows = lineItems
    .map(
      (item, index) => `
          <tr>
            <td class="p-2 border border-gray-400 text-sm text-center">${index + 1}</td>
            <td class="p-2 border border-gray-400 text-sm">
              <strong>${escapeHtml(item.title)}</strong>
              ${item.details.length > 0 ? `<div class="text-xs text-gray-500 mt-1">${escapeHtml(item.details.join(' · '))}</div>` : ''}
            </td>
            <td class="p-2 border border-gray-400 text-sm text-center">${item.quantity}</td>
            <td class="p-2 border border-gray-400 text-sm text-right">${escapeHtml(formatCurrency(item.unitPrice))}</td>
            <td class="p-2 border border-gray-400 text-sm text-right">${escapeHtml(formatCurrency(item.totalPrice))}</td>
          </tr>`,
    )
    .join('');

  const includedMarkup = includedItems.map((item) => `<li>${escapeHtml(item)}</li>`).join('');

  const taxRows = taxDisclosure && taxDisclosure.amount > 0
    ? taxDisclosure.mode === 'included'
      ? `<div class="quote-total-row" data-quote-total-kind="included-tax"><span>${escapeHtml(t('profilePage.calculator.quoteTaxIncludedAmount', { taxLabel: t(taxDisclosure.kind === 'vat' ? 'profilePage.calculator.quoteTaxVat' : 'profilePage.calculator.quoteTaxGeneric') }).replace('{{taxLabel}}', t(taxDisclosure.kind === 'vat' ? 'profilePage.calculator.quoteTaxVat' : 'profilePage.calculator.quoteTaxGeneric')))}:</span><span>${escapeHtml(formatCurrency(taxDisclosure.amount))}</span></div>`
      : `
          <div class="quote-total-row" data-quote-total-kind="net"><span>${escapeHtml(t('profilePage.calculator.quoteSubtotal'))}:</span><span>${escapeHtml(formatCurrency(taxDisclosure.netAmount))}</span></div>
          <div class="quote-total-row" data-quote-total-kind="tax"><span>${escapeHtml(t('profilePage.calculator.quoteTaxFromEstimate', { taxLabel: t(taxDisclosure.kind === 'vat' ? 'profilePage.calculator.quoteTaxVat' : 'profilePage.calculator.quoteTaxGeneric') }).replace('{{taxLabel}}', t(taxDisclosure.kind === 'vat' ? 'profilePage.calculator.quoteTaxVat' : 'profilePage.calculator.quoteTaxGeneric')))}:</span><span>${escapeHtml(formatCurrency(taxDisclosure.amount))}</span></div>`
    : '';
  const taxDeliveryRow = '';
  const breakdownEntries = showCostBreakdown && workBreakdown?.length
    ? workBreakdownHtmlEntries(workBreakdown, t, formatCurrency, language)
    : [];
  const breakdownMarkup = breakdownEntries.length > 0
    ? createQuoteBreakdownHtml(t('profilePage.calculator.quoteBreakdownLabel'), breakdownEntries, costBreakdownNote)
    : '';

  // A profile saved by an older version can lack fields added since; absent means empty.
  const field = (value: string | undefined) => (value ?? '').trim();
  const buyerName = field(parties.buyerName);
  const buyerInn = field(parties.buyerInn);
  const buyerAddress = field(parties.buyerAddress);
  const paymentTerms = field(parties.paymentTerms);
  const sellerName = field(parties.sellerName) || '—';
  const sellerInn = field(parties.sellerInn);
  const sellerRegistrationId = field(parties.sellerRegistrationId);
  const sellerTaxCode = field(parties.sellerTaxCode);
  const sellerAddress = field(parties.sellerAddress);
  const sellerPhone = field(parties.sellerPhone);
  const sellerBankDetails = field(parties.sellerBankDetails);


  return `<!doctype html>
<html lang="${escapeHtml(language)}">
  <head>
    <meta charset="utf-8" />
    <title>${escapeHtml(t('profilePage.calculator.quoteDocumentTitle'))}${quoteNumber ? ` ${escapeHtml(quoteNumber)}` : ''}</title>
    <style>
      * { margin: 0; padding: 0; box-sizing: border-box; }
      body { font-family: "Segoe UI", Arial, sans-serif; color: #1f2937; background: #f3f4f6; }
      .page {
        width: 210mm; min-height: 297mm;
        margin: 0 auto; padding: 20mm;
        background: #fff;
      }
      h2 { font-size: 18px; font-weight: 700; margin-bottom: 4px; }
      .subtitle { font-size: 13px; color: #6b7280; }
      .date { font-size: 13px; margin-top: 8px; }
      .header { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; margin-bottom: 20px; }
      .header > div:first-child { width: 55%; }
      .header-right { width: 40%; text-align: right; font-size: 13px; line-height: 1.7; overflow-wrap: anywhere; }
      .header-right p strong { font-size: 14px; }
      .box { border: 1px solid #d1d5db; border-radius: 8px; padding: 14px 16px; background: #f9fafb; margin-bottom: 20px; }
      .box-title { font-weight: 700; margin-bottom: 8px; font-size: 14px; }
      .box-line { font-size: 13px; line-height: 1.6; color: #374151; }
      .box-muted { font-size: 12px; color: #6b7280; }
      table { width: 100%; border-collapse: collapse; margin-bottom: 24px; }
      .p-2 { padding: 8px 10px; }
      .border { border: 1px solid; }
      .border-gray-400 { border-color: #9ca3af; }
      .text-sm { font-size: 13px; }
      .text-xs { font-size: 11px; }
      .text-right { text-align: right; }
      .text-center { text-align: center; }
      .text-gray-500 { color: #6b7280; }
      .mt-1 { margin-top: 4px; }
      .bg-gray-200 { background: #e5e7eb; }
      .font-bold { font-weight: 700; }
      .included { margin-bottom: 24px; }
      .included-title { font-weight: 700; margin-bottom: 8px; font-size: 14px; }
      .included ul { padding-left: 20px; font-size: 13px; color: #4b5563; line-height: 1.8; }
      ${quoteFooterBaseCss}
      .total-row td { font-weight: 700; font-size: 15px; background: #f9fafb; }
      @media screen {
        body { display: flex; flex-direction: column; }
        .page { order: 0; }
        .document-header { order: -1; width: 210mm; margin: 0 auto; padding: 5mm 20mm; background: white; }
        .document-footer { order: 1; width: 210mm; margin: 0 auto; padding: 5mm 20mm; background: white; }
      }
      @media print {
        @page {
          size: A4;
          margin: 24mm 14mm 32mm;
          @top-center {
            content: element(quoteHeader);
            vertical-align: bottom;
            width: 100%;
          }
          @bottom-center {
            content: element(quoteFooter);
            vertical-align: top;
            width: 100%;
          }
        }
        body { background: white; }
        .page { width: 100%; min-height: auto; margin: 0; padding: 0; box-shadow: none; }
        tr, .box, .included { break-inside: avoid; }
        /* Chromium ignores the running element declaration below and retains this header fallback. */
        .document-header { position: fixed; top: -14mm; left: 0; right: 0; height: 10mm; margin: 0; }
        .document-header { position: running(quoteHeader); width: 100%; height: auto; margin: 0; padding: 0 0 2mm; }
        /* Chromium ignores the running element declaration below and retains this footer fallback. */
        .document-footer { position: fixed; bottom: -24mm; left: 0; right: 0; height: 20mm; margin: 0; }
        .document-footer { position: running(quoteFooter); width: 100%; height: auto; margin: 0; padding: 4mm 0 0; }
      }
      ${quoteDocumentTotalsCss}
      ${quoteDocumentLayoutCss}
    </style>
  </head>
  <body>
    ${createQuoteHeaderHtml(
      t('profilePage.calculator.quoteHeaderNoticeBefore'),
      t('profilePage.calculator.quoteHeaderNoticeAfter'),
    )}
    ${createQuoteFooterHtml(t('profilePage.calculator.quoteFooterNote'))}
    <div class="page">
      <div class="header">
        <div>
          <h2>${escapeHtml(t('profilePage.calculator.quoteDocumentTitle'))}${quoteNumber ? ` ${escapeHtml(quoteNumber)}` : ''}</h2>
          <p class="subtitle">${escapeHtml(t('profilePage.calculator.quoteDocumentSubtitle'))}</p>
        </div>
        <div class="header-right">
          <div class="quote-seller-block">
          <p class="party-label">${escapeHtml(t('profilePage.calculator.quoteExecutor'))}:</p>
          <p>${escapeHtml(sellerName)}</p>
          ${sellerInn ? `<p>${escapeHtml(t(sellerTaxIdLabelKey))}: ${escapeHtml(sellerInn)}</p>` : ''}
          ${sellerRegistrationLabelKey && sellerRegistrationId
            ? `<p>${escapeHtml(t(sellerRegistrationLabelKey))}: ${escapeHtml(sellerRegistrationId)}</p>`
            : ''}
          ${rules.showTaxCode && sellerTaxCode
            ? `<p>${escapeHtml(t('quoteMarket.ru.taxCode'))}: ${escapeHtml(sellerTaxCode)}</p>`
            : ''}
          ${sellerAddress
            ? `<p>${escapeHtml(t('quoteMarket.sellerAddress'))}: ${escapeHtml(sellerAddress)}</p>`
            : ''}
          ${sellerPhone ? `<p>${escapeHtml(t('profilePage.calculator.quotePhone'))}: ${escapeHtml(sellerPhone)}</p>` : ''}
          ${rules.showBankDetails && sellerBankDetails
            ? `<p>${escapeHtml(t('quoteMarket.sellerBank'))}: ${escapeHtml(sellerBankDetails)}</p>`
            : ''}
          </div>
          ${buyerName || buyerInn || buyerAddress ? `
          <div class="quote-buyer-block">
            <p class="party-label">${escapeHtml(t('profilePage.calculator.quoteCustomer'))}:</p>
            ${buyerName ? `<p class="box-line">${escapeHtml(buyerName)}</p>` : ''}
            ${buyerInn ? `<p class="box-muted">${escapeHtml(t('profilePage.calculator.quoteInn'))}: ${escapeHtml(buyerInn)}</p>` : ''}
            ${buyerAddress ? `<p class="box-muted">${escapeHtml(t('profilePage.calculator.quoteAddress'))}: ${escapeHtml(buyerAddress)}</p>` : ''}
          </div>` : ''}
        </div>
      </div>
      <div class="quote-meta-row"><p data-quote-issue-date>${escapeHtml(today)}</p><p data-quote-validity>${escapeHtml(t('profilePage.calculator.quoteValidUntil'))}: <strong>${escapeHtml(validUntil)}</strong></p></div>

      ${paymentTerms ? `
      <div class="box">
        <p class="box-title">${escapeHtml(t('profilePage.calculator.quotePaymentTerms'))}:</p>
        <p class="box-line">${escapeHtml(paymentTerms)}</p>
      </div>` : ''}

      <table>
        <thead>
          <tr class="bg-gray-200">
            <th class="p-2 border border-gray-400 text-sm" style="width:36px;">№</th>
            <th class="p-2 border border-gray-400 text-sm">${escapeHtml(t('profilePage.calculator.quoteTable.item'))}</th>
            <th class="p-2 border border-gray-400 text-sm text-center" style="width:70px;">${escapeHtml(t('profilePage.calculator.quoteTable.quantity'))}</th>
            <th class="p-2 border border-gray-400 text-sm text-right" style="width:130px;">${escapeHtml(t('profilePage.calculator.quoteTable.unitPrice'))}</th>
            <th class="p-2 border border-gray-400 text-sm text-right" style="width:130px;">${escapeHtml(t('profilePage.calculator.quoteTable.total'))}</th>
          </tr>
        </thead>
        <tbody>
          ${tableRows}
        </tbody>
      </table>
      <div class="quote-totals" data-quote-totals>
        ${taxRows}
        ${taxDeliveryRow}
        <div class="quote-total-row quote-grand-total" data-quote-total-kind="total"><span>${escapeHtml(t('profilePage.calculator.totalCost'))}:</span><strong>${escapeHtml(formatCurrency(grandTotal))}</strong></div>
      </div>

      ${breakdownMarkup}

      <div class="included">
        <p class="included-title">${escapeHtml(t('profilePage.calculator.quoteIncludedTitle'))}:</p>
        <ul>${includedMarkup}</ul>
      </div>

    </div>
  </body>
</html>`;
};
