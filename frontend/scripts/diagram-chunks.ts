import type { Plugin } from 'vite';

const runtimeQuery = '?mermaid-parser-runtime';

// The published parser puts the full Langium runtime and every diagram grammar
// in one module. Rollup can only assign whole modules to cached files. Restore
// the package's own source boundary without depending on its hashed filenames.
export function diagramParserParts(): Plugin {
  return {
    name: 'mermaid-parser-parts',
    apply: 'build',
    enforce: 'pre',
    transform(code, id) {
      if (!id.includes('/@mermaid-js/parser/dist/chunks/mermaid-parser.core/')) return;
      const boundary = code.indexOf('// src/language/generated/ast.ts');
      if (boundary < 0) return;

      const runtime = code.slice(0, boundary);
      const grammar = code.slice(boundary);
      const words = new Set(grammar.match(/[\w$]+/g));
      const names = new Set<string>();
      for (const statement of this.parse(runtime).body) {
        if (statement.type === 'VariableDeclaration') {
          for (const { id } of statement.declarations) {
            if (id.type === 'Identifier' && words.has(id.name)) names.add(id.name);
          }
        } else if (statement.type === 'FunctionDeclaration' || statement.type === 'ClassDeclaration') {
          if (statement.id && words.has(statement.id.name)) names.add(statement.id.name);
        }
      }

      const bindings = [...names].join(', ');
      if (id.endsWith(runtimeQuery)) return `${runtime}\nexport { ${bindings} };`;
      const source = './' + id.slice(id.lastIndexOf('/') + 1) + runtimeQuery;
      return `import { ${bindings} } from ${JSON.stringify(source)};\n${grammar}`;
    },
  };
}

// Keep optional layouts (e.g. time scales and Sankey) out of the first chart.
const drawingLibraries = new Set([
  'd3-color', 'd3-dispatch', 'd3-ease', 'd3-interpolate', 'd3-path', 'd3-selection',
  'd3-shape', 'd3-timer', 'd3-transition', 'd3-zoom', 'roughjs', 'khroma',
  'stylis', 'dompurify', 'marked', 'es-toolkit', 'lodash-es', 'fastdom',
]);

export function browserChunk(id: string) {
  if (id.endsWith(runtimeQuery)) return 'diagram-parser-runtime';
  if (id.includes('commonjsHelpers.js')) return 'react';
  const pkg = id.split('/node_modules/').at(-1)?.split('/')[0];
  if (!pkg) return;
  if (['react', 'react-dom', 'scheduler', 'react-router', 'react-router-dom'].includes(pkg)) return 'react';
  if (['@tanstack', 'axios'].includes(pkg)) return 'data-client';
  if (drawingLibraries.has(pkg) || id.includes('/dagre-d3-es/src/graphlib/')) {
    return 'diagram-libraries';
  }
}
