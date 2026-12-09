#!/usr/bin/env node
/**
 * Remove or set translation keys in the ru/en/zh locale files as text.
 *
 * The locale files are not canonical JSON output (rewriting them through
 * JSON.stringify changes ~1000 characters), so whole-file rewrites make noisy
 * diffs and clobber parallel edits. This tool touches only the lines of the
 * keys it is given.
 *
 *   node scripts/locale-keys.mjs remove workshop.shelf workshop.picker.title
 *   node scripts/locale-keys.mjs set workshop.limits '{"ru":"…","en":"…","zh":"…"}'
 *   node scripts/locale-keys.mjs add profilePage.spoolOwner '{"ru":…}' --after profilePage.spoolUsed
 *
 * A key may name a whole object (all of it goes) or one string. ``set`` only
 * replaces an existing single-line string; ``add`` puts a new string right after
 * an existing sibling key. A key missing from a file is
 * reported, not an error. The result is parsed back to make sure it is still
 * valid JSON before it is written.
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const LANGS = ['ru', 'en', 'zh'];
const root = join(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'locales');

const indentOf = (line) => line.length - line.trimStart().length;

/** Index of the line closing the object opened on ``start``. */
function closingLine(lines, start) {
  const indent = indentOf(lines[start]);
  for (let index = start + 1; index < lines.length; index += 1) {
    if (indentOf(lines[index]) === indent && lines[index].trimStart().startsWith('}')) return index;
  }
  throw new Error(`no closing brace for line ${start + 1}`);
}

/** ``[start, end]`` lines of a dotted key, or null. */
function locate(lines, key) {
  let from = 0;
  let to = lines.length - 1;
  let depth = 1;
  let found = null;
  for (const segment of key.split('.')) {
    const prefix = `${' '.repeat(depth * 2)}${JSON.stringify(segment)}:`;
    let hit = -1;
    for (let index = from + 1; index < to; index += 1) {
      if (lines[index].startsWith(prefix)) {
        hit = index;
        break;
      }
    }
    if (hit < 0) return null;
    const opens = lines[hit].trimEnd().endsWith('{');
    found = [hit, opens ? closingLine(lines, hit) : hit];
    [from, to] = found;
    depth += 1;
  }
  return found;
}

function remove(lines, key) {
  const range = locate(lines, key);
  if (!range) return false;
  const [start, end] = range;
  lines.splice(start, end - start + 1);
  // The removed entry was the last of its object: the one before it loses its comma.
  if (lines[start]?.trimStart().startsWith('}')) {
    lines[start - 1] = lines[start - 1].replace(/,(\s*)$/, '$1');
  }
  return true;
}

function set(lines, key, value) {
  const range = locate(lines, key);
  if (!range || range[0] !== range[1]) return false;
  const line = lines[range[0]];
  const comma = line.trimEnd().endsWith(',') ? ',' : '';
  const head = line.slice(0, line.indexOf(':') + 1);
  lines[range[0]] = `${head} ${JSON.stringify(value)}${comma}`;
  return true;
}

function add(lines, key, value, after) {
  const parent = key.split('.').slice(0, -1).join('.');
  if (after.split('.').slice(0, -1).join('.') !== parent) {
    throw new Error(`${after} is not a sibling of ${key}`);
  }
  if (locate(lines, key)) return false;
  const range = locate(lines, after);
  if (!range) return false;
  const [start, end] = range;
  const indent = ' '.repeat(indentOf(lines[start]));
  const last = lines[end + 1]?.trimStart().startsWith('}');
  if (last) lines[end] = lines[end].replace(/\s*$/, ',');
  const name = key.split('.').at(-1);
  lines.splice(end + 1, 0, `${indent}${JSON.stringify(name)}: ${JSON.stringify(value)}${last ? '' : ','}`);
  return true;
}

const [command, ...args] = process.argv.slice(2);
if (!['remove', 'set', 'add'].includes(command) || args.length === 0) {
  console.error(
    'usage: locale-keys.mjs remove <key>... | set <key> <{"ru":..,"en":..,"zh":..}>'
      + ' | add <key> <{...}> --after <sibling key>',
  );
  process.exit(2);
}
const values = command === 'remove' ? null : JSON.parse(args[1]);
const after = command === 'add' ? args[args.indexOf('--after') + 1] : null;
if (command === 'add' && (!after || args.indexOf('--after') < 0)) {
  console.error('add needs --after <sibling key>');
  process.exit(2);
}
for (const lang of LANGS) {
  const path = join(root, lang, 'translation.json');
  const text = readFileSync(path, 'utf8');
  const eol = text.includes('\r\n') ? '\r\n' : '\n';
  const lines = text.split(/\r?\n/);
  const keys = command === 'remove' ? args : [args[0]];
  for (const key of keys) {
    const done =
      command === 'remove'
        ? remove(lines, key)
        : command === 'set'
          ? set(lines, key, values[lang])
          : add(lines, key, values[lang], after);
    if (!done) console.log(`${lang}: ${key} not found`);
  }
  const next = lines.join(eol);
  JSON.parse(next);
  if (next !== text) writeFileSync(path, next, 'utf8');
}
