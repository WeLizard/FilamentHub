export type WikiDiffKind = 'equal' | 'added' | 'removed';

export interface WikiDiffLine {
  kind: WikiDiffKind;
  text: string;
  beforeLine: number | null;
  afterLine: number | null;
}

function fallbackDiff(before: string[], after: string[]): WikiDiffLine[] {
  let prefix = 0;
  while (prefix < before.length && prefix < after.length && before[prefix] === after[prefix]) prefix += 1;
  let suffix = 0;
  while (
    suffix < before.length - prefix
    && suffix < after.length - prefix
    && before[before.length - 1 - suffix] === after[after.length - 1 - suffix]
  ) suffix += 1;

  const lines: WikiDiffLine[] = [];
  for (let index = 0; index < prefix; index += 1) {
    lines.push({ kind: 'equal', text: before[index], beforeLine: index + 1, afterLine: index + 1 });
  }
  for (let index = prefix; index < before.length - suffix; index += 1) {
    lines.push({ kind: 'removed', text: before[index], beforeLine: index + 1, afterLine: null });
  }
  for (let index = prefix; index < after.length - suffix; index += 1) {
    lines.push({ kind: 'added', text: after[index], beforeLine: null, afterLine: index + 1 });
  }
  for (let index = suffix; index > 0; index -= 1) {
    const beforeIndex = before.length - index;
    const afterIndex = after.length - index;
    lines.push({ kind: 'equal', text: before[beforeIndex], beforeLine: beforeIndex + 1, afterLine: afterIndex + 1 });
  }
  return lines;
}

export function buildWikiLineDiff(beforeText: string, afterText: string): WikiDiffLine[] {
  const before = beforeText.split('\n');
  const after = afterText.split('\n');
  if (before.length * after.length > 1_500_000) return fallbackDiff(before, after);

  const table = Array.from({ length: before.length + 1 }, () => new Uint32Array(after.length + 1));
  for (let left = before.length - 1; left >= 0; left -= 1) {
    for (let right = after.length - 1; right >= 0; right -= 1) {
      table[left][right] = before[left] === after[right]
        ? table[left + 1][right + 1] + 1
        : Math.max(table[left + 1][right], table[left][right + 1]);
    }
  }

  const result: WikiDiffLine[] = [];
  let left = 0;
  let right = 0;
  while (left < before.length && right < after.length) {
    if (before[left] === after[right]) {
      result.push({ kind: 'equal', text: before[left], beforeLine: left + 1, afterLine: right + 1 });
      left += 1;
      right += 1;
    } else if (table[left + 1][right] >= table[left][right + 1]) {
      result.push({ kind: 'removed', text: before[left], beforeLine: left + 1, afterLine: null });
      left += 1;
    } else {
      result.push({ kind: 'added', text: after[right], beforeLine: null, afterLine: right + 1 });
      right += 1;
    }
  }
  while (left < before.length) {
    result.push({ kind: 'removed', text: before[left], beforeLine: left + 1, afterLine: null });
    left += 1;
  }
  while (right < after.length) {
    result.push({ kind: 'added', text: after[right], beforeLine: null, afterLine: right + 1 });
    right += 1;
  }
  return result;
}
