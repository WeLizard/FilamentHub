import type { CatalogCurationApplicationSummary, CatalogCurationProposal, CatalogReworkField, CatalogReworkRequest } from '../../../types/api';
import { cellText, rowKey, type ProposalRow } from '../../../utils/catalogProposalEdit';
import { sanitizeColor } from '../../../utils/color';

const prefix = 'adminCatalogImport.curation.application';
export function applicationTotals(summary: CatalogCurationApplicationSummary) {
  const applied = summary.create + summary.update;
  const notApplied = summary.skipped + summary.error;
  return { applied, notApplied, total: applied + summary.noop + notApplied };
}

export function applicationStatusKey(summary?: CatalogCurationApplicationSummary | null) {
  if (!summary) return `${prefix}.unavailable`;
  const { applied, notApplied, total } = applicationTotals(summary);
  if (!total) return `${prefix}.empty`;
  if (notApplied) return `${prefix}.${applied ? 'partial' : 'notApplied'}`;
  return applied ? 'adminCatalogImport.curation.status.applied' : `${prefix}.unchanged`;
}

type Changes = NonNullable<CatalogReworkRequest['changes']>;
type Column = keyof Changes;
export type EditValues = Partial<Record<Column, string>>;
export const reworkFields: { id: CatalogReworkField; columns: Column[] }[] = [
  { id: 'color', columns: ['color_name'] },
  { id: 'hex', columns: ['color_hex'] },
  { id: 'diameter', columns: ['diameter'] },
  { id: 'nozzle', columns: ['recommended_nozzle_temp_min', 'recommended_nozzle_temp_max'] },
  { id: 'bed', columns: ['recommended_bed_temp_min', 'recommended_bed_temp_max'] },
  { id: 'source', columns: [] },
];

export function skippedMaterials(proposal: CatalogCurationProposal) {
  const materials = new Map(proposal.draft.filaments.map((row) => [rowKey('filaments', row), row]));
  return (proposal.application?.rows ?? []).flatMap(({ key, row: number, status, message }) => {
    if (!key || (status !== 'skipped' && status !== 'error')) return [];
    const row = materials.get(key);
    if (!row) return [];
    const name = cellText(row.name) || key;
    const line = cellText(row.line) || cellText(row.material_type) || name;
    const color = cellText(row.color_name) || (line !== name ? name : '');
    return [{ key, row, name, line, color, number, message }];
  });
}

export type ReworkMaterial = ReturnType<typeof skippedMaterials>[number];

export function editedValues(row: ProposalRow, input: EditValues) {
  const changes: Changes = {};
  const values = { ...row };
  let error: 'hexInvalid' | 'numberInvalid' | 'rangeInvalid' | undefined;
  for (const [field, raw] of Object.entries(input) as [Column, string][]) {
    const value = raw.trim();
    if (value === cellText(row[field])) continue;
    if (!value) {
      if (row[field] != null) changes[field] = null;
    } else if (field === 'color_name') {
      changes.color_name = value;
    } else if (field === 'color_hex') {
      if (!/^#(?:[\da-f]{3}|[\da-f]{6})$/i.test(value)) error = 'hexInvalid';
      else if (sanitizeColor(value) !== sanitizeColor(cellText(row[field]), '')) changes.color_hex = sanitizeColor(value);
    } else {
      const n = Number(value.replace(',', '.'));
      const decimal = field === 'diameter';
      const max = field.startsWith('recommended_bed') ? 300 : 600;
      if (!(decimal ? /^\d+(?:[.,]\d+)?$/ : /^\d+$/).test(value)
        || !Number.isFinite(n) || (decimal ? n < 1 || n > 3.5 : n > max)) {
        error = 'numberInvalid';
      } else if (row[field] == null || n !== Number(row[field])) {
        changes[field] = n;
      }
    }
  }
  Object.assign(values, changes);
  const diff = reworkFields.flatMap(({ id, columns }) => {
    if (!columns.some((column) => column in changes)) return [];
    const [min, max] = columns;
    if (max && values[min] != null && values[max] != null && Number(values[min]) > Number(values[max])) error = 'rangeInvalid';
    const display = (data: ProposalRow) => columns.map((col) => cellText(data[col]) || '—').join(' – ');
    return [{ id, before: display(row), after: display(values) }];
  });
  return { changes, diff, error };
}
