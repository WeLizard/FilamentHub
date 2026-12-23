// Lint for the React + TypeScript frontend. `npm run lint` checks `src` and the build scripts;
// types themselves are checked by `tsc` in `npm run build`.
//
// The React hooks plugin brought the React Compiler rules (set-state-in-effect, refs, purity,
// immutability) after most screens were written. The places that broke them on 2026-12-03 are
// listed in eslint-suppressions.json: they do not fail the run, anything new does. Fix a listed
// place and run `npm run lint:prune`; the list only gets shorter.
import js from '@eslint/js';
import globals from 'globals';
import reactHooks from 'eslint-plugin-react-hooks';
import reactRefresh from 'eslint-plugin-react-refresh';
import tseslint from 'typescript-eslint';

export default tseslint.config(
  { ignores: ['dist', 'node_modules', 'public', 'coverage'] },
  {
    files: ['**/*.{ts,tsx}'],
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
    },
    plugins: {
      'react-hooks': reactHooks,
      'react-refresh': reactRefresh,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      'react-refresh/only-export-components': ['warn', { allowConstantExport: true }],
      // `tsc` already reports unused locals; here only unused arguments past the last used one.
      '@typescript-eslint/no-unused-vars': ['error', { args: 'after-used', argsIgnorePattern: '^_', varsIgnorePattern: '^_' }],
    },
  },
  {
    // A bare lazy() turns a second without connection into the error screen.
    files: ['src/**/*.{ts,tsx}'],
    ignores: ['src/utils/loadPart.ts', 'src/**/*.test.{ts,tsx}'],
    rules: {
      'no-restricted-syntax': ['error', {
        selector: "ImportSpecifier[imported.name='lazy'], MemberExpression[object.name='React'][property.name='lazy']",
        message: 'Use lazyPart from utils/loadPart.',
      }],
    },
  },
  {
    files: ['scripts/**/*.{js,mjs}', '*.config.{js,ts}'],
    languageOptions: { globals: globals.node },
  },
);
